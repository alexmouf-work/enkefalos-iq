"""Windows check: the app updates a one-user install in a folder the user chose, in place.

Before 0.1.6 the app guessed "all users" from any folder outside %LOCALAPPDATA%. Windows then asked for permission,
and Setup put a second copy in Program Files while the shortcuts kept opening the first one, which found the same
update again at every start. This check installs into such a folder, updates it with the app's own installer
arguments, and checks that no second copy appears and that the shortcuts still open this folder.

Run: python packaging/update_check.py <installer.exe> <folder>
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quantizer import updater  # noqa: E402


def target(lnk: Path) -> str:
    ps = f"(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}').TargetPath"
    return subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.strip()


def main() -> int:
    installer, folder = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    exe = folder / "Enkefalos IQ.exe"
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Enkefalos IQ.lnk"
    desktop = Path(os.environ["USERPROFILE"]) / "Desktop/Enkefalos IQ.lnk"
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Enkefalos IQ"

    first = [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", f"/DIR={folder}",
             "/TASKS=desktopicon"]
    subprocess.run(first, check=True, timeout=600)
    assert exe.is_file(), f"not installed in {folder}"
    print("registered:", updater.registered_dirs())

    with tempfile.TemporaryDirectory() as work:
        u = updater.Updater(enabled=True, folder=Path(work))
        u.app_dir = folder
        u.mode = updater.install_mode(folder)
        assert u.mode == "user", f"a one-user install in {folder} was taken for {u.mode}"
        u.installer = installer
        args = u.install_args(relaunch=False)
        print("update:", " ".join(args))
        subprocess.run(args, check=True, timeout=600)
        log = (Path(work) / "install.log").read_text("utf-8", "replace")

    assert str(exe).lower() in log.lower(), "the update did not write into the installed folder"
    reg = updater.registered_dirs()
    assert "all" not in reg, f"the update registered an install for all users: {reg}"
    assert not program_files.exists(), f"the update made a second copy in {program_files}"
    for lnk in (start_menu, desktop):
        assert lnk.is_file(), f"{lnk} is missing after the update"
        assert Path(target(lnk)) == exe, f"{lnk} opens {target(lnk)}, not {exe}"
    print("update in place: same folder, no second copy, shortcuts open", exe)

    subprocess.run([str(folder / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True,
                   timeout=300)
    return 0


if __name__ == "__main__":
    sys.exit(main())
