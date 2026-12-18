"""The model's tools, as Claude Code and Codex offer them: files, search, commands, web, plan, memory, past chats, MCP.

Each call is either allowed at once or waits for the user. Inside a workspace, edits and commands are allowed by
default; outside it, they ask. A chat can change both.
"""

from __future__ import annotations

import json
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import workspace as ws
from . import mcp as mcpmod
from . import web

MAX_RESULT = 30_000


def _fn(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required}}}


WS = {"type": "string", "description": "Workspace name. Leave out when there is only one."}
PATH = {"type": "string", "description": "Path relative to the workspace, or an absolute path."}

FILE_TOOLS = [
    _fn("list_files", "List files and folders. Git-ignored files are left out.",
        {"path": dict(PATH, description="Folder to list. Default: the workspace root."),
         "depth": {"type": "integer", "description": "How many levels to show (1-6). Default 2."}, "workspace": WS}, []),
    _fn("read_file", "Read a text file with line numbers. Long files come in pieces: use start_line and end_line.",
        {"path": PATH, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}, "workspace": WS}, ["path"]),
    _fn("search_files", "Search file contents with a regular expression. Returns file:line: text.",
        {"pattern": {"type": "string"}, "path": dict(PATH, description="Folder to search. Default: the workspace root."),
         "glob": {"type": "string", "description": "Only files that match, e.g. *.py"}, "workspace": WS}, ["pattern"]),
    _fn("write_file", "Create a file, or replace all of its text. Prefer edit_file for changes to an existing file.",
        {"path": PATH, "content": {"type": "string", "description": "The whole new text of the file."}, "workspace": WS},
        ["path", "content"]),
    _fn("edit_file", "Replace exact text in a file. old_text must match the file exactly, once (or set replace_all). "
        "Read the file first.",
        {"path": PATH, "old_text": {"type": "string"}, "new_text": {"type": "string"},
         "replace_all": {"type": "boolean"}, "workspace": WS}, ["path", "old_text", "new_text"]),
    _fn("run_command", "Run a shell command in the workspace and get its output: tests, builds, git, package tools. "
        "Not for long-running servers.",
        {"command": {"type": "string"}, "cwd": dict(PATH, description="Folder to run in. Default: the workspace root."),
         "timeout_seconds": {"type": "integer", "description": "Default 120, at most 1800."}, "workspace": WS}, ["command"]),
]
WEB_TOOLS = [
    _fn("web_search", "Search the web. Returns titles, addresses and short extracts.",
        {"query": {"type": "string"}, "count": {"type": "integer", "description": "1-15. Default 8."}}, ["query"]),
    _fn("web_fetch", "Read a web page as plain text.",
        {"url": {"type": "string"}, "start": {"type": "integer", "description": "Character to start from, for long pages."}},
        ["url"]),
]
PLAN_TOOL = _fn("update_plan", "Show the user your plan for a task with several steps, and update it as you go.",
                {"steps": {"type": "array", "items": {"type": "object", "properties": {
                    "text": {"type": "string"}, "status": {"type": "string", "enum": ["todo", "doing", "done"]}},
                    "required": ["text", "status"]}}}, ["steps"])
MEMORY_TOOLS = [
    _fn("remember", "Save a lasting fact about the user or their work, to use in later chats. One fact per call.",
        {"text": {"type": "string"}}, ["text"]),
    _fn("update_memory", "Change a saved memory.", {"id": {"type": "integer"}, "text": {"type": "string"}}, ["id", "text"]),
    _fn("forget", "Delete a saved memory.", {"id": {"type": "integer"}}, ["id"]),
]
CHAT_TOOLS = [
    _fn("search_chats", "Search the user's earlier chats. Returns chat ids, titles and matching extracts.",
        {"query": {"type": "string"}}, ["query"]),
    _fn("read_chat", "Read the messages of an earlier chat.", {"chat_id": {"type": "string"}}, ["chat_id"]),
]

FILE_NAMES = {t["function"]["name"] for t in FILE_TOOLS}
CHANGES = {"write_file", "edit_file", "run_command"}


@dataclass
class Call:
    """One tool call: what it is, whether it may run at once, what to show the user."""
    id: str
    name: str
    args: dict
    title: str = ""
    detail: str = ""             # a diff or a command, for the approval card
    needs: str = "allow"         # allow, ask
    grant: str = ""              # the grant that would allow it for the rest of the chat
    reason: str = ""             # why it asks
    plan: object = None          # prepared work (a workspace.Change)
    root: Path | None = None
    target: Path | None = None
    error: str = ""
    meta: dict = field(default_factory=dict)


def tools_on(settings: dict) -> bool:
    """Settings, Prompt: "Send tools to the model". Off, the model gets no tool definitions and no tool instructions."""
    return settings.get("tools_on", "1") == "1"


