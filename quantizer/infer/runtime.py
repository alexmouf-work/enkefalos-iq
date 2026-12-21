"""One llama-server at a time, on 127.0.0.1, with a fresh key: only this app can talk to it."""

from __future__ import annotations

import http.client
import json
import logging
import os
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .. import gpu, tools

log = logging.getLogger("quantizer.runtime")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RuntimeError_(Exception):
    """A model that will not load, with a reason to show the user."""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_program(settings: dict) -> str:
    b = tools.find_bin(settings)
    if not b:
        raise RuntimeError_("llama.cpp was not found. Set its programs folder in Settings.")
    p = b / f"llama-server{tools.EXE}"
    if not p.is_file():
        raise RuntimeError_(f"llama-server was not found in {b}.")
    return str(p)


class Runtime:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.model: str | None = None
        self.port = 0
        self.key = ""
        self.state = "idle"        # idle, loading, ready, failed
        self.error = ""
        self.n_ctx = 0
        self.caps: dict = {}
        self.modalities: dict = {}
        self.started = 0.0
        self.phase = ""
        self.log: deque[str] = deque(maxlen=200)
        self.ctx_setting = ""
        self.ready_event = threading.Event()

    # ---- state ------------------------------------------------------------------------------------

    def snapshot(self) -> dict:
        return {"state": self.state, "model": self.model, "error": self.error, "n_ctx": self.n_ctx,
                "tools": bool(self.caps.get("supports_tools")), "phase": self.phase,
                "elapsed": time.time() - self.started if self.started else 0}

    # ---- start and stop ---------------------------------------------------------------------------

    def ensure(self, model: str, settings: dict, on_status=None, cancelled: threading.Event | None = None) -> None:
        """Have this model loaded and ready; load it if not. Blocks until ready or failed."""
        ctx = str(settings.get("ctx_size") or "")
        with self.lock:
            same = self.model == model and self.ctx_setting == ctx and self.proc and self.proc.poll() is None
            if not same:
                gpu.claim("infer")
                self._start(model, settings)
        while True:
            if self.ready_event.wait(0.25):
                break
            if cancelled is not None and cancelled.is_set():
                return
            if on_status:
                on_status(self.phase or "Loading model")
        if self.state != "ready":
            raise RuntimeError_(self.error or "The model did not load.")

    def _start(self, model: str, settings: dict) -> None:
        self.stop()
        path = Path(model)
        if not path.is_file():
            raise RuntimeError_(f"Model not found: {model}")
        prog = server_program(settings)
        self.port, self.key = free_port(), secrets.token_hex(16)
        cmd = [prog, "-m", str(path), "--host", "127.0.0.1", "--port", str(self.port), "--api-key", self.key,
               "--no-webui", "--jinja", "-np", "1"]
        ctx = str(settings.get("ctx_size") or "").strip()
        if ctx and ctx != "0":
            cmd += ["-c", ctx]
        extra = str(settings.get("server_args") or "").strip()
        if extra:
            cmd += shlex.split(extra, posix=sys.platform != "win32")
        log.info("starting llama-server: %s", " ".join(c if c != self.key else "***" for c in cmd))
        flags = NO_WINDOW | (subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=flags, env=dict(os.environ))
        self.model, self.ctx_setting = str(path), ctx
        self.state, self.error, self.phase = "loading", "", "Starting"
        self.started, self.n_ctx, self.caps = time.time(), 0, {}
        self.log.clear()
        self.ready_event.clear()
        threading.Thread(target=self._read_log, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._wait_ready, args=(self.proc,), daemon=True).start()

    def _read_log(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            self.log.append(line)
            if proc is not self.proc:
                continue
            if "load_tensors" in line or "loading model" in line:
                self.phase = "Loading weights"
            elif "llama_context" in line or "kv_cache" in line or "KV" in line:
                self.phase = "Setting up memory"
            elif "warming up" in line:
                self.phase = "Warming up"
        proc.stdout.close()

    def _wait_ready(self, proc: subprocess.Popen) -> None:
        while proc is self.proc:
            if proc.poll() is not None:
                tail = [l for l in self.log if l.strip()][-4:]
                self._fail("llama-server stopped: " + (" | ".join(tail) or f"exit code {proc.returncode}"))
                return
            try:
                code, _ = self.request("GET", "/health", timeout=2)
                if code == 200:
                    _, props = self.request("GET", "/props", timeout=10)
                    self.n_ctx = int(props.get("default_generation_settings", {}).get("n_ctx") or 0)
                    self.caps = props.get("chat_template_caps") or {}
                    self.modalities = props.get("modalities") or {}
                    self.state, self.phase = "ready", "Ready"
                    log.info("model ready: %s, context %d", self.model, self.n_ctx)
                    self.ready_event.set()
                    return
            except (OSError, ValueError, http.client.HTTPException):
                pass
            time.sleep(0.4)

    def _fail(self, message: str) -> None:
        self.state, self.error = "failed", message
        log.error("model failed: %s", message)
        self.ready_event.set()

    def stop(self) -> None:
        with self.lock:
            p, self.proc = self.proc, None
            self.state, self.model, self.n_ctx, self.phase = "idle", None, 0, ""
            self.ready_event.set()
        if p and p.poll() is None:
            try:
                if sys.platform == "win32":
                    p.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                else:
                    p.terminate()
                p.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()

    # ---- requests ---------------------------------------------------------------------------------

    def _conn(self, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 600) -> tuple[int, dict]:
        c = self._conn(timeout)
        try:
            c.request(method, path, body=json.dumps(body) if body is not None else None,
                      headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read()
            try:
                return r.status, json.loads(data or b"{}")
            except ValueError:
                return r.status, {}
        finally:
            c.close()

    def count(self, body: dict) -> int:
        """Exact number of prompt tokens this request would use."""
        code, data = self.request("POST", "/v1/chat/completions/input_tokens", body, timeout=120)
        if code != 200:
            raise RuntimeError_(_err(data) or f"Token count failed ({code}).")
        return int(data.get("input_tokens") or 0)

    def complete(self, body: dict, timeout: float = 900) -> dict:
        code, data = self.request("POST", "/v1/chat/completions", dict(body, stream=False), timeout=timeout)
        if code != 200:
            raise RuntimeError_(_err(data) or f"The model returned error {code}.")
        return data

    def stream(self, body: dict, cancelled: threading.Event):
        """Yield each streamed chunk (a dict). Closing the connection stops the model at once."""
        c = self._conn(timeout=900)
        try:
            c.request("POST", "/v1/chat/completions",
                      body=json.dumps(dict(body, stream=True, stream_options={"include_usage": True})),
                      headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            r = c.getresponse()
            if r.status != 200:
                data = r.read()
                try:
                    msg = _err(json.loads(data))
                except ValueError:
                    msg = data.decode("utf-8", "replace")[:300]
                raise RuntimeError_(msg or f"The model returned error {r.status}.")
            while not cancelled.is_set():
                line = r.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                if "error" in chunk:
                    raise RuntimeError_(_err(chunk))
                yield chunk
        finally:
            c.close()


def _err(data: dict) -> str:
    e = data.get("error") if isinstance(data, dict) else None
    if isinstance(e, dict):
        return str(e.get("message") or "")
    return str(e or "")
