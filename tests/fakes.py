"""Helpers for tests: a fake llama.cpp folder and a tiny MCP server."""

import os
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def fake_bin(folder: Path) -> Path:
    """A folder that looks like llama.cpp's programs; its llama-server is the fake one."""
    folder.mkdir(parents=True, exist_ok=True)
    exe = ".exe" if sys.platform == "win32" else ""
    for name in ("llama-quantize", "llama-imatrix"):
        (folder / f"{name}{exe}").write_text("not a real program\n")
    if sys.platform == "win32":
        raise RuntimeError("The fake llama-server needs a POSIX shell.")
    server = folder / "llama-server"
    server.write_text(f"#!/bin/sh\nexec \"{sys.executable}\" \"{HERE / 'fake_llama_server.py'}\" \"$@\"\n")
    server.chmod(server.stat().st_mode | stat.S_IEXEC)
    return folder


def fake_sd_bin(folder: Path) -> Path:
    """A folder with a fake sd-server (stable-diffusion.cpp)."""
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        raise RuntimeError("The fake sd-server needs a POSIX shell.")
    server = folder / "sd-server"
    server.write_text(f"#!/bin/sh\nexec \"{sys.executable}\" \"{HERE / 'fake_sd_server.py'}\" \"$@\"\n")
    server.chmod(server.stat().st_mode | stat.S_IEXEC)
    return folder


MCP_SERVER = r'''
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m = msg["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "echo", "version": "1"}}
    elif m == "tools/list":
        res = {"tools": [{"name": "echo", "description": "Echo text back", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]}
    elif m == "tools/call":
        res = {"content": [{"type": "text", "text": "echo: " + msg["params"]["arguments"].get("text", "")}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "no"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}), flush=True)
'''


def mcp_server(folder: Path) -> Path:
    p = folder / "echo_mcp.py"
    p.write_text(MCP_SERVER)
    return p
