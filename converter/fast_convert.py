"""Run llama.cpp's convert_hf_to_gguf.py with disk access that suits a hard disk.

    python fast_convert.py <path/to/convert_hf_to_gguf.py> [the converter's arguments...]

llama.cpp's converter knows every model family (names, splits, tokenizers); this file keeps all of that and replaces
only how bytes move, which is what limits a conversion:

* Reads. The converter maps each weight into memory (np.memmap) and lets the system read it page by page as the
  weight is used. On a hard disk that is also writing, each small read costs a head movement: about 3-6 MB/s.
  Here each weight is read with one large read call, and the last few large weights are kept in memory, so a fused
  tensor that the converter splits in two (gate and up experts) is read from the disk once, not twice.
* Writes. The system writes the output in the background while the next weights are read, so the head moves between
  the two places all the time. Here whatever was written is pushed to the disk (flush + fsync) before each read, so
  the disk does one long write, then one long read, in turns, and never both at once.

The output file is byte for byte the same as the stock converter's (tests/test_fast_convert.py checks this).
Set EIQ_STOCK_CONVERT=1 to run the stock converter unchanged.
"""

from __future__ import annotations

import collections
import os
import runpy
import sys
import threading
import time
from pathlib import Path

WINDOW = 64 << 20          # small weights are read in windows of this size, then served from memory
STATS = {"read_calls": 0, "read_bytes": 0, "cache_hits": 0, "syncs": 0, "written": 0}


