"""A stand-in for stable-diffusion.cpp's sd-server: the native job API the app uses, with no model.

Prompts steer it: "slow" takes many steps (to test cancel), "fail" fails the job, "crash" ends the server.
Every generation request is written to <output-dir>/requests.jsonl for the tests to read.
"""

import argparse
import base64
import json
import os
import shutil
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--listen-ip", default="127.0.0.1")
ap.add_argument("--listen-port", type=int, default=1234)
ap.add_argument("--api-key-file")
ap.add_argument("--model-dir", action="append", default=[])
ap.add_argument("--output-dir", default="output")
args, _unknown = ap.parse_known_args()
KEY = Path(args.api_key_file).read_text().strip() if args.api_key_file else ""
ROOT = Path(args.model_dir[0]) if args.model_dir else Path("models")
OUT = Path(args.output_dir)
FOLDERS = ("checkpoints", "diffusion_models", "text_encoders", "vae", "clip_vision", "loras")
RECIPES = [
    {"id": "qwen-image-21", "name": "Qwen Image 2.1", "slots": [{"id": "diffusion_model", "required": True},
     {"id": "llm", "required": True}, {"id": "vae", "required": False}], "defaults": {"steps": 20}},
    {"id": "wan21-i2v", "name": "Wan 2.1 I2V", "slots": [{"id": "diffusion_model", "required": True},
     {"id": "t5xxl", "required": True}, {"id": "clip_vision", "required": False}, {"id": "vae", "required": False}],
     "defaults": {"video_frames": 33, "fps": 16}},
    {"id": "ltx23-distilled", "name": "LTX 2.3 Distilled 1.1", "slots": [{"id": "diffusion_model", "required": True},
     {"id": "llm", "required": True}, {"id": "embeddings_connectors", "required": True},
     {"id": "vae", "required": False}, {"id": "audio_vae", "required": False}],
     "defaults": {"video_frames": 121, "fps": 24}},
]
JOBS: dict = {}
LOCK = threading.Lock()


