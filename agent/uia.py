"""Reads and operates windows through Windows UI Automation. One worker thread owns all COM objects."""
from __future__ import annotations

import ctypes
import sys
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Callable

ROLES = {50000: "button", 50001: "calendar", 50002: "check_box", 50003: "combo_box", 50004: "edit", 50005: "link", 50006: "image", 50007: "list_item", 50008: "list",
         50009: "menu", 50010: "menu_bar", 50011: "menu_item", 50012: "progress_bar", 50013: "radio_button", 50014: "scroll_bar", 50015: "slider", 50016: "spinner",
         50017: "status_bar", 50018: "tab_list", 50019: "tab", 50020: "text", 50021: "tool_bar", 50023: "tree", 50024: "tree_item", 50025: "custom", 50026: "group",
         50028: "data_grid", 50029: "data_item", 50030: "document", 50031: "split_button", 50032: "window", 50033: "pane", 50034: "header", 50035: "header_item", 50036: "table"}
P_TYPE, P_NAME, P_RECT, P_ENABLED, P_FOCUS, P_PASSWORD, P_OFF, P_VALUE, P_READONLY, P_ID, P_KIND = 30003, 30005, 30001, 30010, 30008, 30019, 30022, 30045, 30046, 30000, 30021
INVOKE, SELECT, VALUE, EXPAND, TOGGLE, SCROLL = 10000, 10010, 10002, 10005, 10015, 10004
HAS = {INVOKE: 30031, EXPAND: 30028, SELECT: 30036, TOGGLE: 30041, VALUE: 30043, SCROLL: 30034}
MAX_NODES = 4000


def _id(v) -> str:
    return ".".join(map(str, v)) if isinstance(v, (tuple, list)) else ""


class UiaError(Exception):
    pass


