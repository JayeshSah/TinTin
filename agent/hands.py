"""Eyes and hands: windows through UI Automation (uia.py) and keys (keys.py)."""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import re
import subprocess
import time
from ctypes import wintypes
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from agent import keys
from agent.lending import Alone
from agent.pointer import doing, program, visible_part, window_box
from agent.risk import BROWSERS, VAULT_NAME, Element, Facts, canon, vault
from agent.uia import Uia, UiaError

KEEP_ROLES = {"button", "document", "edit", "text_field", "menu_item", "tab", "link", "list_item", "check_box", "checkbox", "radio_button", "combo_box",
              "tree_item", "text", "heading", "data_item", "split_button", "hyperlink", "spinner", "slider"}


SHOWN = {"button", "split_button", "menu_item", "menu", "check_box", "radio_button", "slider", "combo_box", "spinner", "scroll_bar"}


def label(n: dict) -> str:
    """What the pointer may write beside a target. Rows, links and texts can hold a mail or a chat, so only their kind is shown."""
    return _val(n, "name") if n["role"] in SHOWN else n["role"].replace("_", " ")


class HandsError(UiaError):
    pass


class Eyes(Uia):
    """Also reads what a click can change without changing a name or a text, and what calls itself a dialog."""
    DIALOG, STATES = 30174, {"toggle": 30086, "select": 30079, "expand": 30070}  # the numbers of Windows for these properties
    RANGE = 30047

    def _init(self) -> None:
        new = not self.api
        super()._init()
        if new:
            for p in (self.DIALOG, self.RANGE, *self.STATES.values()):
                self.cache.AddProperty(p)

    def _read(self, hwnds: list[int]) -> tuple[list[dict], dict]:
        nodes, elements = super()._read(hwnds)
        for n in nodes:
            e = elements[n["ref"]]
            if n["role"] in ("window", "pane", "group", "custom"):
                n["dialog"] = e.GetCachedPropertyValue(self.DIALOG) is True
            if n["role"] in ("slider", "progress_bar", "spinner", "scroll_bar"):
                n["state"] = [e.GetCachedPropertyValue(self.RANGE)]
            elif n["actions"]:
                n["state"] = [e.GetCachedPropertyValue(p) for a, p in self.STATES.items() if a in n["actions"]]
        return nodes, elements


PRIVATE = "a password manager or a password prompt of Windows is open there: nothing in it is read, shown or touched. The owner does this step"


@dataclass
class View:
    hwnd: int
    process: str
    title: str
    nodes: list[dict]
    elements: dict = field(default_factory=dict)

    def get(self, ref: str | None) -> dict | None:
        return next((n for n in self.nodes if n["ref"] == ref), None)


def _val(n: dict, k: str) -> str:
    v = n.get(k)
    return str(v.get("value") or "") if isinstance(v, dict) else str(v or "")


def element(n: dict | None) -> Element | None:
    if n is None:
        return None
    return Element(_val(n, "name"), n["role"], bool(n.get("protected")), "editable" in n.get("states", []) or "set_text" in n.get("actions", []), _val(n, "text"), str(n.get("kind", "")), str(n.get("id", "")))


def foreground() -> tuple[int, str, str]:
    return window_info(ctypes.windll.user32.GetForegroundWindow() or 0)


def idle_seconds() -> float:
    """Time since the last mouse or keyboard input on this PC."""
    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]
    i = Info(ctypes.sizeof(Info), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(i))
    return ((ctypes.windll.kernel32.GetTickCount() - i.time) & 0xFFFFFFFF) / 1000


def windows_titled(title: str) -> list[int]:
    u, hits = ctypes.windll.user32, []

    def cb(h, _):
        b = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(h, b, 512)
        if u.IsWindowVisible(h) and title.lower() in b.value.lower():
            hits.append(h)
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return hits


def window_info(h: int) -> tuple[int, str, str]:
    """(handle, program, title)"""
    buf = ctypes.create_unicode_buffer(512)
    ctypes.windll.user32.GetWindowTextW(h, buf, 512)
    return h or 0, os.path.basename(process(process_id(h))[0]).lower(), buf.value


