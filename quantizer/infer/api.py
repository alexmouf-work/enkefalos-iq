"""Infer's part of the local server: chats, projects, memory, workspaces, models."""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from pathlib import Path
from urllib.parse import parse_qs

from .. import store as storemod
from .. import gpu, system, tools
from .. import workspace as ws
from . import hub
from . import mcp as mcpmod
from . import models
from . import agent
from .chat import BASE_PROMPT, Turn
from .runtime import Runtime, RuntimeError_

log = logging.getLogger("quantizer.infer")
MAX_ATTACH = 400_000


class Busy(Exception):
    pass


class InferApp:
    def __init__(self) -> None:
        self.store = storemod.Store(system.SETTINGS_DIR / "quantizer.db")
        self.runtime = Runtime()
        gpu.register("infer", self.runtime.stop)
        self.mcp = mcpmod.MCP()
        self.turns: dict[str, Turn] = {}
        self.clones: dict[str, ws.Clone] = {}
        self.download = hub.Download()
        self.lock = threading.Lock()

    def settings(self) -> dict:
        return system.load_settings()

    def prompt_view(self, chat_id: str | None = None, draft: dict | None = None) -> dict:
        """What the model receives: the full system prompt and the names of the tools, for a chat or a new one.
        `draft` holds settings not saved yet (the Settings window), so the view shows what Save would give."""
        settings = {**self.settings(), **system._clean(draft or {})}
        chat = (self.store.chat(chat_id) if chat_id else None) or {"id": "", "project_id": None}
        toolbox = agent.Toolbox(self, chat, settings)
        msgs, _ = Turn(self, chat["id"]).context(chat, settings, toolbox)
        names = [d.get("function", {}).get("name") or d.get("name") for d in toolbox.definitions()]
        return {"default": BASE_PROMPT, "system": msgs[0]["content"], "tools": [n for n in names if n]}

    # ---- turns ------------------------------------------------------------------------------------

    def start_turn(self, chat_id: str, kind: str = "reply", resume: dict | None = None) -> Turn:
        with self.lock:
            if chat_id in self.turns:
                raise Busy
            t = Turn(self, chat_id, kind)
            rows = self.store.messages(chat_id)
            t.floor = (rows[-1]["id"] + 1) if rows else 0
            if resume:
                t.resume = resume
                t.floor = resume["id"]          # the continued reply is part of this turn
            self.turns[chat_id] = t
        threading.Thread(target=self._mcp_then, args=(t,), daemon=True).start()
        return t

    def _mcp_then(self, t: Turn) -> None:
        s = self.settings()
        if s.get("mcp_on", "1") == "1" and t.kind == "reply":
            if (s.get("mcp_servers") or "") != (self.mcp.config_text or ""):
                t.set_status("Starting tool servers")
            self.mcp.sync(s.get("mcp_servers") or "")
        t.start()

    def turn_finished(self, t: Turn) -> None:
        with self.lock:
            if self.turns.get(t.chat_id) is t:
                del self.turns[t.chat_id]

    def models_dir(self) -> str:
        """Where downloads go: the models folder, or (when none is set) one next to the settings, which then
        becomes the models folder."""
        d = (self.settings().get("models_dir") or "").strip()
        if not d:
            d = str(system.SETTINGS_DIR / "models")
            system.save_settings({"models_dir": d})
        return d

    def shutdown(self) -> None:
        self.download.cancel()
        for t in list(self.turns.values()):
            t.cancel()
        for c in self.clones.values():
            ws.cancel_clone(c)
        self.runtime.stop()
        self.mcp.stop_all()
        self.store.close()

    # ---- views ------------------------------------------------------------------------------------

    def state(self) -> dict:
        s = self.settings()
        folders = [s.get("models_dir") or "", s.get("last_output") or ""]
        b = tools.find_bin(s)
        return {
            "settings": system.public_settings(s),
            "default_prompt": BASE_PROMPT,
            "runtime": self.runtime.snapshot(),
            "models": models.scan(folders, [s.get("model") or ""]),
            "server_found": bool(b and (b / f"llama-server{tools.EXE}").is_file()),
            "bin": str(b) if b else None,
            "git": bool(shutil.which("git")),
            "mcp": self.mcp.status(),
            "busy": list(self.turns),
        }

    def chat_view(self, cid: str) -> dict | None:
        c = self.store.chat(cid)
        if not c:
            return None
        t = self.turns.get(cid)
        c["workspaces"] = [ws.describe(w) for w in self.store.workspaces(cid)]
        c["project"] = self.store.project(c["project_id"]) if c["project_id"] else None
        return {"chat": c, "messages": self.store.messages(cid),
                "turn": {"active": True, "floor": t.floor, "status": t.status} if t else None}


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def handle_get(app: InferApp, h, path: str, query: str):
    q = {k: v[-1] for k, v in parse_qs(query).items()}
    s = app.store
    if path == "/api/infer/state":
        return h._json(app.state())
    if path == "/api/infer/hub":
        return h._json({**app.download.snapshot(), "models_dir": app.settings().get("models_dir") or
                        str(system.SETTINGS_DIR / "models")})
    if path == "/api/chats":
        return h._json({"chats": s.chats(q.get("project") or None)})
    m = re.fullmatch(r"/api/chats/(\w+)", path)
    if m:
        v = app.chat_view(m.group(1))
        return h._json(v) if v else h._error("Chat not found.", 404)
    m = re.fullmatch(r"/api/chats/(\w+)/stream", path)
    if m:
        return stream(app, h, m.group(1), _int(q.get("after"), 0))
    if path == "/api/search":
        hits = s.search(q.get("q", ""), 30)
        return h._json({"results": [{"chat_id": r["chat_id"], "title": r["title"], "snippet": r["snippet"],
                                     "updated": r["updated"]} for r in hits]})
    if path == "/api/projects":
        return h._json({"projects": s.projects()})
    m = re.fullmatch(r"/api/projects/(\w+)", path)
    if m:
        p = s.project(m.group(1))
        if not p:
            return h._error("Project not found.", 404)
        p["repos"] = [ws.describe(r) for r in p["repos"]]
        return h._json({"project": p, "chats": s.chats(p["id"]), "memories":
                        [x for x in s.memories(p["id"]) if x["project_id"] == p["id"]]})
    if path == "/api/memory":
        return h._json({"memories": s.memories(everything=True)})
    if path == "/api/repos":
        return h._json({"repos": [ws.describe(r) for r in s.repos()],
                        "clones": [c.to_dict() for c in app.clones.values()], "root": str(ws.repos_root())})
    m = re.fullmatch(r"/api/repos/(\w+)/changes", path)
    if m:
        r = s.repo(m.group(1))
        if not r:
            return h._error("Not found.", 404)
        try:
            return h._json({"changes": ws.changes(Path(r["path"]))})
        except ws.WorkspaceError as e:
            return h._error(str(e))
    return h._error("Not found", 404)


