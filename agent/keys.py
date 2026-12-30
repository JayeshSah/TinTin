"""Keyboard through Windows SendInput. The caller checks the foreground window before each chunk."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

VK = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
      "+": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, **{f"f{i}": 0x6F + i for i in range(1, 13)}}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B}


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Mouse(ctypes.Structure):  # only here so the union has the size Windows expects
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("ki", _Key), ("mi", _Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


def code(key: str) -> int:
    k = key.lower()
    if k in VK:
        return VK[k]
    if len(k) == 1 and k.isascii() and k.isalnum():
        return ord(k.upper())
    raise ValueError(f"unknown key {key!r}")


def _send(events: list[tuple[int, int, int]]) -> None:
    arr = (_Input * len(events))(*[_Input(1, _Union(ki=_Key(vk, scan, flags, 0, 0))) for vk, scan, flags in events])
    if ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_Input)) != len(events):
        raise OSError("Windows did not accept the key press")


def _event(vk: int, up: bool) -> tuple[int, int, int]:
    # games look at the scan code, normal programs at the key code: send both
    return vk, ctypes.windll.user32.MapVirtualKeyW(vk, 0), (1 if vk in EXTENDED else 0) | (2 if up else 0)


def down(keys: list[str]) -> None:
    _send([_event(code(k), False) for k in keys])


def up(keys: list[str]) -> None:
    _send([_event(code(k), True) for k in reversed(keys)])


def press(keys: list[str]) -> None:
    codes = [code(k) for k in keys]
    _send([_event(c, False) for c in codes] + [_event(c, True) for c in reversed(codes)])


def type_text(text: str) -> None:
    events = []
    for ch in text.replace("\r\n", "\n"):
        if ch in "\n\t":
            events += [(VK["enter" if ch == "\n" else "tab"], 0, 0), (VK["enter" if ch == "\n" else "tab"], 0, 2)]
            continue
        raw = ch.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            u = int.from_bytes(raw[i:i + 2], "little")
            events += [(0, u, 4), (0, u, 6)]
    if events:
        _send(events)
