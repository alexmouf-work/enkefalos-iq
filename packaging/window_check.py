"""Check the installed app's own title bar on a real Windows desktop (the GitHub runner has one).

It opens the app, then uses the mouse as a person would: maximise and restore, a double press on the bar, moving the
window by its bar, resizing it from a corner, minimise, and close. Screenshots go to the folder given.

    python packaging/window_check.py "<install folder>" shots
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()
TITLE = "Enkefalos IQ"
WS_CAPTION = 0x00C00000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("ok    " if ok else "FAIL  ") + name + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


def rect(hwnd) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def work_area() -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)   # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


def scale(hwnd) -> float:
    try:
        return user32.GetDpiForWindow(hwnd) / 96
    except AttributeError:
        return 1.0


def move_to(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)


def press(x, y):
    move_to(x, y)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)


def release():
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def click(x, y, pause=1.2):
    press(x, y)
    time.sleep(0.08)
    release()
    time.sleep(pause)


def drag(x, y, dx, dy):
    press(x, y)
    time.sleep(0.4)                      # the page hands the mouse to Windows
    for i in range(1, 16):
        move_to(x + dx * i / 15, y + dy * i / 15)
        time.sleep(0.03)
    time.sleep(0.2)
    release()
    time.sleep(1.0)


def shot(folder: Path, name: str) -> None:
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(folder / f"window-{name}.png")
    except Exception as e:  # screenshots are a bonus
        print(f"      (no screenshot {name}: {e})")


def wait_drawn(hwnd, seconds: float) -> bool:
    """True once the top strip of the window holds more than one colour: the page has drawn its bar."""
    try:
        from PIL import ImageGrab
    except ImportError:
        time.sleep(8)
        return True
    end = time.time() + seconds
    while time.time() < end:
        x0, y0, x1, _ = rect(hwnd)
        strip = ImageGrab.grab(bbox=(x0 + 8, y0 + 4, x1 - 8, y0 + 36)).convert("L")
        lo, hi = strip.getextrema()
        if hi - lo > 40:
            return True
        time.sleep(0.5)
    return False


def main() -> int:
    app = Path(sys.argv[1])
    shots = Path(sys.argv[2] if len(sys.argv) > 2 else "shots")
    shots.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([str(app / "Enkefalos IQ.exe")])
    hwnd = 0
    for _ in range(60):
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd and user32.IsWindowVisible(hwnd):
            break
        time.sleep(0.5)
    check("the window opens", bool(hwnd))
    if not hwnd:
        proc.kill()
        return 1
    # the page loads and draws its bar: wait until the bar's icons show (a cold start can take a while)
    drawn = wait_drawn(hwnd, 90)
    check("the page draws its title bar", drawn)
    time.sleep(1.0)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.5)
    s = scale(hwnd)
    r, wa = rect(hwnd), work_area()
    check("the window fits on the screen", r[0] >= wa[0] - 1 and r[1] >= wa[1] - 1 and r[2] <= wa[2] + 1 and r[3] <= wa[3] + 1,
          f"{r} in {wa}")
    style = user32.GetWindowLongW(hwnd, -16)
    check("no Windows title bar", not (style & WS_CAPTION), hex(style))
    shot(shots, "normal")

    def bar_y():
        return rect(hwnd)[1] + int(20 * s)

    def max_x():
        return rect(hwnd)[2] - int((46 + 23) * s)

    # maximise and restore with the button
    click(max_x(), bar_y(), 1.5)
    wa = work_area()
    check("maximise button maximises", bool(user32.IsZoomed(hwnd)))
    r = rect(hwnd)
    check("maximised to the work area (taskbar visible)", abs(r[3] - wa[3]) <= 2 and abs(r[1] - wa[1]) <= 2, f"{r} vs {wa}")
    shot(shots, "maximized")
    click(max_x(), bar_y(), 1.5)
    check("the same button restores", not user32.IsZoomed(hwnd))

    # a double press on the bar maximises, and again restores
    x = rect(hwnd)[0] + int(420 * s)
    click(x, bar_y(), 0.1)
    click(x, bar_y(), 1.5)
    check("double press on the bar maximises", bool(user32.IsZoomed(hwnd)))
    x = rect(hwnd)[0] + int(420 * s)
    click(x, bar_y(), 0.1)
    click(x, bar_y(), 1.5)
    check("double press again restores", not user32.IsZoomed(hwnd))

    # move by the bar
    time.sleep(0.6)
    before = rect(hwnd)
    drag(before[0] + int(420 * s), bar_y(), 150, 80)
    after = rect(hwnd)
    check("dragging the bar moves the window", abs(after[0] - before[0] - 150) <= 12 and abs(after[1] - before[1] - 80) <= 12,
          f"{before} -> {after}")

    # move it back, so the corner is on the screen again
    back = rect(hwnd)
    drag(back[0] + int(420 * s), bar_y(), -150, -80)

    # resize from the bottom-right corner: smaller, so the corner stays on a small screen
    before = rect(hwnd)
    drag(before[2] - 3, before[3] - 3, -90, -50)
    after = rect(hwnd)
    check("dragging the corner resizes the window",
          (before[2] - before[0]) - (after[2] - after[0]) >= 70 and (before[3] - before[1]) - (after[3] - after[1]) >= 35,
          f"{before} -> {after}")
    shot(shots, "moved-resized")

    # minimise, then back
    click(rect(hwnd)[2] - int((46 * 2 + 23) * s), bar_y(), 1.5)
    check("minimise button minimises", bool(user32.IsIconic(hwnd)))
    user32.SendMessageW(hwnd, 0x0112, 0xF120, 0)   # WM_SYSCOMMAND SC_RESTORE: what the taskbar button does
    time.sleep(3)
    shot(shots, "restored")
    check("restored from minimised", not user32.IsIconic(hwnd))
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.5)

    # close
    print(f"      before close: rect {rect(hwnd)}, minimised {bool(user32.IsIconic(hwnd))}, "
          f"foreground {user32.GetForegroundWindow() == hwnd}", flush=True)
    shot(shots, "before-close")
    click(rect(hwnd)[2] - int(23 * s), bar_y(), 0.5)
    try:
        proc.wait(20)
        check("close button closes the app", True)
    except subprocess.TimeoutExpired:
        check("close button closes the app", False,
              f"window still there: {bool(user32.IsWindow(hwnd))}, visible {bool(user32.IsWindowVisible(hwnd))}")
        shot(shots, "after-close")
        proc.kill()
    print("window checks: " + ("all passed" if not failures else f"{len(failures)} failed: {', '.join(failures)}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
