"""The models this computer has: GGUF files in the models folder and in the Quantize output folder."""

from __future__ import annotations

from pathlib import Path

from .. import modelinfo

_cache: dict[str, tuple[float, dict | None]] = {}


def describe(path: Path) -> dict | None:
    key = str(path)
    mtime = path.stat().st_mtime
    hit = _cache.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    info = None
    try:
        g = modelinfo.read_gguf(path)
        meta = g["meta"]
        arch = meta.get("general.architecture")
        kind = meta.get("general.type", "model")
        if arch and kind in ("model", None) and "clip" not in str(arch):
            shards = modelinfo.gguf_shards(path)
            size = sum(s.stat().st_size for s in shards)
            by_type: dict[int, int] = {}
            params = 0
            for s in shards:
                for _, n, t in (g if s == path else modelinfo.read_gguf(s))["tensors"]:
                    params += n
                    by_type[t] = by_type.get(t, 0) + n
            main = max(by_type, key=by_type.get) if by_type else 0
            info = {"path": str(path), "file": path.name, "name": meta.get("general.name") or path.stem,
                    "architecture": arch, "bytes": size, "params": params,
                    "precision": modelinfo.GGML_NAMES.get(main, f"type {main}"),
                    "context": meta.get(f"{arch}.context_length"), "parts": len(shards)}
    except (modelinfo.InspectError, OSError, ValueError, KeyError):
        info = None
    _cache[key] = (mtime, info)
    return info


def scan(folders: list[str], extra: list[str] = ()) -> list[dict]:
    seen, out = set(), []
    paths: list[Path] = []
    for f in folders:
        if not f:
            continue
        d = Path(f).expanduser()
        if d.is_dir():
            paths += sorted(d.glob("*.gguf")) + sorted(d.glob("*/*.gguf"))
    paths += [Path(p) for p in extra if p and Path(p).is_file()]
    for p in paths:
        m = modelinfo.SHARD.search(p.name)
        if m and int(m.group(1)) != 1:
            continue
        if "mmproj" in p.name.lower() or "imatrix" in p.name.lower():
            continue
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        info = describe(p)
        if info:
            out.append(info)
    return sorted(out, key=lambda m: m["name"].lower())
