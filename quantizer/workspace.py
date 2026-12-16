"""Workspaces: repositories cloned by the app, or folders already on this computer.

The model reads, writes and edits files in them and runs commands there. Every path stays inside its workspace.
"""

from __future__ import annotations

import difflib
import fnmatch
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import parsers, system

MAX_READ_LINES = 2000
MAX_READ_CHARS = 60_000
MAX_LIST = 400
MAX_MATCHES = 200
MAX_OUTPUT = 24_000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", "dist",
             "build", ".next", "target", ".idea", ".vs"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class WorkspaceError(Exception):
    """A problem to show the model or the user as it is."""


def repos_root() -> Path:
    return system.SETTINGS_DIR / "repos"


def git() -> str:
    g = shutil.which("git")
    if not g:
        raise WorkspaceError("Git was not found. Install Git (on Windows: Git for Windows), then try again.")
    return g


def _git(root: Path, *args: str, timeout: float = 30) -> str:
    try:
        out = subprocess.run([git(), "-C", str(root), *args], capture_output=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]} took too long.")
    if out.returncode != 0:
        raise WorkspaceError(out.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed.")
    return out.stdout.decode("utf-8", "replace")


def is_git(root: Path) -> bool:
    return (root / ".git").exists()


def describe(repo: dict) -> dict:
    """The repository record plus what is true on disk now."""
    root = Path(repo["path"])
    out = dict(repo, exists=root.is_dir(), git=False, branch=None, head=None, changed=0)
    if out["exists"] and is_git(root) and shutil.which("git"):
        try:
            out["git"] = True
            out["branch"] = _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
            out["head"] = _git(root, "log", "-1", "--format=%h %s").strip() or None
            out["changed"] = len([l for l in _git(root, "status", "--porcelain").splitlines() if l.strip()])
        except WorkspaceError:
            pass
    return out


# ---- cloning ----------------------------------------------------------------------------------------

URL_OK = re.compile(r"^(https?://[^\s]+|ssh://[^\s]+|git@[\w.-]+:[^\s]+)$")
_progress = re.compile(r"^(Counting objects|Compressing objects|Receiving objects|Resolving deltas|Updating files)"
                       r":\s+(\d+)%")


def check_url(url: str) -> str:
    url = url.strip()
    if url.startswith("-") or not URL_OK.match(url):
        raise WorkspaceError("Give a Git address that starts with https://, ssh:// or git@.")
    return url


def name_from_url(url: str) -> str:
    tail = re.split(r"[/:]", url.rstrip("/"))[-1]
    tail = tail[:-4] if tail.endswith(".git") else tail
    return re.sub(r"[^\w.-]", "-", tail).strip(".-") or "repository"


@dataclass
class Clone:
    id: str
    url: str
    name: str
    path: Path
    phase: str = "Starting"
    percent: float = 0.0
    state: str = "running"          # running, done, failed, cancelled
    error: str = ""
    repo_id: str | None = None
    started: float = field(default_factory=time.time)
    proc: subprocess.Popen | None = None
    lines: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "url": self.url, "name": self.name, "path": str(self.path), "phase": self.phase,
                "percent": self.percent, "state": self.state, "error": self.error, "repo_id": self.repo_id,
                "elapsed": time.time() - self.started}


# Git reports these phases in turn; each gets a share of the bar.
PHASE_SHARE = {"Counting objects": (0, 5), "Compressing objects": (5, 10), "Receiving objects": (10, 80),
               "Resolving deltas": (80, 95), "Updating files": (95, 100)}
PHASE_NAME = {"Counting objects": "Counting", "Compressing objects": "Compressing", "Receiving objects": "Downloading",
              "Resolving deltas": "Resolving", "Updating files": "Writing files"}


