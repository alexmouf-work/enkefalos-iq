"""WebM to MP4: every video is saved as MP4 (H.264 video, AAC sound), which more players and sites accept.

sd-server writes WebM (VP9, with Opus sound when there is sound). FFmpeg re-encodes it: libx264 at CRF 18 (close to
the WebM's own quality), yuv420p (the pixel format players expect), even width and height (H.264 needs them), AAC
sound at 192 kbit/s, and the index at the start of the file (+faststart), so a player can start before the end.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT = 900


class ConvertError(Exception):
    pass


def mp4_args(src: Path, dst: Path) -> list[str]:
    return ["-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(src),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4", str(dst)]


def to_mp4(src: Path, ffmpeg: str, cancelled: threading.Event | None = None) -> Path:
    """Write src's MP4 beside it and return its path. src stays; the caller removes it."""
    dst = src.with_suffix(".mp4")
    part = src.with_name(src.stem + ".mp4.part")
    proc = subprocess.Popen([ffmpeg, *mp4_args(src, part)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, creationflags=NO_WINDOW, start_new_session=sys.platform != "win32")
    err: list[bytes] = []
    reader = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
    reader.start()
    end = time.monotonic() + TIMEOUT
    try:
        while proc.poll() is None:
            if cancelled is not None and cancelled.is_set():
                proc.kill()
                proc.wait()
                raise ConvertError("Stopped.")
            if time.monotonic() > end:
                proc.kill()
                proc.wait()
                raise ConvertError("FFmpeg took too long.")
            time.sleep(0.1)
        reader.join(5)
        if proc.returncode != 0:
            text = b"".join(err).decode("utf-8", "replace").strip().splitlines()
            raise ConvertError("FFmpeg failed: " + (text[-1] if text else f"exit code {proc.returncode}"))
        if not part.is_file() or part.stat().st_size == 0:
            raise ConvertError("FFmpeg wrote no file.")
        os.replace(part, dst)
        return dst
    finally:
        reader.join(2)
        proc.stderr.close()
        if part.exists():
            part.unlink(missing_ok=True)
