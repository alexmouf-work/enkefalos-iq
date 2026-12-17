"""Find models already on the disk in a folder: jobs the app saved, model folders, and GGUF files.

It reads only folder listings, file sizes and small JSON files, never the weights, and it stops after a few seconds
or a few hundred folders, so a large folder cannot hold up the page.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import modelinfo

WORK_PREFIXES = (".enkefalos-work-", ".quantizer-work-")   # this app's working folders, new and old names
CHECKPOINT = "progress.json"
MAX_DEPTH = 3
MAX_FOLDERS = 400
MAX_SECONDS = 4.0
SHARD = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
STAGE_TITLES = {"download": "Download", "convert": "Convert to GGUF", "copy": "Smaller copy",
                "imatrix": "Measure importance", "quantize": "Quantize"}


def _files(folder: Path) -> list[os.DirEntry]:
    try:
        return [e for e in os.scandir(folder)]
    except OSError:
        return []


def _size(e: os.DirEntry) -> int:
    try:
        return e.stat().st_size
    except OSError:
        return 0


def model_folder(folder: Path) -> dict | None:
    """A Hugging Face style folder (config.json and .safetensors files), and whether all its files are there."""
    entries = _files(folder)
    names = {e.name for e in entries}
    shards = [e for e in entries if e.is_file() and e.name.endswith(".safetensors")]
    if "config.json" not in names or not shards:
        return None
    missing: list[str] = []
    index = folder / "model.safetensors.index.json"
    if index.is_file():
        try:
            wanted = set(json.loads(index.read_text(encoding="utf-8")).get("weight_map", {}).values())
            missing = sorted(w for w in wanted if w not in names)
        except (OSError, ValueError, AttributeError):
            pass
    partial = [e.name for e in entries if e.name.endswith((".incomplete", ".part"))]
    return {"files": len(shards), "bytes": sum(_size(e) for e in shards), "complete": not missing and not partial,
            "missing": len(missing)}


def _arch(folder: Path) -> str | None:
    try:
        c = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        a = c.get("architectures") or []
        return a[0] if a else c.get("model_type")
    except (OSError, ValueError, AttributeError):
        return None


def work_folder(folder: Path) -> dict | None:
    """A job this app saved: what it is, what is done, and what comes next."""
    try:
        data = json.loads((folder / CHECKPOINT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    download = folder / "download"
    dl = model_folder(download) if download.is_dir() else None
    if not isinstance(data, dict) or not data.get("source"):
        if dl:   # an older working folder without saved progress: its download can still be used as a folder
            return {"kind": "folder", "path": str(download), "name": folder.name, "arch": _arch(download), **dl}
        return None
    stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
    done = [k for k in ("download", "convert", "copy", "imatrix") if isinstance(stages.get(k), dict)
            and stages[k].get("done")]
    total = 0
    for dp, _, fs in os.walk(folder):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    last = data.get("last") if isinstance(data.get("last"), dict) else None
    return {
        "kind": "saved", "source": str(data["source"]), "name": str(data.get("name") or folder.name),
        "path": str(folder), "done": done, "done_titles": [STAGE_TITLES[k] for k in done],
        "downloaded": "download" in done or "convert" in done, "bytes": total,
        "last": {"state": last.get("state"), "title": last.get("title")} if last else None,
        "updated": data.get("updated"), "model": data.get("model") if isinstance(data.get("model"), dict) else None,
    }


def find(root: str | Path, max_depth: int = MAX_DEPTH, max_folders: int = MAX_FOLDERS,
         max_seconds: float = MAX_SECONDS) -> dict:
    """Models in root and its subfolders (to max_depth). Saved jobs first, then folders, then GGUF files."""
    # as given, made absolute: resolve() would swap a mapped drive letter for its network path
    root = Path(os.path.abspath(os.path.expanduser(str(root)))) if root else None
    if not root or not root.is_dir():
        return {"root": str(root) if root else "", "found": [], "complete": True}
    found: list[dict] = []
    seen = 0
    end = time.monotonic() + max_seconds
    stack = [(root, 0)]
    cut = False
    while stack:
        folder, depth = stack.pop()
        seen += 1
        if seen > max_folders or time.monotonic() > end:
            cut = True
            break
        if folder.name.startswith(WORK_PREFIXES):
            w = work_folder(folder)
            if w:
                found.append(w)
            continue                                   # its files belong to the job, not listed on their own
        m = model_folder(folder)
        if m:
            found.append({"kind": "folder", "path": str(folder), "name": folder.name, "arch": _arch(folder), **m})
        for e in _files(folder):
            if e.is_file() and e.name.lower().endswith(".gguf"):
                s = SHARD.search(e.name)
                if s and s.group(1) != "00001":
                    continue
                size = _size(e)
                if s:
                    count = int(s.group(2))
                    base = e.name[: s.start()]
                    size = sum(_size(x) for x in _files(folder)
                               if x.name.startswith(base) and SHARD.search(x.name))
                    parts = sum(1 for x in _files(folder) if x.name.startswith(base) and SHARD.search(x.name))
                    complete = parts == count
                else:
                    complete = True
                found.append({"kind": "gguf", "path": e.path, "name": e.name[:-5], "bytes": size,
                              "complete": complete})
            elif e.is_dir(follow_symlinks=False) and depth < max_depth:
                hidden = e.name.startswith(".") and not e.name.startswith(WORK_PREFIXES)
                if not hidden and e.name not in ("__pycache__", "node_modules"):
                    stack.append((Path(e.path), depth + 1))
    order = {"saved": 0, "folder": 1, "gguf": 2}
    found.sort(key=lambda f: (order[f["kind"]], -(f.get("updated") or 0), f["name"].lower()))
    return {"root": str(root), "found": found, "complete": not cut}


def saved_model(work_dir: str | Path, source: str) -> modelinfo.ModelInfo | None:
    """The model of a saved Hugging Face job, without asking Hugging Face: from what the job saved, else from its
    finished download. None when neither is there."""
    folder = Path(work_dir)
    if not folder.name.startswith(WORK_PREFIXES):
        return None
    try:
        data = json.loads((folder / CHECKPOINT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or str(data.get("source", "")).strip() != source.strip():
        return None
    m = data.get("model")
    if isinstance(m, dict):
        names = set(modelinfo.ModelInfo.__dataclass_fields__)
        try:
            return modelinfo.ModelInfo(**{k: v for k, v in m.items() if k in names})
        except TypeError:
            pass
    stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
    dl = folder / "download"
    if isinstance(stages.get("download"), dict) and stages["download"].get("done") and dl.is_dir():
        try:
            info = modelinfo.inspect_safetensors_dir(dl)
        except (modelinfo.InspectError, OSError):
            return None
        info.kind, info.source = "hf", source.strip()
        info.name = str(data.get("name") or info.name)
        return info
    return None
