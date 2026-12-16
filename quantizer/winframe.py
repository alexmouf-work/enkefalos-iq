"""The desktop window's own title bar, on Windows.

The window has no Windows frame (pywebview `frameless`). The page draws a title bar like Claude for Desktop's:
a menu, back and forward, and minimise, maximise and close. This module gives it the window's behaviour:

- dragging the bar, or an edge or corner, hands the mouse to Windows (WM_NCLBUTTONDOWN with HTCAPTION or an
  edge's hit code), so moving, Snap and resizing are Windows' own;
- maximising fills the monitor's work area, not the whole screen, so the taskbar stays visible;
- the window keeps rounded corners and a shadow on Windows 11, and minimises from the taskbar.

Everything that touches the window runs on its UI thread (Form.Invoke), as pywebview does.
"""

from __future__ import annotations

import logging
import sys
import threading
import time

log = logging.getLogger("quantizer.winframe")

WM_NCLBUTTONDOWN = 0x00A1
HIT = {"move": 2, "w": 10, "e": 11, "n": 12, "nw": 13, "ne": 14, "s": 15, "sw": 16, "se": 17}
GWL_STYLE = -16
WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_SYSMENU = 0x00020000, 0x00010000, 0x00080000
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND = 33, 2

ENABLED = sys.platform == "win32"


def _user32():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = ctypes.c_ssize_t
    u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    return u


def _on_ui(form, fn) -> None:
    from System import Func, Type  # pythonnet, with pywebview's WinForms window
    form.Invoke(Func[Type](fn))


def _hwnd(form) -> int:
    return int(form.Handle.ToInt64())


def _fit_maximized(form) -> None:
    """Maximised, a frameless form would cover the taskbar: limit it to the monitor's work area.
    MaximizedBounds is relative to the monitor's top-left corner."""
    from System.Drawing import Rectangle
    from System.Windows.Forms import Screen
    screen = Screen.FromHandle(form.Handle)
    wa, b = screen.WorkingArea, screen.Bounds
    form.MaximizedBounds = Rectangle(wa.X - b.X, wa.Y - b.Y, wa.Width, wa.Height)


def prepare(window) -> None:
    """Once the window is shown: taskbar minimise, rounded corners, and the work area for maximising."""
    form = window.native

    def go():
        try:
            import ctypes
            u = _user32()
            hwnd = _hwnd(form)
            style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
            u.SetWindowLongPtrW(hwnd, GWL_STYLE, style | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
            pref = ctypes.c_int(DWMWCP_ROUND)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref),
                                                       ctypes.sizeof(pref))
            _fit_maximized(form)
        except Exception:
            log.exception("prepare the window")

    _on_ui(form, go)


def refit(window) -> None:
    """After a move (maybe to another monitor): maximising uses that monitor's work area."""
    form = window.native
    _on_ui(form, lambda: _fit_maximized(form))


def begin(window, what: str) -> None:
    """Moving hands the mouse to Windows (its own move and Snap). Resizing from an edge (n, s, e, w, ne, nw, se,
    sw) follows the mouse here: Windows sizes only windows with a sizing border, which a frameless one lacks."""
    hit = HIT.get(what)
    if hit is None:
        return
    form = window.native
    if what != "move":
        sizes = {}

        def read():
            sizes["min"] = (form.MinimumSize.Width, form.MinimumSize.Height)
            sizes["hwnd"] = _hwnd(form)

        _on_ui(form, read)
        threading.Thread(target=_follow, args=(sizes["hwnd"], what, sizes["min"]), daemon=True,
                         name="resize").start()
        return

    def go():
        u = _user32()
        u.ReleaseCapture()
        u.SendMessageW(_hwnd(form), WM_NCLBUTTONDOWN, hit, 0)

    _on_ui(form, go)


def new_rect(start: tuple[int, int, int, int], edge: str, dx: int, dy: int,
             min_size: tuple[int, int]) -> tuple[int, int, int, int]:
    """The window's rectangle (left, top, right, bottom) after its `edge` has moved by (dx, dy)."""
    left, top, right, bottom = start
    mw, mh = min_size
    if "w" in edge:
        left = min(left + dx, right - mw)
    if "e" in edge:
        right = max(right + dx, left + mw)
    if "n" in edge:
        top = min(top + dy, bottom - mh)
    if "s" in edge:
        bottom = max(bottom + dy, top + mh)
    return left, top, right, bottom


