"""Stopping a child program and every program it started."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def kill_tree(proc: subprocess.Popen, grace: float = 5.0) -> None:
    """Stop proc and its children. Safe to call on a process that has already ended.

    Windows: taskkill /T ends the whole tree. A console signal cannot reach a child that has no console,
    and a venv's python.exe is a launcher that starts the real python as its own child.
    POSIX: the process group, when the child leads its own (start_new_session=True); else the child alone.
    If the child still runs after `grace` seconds, it is killed outright.
    """
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=15)
        elif os.getpgid(proc.pid) == proc.pid:
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (OSError, ProcessLookupError, subprocess.SubprocessError):
        pass

    def last_resort() -> None:
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            try:
                if sys.platform != "win32" and os.getpgid(proc.pid) == proc.pid:
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except (OSError, ProcessLookupError):
                pass

    threading.Thread(target=last_resort, daemon=True).start()
