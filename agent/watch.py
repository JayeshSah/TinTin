"""What happens around the steps of pc.py: the owner takes the window over, a question appears inside it, nothing changes at all."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from agent.stop import listen, real

PRESSED = {0x0201, 0x0204, 0x0207, 0x020B}  # left, right, middle and side buttons go down. The wheel and mere movement do not count
DOWN = {0x0100, 0x0104}
# Shift, Ctrl, Alt, Windows, the lock keys, Print Screen, volume and media: nobody works in a window with these alone
NO_WORK = {*range(0x10, 0x13), 0x14, 0x2C, 0x5B, 0x5C, 0x90, 0x91, *range(0xA0, 0xB8)}


class Owner:
    """The owner's real clicks and keys while pc.py runs, each with the window it went to. What the keys are is not kept."""

    def __init__(self) -> None:
        self.touched: set[tuple[int, int, int, bool]] = set()
        self.u = u = ctypes.WinDLL("user32")
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], ctypes.c_void_p
        u.GetAncestor.argtypes, u.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
        u.GetForegroundWindow.restype = ctypes.c_void_p
        u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

    def start(self) -> "Owner":
        self.end = listen(self.key, self.mouse)
        return self

    def key(self, message: int, k) -> None:
        if message not in DOWN or not real(k) or k.vk in NO_WORK or k.flags & 0x20 and k.vk in (0x09, 0x1B) or self.u.GetAsyncKeyState(0x5B) & 0x8000:
            return  # Alt+Tab and Windows+D leave the window, that is no work in it
        self.note(self.u.GetForegroundWindow(), False)

    def mouse(self, message: int, m) -> None:
        if message in PRESSED and real(m):
            self.note(self.u.WindowFromPoint(m.at), True)

    def note(self, h: int | None, click: bool) -> None:
        """At once, because a menu is gone after the click on it."""
        if h:
            top, name = self.u.GetAncestor(h, 2) or h, ctypes.create_unicode_buffer(16)
            self.u.GetClassNameW(top, name, 16)
            self.touched.add((top, self.u.GetAncestor(h, 3) or top, self.program(top) if name.value == "#32768" else 0, click))  # an open menu belongs to no window, only to a program

    def program(self, h: int) -> int:
        pid = wintypes.DWORD()
        self.u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def used(self, window: int, clicks: bool = False) -> bool:
        """Did the owner click or type in this window, its dialogs or its menus? Stays true: a window that the owner took is not taken back.
        clicks: only a click shows that the owner wants to be there. Keys can land there because the focus was borrowed for a moment."""
        if not window or not self.touched:
            return False
        mine = self.program(window)
        return any(window in (top, owner) or menu_of and menu_of == mine for top, owner, menu_of, click in list(self.touched) if click or not clicks)


def _name(n: dict) -> str:
    return " ".join(str((n.get("name") or {}).get("value") or "").split())


def questions(view) -> dict[str, tuple[str, str]]:
    """Dialogs inside the window: id to (title, everything that it says). Open menus and lists of suggestions are none, they have no buttons."""
    out = {}
    for i, n in enumerate(view.nodes):
        if not i or n.get("offscreen") or n["role"] != "window" and not n.get("dialog"):
            continue
        inside = []
        for x in view.nodes[i + 1:]:
            if x["depth"] <= n["depth"]:
                break
            inside.append(x)
        roles = {x["role"] for x in inside if not x.get("offscreen")}
        if "button" in roles and "menu_item" not in roles:
            words = [w for w in map(_name, [n, *inside]) if w]
            title = _name(n) if _name(n).lower() not in ("", "popup", "popuphost") else next((_name(x) for x in inside if x["role"] == "text" and _name(x)), "without a title")
            out[n.get("id") or _name(n)] = title, "\n".join(words).lower()
    return out


def sign(view) -> int:
    """The same number = nothing that can be read has changed. Without the focus: it moves whenever a window comes to the front."""
    return hash((view.title, *(repr((n.get("id"), n["role"], n["name"], n["text"], n["enabled"], n.get("offscreen"), n.get("bounds"), n.get("state"))) for n in view.nodes)))
