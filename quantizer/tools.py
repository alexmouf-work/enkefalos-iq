"""Find llama.cpp: its programs (llama-quantize, llama-imatrix) and its converter script."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ".exe" if sys.platform == "win32" else ""
PROGRAMS = ("llama-quantize", "llama-imatrix")


def _bin_candidates(settings: dict) -> list[Path]:
    out = []
    for v in (settings.get("llama_bin"), os.environ.get("QUANTIZER_LLAMA_BIN")):
        if v:
            out.append(Path(v))
    for base in (ROOT / "tools" / "llama.cpp", ROOT / "tools"):
        out += [base, base / "bin", base / "build" / "bin", base / "build" / "bin" / "Release"]
    found = shutil.which("llama-quantize")
    if found:
        out.append(Path(found).parent)
    return out


def _src_candidates(settings: dict) -> list[Path]:
    out = []
    for v in (settings.get("llama_src"), os.environ.get("QUANTIZER_LLAMA_SRC")):
        if v:
            out.append(Path(v))
    out += [ROOT / "tools" / "llama.cpp", ROOT / "tools" / "llama.cpp-src"]
    return out


def find_bin(settings: dict) -> Path | None:
    for d in _bin_candidates(settings):
        if all((d / f"{p}{EXE}").is_file() for p in PROGRAMS):
            return d
    return None


def find_src(settings: dict) -> Path | None:
    for d in _src_candidates(settings):
        if (d / "convert_hf_to_gguf.py").is_file():
            return d
    return None


_converter_ok: dict[str, str | None] = {}


def converter_problem(python: str = sys.executable) -> str | None:
    """None when this Python can run the converter; otherwise the missing package."""
    if python in _converter_ok:
        return _converter_ok[python]
    code = "import importlib,sys\nfor m in ('torch','numpy','sentencepiece','transformers'):\n" \
           "    try: importlib.import_module(m)\n    except Exception: print(m); sys.exit(0)\n"
    try:
        out = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=120)
        missing = out.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        missing = "python"
    _converter_ok[python] = missing
    return missing


def status(settings: dict, check_converter: bool = True) -> dict:
    b = find_bin(settings)
    s = find_src(settings)
    missing = converter_problem() if (check_converter and s) else None
    return {
        "bin": str(b) if b else None,
        "src": str(s) if s else None,
        "python": sys.executable,
        "converter_missing": missing,
        "ready_gguf": b is not None,
        "ready_convert": b is not None and s is not None and missing is None,
    }


def program(settings: dict, name: str) -> str:
    b = find_bin(settings)
    if not b:
        raise FileNotFoundError("llama.cpp's programs were not found. Set their folder in Settings.")
    return str(b / f"{name}{EXE}")


def converter(settings: dict) -> str:
    s = find_src(settings)
    if not s:
        raise FileNotFoundError("llama.cpp's converter was not found. Set the llama.cpp source folder in Settings.")
    return str(s / "convert_hf_to_gguf.py")