def process_id(h: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


def process(pid: int) -> tuple[str, str]:
    """(path of the program, name of its Store package or nothing)"""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    ph = k.OpenProcess(0x1000, False, pid)
    exe, package = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(256)
    if ph:
        k.QueryFullProcessImageNameW(ctypes.c_void_p(ph), 0, exe, ctypes.byref(wintypes.DWORD(1024)))
        k.GetPackageFamilyName(ctypes.c_void_p(ph), ctypes.byref(wintypes.DWORD(256)), package)
        k.CloseHandle(ctypes.c_void_p(ph))
    return exe.value, package.value


def programs(h: int) -> set[str]:
    """Whose window is this? Its program and its Store package, in small letters. The title says nothing: any web page can be called Word."""
    pid = process_id(h)
    path, package = process(pid)
    if path.lower().endswith("\\applicationframehost.exe"):  # only the frame that Windows puts around many Store programs
        inner: set[int] = set()

        def cb(c, _):
            name = ctypes.create_unicode_buffer(64)
            ctypes.windll.user32.GetClassNameW(c, name, 64)
            if name.value == "Windows.UI.Core.CoreWindow":
                inner.add(process_id(c))
            return True
        ctypes.windll.user32.EnumChildWindows(h, ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
        if len(inner) != 1:
            return set()
        path, package = process(inner.pop())
    return {re.sub(r"\\app-[\d.]+(?=\\)", "", path.lower()), package.lower()} - {""}  # Discord and others live in a folder for each version


def owner_of(h: int) -> int:
    """The window that opened this dialog."""
    return ctypes.windll.user32.GetWindow(h, 4) or 0


def root_of(h: int) -> int:
    """The window that a dialog, or a dialog of a dialog, belongs to. Some programs have an invisible owner for all their windows: that one does not count."""
    for _ in range(8):
        up = owner_of(h)
        if not up or not ctypes.windll.user32.IsWindowVisible(up):
            break
        h = up
    return h


def popups(hwnd: int) -> list[int]:
    """Menus and dialogs that belong to this window but are windows of their own."""
    u, out = ctypes.windll.user32, []

    def cb(h, _):
        if h != hwnd and u.IsWindowVisible(h):
            c = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, c, 64)
            pid1, pid2 = wintypes.DWORD(), wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid1)); u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid2))
            if u.GetWindow(h, 4) == hwnd or c.value == "#32768" and pid1.value == pid2.value:
                out.append(h)
        return len(out) < 4
    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return out


def needs_mouse(n: dict) -> bool:
    """No click action of its own, see Uia._click."""
    return not {"invoke", "toggle", "select", "expand"} & set(n["actions"]) and "editable" not in n.get("states", [])


def opens_menu(n: dict) -> bool:
    return n["role"] == "menu_item" and "expand" in n["actions"]


def fits(title: str, want: str) -> bool:
    """Is this window about `want`? "1" fits "1.txt - Notepad" but not "Report 2021"."""
    t, w = title.lstrip("*● ").lower(), want.lower()
    return t == w or t.startswith((w + " ", w + ".")) or t.endswith(" " + w)