def start_clone(clone: Clone, on_done) -> None:
    def run():
        try:
            clone.path.parent.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
            cmd = [git(), "-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never", "clone", "--progress",
                   "--", clone.url, str(clone.path)]
            clone.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                          env=env, creationflags=NO_WINDOW)
            split = parsers.SplitLines()
            assert clone.proc.stdout is not None
            while True:
                chunk = clone.proc.stdout.read1(4096)  # type: ignore[attr-defined]
                if not chunk:
                    break
                for seg in split.feed(chunk.decode("utf-8", "replace")):
                    _clone_line(clone, seg)
            for seg in split.flush():
                _clone_line(clone, seg)
            code = clone.proc.wait()
            clone.proc.stdout.close()
            if clone.state == "cancelled":
                shutil.rmtree(clone.path, ignore_errors=True)
                return
            if code != 0:
                tail = [l for l in clone.lines if l.strip()][-3:]
                clone.error = " ".join(tail) or "git clone failed."
                clone.state = "failed"
                shutil.rmtree(clone.path, ignore_errors=True)
                return
            clone.percent, clone.phase, clone.state = 100.0, "Done", "done"
            on_done(clone)
        except WorkspaceError as e:
            clone.state, clone.error = "failed", str(e)
        except Exception as e:  # report, never hang the bar
            clone.state, clone.error = "failed", f"{type(e).__name__}: {e}"

    threading.Thread(target=run, name=f"clone-{clone.id}", daemon=True).start()


def _clone_line(clone: Clone, seg: str) -> None:
    s = seg.strip()
    if not s:
        return
    clone.lines = (clone.lines + [s])[-40:]
    s = s.removeprefix("remote: ")
    m = _progress.match(s)
    if m:
        lo, hi = PHASE_SHARE[m.group(1)]
        clone.phase = PHASE_NAME[m.group(1)]
        clone.percent = max(clone.percent, lo + (hi - lo) * int(m.group(2)) / 100)


def cancel_clone(clone: Clone) -> None:
    if clone.state == "running":
        clone.state = "cancelled"
        if clone.proc and clone.proc.poll() is None:
            clone.proc.terminate()


def unique_dir(name: str) -> Path:
    root = repos_root()
    p, n = root / name, 2
    while p.exists():
        p, n = root / f"{name}-{n}", n + 1
    return p


def pull(root: Path) -> str:
    return _git(root, "pull", "--ff-only", timeout=600).strip() or "Up to date."


# ---- paths --------------------------------------------------------------------------------------------

def resolve(root: Path, rel: str, for_write: bool = False) -> Path:
    root = root.resolve()
    rel = (rel or ".").replace("\\", "/").strip()
    p = (root / rel.lstrip("/")).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
    if p != root and root not in p.parents:
        raise WorkspaceError(f"{rel} is outside the workspace.")
    if for_write and ".git" in p.relative_to(root).parts:
        raise WorkspaceError("Files inside .git cannot be changed.")
    return p


def rel(root: Path, p: Path) -> str:
    return p.resolve().relative_to(root.resolve()).as_posix() or "."


def _tracked(root: Path) -> list[str] | None:
    """Files Git knows about plus new files it does not ignore; None when this is not a Git folder."""
    if not is_git(root) or not shutil.which("git"):
        return None
    try:
        out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", timeout=60)
    except WorkspaceError:
        return None
    return sorted({f for f in out.split("\0") if f})


def _walk(root: Path, limit: int = 20000) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".git"))
        for f in sorted(filenames):
            out.append(Path(dirpath, f).relative_to(root).as_posix())
            if len(out) >= limit:
                return out
    return out


def all_files(root: Path) -> list[str]:
    files = _tracked(root)
    return [f for f in (files if files is not None else _walk(root)) if (root / f).is_file()]


def _is_text(data: bytes) -> bool:
    return b"\0" not in data[:8192]


# ---- the model's file tools ----------------------------------------------------------------------------

def list_files(root: Path, path: str = ".", depth: int = 2) -> str:
    base = resolve(root, path)
    if not base.is_dir():
        raise WorkspaceError(f"{path} is not a folder.")
    prefix = rel(root, base)
    prefix = "" if prefix == "." else prefix + "/"
    depth = max(1, min(int(depth or 2), 6))
    entries: dict[str, int] = {}
    for f in all_files(root):
        if not f.startswith(prefix):
            continue
        parts = f[len(prefix):].split("/")
        if len(parts) <= depth:
            entries[f[len(prefix):]] = 0
        else:
            d = "/".join(parts[:depth]) + "/"
            entries[d] = entries.get(d, 0) + 1
    if not entries:
        return f"{prefix or '.'}: no files."
    lines = []
    for k in sorted(entries):
        lines.append(f"{k}  ({entries[k]} files)" if k.endswith("/") else k)
        if len(lines) >= MAX_LIST:
            lines.append(f"… {len(entries) - MAX_LIST} more. List a smaller folder.")
            break
    return "\n".join(lines)