def png(w: int, h: int) -> bytes:
    raw = b"".join(b"\x00" + bytes([200, 120, 40]) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def files() -> list:
    out = []
    for cat in FOLDERS:
        base = ROOT / cat
        for p in sorted(base.rglob("*")) if base.is_dir() else []:
            if p.is_file() and p.suffix in (".gguf", ".safetensors") and ".cache" not in p.parts:
                rel = p.relative_to(ROOT).as_posix()
                out.append({"id": rel, "name": p.relative_to(base).as_posix(), "category": cat})
    return out


def run(job: dict, body: dict) -> None:
    prompt = body.get("prompt", "")
    steps = 60 if "slow" in prompt else int((body.get("sample_params") or {}).get("sample_steps") or 4)
    job["status"], job["started"] = "generating", int(time.time() * 1000)
    if "load" in prompt or "stuck" in prompt:
        # as sd-server loading weights: stage "preparing", no counts, and no cancellation point. It reads the
        # diffusion model file, so the operating system counts the bytes; "stuck" never finishes loading.
        job["progress"] = {"stage": "preparing", "detail": "", "pass": 0, "completed": None, "total": None, "unit": None}
        model = ROOT / str(((body.get("model") or {}).get("models") or {}).get("diffusion_model", ""))
        with open(model, "rb") as f:
            for _ in range(10_000 if "stuck" in prompt else 12):
                if not f.read(4 << 20):
                    f.seek(0)
                time.sleep(0.1)
    job["progress"] = {"stage": "conditioning", "detail": "positive_prompt", "pass": 0, "completed": None,
                       "total": None, "unit": None}
    time.sleep(0.2)
    t_sample = time.time()
    for i in range(steps):
        if job.get("cancel"):
            job.update(status="cancelled", completed=int(time.time() * 1000),
                       error={"code": "cancelled", "message": "job cancelled by client"})
            return
        if "fail" in prompt and i == 1:
            job.update(status="failed", completed=int(time.time() * 1000),
                       error={"code": "generation_failed", "message": "out of memory (fake)"})
            return
        if "crash" in prompt and i == 1:
            os._exit(3)
        job["progress"] = {"stage": "sampling", "detail": "", "pass": 1, "completed": i + 1, "total": steps,
                           "unit": "steps", "stage_elapsed_ms": int((time.time() - t_sample) * 1000) + 50}
        job["preview"] = {"pass": 1, "step": i + 1, "total_steps": steps, "b64_json": base64.b64encode(png(4, 4)).decode()}
        time.sleep(0.15 if "slow" in prompt else 0.05)
    sound = bool(((body.get("model") or {}).get("models") or {}).get("audio_vae"))
    if job["kind"] == "vid_gen" and sound:
        # as sd-server: WebM with sound is written by FFmpeg (SD_FFMPEG_PATH or PATH); without it the job fails
        job["progress"] = {"stage": "audio_decode", "detail": "", "pass": 0, "completed": None, "total": None, "unit": None}
        time.sleep(0.1)
        ff = os.environ.get("SD_FFMPEG_PATH")   # the app always names the FFmpeg it found
        if not ff or not os.path.isfile(ff):
            job.update(status="failed", completed=int(time.time() * 1000),
                       error={"code": "generation_failed", "message": "video output format 'webm' requires FFmpeg"})
            return
    if job["kind"] == "vid_gen" and "real video" in prompt and shutil.which("ffmpeg"):
        import subprocess   # a real WebM, for tests of the MP4 conversion
        clip = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                               "testsrc=size=96x64:rate=8:duration=1", "-c:v", "libvpx-vp9", "-f", "webm", "pipe:1"],
                              capture_output=True).stdout
        job["result"] = {"output_format": "webm", "mime_type": "video/webm", "fps": 8, "frame_count": 8,
                         "b64_json": base64.b64encode(clip).decode()}
    elif job["kind"] == "vid_gen":
        job["result"] = {"output_format": "webm", "mime_type": "video/webm", "fps": body.get("fps", 16),
                         "frame_count": body.get("video_frames", 33),
                         "b64_json": base64.b64encode(b"\x1aE\xdf\xa3FAKEWEBM" + (b"+OPUS" if sound else b"") + prompt.encode()).decode()}
    else:
        job["result"] = {"output_format": "png",
                         "images": [{"index": 0, "b64_json": base64.b64encode(png(body["width"] // 64, body["height"] // 64)).decode()}]}
    job.update(status="completed", completed=int(time.time() * 1000), preview=None)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, data, code=200):
        b = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self) -> bool:
        a = self.headers.get("Authorization") or ""
        if KEY and a != f"Bearer {KEY}":
            self._json({"error": "unauthorized"}, 401)
            return False
        return True

    def do_GET(self):
        if not self._auth():
            return
        p = self.path
        if p == "/sdcpp/v1/capabilities":
            return self._json({"generation_model_selection": True})
        if p == "/sdcpp/v1/recipes":
            return self._json({"recipes": RECIPES, "errors": []})
        if p == "/sdcpp/v1/model-files":
            return self._json({"files": files(), "errors": []})
        if p.startswith("/sdcpp/v1/jobs/"):
            job = JOBS.get(p.rsplit("/", 1)[-1])
            if not job:
                return self._json({"error": "not found"}, 404)
            return self._json({k: v for k, v in job.items() if k != "cancel"})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._auth():
            return
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        p = self.path
        if p == "/sdcpp/v1/models/refresh":
            return self._json({"errors": []})
        if p in ("/sdcpp/v1/img_gen", "/sdcpp/v1/vid_gen"):
            OUT.mkdir(parents=True, exist_ok=True)
            with (OUT / "requests.jsonl").open("a") as f:
                f.write(json.dumps({"path": p, "body": body}) + "\n")
            for l in body.get("lora") or []:   # as sd-server: a path inside loras/
                if not (ROOT / "loras" / str(l.get("path"))).is_file():
                    return self._json({"error": "invalid generation parameters"}, 400)
            model = body.get("model") or {}
            for slot, fid in (model.get("models") or {}).items():
                if not (ROOT / fid).is_file():
                    return self._json({"error": f"unknown file for {slot}: {fid}", "code": "invalid_model_config"}, 400)
            slots = model.get("models") or {}
            # as sd-server with a GGUF text encoder: reference images need its vision projector
            if body.get("ref_images") and str(slots.get("llm", "")).endswith(".gguf") and "llm_vision" not in slots:
                return self._json({"error": "reference images need vision weights (llm_vision)"}, 400)
            with LOCK:
                jid = f"job_{len(JOBS) + 1:04d}"
                job = {"id": jid, "kind": p.rsplit("/", 1)[-1], "status": "queued", "created": int(time.time() * 1000),
                       "started": None, "completed": None, "queue_position": 0, "result": None, "error": None,
                       "progress": {"stage": "queued"}, "preview": None}
                JOBS[jid] = job
            threading.Thread(target=run, args=(job, body), daemon=True).start()
            return self._json({"id": jid, "kind": job["kind"], "status": "queued", "poll_url": f"/sdcpp/v1/jobs/{jid}"}, 202)
        if p.startswith("/sdcpp/v1/jobs/") and p.endswith("/cancel"):
            job = JOBS.get(p.split("/")[-2])
            if not job:
                return self._json({"error": "not found"}, 404)
            job["cancel"] = True
            return self._json({"id": job["id"], "status": job["status"], "cancel_requested": True})
        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    if (ROOT / "slow-start").exists():   # a test of stopping while the engine starts
        time.sleep(60)
    print(f"fake sd-server listening on {args.listen_ip}:{args.listen_port}", flush=True)
    sys.stdout.flush()
    ThreadingHTTPServer((args.listen_ip, args.listen_port), H).serve_forever()
