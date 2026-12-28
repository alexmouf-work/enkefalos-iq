"""One sd-server (stable-diffusion.cpp) at a time, on 127.0.0.1 with a fresh key: only this app can talk to it.

The server starts with no model. Each generation names its recipe and files, and the server loads them, so one
server serves every model set. It keeps loaded weights for the next generation.
"""

from __future__ import annotations

import ctypes
import http.client
import json
import logging
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .. import bundle, system
from . import ffmpeg as ffmpegmod

log = logging.getLogger("quantizer.create")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXE = ".exe" if sys.platform == "win32" else ""
PROGRAM = "sd-server"
START_WAIT = 120
DLL_NOT_FOUND = 0xC0000135     # Windows exit code: a DLL the program links to is missing
NO_NVIDIA = ("This engine is the CUDA build: it needs an NVIDIA graphics card and its driver, and nvcuda.dll was not "
             "found. Install the NVIDIA driver, or set the folder of a CPU build of stable-diffusion.cpp in Settings.")
NO_DLL = ("sd-server could not start: a DLL it needs is missing. Reinstall the app, or install the Microsoft Visual C++ "
          "Redistributable (x64).")


class EngineError(Exception):
    """The image and video engine cannot do what was asked, with a reason to show the user."""


def candidates(settings: dict) -> list[Path]:
    out = []
    for v in (settings.get("sd_bin"), os.environ.get("QUANTIZER_SD_BIN")):
        if v:
            out.append(Path(v))
    for base in (bundle.INSTALL / "stable-diffusion.cpp", bundle.ROOT / "tools" / "stable-diffusion.cpp"):
        out += [base / "bin", base, base / "build" / "bin", base / "build" / "bin" / "Release"]
    found = shutil.which(PROGRAM)
    if found:
        out.append(Path(found).parent)
    return out


def find(settings: dict) -> Path | None:
    """The sd-server program, or None."""
    for d in candidates(settings):
        p = d / f"{PROGRAM}{EXE}"
        if p.is_file():
            return p
    return None


def needs_nvidia(prog: Path) -> bool:
    """The CUDA build links to the NVIDIA driver (nvcuda.dll); it ships with the CUDA runtime beside it."""
    return any(prog.parent.glob("cudart64_*.dll"))


