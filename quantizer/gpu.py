"""One user of the graphics card at a time: the chat model (llama-server) or image and video (sd-server).

A 12 GB card holds one large model, not two. Before one part loads a model it claims the card, and every other
part that registered a release function lets go of it.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger("quantizer.gpu")
_lock = threading.Lock()
_release: dict[str, Callable[[], None]] = {}


def register(name: str, release: Callable[[], None]) -> None:
    with _lock:
        _release[name] = release


def claim(name: str) -> None:
    """Make every other registered user release the card. Release functions must not call claim()."""
    with _lock:
        others = [(n, f) for n, f in _release.items() if n != name]
    for n, f in others:
        try:
            f()
        except Exception:
            log.exception("%s did not release the graphics card", n)