def stream(app: InferApp, h, cid: str, after: int):
    """Events of the chat's running turn as JSON lines, until the turn ends."""
    t = app.turns.get(cid)
    h.send_response(200)
    h.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Accel-Buffering", "no")
    for k, v in h.SECURITY_HEADERS.items():
        h.send_header(k, v)
    h.end_headers()
    try:
        if not t:
            h.wfile.write(b'{"t":"idle"}\n')
            return
        while True:
            events, done = t.wait_events(after, timeout=15)
            if events:
                h.wfile.write("".join(json.dumps(e) + "\n" for e in events).encode("utf-8"))
                after += len(events)
            else:
                h.wfile.write(b'{"t":"ping"}\n')
            h.wfile.flush()
            if done and after >= len(t.events):
                return
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return


def handle_post(app: InferApp, h, path: str, body: dict):
    s = app.store
    try:
        return _post(app, h, s, path, body)
    except Busy:
        return h._error("This chat is still working. Stop it first.", 409)
    except (ws.WorkspaceError, RuntimeError_, mcpmod.MCPError, hub.HubError) as e:
        return h._error(str(e))


def _post(app: InferApp, h, s, path: str, body: dict):
    # ---- the system prompt as the model receives it
    if path == "/api/infer/prompt":
        return h._json(app.prompt_view(body.get("chat") or None, body.get("settings") or {}))
    # ---- models from Hugging Face
    if path.startswith("/api/infer/hub/"):
        token = app.settings().get("hf_token") or None
        what = path.removeprefix("/api/infer/hub/")
        if what == "search":
            return h._json({"results": hub.search(str(body.get("q") or ""), token)})
        if what == "files":
            return h._json(hub.files(str(body.get("repo") or ""), token))
        if what == "download":
            listing = hub.files(str(body.get("repo") or ""), token)    # the choice is checked against the repository
            choice = next((c for c in listing["choices"] if c["key"] == body.get("choice")), None)
            if choice is None:
                return h._error("This file is not in the repository.")
            if not choice["complete"]:
                return h._error("Some parts of this file are missing from the repository.")
            return h._json(app.download.start(listing["repo"], choice, app.models_dir(), token))
        if what == "cancel":
            app.download.cancel()
            return h._json(app.download.snapshot())
        return h._error("Not found", 404)
    # ---- chats
    if path == "/api/chats":
        settings = app.settings()
        c = s.create_chat(body.get("project_id") or None, str(body.get("model") or settings.get("model") or ""))
        if body.get("repos"):
            s.set_chat_repos(c["id"], [str(r) for r in body["repos"]][:20])
        return h._json(app.chat_view(c["id"]))
    m = re.fullmatch(r"/api/chats/(\w+)(/\w+)?", path)
    if m:
        cid, action = m.group(1), (m.group(2) or "")[1:]
        chat = s.chat(cid)
        if not chat:
            return h._error("Chat not found.", 404)
        if action == "":
            fields = {k: body[k] for k in ("title", "model", "project_id") if k in body}
            for k in ("inside", "outside"):
                if body.get(k) in ("allow", "ask"):
                    fields[k] = body[k]
            if "grants" in body and isinstance(body["grants"], list):
                fields["grants"] = [str(g) for g in body["grants"]]
            if "project_id" in fields:
                fields["project_id"] = fields["project_id"] or None
            s.update_chat(cid, **fields)
            if isinstance(body.get("repos"), list):
                s.set_chat_repos(cid, [str(r) for r in body["repos"]][:20])
            if "model" in fields and fields["model"]:
                system.save_settings({"model": fields["model"]})
            return h._json(app.chat_view(cid))
        if action == "delete":
            t = app.turns.get(cid)
            if t:
                t.cancel()
            s.delete_chat(cid)
            return h._json({"ok": True})
        if action == "send":
            text = str(body.get("text") or "")
            atts = []
            size = 0
            for a in body.get("attachments") or []:
                if isinstance(a, dict) and isinstance(a.get("text"), str):
                    size += len(a["text"])
                    if size > MAX_ATTACH:
                        return h._error("The attached files are too large (over 400 KB of text).")
                    atts.append({"name": str(a.get("name") or "file")[:200], "text": a["text"]})
            if not text.strip() and not atts:
                return h._error("Write a message.")
            if cid in app.turns:
                raise Busy
            msg = s.add_message(cid, "user", text, attachments=atts)
            app.start_turn(cid)
            return h._json({"message": msg})
        if action == "stop":
            t = app.turns.get(cid)
            if t:
                t.pause() if body.get("pause") else t.cancel()
            return h._json({"ok": True})
        if action == "think":
            # continue a reply from its thought, edited by the user: the latest reply of the chat only
            mid = _int(body.get("message_id"))
            msg = s.message(mid) if mid else None
            rows = s.messages(cid)
            if not msg or msg["chat_id"] != cid or msg["role"] != "assistant" or not rows or rows[-1]["id"] != mid:
                return h._error("Only the thought of the latest reply can be edited.")
            text = str(body.get("reasoning") or "")
            if not text.strip():
                return h._error("Write the thought to continue from.")
            if cid in app.turns:
                raise Busy
            t = app.start_turn(cid, resume={"id": mid, "reasoning": text})
            return h._json({"ok": True, "floor": t.floor})
        if action == "approve":
            t = app.turns.get(cid)
            ok = bool(t and t.decide(str(body.get("call_id")), str(body.get("decision")), str(body.get("note") or "")))
            return h._json({"ok": ok})
        if action == "retry":
            rows = s.messages(cid)
            last_user = next((r for r in reversed(rows) if r["role"] == "user"), None)
            if not last_user:
                return h._error("Nothing to retry.")
            if cid in app.turns:
                raise Busy
            for r in rows:
                if r["id"] > last_user["id"] and not (r["role"] == "summary" and r["meta"].get("upto", r["id"]) < last_user["id"]):
                    s.delete_messages_from(cid, r["id"])
                    break
            app.start_turn(cid)
            return h._json({"ok": True})
        if action == "edit":
            mid = _int(body.get("message_id"))
            msg = s.message(mid) if mid else None
            if not msg or msg["chat_id"] != cid or msg["role"] != "user":
                return h._error("That message cannot be edited.")
            rows = s.messages(cid)
            if any(r["role"] == "summary" and r["meta"].get("upto", r["id"]) >= mid for r in rows):
                return h._error("That message is in the compacted part of the chat.")
            if cid in app.turns:
                raise Busy
            s.update_message(mid, content=str(body.get("text") or ""))
            s.delete_messages_from(cid, mid + 1)
            app.start_turn(cid)
            return h._json({"ok": True})
        if action == "compact":
            app.start_turn(cid, "compact")
            return h._json({"ok": True})
        return h._error("Not found", 404)

    # ---- projects
    if path == "/api/projects":
        p = s.create_project(str(body.get("name") or ""), str(body.get("instructions") or ""))
        return h._json({"project": p})
    m = re.fullmatch(r"/api/projects/(\w+)(/delete)?", path)
    if m:
        pid = m.group(1)
        if not s.project(pid):
            return h._error("Project not found.", 404)
        if m.group(2):
            s.delete_project(pid)
            return h._json({"ok": True})
        s.update_project(pid, name=body.get("name"), instructions=body.get("instructions"))
        if isinstance(body.get("repos"), list):
            s.set_project_repos(pid, [str(r) for r in body["repos"]][:20])
        return h._json({"project": s.project(pid)})

    # ---- memory
    if path == "/api/memory":
        text = str(body.get("text") or "").strip()
        if not text:
            return h._error("Write the memory.")
        return h._json({"memory": s.add_memory(text, body.get("project_id") or None)})
    m = re.fullmatch(r"/api/memory/(\d+)(/delete)?", path)
    if m:
        mid = int(m.group(1))
        ok = s.delete_memory(mid) if m.group(2) else s.update_memory(mid, str(body.get("text") or ""))
        return h._json({"ok": ok})

    # ---- workspaces
    if path == "/api/repos/clone":
        url = ws.check_url(str(body.get("url") or ""))
        ws.git()
        name = ws.name_from_url(url)
        dest = ws.unique_dir(name)
        clone = ws.Clone(storemod.new_id(), url, dest.name, dest)

        def done(c: ws.Clone) -> None:
            r = s.add_repo(c.name, str(c.path), c.url, managed=True)
            c.repo_id = r["id"]

        app.clones[clone.id] = clone
        ws.start_clone(clone, done)
        return h._json({"clone": clone.to_dict()})
    m = re.fullmatch(r"/api/repos/clones/(\w+)/(cancel|clear)", path)
    if m:
        c = app.clones.get(m.group(1))
        if c and m.group(2) == "cancel":
            ws.cancel_clone(c)
        elif c:
            app.clones.pop(c.id, None)
        return h._json({"ok": True})
    if path == "/api/repos/add":
        p = Path(str(body.get("path") or "")).expanduser()
        if not p.is_absolute() or not p.is_dir():
            return h._error("Give the full path of a folder that exists.")
        r = s.add_repo(p.name or str(p), str(p.resolve()))
        return h._json({"repo": ws.describe(r)})
    m = re.fullmatch(r"/api/repos/(\w+)/(pull|delete|open)", path)
    if m:
        r = s.repo(m.group(1))
        if not r:
            return h._error("Not found.", 404)
        if m.group(2) == "pull":
            msg = ws.pull(Path(r["path"]))
            s.touch_repo(r["id"])
            return h._json({"message": msg, "repo": ws.describe(r)})
        if m.group(2) == "open":
            system.open_folder(r["path"])
            return h._json({"ok": True})
        s.delete_repo(r["id"])
        root = ws.repos_root().resolve()
        p = Path(r["path"]).resolve()
        if body.get("files") and r["managed"] and root in p.parents:
            shutil.rmtree(p, ignore_errors=True)
        return h._json({"ok": True})

    # ---- model
    if path == "/api/infer/load":
        model = str(body.get("model") or app.settings().get("model") or "")
        if not model:
            return h._error("Choose a model.")
        if app.turns and app.runtime.model and app.runtime.model != str(Path(model)):
            return h._error("A chat is still working with the current model. Stop it first.", 409)
        system.save_settings({"model": model})

        def load():
            try:
                app.runtime.ensure(model, app.settings())
            except RuntimeError_ as e:
                log.error("load: %s", e)

        threading.Thread(target=load, daemon=True).start()
        return h._json({"runtime": app.runtime.snapshot()})
    if path == "/api/infer/unload":
        app.runtime.stop()
        return h._json({"runtime": app.runtime.snapshot()})
    if path == "/api/infer/mcp":
        app.mcp.config_text = None
        threading.Thread(target=app.mcp.sync, args=(app.settings().get("mcp_servers") or "",), daemon=True).start()
        return h._json({"ok": True})
    return h._error("Not found", 404)
