"""The reads fast_convert.py would make for a Hugging Face model, from its file headers only (no weights downloaded).

    python converter/read_plan.py huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated

It reads each safetensors file's header with two small range requests, then runs fast_convert's Reader on the
converter's order of reads (file by file; a fused gate_up_proj twice), with a reader that only counts.
"""

import json
import struct
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fast_convert as fc  # noqa: E402


def _get(url: str, first: int, last: int) -> bytes:
    req = urllib.request.Request(url, headers={"Range": f"bytes={first}-{last}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def headers(repo: str) -> dict:
    base = f"https://huggingface.co/{repo}/resolve/main/"
    with urllib.request.urlopen(base + "model.safetensors.index.json", timeout=60) as r:
        files = sorted(set(json.load(r)["weight_map"].values()))

    def one(f):
        n = struct.unpack("<Q", _get(base + f, 0, 7))[0]
        return f, n, json.loads(_get(base + f, 8, 7 + n))
    with ThreadPoolExecutor(8) as ex:
        return {f: {"n": n, "h": h} for f, n, h in ex.map(one, files)}


class Counted:
    def __init__(self, n):
        self.nbytes = n

    def copy(self):
        return self

    def __getitem__(self, s):
        return Counted(len(range(*s.indices(self.nbytes))))


class PlanReader(fc.Reader):
    """fast_convert.Reader with reads that are only counted."""

    def __init__(self, budget, sizes):
        super().__init__(budget)
        self.sizes, self.calls = sizes, []

    def _read(self, name, offset, size):
        self.calls.append((name, offset, size))
        fc.STATS["read_calls"] += 1
        fc.STATS["read_bytes"] += size
        return Counted(size)


def plan(h: dict, budget: int = 4 << 30) -> dict:
    import numpy
    numpy_concat = numpy.concatenate
    numpy.concatenate = lambda parts: Counted(sum(p.nbytes for p in parts))
    try:
        sizes = {f: 8 + v["n"] + max(t["data_offsets"][1] for k, t in v["h"].items() if k != "__metadata__")
                 for f, v in h.items()}
        r = PlanReader(budget, sizes)
        orig_small = fc.Reader.bytes
        need = 0
        for f in sorted(h):
            start = 8 + h[f]["n"]
            for k, t in h[f]["h"].items():
                if k == "__metadata__" or "visual." in k:
                    continue
                a, b = t["data_offsets"]
                need += b - a
                for _ in range(2 if k.endswith("gate_up_proj") else 1):   # the gate half, then the up half
                    if b - a < r.window:
                        _small(r, f, start + a, b - a)
                    else:
                        orig_small(r, f, start + a, b - a)
    finally:
        numpy.concatenate = numpy_concat
    jumps, last = 0, None
    for name, off, size in r.calls:
        jumps += last != (name, off)
        last = (name, off + size)
    return {"needed": need, "read": fc.STATS["read_bytes"], "reads": fc.STATS["read_calls"],
            "from_memory": fc.STATS["cache_hits"], "jumps": jumps}


def _small(r, name, offset, size):
    pos = (offset // r.window) * r.window
    while pos < offset + size:
        key = (name, pos, -1)
        if r._get(key) is None:
            r._keep(key, r._read(name, pos, min(r.window, r.sizes[name] - pos)))
        pos += r.window


if __name__ == "__main__":
    p = plan(headers(sys.argv[1]))
    print(f"needed {p['needed'] / 1e9:.2f} GB; read {p['read'] / 1e9:.2f} GB in {p['reads']} reads "
          f"({p['read'] / p['reads'] / 2**20:.0f} MiB average); {p['from_memory']} from memory; "
          f"{p['jumps']} jumps between places")
