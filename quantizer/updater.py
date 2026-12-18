"""The installed app updates itself from the public releases.

It checks when it starts, then at each five-minute mark of the clock (13:05, 13:10, ...), whenever it was started.
A newer version is downloaded in the background and checked against the SHA-256 published beside it. It is then
"ready": the app installs it when the user presses Restart now, or when the app closes.

Installing runs the Inno Setup installer silently. The installer waits until this copy of the app has ended (it
holds the mutex RUNNING_MUTEX), installs over it, and starts the new version when asked (/relaunch=1).
It installs into this copy's own folder (/DIR) and in this copy's own mode, read from the installer's record in the
registry. An install for all users needs Windows' permission, so it installs only when the user presses Restart now.

Only the installed Windows app updates itself. Run from the source, the app reports "off".
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, bundle, system

log = logging.getLogger("quantizer.updater")

REPO = "alexmouf-work/enkefalos-iq-releases"
BASE = f"https://github.com/{REPO}/releases"
ASSET = "Enkefalos-IQ-Setup.exe"
INTERVAL = 300                        # seconds between checks, on the marks of the clock
RUNNING_MUTEX = "EnkefalosIQ.Running"  # the installer waits while this exists
DIR = system.SETTINGS_DIR / "updates"
UA = {"User-Agent": f"EnkefalosIQ/{__version__}"}

DETACHED = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: outlives the app


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def seconds_to_next_mark(now: float | None = None, interval: int = INTERVAL) -> float:
    """Seconds until the next multiple of `interval` on the local clock (13:05:00, 13:10:00, ...)."""
    now = time.time() if now is None else now
    local = now + time.localtime(now).tm_gmtoff
    wait = interval - (local % interval)
    return wait if wait > 0.5 else wait + interval


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def latest_version(base: str = BASE, timeout: float = 20) -> str | None:
    """The newest published version, read from where GitHub's /releases/latest points. None when none is."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(f"{base}/latest", headers=UA, method="HEAD")
    try:
        with opener.open(req, timeout=timeout) as r:
            location = r.headers.get("Location", "")
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        location = e.headers.get("Location", "")
    m = re.search(r"/releases/tag/v?([0-9][0-9.]*)$", location)
    return m.group(1) if m else None


APP_ID = "{F528ECFF-A267-4DB1-B678-66CF7A62061F}"   # installer.iss AppId
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"


def app_dir() -> Path:
    """The folder of this copy of the app, as Windows names it (no resolve: a mapped or subst drive stays as it is)."""
    return Path(os.path.abspath(sys.executable)).parent if bundle.FROZEN else bundle.INSTALL


def registered_dirs() -> dict[str, str]:
    """Where the installer recorded the app: {"user": folder} for an install for one user (HKCU),
    {"all": folder} for an install for all users (HKLM). Both can exist."""
    if sys.platform != "win32":
        return {}
    import winreg
    out: dict[str, str] = {}
    for mode, hive in (("user", winreg.HKEY_CURRENT_USER), ("all", winreg.HKEY_LOCAL_MACHINE)):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, UNINSTALL_KEY, 0, winreg.KEY_READ | view) as k:
                    out[mode] = winreg.QueryValueEx(k, "Inno Setup: App Path")[0]
                    break
            except OSError:
                continue
    return out


def _same_dir(a: str | Path, b: str | Path) -> bool:
    norm = lambda p: os.path.normcase(os.path.abspath(str(p)))   # abspath also drops a trailing separator
    return norm(a) == norm(b)


def _writable(folder: Path) -> bool:
    try:
        probe = folder / f".eiq-write-test-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def install_mode(folder: Path, registered: dict[str, str] | None = None) -> str:
    """How this copy was installed: "user" (no administrator rights needed) or "all" (all users).

    The installer's own record decides. Without one, a folder this user can write to is a "user" install.
    The folder alone is not enough: a one-user install can be in any folder the user chose, such as D:\\Apps."""
    reg = registered_dirs() if registered is None else registered
    for mode in ("user", "all"):
        if reg.get(mode) and _same_dir(reg[mode], folder):
            return mode
    return "user" if _writable(folder) else "all"


