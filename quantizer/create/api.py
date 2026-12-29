"""Create's part of the local server: model sets, downloads, image and video generation, and the gallery."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from .. import gpu, system
from . import engine as enginemod
from . import fetch, improve, sets, work

log = logging.getLogger("quantizer.create")
PREFIX = "/api/create/"


class CreateApp:
    def __init__(self) -> None:
        self.engine = enginemod.Engine()
        self.gen = work.Generator(self.engine)
        self.fetch = fetch.Fetch()
        self.improver: improve.Improver | None = None
        gpu.register("create", self.gen.release)

    def attach(self, infer) -> None:
        """Give Improve prompt Infer's chat model."""
        self.improver = improve.Improver(
            infer, lambda: "Wait for the image or video to finish." if self.gen.busy() else "")

    def improve_snapshot(self) -> dict | None:
        return self.improver.snapshot() if self.improver else None

    def settings(self) -> dict:
        return system.load_settings()

    def model_dir(self, settings: dict | None = None) -> Path:
        """The image and video models folder: as set, else beside Infer's models folder."""
        st = settings if settings is not None else self.settings()
        d = (st.get("create_dir") or "").strip()
        if d:
            return Path(os.path.expanduser(d))
        models = (st.get("models_dir") or "").strip()
        base = Path(os.path.expanduser(models)).parent if models else system.SETTINGS_DIR
        return base / "image-video-models"

    def out_dir(self, settings: dict | None = None) -> Path:
        """Where results go: as set, else Pictures\\Enkefalos IQ (the app's own folder in tests)."""
        st = settings if settings is not None else self.settings()
        d = (st.get("create_out") or "").strip()
        if d:
            return Path(os.path.expanduser(d))
        pictures = Path.home() / "Pictures"
        if not os.environ.get("QUANTIZER_HOME") and pictures.is_dir():
            return pictures / "Enkefalos IQ"
        return system.SETTINGS_DIR / "creations"

    def state(self) -> dict:
        st = self.settings()
        root = self.model_dir(st)
        prog = enginemod.find(st)
        return {
            "engine": dict(self.engine.snapshot(), found=str(prog) if prog else None,
                           no_nvidia=enginemod.missing_driver(prog)),
            "sets": [sets.status(s, root) for s in sets.all_sets()],
            "download": self.fetch.snapshot(),
            "gen": self.gen.snapshot(with_preview=False),
            "improve": self.improve_snapshot(),
            "model_dir": str(root), "out_dir": str(self.out_dir(st)), "folders": list(sets.FOLDERS),
            "vram": system.total_vram(), "ram": system.total_ram(),
            "settings": {k: st.get(k, "") for k in ("sd_bin", "sd_args", "create_dir", "create_out", "create_mp4")},
        }

    def catalog(self) -> dict:
        """Recipes and model files, as sd-server sees them, for making a custom set."""
        st = self.settings()
        root = self.model_dir(st)
        self.engine.ensure(st, str(root))
        self.engine.request("POST", "/sdcpp/v1/models/refresh", {}, timeout=60)
        recipes = self.engine.get("/sdcpp/v1/recipes").get("recipes") or []
        files = self.engine.get("/sdcpp/v1/model-files").get("files") or []
        keep = ("id", "name", "slots", "defaults", "required_any", "video_constraints", "description", "features")
        return {"recipes": [{k: r.get(k) for k in keep} for r in recipes if isinstance(r, dict)],
                "files": [{"id": f.get("id"), "name": f.get("name"), "category": f.get("category")}
                          for f in files if isinstance(f, dict) and not str(f.get("id") or "").startswith("@")]}

    def stop(self) -> None:
        if self.improver:
            self.improver.cancel()
        self.gen.cancel()
        self.fetch.cancel()
        self.engine.stop()


def handle_get(app: CreateApp, h, path: str, query: str):
    if path == "/api/create/state":
        return h._json(app.state())
    if path == "/api/create/progress":
        return h._json({"gen": app.gen.snapshot(), "download": app.fetch.snapshot(), "improve": app.improve_snapshot()})
    if path == "/api/create/gallery":
        return h._json({"items": work.gallery(app.out_dir())})
    if path == "/api/create/catalog":
        try:
            return h._json(app.catalog())
        except enginemod.EngineError as e:
            return h._error(str(e))
    if path.startswith("/api/create/media/"):
        p = work.media_path(app.out_dir(), path.rsplit("/", 1)[-1])
        if not p:
            return h._error("Not found", 404)
        return _send_file(h, p)
    return h._error("Not found", 404)


