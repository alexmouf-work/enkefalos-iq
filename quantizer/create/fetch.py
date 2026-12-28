"""Download a model set's missing files from Hugging Face, one set at a time, with progress and cancel."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import bundle, procs, system
from ..infer.hub import part_prefixes
from . import ffmpeg, sets

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

CODE = (
    "import sys, json\n"
    "from huggingface_hub import hf_hub_download\n"
    "for it in json.loads(sys.argv[1]):\n"
    "    print('file', it['file'], flush=True)\n"
    "    hf_hub_download(it['repo'], it['file'], local_dir=it['dir'])\n"
    "print('downloaded', flush=True)\n"
)


class FetchError(Exception):
    pass


class Fetch:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = "idle"     # idle, downloading, done, failed, cancelled
        self.set_id = self.error = None
        self.items: list[dict] = []
        self.total = self.done = 0
        self.rate: float | None = None
        self.proc: subprocess.Popen | None = None
        self.cancelled = threading.Event()
        self.ff_got = 0         # bytes of FFmpeg downloaded

    def snapshot(self) -> dict:
        with self.lock:
            left = (self.total - self.done) / self.rate if self.rate and self.total > self.done else None
            return {"state": self.state, "set": self.set_id, "error": self.error, "total": self.total,
                    "done": self.done, "rate": self.rate, "left": left,
                    "file": next((i["file"] for i in self.items if not i.get("finished")), None)}

    def start(self, s: dict, root: Path, token: str | None, edit: bool = False) -> dict:
        """Download the set's missing files; edit adds the files that editing needs."""
        if s.get("custom"):
            raise FetchError("A custom set uses files already on this computer.")
        with self.lock:
            if self.state == "downloading":
                raise FetchError("A download is running. Wait for it, or cancel it.")
            todo = []
            for f in s["files"] + (list(s.get("edit_files") or []) if edit else []):
                fid = sets.file_id(f)
                if not sets.present(root, fid, f.get("size")):
                    folder = root / sets.CATEGORY[f["slot"]]
                    todo.append({"repo": f["repo"], "file": f["file"], "dir": str(folder), "size": int(f.get("size") or 0)})
            if s.get("needs_ffmpeg") and not ffmpeg.find():
                todo.append({"ffmpeg": True, "file": "ffmpeg.exe", "dir": str(ffmpeg.own_path().parent),
                             "size": ffmpeg.SOURCE["packed"]})
            if not todo:
                raise FetchError("All of this set's files are here.")
            need = sum(i["size"] for i in todo) - sum(_have(i) for i in todo)
            root.mkdir(parents=True, exist_ok=True)
            free = system.free_disk(root)
            if free is not None and need > free - 1e9:
                raise FetchError(f"Not enough free space in {root}: it needs {need / 1e9:.1f} GB, "
                                 f"{free / 1e9:.1f} GB is free.")
            self.state, self.set_id, self.error, self.items = "downloading", s["id"], None, todo
            self.total, self.done, self.rate, self.ff_got = sum(i["size"] for i in todo), 0, None, 0
            self.cancelled.clear()
        threading.Thread(target=self._run, args=(token,), daemon=True, name="create-download").start()
        return self.snapshot()

    def cancel(self) -> None:
        self.cancelled.set()
        p = self.proc
        if p is not None:
            procs.kill_tree(p)

    def _bytes_now(self) -> int:
        size = 0
        for it in self.items:
            if it.get("ffmpeg"):
                size += it["size"] if ffmpeg.find() else self.ff_got
                continue
            got = _have(it)
            if got:
                size += got
                continue
            name = Path(it["file"]).name
            cache = Path(it["dir"]) / ".cache" / "huggingface" / "download"
            prefixes = part_prefixes(name)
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
                for it in self.items:
                    it["finished"] = bool(ffmpeg.find()) if it.get("ffmpeg") else _have(it) == it["size"] > 0
                if len(samples) > 1 and samples[-1][0] - samples[0][0] >= 2 and size > samples[0][1]:
                    self.rate = (size - samples[0][1]) / (samples[-1][0] - samples[0][0])

    def _run(self, token: str | None) -> None:
        stop = threading.Event()
        watcher = threading.Thread(target=self._measure, args=(stop,), daemon=True)
        tail: list[str] = []
        try:
            watcher.start()
            if any(it.get("ffmpeg") for it in self.items):     # first: it is small
                try:
                    ffmpeg.download(ffmpeg.own_path(), on_bytes=self._ff_bytes, cancelled=self.cancelled)
                except ffmpeg.FFmpegError as e:
                    if self.cancelled.is_set():
                        raise
                    raise FetchError(f"FFmpeg did not download: {e}") from e
                except OSError as e:
                    raise FetchError(f"FFmpeg did not download: {e}") from e
            hf = [it for it in self.items if not it.get("ffmpeg")]
            if not hf:
                with self.lock:
                    self.state, self.done = "done", self.total
                return
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            if token:
                env["HF_TOKEN"] = token
            self.proc = subprocess.Popen([bundle.python(), "-c", CODE, json.dumps(hf)],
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
                raise FetchError("The download stopped: " + " / ".join(why[-3:]))
            for it in hf:   # the notes are only for resuming a part file
                shutil.rmtree(Path(it["dir"]) / ".cache", ignore_errors=True)
            with self.lock:
                self.state, self.done = "done", self.total
        except Exception as e:
            with self.lock:
                self.state = "cancelled" if self.cancelled.is_set() else "failed"
                self.error = str(e)
        finally:
            stop.set()


    def _ff_bytes(self, n: int) -> None:
        self.ff_got = n


def _have(it: dict) -> int:
    p = Path(it["dir"]) / it["file"]
    try:
        return p.stat().st_size if p.is_file() else 0
    except OSError:
        return 0