class Uia:
    def __init__(self):
        self._new_worker()

    def _new_worker(self) -> None:
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="uia")
        self.api: Any = None

    def _do(self, fn: Callable, *args, seconds: float = 12):
        """Waits for the worker, but never longer than the limit."""
        job = self.pool.submit(fn, *args)
        if not wait([job], seconds).done:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self._new_worker()  # the program hangs, do not let it block later steps
            raise UiaError("the window does not respond")
        try:
            return job.result()
        except UiaError:
            raise
        except Exception as x:  # comtypes.COMError and friends
            raise UiaError(f"Windows refused: {type(x).__name__} {str(x)[:120]}") from None

    # --- everything below runs in the worker thread ------------------------
    def _init(self) -> None:
        if self.api:
            return
        first = "comtypes" not in sys.modules
        if first:
            sys.coinit_flags = 0  # multithreaded; importing comtypes initialises this thread with it
        import comtypes
        import comtypes.client
        if not first:
            comtypes.CoInitializeEx(0)
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        self.api = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
        self.api.TransactionTimeout = 5000
        self.cache = self.api.CreateCacheRequest()
        for p in (P_TYPE, P_NAME, P_RECT, P_ENABLED, P_FOCUS, P_PASSWORD, P_OFF, P_VALUE, P_READONLY, P_ID, P_KIND, *HAS.values()):
            self.cache.AddProperty(p)
        self.cache.TreeFilter = self.api.ControlViewCondition
        self.cache.TreeScope = 7

    def read(self, hwnds: list[int]) -> tuple[list[dict], dict]:
        return self._do(self._read, hwnds)

    def _read(self, hwnds: list[int]) -> tuple[list[dict], dict]:
        self._init()
        nodes: list[dict] = []
        elements: dict[str, Any] = {}
        seen: set[str] = set()

        def walk(e, depth: int, parent: str | None) -> None:
            own_id = _id(e.GetCachedPropertyValue(P_ID))
            if len(nodes) >= MAX_NODES or own_id and own_id in seen:  # some programs list an open menu inside the window too
                return
            seen.add(own_id)
            ref = f"@e{len(nodes) + 1}"
            role = ROLES.get(e.CachedControlType, "custom")
            r = e.CachedBoundingRectangle
            secret = bool(e.CachedIsPassword)
            value = "" if secret or not e.GetCachedPropertyValue(HAS[VALUE]) else str(e.GetCachedPropertyValue(P_VALUE) or "")
            can = [n for n, p in (("invoke", INVOKE), ("select", SELECT), ("toggle", TOGGLE), ("expand", EXPAND), ("scroll", SCROLL)) if e.GetCachedPropertyValue(HAS[p])]
            editable = role in ("edit", "document", "combo_box") and bool(e.GetCachedPropertyValue(HAS[VALUE])) and not e.GetCachedPropertyValue(P_READONLY)
            nodes.append({"ref": ref, "id": own_id, "kind": str(e.GetCachedPropertyValue(P_KIND) or ""), "parent_ref": parent, "depth": depth, "role": role, "name": {"value": e.CachedName or ""}, "text": {"value": value}, "actions": can,
                          "states": ["editable"] if editable or secret else [], "enabled": bool(e.CachedIsEnabled), "focused": bool(e.CachedHasKeyboardFocus), "protected": secret,
                          "offscreen": bool(e.CachedIsOffscreen), "bounds": {"x": r.left, "y": r.top, "width": r.right - r.left, "height": r.bottom - r.top}})
            elements[ref] = e
            kids = e.GetCachedChildren()
            for i in range(kids.Length if kids else 0):
                walk(kids.GetElement(i), depth + 1, ref)
        for n, h in enumerate(hwnds):
            try:
                walk(self.api.ElementFromHandleBuildCache(ctypes.c_void_p(h), self.cache), 0 if n == 0 else 1, None if n == 0 else "@e1")
            except Exception:  # a popup that closed meanwhile is fine, the main window is not
                if n == 0:
                    raise
        return nodes, elements

    def _pattern(self, e, pid: int, name: str):
        p = e.GetCurrentPattern(pid)
        if not p:
            raise UiaError("this element does not support that")
        return p.QueryInterface(getattr(self.U, name))

    def _same(self, e, node: dict) -> None:
        """Last check right before acting: is it still the element that was checked and confirmed?"""
        if ROLES.get(e.CurrentControlType, "custom") != node["role"] or (e.CurrentName or "") != node["name"]["value"]:
            raise UiaError("the target changed, looking again")
        if not e.CurrentIsEnabled:
            raise UiaError("the target is greyed out")

    def click(self, e, node: dict) -> bool:
        """True when done through the element itself, False when a real mouse click is needed."""
        return self._do(self._click, e, node)

    def _click(self, e, node: dict) -> bool:
        self._same(e, node)
        menu = self._pattern(e, EXPAND, "IUIAutomationExpandCollapsePattern") if node["role"] == "menu_item" and "expand" in node["actions"] else None
        if menu and menu.CurrentExpandCollapseState != 3:  # 3 = has nothing to open; otherwise only open the menu, never run anything
            menu.Expand()
        elif "invoke" in node["actions"]:
            self._pattern(e, INVOKE, "IUIAutomationInvokePattern").Invoke()
        elif "toggle" in node["actions"]:
            self._pattern(e, TOGGLE, "IUIAutomationTogglePattern").Toggle()
        elif "select" in node["actions"]:
            self._pattern(e, SELECT, "IUIAutomationSelectionItemPattern").Select()
        elif "expand" in node["actions"]:
            p = self._pattern(e, EXPAND, "IUIAutomationExpandCollapsePattern")
            p.Collapse() if p.CurrentExpandCollapseState == 1 else p.Expand()
        elif "editable" in node["states"]:
            e.SetFocus()
        else:
            return False
        return True

    def set_text(self, e, node: dict, text: str, focus: bool = True) -> str:
        """Returns the text found in the field afterwards."""
        return self._do(self._set_text, e, node, text, focus)

    def _set_text(self, e, node: dict, text: str, focus: bool) -> str:
        self._same(e, node)
        p = self._pattern(e, VALUE, "IUIAutomationValuePattern")
        if p.CurrentIsReadOnly:
            raise UiaError("this field cannot be filled directly, click it and use type")
        if focus:  # not in the back: it would pull the window to the front
            e.SetFocus()
        p.SetValue(text)
        return p.CurrentValue or ""

    def scroll(self, e, down: bool) -> None:
        self._do(self._scroll, e, down)

    def _scroll(self, e, down: bool) -> None:
        self._pattern(e, SCROLL, "IUIAutomationScrollPattern").Scroll(2, 3 if down else 0)  # no horizontal, one page

    def at(self, x: int, y: int) -> list[str]:
        """Windows ids of the element at this point and of everything around it, innermost first."""
        return self._do(self._at, x, y)

    def _at(self, x: int, y: int) -> list[str]:
        e, out, walker = self.api.ElementFromPoint(self.U.tagPOINT(x, y)), [], self.api.ControlViewWalker
        while e and len(out) < 40:
            out.append(_id(e.GetCurrentPropertyValue(P_ID)))
            e = walker.GetParentElement(e)
        return out

    def check_focus(self, nodes: list[dict]) -> None:
        """Keys go to whatever has the focus. It must still be what the rules looked at."""
        ids = {n["id"] for n in nodes if n["focused"] and n.get("id")}
        if ids and self._do(self._focus_id) not in ids:
            raise UiaError("the keyboard focus moved, looking again")

    def _focus_id(self) -> str:
        self._init()
        return _id(self.api.GetFocusedElement().GetRuntimeId())
