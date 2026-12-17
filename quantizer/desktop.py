"""The desktop app: the server plus its own window (pywebview: Edge WebView2 on Windows, WebKit on macOS).

One copy runs at a time. Starting it again brings the open window to the front. Closing the window stops the app,
its model server and any job; it asks first while a quantization runs.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import urllib.request
import webbrowser

from . import bundle, launch, system, updater, winframe
from .server import serve

log = logging.getLogger("quantizer.desktop")
RUN_FILE = system.SETTINGS_DIR / "desktop.json"
APP_ID = "Enkefalos.IQ"
BACKGROUND = {"light": "#E7E5E1", "dark": "#0E0D0C"}


def _fix_streams() -> None:
    """A windowed build has no console: print() must not fail."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _quiet_children() -> None:
    """On Windows, no console window may flash up for a child program (git, llama.cpp, a shell command)."""
    if sys.platform != "win32":
        return
    no_window = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    base = subprocess.Popen

    class Popen(base):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | no_window
            super().__init__(*args, **kwargs)

    subprocess.Popen = Popen  # type: ignore[misc]


def _taskbar_identity() -> None:
    """Windows groups the window with the Start menu shortcut by this name."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass


def wake_running(timeout: float = 2.0) -> bool:
    """True when another copy is running and has come to the front."""
    try:
        port = int(json.loads(RUN_FILE.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/app/show", data=b"{}", method="POST",
                                 headers={"X-Quantizer": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read()).get("app") == "enkefalos-iq"
    except (OSError, ValueError):
        return False


def _write_run_file(port: int) -> None:
    system.SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    RUN_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")


def _clear_run_file() -> None:
    try:
        if json.loads(RUN_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
            RUN_FILE.unlink()
    except (OSError, ValueError):
        pass


def _background() -> str:
    theme = system.load_settings().get("theme") or "dark"
    return BACKGROUND.get(theme, BACKGROUND["dark"])


class WindowApi:
    """What the page's own title bar may ask of the window (pywebview exposes the public methods as
    window.pywebview.api). Private attributes stay hidden from the page."""

    def __init__(self, window, request_close) -> None:
        self._window = window
        self._request_close = request_close

    def minimize(self) -> None:
        self._window.minimize()

    def toggle_maximize(self) -> bool:
        return winframe.toggle_maximize(self._window)

    def is_maximized(self) -> bool:
        return winframe.is_maximized(self._window)

    def begin(self, what: str) -> None:
        """Move the window ("move") or resize it from an edge (n, s, e, w, ne, nw, se, sw)."""
        winframe.begin(self._window, str(what))

    def set_zoom(self, factor: float) -> None:
        winframe.set_zoom(self._window, factor)

    def close(self) -> None:
        self._request_close()


def _open_window(httpd, url: str) -> None:
    import webview  # imported late: the headless mode and the tests do not need it

    own_frame = winframe.ENABLED          # Windows: our own title bar in the page, no Windows frame
    if own_frame:
        url += "?shell=1"                 # the pages draw the bar (titlebar.js), and remember it for the window
    api = WindowApi(None, lambda: request_close())
    area = winframe.work_area()
    (width, height), min_size = winframe.fit_size((1280, 860), (820, 560), area[2:] if area else None)
    x, y = winframe.centred((width, height), area)
    window = webview.create_window("Enkefalos IQ", url, js_api=api if own_frame else None, width=width, height=height,
                                   x=x, y=y,
                                   min_size=min_size, background_color=_background(), text_select=True,
                                   frameless=own_frame, easy_drag=False, shadow=True)
    api._window = window
    quitting = threading.Event()

    def ask_then_quit() -> None:
        if window.create_confirmation_dialog(
                "Quit Enkefalos IQ?", "A quantization is running. Quitting pauses it and saves its progress. "
                "Resume it from Quantize when you open the app again."):
            quitting.set()
            window.destroy()

    def on_closing():
        if quitting.is_set() or not launch.job_running(httpd):
            return True
        threading.Thread(target=ask_then_quit, daemon=True).start()
        return False

    def request_close() -> None:
        """The title bar's close button: like the Windows close button, it asks while a job runs."""
        if launch.job_running(httpd):
            threading.Thread(target=ask_then_quit, daemon=True).start()
        else:
            quit_now()

    def quit_now() -> None:
        quitting.set()
        window.destroy()

    def show() -> None:
        try:
            window.restore()
            window.show()
            window.on_top = True
            window.on_top = False
        except Exception:
            log.exception("bring to front")

    def tell_page(maximized: bool) -> None:
        try:
            window.evaluate_js(f"window.eiqTitlebar && window.eiqTitlebar.setMax({'true' if maximized else 'false'})")
        except Exception:
            pass

    window.events.closing += on_closing
    if own_frame:
        window.events.shown += lambda: winframe.prepare(window)
        window.events.moved += lambda *a: winframe.refit(window)
        window.events.maximized += lambda *a: tell_page(True)
        window.events.restored += lambda *a: (winframe.wake(window), tell_page(winframe.is_maximized(window)))
    bundle.window, bundle.on_show, bundle.on_quit = window, show, quit_now
    storage = system.SETTINGS_DIR / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    try:
        webview.start(private_mode=False, storage_path=str(storage))
    finally:
        bundle.window, bundle.on_show = None, None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="Enkefalos IQ")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--headless", action="store_true", help="run the server with no window (for checks)")
    ap.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    _fix_streams()
    launch.setup_logging()
    _quiet_children()
    _taskbar_identity()
    if not a.headless and wake_running():
        log.info("already running: brought it to the front")
        return 0
    httpd, port = serve(a.port, demo=a.demo)
    url = f"http://127.0.0.1:{port}/"
    log.info("desktop app started on port %d (installed: %s)", port, bundle.FROZEN)
    print(f"Enkefalos IQ is running at {url}", flush=True)
    if a.headless:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            launch.stop(httpd, say=log.info)
        return 0
    _write_run_file(port)
    updater.hold_running_mutex()
    server = threading.Thread(target=httpd.serve_forever, daemon=True, name="server")
    server.start()
    # without a window (browser fallback), closing means ending the server
    bundle.on_quit = lambda: threading.Thread(target=httpd.shutdown, daemon=True).start()
    update = httpd.RequestHandlerClass.state.updater
    update.start()
    try:
        _open_window(httpd, url)
    except Exception:
        # no window library or no WebView2: use the browser, and keep serving until the process is ended
        log.exception("no desktop window; opening the browser")
        webbrowser.open(url)
        try:
            server.join()
        except KeyboardInterrupt:
            pass
    finally:
        launch.stop(httpd, say=log.info)
        httpd.shutdown()
        _clear_run_file()
        update.stop()
        # an update that is ready installs as the app closes (Restart now has already started it)
        if update.apply(relaunch=False):
            log.info("installing the update as the app closes")
        bundle.on_quit = None
        log.info("desktop app stopped")
    return 0
