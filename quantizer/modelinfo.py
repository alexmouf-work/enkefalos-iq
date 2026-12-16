"""Read what a model is without loading it: its format, size, parameter count and precision."""

from __future__ import annotations

import json
import os
import re
import struct
from dataclasses import dataclass, asdict, field
from pathlib import Path

# ggml tensor types that hold full precision; anything else is already quantized.
FULL_PRECISION_GGML = {0: "F32", 1: "F16", 30: "BF16"}
GGML_NAMES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 6: "Q5_0", 7: "Q5_1", 8: "Q8_0", 9: "Q8_1", 10: "Q2_K",
    11: "Q3_K", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K", 15: "Q8_K", 16: "IQ2_XXS", 17: "IQ2_XS", 18: "IQ3_XXS",
    19: "IQ1_S", 20: "IQ4_NL", 21: "IQ3_S", 22: "IQ2_S", 23: "IQ4_XS", 24: "I8", 25: "I16", 26: "I32",
    27: "I64", 28: "F64", 29: "IQ1_M", 30: "BF16",
}
SAFETENSORS_BYTES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1,
                     "BOOL": 1, "F8_E4M3": 1, "F8_E5M2": 1}
SHARD = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$")
HF_ID = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")


class InspectError(Exception):
    """The source cannot be used; the message says why, for the person."""


@dataclass
class ModelInfo:
    kind: str                      # "safetensors", "gguf" or "hf"
    source: str                    # the path or the Hugging Face name, as given
    name: str                      # a short name for output files
    bytes: int                     # bytes to read (or download)
    params: int | None             # parameter count
    precision: str                 # the main stored type, e.g. BF16 or Q4_K
    quantized: bool                # already below 16 bits
    architecture: str | None = None
    files: int = 1
    notes: list[str] = field(default_factory=list)
    access: str = "ok"             # Hugging Face only: "ok", "terms" (accept them first) or "token" (sign in first)

    def to_dict(self) -> dict:
        return asdict(self)


def safe_name(text: str) -> str:
    text = re.sub(r"[^\w.-]+", "-", text).strip("-.")
    return text[:80] or "model"


# ---- safetensors ----------------------------------------------------------------------------------

def _safetensors_header(path: Path) -> dict:
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8:
            raise InspectError(f"{path.name} is not a safetensors file.")
        (n,) = struct.unpack("<Q", head)
        if n <= 0 or n > 200_000_000:
            raise InspectError(f"{path.name} is not a safetensors file.")
        return json.loads(f.read(n))


def inspect_safetensors_dir(folder: Path) -> ModelInfo:
    files = sorted(folder.glob("*.safetensors"))
    if not files:
        raise InspectError("No .safetensors files in this folder.")
    params = 0
    total = 0
    by_type: dict[str, int] = {}
    for f in files:
        total += f.stat().st_size
        for key, t in _safetensors_header(f).items():
            if key == "__metadata__":
                continue
            n = 1
            for d in t.get("shape", []):
                n *= int(d)
            params += n
            by_type[t.get("dtype", "?")] = by_type.get(t.get("dtype", "?"), 0) + n
    precision = max(by_type, key=by_type.get) if by_type else "?"
    arch = None
    notes: list[str] = []
    cfg = folder / "config.json"
    if cfg.exists():
        try:
            c = json.loads(cfg.read_text(encoding="utf-8"))
            archs = c.get("architectures") or []
            arch = archs[0] if archs else c.get("model_type")
        except (OSError, ValueError):
            notes.append("config.json could not be read.")
    else:
        notes.append("No config.json: the converter needs it.")
    quantized = precision not in ("F32", "F16", "BF16", "F64")
    if quantized:
        notes.append(f"Stored as {precision}. The converter may not read it.")
    return ModelInfo("safetensors", str(folder), safe_name(folder.name), total, params, precision, quantized,
                     arch, len(files), notes)


# ---- GGUF -----------------------------------------------------------------------------------------

class _Reader:
    def __init__(self, f):
        self.f = f

    def take(self, fmt: str):
        size = struct.calcsize(fmt)
        data = self.f.read(size)
        if len(data) != size:
            raise InspectError("The GGUF file ends too early.")
        return struct.unpack(fmt, data)

    def u32(self) -> int:
        return self.take("<I")[0]

    def u64(self) -> int:
        return self.take("<Q")[0]

    def string(self) -> str:
        n = self.u64()
        if n > 1 << 30:
            raise InspectError("The GGUF file is damaged.")
        return self.f.read(n).decode("utf-8", errors="replace")

    _SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q",
                12: "<d"}

    def value(self, vtype: int, keep: bool = True):
        if vtype in self._SCALARS:
            return self.take(self._SCALARS[vtype])[0]
        if vtype == 8:
            return self.string()
        if vtype == 9:
            itype = self.u32()
            n = self.u64()
            if itype in self._SCALARS:  # skip numeric arrays in one seek
                size = struct.calcsize(self._SCALARS[itype]) * n
                if keep and n <= 64:
                    return [self.value(itype) for _ in range(n)]
                self.f.seek(size, os.SEEK_CUR)
                return None
            items = [self.value(itype, keep=False) for _ in range(n)]
            return items if keep and n <= 64 else None
        raise InspectError(f"Unknown value type {vtype} in the GGUF file.")


