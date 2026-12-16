"""Put llama.cpp in the app folder for the installer: python packaging/fetch_llama.py DEST [--tag bNNNN]

DEST/llama.cpp/bin  the Windows CUDA 12 build and its CUDA runtime (the CPU runs it when there is no NVIDIA card)
DEST/llama.cpp/src  the converter (convert_hf_to_gguf.py, gguf-py, requirements) of the same release
DEST/llama.cpp/VERSION  the release tag

Uses the GitHub API (GITHUB_TOKEN if set, for its higher rate limit). Runs in the Windows build, not on users' PCs.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

API = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
CUDA = re.compile(r"^llama-(b\d+)-bin-win-cuda-(12\.\d+)-x64\.zip$")
CUDART = re.compile(r"^cudart-llama-bin-win-cuda-(12\.\d+)-x64\.zip$")
SRC_KEEP = ("convert_hf_to_gguf.py", "gguf-py/", "requirements/", "requirements.txt", "LICENSE")


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "enkefalos-iq-build"})
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read()


def pick_assets(assets: list[dict]) -> tuple[dict, dict]:
    """The newest CUDA 12 build and the runtime of the same CUDA version."""
    builds = {}
    runtimes = {}
    for a in assets:
        m = CUDA.match(a["name"])
        if m:
            builds[m.group(2)] = a
        m = CUDART.match(a["name"])
        if m:
            runtimes[m.group(1)] = a
    both = sorted((v for v in builds if v in runtimes), key=lambda v: [int(x) for x in v.split(".")])
    if not both:
        raise SystemExit("No CUDA 12 build with a matching runtime in this release: "
                         + ", ".join(a["name"] for a in assets))
    v = both[-1]
    return builds[v], runtimes[v]


def find_release(tag: str) -> tuple[dict, tuple[dict, dict]]:
    """The release with this tag; for "latest", the newest release that has a Windows CUDA 12 build. llama.cpp's
    newest release can be a marker with no programs, and its builds can be marked as pre-releases."""
    if tag != "latest":
        rel = json.loads(get(f"{API}/tags/{tag}"))
        return rel, pick_assets(rel["assets"])
    seen = []
    releases = json.loads(get(f"{API}?per_page=40"))
    for rel in releases:
        if rel.get("draft"):
            continue
        try:
            return rel, pick_assets(rel["assets"])
        except SystemExit:
            names = [x["name"] for x in rel["assets"]]
            seen.append(f"{rel['tag_name']} ({len(names)} files: {', '.join(names[:8])})")
    raise SystemExit(f"No recent release ({len(releases)} read) has a Windows CUDA 12 build:\n" + "\n".join(seen[:5]))


def unzip(data: bytes, dest: Path, keep=None, strip_top: bool = False) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename
            if strip_top:
                name = name.split("/", 1)[1] if "/" in name else ""
            if not name or name.endswith("/"):
                continue
            if keep and not any(name == k or (k.endswith("/") and name.startswith(k)) for k in keep):
                continue
            out = dest / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dest", type=Path)
    ap.add_argument("--tag", default="latest")
    a = ap.parse_args()
    rel, (build, runtime) = find_release(a.tag)
    tag = rel["tag_name"]
    root = a.dest / "llama.cpp"
    if root.exists():
        shutil.rmtree(root)
    for asset in (build, runtime):
        print(f"{tag}: {asset['name']} ({asset['size'] / 1e6:.0f} MB)", flush=True)
        unzip(get(asset["browser_download_url"]), root / "bin")
    print(f"{tag}: converter source", flush=True)
    unzip(get(f"https://github.com/ggml-org/llama.cpp/archive/refs/tags/{tag}.zip"), root / "src",
          keep=SRC_KEEP, strip_top=True)
    (root / "VERSION").write_text(tag + "\n", encoding="utf-8")
    for need in ("bin/llama-server.exe", "bin/llama-quantize.exe", "bin/llama-imatrix.exe",
                 "src/convert_hf_to_gguf.py"):
        if not (root / need).is_file():
            raise SystemExit(f"missing after download: {need}")
    print(f"llama.cpp {tag} in {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
