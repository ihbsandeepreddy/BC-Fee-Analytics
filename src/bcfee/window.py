"""Show the app in its own window without a program of ours that Windows must trust.

Windows Smart App Control (and company allow-lists) block unsigned programs, which any
.exe we build is until it is code-signed. Microsoft Edge, which every Windows 10 and 11 PC
has, is signed and can show a page as an app window (``--app``: no tabs, no address bar,
its own taskbar button). The engine runs in the signed ``pythonw.exe`` with no console, so
a shortcut to it opens the app in one click on any PC.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


def _candidates() -> list[Path]:
    if sys.platform == "win32":
        roots = [
            os.environ.get(v)
            for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
            if os.environ.get(v)
        ]
        rel = (
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        )
        return [Path(r) / x for x in rel for r in roots]
    names = ("microsoft-edge", "google-chrome", "chromium", "chromium-browser")
    if sys.platform == "darwin":
        return [
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    return [Path(p) for n in names if (p := shutil.which(n))]


def find_browser() -> Path | None:
    """Edge, else Chrome: browsers that can open a page as an app window."""
    override = os.environ.get("BCFEE_BROWSER")
    if override:
        return Path(override)
    return next((p for p in _candidates() if p.is_file()), None)


def profile_dir() -> Path:
    """A browser profile only for the app window, so it opens apart from the user's own
    browser windows and keeps none of their history or extensions."""
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "Lekha" / "bcfee-window"


def already_open() -> bool:
    """Whether a browser is running on the app-window profile (an app window is open)."""
    return (profile_dir() / "lockfile").exists()


def open_app_window(url: str, on_close=None) -> bool:
    """Open ``url`` in an app window. ``on_close()`` runs when the window process ends
    (only if it stayed open more than a few seconds: a browser that hands the window to an
    instance already running ends at once). Returns False when no suitable browser."""
    exe = find_browser()
    if exe is None:
        return False
    # An app window still open from an earlier launch keeps the profile's browser running
    # (Chromium holds ``lockfile`` in it). The process started now then only hands the new
    # window to that browser and ends, sometimes after more than a few seconds; its end
    # says nothing about the new window, so it must not stop the engine.
    if already_open():
        on_close = None
    args = [
        str(exe),
        f"--app={url}",
        f"--user-data-dir={profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1440,920",
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(args, creationflags=flags)  # noqa: S603
    except OSError:
        return False
    if on_close is not None:

        def wait() -> None:
            started = time.monotonic()
            proc.wait()
            if time.monotonic() - started > 8:
                on_close()

        threading.Thread(target=wait, name="bcfee-window", daemon=True).start()
    return True


def message(text: str, title: str = "Lekhaparikhsa") -> None:
    """Tell the user something when there is no console (pythonw)."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)  # MB_ICONINFORMATION
    else:
        print(text)


def bring_to_front(title_part: str, timeout: float = 8.0) -> bool:
    """Bring the first top-level window whose title contains ``title_part`` to the front
    (Windows). The engine runs in the background, so a program or folder it opens would
    otherwise appear behind the app window. Returns whether a window was found."""
    if sys.platform != "win32" or not title_part:
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    want = title_part.lower()
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def check(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if want in buf.value.lower():
                found.append(hwnd)
                return False
        return True

    cb = proc(check)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found.clear()
        user32.EnumWindows(cb, 0)
        if found:
            hwnd = found[0]
            time.sleep(0.5)  # let the program finish opening (it may take focus itself)
            kernel32 = ctypes.windll.kernel32
            for _ in range(4):
                # A key event lifts the foreground lock that stops a background process
                # from raising a window (VK_MENU down and up); attaching to the current
                # foreground thread's input does the same on stricter systems.
                fg = user32.GetForegroundWindow()
                if fg == hwnd:
                    return True
                me = kernel32.GetCurrentThreadId()
                other = user32.GetWindowThreadProcessId(fg, None)
                attached = bool(other) and other != me and user32.AttachThreadInput(me, other, True)
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                if attached:
                    user32.AttachThreadInput(me, other, False)
                time.sleep(0.4)
            return user32.GetForegroundWindow() == hwnd
        time.sleep(0.25)
    return False
