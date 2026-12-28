"""The local web server: the page, and a small JSON interface for it. Listens on this computer only."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import shutil
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__, bundle, convsetup, finder, jobs, modelinfo, presets, system, tools, updater
from .infer import api as infer_api
from .create import api as create_api

WEB = bundle.ROOT / "web"
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("text/javascript", ".js")
log = logging.getLogger("quantizer")

# The page needs nothing from other sites, and no other site may frame it.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                               "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
MAX_REMEMBERED = 16


PAGES = {"/": "home.html", "/quantize": "quantize.html", "/chat": "chat.html", "/create": "create.html"}
INFER_PREFIXES = ("/api/infer/", "/api/chats", "/api/projects", "/api/memory", "/api/repos", "/api/search")


class State:
    def __init__(self, demo: bool = False) -> None:
        self.demo = demo
        self.infer = infer_api.InferApp()
        self.create = create_api.CreateApp()
        self.create.attach(self.infer)
        self.job: jobs.Job | None = None
        self.lock = threading.Lock()
        self.last_info: dict[str, modelinfo.ModelInfo] = {}
        self.convsetup = convsetup.Setup()
        self.updater = updater.Updater()


class Handler(BaseHTTPRequestHandler):
    server_version = f"EnkefalosIQ/{__version__}"
    SECURITY_HEADERS = SECURITY_HEADERS
    state: State
    port: int

    def log_message(self, fmt, *args):  # quiet
        pass

    # ---- plumbing -------------------------------------------------------------------------------

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _send(self, code: int, body: bytes, ctype: str, cache: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data).encode("utf-8"), "application/json")

    def _error(self, message: str, code: int = 400) -> None:
        self._json({"error": message}, code)

    def _body(self, limit: int = 1_000_000) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            return {}
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    # ---- GET --------------------------------------------------------------------------------------

    def do_HEAD(self) -> None:
        self._error("Method not allowed", 405)

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._error("Forbidden", 403)
        url = urlparse(self.path)
        path = url.path
        if path.startswith(INFER_PREFIXES):
            try:
                return infer_api.handle_get(self.state.infer, self, path, url.query)
            except Exception:
                log.exception("GET %s failed", path)
                return self._error(f"Something went wrong. Details: {system.LOG_FILE}", 500)
        if path.startswith(create_api.PREFIX):
            try:
                return create_api.handle_get(self.state.create, self, path, url.query)
            except Exception:
                log.exception("GET %s failed", path)
                return self._error(f"Something went wrong. Details: {system.LOG_FILE}", 500)
        if path == "/api/state":
            return self._json(self._state())
        if path == "/api/converter":
            return self._json(self.state.convsetup.snapshot())
        if path == "/api/update":
            return self._json(self.state.updater.snapshot())
        if path == "/api/job":
            job = self.state.job
            return self._json({"job": job.snapshot() if job else None})
        if path == "/api/paused":
            return self._json({"paused": None if self.state.demo else jobs.read_paused()})
        path = "/" + PAGES[path] if path in PAGES else path
        f = (WEB / path.lstrip("/")).resolve()
        if WEB not in f.parents or not f.is_file():
            return self._error("Not found", 404)
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        self._send(200, f.read_bytes(), ctype, cache=f.suffix in (".woff2", ".png"))

    def _install_update(self) -> None:
        job = self.state.job
        if job and job.state == "running":
            return self._error("A quantization is running. Restart when it has finished.", 409)
        if not bundle.on_quit:
            return self._error("Close the app to install the update.", 409)
        if not self.state.updater.apply(relaunch=True):
            return self._error(self.state.updater.snapshot().get("error") or "No update is ready.", 409)
        # answer first, then close: the installer waits for this app to end, installs, and opens the new one
        threading.Timer(0.5, bundle.on_quit).start()
        return self._json({"ok": True})

    def _state(self) -> dict:
        settings = system.load_settings()
        job = self.state.job
        return {
            "version": __version__,
            "demo": self.state.demo,
            "settings": system.public_settings(settings),
            "tools": tools.status(settings, check_converter=True),
            "system": system.describe(),
            "presets": presets.as_dicts(None),
            "job": job.snapshot() if job else None,
        }

    # ---- POST -------------------------------------------------------------------------------------

    def do_POST(self) -> None:
        # a page on another site cannot set this header without asking first, and we never answer that ask
        if not self._host_ok() or self.headers.get("X-Quantizer") != "1":
            return self._error("Forbidden", 403)
        path = urlparse(self.path).path
        # a start image for a video comes with the request
        body = self._body(48_000_000 if path == "/api/create/generate" else 1_000_000)
        try:
            if path.startswith(INFER_PREFIXES):
                return infer_api.handle_post(self.state.infer, self, path, body)
            if path.startswith(create_api.PREFIX):
                return create_api.handle_post(self.state.create, self, path, body)
            if path == "/api/inspect":
                return self._inspect(body)
            if path == "/api/hf/token":
                return self._hf_token(body)
            if path == "/api/converter/setup":
                return self._json(self.state.convsetup.start(system.load_settings()))
            if path == "/api/app/show":
                # a second copy of the desktop app asks this one to come to the front
                if bundle.on_show:
                    bundle.on_show()
                return self._json({"ok": True, "app": "enkefalos-iq"})
            if path == "/api/update/check":
                threading.Thread(target=self.state.updater.check, daemon=True).start()
                return self._json(self.state.updater.snapshot())
            if path == "/api/update/install":
                return self._install_update()
            if path == "/api/start":
                return self._start(body)
            if path == "/api/saved":
                return self._saved(body)
            if path == "/api/found":
                return self._found(body)
            if path == "/api/saved/discard":
                return self._discard(body)
            if path == "/api/cancel":
                job = self.state.job
                if job and job.state == "running":
                    job.cancel()
                return self._json({"ok": True})
            if path == "/api/pause":
                job = self.state.job
                if job and job.state == "running":
                    job.pause()
                    job.wait(timeout=20)
                return self._json({"job": job.snapshot() if job else None})
            if path == "/api/resume":
                return self._resume()
            if path == "/api/paused/discard":
                return self._discard_paused()
            if path == "/api/clear":
                with self.state.lock:
                    if self.state.job and self.state.job.state != "running":
                        self.state.job = None
                return self._json({"ok": True})
            if path == "/api/pick":
                kind = "folder" if body.get("kind") == "folder" else "file"
                picked = system.pick(kind, str(body.get("start") or ""))
                if picked is None:
                    return self._error("No file dialog here. Paste the path.", 501)
                return self._json({"path": picked})
            if path == "/api/open":
                p = Path(str(body.get("path") or ""))
                if not p.exists():
                    return self._error("Not found.", 404)
                system.open_folder(p)
                return self._json({"ok": True})
            if path == "/api/settings":
                for k in system.SECRET_KEYS:
                    if body.get(k) == "set":
                        body.pop(k)
                saved = system.save_settings(body)
                return self._json({"settings": system.public_settings(saved),
                                   "tools": tools.status(saved, check_converter=True)})
        except Exception:  # never leave the page without an answer; the details go to the log
            log.exception("POST %s failed", path)
            return self._error(f"Something went wrong. Details: {system.LOG_FILE}", 500)
        return self._error("Not found", 404)

    def _found(self, body: dict) -> None:
        """Models already on the disk: in the output folder, and in the folder chosen with Look in…"""
        folders = [str(body.get("dir") or "").strip()]
        extra = str(body.get("extra") or "").strip()
        if extra:
            folders.append(extra)
            system.save_settings({"model_dir": extra})
        found, seen, complete = [], set(), True
        for d in folders:
            if not d or not Path(os.path.expanduser(d)).is_absolute():
                continue
            r = finder.find(d)
            complete = complete and r["complete"]
            for f in r["found"]:
                if f["path"] not in seen:
                    seen.add(f["path"])
                    found.append({**f, "root": r["root"]})
        return self._json({"found": found, "complete": complete})

    def _inspect(self, body: dict) -> None:
        source = str(body.get("source") or "")
        saved = str(body.get("saved") or "").strip()
        info = finder.saved_model(saved, source) if saved else None   # a saved job: no need to ask Hugging Face
        if info is not None:
            self._remember(source, info)
            return self._json({"model": info.to_dict(), "presets": presets.as_dicts(info.params), "free": None,
                               "from_saved": True})
        try:
            info = modelinfo.inspect(source, system.load_settings().get("hf_token") or None)
        except modelinfo.GatedError as e:
            return self._json({"error": str(e), "code": "gated", "repo": e.repo_id, "access": e.access}, 400)
        except modelinfo.InspectError as e:
            return self._error(str(e))
        except OSError as e:
            return self._error(f"Could not read it: {e.strerror or e}")
        self._remember(source, info)
        return self._json({"model": info.to_dict(), "presets": presets.as_dicts(info.params),
                           "free": system.free_disk(source) if info.kind != "hf" else None})

    def _remember(self, source: str, info: "modelinfo.ModelInfo") -> None:
        remembered = self.state.last_info
        remembered.pop(source.strip(), None)
        remembered[source.strip()] = info
        while len(remembered) > MAX_REMEMBERED:
            remembered.pop(next(iter(remembered)))

    def _hf_token(self, body: dict) -> None:
        """Save a Hugging Face token after Hugging Face accepts it; an empty one signs out."""
        token = str(body.get("token") or "").strip()
        if not token:
            system.save_settings({"hf_token": "", "hf_user": ""})
            return self._json({"user": None})
        try:
            from huggingface_hub import HfApi
            who = HfApi().whoami(token=token)
        except Exception as e:
            log.info("Hugging Face token refused: %s", type(e).__name__)
            return self._error("Hugging Face did not accept this token. Check it, and that it can read.")
        user = str(who.get("name") or "")
        system.save_settings({"hf_token": token, "hf_user": user})
        return self._json({"user": user})

    def _plan_job(self, body: dict) -> "jobs.Job | None":
        """The job these settings would start (not started), when its model was inspected and a folder is set."""
        opts = jobs.Options.from_dict(body)
        info = self.state.last_info.get(opts.source)
        if info is None or not opts.output_dir or not Path(opts.output_dir).expanduser().is_absolute():
            return None
        return jobs.Job(opts, info, system.load_settings(), demo=self.state.demo)

    def _saved(self, body: dict) -> None:
        """What an earlier run of this model, into this folder, left to carry on from."""
        job = self._plan_job(body)
        return self._json({"saved": job.saved_summary() if job else None})

    def _discard(self, body: dict) -> None:
        job = self._plan_job(body)
        if job is None:
            return self._error("Nothing saved for this model and folder.")
        running = self.state.job
        if running and running.state == "running" and running.work_dir == job.work_dir:
            return self._error("This model is being quantized now.", 409)
        if job.work_dir.name.startswith(".enkefalos-work-") and job.work_dir.is_dir():
            shutil.rmtree(job.work_dir, ignore_errors=True)
        return self._json({"ok": True})

    def _resume(self) -> None:
        """Start the paused job again: it carries on from what it saved."""
        job = self.state.job
        if job and job.state == "paused":
            body, info = dict(job.options.__dict__), job.info
        else:
            rec = jobs.read_paused()
            if not rec:
                return self._error("Nothing is paused.", 404)
            body = rec["options"]
            try:
                info = jobs.model_from_dict(rec["model"])
            except TypeError:
                jobs.clear_paused()
                return self._error("The paused job could not be read. Start it again from the setup page.")
        self.state.last_info[info.source] = info
        return self._start(body)

    def _discard_paused(self) -> None:
        """Forget the paused job and remove what it saved."""
        with self.state.lock:
            rec = jobs.read_paused()
            job = self.state.job
            if job and job.state == "running":
                return self._error("A job is running.", 409)
            if job and job.state == "paused":
                self.state.job = None
            jobs.clear_paused()
            if rec:
                wd = Path(rec["work_dir"])
                if wd.name.startswith(".enkefalos-work-") and wd.is_dir():
                    shutil.rmtree(wd, ignore_errors=True)
            return self._json({"ok": True})

    def _start(self, body: dict) -> None:
        with self.state.lock:
            if self.state.job and self.state.job.state == "running":
                return self._error("A job is already running.", 409)
            opts = jobs.Options.from_dict(body)
            info = self.state.last_info.get(opts.source)
            settings = system.load_settings()
            if info is None:
                try:
                    info = modelinfo.inspect(opts.source, settings.get("hf_token") or None)
                except modelinfo.InspectError as e:
                    return self._error(str(e))
            if info.access != "ok":
                return self._error("Get access to this model on Hugging Face first.")
            job = jobs.Job(opts, info, settings, demo=self.state.demo)
            try:
                job.check()
            except jobs.JobError as e:
                return self._error(str(e))
            system.save_settings({"last_output": opts.output_dir})
            self.state.job = job
            job.start()
            return self._json({"job": job.snapshot()})


def serve(port: int = 8765, demo: bool = False) -> tuple[ThreadingHTTPServer, int]:
    state = State(demo=demo)
    last_error: OSError | None = None
    for p in range(port, port + 20):
        handler = type("BoundHandler", (Handler,), {"state": state, "port": p})
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), handler)
            httpd.daemon_threads = True
            return httpd, p
        except OSError as e:
            last_error = e
    raise OSError(f"No free port from {port}: {last_error}")
