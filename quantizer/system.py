"""The computer: memory, free disk, opening a folder, the settings file, the native file dialogs."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

SETTINGS_DIR = Path(os.environ.get("QUANTIZER_HOME", Path.home() / ".enkefalos-iq"))
SETTINGS_FILE = SETTINGS_DIR / "settings.json"
LOG_FILE = SETTINGS_DIR / "quantizer.log"


def total_ram() -> int | None:
    try:
        if sys.platform == "win32":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return int(st.ullTotalPhys)
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            return int(out.stdout.strip())
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except Exception:
        return None
    return None


_vram: list[int | None] = []


def total_vram() -> int | None:
    """Memory of the largest NVIDIA graphics card, from nvidia-smi (comes with the driver). None if unknown."""
    if _vram:
        return _vram[0]
    found = None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        mib = [int(x) for x in out.stdout.split() if x.strip().isdigit()]
        found = max(mib) * 2**20 if mib else None
    except (OSError, ValueError, subprocess.SubprocessError):
        found = None
    _vram.append(found)
    return found


def model_memory() -> int | None:
    """How big a model can be and still load: most of the RAM plus most of the graphics card.

    llama.cpp puts what fits on the card and keeps the rest in RAM. Windows and the app need some of each.
    """
    ram = total_ram()
    if not ram:
        return None
    return int(ram * 0.75 + (total_vram() or 0) * 0.85)


def free_disk(path: str | Path) -> int | None:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def open_folder(path: str | Path) -> None:
    p = Path(path)
    if p.is_file():
        p = p.parent
    if sys.platform == "win32":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


def describe() -> dict:
    return {"os": platform.system(), "ram": total_ram(), "python": sys.version.split()[0]}


SETTING_KEYS = (
    # Quantize
    "llama_bin", "llama_src", "converter_python", "last_output", "model_dir", "theme", "hf_token", "hf_user",
    # Infer: model and server
    "model", "models_dir", "ctx_size", "server_args", "temperature", "top_p", "thinking", "max_steps", "auto_compact",
    # Infer: what the model may use
    "memory_on", "chats_on", "web_on", "mcp_on", "mcp_ask", "mcp_servers", "preferences", "system_prompt", "tools_on",
    "search_provider", "brave_key", "searxng_url",
    # Create: image and video
    "sd_bin", "sd_args", "create_dir", "create_out", "create_mp4",
)
LONG_KEYS = {"mcp_servers": 20000, "preferences": 8000, "system_prompt": 20000}
SECRET_KEYS = ("brave_key", "hf_token")


def _clean(values) -> dict:
    """Keep known keys with plain values; a hand-edited or damaged file cannot break the app."""
    if not isinstance(values, dict):
        return {}
    out = {}
    for k, v in values.items():
        if k not in SETTING_KEYS:
            continue
        if isinstance(v, bool):
            v = "1" if v else "0"
        if isinstance(v, (str, int, float)):
            out[k] = str(v).strip()[:LONG_KEYS.get(k, 4096)]
    return out


def public_settings(settings: dict) -> dict:
    """Settings for the page: secrets show only whether they are set."""
    return {k: ("set" if k in SECRET_KEYS and v else v) for k, v in settings.items()}


def load_settings() -> dict:
    try:
        return _clean(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def save_settings(values: dict) -> dict:
    current = load_settings()
    current.update(_clean(values))
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


# The dialog runs in its own process: tkinter wants the main thread, and the server has none to give.
_DIALOG = r"""
import sys, tkinter as tk
from tkinter import filedialog
kind, start = sys.argv[1], sys.argv[2] or None
root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True)
if kind == 'folder':
    p = filedialog.askdirectory(initialdir=start, mustexist=False)
else:
    p = filedialog.askopenfilename(initialdir=start,
        filetypes=[('Models', '*.gguf *.safetensors'), ('Text', '*.txt'), ('All files', '*.*')])
print(p or '', end='')
"""


def pick(kind: str, start: str = "") -> str | None:
    """Show the system's folder or file dialog. Returns the path, '' when closed, None when there is none."""
    from . import bundle
    if bundle.window is not None:
        return _pick_in_window(bundle.window, kind, start)
    try:
        out = subprocess.run([bundle.python(), "-c", _DIALOG, kind, start or ""], capture_output=True, text=True,
                             timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip()


def _pick_in_window(window, kind: str, start: str) -> str | None:
    """The desktop app's own dialog, in front of its window."""
    try:
        import webview
        if kind == "folder":
            got = window.create_file_dialog(webview.FileDialog.FOLDER, directory=start or "")
        else:
            got = window.create_file_dialog(webview.FileDialog.OPEN, directory=start or "",
                                            file_types=("Models (*.gguf;*.safetensors)", "Text (*.txt)", "All files (*.*)"))
    except Exception:
        return None
    if not got:
        return ""
    return str(got[0] if isinstance(got, (list, tuple)) else got)