def running_as_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class Updater:
    def __init__(self, enabled: bool | None = None, base: str = BASE, folder: Path | None = None,
                 current: str = __version__) -> None:
        self.enabled = (bundle.FROZEN and sys.platform == "win32") if enabled is None else enabled
        self.base = base
        self.folder = folder or DIR
        self.current = current
        self.lock = threading.Lock()
        self.state = "idle" if self.enabled else "off"   # off, idle, checking, downloading, ready, installing, error
        self.latest: str | None = None
        self.error: str | None = None
        self.done = 0
        self.total: int | None = None
        self.checked: float | None = None      # wall time of the last finished check
        self.next_check: float | None = None
        self.installer: Path | None = None     # the verified installer, once ready
        self.applied = False
        self._stop = threading.Event()
        self._busy = threading.Lock()
        self._thread: threading.Thread | None = None
        self.app_dir = app_dir()
        self.mode = install_mode(self.app_dir) if self.enabled else "user"

    # ---- the schedule -------------------------------------------------------------------------------

    def start(self) -> None:
        if not self.enabled or self._thread:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="updater")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        self.check()
        while True:
            wait = seconds_to_next_mark()
            with self.lock:
                self.next_check = time.time() + wait
            if self._stop.wait(wait):
                return
            self.check()

    # ---- one check ----------------------------------------------------------------------------------

    def check(self) -> None:
        """Look for a newer version and download it. Never raises; a failure is kept in `error`."""
        if not self.enabled or not self._busy.acquire(blocking=False):
            return
        try:
            with self.lock:
                if self.state in ("ready", "installing"):
                    ready_for = self.latest
                else:
                    ready_for = None
                    self.state = "checking"
            latest = latest_version(self.base)
            with self.lock:
                self.checked = time.time()
                self.error = None
            if not latest or not newer(latest, self.current):
                with self.lock:
                    self.latest = latest
                    if self.state == "checking":
                        self.state = "idle"
                return
            if ready_for and not newer(latest, ready_for):
                return                                         # already have it
            self._download(latest)
        except Exception as e:  # offline, GitHub down, a bad file: try again at the next mark
            log.warning("update check failed: %s", e)
            with self.lock:
                self.error = str(e) or type(e).__name__
                if self.state in ("checking", "downloading"):
                    self.state = "error"
        finally:
            self._busy.release()

    def _download(self, version: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        url = f"{self.base}/download/v{version}/{ASSET}"
        want = self._published_sha256(url + ".sha256")
        target = self.folder / f"Enkefalos-IQ-Setup-{version}.exe"
        if target.is_file() and _sha256(target) == want:
            self._ready(version, target)
            return
        with self.lock:
            self.state, self.latest, self.done, self.total = "downloading", version, 0, None
        part = target.with_suffix(".part")
        h = hashlib.sha256()
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0) or None
            with self.lock:
                self.total = total
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                with self.lock:
                    self.done += len(chunk)
                if self._stop.is_set():
                    raise RuntimeError("stopped")
        if h.hexdigest() != want:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"the downloaded {version} installer does not match its published SHA-256")
        os.replace(part, target)
        self._ready(version, target)

    def _published_sha256(self, url: str) -> str:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
            text = r.read(4096).decode("ascii", "replace")
        m = re.match(r"\s*([0-9a-fA-F]{64})\b", text)
        if not m:
            raise RuntimeError("the release has no valid SHA-256 file")
        return m.group(1).lower()

    def _ready(self, version: str, path: Path) -> None:
        with self.lock:
            self.state, self.latest, self.installer = "ready", version, path
            self.done = self.total = path.stat().st_size
        log.info("update %s is ready: %s", version, path)
        for old in self.folder.glob("Enkefalos-IQ-Setup-*"):
            if old != path:
                try:
                    old.unlink()
                except OSError:
                    pass

    # ---- installing ---------------------------------------------------------------------------------

    def needs_admin(self) -> bool:
        """Installing over an install for all users makes Windows ask for permission."""
        return self.mode == "all" and not running_as_admin()

    def install_args(self, relaunch: bool) -> list[str]:
        """Install over this copy, in its own folder and its own mode. Without /DIR and the right mode, Setup
        would install a second copy (for example in Program Files), and the shortcuts would keep opening this one."""
        assert self.installer is not None
        args = [str(self.installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                "/ALLUSERS" if self.mode == "all" else "/CURRENTUSER", f"/DIR={self.app_dir}",
                "/update=1", f"/LOG={self.folder / 'install.log'}"]
        if relaunch:
            args.append("/relaunch=1")
        return args

    def apply(self, relaunch: bool) -> bool:
        """Start the installer, which waits for this app to end. The caller then closes the app.

        As the app closes (relaunch False), an update that needs administrator permission is not started:
        Windows would ask for it every time the app closes. The user installs it with Restart now."""
        if not relaunch and self.needs_admin():
            log.info("update %s needs administrator permission: left for Restart now", self.latest)
            return False
        with self.lock:
            if self.state != "ready" or self.applied or not self.installer or not self.installer.is_file():
                return False
            self.applied = True
            self.state = "installing"
        args = self.install_args(relaunch)
        log.info("installing update %s: %s", self.latest, " ".join(args))
        try:
            subprocess.Popen(args, creationflags=DETACHED if sys.platform == "win32" else 0, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             cwd=str(self.folder))
        except OSError as e:
            log.error("could not start the installer: %s", e)
            with self.lock:
                self.applied, self.state, self.error = False, "ready", f"Could not start the installer: {e}"
            return False
        return True

    def snapshot(self) -> dict:
        with self.lock:
            return {"enabled": self.enabled, "state": self.state, "current": self.current, "latest": self.latest,
                    "error": self.error, "done": self.done, "total": self.total, "checked": self.checked,
                    "next_check": self.next_check, "needs_admin": self.needs_admin()}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_mutex = None


def hold_running_mutex() -> None:
    """While this app runs, the Windows mutex RUNNING_MUTEX exists. Windows frees it when the process ends."""
    global _mutex
    if sys.platform != "win32" or _mutex:
        return
    try:
        import ctypes
        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, RUNNING_MUTEX)
    except Exception:
        log.exception("running mutex")