def nvidia_driver() -> bool | None:
    """Whether the NVIDIA driver is installed; None when this is not Windows."""
    if sys.platform != "win32":
        return None
    return (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvcuda.dll").is_file()


def missing_driver(prog: Path | None) -> bool:
    return bool(prog) and needs_nvidia(prog) and nvidia_driver() is False


def stop_reason(prog: Path, code: int | None, tail: list[str]) -> str:
    if code is not None and code & 0xFFFFFFFF == DLL_NOT_FOUND:
        return NO_NVIDIA if missing_driver(prog) else NO_DLL
    return "sd-server stopped: " + (" | ".join(tail) or f"exit code {code}")


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


def process_read_bytes(proc: subprocess.Popen) -> int | None:
    """Bytes the process has read from files so far, as the operating system counts them; None if unknown.

    Windows: GetProcessIoCounters' ReadTransferCount. Linux: rchar in /proc/<pid>/io. Reads served from the
    file cache count too: this measures what the program read, not what the disk did."""
    try:
        if sys.platform == "win32":
            c = _IoCounters()
            ok = ctypes.windll.kernel32.GetProcessIoCounters(ctypes.c_void_p(int(proc._handle)), ctypes.byref(c))  # type: ignore[attr-defined]
            return int(c.ReadTransferCount) if ok else None
        if sys.platform.startswith("linux"):
            for line in Path(f"/proc/{proc.pid}/io").read_text().splitlines():
                if line.startswith("rchar:"):
                    return int(line.split()[1])
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _end(p: subprocess.Popen, grace: float) -> None:
    """Ask the process to exit; kill it after grace seconds."""
    try:
        if sys.platform == "win32":
            p.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        else:
            p.terminate()
        p.wait(timeout=grace)
    except (OSError, subprocess.TimeoutExpired):
        try:
            p.kill()
            p.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Engine:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.key = ""
        self.state = "idle"        # idle, starting, ready, failed
        self.error = ""
        self.model_dir = ""
        self.args = ""
        self.ffmpeg: str | None = None
        self.program = ""
        self.log: deque[str] = deque(maxlen=300)
        self.aborting = threading.Event()

    def snapshot(self) -> dict:
        return {"state": self.state, "error": self.error, "model_dir": self.model_dir}

    # ---- start and stop -------------------------------------------------------------------------------

    def ensure(self, settings: dict, model_dir: str) -> None:
        """Have a server running for this models folder; start one if not. Blocks until it answers."""
        prog = find(settings)
        if not prog:
            raise EngineError("stable-diffusion.cpp was not found. Set its programs folder in Settings.")
        if missing_driver(prog):
            raise EngineError(NO_NVIDIA)
        args = str(settings.get("sd_args") or "").strip()
        with self.lock:
            same = (self.proc and self.proc.poll() is None and self.state == "ready" and self.model_dir == model_dir
                    and self.args == args and self.program == str(prog) and self.ffmpeg == ffmpegmod.find())
            if same:
                return
            self.aborting.clear()
            self._start(prog, model_dir, args)
            proc = self.proc
            deadline = time.monotonic() + START_WAIT
            while True:
                if self.aborting.is_set():
                    _end(proc, 3)
                    self.state = "idle"
                    raise EngineError("Stopped.")
                if proc.poll() is not None:
                    tail = [l for l in self.log if l.strip()][-8:]
                    self._fail(stop_reason(prog, proc.returncode, tail))
                    raise EngineError(self.error)
                try:
                    code, _ = self.request("GET", "/sdcpp/v1/capabilities", timeout=3)
                    if code == 200:
                        self.state = "ready"
                        log.info("sd-server ready on port %d", self.port)
                        return
                except (OSError, http.client.HTTPException):
                    pass
                if time.monotonic() > deadline:
                    self.stop()
                    self._fail("sd-server did not start in time.")
                    raise EngineError(self.error)
                time.sleep(0.3)

    def _start(self, prog: Path, model_dir: str, args: str) -> None:
        self.stop()
        work = system.SETTINGS_DIR / "create" / "engine"
        (work / "output").mkdir(parents=True, exist_ok=True)
        Path(model_dir).mkdir(parents=True, exist_ok=True)
        self.port, self.key = free_port(), secrets.token_hex(16)
        key_file = work / "key.txt"
        key_file.write_text(self.key + "\n", encoding="utf-8")
        cmd = [str(prog), "--listen-ip", "127.0.0.1", "--listen-port", str(self.port), "--api-key-file", str(key_file),
               "--model-dir", model_dir, "--output-dir", str(work / "output"), "--no-media-view"]
        if args:
            cmd += shlex.split(args, posix=sys.platform != "win32")
        log.info("starting sd-server: %s", " ".join(cmd))
        flags = NO_WINDOW | (subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0)
        env = dict(os.environ)
        self.ffmpeg = ffmpegmod.find()      # sd-server runs it to write video with sound
        if self.ffmpeg:
            env["SD_FFMPEG_PATH"] = self.ffmpeg
        self.proc = subprocess.Popen(cmd, cwd=str(work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=flags, env=env)
        self.state, self.error = "starting", ""
        self.model_dir, self.args, self.program = model_dir, args, str(prog)
        self.log.clear()
        threading.Thread(target=self._read_log, args=(self.proc,), daemon=True).start()

    def _read_log(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self.log.append(line)
        proc.stdout.close()

    def _fail(self, message: str) -> None:
        self.state, self.error = "failed", message
        log.error("image engine failed: %s", message)

    def running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def stop(self) -> None:
        with self.lock:
            p, self.proc = self.proc, None
            if self.state != "failed":
                self.state = "idle"
        if p and p.poll() is None:
            _end(p, 10)

    def abort(self) -> None:
        """Stop the server now, also while it is starting (stop() waits for a start to finish)."""
        self.aborting.set()
        p = self.proc
        if p and p.poll() is None:
            _end(p, 3)
        if self.state != "failed":
            self.state = "idle"

    def ready(self) -> bool:
        return self.running() and self.state == "ready"

    def read_bytes(self) -> int | None:
        p = self.proc
        return process_read_bytes(p) if p and p.poll() is None else None

    # ---- requests -------------------------------------------------------------------------------------

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 60) -> tuple[int, dict]:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request(method, path, body=json.dumps(body) if body is not None else None,
                      headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read()
            try:
                return r.status, json.loads(data or b"{}")
            except ValueError:
                return r.status, {"error": data.decode("utf-8", "replace")[:300]}
        finally:
            c.close()

    def get(self, path: str, timeout: float = 60) -> dict:
        code, data = self.request("GET", path, timeout=timeout)
        if code != 200:
            raise EngineError(error_text(data) or f"sd-server answered {code}.")
        return data


def error_text(data) -> str:
    """The message in an sd-server error body, which is a string or {message, code}."""
    if not isinstance(data, dict):
        return ""
    e = data.get("error")
    if isinstance(e, dict):
        return str(e.get("message") or e.get("code") or "")
    return str(e or data.get("message") or "")
