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
from . import convert, ffmpeg, sets
from .engine import Engine, EngineError, error_text

log = logging.getLogger("quantizer.create")
POLL = 0.5
STOP_GRACE = 5      # seconds a job may take to reach the engine's next cancellation point before the engine is stopped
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
    mult = int(d.get("multiple") or (16 if kind == "video" else 32))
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
    sound = kind == "video" and sets.has_sound(s) and req.get("sound", True) is not False
    if sound and not ffmpeg.find():
        raise GenerateError("Video with sound needs FFmpeg. Download it with the set's files, or turn Sound off."
                            if s.get("needs_ffmpeg") else
                            "Video with sound needs FFmpeg. Put ffmpeg on the PATH, or turn Sound off.")
    r = sets.resolve(s, edit=bool(ref), sound=sound)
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
        keep.update(frames=frames, fps=fps, from_image=bool(image), sound=sound)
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
        self.stopping = False   # Stop was pressed and the job has not ended yet
        self.unloaded = False   # Stop had to end the engine, so the model loads again next time
        self.stage_started = 0.0
        self.io: dict | None = None     # {read, total, rate}: model file bytes the engine read during this job
        self.last_answer = 0.0
        self.converting = False     # the video is saved and FFmpeg is making its MP4

    def busy(self) -> bool:
        return self.state in ("starting", "running")

    def snapshot(self, with_preview: bool = True) -> dict:
        with self.lock:
            now = time.monotonic()
            out = {"state": self.state, "error": self.error, "kind": self.kind, "progress": dict(self.progress),
                   "result": self.result, "elapsed": (now - self.started) if self.started else 0,
                   "stage_elapsed": (now - self.stage_started) if self.stage_started else 0,
                   "stopping": self.stopping, "unloaded": self.unloaded, "io": self.io,
                   "silent": (now - self.last_answer) if self.busy() and self.job_id and self.last_answer else 0}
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
            self.started = self.stage_started = time.monotonic()
            self.stopping = self.unloaded = False
            self.io, self.last_answer = None, 0.0
            self.cancelled.clear()
        total = model_bytes(body, model_dir)
        self.thread = threading.Thread(target=self._run, args=(endpoint, body, keep, settings, model_dir, out_dir, total),
                                       daemon=True, name="create-generate")
        self.thread.start()
        return self.snapshot()

    def cancel(self) -> None:
        """Stop the generation. The engine stops a job at its next cancellation point; a job that has not stopped
        after STOP_GRACE seconds (loading a model, or a long step) ends with the engine, which then loads the
        model again next time."""
        if not self.busy():
            return
        self.cancelled.set()
        with self.lock:
            self.stopping = True
            if self.converting:     # the engine has finished: stop only FFmpeg, and keep the WebM
                return
        jid = self.job_id
        if jid and self.engine.running():
            try:
                self.engine.request("POST", f"/sdcpp/v1/jobs/{jid}/cancel", timeout=5)
            except OSError:
                pass
            threading.Thread(target=self._stop_watch, daemon=True, name="create-stop").start()
        else:   # starting the engine or sending the request: nothing to cancel yet
            self.engine.abort()

    def _stop_watch(self) -> None:
        end = time.monotonic() + STOP_GRACE
        while time.monotonic() < end:
            if not self.busy():
                return
            time.sleep(0.1)
        if self.busy():
            log.info("the job did not stop within %d s: stopping sd-server", STOP_GRACE)
            with self.lock:
                self.unloaded = True
            self.engine.abort()

    def _to_mp4(self, item: dict, out_dir: Path) -> dict:
        """Replace the saved WebM with its MP4, getting FFmpeg first if needed; on failure keep the WebM, with a note."""
        src = out_dir / item["file"]
        with self.lock:
            self.converting = True
        try:
            ff = ffmpeg.find()
            if not ff:
                total = ffmpeg.SOURCE["packed"]
                with self.lock:
                    self.progress = {"stage": "downloading", "detail": "ffmpeg", "completed": 0, "total": total,
                                     "unit": "bytes"}
                    self.stage_started = time.monotonic()

                def got(n: int) -> None:
                    with self.lock:
                        self.progress = dict(self.progress, completed=n)
                ff = str(ffmpeg.download(ffmpeg.own_path(), on_bytes=got, cancelled=self.cancelled))
            self._stage("converting")
            mp4 = convert.to_mp4(src, ff, self.cancelled)
            src.unlink(missing_ok=True)
            item = dict(item, file=mp4.name)
        except Exception as e:  # FFmpeg missing, a failed download or encode, or Stop
            why = "stopped" if self.cancelled.is_set() else str(e).rstrip(".")
            log.info("kept the WebM: %s", why)
            item = dict(item, note=f"Kept as WebM ({why}).")
        finally:
            with self.lock:
                self.converting = False
        _write_item(out_dir, item)
        return item

    def _stage(self, stage: str) -> None:
        with self.lock:
            self.progress, self.stage_started = {"stage": stage}, time.monotonic()

    def release(self) -> None:
        """The chat model needs the graphics card: stop any generation and the server."""
        if self.busy():
            self.cancel()
            with self.lock:
                self.error = "Stopped: the chat model needed the graphics card."
        self.engine.stop()

    def _run(self, endpoint: str, body: dict, keep: dict, settings: dict, model_dir: str, out_dir: Path,
             total: int | None = None) -> None:
        try:
            gpu.claim("create")
            if not self.engine.ready():
                self._stage("starting")
            self.engine.ensure(settings, model_dir)
            if self.cancelled.is_set():
                raise _Cancelled()
            self._stage("sending")
            base = self.engine.read_bytes()
            code, data = self.engine.request("POST", endpoint, body, timeout=120)
            if code not in (200, 202):
                raise GenerateError(error_text(data) or f"sd-server refused the request ({code}).")
            self.job_id = data.get("id")
            with self.lock:
                self.state = "running"
            if self.cancelled.is_set():
                self.cancel()
            job = self._wait(base, total)
            st = job.get("status")
            if st == "cancelled" or self.cancelled.is_set() and st != "completed":
                raise _Cancelled()
            if st != "completed":
                raise GenerateError(error_text(job) or "The generation failed.")
            item = save(job, keep, out_dir)
            if item["kind"] == "video" and item["file"].endswith(".webm") and settings.get("create_mp4", "1") != "0":
                item = self._to_mp4(item, out_dir)
            with self.lock:
                self.state, self.result = "done", item
        except _Cancelled:
            with self.lock:
                self.state = "cancelled"
        except Exception as e:
            with self.lock:
                if self.cancelled.is_set():     # stopping the engine made the request fail: that is the stop
                    self.state = "cancelled"
                elif isinstance(e, (GenerateError, EngineError)):
                    self.state, self.error = "failed", str(e)
                else:
                    log.exception("generation failed")
                    self.state, self.error = "failed", f"Something went wrong: {e}"
        finally:
            self.job_id = None
            with self.lock:
                self.stopping = False

    def _wait(self, base: int | None = None, total: int | None = None) -> dict:
        lost = 0
        self.last_answer = time.monotonic()
        last = (time.monotonic(), 0)
        rate = None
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
            self.last_answer = time.monotonic()
            if code != 200:
                raise GenerateError(error_text(job) or f"The job was lost ({code}).")
            now_read = self.engine.read_bytes()
            if base is not None and now_read is not None:
                read, t = max(0, now_read - base), time.monotonic()
                if t - last[0] >= 1:
                    cur = (read - last[1]) / (t - last[0])
                    rate = cur if rate is None else rate * 0.6 + cur * 0.4
                    last = (t, read)
                io = {"read": read, "total": total, "rate": rate}
            else:
                io = None
            with self.lock:
                self.io = io
                new = job.get("progress") or {}
                if (new.get("stage"), new.get("detail"), new.get("pass")) != (
                        self.progress.get("stage"), self.progress.get("detail"), self.progress.get("pass")):
                    self.stage_started = time.monotonic()
                self.progress = new
                pv = job.get("preview")
                if pv and pv.get("b64_json"):
                    self.preview = {"b64": pv["b64_json"], "step": pv.get("step"), "total": pv.get("total_steps")}
            if job.get("status") in ("completed", "failed", "cancelled"):
                return job


class _Cancelled(Exception):
    pass


def model_bytes(body: dict, model_dir: str) -> int | None:
    """Size of the model files a request names (the most the engine reads to load them), or None."""
    files = list(((body.get("model") or {}).get("models") or {}).values())
    files += ["loras/" + str(l.get("path")) for l in body.get("lora") or []]
    try:
        return sum((Path(model_dir) / f).stat().st_size for f in files) or None
    except OSError:
        return None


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
    _write_item(out_dir, item)
    return item


def _write_item(out_dir: Path, item: dict) -> None:
    """The settings beside the file, under the same name (stamp.json)."""
    (out_dir / (Path(item["file"]).stem + ".json")).write_text(json.dumps(item, indent=2), encoding="utf-8")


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
