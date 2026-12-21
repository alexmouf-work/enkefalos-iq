"""Starting and stopping the app: shared by app.py (browser) and desktop.py (the desktop window)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from . import system

log = logging.getLogger("quantizer")


def setup_logging() -> None:
    system.SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(system.LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)


def job_running(httpd) -> bool:
    job = httpd.RequestHandlerClass.state.job
    return bool(job and job.state == "running")


def stop(httpd, say=print) -> None:
    """Stop a running job, the model server and the store. Safe to call twice."""
    state = httpd.RequestHandlerClass.state
    job = state.job
    if job and job.state == "running":
        say("Pausing the running job, so it can carry on later...")
        job.pause()
        job.wait(timeout=15)
    state.infer.shutdown()
    state.create.stop()