def _follow(hwnd: int, edge: str, min_size: tuple[int, int]) -> None:
    """While the mouse button stays down, move the window's edge with the pointer."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    button = 0x02 if u.GetSystemMetrics(23) else 0x01     # SM_SWAPBUTTON: the primary button is the right one
    pt, r = wintypes.POINT(), wintypes.RECT()
    u.GetCursorPos(ctypes.byref(pt))
    u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    x0, y0, start = pt.x, pt.y, (r.left, r.top, r.right, r.bottom)
    last = start
    flags = 0x0004 | 0x0010                                # SWP_NOZORDER | SWP_NOACTIVATE
    while u.GetAsyncKeyState(button) & 0x8000:
        u.GetCursorPos(ctypes.byref(pt))
        rect = new_rect(start, edge, pt.x - x0, pt.y - y0, min_size)
        if rect != last:
            u.SetWindowPos(wintypes.HWND(hwnd), None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], flags)
            last = rect
        time.sleep(1 / 120)


def is_maximized(window) -> bool:
    from System.Windows.Forms import FormWindowState
    return window.native.WindowState == FormWindowState.Maximized


def toggle_maximize(window) -> bool:
    """Maximise or restore. Returns True when the window is now maximised."""
    form = window.native
    result = {}

    def go():
        from System.Windows.Forms import FormWindowState
        if form.WindowState == FormWindowState.Maximized:
            form.WindowState = FormWindowState.Normal
        else:
            _fit_maximized(form)
            form.WindowState = FormWindowState.Maximized
        result["max"] = form.WindowState == FormWindowState.Maximized

    _on_ui(form, go)
    return bool(result.get("max"))


def set_zoom(window, factor: float) -> None:
    """The page's zoom (WebView2's own, so the layout reflows as in a browser)."""
    form = window.native
    factor = max(0.5, min(2.0, float(factor)))

    def go():
        form.browser.webview.ZoomFactor = factor

    _on_ui(form, go)


def fit_size(size: tuple[int, int], min_size: tuple[int, int], work: tuple[int, int] | None) -> tuple[tuple[int, int], tuple[int, int]]:
    """The window's first size and its smallest size, so that both fit on the screen (`work`: the work area in
    the window's units). A window larger than the screen would put its own buttons out of reach."""
    if not work:
        return size, min_size
    ww, wh = work
    w = max(320, min(size[0], int(ww * 0.92)))
    h = max(240, min(size[1], int(wh * 0.92)))
    return (w, h), (min(min_size[0], w), min(min_size[1], h))


def work_area() -> tuple[int, int, int, int] | None:
    """The primary monitor's work area (the screen less the taskbar) as (left, top, width, height), in the window's
    units (DPI-scaled pixels)."""
    if not ENABLED:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)   # SPI_GETWORKAREA
        try:
            scale = ctypes.windll.user32.GetDpiForSystem() / 96   # 1.0 while the process is not DPI aware
        except AttributeError:
            scale = 1.0
        return (int(r.left / scale), int(r.top / scale), int((r.right - r.left) / scale),
                int((r.bottom - r.top) / scale))
    except Exception:
        return None


def centred(size: tuple[int, int], area: tuple[int, int, int, int] | None) -> tuple[int | None, int | None]:
    """Where the window goes so that it sits in the middle of the work area. A frameless window otherwise gets
    Windows' default place, which can push its edge off a small screen."""
    if not area:
        return None, None
    left, top, ww, wh = area
    return left + max(0, (ww - size[0]) // 2), top + max(0, (wh - size[1]) // 2)


def wake(window) -> None:
    """After a restore from the taskbar: make the page draw again. A frameless window's WebView2 can stay blank
    (only the window's colour) after a minimise, so it is hidden and shown, and the frame redrawn."""
    form = window.native

    def go():
        try:
            import ctypes
            from ctypes import wintypes
            view = form.browser.webview
            view.Visible = False
            view.Visible = True
            view.Focus()
            swp = ctypes.windll.user32.SetWindowPos
            swp.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
            swp(_hwnd(form), None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)  # NOSIZE NOMOVE NOZORDER FRAMECHANGED
        except Exception:
            log.exception("wake the page")

    _on_ui(form, go)
