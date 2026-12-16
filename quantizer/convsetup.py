"""Set up llama.cpp's converter: a private Python environment with its packages (torch, transformers and others).

The converter turns a Hugging Face model (safetensors) into GGUF. It needs a real Python with about 1 GB of
packages, so the installed app does not carry it. This makes it on request, in the settings folder:
1. find Python 3.10 or later on this computer;
2. make `converter-env` with it;
3. install the converter's requirements from the llama.cpp source folder.
"""

from __future__ import annotations

import collections
import logging
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from . import bundle, tools

log = logging.getLogger("quantizer.convsetup")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CHECK = "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')"


def find_python() -> str | None:
    """A Python 3.10 or later on this computer (not the one inside the app)."""
    tries = [["py", "-3"]] if sys.platform == "win32" else []
    tries += [["python3"], ["python"]]
    for t in tries:
        if not shutil.which(t[0]):
            continue
        try:
            out = subprocess.run([*t, "-c", _CHECK], capture_output=True, text=True, timeout=30,
                                 creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            continue
        exe = out.stdout.strip()
        # Windows' "python" can be a shortcut to the Store; it prints nothing useful and fails
        if out.returncode == 0 and exe and Path(exe).is_file():
            return exe
    return None


def requirements(src: Path) -> Path | None:
    for p in (src / "requirements" / "requirements-convert_hf_to_gguf.txt", src / "requirements.txt"):
        if p.is_file():
            return p
    return None


class Setup:
    """One set-up at a time; the page polls `snapshot()`."""

    def __init__(self) -> None:
        self.state = "idle"  # idle, running, done, failed
        self.step = ""
        self.error = ""
        self.lines: collections.deque[str] = collections.deque(maxlen=12)
        self.lock = threading.Lock()

    def snapshot(self) -> dict:
        with self.lock:
            return {"state": self.state, "step": self.step, "error": self.error, "lines": list(self.lines)}

    def start(self, settings: dict) -> dict:
        with self.lock:
            if self.state == "running":
                return self.snapshot_unlocked()
            self.state, self.step, self.error = "running", "Finding Python", ""
            self.lines.clear()
        threading.Thread(target=self._run, args=(dict(settings),), daemon=True, name="converter-setup").start()
        return self.snapshot()

    def snapshot_unlocked(self) -> dict:
        return {"state": self.state, "step": self.step, "error": self.error, "lines": list(self.lines)}

    def _say(self, step: str) -> None:
        with self.lock:
            self.step = step
        log.info("converter set-up: %s", step)

    def _fail(self, message: str) -> None:
        with self.lock:
            self.state, self.error = "failed", message
        log.warning("converter set-up failed: %s", message)

    def _exec(self, cmd: list[str]) -> bool:
        log.info("converter set-up runs: %s", " ".join(cmd))
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        except OSError as e:
            self._fail(str(e))
            return False
        assert proc.stdout
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                with self.lock:
                    self.lines.append(line[:300])
        if proc.wait() != 0:
            tail = " | ".join(list(self.lines)[-3:])
            self._fail(f"Step failed: {tail}" if tail else f"Step failed with code {proc.returncode}.")
            return False
        return True

    def _run(self, settings: dict) -> None:
        try:
            src = tools.find_src(settings)
            req = requirements(src) if src else None
            if not req:
                return self._fail("The llama.cpp converter was not found. Set the llama.cpp source folder first.")
            py = find_python()
            if not py:
                return self._fail("Python 3.10 or later was not found. Install it from python.org, then try again.")
            env = bundle.CONVERTER_ENV
            if not bundle.env_python(env).is_file():
                self._say("Making the environment")
                if env.exists():
                    shutil.rmtree(env, ignore_errors=True)
                if not self._exec([py, "-m", "venv", str(env)]):
                    return
            envpy = str(bundle.env_python(env))
            self._say("Updating pip")
            if not self._exec([envpy, "-m", "pip", "install", "--upgrade", "pip", "--disable-pip-version-check"]):
                return
            self._say("Installing packages (about 1 GB)")
            if not self._exec([envpy, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)]):
                return
            tools.forget_converter_checks()
            missing = tools.converter_problem(envpy)
            if missing:
                return self._fail(f"The environment still lacks {missing}.")
            with self.lock:
                self.state, self.step = "done", "Ready"
        except Exception as e:  # the page must hear about any failure
            log.exception("converter set-up")
            self._fail(str(e))
