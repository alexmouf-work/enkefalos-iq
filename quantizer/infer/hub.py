"""Infer: find GGUF models on Hugging Face and download one into the models folder.

One download at a time. It runs in its own process (cancel = stop that process), resumes a stopped file, and puts
the finished files in <models folder>/<repository name>/, where the model list finds them.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import bundle, modelinfo, procs, system

SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
QUANT = re.compile(r"(?<![A-Za-z0-9])((?:UD-)?(?:I?Q\d(?:_[A-Z0-9]+)*|BF16|F16|F32|MXFP4(?:_MOE)?|TQ\d_\d))"
                   r"(?=[-_.]|$)", re.I)
HF_ID = re.compile(r"^[\w.-]+/[\w.-]+$")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class HubError(Exception):
    pass


def _api(token: str | None):
    try:
        from huggingface_hub import HfApi
    except ImportError as e:  # pragma: no cover - depends on the install
        raise HubError("Hugging Face downloads need huggingface_hub: pip install huggingface_hub") from e
    return HfApi(token=token or None)


WAIT = 20.0   # seconds: Hugging Face may ask a busy client to wait a minute or more; the page should not hang


def _within(seconds: float, fn, *args, **kwargs):
    """fn's answer, or HubError after `seconds` (the call goes on in the background and its answer is dropped)."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn(*args, **kwargs)
        except BaseException as e:  # handed to the caller
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise HubError("Hugging Face is slow to answer, or asks to wait (too many requests). Try again in a minute."
                       " Signing in with a token (Quantize settings) raises the limit.")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def search(query: str, token: str | None = None, limit: int = 20) -> list[dict]:
    """GGUF repositories on Hugging Face that match, most downloaded first."""
    q = query.strip()
    if not q:
        return []
    try:
        found = _within(WAIT, lambda: list(_api(token).list_models(search=q, filter="gguf", sort="downloads",
                                                                   limit=limit)))
        out = []
        for m in found:
            when = getattr(m, "last_modified", None) or getattr(m, "created_at", None)
            out.append({"repo": m.id, "downloads": getattr(m, "downloads", None) or 0,
                        "likes": getattr(m, "likes", None) or 0, "updated": when.isoformat()[:10] if when else None})
        return out
    except HubError:
        raise
    except Exception as e:
        raise HubError(f"Could not reach Hugging Face: {e}") from e


def quant_of(name: str) -> str:
    base = SPLIT.sub(".gguf", name.split("/")[-1])[:-5]
    found = QUANT.findall(base)
    return found[-1].upper() if found else base


def choices(siblings: list[tuple[str, int]]) -> list[dict]:
    """The GGUF files of a repository, as things to download: one file, or all parts of a split file."""
    groups: dict[str, dict] = {}
    for name, size in siblings:
        if not name.lower().endswith(".gguf"):
            continue
        low = name.lower()
        if "mmproj" in low or "imatrix" in low or low.split("/")[-1].startswith(("mtp-", "dspark-")):
            continue                                       # helper files, not a model to talk to
        m = SPLIT.search(name)
        key = name[: m.start()] if m else name
        g = groups.setdefault(key, {"key": key, "name": key.split("/")[-1].removesuffix(".gguf"), "files": [], "sizes": {},
                                    "bytes": 0, "parts": int(m.group(2)) if m else 1,
                                    "folder": "/".join(key.split("/")[:-1])})
        g["files"].append(name)
        g["sizes"][name] = size or 0
        g["bytes"] += size or 0
    out = []
    for g in groups.values():
        g["files"].sort()
        g["complete"] = len(g["files"]) == g["parts"]
        g["quant"] = quant_of(g["files"][0])
        out.append(g)
    return sorted(out, key=lambda g: g["bytes"])


# Tables the model reads a few rows from for each token. llama.cpp maps the file, so only the rows it reads come
# into memory: such a table needs neither the graphics card nor (much) memory. Qwen 4 keeps 11-22 GB in one.
LOOKUP_TENSORS = ("per_layer_token_embd",)
HEADER_READ = 256 * 1024


