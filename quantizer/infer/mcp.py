"""MCP servers over stdio: the same tool servers Claude Desktop, Claude Code and Codex can use.

Settings hold them as JSON: {"name": {"command": "npx", "args": ["-y", "pkg"], "env": {"KEY": "value"}}}.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from collections import deque

from .. import __version__

log = logging.getLogger("quantizer.mcp")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROTOCOL = "2025-06-18"


class MCPError(Exception):
    pass


def parse_config(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise MCPError(f"The MCP settings are not valid JSON: {e}")
    if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
        data = data["mcpServers"]  # Claude Desktop's file shape
    if not isinstance(data, dict):
        raise MCPError("The MCP settings must be an object of servers.")
    out = {}
    for name, cfg in data.items():
        if not isinstance(cfg, dict) or not cfg.get("command"):
            raise MCPError(f"Server {name} needs a command.")
        out[str(name)] = {"command": str(cfg["command"]), "args": [str(a) for a in cfg.get("args") or []],
                          "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
                          "disabled": bool(cfg.get("disabled"))}
    return out


def tool_name(server: str, tool: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{server}__{tool}")[:64]


class Server:
    def __init__(self, name: str, cfg: dict) -> None:
        self.name, self.cfg = name, cfg
        self.proc: subprocess.Popen | None = None
        self.next_id = 0
        self.pending: dict[int, queue.Queue] = {}
        self.lock = threading.Lock()
        self.tools: list[dict] = []
        self.error = ""
        self.stderr: deque[str] = deque(maxlen=30)

    def start(self) -> None:
        cmd = self.cfg["command"]
        exe = shutil.which(cmd) or cmd
        args = [exe, *self.cfg["args"]]
        if sys.platform == "win32" and exe.lower().endswith((".cmd", ".bat")):
            args = ["cmd", "/c", *args]
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         env={**os.environ, **self.cfg["env"]}, creationflags=NO_WINDOW)
        except OSError as e:
            raise MCPError(f"Could not start {self.name}: {e}")
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        self.call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "quantizer", "version": __version__}}, timeout=60)
        self.notify("notifications/initialized")
        tools, cursor = [], None
        while True:
            res = self.call("tools/list", {"cursor": cursor} if cursor else {}, timeout=60)
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                break
        self.tools = tools

    def _send(self, msg: dict) -> None:
        if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
            raise MCPError(f"{self.name} is not running.")
        with self.lock:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            self.proc.stdin.flush()

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def call(self, method: str, params: dict, timeout: float = 300) -> dict:
        with self.lock:
            self.next_id += 1
            rid = self.next_id
            q: queue.Queue = queue.Queue()
            self.pending[rid] = q
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            msg = q.get(timeout=timeout)
        except queue.Empty:
            raise MCPError(f"{self.name} did not answer {method} in time.")
        finally:
            self.pending.pop(rid, None)
        if "error" in msg:
            raise MCPError(str(msg["error"].get("message") or msg["error"]))
        return msg.get("result") or {}

    def _read(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                q = self.pending.get(msg["id"])
                if q:
                    q.put(msg)
            elif "id" in msg and "method" in msg:  # a request from the server: we offer none of these
                try:
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Not supported"}})
                except MCPError:
                    pass
        for q in list(self.pending.values()):
            q.put({"error": {"message": f"{self.name} stopped."}})

    def _read_err(self) -> None:
        assert self.proc and self.proc.stderr
        for line in self.proc.stderr:
            self.stderr.append(line.decode("utf-8", "replace").rstrip())

    def stop(self) -> None:
        p = self.proc
        if not p:
            return
        if p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                if f:
                    f.close()
            except OSError:
                pass


class MCP:
    """All configured servers. Started on first use; started again when the settings change."""

    def __init__(self) -> None:
        self.servers: dict[str, Server] = {}
        self.config_text: str | None = None
        self.lock = threading.Lock()

    def sync(self, text: str) -> None:
        with self.lock:
            if text == self.config_text:
                return
            self.stop_all()
            self.config_text = text
            try:
                cfg = parse_config(text)
            except MCPError as e:
                log.error("%s", e)
                return
            for name, c in cfg.items():
                if c["disabled"]:
                    continue
                s = Server(name, c)
                self.servers[name] = s
                try:
                    s.start()
                    log.info("MCP %s: %d tools", name, len(s.tools))
                except MCPError as e:
                    s.error = str(e)
                    log.error("MCP %s: %s", name, e)
                    s.stop()

    def status(self) -> list[dict]:
        return [{"name": n, "tools": [t.get("name") for t in s.tools], "error": s.error or
                 ("" if s.proc and s.proc.poll() is None else "Not running")} for n, s in self.servers.items()]

    def definitions(self) -> list[tuple[str, str, str, dict]]:
        """(exposed name, server, tool, OpenAI-style definition) for every running tool."""
        out = []
        for n, s in self.servers.items():
            if s.error:
                continue
            for t in s.tools:
                name = tool_name(n, t["name"])
                desc = (t.get("description") or "")[:1024]
                params = t.get("inputSchema") or {"type": "object", "properties": {}}
                out.append((name, n, t["name"], {"type": "function", "function": {
                    "name": name, "description": f"[{n}] {desc}", "parameters": params}}))
        return out

    def call(self, server: str, tool: str, args: dict) -> str:
        s = self.servers.get(server)
        if not s:
            raise MCPError(f"MCP server {server} is not running.")
        res = s.call("tools/call", {"name": tool, "arguments": args})
        parts = []
        for c in res.get("content") or []:
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif c.get("type") == "resource":
                parts.append(json.dumps(c.get("resource"))[:4000])
            else:
                parts.append(f"[{c.get('type')} content]")
        if res.get("structuredContent") and not parts:
            parts.append(json.dumps(res["structuredContent"])[:20000])
        text = "\n".join(parts) or "(no output)"
        return ("Error: " + text) if res.get("isError") else text

    def stop_all(self) -> None:
        for s in self.servers.values():
            s.stop()
        self.servers = {}