def read_gguf(path: Path) -> dict:
    """Header of one GGUF file: its metadata (short values only) and tensors (name, params, type)."""
    with open(path, "rb", buffering=1 << 20) as f:
        r = _Reader(f)
        if f.read(4) != b"GGUF":
            raise InspectError(f"{path.name} is not a GGUF file.")
        version = r.u32()
        if version < 2:
            raise InspectError("This GGUF version is too old.")
        n_tensors = r.u64()
        n_kv = r.u64()
        meta = {}
        for _ in range(n_kv):
            key = r.string()
            vtype = r.u32()
            val = r.value(vtype)
            if val is not None:
                meta[key] = val
        tensors = []
        for _ in range(n_tensors):
            name = r.string()
            dims = [r.u64() for _ in range(r.u32())]
            ttype = r.u32()
            r.u64()  # offset
            n = 1
            for d in dims:
                n *= d
            tensors.append((name, n, ttype))
    return {"meta": meta, "tensors": tensors}


def gguf_shards(path: Path) -> list[Path]:
    m = SHARD.search(path.name)
    if not m:
        return [path]
    count = int(m.group(2))
    base = path.name[: m.start()]
    shards = [path.with_name(f"{base}-{i:05d}-of-{count:05d}.gguf") for i in range(1, count + 1)]
    missing = [s.name for s in shards if not s.exists()]
    if missing:
        raise InspectError(f"Missing part: {missing[0]}")
    return shards


def inspect_gguf(path: Path) -> ModelInfo:
    shards = gguf_shards(path)
    params = 0
    total = 0
    by_type: dict[int, int] = {}
    meta: dict = {}
    for s in shards:
        total += s.stat().st_size
        g = read_gguf(s)
        meta = meta or g["meta"]
        for _, n, t in g["tensors"]:
            params += n
            by_type[t] = by_type.get(t, 0) + n
    main = max(by_type, key=by_type.get) if by_type else 0
    precision = GGML_NAMES.get(main, f"type {main}")
    quantized = main not in FULL_PRECISION_GGML
    name = meta.get("general.name") or path.stem
    first = shards[0].name
    stem = SHARD.sub("", first) if SHARD.search(first) else Path(first).stem
    notes = []
    if quantized:
        notes.append(f"Already quantized ({precision}). Quantizing again adds error; start from 16 bits if you can.")
    return ModelInfo("gguf", str(shards[0]), safe_name(stem if stem else str(name)), total, params, precision,
                     quantized, meta.get("general.architecture"), len(shards), notes)


# ---- Hugging Face ---------------------------------------------------------------------------------

class GatedError(InspectError):
    """A gated model whose details Hugging Face will not show yet: the page offers the steps to get access."""

    def __init__(self, repo_id: str, access: str) -> None:
        super().__init__("This model is gated.")
        self.repo_id, self.access = repo_id, access


def _has_token(token: str | None) -> bool:
    if token:
        return True
    try:
        from huggingface_hub import get_token
        return bool(get_token())
    except Exception:
        return False


def inspect_hf(repo_id: str, token: str | None = None) -> ModelInfo:
    """token: the one from Settings; without it, huggingface_hub uses HF_TOKEN or an `hf auth login` token."""
    try:
        from huggingface_hub import HfApi
        from huggingface_hub.utils import GatedRepoError, RepositoryNotFoundError
    except ImportError as e:  # pragma: no cover - depends on the install
        raise InspectError("Hugging Face downloads need huggingface_hub: pip install huggingface_hub") from e
    api = HfApi(token=token or None)
    need = "terms" if _has_token(token) else "token"
    try:
        info = api.model_info(repo_id, files_metadata=True)
    except GatedRepoError as e:
        raise GatedError(repo_id, need) from e
    except RepositoryNotFoundError as e:
        raise InspectError("No model with this name, or it is private. Check the name, or add your Hugging Face "
                           "token in Settings.") from e
    except Exception as e:  # network and the rest
        raise InspectError(f"Could not reach Hugging Face: {e}") from e
    files = [s for s in (info.siblings or []) if s.rfilename.endswith(".safetensors")]
    if not files:
        ggufs = [s.rfilename for s in (info.siblings or []) if s.rfilename.endswith(".gguf")]
        if ggufs:
            raise InspectError("This repository holds GGUF files only. Download one and choose it as a file.")
        raise InspectError("This repository has no .safetensors files.")
    size = sum((s.size or 0) for s in files)
    params = None
    precision = "BF16"
    st = getattr(info, "safetensors", None)
    if st is not None:
        params = getattr(st, "total", None)
        p = getattr(st, "parameters", None) or {}
        if p:
            precision = max(p, key=p.get)
    arch = None
    cfg = getattr(info, "config", None) or {}
    if isinstance(cfg, dict):
        archs = cfg.get("architectures") or []
        arch = archs[0] if archs else cfg.get("model_type")
    access = "ok"
    if getattr(info, "gated", False):
        try:
            api.auth_check(repo_id)
        except GatedRepoError:
            access = need
        except Exception:  # the check itself failed: let the download say what is wrong
            pass
    return ModelInfo("hf", repo_id, safe_name(repo_id.split("/")[-1]), size, params, precision,
                     precision not in ("F32", "F16", "BF16", "F64"), arch, len(files), [], access)


def inspect(source: str, hf_token: str | None = None) -> ModelInfo:
    source = source.strip().strip('"').strip("'")
    if not source:
        raise InspectError("Choose a model.")
    p = Path(os.path.expanduser(source))
    if p.exists():
        if p.is_dir():
            ggufs = sorted(p.glob("*.gguf"))
            if not list(p.glob("*.safetensors")) and ggufs:
                raise InspectError("This folder holds GGUF files. Choose the file itself.")
            return inspect_safetensors_dir(p)
        if p.suffix.lower() == ".gguf":
            return inspect_gguf(p)
        if p.suffix.lower() == ".safetensors":
            return inspect_safetensors_dir(p.parent)
        raise InspectError("Choose a model folder, a .gguf file or a Hugging Face name.")
    if HF_ID.match(source) and not re.match(r"^[A-Za-z]:", source):
        return inspect_hf(source, hf_token)
    raise InspectError("No file or folder at this path.")
