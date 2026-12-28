"""Make an image or a video with sd-server, one at a time, and keep the results in the outputs folder.

Each result is a file (.png or .webm) and a .json beside it with the prompt and settings, so the gallery can show
and repeat it, and so it can be found and used outside the app.
"""

from __future__ import annotations

import base64
import json
import logging
import random
import re
import threading
import time
from pathlib import Path

from .. import gpu
from . import sets
from .engine import Engine, EngineError, error_text

log = logging.getLogger("quantizer.create")
POLL = 0.5
MEDIA = re.compile(r"^[A-Za-z0-9_-]{1,80}\.(png|webm|webp|mp4)$")
MAX_SIDE = 2048
MAX_FRAMES = 241


class GenerateError(Exception):
    pass


def _num(v, lo, hi, kind=int, default=None):
    if v in (None, ""):
        return default
    try:
        x = kind(float(v)) if kind is int else kind(v)
    except (TypeError, ValueError):
        raise GenerateError(f"Not a number: {v}")
    return max(lo, min(hi, x))


def _image_data(v, what: str = "start image") -> str | None:
    """A data URL or plain base64 PNG/JPEG/WebP, as sd-server accepts it."""
    if not v:
        return None
    if not isinstance(v, str) or len(v) > 40_000_000:
        raise GenerateError(f"The {what} is too large.")
    if v.startswith("data:"):
        if not re.match(r"^data:image/(png|jpeg|webp);base64,", v):
            raise GenerateError(f"The {what} must be a PNG, JPEG or WebP image.")
    return v


def lora_id(fid: str) -> str:
    """sd-server names a LoRA by its path inside loras/, not inside the models folder."""
    return fid.removeprefix("loras/")