class Toolbox:
    def __init__(self, app, chat: dict, settings: dict) -> None:
        self.app, self.chat, self.settings = app, chat, settings
        self.workspaces = [w for w in app.store.workspaces(chat["id"]) if Path(w["path"]).is_dir()]
        self.mcp_defs = app.mcp.definitions() if settings.get("mcp_on", "1") == "1" else []

    # ---- what the model is offered ----------------------------------------------------------------

    def definitions(self) -> list[dict]:
        s = self.settings
        if not tools_on(s):
            return []
        out = list(FILE_TOOLS) + [PLAN_TOOL]
        if s.get("web_on", "1") == "1":
            out += WEB_TOOLS
        if s.get("memory_on", "1") == "1":
            out += MEMORY_TOOLS
        if s.get("chats_on", "1") == "1":
            out += CHAT_TOOLS
        out += [d for _, _, _, d in self.mcp_defs]
        return out

    # ---- paths ------------------------------------------------------------------------------------

    def _ws(self, name: str | None) -> dict | None:
        if name:
            for w in self.workspaces:
                if w["name"] == name or w["id"] == name:
                    return w
            raise ws.WorkspaceError(f"No workspace named {name}. Workspaces: "
                                    + (", ".join(w["name"] for w in self.workspaces) or "none"))
        return self.workspaces[0] if self.workspaces else None

    def locate(self, path: str | None, name: str | None) -> tuple[Path, Path, bool]:
        """(root, target, inside a workspace)."""
        raw = (path or ".").strip()
        if Path(raw).expanduser().is_absolute():
            target = Path(raw).expanduser().resolve()
            for w in self.workspaces:
                root = Path(w["path"]).resolve()
                if target == root or root in target.parents:
                    return root, target, True
            return (target if target.is_dir() else target.parent), target, False
        w = self._ws(name)
        if not w:
            raise ws.WorkspaceError("This chat has no workspace. Give an absolute path, or ask the user to add a "
                                    "workspace.")
        root = Path(w["path"]).resolve()
        target = (root / raw).resolve()
        if target != root and root not in target.parents:
            return (target if target.is_dir() else target.parent), target, False
        return root, target, True

    # ---- preparing a call -------------------------------------------------------------------------

    def prepare(self, call_id: str, name: str, raw_args: str) -> Call:
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return Call(call_id, name, {}, title=name, error="The arguments were not valid JSON. Send them again.")
        c = Call(call_id, name, args, title=name)
        try:
            self._prepare(c)
        except (ws.WorkspaceError, OSError, KeyError, TypeError, ValueError) as e:
            c.error = str(e) if not isinstance(e, KeyError) else f"Missing argument {e}."
        return c

    def _policy(self, c: Call, inside: bool, what: str) -> None:
        grants = set(self.chat.get("grants") or [])
        if inside:
            if self.chat.get("inside", "allow") != "allow" and c.name in CHANGES:
                c.needs, c.reason, c.grant = "ask", f"{what} in the workspace", "inside"
        elif self.chat.get("outside", "ask") != "allow" and "outside" not in grants:
            c.needs, c.reason, c.grant = "ask", f"{what} outside the workspace", "outside"

    def _prepare(self, c: Call) -> None:
        a, n = c.args, c.name
        if n in FILE_NAMES:
            key = "cwd" if n == "run_command" else "path"
            root, target, inside = self.locate(a.get(key), a.get("workspace"))
            c.root, c.target = root, target
            shown = ws.rel(root, target) if inside else str(target)
            c.meta = {"path": shown, "inside": inside}
            if n == "list_files":
                c.title = f"List {shown}"
                self._policy(c, inside, "Reads files")
            elif n == "read_file":
                c.title = f"Read {shown}"
                self._policy(c, inside, "Reads a file")
            elif n == "search_files":
                c.title = f"Search for {a['pattern']}"
                self._policy(c, inside, "Searches files")
            elif n == "write_file":
                ch = ws.plan_write(root, str(target), str(a["content"]))
                c.plan, c.detail = ch, ch.diff
                c.title = f"{'Create' if ch.old is None else 'Write'} {shown}"
                c.meta.update(added=ch.added, removed=ch.removed)
                self._policy(c, inside, "Writes a file")
            elif n == "edit_file":
                ch = ws.plan_edit(root, str(target), str(a["old_text"]), str(a["new_text"]), bool(a.get("replace_all")))
                c.plan, c.detail = ch, ch.diff
                c.title = f"Edit {shown}"
                c.meta.update(added=ch.added, removed=ch.removed)
                self._policy(c, inside, "Edits a file")
            elif n == "run_command":
                if not target.is_dir():
                    raise ws.WorkspaceError(f"{shown} is not a folder.")
                c.title = f"Run {a['command']}"
                c.detail = str(a["command"])
                c.meta.update(command=str(a["command"]), cwd=shown)
                self._policy(c, inside, "Runs a command")
        elif n == "web_search":
            c.title = f"Search the web for {a['query']}"
        elif n == "web_fetch":
            c.title = f"Read {a['url']}"
        elif n == "update_plan":
            c.title = "Update the plan"
        elif n in ("remember", "update_memory", "forget"):
            c.title = {"remember": "Save a memory", "update_memory": "Change a memory", "forget": "Delete a memory"}[n]
        elif n == "search_chats":
            c.title = f"Search earlier chats for {a['query']}"
        elif n == "read_chat":
            c.title = "Read an earlier chat"
        else:
            for name, server, tool, _ in self.mcp_defs:
                if name == n:
                    c.meta = {"server": server, "tool": tool}
                    c.title = f"{server}: {tool}"
                    c.detail = json.dumps(a, indent=1)[:4000]
                    if f"mcp:{server}" not in set(self.chat.get("grants") or []) and \
                            self.settings.get("mcp_ask", "1") == "1":
                        c.needs, c.reason, c.grant = "ask", f"Uses the {server} tool server", f"mcp:{server}"
                    return
            raise ws.WorkspaceError(f"There is no tool named {n}.")

    # ---- running a call ---------------------------------------------------------------------------

    def run(self, c: Call, on_output=None, cancelled=None) -> str:
        if c.error:
            return "Error: " + c.error
        try:
            out = self._run(c, on_output, cancelled)
        except (ws.WorkspaceError, web.WebError, mcpmod.MCPError, OSError) as e:
            c.meta["failed"] = True
            return "Error: " + str(e)
        if len(out) > MAX_RESULT:
            out = out[:MAX_RESULT] + f"\n… {len(out) - MAX_RESULT} characters cut."
        return out

    def _run(self, c: Call, on_output, cancelled) -> str:
        a, n, s = c.args, c.name, self.app.store
        if n == "list_files":
            return ws.list_files(c.root, str(c.target), a.get("depth") or 2)
        if n == "read_file":
            out = ws.read_file(c.root, str(c.target), a.get("start_line"), a.get("end_line"))
            return out.replace(str(c.target), c.meta["path"], 1)
        if n == "search_files":
            return ws.search_files(c.root, str(a["pattern"]), str(c.target), str(a.get("glob") or ""))
        if n in ("write_file", "edit_file"):
            out = ws.apply(c.root, c.plan)
            c.meta["diff"] = c.plan.diff[:60_000]
            return out
        if n == "run_command":
            out = ws.run_command(c.target, str(a["command"]), a.get("timeout_seconds") or 120, on_output, cancelled)
            c.meta["output"] = out[-20_000:]
            return out
        if n == "web_search":
            results = web.search(str(a["query"]), self.settings, a.get("count") or 8)
            c.meta["results"] = results
            return "\n\n".join(f"{i}. {r['title']}\n{r['url']}\n{r['snippet']}" for i, r in enumerate(results, 1))
        if n == "web_fetch":
            out = web.fetch(str(a["url"]), a.get("start") or 0)
            c.meta["chars"] = len(out)
            return out
        if n == "update_plan":
            steps = [{"text": str(x.get("text", "")), "status": x.get("status", "todo")}
                     for x in a.get("steps") or [] if isinstance(x, dict)]
            c.meta["steps"] = steps
            return "Plan updated."
        if n == "remember":
            m = s.add_memory(str(a["text"]), self.chat.get("project_id"), self.chat["id"])
            c.meta["memory"] = m
            return f"Saved as memory {m['id']}."
        if n == "update_memory":
            return "Changed." if s.update_memory(int(a["id"]), str(a["text"])) else "No memory with that id."
        if n == "forget":
            return "Deleted." if s.delete_memory(int(a["id"])) else "No memory with that id."
        if n == "search_chats":
            hits = s.search(str(a["query"]), 8, exclude=self.chat["id"])
            c.meta["hits"] = [{"chat_id": h["chat_id"], "title": h["title"]} for h in hits]
            if not hits:
                return "No earlier chat matches."
            return "\n".join(f"- chat {h['chat_id']} \"{h['title'] or 'Untitled'}\": {h['snippet']}" for h in hits)
        if n == "read_chat":
            chat = s.chat(str(a["chat_id"]))
            if not chat:
                return "No chat with that id."
            lines = [f"Chat \"{chat['title'] or 'Untitled'}\""]
            for m in s.messages(chat["id"]):
                if m["role"] in ("user", "assistant") and m["content"].strip():
                    lines.append(f"{m['role'].upper()}: {m['content']}")
            return "\n\n".join(lines)
        if c.meta.get("server"):
            return self.app.mcp.call(c.meta["server"], c.meta["tool"], a)
        raise ws.WorkspaceError(f"There is no tool named {n}.")


def environment_note() -> str:
    osname = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux")
    shell = "cmd.exe (use Windows commands)" if sys.platform == "win32" else "bash"
    return f"Operating system: {osname} {platform.release()}. Commands run in {shell}."