def read_file(root: Path, path: str, start: int | None = None, end: int | None = None) -> str:
    p = resolve(root, path)
    if not p.is_file():
        raise WorkspaceError(f"{path} was not found.")
    data = p.read_bytes()
    if not _is_text(data):
        return f"{path} is a binary file ({len(data)} bytes)."
    lines = data.decode("utf-8", "replace").splitlines()
    total = len(lines)
    a = max(1, int(start or 1))
    b = min(total, int(end) if end else a + MAX_READ_LINES - 1)
    out, size = [], 0
    for i in range(a, b + 1):
        s = f"{i:>5}  {lines[i - 1]}"
        size += len(s) + 1
        if size > MAX_READ_CHARS:
            b = i - 1
            break
        out.append(s)
    head = f"{path}: lines {a}-{b} of {total}" if total else f"{path}: empty file"
    more = f"\n… more after line {b}. Read with start_line={b + 1}." if b < total else ""
    return head + "\n" + "\n".join(out) + more


def search_files(root: Path, pattern: str, path: str = ".", glob: str = "") -> str:
    base = resolve(root, path)
    prefix = rel(root, base)
    try:
        rx = re.compile(pattern)
    except re.error:
        rx = re.compile(re.escape(pattern))
    hits = []
    for f in all_files(root):
        if prefix != "." and not (f == prefix or f.startswith(prefix + "/")):
            continue
        if glob and not fnmatch.fnmatch(f, glob) and not fnmatch.fnmatch(f.rsplit("/", 1)[-1], glob):
            continue
        try:
            data = (root / f).read_bytes()
        except OSError:
            continue
        if len(data) > 2_000_000 or not _is_text(data):
            continue
        for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if rx.search(line):
                hits.append(f"{f}:{n}: {line.strip()[:200]}")
                if len(hits) >= MAX_MATCHES:
                    return "\n".join(hits) + f"\n… stopped at {MAX_MATCHES} matches. Narrow the search."
    return "\n".join(hits) if hits else "No matches."


def diff_text(path: str, old: str, new: str) -> str:
    d = difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{path}", f"b/{path}", lineterm="", n=3)
    return "\n".join(d)


@dataclass
class Change:
    """A file change the model asks for. It is shown, approved, then applied."""
    path: str
    old: str | None   # None: a new file
    new: str

    @property
    def diff(self) -> str:
        return diff_text(self.path, self.old or "", self.new)

    @property
    def added(self) -> int:
        return sum(1 for l in self.diff.splitlines() if l.startswith("+") and not l.startswith("+++"))

    @property
    def removed(self) -> int:
        return sum(1 for l in self.diff.splitlines() if l.startswith("-") and not l.startswith("---"))


def plan_write(root: Path, path: str, content: str) -> Change:
    p = resolve(root, path, for_write=True)
    if p.is_dir():
        raise WorkspaceError(f"{path} is a folder.")
    old = None
    if p.exists():
        data = p.read_bytes()
        if not _is_text(data):
            raise WorkspaceError(f"{path} is a binary file.")
        old = data.decode("utf-8", "replace")
    return Change(rel(root, p), old, content)


def plan_edit(root: Path, path: str, old_text: str, new_text: str, replace_all: bool = False) -> Change:
    p = resolve(root, path, for_write=True)
    if not p.is_file():
        raise WorkspaceError(f"{path} was not found. Use write_file to make a new file.")
    data = p.read_bytes()
    if not _is_text(data):
        raise WorkspaceError(f"{path} is a binary file.")
    text = data.decode("utf-8", "replace")
    if not old_text:
        raise WorkspaceError("old_text is empty.")
    n = text.count(old_text)
    if n == 0:
        # line endings differ on Windows files: try again with the file's own
        if "\r\n" in text and "\r\n" not in old_text:
            crlf_old, crlf_new = old_text.replace("\n", "\r\n"), new_text.replace("\n", "\r\n")
            if text.count(crlf_old):
                return plan_edit_exact(root, p, text, crlf_old, crlf_new, replace_all)
        raise WorkspaceError(f"old_text was not found in {path}. Read the file again and copy the text exactly.")
    return plan_edit_exact(root, p, text, old_text, new_text, replace_all)