def handle_post(app: CreateApp, h, path: str, body: dict):
    try:
        return _post(app, h, path, body)
    except (fetch.FetchError, work.GenerateError, enginemod.EngineError, improve.ImproveError, ValueError) as e:
        return h._error(str(e))


def _post(app: CreateApp, h, path: str, body: dict):
    st = app.settings()
    if path == "/api/create/generate":
        s = sets.get(str(body.get("set") or ""))
        if not s:
            return h._error("Choose a model set.")
        status = sets.status(s, app.model_dir(st))
        if not status["files_ready"]:
            return h._error("This model set is missing files. Download them first.")
        if app.improver and app.improver.busy():
            return h._error("Wait for Improve prompt to finish.")
        if body.get("ref_image") and status["can_edit"] and not status["edit_ready"]:
            return h._error(f"Editing needs one more file ({status['edit_left'] / 1e9:.1f} GB). Download it first.")
        return h._json(app.gen.start(s, body, st, str(app.model_dir(st)), app.out_dir(st)))
    if path == "/api/create/improve":
        if not app.improver:
            return h._error("Improve prompt is not available.")
        return h._json(app.improver.start(str(body.get("mode") or ""), body.get("prompt"), bool(body.get("sound"))))
    if path == "/api/create/improve/cancel":
        if app.improver:
            app.improver.cancel()
        return h._json({"ok": True})
    if path == "/api/create/cancel":
        app.gen.cancel()
        return h._json({"ok": True})
    if path == "/api/create/download":
        s = sets.get(str(body.get("set") or ""))
        if not s:
            return h._error("Choose a model set.")
        return h._json(app.fetch.start(s, app.model_dir(st), st.get("hf_token") or None, edit=bool(body.get("edit"))))
    if path == "/api/create/download/cancel":
        app.fetch.cancel()
        return h._json({"ok": True})
    if path == "/api/create/sets":
        return h._json(sets.save_custom(body))
    if path == "/api/create/sets/delete":
        sets.delete_custom(str(body.get("id") or ""))
        return h._json({"ok": True})
    if path == "/api/create/delete":
        if not work.delete(app.out_dir(st), str(body.get("file") or "")):
            return h._error("Not found", 404)
        return h._json({"ok": True})
    if path == "/api/create/open":
        what = body.get("what")
        if what == "models":
            folder = app.model_dir(st)
            for f in sets.FOLDERS:
                (folder / f).mkdir(parents=True, exist_ok=True)
        else:
            folder = app.out_dir(st)
        folder.mkdir(parents=True, exist_ok=True)
        system.open_folder(folder)
        return h._json({"ok": True})
    if path == "/api/create/engine/stop":
        if app.gen.busy():
            return h._error("A generation is running. Cancel it first.")
        app.engine.stop()
        return h._json({"ok": True})
    return h._error("Not found", 404)


_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _send_file(h, p: Path) -> None:
    """A picture or video, with byte ranges so a video can be scrubbed."""
    size = p.stat().st_size
    ctype = {".png": "image/png", ".webm": "video/webm", ".webp": "image/webp", ".mp4": "video/mp4"}[p.suffix]
    start, end, code = 0, size - 1, 200
    m = _RANGE.match(h.headers.get("Range") or "")
    if m and size:
        a, b = m.groups()
        if a:
            start, end = int(a), min(int(b) if b else size - 1, size - 1)
        elif b:
            start, end = max(0, size - int(b)), size - 1
        if start > end:
            h.send_response(416)
            h.send_header("Content-Range", f"bytes */{size}")
            h.end_headers()
            return
        code = 206
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(end - start + 1))
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Content-Type-Options", "nosniff")
    if code == 206:
        h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    h.end_headers()
    with p.open("rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(1 << 20, left))
            if not chunk:
                break
            h.wfile.write(chunk)
            left -= len(chunk)
