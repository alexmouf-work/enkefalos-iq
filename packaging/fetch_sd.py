"""Put stable-diffusion.cpp in the app folder for the installer: python packaging/fetch_sd.py DEST [--tag master-N-sha]

DEST/stable-diffusion.cpp/bin  the Windows CUDA 12 build (sd-server, sd-cli) and its CUDA runtime
DEST/stable-diffusion.cpp/VERSION  the release tag

The CUDA build loads its GPU and CPU parts at run time, so it also runs on a computer without an NVIDIA card (on the
processor, slowly). Uses the GitHub API (GITHUB_TOKEN if set). Runs in the Windows build, not on users' PCs.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_llama import get, unzip  # noqa: E402

API = "https://api.github.com/repos/leejet/stable-diffusion.cpp/releases"
# the tested release; "latest" takes the newest one with a Windows CUDA 12 build
DEFAULT_TAG = "master-1281-b76a6c3"
BUILD = re.compile(r"^sd-master-[0-9a-f]+-bin-win-cuda12-x64\.zip$")
RUNTIME = re.compile(r"^cudart-sd-bin-win-cu12-x64\.zip$")
NEED = ("sd-server.exe", "sd-cli.exe")


def pick_assets(assets: list[dict]) -> tuple[dict, dict]:
    build = next((a for a in assets if BUILD.match(a["name"])), None)
    runtime = next((a for a in assets if RUNTIME.match(a["name"])), None)
    if not build or not runtime:
        raise SystemExit("No Windows CUDA 12 build with its runtime in this release: "
                         + ", ".join(a["name"] for a in assets))
    return build, runtime


def find_release(tag: str) -> tuple[dict, tuple[dict, dict]]:
    if tag != "latest":
        rel = json.loads(get(f"{API}/tags/{tag}"))
        return rel, pick_assets(rel["assets"])
    for rel in json.loads(get(f"{API}?per_page=20")):
        if rel.get("draft"):
            continue
        try:
            return rel, pick_assets(rel["assets"])
        except SystemExit:
            continue
    raise SystemExit("No recent stable-diffusion.cpp release has a Windows CUDA 12 build.")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dest", type=Path)
    ap.add_argument("--tag", default=DEFAULT_TAG)
    a = ap.parse_args()
    rel, (build, runtime) = find_release(a.tag or DEFAULT_TAG)
    tag = rel["tag_name"]
    root = a.dest / "stable-diffusion.cpp"
    if root.exists():
        shutil.rmtree(root)
    for asset in (build, runtime):
        print(f"{tag}: {asset['name']} ({asset['size'] / 1e6:.0f} MB)", flush=True)
        unzip(get(asset["browser_download_url"]), root / "bin")
    # the release zip may keep a folder level; the app looks for the programs in bin/
    for need in NEED:
        if not (root / "bin" / need).is_file():
            found = next(root.rglob(need), None)
            if not found:
                raise SystemExit(f"missing after download: {need}")
            for f in found.parent.iterdir():
                shutil.move(str(f), str(root / "bin" / f.name))
    for f in (root / "bin").glob("start-server.*"):
        f.unlink()
    (root / "VERSION").write_text(tag + "\n", encoding="utf-8")
    print(f"stable-diffusion.cpp {tag} in {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
