"""A quantization job: its stages, the programs it runs, and what it reports while it runs."""

from __future__ import annotations

import collections
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import bundle, modelinfo, parsers, presets, procs, progress, system, tools

log = logging.getLogger("quantizer.jobs")

ROOT = bundle.ROOT
DEFAULT_CALIBRATION = ROOT / "calibration" / "default.txt"
FAST_CONVERT = ROOT / "converter" / "fast_convert.py"   # runs llama.cpp's converter with hard-disk-friendly reads
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


CHECKPOINT = "progress.json"   # in the working folder: the stages finished, and where the last run stopped
JOB_LOG = "job.log"
IMATRIX_PART = "imatrix.part.gguf"   # the importance measured so far, written every few pieces: a pause carries on
PART_EVERY = 4                       # pieces between two writes of IMATRIX_PART
PAUSED_FILE: Path | None = None   # the paused job's record (tests set a path); else paused.json with the settings


def paused_path() -> Path:
    return PAUSED_FILE or system.SETTINGS_DIR / "paused.json"


def read_paused() -> dict | None:
    """The paused job's record, or None. A record whose working folder is gone is removed."""
    try:
        rec = json.loads(paused_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not isinstance(rec.get("options"), dict) or not isinstance(rec.get("model"), dict):
        clear_paused()
        return None
    if not Path(str(rec.get("work_dir", ""))).is_dir():
        clear_paused()
        return None
    return rec


def clear_paused(work_dir: Path | None = None) -> None:
    """Remove the paused record (only when it is for work_dir, if given)."""
    if work_dir is not None:
        try:
            rec = json.loads(paused_path().read_text(encoding="utf-8"))
            if str(rec.get("work_dir")) != str(work_dir):
                return
        except (OSError, ValueError, AttributeError):
            pass
    try:
        paused_path().unlink()
    except OSError:
        pass


def model_from_dict(d: dict) -> modelinfo.ModelInfo:
    names = {f for f in modelinfo.ModelInfo.__dataclass_fields__}
    return modelinfo.ModelInfo(**{k: v for k, v in d.items() if k in names})


def work_dir_for(out_dir: Path, source: str, name: str) -> Path:
    """The working folder of a model in an output folder. The same model always gets the same folder, so a
    stopped job started again finds what it saved."""
    key = source.strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", key):            # a path, not a Hugging Face id
        key = os.path.normcase(os.path.abspath(os.path.expanduser(key)))
    digest = hashlib.sha1(key.lower().encode("utf-8")).hexdigest()[:8]
    return out_dir / f".enkefalos-work-{name}-{digest}"


def read_checkpoint(work_dir: Path, source: str) -> dict:
    try:
        data = json.loads((work_dir / CHECKPOINT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("source", "").strip() != source.strip():
        return {}
    return data


def _folder_bytes(path: Path) -> int:
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


# Precisions for the measuring copy, best first. The importance matrix is measured on the best that fits.
MEASURE_TYPES = ("Q8_0", "Q6_K", "Q4_K_M")


def measure_type(params: int, memory: int | None) -> str:
    if not params or not memory:
        return MEASURE_TYPES[0]
    for t in MEASURE_TYPES:
        if presets.estimate_bytes(params, presets.BY_TYPE[t].bpw) <= memory:
            return t
    return MEASURE_TYPES[-1]


_CAUSE = re.compile(r"alloc|out of memory|memory|cuda error|no such file|not found|unknown|invalid|unsupported", re.I)
_GENERIC = re.compile(r"failed to load model|failed to init|common_init", re.I)


def why(tail) -> list[str]:
    """The lines of a failed program's last output that say why, rather than the generic last three."""
    lines = [t.strip() for t in tail if t.strip()]
    causes = [t for t in lines if _CAUSE.search(t) and not _GENERIC.search(t)]
    return causes[-3:] if causes else lines[-3:]


class JobError(Exception):
    """A problem the person can fix; the message says how."""


@dataclass
class Options:
    source: str
    output_dir: str
    mode: str = "type"            # "type" or "size"
    type: str = "Q4_K_M"
    size_gb: float | None = None
    imatrix: bool = True
    calibration: str = ""         # "" means the built-in text
    chunks: int = 128
    keep_work: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        o = cls(source=str(d.get("source", "")).strip(), output_dir=str(d.get("output_dir", "")).strip())
        o.mode = "size" if d.get("mode") == "size" else "type"
        o.type = str(d.get("type") or "Q4_K_M").upper()
        try:
            o.size_gb = float(d["size_gb"]) if d.get("size_gb") not in (None, "") else None
            if o.size_gb is not None and not math.isfinite(o.size_gb):
                o.size_gb = None
        except (TypeError, ValueError):
            o.size_gb = None
        o.imatrix = bool(d.get("imatrix", True))
        o.calibration = str(d.get("calibration") or "").strip()
        try:
            o.chunks = max(8, min(1024, int(d.get("chunks") or 128)))
        except (TypeError, ValueError):
            o.chunks = 128
        o.keep_work = bool(d.get("keep_work", False))
        return o


@dataclass
class Stage:
    key: str
    title: str
    kind: str
    unit: str
    work: float | None = None          # expected total, in unit (a guess until the program says)
    state: str = "waiting"             # waiting, running, done, failed, cancelled, paused, skipped
    done: float = 0
    total: float | None = None
    phase: str | None = None
    started: float | None = None       # monotonic
    ended: float | None = None
    meter: progress.RateMeter = field(default_factory=progress.RateMeter)

    def elapsed(self, now: float) -> float:
        if self.started is None:
            return 0.0
        return (self.ended or now) - self.started


class Job:
    def __init__(self, options: Options, info: modelinfo.ModelInfo, settings: dict, demo: bool = False):
        self.id = uuid.uuid4().hex[:8]
        self.options = options
        self.info = info
        self.settings = settings
        self.demo = demo
        self.state = "running"
        self.error: str | None = None
        self.started_wall = time.time()
        self.started = time.monotonic()
        self.ended: float | None = None
        self.log: collections.deque[str] = collections.deque(maxlen=400)
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.cancelled = threading.Event()
        self.pausing = threading.Event()           # set with cancelled: stop, but as a pause
        self.measured: dict[str, float] = {}       # kind -> rate seen in this job
        self.out_dir = Path(os.path.expanduser(options.output_dir))
        self.work_dir = work_dir_for(self.out_dir, options.source, info.name)
        self.output_path: Path | None = None
        self.output_bytes: int | None = None
        self.model_gguf: Path | None = None        # the GGUF that is quantized
        self.measure_gguf: Path | None = None      # the GGUF the importance matrix is measured on
        self.measure_type = "Q8_0"                 # its precision: lower when Q8_0 would not fit in memory
        self.imatrix_path: Path | None = None
        self.elements: int | None = info.params
        self._shown = 0.0                          # the bar never moves back
        self.stages = self._plan()
        self.saved = read_checkpoint(self.work_dir, options.source)   # what an earlier run finished
        self._use_saved()
        self.thread = threading.Thread(target=self._run, name=f"job-{self.id}", daemon=True)

    # ---- planning ---------------------------------------------------------------------------------

    def _plan(self) -> list[Stage]:
        o, info = self.options, self.info
        params = info.params or 0
        st: list[Stage] = []
        if info.kind == "hf":
            st.append(Stage("download", "Download", "download", "bytes", work=info.bytes))
        if info.kind in ("hf", "safetensors"):
            st.append(Stage("convert", "Convert to GGUF", "convert", "bytes", work=params * 2 or None))
        full_bytes = params * 2 if info.kind != "gguf" else info.bytes
        if o.imatrix:
            ram = system.total_ram()
            if ram and full_bytes > ram * 0.6 and not info.quantized:
                self.measure_type = measure_type(params, system.model_memory())
                st.append(Stage("copy", f"Smaller copy to measure ({self.measure_type})", "copy", "weights",
                                work=params or None))
            st.append(Stage("imatrix", "Measure importance", "imatrix", "chunks", work=o.chunks))
        st.append(Stage("quantize", "Quantize", "quantize", "weights",
                        work=(params * (2 if o.mode == "size" else 1)) or None))
        st.append(Stage("finish", "Clean up", "cleanup", "steps", work=1))
        return st

    def needed_bytes(self) -> int:
        """Free disk the rest of the job needs: what is saved from an earlier run is already on the disk."""
        params = self.info.params or 0
        todo = {s.key for s in self.stages if s.state != "skipped"}
        need = 0
        if "download" in todo:
            need += max(self.info.bytes - _folder_bytes(self.work_dir / "download"), 0)
        if "convert" in todo:
            need += params * 2
        if "copy" in todo:
            need += presets.estimate_bytes(params, presets.BY_TYPE[self.measure_type].bpw)
        need += self.expected_output_bytes() or 0
        return need

    def expected_output_bytes(self) -> int | None:
        if self.options.mode == "size" and self.options.size_gb:
            return int(self.options.size_gb * 1e9)
        p = presets.BY_TYPE.get(self.options.type)
        if p and self.info.params:
            return presets.estimate_bytes(self.info.params, p.bpw)
        return None

    def check(self) -> None:
        o = self.options
        if not o.output_dir:
            raise JobError("Choose an output folder.")
        if not Path(o.output_dir).expanduser().is_absolute():
            raise JobError("Give the output folder's full path.")
        if o.mode == "type" and o.type not in presets.BY_TYPE:
            raise JobError(f"Unknown precision {o.type}.")
        if o.mode == "size":
            if not o.size_gb or o.size_gb <= 0:
                raise JobError("Enter a target size in GB.")
            if self.info.params and o.size_gb * 1e9 >= self.info.params * 2:
                raise JobError("The target is not smaller than the model at 16 bits.")
        p = presets.BY_TYPE.get(o.type)
        if o.mode == "type" and p and p.needs_imatrix and not o.imatrix:
            raise JobError(f"{o.type} needs the importance matrix. Turn it on.")
        if o.calibration and not Path(o.calibration).is_file():
            raise JobError("The calibration text file was not found.")
        if self.demo:
            return
        st = tools.status(self.settings, check_converter=any(s.key == "convert" for s in self.stages))
        if not st["bin"]:
            raise JobError("llama.cpp was not found. Set its folder in Settings.")
        if any(s.key == "convert" for s in self.stages):
            if not st["src"]:
                raise JobError("llama.cpp's converter was not found. Set the source folder in Settings.")
            if st["converter_missing"]:
                raise JobError(f"The converter needs {st['converter_missing']}. Run: "
                               f"pip install -r {Path(st['src']) / 'requirements.txt'}")
        free = system.free_disk(self.out_dir)
        need = self.needed_bytes()
        if free is not None and need > free:
            raise JobError(f"Needs about {need / 1e9:.0f} GB free in the output folder's drive; "
                           f"{free / 1e9:.0f} GB is free.")

    # ---- running ----------------------------------------------------------------------------------

    def start(self) -> None:
        log.info("job %s started: %s -> %s", self.id, self.options.source, self.out_dir)
        self.thread.start()

    def wait(self, timeout: float | None = None) -> None:
        self.thread.join(timeout)

    def cancel(self) -> None:
        self.cancelled.set()
        p = self.proc
        if p is not None:
            procs.kill_tree(p)

    def pause(self) -> None:
        """Stop now and keep everything a later run can carry on from. The app can then be closed."""
        self.pausing.set()
        self.cancel()

    def _stopped_state(self) -> str:
        return "paused" if self.pausing.is_set() else "cancelled"

    def _say(self, text: str) -> None:
        with self.lock:
            if self.log and "%|" in text and "%|" in self.log[-1] and text[:8] == self.log[-1][:8]:
                self.log[-1] = text
            else:
                self.log.append(text)

    def _run(self) -> None:
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self.work_dir.mkdir(parents=True, exist_ok=True)
            for stage in self.stages:
                if self.cancelled.is_set():
                    break
                if stage.state == "skipped":
                    self._say(f"— {stage.title}: saved from an earlier run")
                    continue
                self._checkpoint(last={"stage": stage.key, "title": stage.title, "state": "running"})
                with self.lock:
                    stage.state = "running"
                    stage.phase = "Starting"
                    stage.started = time.monotonic()
                self._say(f"— {stage.title}")
                if self.demo:
                    self._demo_stage(stage)
                else:
                    getattr(self, f"_stage_{stage.key}")(stage)
                with self.lock:
                    if self.cancelled.is_set():
                        stage.state = self._stopped_state()
                        break
                    stage.state = "done"
                    stage.ended = time.monotonic()
                self._stage_saved(stage)
                with self.lock:
                    if stage.total:
                        stage.done = stage.total
                    r = stage.done / max(stage.elapsed(stage.ended), 1e-3)
                    if stage.done and stage.elapsed(stage.ended) >= progress.MIN_SAMPLE:
                        self.measured[stage.kind] = r
                        if stage.kind == "copy":
                            self.measured.setdefault("quantize", r)
            with self.lock:
                if self.cancelled.is_set():
                    self._mark_stopped()
                else:
                    self.state = "done"
        except JobError as e:
            self._fail(str(e))
        except Exception as e:  # anything unexpected still ends the job cleanly
            log.exception("job %s crashed", self.id)
            self._fail(f"{type(e).__name__}: {e}")
        finally:
            self.ended = time.monotonic()
            if self.state != "done":
                where = next((s for s in self.stages if s.state in ("failed", "cancelled", "paused")), None)
                self._checkpoint(last={"stage": where.key if where else None,
                                       "title": where.title if where else None,
                                       "state": self.state, "error": self.error})
            if self.state == "failed":
                log.error("job %s failed: %s\n%s", self.id, self.error, "\n".join(list(self.log)[-40:]))
            else:
                log.info("job %s %s", self.id, self.state)
            self._cleanup(partial=self.state != "done")
            if self.state == "paused":
                self._write_paused(where)
            elif not self.demo:
                clear_paused(self.work_dir)

    def _mark_stopped(self) -> None:
        st = self._stopped_state()
        self.state = st
        for s in self.stages:
            if s.state == "running" or (s.state == "waiting" and st == "cancelled"):
                s.state = st

    def _write_paused(self, where: "Stage | None") -> None:
        if self.demo:
            return
        rec = {"options": self.options.__dict__, "model": self.info.to_dict(), "work_dir": str(self.work_dir),
               "stage": where.title if where else None, "at": time.time(), "fraction": self._shown}
        try:
            path = paused_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            log.warning("could not save the paused job: %s", e)

    def _fail(self, message: str) -> None:
        with self.lock:
            if self.cancelled.is_set():
                self._mark_stopped()
                return
            self.state = "failed"
            self.error = message
            for s in self.stages:
                if s.state == "running":
                    s.state = "failed"
                    s.ended = time.monotonic()

    def _cleanup(self, partial: bool) -> None:
        """Finished: remove the working folder (unless asked to keep it). Stopped: keep what later stages can
        start from, and remove half-written files, so the same job started again carries on."""
        if partial and self.output_path and self.output_path.exists() and self.state != "done":
            try:
                self.output_path.unlink()
            except OSError:
                pass
        if not self.work_dir.exists():
            return
        if not partial:
            if not self.options.keep_work:
                shutil.rmtree(self.work_dir, ignore_errors=True)
            return
        keep = {CHECKPOINT, JOB_LOG, "download", IMATRIX_PART} | {Path(e["path"]).name for e in self._saved_entries()}
        for f in self.work_dir.iterdir():
            if f.name not in keep:
                try:
                    shutil.rmtree(f) if f.is_dir() else f.unlink()
                except OSError:
                    pass

    # ---- saved progress ---------------------------------------------------------------------------

    def _saved_entries(self) -> list[dict]:
        return [e for e in (self.saved.get("stages") or {}).values() if isinstance(e, dict) and e.get("path")]

    def _saved_ok(self, stage: Stage) -> bool:
        """True when an earlier run finished this stage with what this job needs, and its file is still there."""
        e = (self.saved.get("stages") or {}).get(stage.key)
        if not isinstance(e, dict) or not e.get("done"):
            return False
        path = self.work_dir / str(e.get("path", ""))
        if stage.key == "download":
            return path.is_dir()
        if not path.is_file() or path.stat().st_size != e.get("bytes"):
            return False
        if stage.key == "copy":
            return e.get("type") == self.measure_type
        if stage.key == "imatrix":
            return (e.get("chunks") == self.options.chunks and e.get("calibration") == self.options.calibration
                    and e.get("measured_on") == self._measured_on())
        return stage.key == "convert"

    def _use_saved(self) -> None:
        """Mark the stages an earlier run finished as skipped, in order: a stage redone makes the later ones stale."""
        stages = self.saved.get("stages") or {}
        convert = next((s for s in self.stages if s.key == "convert"), None)
        converted = convert is not None and self._saved_ok(convert)
        for stage in self.stages:
            if stage.key == "download" and converted:
                # the converted model replaces the download, which was removed to free its space
                stage.state, stage.phase = "skipped", "Saved from an earlier run"
                continue
            if stage.key not in ("download", "convert", "copy", "imatrix") or not self._saved_ok(stage):
                break
            e = stages[stage.key]
            path = self.work_dir / e["path"]
            stage.state, stage.phase = "skipped", "Saved from an earlier run"
            if stage.key == "download":
                self._downloaded = path
            elif stage.key == "convert":
                self.model_gguf = path
                self.elements = e.get("elements") or self.elements
            elif stage.key == "copy":
                self.measure_gguf = path
            elif stage.key == "imatrix":
                self.imatrix_path = path

    def _stage_saved(self, stage: Stage) -> None:
        """Write down a finished stage, so a later run can start after it."""
        e: dict = {"done": True, "at": time.time()}
        if stage.key == "download" and getattr(self, "_downloaded", None):
            e["path"] = "download"
        elif stage.key == "convert" and self.model_gguf:
            e.update(path=self.model_gguf.name, bytes=self.model_gguf.stat().st_size, elements=self.elements)
        elif stage.key == "copy" and self.measure_gguf:
            e.update(path=self.measure_gguf.name, bytes=self.measure_gguf.stat().st_size, type=self.measure_type)
        elif stage.key == "imatrix" and self.imatrix_path and self.imatrix_path.is_file():
            e.update(path=self.imatrix_path.name, bytes=self.imatrix_path.stat().st_size,
                     chunks=self.options.chunks, calibration=self.options.calibration,
                     measured_on=f"copy:{self.measure_type}" if self.measure_gguf else "model")
        else:
            return
        self.saved.setdefault("stages", {})[stage.key] = e
        self._checkpoint()
        if stage.key == "convert":
            # the converted GGUF replaces the download: free its space now
            shutil.rmtree(self.work_dir / "download", ignore_errors=True)

    def _checkpoint(self, last: dict | None = None) -> None:
        if self.demo:
            return
        if last is not None:
            self.saved["last"] = {**last, "at": time.time()}
        self.saved.update(source=self.options.source, name=self.info.name, updated=time.time(),
                          model=self.info.to_dict())
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.work_dir / (CHECKPOINT + ".tmp")
            tmp.write_text(json.dumps(self.saved, indent=1), encoding="utf-8")
            os.replace(tmp, self.work_dir / CHECKPOINT)
            with self.lock:
                text = "\n".join(self.log)
            (self.work_dir / JOB_LOG).write_text(text + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("could not save progress in %s: %s", self.work_dir, e)

    def saved_summary(self) -> dict | None:
        """What an earlier run left for this job, for the setup page; None when nothing."""
        skipped = [s.title for s in self.stages if s.state == "skipped"]
        last = self.saved.get("last")
        if not skipped and not last:
            return None
        nxt = next((s.title for s in self.stages if s.state != "skipped"), None)
        return {"saved": skipped, "next": nxt, "last": last, "work_dir": str(self.work_dir),
                "bytes": _folder_bytes(self.work_dir)}

    def _exec(self, stage: Stage, cmd: list[str], parser: parsers.Parser, extra_env: dict | None = None) -> None:
        self._say("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", **(extra_env or {}))
        if self.cancelled.is_set():
            return
        flags = NO_WINDOW | (subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env=env, cwd=str(self.work_dir), creationflags=flags,
                                     start_new_session=sys.platform != "win32")
        if self.cancelled.is_set():  # cancel came while the program was starting
            procs.kill_tree(self.proc)
        split = parsers.SplitLines()
        tail: collections.deque[str] = collections.deque(maxlen=40)
        assert self.proc.stdout is not None
        while True:
            chunk = self.proc.stdout.read1(65536)  # type: ignore[attr-defined]
            if not chunk:
                break
            for seg in split.feed(chunk.decode("utf-8", errors="replace")):
                self._take(stage, parser, seg)
                tail.append(seg)
        for seg in split.flush():
            self._take(stage, parser, seg)
            tail.append(seg)
        code = self.proc.wait()
        self.proc.stdout.close()
        self.proc = None
        if self.cancelled.is_set():
            return
        if code != 0:
            raise JobError(f"{stage.title} stopped (exit code {code}). " + " / ".join(why(tail)))

    def _take(self, stage: Stage, parser: parsers.Parser, seg: str) -> None:
        self._say(seg)
        if parser.feed(seg):
            with self.lock:
                stage.done = parser.done
                if parser.total:
                    stage.total = parser.total
                stage.phase = parser.phase
                stage.meter.add(stage.done)

    # ---- the stages -------------------------------------------------------------------------------

    def _stage_download(self, stage: Stage) -> None:
        target = self.work_dir / "download"
        target.mkdir(parents=True, exist_ok=True)
        code = ("import sys\nfrom huggingface_hub import snapshot_download\n"
                "snapshot_download(sys.argv[1], local_dir=sys.argv[2], allow_patterns=['*.safetensors','*.json',"
                "'*.model','*.txt','*.jinja','tokenizer*'])\nprint('downloaded')\n")
        stage.total = float(self.info.bytes or 0) or None
        stop = threading.Event()

        def watch() -> None:
            while not stop.wait(0.5):
                size = 0
                for dp, _, files in os.walk(target):
                    for f in files:
                        try:
                            size += os.path.getsize(os.path.join(dp, f))
                        except OSError:
                            pass
                with self.lock:
                    stage.done = min(size, stage.total or size)
                    stage.meter.add(stage.done)

        w = threading.Thread(target=watch, daemon=True)
        w.start()
        try:
            token = self.settings.get("hf_token")
            self._exec(stage, [bundle.python(), "-c", code, self.info.source, str(target)], _NullParser(),
                       {"HF_TOKEN": token} if token else None)
        finally:
            stop.set()
            w.join(2)
        self._downloaded = target

    def _stage_convert(self, stage: Stage) -> None:
        src = getattr(self, "_downloaded", None) or Path(self.info.source)
        outtype = "f16" if self.info.precision == "F16" else "bf16"
        out = self.work_dir / f"{self.info.name}-{outtype.upper()}.gguf"
        run = [tools.converter_python(self.settings)]
        if FAST_CONVERT.is_file():
            run.append(str(FAST_CONVERT))
        self._exec(stage, run + [tools.converter(self.settings), str(src), "--outtype", outtype, "--outfile", str(out)],
                   parsers.ConvertParser())
        if self.cancelled.is_set():
            return
        self.model_gguf = out
        self._read_elements(out)

    def _read_elements(self, path: Path) -> None:
        try:
            info = modelinfo.inspect_gguf(path)
            self.elements = info.params
            with self.lock:
                for s in self.stages:
                    if s.unit == "weights" and s.state == "waiting":
                        s.work = (info.params or 0) * (2 if (s.key == "quantize" and self.options.mode == "size")
                                                       else 1)
        except modelinfo.InspectError:
            pass

    def _source_gguf(self) -> Path:
        if self.model_gguf is None:
            self.model_gguf = Path(self.info.source)
            self._read_elements(self.model_gguf)
        return self.model_gguf

    def _stage_copy(self, stage: Stage) -> None:
        src = self._source_gguf()
        out = self.work_dir / f"{self.info.name}-{self.measure_type}-measure.gguf"
        self._exec(stage, [tools.program(self.settings, "llama-quantize"), str(src), str(out), self.measure_type],
                   parsers.QuantizeParser(self.elements))
        self.measure_gguf = out

    def _measured_on(self) -> str:
        return f"copy:{self.measure_type}" if any(s.key == "copy" for s in self.stages) else "model"

    def _imatrix_part_from(self) -> int:
        """Pieces already measured in IMATRIX_PART for this same measurement (0: start again)."""
        part = self.work_dir / IMATRIX_PART
        e = (self.saved.get("partial") or {}).get("imatrix")
        want = {"chunks": self.options.chunks, "calibration": self.options.calibration, "measured_on": self._measured_on()}
        if not part.is_file() or not isinstance(e, dict) or any(e.get(k) != v for k, v in want.items()):
            return 0
        try:
            n = int(modelinfo.read_gguf(part)["meta"].get("imatrix.chunk_count") or 0)
        except (modelinfo.InspectError, OSError, ValueError, TypeError, EOFError, UnicodeDecodeError):
            return 0
        return n if 0 < n < self.options.chunks else 0

    def _stage_imatrix(self, stage: Stage) -> None:
        model = self.measure_gguf or self._source_gguf()
        calib = self.options.calibration or str(DEFAULT_CALIBRATION)
        part = self.work_dir / IMATRIX_PART
        out = self.work_dir / "imatrix.gguf"
        chunks = self.options.chunks
        stage.total = chunks
        start = self._imatrix_part_from()
        if not start:
            part.unlink(missing_ok=True)
        with self.lock:
            stage.done = start
        self.saved.setdefault("partial", {})["imatrix"] = {
            "chunks": chunks, "calibration": self.options.calibration, "measured_on": self._measured_on()}
        self._checkpoint()

        def run(start: int) -> None:
            cmd = [tools.program(self.settings, "llama-imatrix"), "-m", str(model), "-f", calib, "-o", str(part),
                   "--output-frequency", str(PART_EVERY)]
            if start:
                self._say(f"Carrying on after piece {start} of {chunks}.")
                cmd += ["--in-file", str(part), "--chunk", str(start)]
            cmd += ["--chunks", str(chunks - start)]
            self._exec(stage, cmd, parsers.ImatrixParser(base=start, total=chunks))

        try:
            run(start)
        except JobError as e:
            if not start or self.cancelled.is_set():
                raise
            # the saved part could not be read (it was being written when the app stopped): measure from the start
            self._say(f"Could not carry on ({e}). Measuring from the start.")
            part.unlink(missing_ok=True)
            run(0)
        if self.cancelled.is_set():
            return
        os.replace(part, out)
        (self.saved.get("partial") or {}).pop("imatrix", None)
        self.imatrix_path = out

    def _output_name(self) -> Path:
        o = self.options
        label = o.type if o.mode == "type" else f"{o.size_gb:g}GB"
        base = self.out_dir / f"{self.info.name}-{label}"
        path = Path(f"{base}.gguf")
        n = 2
        while path.exists():
            path = Path(f"{base}-{n}.gguf")
            n += 1
        return path

    def _stage_quantize(self, stage: Stage) -> None:
        src = self._source_gguf()
        o = self.options
        cmd = [tools.program(self.settings, "llama-quantize")]
        if self.imatrix_path:
            cmd += ["--imatrix", str(self.imatrix_path)]
        if self.info.quantized:
            cmd += ["--allow-requantize"]
        self.output_path = self._output_name()
        if o.mode == "size":
            mib = int((o.size_gb or 0) * 1e9 / 2**20)
            cmd += ["--target-size", f"{mib}m", str(src), str(self.output_path)]
        else:
            cmd += [str(src), str(self.output_path), o.type]
        self._exec(stage, cmd, parsers.QuantizeParser(self.elements, planning=o.mode == "size"))

    def _stage_finish(self, stage: Stage) -> None:
        if self.output_path and self.output_path.exists():
            self.output_bytes = self.output_path.stat().st_size
        stage.total = 1
        stage.done = 1

    # ---- demo: the same stages, simulated, for trying the interface without llama.cpp ---------------

    def _demo_stage(self, stage: Stage) -> None:
        seconds = max(self._guess(stage) or 0.6, 0.6)
        total = stage.work or 1
        stage.total = total
        phases = {"convert": ["Reading", "Writing"], "imatrix": ["Reading text", "Measuring"],
                  "quantize": ["Planning", "Writing"] if self.options.mode == "size" else ["Writing"]}
        t0 = time.monotonic()
        while not self.cancelled.is_set():
            f = min((time.monotonic() - t0) / seconds, 1.0)
            with self.lock:
                stage.done = total * f
                ph = phases.get(stage.kind)
                stage.phase = ph[min(int(f * len(ph)), len(ph) - 1)] if ph else None
                stage.meter.add(stage.done)
            if f >= 1:
                break
            if int(f * 20) != int((f - 0.01) * 20):
                self._say(f"{stage.title}: {f * 100:.0f}%")
            time.sleep(0.1)
        if stage.key == "quantize":
            self.output_path = self._output_name()
            self.output_bytes = self.expected_output_bytes()
        if stage.key == "finish":
            self.output_bytes = self.output_bytes or self.expected_output_bytes()

    # ---- what the interface reads -----------------------------------------------------------------

    def _guess(self, s: Stage) -> float | None:
        if s.kind == "cleanup":
            return 1.0
        if s.kind == "imatrix":
            rate = self.measured.get("imatrix") or progress.imatrix_rate(
                (self.elements or self.info.params or 0) * (1 if any(x.key == "copy" for x in self.stages) else 2))
        else:
            rate = self.measured.get(s.kind) or progress.DEFAULT_RATES.get(s.kind)
        if not rate or not s.work:
            return None
        guess = progress.OVERHEAD.get(s.kind, 0.0) + s.work / rate
        if self.demo and s.kind not in self.measured:
            guess /= float(os.environ.get("QUANTIZER_DEMO_SPEED", "20"))
        return guess

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self.lock:
            elapsed = (self.ended or now) - self.started
            rows = []
            for s in self.stages:
                guess = self._guess(s)
                rate = s.meter.rate(now) if s.state == "running" else None
                left = None
                if s.state == "running":
                    left = progress.stage_left(s.done, s.total or s.work, rate, guess, s.elapsed(now))
                frac = None
                tot = s.total or s.work
                if s.state == "done":
                    frac = 1.0
                elif tot and s.state in ("running", "failed", "cancelled", "paused"):
                    frac = max(0.0, min(1.0, s.done / tot))
                rows.append({
                    "key": s.key, "title": s.title, "state": s.state, "unit": s.unit, "phase": s.phase,
                    "done": s.done, "total": tot, "fraction": frac, "rate": rate,
                    "elapsed": s.elapsed(now) if s.started else None, "left": left,
                    "guess": guess if s.state == "waiting" else None,
                })
            frac, left = progress.overall(rows, elapsed)
            frac = self._shown = max(self._shown, frac)
            if self.state == "done":
                frac, left = 1.0, 0.0
            elif self.state in ("failed", "cancelled", "paused"):
                left = None
            return {
                "id": self.id, "state": self.state, "error": self.error, "demo": self.demo,
                "started_wall": self.started_wall, "elapsed": elapsed, "left": left, "fraction": frac,
                "stages": rows, "log": list(self.log)[-200:],
                "model": self.info.to_dict(),
                "options": self.options.__dict__,
                "output": {"path": str(self.output_path) if self.output_path else None, "bytes": self.output_bytes,
                           "expected": self.expected_output_bytes()},
                "work_dir": str(self.work_dir),
                "resumed": [s.key for s in self.stages if s.state == "skipped"],
            }


class _NullParser(parsers.Parser):
    """For a program whose progress is measured another way (the download watches the folder)."""

    def feed(self, segment: str) -> bool:
        return False