def gguf_tensor_bytes(head: bytes, file_size: int) -> dict[str, int]:
    """{tensor name: bytes} from the start of a GGUF file. Raises ValueError when `head` holds less than the header
    (the first part of a model also holds its tokenizer: megabytes)."""
    pos = 0

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(head):
            raise ValueError("the header is longer than the bytes read")
        pos += n
        return head[pos - n:pos]

    def u(fmt: str):
        return struct.unpack("<" + fmt, take(struct.calcsize(fmt)))[0]

    def text() -> str:
        return take(u("Q")).decode("utf-8", "replace")

    sizes = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}

    def skip(t: int) -> object:
        if t == 8:
            return text()
        if t == 9:
            inner, n = u("I"), u("Q")
            for _ in range(n):
                skip(inner)
            return None
        return u(sizes[t])

    if take(4) != b"GGUF":
        raise ValueError("not a GGUF file")
    u("I")
    n_tensors, n_kv = u("Q"), u("Q")
    align = 32
    for _ in range(n_kv):
        k = text()
        v = skip(u("I"))
        if k == "general.alignment" and isinstance(v, int):
            align = v
    infos = []
    for _ in range(n_tensors):
        name = text()
        for _ in range(u("I")):
            u("Q")
        u("I")
        infos.append((u("Q"), name))
    start = (pos + align - 1) // align * align
    infos.sort()
    out = {}
    for i, (off, name) in enumerate(infos):
        end = infos[i + 1][0] if i + 1 < len(infos) else file_size - start
        out[name] = max(0, end - off)
    return out


def lookup_bytes(repo: str, choice: dict, token: str | None = None) -> int:
    """Bytes of lookup tables in a download choice. Only the later parts of a split file are read (a few KB of
    header each): the first part holds the tokenizer, megabytes of header. Unknown counts as 0."""
    def one(name: str) -> int:
        url = f"https://huggingface.co/{repo}/resolve/main/{name}"
        headers = {"Range": f"bytes=0-{HEADER_READ - 1}", "User-Agent": "EnkefalosIQ"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as r:
                sizes = gguf_tensor_bytes(r.read(HEADER_READ), choice["sizes"].get(name, 0))
        except Exception:
            return 0
        return sum(b for n, b in sizes.items() if n.split(".")[0] in LOOKUP_TENSORS)
    later = choice["files"][1:]
    if not later:
        return 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sum(pool.map(one, later))


def fit(size: int, vram: int | None, ram: int | None, lookup: int = 0) -> str:
    """Where a model of this size runs: 'gpu' (all on the graphics card), 'split' (card and memory), 'cpu'
    (memory only, no card found) or 'too_big'. Leaves room for the context and the system. `lookup`: bytes of
    lookup tables, read from the file as needed, so they are left out."""
    need = size - lookup + 1.5e9
    if vram and need <= vram * 0.95:
        return "gpu"
    room = (vram or 0) * 0.9 + (ram or 0) * 0.7
    if need <= room:
        return "split" if vram else "cpu"
    return "too_big"


def files(repo: str, token: str | None = None) -> dict:
    repo = repo.strip().strip("/")
    if repo.startswith("https://huggingface.co/"):
        repo = "/".join(repo.removeprefix("https://huggingface.co/").split("/")[:2])
    if not HF_ID.match(repo):
        raise HubError("Type a model name like owner/name, or search for one.")
    try:
        from huggingface_hub.utils import GatedRepoError, RepositoryNotFoundError
    except ImportError as e:  # pragma: no cover
        raise HubError("Hugging Face downloads need huggingface_hub: pip install huggingface_hub") from e
    api = _api(token)
    try:
        info = _within(WAIT, api.model_info, repo, files_metadata=True)
    except HubError:
        raise
    except GatedRepoError as e:
        raise HubError("This model is gated. Open its page on Hugging Face, accept the terms, and add your token "
                       "in Quantize's settings.") from e
    except RepositoryNotFoundError as e:
        raise HubError("No model with this name, or it is private.") from e
    except Exception as e:
        raise HubError(f"Could not reach Hugging Face: {e}") from e
    sib = [(s.rfilename, s.size or 0) for s in (info.siblings or [])]
    ch = choices(sib)
    if not ch:
        raise HubError("This repository has no GGUF files to talk to. Quantize can make one from its weights.")
    vram, ram = system.total_vram(), system.total_ram()
    def read_tables():
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(lambda c: lookup_bytes(info.id, c, token), ch))
    try:
        tables = _within(WAIT, read_tables)
    except HubError:
        tables = [0] * len(ch)                         # slow or refused: the plain estimate
    for c, lookup in zip(ch, tables):
        c["lookup"] = lookup
        c["fit"] = fit(c["bytes"], vram, ram, lookup)
    gg = getattr(info, "gguf", None) or {}
    return {"repo": info.id, "choices": ch, "params": gg.get("total") if isinstance(gg, dict) else None,
            "architecture": gg.get("architecture") if isinstance(gg, dict) else None,
            "gated": bool(getattr(info, "gated", False)), "vram": vram, "ram": ram,
            "card": f"https://huggingface.co/{info.id}"}


