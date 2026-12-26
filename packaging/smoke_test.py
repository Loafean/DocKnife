"""Check on Windows that the built app starts, opens a PDF and closes: smoke_test.py <DocKnife.exe> <output folder>

Used by .github/workflows/release.yml. Uses its own settings file, never the real one.
Exits non-zero when the app crashes, shows an error or doesn't react.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PIL import ImageGrab
from reportlab.pdfgen import canvas

WM_CLOSE = 0x0010

user32 = ctypes.WinDLL("user32", use_last_error=True)
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUM_PROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def windows(pid: int) -> dict[int, str]:
    """The visible top-level windows of a process: handle and title."""
    found = {}

    def visit(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(handle, title, 256)
            found[handle] = title.value
        return True

    user32.EnumWindows(ENUM_PROC(visit), 0)
    return found


def wait_for(what: str, check, seconds: float = 60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.5)
    raise RuntimeError(f"Waited {seconds:.0f} s for {what}")


def start(exe: Path, out: Path, name: str, settings: Path, *files: Path) -> tuple[subprocess.Popen, int]:
    """Start the app and return it with its main window, after checking that nothing went wrong."""
    app = subprocess.Popen([exe, *files], env={**os.environ, "DOCKNIFE_CONFIG": str(settings)})
    try:
        wait_for("a window", lambda: app.poll() is not None or windows(app.pid))
        time.sleep(8)  # time to open the file, or to fail
        ImageGrab.grab().save(out / f"{name}.png")
        if app.poll() is not None:
            raise RuntimeError(f"The app stopped with exit code {app.returncode}")
        open_windows = windows(app.pid)
        print(f"{name}: windows {list(open_windows.values())}")
        if len(open_windows) != 1:  # an error message is a second window, or replaces the first
            raise RuntimeError(f"Expected one window, found {list(open_windows.values())}")
        handle, title = next(iter(open_windows.items()))
        if title != "DocKnife":
            raise RuntimeError(f"Unexpected window: {title!r}")
        return app, handle
    except BaseException:
        app.kill()
        raise


def run(exe: Path, out: Path, name: str, settings: Path, *files: Path) -> dict:
    """Start the app, close its window and return the settings it saved."""
    app, window = start(exe, out, name, settings, *files)
    try:
        user32.PostMessageW(window, WM_CLOSE, 0, 0)
        code = app.wait(30)
    finally:
        app.kill()
    if code != 0:
        raise RuntimeError(f"Exit code {code} after closing")
    return json.loads(settings.read_text(encoding="utf-8"))


def main() -> None:
    exe, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    settings = out / "settings.json"
    saved = run(exe, out, "empty", settings)

    # With a file and a rule, so the search engines run too. The app remembers the folder of a
    # file only after opening it.
    saved["rules"] = [{"text": "SECRET"}]
    settings.write_text(json.dumps(saved), encoding="utf-8")
    pdf = out / "letter.pdf"
    page = canvas.Canvas(str(pdf))
    page.setFont("Helvetica", 24)
    page.drawString(60, 700, "Call SECRET now")
    page.save()
    saved = run(exe, out, "letter", settings, pdf)
    if not saved["last_folder"] or Path(saved["last_folder"]) != out:
        raise RuntimeError(f"The PDF was not opened; last folder: {saved['last_folder']!r}")
    print("The built app starts, opens a PDF and closes.")


if __name__ == "__main__":
    main()