class Hands:
    menu: dict | None = None  # the menu that the last click opened
    before = 0  # the owner's window while the focus is borrowed
    pause = 0.3  # after a click
    owner: Any = None  # watch.Owner: knows where the owner clicks and types
    only: Any = staticmethod(lambda h: True)  # which windows may be used at all, see private.py
    shared: Any = Alone()  # lending.Lending: what is shared with the other tasks
    """background=True: works in its own current window (self.win), which may lie behind the owner's windows. Clicks and texts go
    through UI Automation. The owner's focus is borrowed only for key presses, when the owner pauses, and given back at once."""

    def __init__(self, pointer=None, background: bool = False):
        self.pointer, self.uia = pointer, Eyes()
        self.known: set[int] = set()  # windows that existed before my last step
        self.background, self.win, self.lent, self.stolen = background, 0, False, 0

    def look(self) -> View:
        if not self.win or not ctypes.windll.user32.IsWindow(self.win):
            self.win = 0
            raise HandsError("no window of mine is open yet, use open_app first")
        all_of_it = self._not_private([self.win, *popups(self.win)])
        nodes, elements = self.uia.read(all_of_it)
        self._not_private([self.win, *popups(self.win)])
        return self._no_vault_page(View(self.win, *window_info(self.win)[1:], nodes, elements))

    @staticmethod
    def _not_private(windows: list[int]) -> list[int]:
        """Before the reading and after it. A password prompt often belongs to the window of another program, so its dialogs count too."""
        if any(vault(program, title) for _, program, title in map(window_info, windows)):
            raise HandsError(PRIVATE)
        return windows

    @staticmethod
    def _no_vault_page(v: View) -> View:
        """A browser can show the small window or the side panel of a password extension."""
        if vault(v.process, v.title) or v.process in BROWSERS and any(n["role"] == "document" and VAULT_NAME.search(_val(n, "name")) for n in v.nodes):
            raise HandsError(PRIVATE)
        return v

    @contextmanager
    def focus_for(self, a: dict, v: View | None):
        """Keys and real mouse clicks in a normal program need the real focus: borrowed when the owner pauses, given back afterwards.
        Yields True when time has passed, so that the caller must look again before the rules decide."""
        kind, n = a.get("action"), v.get(a.get("ref")) if v else None
        typing, mouse = kind in ("key", "hotkey", "type"), kind == "click" and bool(n) and needs_mouse(n)
        if not self.background or not self.win:
            yield False
        elif typing or mouse:
            with self._my_turn():
                self.borrow()
                try:
                    yield True
                finally:
                    self.release()
        elif kind == "click" and n and opens_menu(n) and foreground()[0] not in (self.win, *popups(self.win)):
            self._owner_pause()  # an open menu takes the focus, so not in the middle of a word
            yield True
        else:
            yield False

    @contextmanager
    def _my_turn(self):
        """The owner pauses and no other task has mouse and keyboard, both at the same moment. Nobody waits for the owner while holding them."""
        end = time.monotonic() + 90
        while True:
            self._owner_pause()
            with self.shared.turn():
                if idle_seconds() >= 2:
                    yield
                    return
            if time.monotonic() > end:
                raise HandsError("the owner or another task uses the keyboard all the time, use buttons and set_text instead of keys and menus")

    def borrow(self) -> None:
        self.before, self.known = foreground()[0], set(windows_titled(""))
        self.lent = True
        self.to_front(self.win)

    def release(self) -> bool:
        """Before every question and after every key press: the owner's window is in front again. True when the focus was borrowed."""
        had, self.lent = self.lent, False
        if had and self.before and self.before != self.win and self._from_me():
            self.to_front(self.before)
        self.give_back()
        return had

    def _owner_pause(self) -> None:
        end = time.monotonic() + 60
        while idle_seconds() < 2:
            if time.monotonic() > end:
                raise HandsError("the owner is typing or using the mouse all the time, use buttons and set_text instead of keys and menus")
            time.sleep(0.1)

    def give_back(self) -> None:
        """Some programs jump to the front when they are clicked. The owner gets the focus back."""
        if self.stolen and self._from_me():
            self.to_front(self.stolen)
        self.stolen = 0

    def _from_me(self) -> bool:
        """Is the window in front mine, or one that my last step opened? The owner must not type into new ones."""
        if self._taken():
            return False
        h = foreground()[0]
        return h in (0, self.win, *popups(self.win)) or h not in self.known  # known: the owner went there

    def _taken(self) -> bool:
        """The owner clicked into my window and wants to stay there."""
        return bool(self.owner and self.owner.used(self.win, clicks=True))

    def act(self, a: dict, v: View) -> str:
        if not self.background or self.lent or a["action"] not in ("click", "set_text", "scroll"):
            return self._act(a, v)
        with self.shared.turn():  # a program that is clicked can jump to the front: not while another task types
            return self._act_behind(a, v)

    def _act_behind(self, a: dict, v: View) -> str:
        """Without mouse and keyboard, in a window behind the owner's windows."""
        n = v.get(a.get("ref"))
        menu = a["action"] == "click" and bool(n) and opens_menu(n)
        front, self.known = foreground()[0], set(windows_titled(""))
        result = self._act(a, v)
        if not self.stolen and front not in (v.hwnd, *popups(v.hwnd)):
            self.stolen = front
        self.menu = n if menu else None
        if not menu:
            self.give_back()
            return result
        old = {x.get("id") for x in v.nodes}
        items = [_val(x, "name") for x in self.look().nodes if x["role"] == "menu_item" and x.get("id") not in old]
        return f"{result}, menu items: {', '.join(items)[:600]}. The menu closes after this turn: send the click on it and on the item as one batch"

    def _must_be_front(self, v: View) -> None:
        self.shared.check()  # a stop counts also in the middle of a long text
        if (not self.background or self.lent) and foreground()[0] != v.hwnd:
            raise HandsError("another window came to the front")

    def facts(self, v: View, a: dict) -> Facts:
        focused = next((n for n in reversed(v.nodes) if n.get("focused") and n["role"] not in ("window", "pane")), None)
        chosen = v.get(a.get("ref")) if a["action"] in ("click", "set_text", "scroll") else None  # keys go to the focus, whatever ref says
        text = "\n".join(filter(None, (_val(n, "name") + " " + _val(n, "text") for n in v.nodes)))
        editor = next((_val(n, "text") for n in v.nodes if n["role"] == "document" and "editable" in n.get("states", [])), "")
        target = chosen or focused
        dialog, only = self._dialog(v, target, any(n["role"] == "document" for n in v.nodes))
        return Facts(v.process, v.title, text, element(chosen), element(focused), editor, dialog, only)

    @staticmethod
    def _dialog(v: View, target: dict | None, has_page: bool) -> tuple[bool, bool]:
        """(is the target in a dialog, is it the dialog's only button). Dialogs can be windows of their own or nested in the app window."""
        by = {n["ref"]: n for n in v.nodes}

        def box(n: dict | None) -> str | None:
            n = by.get(n.get("parent_ref", "")) if n else None
            while n and n["role"] not in ("window", "dialog"):
                n = by.get(n.get("parent_ref", ""))
            return n["ref"] if n else None
        mine = box(target)
        inside = [n["role"] for n in v.nodes if n.get("parent_ref") == mine]
        if target and target["role"] == "menu_item" and inside and set(inside) == {"menu"}:
            mine = box(by[mine])  # an open menu is a small window of its own, but no dialog
        nested = mine is not None and mine != v.nodes[0]["ref"]
        title_bar = {"Minimize", "Maximize", "Restore", "Close", "Minimieren", "Maximieren", "Wiederherstellen", "Schließen"}
        buttons = [n for n in v.nodes if n["role"] == "button" and (box(n) == mine if nested else _val(n, "name") not in title_bar)]
        dialog = nested or (len(v.nodes) < 40 and bool(buttons) and not has_page)
        return dialog, dialog and len(buttons) == 1

    @staticmethod
    def no_window() -> Facts:
        return Facts()

    def screenshot(self) -> str:
        """The current window only, as base64 JPEG. Works for covered windows too."""
        h = self.win
        self._not_private([h, *popups(h)])
        if window_info(h)[1] in BROWSERS:
            self.look()  # refuses pages of password extensions
        from PIL import Image
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        r = wintypes.RECT()
        u.GetWindowRect(ctypes.c_void_p(h), ctypes.byref(r))
        w, t = r.right - r.left, r.bottom - r.top
        for f in (u.GetWindowDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject):
            f.restype = ctypes.c_void_p
        dc = ctypes.c_void_p(u.GetWindowDC(ctypes.c_void_p(h)))
        mem = ctypes.c_void_p(g.CreateCompatibleDC(dc))
        bmp = ctypes.c_void_p(g.CreateCompatibleBitmap(dc, w, t))
        old = ctypes.c_void_p(g.SelectObject(mem, bmp))
        u.PrintWindow(ctypes.c_void_p(h), mem, 2)
        head = (ctypes.c_uint32 * 10)(40, w, ctypes.c_uint32(-t).value, 1 | 32 << 16)  # width, minus height = top row first, 32 bits
        buf = ctypes.create_string_buffer(w * t * 4)
        g.GetDIBits(mem, bmp, 0, t, buf, head, 0)
        g.SelectObject(mem, old); g.DeleteObject(bmp); g.DeleteDC(mem); u.ReleaseDC(ctypes.c_void_p(h), dc)
        im = Image.frombuffer("RGB", (w, t), buf, "raw", "BGRX", 0, 1)
        im.thumbnail((1280, 1280))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=70)
        return base64.b64encode(b.getvalue()).decode()

    def aim(self, a: dict, v: View | None, click: bool = False) -> None:
        """Show the agent's own pointer at the target. pc.py calls this as soon as the target is known, so the pointer is on its way before the click."""
        if not self.pointer or not v:
            return
        kind, name, where = a["action"], "", program(v.process, v.title)
        n = v.get(a.get("ref")) if a.get("ref") else next((x for x in reversed(v.nodes) if x.get("focused")), None) if kind in ("type", "key", "hotkey") else None
        box, b = window_box(v.hwnd), n.get("bounds") if n else None
        if b and b["width"] > 0 and b["height"] > 0:
            box, name = visible_part(b, box), label(n)
        if not box or vault(v.process, v.title) or self.background and not self._visible(v, box):  # no pointer on top of the owner's windows
            return self.pointer.hide()
        if kind in ("look", "wait"):
            name, where = where, ""
        self.pointer.show(box, doing(a, name, bool(n and n.get("protected"))), where, v.hwnd, click)

    def _point(self, a: dict, v: View | None) -> None:
        if a["action"] in ("click", "set_text", "scroll", "type", "key", "hotkey"):
            self.aim(a, v, a["action"] == "click")

    @staticmethod
    def _root_at(x: int, y: int) -> int:
        u = ctypes.windll.user32
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], ctypes.c_void_p
        u.GetAncestor.argtypes, u.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
        return u.GetAncestor(u.WindowFromPoint(wintypes.POINT(x, y)), 2) or 0

    def _visible(self, v: View, box: tuple) -> bool:
        l, t, r, b = box
        return self._root_at((l + r) // 2, int(t + min((b - t) / 2, 120))) in (v.hwnd, *popups(v.hwnd))

    def _act(self, a: dict, v: View) -> str:
        kind = a["action"]
        self._point(a, v)
        if kind in ("click", "set_text", "scroll", "type", "key", "hotkey"):
            self._must_be_front(v)
        if kind == "click":
            n = v.get(a.get("ref"))
            if not n:
                raise HandsError("no such element")
            if not self.uia.click(v.elements[n["ref"]], n):
                self._mouse(n, v)
            self._after_click()
            return f"clicked {_val(n, 'name')!r}"
        if kind == "set_text":
            n = v.get(a.get("ref"))
            if not n:
                raise HandsError("no such element")
            got = self.uia.set_text(v.elements[n["ref"]], n, a["text"], focus=not self.background)
            same = " ".join(got.split()) == " ".join(a["text"].split())
            return "text set" if same else f"the field now holds: {got[:200]!r}"
        if kind == "type":
            for i in range(0, len(a["text"]), 20):
                if self.owner and self.owner.used(self.win):  # a click into another field: the rest would land there
                    raise HandsError(f"the owner is using this window now, only the first {i} letters were typed")
                self._must_be_front(v)
                if i == 0:
                    self.uia.check_focus(v.nodes)
                keys.type_text(a["text"][i:i + 20])
                time.sleep(0.03)
            return "text typed"
        if kind in ("key", "hotkey"):
            combo = list(canon(a))
            self.uia.check_focus(v.nodes)
            try:
                keys.press(combo)
            except ValueError as x:
                raise HandsError(str(x)) from None
            time.sleep(0.4)
            return "+".join(combo) + " pressed"
        if kind == "scroll":
            down = a.get("direction", "down") != "up"
            areas = [n for n in v.nodes if "scroll" in n["actions"] and not n.get("offscreen")]
            if areas:
                n = v.get(a.get("ref")) if a.get("ref") in [x["ref"] for x in areas] else max(areas, key=lambda x: x["bounds"]["width"] * x["bounds"]["height"])
                self.uia.scroll(v.elements[n["ref"]], down)
            else:
                raise HandsError("nothing here can be scrolled from the back, all elements are listed anyway")
            return "scrolled"
        if kind == "open_app":
            old = (foreground()[0], set(windows_titled(a["name"])))
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + a["app_id"]])
            return f"opened, my window is now {self._arrived(a['name'], old)!r}"
        raise HandsError(f"unknown action {kind}")

    def _mouse(self, n: dict, v: View) -> None:
        """Only for elements without their own click action. Puts the owner's mouse back afterwards."""
        u, b, old = ctypes.windll.user32, n["bounds"], wintypes.POINT()
        x, y = int(b["x"] + b["width"] / 2), int(b["y"] + b["height"] / 2)
        if n.get("offscreen") or b["width"] <= 0:
            raise HandsError("the target is not visible, scroll first")
        if self.background and not self.lent:
            raise HandsError("the target changed, look again")
        if self._root_at(x, y) not in [v.hwnd, *popups(v.hwnd)]:
            raise HandsError("another window covers the target")
        by, mine, up = {m["ref"]: m for m in v.nodes}, [], n
        while up:
            mine.append(up.get("id"))
            up = by.get(up.get("parent_ref", ""))
        hit = self.uia.at(x, y)
        if n.get("id") not in hit and (not hit or hit[0] not in mine):  # the target, something inside it, or its own background
            raise HandsError("something else is at that place now, look again")
        u.GetCursorPos(ctypes.byref(old))
        u.SetCursorPos(x, y)
        u.mouse_event(2, 0, 0, 0, 0); u.mouse_event(4, 0, 0, 0, 0)
        time.sleep(0.05)
        u.SetCursorPos(old.x, old.y)

    def _switch(self, title: str) -> str:
        hits = [h for h in windows_titled(title) if self.only(h)] if title else []
        if not hits:
            raise HandsError(f"no window titled {title!r}")
        if self.background:
            self.win = hits[0]
            return f"my window is now {window_info(self.win)[2]!r}, it stays where it is"
        self.to_front(hits[0])
        return "switched"

    def _arrived(self, title: str, old: tuple[int, set[int]]) -> str:
        """Waits for the opened window. In background mode it becomes the agent's window and the owner gets the focus back."""
        if not self.background:
            self._wait_front(title)
            return foreground()[2]
        front, known = old
        end = time.monotonic() + 8
        while time.monotonic() < end:
            hits = [h for h in windows_titled(title) if self.only(h)]
            new = [h for h in hits if h not in known]
            if not new and time.monotonic() > end - 6.5:  # a program that was already open gets no new window
                new = [h for h in hits if fits(window_info(h)[2], title)]
            if new:
                self.win = new[0]
                time.sleep(0.4)
                self._give_back(front)
                return window_info(self.win)[2]
            time.sleep(0.1)
        raise HandsError(f"no window titled {title!r} appeared")

    def _give_back(self, front: int) -> None:
        if front and front != self.win and foreground()[0] == self.win and not self._taken():
            self.to_front(front)

    def to_front(self, hwnd: int, wait: float = 0.4) -> None:
        u = ctypes.windll.user32
        if foreground()[0] == hwnd:
            return
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)
        u.keybd_event(0x12, 0, 0, 0); u.SetForegroundWindow(hwnd); u.keybd_event(0x12, 0, 2, 0)  # Windows allows the change only after a key press
        end = time.monotonic() + wait
        while foreground()[0] != hwnd and time.monotonic() < end:
            time.sleep(0.01)
        if wait:
            time.sleep(0.05)  # the window still sets its own focus inside

    def _after_click(self) -> None:
        """Time for the program to react. Ends at once when a window came to the front, that is what has to be undone quickly."""
        front, end = foreground()[0], time.monotonic() + self.pause
        while time.monotonic() < end:
            time.sleep(0.01)
            if foreground()[0] != front:
                return time.sleep(0.03)

    def _wait_front(self, title: str) -> None:
        """Up to 6 s until a window with this title is in front. Windows often leaves new windows in the back, so fetch it."""
        end = time.monotonic() + 6
        while time.monotonic() < end and title.lower() not in foreground()[2].lower():
            time.sleep(0.3)
            try:
                self._switch(title)
            except HandsError:
                pass  # not there yet
        time.sleep(0.4)

    def prepare(self, a: dict) -> dict:
        """Replaces what the model claims about programs with facts read by the program."""
        if a["action"] == "open_app":
            want = " ".join(str(a.get("name", "")).lower().split())
            apps = self._apps()
            hit = next((n for test in (lambda n: n == want, lambda n: n.startswith(want), lambda n: want in n) for n in sorted(apps, key=len) if want and test(n)), None)
            if not hit:
                raise HandsError(f"no installed program is called {want!r}")
            return {**a, "name": apps[hit][0], "app_id": apps[hit][1]}
        return a

    def _apps(self) -> dict[str, tuple[str, str]]:
        """Programs in the Start menu: lower-case name to (name, id). Read once."""
        if not getattr(self, "_app_cache", None):
            out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                                 capture_output=True, text=True, encoding="utf8", timeout=20, creationflags=0x08000000).stdout
            self._app_cache = {x["Name"].lower(): (x["Name"], x["AppID"]) for x in json.loads(out or "[]")}
        return self._app_cache