def plan_edit_exact(root: Path, p: Path, text: str, old_text: str, new_text: str, replace_all: bool) -> Change:
    n = text.count(old_text)
    if n > 1 and not replace_all:
        raise WorkspaceError(f"old_text is found {n} times in {rel(root, p)}. Give more context, or set replace_all.")
    new = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
    return Change(rel(root, p), text, new)


def apply(root: Path, change: Change) -> str:
    p = resolve(root, change.path, for_write=True)
    if change.old is not None and p.exists():
        now = p.read_bytes().decode("utf-8", "replace")
        if now != change.old:
            raise WorkspaceError(f"{change.path} changed on disk after the edit was planned. Read it again.")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(change.new)
    verb = "Created" if change.old is None else "Edited"
    return f"{verb} {change.path} (+{change.added} -{change.removed})."


# ---- commands -------------------------------------------------------------------------------------------

def run_command(root: Path, command: str, timeout: float = 120, on_output=None, cancelled: threading.Event | None = None) -> str:
    """Run one shell command in the workspace. Output comes back as it arrives, and in full at the end."""
    timeout = max(5, min(float(timeout or 120), 1800))
    if sys.platform == "win32":
        args, flags = command, NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        kw = {"shell": True}
    else:
        args, flags = ["/bin/bash", "-lc", command] if Path("/bin/bash").exists() else ["/bin/sh", "-c", command], 0
        kw = {"start_new_session": True}
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", PYTHONUNBUFFERED="1", PAGER="cat", GIT_PAGER="cat")
    proc = subprocess.Popen(args, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, creationflags=flags, **kw)
    chunks: list[str] = []
    size = 0
    reason = ""
    stop = threading.Event()

    def watch():
        nonlocal reason
        t0 = time.monotonic()
        while not stop.wait(0.2):
            if cancelled is not None and cancelled.is_set():
                reason = "stopped"
            elif time.monotonic() - t0 > timeout:
                reason = f"timed out after {int(timeout)} s"
            else:
                continue
            _kill(proc)
            return

    threading.Thread(target=watch, daemon=True).start()
    assert proc.stdout is not None
    try:
        while True:
            chunk = proc.stdout.read1(8192)  # type: ignore[attr-defined]
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace")
            size += len(text)
            chunks.append(text)
            if on_output:
                on_output(text)
        code = proc.wait()
    finally:
        stop.set()
        proc.stdout.close()
    out = "".join(chunks)
    if len(out) > MAX_OUTPUT:
        half = MAX_OUTPUT // 2
        out = out[:half] + f"\n… {len(out) - MAX_OUTPUT} characters cut …\n" + out[-half:]
    end = f"[{reason}]" if reason else f"[exit code {code}]"
    return (out.rstrip() + "\n" if out.strip() else "") + end


def _kill(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


# ---- changes since the last commit ----------------------------------------------------------------------

def changes(root: Path) -> list[dict]:
    """Each changed file with its diff against the last commit (new files: their whole text)."""
    if not is_git(root):
        return []
    out = []
    for line in _git(root, "status", "--porcelain=v1", "-uall").splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if code == "??":
            p = root / path
            try:
                data = p.read_bytes()
            except OSError:
                continue
            d = diff_text(path, "", data.decode("utf-8", "replace")) if _is_text(data) and len(data) < 400_000 else ""
            out.append({"path": path, "status": "new", "diff": d})
        else:
            try:
                d = _git(root, "diff", "HEAD", "--", path)
            except WorkspaceError:
                d = ""
            status = "deleted" if "D" in code else "modified"
            out.append({"path": path, "status": status, "diff": d[:200_000]})
    return out
