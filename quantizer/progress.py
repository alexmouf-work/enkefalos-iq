"""Time so far and time left.

A stage that is running measures its own speed over the last WINDOW seconds. A stage that has not started
gets a guess: the speed measured on an earlier stage of the same kind in this job, or a default. The whole
job's progress is time-weighted, elapsed / (elapsed + left), so the bar moves at an even pace when the guesses
are right.
"""

from __future__ import annotations

import time
from collections import deque

WINDOW = 20.0      # seconds of history behind a running stage's speed
MIN_SAMPLE = 3.0   # seconds before a measured speed is trusted

# Default speeds for stages that have not started, per kind, in the stage's unit per second.
# Measured on a desktop with an NVMe disk; a stage replaces its guess with its own speed once it runs.
DEFAULT_RATES = {
    "download": 40e6,        # bytes/s
    "convert": 250e6,        # bytes written/s
    "copy": 150e6,           # weights/s (llama-quantize to a measuring copy)
    "quantize": 120e6,       # weights/s
    "imatrix": None,         # chunks/s: depends on the model's size, see imatrix_rate()
    "cleanup": None,
}

# Seconds each program takes to start before it reports anything (the converter imports torch).
OVERHEAD = {"download": 3.0, "convert": 6.0, "copy": 1.0, "imatrix": 3.0, "quantize": 1.0, "cleanup": 0.0}


def imatrix_rate(model_bytes: int) -> float:
    """Chunks a second for a model of this size: about 0.5 s per chunk per GB of model (a guess)."""
    gb = max(model_bytes / 1e9, 0.05)
    return 1.0 / (0.5 * gb)


class RateMeter:
    def __init__(self) -> None:
        self.samples: deque[tuple[float, float]] = deque()
        self.start: float | None = None

    def add(self, done: float, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.start is None:
            self.start = now
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[1][0] > WINDOW:
            self.samples.popleft()

    def rate(self, now: float | None = None) -> float | None:
        if len(self.samples) < 2 or self.start is None:
            return None
        now = time.monotonic() if now is None else now
        t0, d0 = self.samples[0]
        t1, d1 = self.samples[-1]
        if t1 - self.start < MIN_SAMPLE or t1 <= t0 or d1 <= d0:
            return None
        return (d1 - d0) / (t1 - t0)


def stage_left(done: float, total: float | None, rate: float | None, guess: float | None,
               elapsed: float) -> float | None:
    """Seconds left in a running stage."""
    if total is None:
        return guess - elapsed if guess is not None and guess > elapsed else guess
    remaining = max(total - done, 0)
    if rate:
        return remaining / rate
    if guess is not None:
        if done > 0 and total:
            # scale the guess by what is left
            return max(guess * remaining / total, 0)
        return max(guess - elapsed, 0)
    return None


def overall(stages: list[dict], now_elapsed: float) -> tuple[float, float | None]:
    """(fraction done, seconds left) for the whole job, from the stages' own times."""
    left = 0.0
    unknown = False
    for s in stages:
        if s["state"] in ("done", "skipped", "failed", "cancelled"):
            continue
        t = s.get("left")
        if t is None:
            t = s.get("guess")
        if t is None:
            unknown = True
            continue
        left += t
    total = now_elapsed + left
    frac = now_elapsed / total if total > 0 else 0.0
    if all(s["state"] in ("done", "skipped") for s in stages):
        frac = 1.0
    return min(frac, 0.999 if left > 0 else 1.0), (None if unknown and left == 0 else left)
