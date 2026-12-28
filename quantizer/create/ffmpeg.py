"""FFmpeg for video with sound.

sd-server writes silent WebM itself; for WebM with sound it runs FFmpeg (VP9 video with libvpx-vp9, Opus sound with
libopus), found through SD_FFMPEG_PATH or PATH. Without FFmpeg a job with sound fails at its last step.

The app takes ffmpeg.exe from Gyan's FFmpeg essentials build for Windows (it has libvpx and libopus). It reads only
that member of the release zip, with HTTP range requests: the zip's end record and central directory, then the
member's local header and compressed data. The result must match the pinned size and CRC-32.
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import threading
import urllib.request
import zlib
from pathlib import Path

from .. import system

EXE = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

# Gyan's FFmpeg 9.1 essentials build (GPL), a fixed release: https://www.gyan.dev/ffmpeg/builds/
SOURCE = {
    "url": "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
    "member": "ffmpeg-9.1-essentials_build/bin/ffmpeg.exe",
    "size": 110590976,          # bytes of ffmpeg.exe
    "packed": 38917468,         # bytes to download (the compressed member)
    "crc": 2111371547,
    "page": "https://www.gyan.dev/ffmpeg/builds/",
}
CHUNK = 1 << 20
TIMEOUT = 60


class FFmpegError(Exception):
    pass


def own_path() -> Path:
    return system.SETTINGS_DIR / "create" / "ffmpeg" / EXE


def find() -> str | None:
    """The FFmpeg that sd-server will use: the app's own copy, else one on PATH."""
    p = own_path()
    if p.is_file() and p.stat().st_size == SOURCE["size"]:
        return str(p)
    return shutil.which("ffmpeg")


def _range(url: str, start: int, end: int) -> bytes:
    req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}", "User-Agent": "Enkefalos-IQ"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if r.status != 206:
            raise FFmpegError("The FFmpeg download server does not allow partial downloads.")
        return r.read()


def _total(url: str) -> int:
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": "Enkefalos-IQ"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        cr = r.headers.get("Content-Range") or ""
        if r.status != 206 or "/" not in cr:
            raise FFmpegError("The FFmpeg download server does not allow partial downloads.")
        return int(cr.rsplit("/", 1)[1])


def locate(url: str, member: str) -> dict:
    """Where the member's compressed data is: {offset, packed, size, crc, method}."""
    total = _total(url)
    tail = _range(url, max(0, total - 65557), total - 1)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        raise FFmpegError("The FFmpeg download is not a zip file.")
    cd_size, cd_off = struct.unpack("<II", tail[i + 12:i + 20])
    cd = _range(url, cd_off, cd_off + cd_size - 1)
    p = 0
    while p + 46 <= len(cd) and cd[p:p + 4] == b"PK\x01\x02":
        method, = struct.unpack("<H", cd[p + 10:p + 12])
        crc, packed, size = struct.unpack("<III", cd[p + 16:p + 28])
        nl, el, cl = struct.unpack("<HHH", cd[p + 28:p + 34])
        local, = struct.unpack("<I", cd[p + 42:p + 46])
        name = cd[p + 46:p + 46 + nl].decode("utf-8", "replace")
        if name == member:
            head = _range(url, local, local + 29)
            if head[:4] != b"PK\x03\x04":
                raise FFmpegError("The FFmpeg zip file is damaged.")
            lnl, lel = struct.unpack("<HH", head[26:30])
            return {"offset": local + 30 + lnl + lel, "packed": packed, "size": size, "crc": crc, "method": method}
        p += 46 + nl + el + cl
    raise FFmpegError(f"{member} is not in the FFmpeg zip file.")


def download(dest: Path, on_bytes=None, cancelled: threading.Event | None = None, source: dict | None = None) -> Path:
    """Fetch ffmpeg into dest (a file path). on_bytes(n) gets the downloaded byte count. Returns dest."""
    src = source or SOURCE
    where = locate(src["url"], src["member"])
    if where["size"] != src["size"] or (src.get("crc") and where["crc"] != src["crc"]):
        raise FFmpegError("The FFmpeg download is not the expected file.")
    if where["method"] not in (0, 8):
        raise FFmpegError("The FFmpeg zip file uses an unknown compression method.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    inflate = zlib.decompressobj(-15) if where["method"] == 8 else None
    crc = got = written = 0
    req = urllib.request.Request(src["url"], headers={
        "Range": f"bytes={where['offset']}-{where['offset'] + where['packed'] - 1}", "User-Agent": "Enkefalos-IQ"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as out:
            if r.status != 206:
                raise FFmpegError("The FFmpeg download server does not allow partial downloads.")
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise FFmpegError("Cancelled.")
                block = r.read(CHUNK)
                if not block:
                    break
                got += len(block)
                data = inflate.decompress(block) if inflate else block
                crc = zlib.crc32(data, crc)
                written += len(data)
                out.write(data)
                if on_bytes:
                    on_bytes(got)
            if inflate:
                rest = inflate.flush()
                crc = zlib.crc32(rest, crc)
                written += len(rest)
                out.write(rest)
        if got != where["packed"] or written != where["size"] or crc != where["crc"]:
            raise FFmpegError("The FFmpeg download was incomplete or damaged. Try again.")
        if sys.platform != "win32":
            os.chmod(part, 0o755)
        os.replace(part, dest)
        return dest
    finally:
        if part.exists():
            part.unlink(missing_ok=True)