def build_request(s: dict, req: dict) -> tuple[str, dict, dict]:
    """(endpoint, body for sd-server, settings to keep with the result) from the page's request."""
    d = dict(s.get("defaults") or {})
    prompt = str(req.get("prompt") or "").strip()
    if not prompt:
        raise GenerateError("Write a prompt.")
    kind = s["kind"]
    width = _num(req.get("width"), 64, MAX_SIDE, default=d.get("width", 1024))
    height = _num(req.get("height"), 64, MAX_SIDE, default=d.get("height", 1024))
    mult = 16 if kind == "video" else 32
    width, height = max(mult, width // mult * mult), max(mult, height // mult * mult)
    steps = _num(req.get("steps"), 1, 150, default=d.get("steps", 20))
    cfg = _num(req.get("cfg"), 0.0, 30.0, kind=float, default=d.get("cfg", 1.0))
    seed = _num(req.get("seed"), -1, 2**31 - 1, default=-1)
    if seed is None or seed < 0:
        seed = random.randint(0, 2**31 - 1)
    negative = str(req.get("negative") if req.get("negative") is not None else d.get("negative", "") or "")[:4000]
    sample = {"sample_steps": steps, "guidance": {"txt_cfg": cfg}}
    if d.get("sampler"):
        sample["sample_method"] = d["sampler"]
    if d.get("flow_shift") is not None:
        sample["flow_shift"] = d["flow_shift"]
    ref = _image_data(req.get("ref_image"), "image to change") if kind == "image" else None
    if ref and not sets.can_edit(s):
        raise GenerateError("This model set cannot edit images. Choose a Qwen-Image set.")
    r = sets.resolve(s, edit=bool(ref))
    body = {"prompt": prompt, "negative_prompt": negative, "width": width, "height": height, "seed": seed,
            "sample_params": sample, "lora": [{"path": lora_id(l["path"]), "multiplier": l["multiplier"]} for l in r["loras"]],
            "model": {"recipe": r["recipe"], "models": r["slots"]}, "preview": "proj", "preview_interval": 1}
    keep = {"prompt": prompt, "negative": negative, "width": width, "height": height, "steps": steps, "cfg": cfg,
            "seed": seed, "set": s["id"], "set_name": s["name"], "kind": kind}
    image = _image_data(req.get("init_image"))
    if kind == "video":
        frames = _num(req.get("frames"), 1, MAX_FRAMES, default=d.get("frames", 33))
        fps = _num(req.get("fps"), 1, 60, default=d.get("fps", 16))
        if s.get("needs_image") and not image:
            raise GenerateError("This model makes video from an image. Add a start image.")
        body.update(video_frames=frames, fps=fps, init_image=image, output_format="webm", output_compression=90)
        keep.update(frames=frames, fps=fps, from_image=bool(image))
        return "/sdcpp/v1/vid_gen", body, keep
    if ref:
        body["ref_images"] = [ref]
        keep["edited"] = True
    body.update(batch_count=1, output_format="png", embed_image_metadata=True)
    return "/sdcpp/v1/img_gen", body, keep


class Generator:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.lock = threading.Lock()
        self.state = "idle"     # idle, starting, running, done, failed, cancelled
        self.error = ""
        self.job_id: str | None = None
        self.kind = ""
        self.progress: dict = {}
        self.preview: dict | None = None
        self.result: dict | None = None
        self.started = 0.0
        self.cancelled = threading.Event()
        self.thread: threading.Thread | None = None

    def busy(self) -> bool:
        return self.state in ("starting", "running")

    def snapshot(self, with_preview: bool = True) -> dict:
        with self.lock:
            out = {"state": self.state, "error": self.error, "kind": self.kind, "progress": dict(self.progress),
                   "result": self.result, "elapsed": (time.monotonic() - self.started) if self.started else 0}
            if with_preview and self.preview and self.busy():
                out["preview"] = self.preview
            return out

    def start(self, s: dict, req: dict, settings: dict, model_dir: str, out_dir: Path) -> dict:
        endpoint, body, keep = build_request(s, req)
        with self.lock:
            if self.busy():
                raise GenerateError("A generation is running. Wait for it, or cancel it.")
            self.state, self.error, self.kind, self.job_id = "starting", "", s["kind"], None
            self.progress, self.preview, self.result = {"stage": "starting"}, None, None
            self.started = time.monotonic()
            self.cancelled.clear()
        self.thread = threading.Thread(target=self._run, args=(endpoint, body, keep, settings, model_dir, out_dir),
                                       daemon=True, name="create-generate")
        self.thread.start()
        return self.snapshot()

    def cancel(self) -> None:
        self.cancelled.set()
        jid = self.job_id
        if jid and self.engine.running():
            try:
                self.engine.request("POST", f"/sdcpp/v1/jobs/{jid}/cancel", timeout=10)
            except OSError:
                pass

    def release(self) -> None:
        """The chat model needs the graphics card: stop any generation and the server."""
        if self.busy():
            self.cancel()
            with self.lock:
                self.error = "Stopped: the chat model needed the graphics card."
        self.engine.stop()

    def _run(self, endpoint: str, body: dict, keep: dict, settings: dict, model_dir: str, out_dir: Path) -> None:
        try:
            gpu.claim("create")
            self.engine.ensure(settings, model_dir)
            if self.cancelled.is_set():
                raise _Cancelled()
            code, data = self.engine.request("POST", endpoint, body, timeout=120)
            if code not in (200, 202):
                raise GenerateError(error_text(data) or f"sd-server refused the request ({code}).")
            self.job_id = data.get("id")
            with self.lock:
                self.state = "running"
            if self.cancelled.is_set():
                self.cancel()
            job = self._wait()
            st = job.get("status")
            if st == "cancelled" or self.cancelled.is_set() and st != "completed":
                raise _Cancelled()
            if st != "completed":
                raise GenerateError(error_text(job) or "The generation failed.")
            item = save(job, keep, out_dir)
            with self.lock:
                self.state, self.result = "done", item
        except _Cancelled:
            with self.lock:
                self.state = "cancelled"
        except (GenerateError, EngineError) as e:
            with self.lock:
                self.state, self.error = "failed", str(e)
        except Exception as e:
            log.exception("generation failed")
            with self.lock:
                self.state, self.error = "failed", f"Something went wrong: {e}"
        finally:
            self.job_id = None

    def _wait(self) -> dict:
        lost = 0
        while True:
            time.sleep(POLL)
            if not self.engine.running():
                if self.cancelled.is_set():
                    raise _Cancelled()
                tail = [l for l in self.engine.log if l.strip()][-3:]
                raise GenerateError("sd-server stopped: " + (" | ".join(tail) or "no reason given") +
                                    ". The model may need more memory than this computer has.")
            try:
                code, job = self.engine.request("GET", f"/sdcpp/v1/jobs/{self.job_id}", timeout=30)
            except OSError:
                lost += 1
                if lost > 20:
                    raise GenerateError("sd-server stopped answering.")
                continue
            lost = 0
            if code != 200:
                raise GenerateError(error_text(job) or f"The job was lost ({code}).")
            with self.lock:
                self.progress = job.get("progress") or {}
                pv = job.get("preview")
                if pv and pv.get("b64_json"):
                    self.preview = {"b64": pv["b64_json"], "step": pv.get("step"), "total": pv.get("total_steps")}
            if job.get("status") in ("completed", "failed", "cancelled"):
                return job


class _Cancelled(Exception):
    pass


# ---- results -------------------------------------------------------------------------------------------------

def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + f"-{random.randint(0, 9999):04d}"


def save(job: dict, keep: dict, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    res = job.get("result") or {}
    if keep["kind"] == "video":
        b64 = res.get("b64_json")
        ext = {"video/webm": "webm", "image/webp": "webp", "video/mp4": "mp4"}.get(res.get("mime_type"), "webm")
        keep.update(fps=res.get("fps", keep.get("fps")), frames=res.get("frame_count", keep.get("frames")))
    else:
        imgs = res.get("images") or []
        b64 = imgs[0].get("b64_json") if imgs else None
        ext = "png"
    if not b64:
        raise GenerateError("The engine returned no picture.")
    name = f"{_stamp()}.{ext}"
    (out_dir / name).write_bytes(base64.b64decode(b64))
    ms = (job.get("completed") or 0) - (job.get("started") or 0)
    item = dict(keep, file=name, created=time.time(), seconds=round(ms / 1000, 1) if ms > 0 else None)
    (out_dir / (Path(name).stem + ".json")).write_text(json.dumps(item, indent=2), encoding="utf-8")
    return item


def gallery(out_dir: Path, limit: int = 300) -> list[dict]:
    items = []
    for j in sorted(out_dir.glob("*.json"), reverse=True)[:limit * 2]:
        try:
            item = json.loads(j.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(item, dict) and MEDIA.match(str(item.get("file") or "")) and (out_dir / item["file"]).is_file():
            items.append(item)
        if len(items) >= limit:
            break
    return items


def media_path(out_dir: Path, name: str) -> Path | None:
    if not MEDIA.match(name or ""):
        return None
    p = out_dir / name
    return p if p.is_file() else None


def delete(out_dir: Path, name: str) -> bool:
    p = media_path(out_dir, name)
    if not p:
        return False
    p.unlink()
    (out_dir / (p.stem + ".json")).unlink(missing_ok=True)
    return True
