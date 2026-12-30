"""An ear for the owner's own keys and clicks (listen)."""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Any, Callable


# --- the owner's own keys and clicks ---------------------------------------------
class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]


class _Mouse(ctypes.Structure):
    _fields_ = [("at", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]


MOVE = 0x0200
Hearer = Callable[[int, Any], None]


def listen(key: Hearer | None = None, mouse: Hearer | None = None) -> Callable[[], None]:
    """Calls key(message, _Key) and mouse(message, _Mouse) for everything that is pressed on this PC, until the returned function is called.
    Nothing is kept back from other programs. They wait for these functions, so they must be quick."""
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")  # own objects: the types set here must not change those of other modules
    proto = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    u.CallNextHookEx.argtypes, u.CallNextHookEx.restype = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t
    u.SetWindowsHookExW.argtypes, u.SetWindowsHookExW.restype = [ctypes.c_int, proto, ctypes.c_void_p, wintypes.DWORD], ctypes.c_void_p
    u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    ready, state = threading.Event(), {"thread": 0, "ok": False}

    def hook(kind: type, heard: Hearer):
        def called(n, message, address):
            if n == 0 and message != MOVE:  # the mouse moves all the time, that must cost nothing
                try:
                    heard(message, ctypes.cast(address, ctypes.POINTER(kind)).contents)
                except Exception:
                    pass  # whatever goes wrong here, the key must reach its program
            return u.CallNextHookEx(None, n, message, address)
        return proto(called)
    calls = [(number, hook(kind, heard)) for number, kind, heard in ((13, _Key, key), (14, _Mouse, mouse)) if heard]

    def run() -> None:
        message = wintypes.MSG()
        u.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # from now on this thread can get the message to end
        state["thread"] = k.GetCurrentThreadId()
        hooks = [u.SetWindowsHookExW(number, call, None, 0) for number, call in calls]
        state["ok"] = all(hooks)
        ready.set()
        while state["ok"] and u.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
        for h in filter(None, hooks):
            u.UnhookWindowsHookEx(h)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    if not ready.wait(2) or not state["ok"]:
        raise OSError("Windows does not let me notice keys and clicks")

    def end() -> None:
        u.PostThreadMessageW(state["thread"], 0x0012, 0, 0)
        thread.join(1)
    return end


def real(event: _Key | _Mouse) -> bool:
    """Not made by a program. Windows marks what programs send, with different bits for keys and for the mouse."""
    return not event.flags & (0x12 if isinstance(event, _Key) else 0x03)