def target_folder(models_dir: str, repo: str) -> Path:
    return Path(os.path.expanduser(models_dir)) / modelinfo.safe_name(repo.split("/")[-1])


CODE = (
    "import sys\n"
    "from huggingface_hub import hf_hub_download\n"
    "repo, folder = sys.argv[1], sys.argv[2]\n"
    "for f in sys.argv[3:]:\n"
    "    print('file', f, flush=True)\n"
    "    hf_hub_download(repo, f, local_dir=folder)\n"
    "print('downloaded', flush=True)\n"
)


class Download:
    """The one download in progress (or the last one)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = "idle"           # idle, downloading, done, failed, cancelled
        self.repo = self.name = self.error = None
        self.folder: Path | None = None
        self.files: list[str] = []
        self.total = 0
        self.done = 0
        self.rate: float | None = None
        self.path: str | None = None   # the model file to load (the first part of a split file)
        self.sizes: dict[str, int] = {}
        self.proc: subprocess.Popen | None = None
        self.cancelled = threading.Event()
        self.started = 0.0

    def snapshot(self) -> dict:
        with self.lock:
            left = (self.total - self.done) / self.rate if self.rate and self.total > self.done else None
            return {"state": self.state, "repo": self.repo, "name": self.name, "error": self.error,
                    "folder": str(self.folder) if self.folder else None, "total": self.total, "done": self.done,
                    "rate": self.rate, "left": left, "path": self.path}

    def start(self, repo: str, choice: dict, models_dir: str, token: str | None) -> dict:
        with self.lock:
            if self.state == "downloading":
                raise HubError("A download is running. Wait for it, or cancel it.")
            folder = target_folder(models_dir, repo)
            free = system.free_disk(folder)
            need = int(choice["bytes"]) - _have(folder, choice["files"])
            if free is not None and need > free - 1e9:
                raise HubError(f"Not enough free space in {folder.parent}: it needs {need / 1e9:.1f} GB, "
                               f"{free / 1e9:.1f} GB is free.")
            self.state, self.repo, self.name, self.error = "downloading", repo, choice["name"], None
            self.folder, self.files, self.total, self.done = folder, list(choice["files"]), int(choice["bytes"]), 0
            self.sizes = {f: int((choice.get("sizes") or {}).get(f, 0)) for f in self.files}
            self.rate, self.path, self.started = None, None, time.monotonic()
            self.cancelled.clear()
        threading.Thread(target=self._run, args=(token,), daemon=True, name="hub-download").start()
        return self.snapshot()

    def cancel(self) -> None:
        self.cancelled.set()
        p = self.proc
        if p is not None:
            procs.kill_tree(p)

    def _bytes_now(self) -> int:
        """Bytes of the chosen files so far: finished files, and the parts being downloaded."""
        size = 0
        names = {Path(f).name for f in self.files}
        for f in self.files:
            for p in (self.folder / f, self.folder / Path(f).name):
                if p.is_file():
                    size += p.stat().st_size
                    break
        prefixes = {p for n in names for p in part_prefixes(n)}
        cache = self.folder / ".cache" / "huggingface" / "download"
        for dp, _, fs in os.walk(cache):
            for f in fs:
                if f.endswith(".incomplete") and any(f.startswith(p) for p in prefixes):
                    try:
                        size += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
        return size

    def _measure(self, stop: threading.Event) -> None:
        samples: list[tuple[float, int]] = []
        while not stop.wait(0.5):
            try:
                size = self._bytes_now()
            except OSError:
                continue
            now = time.monotonic()
            samples = [s for s in samples if now - s[0] <= 10] + [(now, size)]
            with self.lock:
                self.done = min(size, self.total)
                if len(samples) > 1 and samples[-1][0] - samples[0][0] >= 2 and size > samples[0][1]:
                    self.rate = (size - samples[0][1]) / (samples[-1][0] - samples[0][0])

    def _run(self, token: str | None) -> None:
        stop = threading.Event()
        watcher = threading.Thread(target=self._measure, args=(stop,), daemon=True)
        tail: list[str] = []
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            watcher.start()
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            if token:
                env["HF_TOKEN"] = token
            todo = [f for f in self.files if not _complete(self.folder, f, self.sizes.get(f))]
            self.proc = subprocess.Popen([bundle.python(), "-c", CODE, self.repo, str(self.folder), *todo],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         env=env, creationflags=NO_WINDOW, start_new_session=sys.platform != "win32",
                                         text=True, encoding="utf-8", errors="replace")
            if self.cancelled.is_set():
                procs.kill_tree(self.proc)
            for line in self.proc.stdout:
                line = line.strip()
                if line:
                    tail = (tail + [line])[-20:]
            code = self.proc.wait()
            self.proc = None
            if self.cancelled.is_set():
                with self.lock:
                    self.state = "cancelled"
                return
            if code != 0:
                why = [t for t in tail if "Error" in t or "error" in t] or tail[-3:]
                raise HubError("The download stopped: " + " / ".join(why[-3:]))
            first = self._flatten()
            with self.lock:
                self.state, self.done, self.path = "done", self.total, str(first)
        except Exception as e:
            with self.lock:
                self.state = "cancelled" if self.cancelled.is_set() else "failed"
                self.error = str(e)
        finally:
            stop.set()

    def _flatten(self) -> Path:
        """Files from a subfolder of the repository go straight into the model's folder, where the list finds them."""
        moved = []
        for f in self.files:
            src = self.folder / f
            dst = self.folder / Path(f).name
            if src != dst and src.is_file():
                os.replace(src, dst)
            moved.append(dst)
        for f in self.files:   # remove the now empty subfolders
            parts = Path(f).parts[:-1]
            for i in range(len(parts), 0, -1):
                try:
                    (self.folder / Path(*parts[:i])).rmdir()
                except OSError:
                    break
        # The download notes are only for resuming a part file. A finished download does not need them.
        shutil.rmtree(self.folder / ".cache", ignore_errors=True)
        return sorted(moved)[0]


def part_prefixes(name: str) -> tuple[str, str]:
    """How huggingface_hub starts the name of a part file for `name` in a local folder.

    Old versions: "<name>.<etag>.incomplete". Since 1.x: "<sha1 of '<name>.metadata', base64>.<etag>.incomplete",
    which keeps Windows paths short. Both are counted, so progress works with either version.
    """
    short = base64.urlsafe_b64encode(hashlib.sha1(f"{name}.metadata".encode()).digest()).decode()
    return name + ".", short + "."


def _complete(folder: Path, name: str, size: int | None) -> bool:
    """Already here, whole: in the model's folder (after an earlier download) or in its subfolder."""
    for p in (folder / Path(name).name, folder / name):
        if p.is_file() and size and p.stat().st_size == size:
            return True
    return False


def _have(folder: Path, names: list[str]) -> int:
    n = 0
    for f in names:
        for p in (folder / f, folder / Path(f).name):
            if p.is_file():
                n += p.stat().st_size
                break
    return n