def _budget() -> int:
    """Memory for weights kept for a second use: an eighth of the RAM, between 1 and 4 GiB."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            ram = m.ullTotalPhys
        else:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        ram = 16 << 30
    return max(1 << 30, min(4 << 30, ram // 8))


class Reader:
    """Large reads, and a small memory of what was read (least recently used goes first)."""

    def __init__(self, budget: int, window: int = WINDOW, before_read=None) -> None:
        self.before_read = before_read or (lambda: None)
        self.budget = budget
        self.window = window
        self.kept: collections.OrderedDict[tuple, "object"] = collections.OrderedDict()
        self.kept_bytes = 0
        self.files: dict[str, object] = {}
        self.lock = threading.Lock()

    def _file(self, name: str):
        f = self.files.get(name)
        if f is None:
            f = self.files[name] = open(name, "rb", buffering=0)
        return f

    def _read(self, name: str, offset: int, size: int):
        import numpy as np
        self.before_read()
        buf = np.empty(size, dtype=np.uint8)
        f = self._file(name)
        f.seek(offset)
        view = memoryview(buf)
        got = 0
        while got < size:
            n = f.readinto(view[got:])
            if not n:
                raise OSError(f"{name}: the file ended early at byte {offset + got}")
            got += n
        STATS["read_calls"] += 1
        STATS["read_bytes"] += size
        return buf

    def _read_large(self, name: str, offset: int, size: int):
        """One read for a large weight; its first bytes may already be in a window read for a small weight."""
        pos, have = (offset // self.window) * self.window, offset
        pieces = []
        while have < offset + size:
            win = self.kept.get((name, pos, -1))
            if win is None or pos + win.nbytes <= have:
                break
            hi = min(offset + size, pos + win.nbytes)
            pieces.append(win[have - pos:hi - pos])
            have = hi
            pos += self.window
        if not pieces:
            return self._read(name, offset, size)
        import numpy as np
        if have < offset + size:
            pieces.append(self._read(name, have, offset + size - have))
        STATS["cache_hits"] += 1
        return np.concatenate(pieces)

    def _keep(self, key: tuple, buf) -> None:
        if buf.nbytes > self.budget:
            return
        self.kept[key] = buf
        self.kept_bytes += buf.nbytes
        while self.kept_bytes > self.budget:
            _, old = self.kept.popitem(last=False)
            self.kept_bytes -= old.nbytes

    def _get(self, key: tuple):
        buf = self.kept.get(key)
        if buf is not None:
            self.kept.move_to_end(key)
            STATS["cache_hits"] += 1
        return buf

    def bytes(self, name: str, offset: int, size: int):
        """A fresh, writable copy of `size` bytes at `offset`: the converter may change what it is given."""
        name = str(name)
        with self.lock:
            if size >= self.window:
                buf = self._get((name, offset, size))
                if buf is None:
                    buf = self._read_large(name, offset, size)
                    self._keep((name, offset, size), buf)
                return buf.copy()
            # small: serve from the aligned window(s) that hold it
            start = (offset // self.window) * self.window
            end = offset + size
            parts = []
            pos = start
            while pos < end:
                key = (name, pos, -1)
                win = self._get(key)
                if win is None:
                    length = min(self.window, os.path.getsize(name) - pos)
                    win = self._read(name, pos, length)
                    self._keep(key, win)
                lo = max(offset, pos) - pos
                hi = min(end, pos + win.nbytes) - pos
                parts.append(win[lo:hi])
                pos += self.window
            import numpy as np
            return np.concatenate(parts) if len(parts) > 1 else parts[0].copy()


def spins(path: Path) -> bool | None:
    """True for a hard disk (it pays for every head movement), False for an SSD, None when the system will not say."""
    return disk_kind(path)[0]


def disk_kind(path: Path) -> tuple[bool | None, str]:
    """spins() and why: what the system answered."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            drive = os.path.splitdrive(str(Path(path).resolve()))[0]
            if not drive or drive.startswith("\\\\"):
                return None, f"no drive letter in {path}"
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateFileW.restype = wintypes.HANDLE
            h = k32.CreateFileW(f"\\\\.\\{drive}", 0, 3, None, 3, 0, None)   # no access needed for a query
            if h in (None, wintypes.HANDLE(-1).value):
                return None, f"cannot open {drive} (error {ctypes.get_last_error()})"
            try:
                class Query(ctypes.Structure):
                    _fields_ = [("PropertyId", ctypes.c_int), ("QueryType", ctypes.c_int), ("Extra", ctypes.c_ubyte * 1)]

                class SeekPenalty(ctypes.Structure):
                    _fields_ = [("Version", wintypes.DWORD), ("Size", wintypes.DWORD), ("IncursSeekPenalty", ctypes.c_ubyte)]
                q = Query(7, 0)                 # StorageDeviceSeekPenaltyProperty, PropertyStandardQuery
                r = SeekPenalty()
                got = wintypes.DWORD()
                ok = k32.DeviceIoControl(wintypes.HANDLE(h), 0x2D1400, ctypes.byref(q), ctypes.sizeof(q),
                                         ctypes.byref(r), ctypes.sizeof(r), ctypes.byref(got), None)
                if not ok:
                    return None, f"{drive} does not say (error {ctypes.get_last_error()})"
                return bool(r.IncursSeekPenalty), f"{drive}: seek penalty {bool(r.IncursSeekPenalty)}"
            finally:
                k32.CloseHandle(wintypes.HANDLE(h))
        st = os.stat(path)
        dev = Path(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
        for q in (dev / "queue" / "rotational", dev.resolve().parent / "queue" / "rotational"):
            if q.is_file():
                return q.read_text().strip() == "1", f"{q}: {q.read_text().strip()}"
    except (OSError, ValueError, AttributeError) as e:
        return None, str(e)
    return None, "no answer"


def _outfile(argv: list[str]) -> Path | None:
    for i, a in enumerate(argv):
        if a == "--outfile" and i + 1 < len(argv):
            return Path(argv[i + 1])
        if a.startswith("--outfile="):
            return Path(a.split("=", 1)[1])
    return None


class Output:
    """Tracks the output file, so what was written can be pushed to the disk before the next read."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.fp = None
        self.pending = 0

    def wrote(self, fp, n: int) -> None:
        self.fp = fp
        self.pending += n
        STATS["written"] += n

    def push(self) -> None:
        if not self.enabled or not self.pending or self.fp is None:
            return
        try:
            self.fp.flush()
            os.fsync(self.fp.fileno())
            STATS["syncs"] += 1
        except (OSError, AttributeError, ValueError):
            pass
        self.pending = 0


def _track_writes(GGUFWriter, out: Output) -> None:
    """write_padding follows every tensor the writer writes: count the bytes there."""
    original = GGUFWriter.write_padding

    def write_padding(self, fp, n, *args, **kwargs):
        r = original(self, fp, n, *args, **kwargs)
        out.wrote(fp, n)
        return r

    GGUFWriter.write_padding = write_padding


def install(converter: Path, push: bool = True) -> bool:
    """Patch the gguf package the converter will use. False when this llama.cpp has no such reader."""
    if "NO_LOCAL_GGUF" not in os.environ:
        sys.path.insert(1, str(converter.parent / "gguf-py"))
    try:
        from gguf import utility
        from gguf.gguf_writer import GGUFWriter
    except ImportError:
        return False
    if not hasattr(getattr(utility, "LocalTensor", None), "mmap_bytes"):
        return False
    out = Output(push)
    reader = Reader(_budget(), before_read=out.push)

    def read_bytes(self):
        r = self.data_range
        return reader.bytes(r.filename, r.offset, r.size)

    utility.LocalTensor.mmap_bytes = read_bytes
    _track_writes(GGUFWriter, out)
    return True


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    converter = Path(argv[0]).resolve()
    sys.argv = [str(converter), *argv[1:]]
    sys.path.insert(0, str(converter.parent))   # as `python convert_hf_to_gguf.py` would: its conversion/ package
    if os.environ.get("EIQ_STOCK_CONVERT") == "1":
        print("fast_convert: stock converter (EIQ_STOCK_CONVERT=1)", flush=True)
    else:
        model = next((Path(a) for a in argv[1:] if not a.startswith("-") and Path(a).is_dir()), None)
        out = _outfile(argv[1:])
        disks = [spins(p) for p in (model, out.parent if out else None) if p is not None]
        # a hard disk anywhere, or a disk the system will not describe: write and read in turns
        push = os.environ.get("EIQ_PUSH", "") != "0" and (not disks or any(d is not False for d in disks))
        if install(converter, push):
            print(f"fast_convert: large reads{', writes and reads in turns (hard disk)' if push else ' (SSD)'}",
                  flush=True)
        else:
            print("fast_convert: this llama.cpp has another reader; running the stock converter", flush=True)
    t0 = time.monotonic()
    try:
        runpy.run_path(str(converter), run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if code:
            return code
    s = STATS
    print(f"fast_convert: {s['read_bytes'] / 1e9:.2f} GB read in {s['read_calls']} reads, {s['cache_hits']} served "
          f"from memory, {s['written'] / 1e9:.2f} GB written, {s['syncs']} pushes, "
          f"{time.monotonic() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
