"""Where the app's files are: run from the source, or installed as a desktop app (a PyInstaller build).

Installed, the app has three parts in its install folder:
- `Enkefalos IQ.exe`: the window and the server;
- `eiq-python.exe`: a small helper that runs `-c CODE` with the app's own Python, for the file dialog and downloads;
- `llama.cpp/bin` and `llama.cpp/src`: the llama.cpp programs and converter, put in by the installer.
"""

from __future__ import annotations

import sys
from pathlib import Path

from . import system

FROZEN = bool(getattr(sys, "frozen", False))

# the app's own read-only files: web/, calibration/
ROOT = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else Path(__file__).resolve().parent.parent

# the folder the app is installed in (the source folder when run from the source)
INSTALL = Path(sys.executable).resolve().parent if FROZEN else ROOT

HELPER = INSTALL / ("eiq-python.exe" if sys.platform == "win32" else "eiq-python")

# the Python environment that "Set up converter" makes for llama.cpp's converter
CONVERTER_ENV = system.SETTINGS_DIR / "converter-env"

# the desktop window, when there is one (set by desktop.py)
window = None
# called when a second copy of the app is started: bring this window to the front
on_show = None
# closes the app (for Restart now after an update); None when nothing can close it
on_quit = None


def python() -> str:
    """A Python that can run `-c CODE` with this app's packages (tkinter, huggingface_hub)."""
    return str(HELPER) if FROZEN else sys.executable


def env_python(env: Path | None = None) -> Path:
    env = env or CONVERTER_ENV
    return env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def converter_python(settings: dict) -> str | None:
    """The Python that runs llama.cpp's converter: the one set in Settings, else the converter environment, else
    (from the source only) the Python that runs the app. None when there is none."""
    chosen = str(settings.get("converter_python") or "").strip()
    if chosen:
        return chosen
    made = env_python()
    if made.is_file():
        return str(made)
    return None if FROZEN else sys.executable
