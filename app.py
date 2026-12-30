"""The window of the dashboard: a real program window with its own icon, no browser. Gets the address on stdin, "front" brings it forward."""
from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

import webview

ICON = Path(__file__).resolve().parent / "jarvis.ico"


def webview_options() -> dict:
    options = {"private_mode": True}
    if ICON.is_file():
        options["icon"] = str(ICON)
    return options


def main() -> None:
    url = sys.stdin.readline().strip()
    if not url.startswith("http://127.0.0.1:"):
        sys.exit(1)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TinTin.Mark3.Dashboard")  # an own entry in the taskbar, not "Python"
    window = webview.create_window("TinTin Mark 3", url, width=1240, height=860, min_size=(480, 560), maximized=True, background_color="#0c1122")

    def lift() -> None:
        """Windows keeps a window of a background program behind the others, so it goes up once. Asked of Windows itself:
        `window.on_top` touches the window from a second thread and made it hang (25 Dec)."""
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        if handle := u.FindWindowW(None, "TinTin Mark 3"):
            for level in (-1, -2):  # topmost, then normal again; no new size or place, no focus, not waited for
                u.SetWindowPos(ctypes.c_void_p(handle), ctypes.c_void_p(level), 0, 0, 0, 0, 0x4013)
    window.events.shown += lift

    def follow() -> None:
        for line in sys.stdin:
            if line.strip() == "front":
                window.restore()
                window.maximize()
                window.show()
                lift()
        window.destroy()  # Jarvis has ended
    threading.Thread(target=follow, daemon=True).start()
    webview.start(**webview_options())


if __name__ == "__main__":
    main()
