"""Put stable-diffusion.cpp in the app folder for the installer: python packaging/fetch_sd.py DEST [--tag master-N-sha]

DEST/stable-diffusion.cpp/bin  the Windows CUDA 12 build (sd-server, sd-cli), its CUDA runtime, and the Microsoft
                               Visual C++ runtime it links to (--vc-runtime: copied from the build machine's Visual Studio)
DEST/stable-diffusion.cpp/VERSION  the release tag

The CUDA build links to the NVIDIA driver (nvcuda.dll): it does not start on a computer without one. --build cpu takes
the CPU build of the same release instead; the Windows build machine has no NVIDIA card and checks the app with it.
Uses the GitHub API (GITHUB_TOKEN if set). Runs in the Windows build, not on users' PCs.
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
BUILDS = {"cuda": re.compile(r"^sd-master-[0-9a-f]+-bin-win-cuda12-x64\.zip$"),
          "cpu": re.compile(r"^sd-master-[0-9a-f]+-bin-win-cpu-x64\.zip$")}
RUNTIME = re.compile(r"^cudart-sd-bin-win-cu12-x64\.zip$")
NEED = ("sd-server.exe", "sd-cli.exe")
# what the release's DLLs import from the Visual C++ runtime (the api-ms-win-crt files are part of Windows 10 and 11)
VC_DLLS = ("msvcp140.dll", "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcomp140.dll")


def pick_assets(assets: list[dict], kind: str = "cuda") -> list[dict]:
    build = next((a for a in assets if BUILDS[kind].match(a["name"])), None)
    runtime = next((a for a in assets if RUNTIME.match(a["name"])), None)
    if not build or (kind == "cuda" and not runtime):
        raise SystemExit(f"No Windows {kind} build in this release: " + ", ".join(a["name"] for a in assets))
    return [build, runtime] if kind == "cuda" else [build]


def find_release(tag: str, kind: str = "cuda") -> tuple[dict, list[dict]]:
    if tag != "latest":
        rel = json.loads(get(f"{API}/tags/{tag}"))
        return rel, pick_assets(rel["assets"], kind)
    for rel in json.loads(get(f"{API}?per_page=20")):
        if rel.get("draft"):
            continue
        try:
            return rel, pick_assets(rel["assets"], kind)
        except SystemExit:
            continue
    raise SystemExit(f"No recent stable-diffusion.cpp release has a Windows {kind} build.")


def vc_runtime_dir() -> Path:
    """The newest x64 Visual C++ runtime folder of the Visual Studio on this computer (VC\\Redist\\MSVC)."""
    import os
    import subprocess
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                   "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not vswhere.is_file():
        raise SystemExit("--vc-runtime: Visual Studio not found (no vswhere.exe)")
    roots = subprocess.run([str(vswhere), "-all", "-products", "*", "-property", "installationPath"],
                           capture_output=True, text=True, check=True).stdout.split()
    found = sorted((d for r in roots for d in Path(r).glob("VC/Redist/MSVC/*/x64") if d.is_dir()),
                   key=lambda d: [int(x) if x.isdigit() else 0 for x in d.parent.name.split(".")])
    if not found:
        raise SystemExit("--vc-runtime: no VC\\Redist\\MSVC\\*\\x64 folder in Visual Studio")
    return found[-1]


def copy_vc_runtime(dest: Path) -> None:
    base = vc_runtime_dir()
    have = {f.name.lower(): f for d in base.glob("Microsoft.VC*.*") if d.is_dir() for f in d.glob("*.dll")}
    missing = [n for n in VC_DLLS if n not in have]
    if missing:
        raise SystemExit(f"--vc-runtime: not in {base}: {', '.join(missing)}")
    for n in VC_DLLS:
        shutil.copy2(have[n], dest / have[n].name)
    print(f"Visual C++ runtime from {base}: {', '.join(VC_DLLS)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dest", type=Path)
    ap.add_argument("--tag", default=DEFAULT_TAG)
    ap.add_argument("--build", choices=sorted(BUILDS), default="cuda")
    ap.add_argument("--vc-runtime", action="store_true", help="copy the Visual C++ runtime DLLs beside the programs")
    a = ap.parse_args()
    rel, assets = find_release(a.tag or DEFAULT_TAG, a.build)
    tag = rel["tag_name"]
    root = a.dest / "stable-diffusion.cpp"
    if root.exists():
        shutil.rmtree(root)
    for asset in assets:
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
    if a.vc_runtime:
        copy_vc_runtime(root / "bin")
    (root / "VERSION").write_text(tag + "\n", encoding="utf-8")
    print(f"stable-diffusion.cpp {tag} in {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
