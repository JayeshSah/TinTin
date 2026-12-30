"""What tasks share. A window is lent to one task until that task ends. The real mouse, the keyboard and the window in front belong to one task at a time, for a moment.

Every command of pc.py is a process of its own, so the list of lent windows is a file that is only touched under a named lock of Windows. A task lives as long as Jarvis
holds its sign of life, a named object: Windows removes it when Jarvis closes it and also when Jarvis dies. What a dead task had borrowed is free.
"""
from __future__ import annotations

import ctypes
import json
import os
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Iterator

from agent.badge import Badge
from agent.uia import UiaError

FILE = Path(__file__).resolve().parent.parent / "lent.json"  # in Jarvis' own folder, which is closed for models
SPACE = "hey-jarvis"  # begins the name of every lock
HANDS = "mouse and keyboard"
BOOK_S, TURN_S = 3, 30  # so long a command waits for the list, and for the mouse and the keyboard

_k = ctypes.WinDLL("kernel32", use_last_error=True)
_k.CreateMutexW.restype, _k.CreateMutexW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k.OpenMutexW.restype, _k.OpenMutexW.argtypes = ctypes.c_void_p, [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k.WaitForSingleObject.argtypes, _k.ReleaseMutex.argtypes, _k.CloseHandle.argtypes = [ctypes.c_void_p, wintypes.DWORD], [ctypes.c_void_p], [ctypes.c_void_p]


class Lent(UiaError):
    """Told to the model as it is."""


class Lock:
    """One holder at a time on this PC. When the holder dies, the next one gets it. Taken and given back in the same thread."""

    def __init__(self, name: str):
        self.h = _k.CreateMutexW(None, False, f"{SPACE}-{name}")
        if not self.h:
            raise OSError("Windows gives no lock")

    def take(self, seconds: float) -> bool:
        return _k.WaitForSingleObject(self.h, int(seconds * 1000)) in (0, 0x80)  # 0x80: the holder before has died

    def give(self) -> None:
        _k.ReleaseMutex(self.h)

    @contextmanager
    def held(self, seconds: float) -> Iterator[None]:
        """For a file that several commands read and write."""
        if not self.take(seconds):
            raise Lent("another command is busy with the same list, send yours again")
        try:
            yield
        finally:
            self.give()


class Life:
    """The sign of life of a task, held by Jarvis."""

    def __init__(self, id_: str):
        self.h = _k.CreateMutexW(None, False, f"{SPACE}-task-{id_}")

    def end(self) -> None:
        h, self.h = self.h, None
        if h:
            _k.CloseHandle(h)


def lives(id_: str) -> bool:
    h = _k.OpenMutexW(0x00100000, False, f"{SPACE}-task-{id_}")
    if h:
        _k.CloseHandle(h)
    return bool(h)


class Alone:
    """For hands that share nothing, for example in tests."""

    def check(self) -> None: ...
    def look(self, window: int) -> None: ...
    def lend(self, window: int) -> None: ...
    def lent(self) -> tuple[set[int], dict[int, str]]: return set(), {}
    def claim(self, thing: str, seconds: float, wait: float = 0) -> None: ...
    def copied(self, number: int) -> None: ...
    def may_paste(self, number: int) -> None: ...

    @contextmanager
    def turn(self, seconds: float = 0, thing: str = "") -> Iterator[None]:
        yield


class Lending(Alone):
    """`root` leads from a dialog to its window, `program` tells which process a window belongs to: Windows gives the number of a closed window to a new one."""

    def __init__(self, me: Badge = Badge(), root: Callable[[int], int] = lambda h: h, program: Callable[[int], int] = lambda h: 0):
        self.life = None if me.id else Life(f"command-{os.getpid()}")  # a command without a task lends for itself only
        self.me = me if me.id else Badge(f"command-{os.getpid()}", name="another command")
        self.root, self.program = root, program
        self.book, self.locks = Lock("book"), {thing: Lock(thing) for thing in (HANDS, "clipboard")}

    def check(self) -> None:
        """Before every step: after a stop nothing more is done, even when this command is still running."""
        if not lives(self.me.id):
            raise Lent("This task was stopped or is over, so nothing more is done")

    # --- the list
    @contextmanager
    def _open(self) -> Iterator[dict]:
        with self.book.held(BOOK_S):
            rows = self._load()
            before = json.dumps(rows)
            for h in [h for h, r in rows["windows"].items() if not lives(r["task"]) or self.program(int(h)) != r["program"]]:
                del rows["windows"][h]
            yield rows
            if json.dumps(rows) != before:
                self._save(rows)

    @staticmethod
    def _load() -> dict:
        try:
            rows = json.loads(FILE.read_text("utf8"))
            return {"windows": dict(rows["windows"]), "claims": dict(rows["claims"])}
        except FileNotFoundError:
            return {"windows": {}, "claims": {}}
        except (OSError, ValueError, KeyError, TypeError):
            raise Lent("the list of lent windows cannot be read, so no window is touched. Jarvis makes a new one when it starts") from None

    @staticmethod
    def _save(rows: dict) -> None:
        """Whole or not at all: a stop can end this process at any moment."""
        new = FILE.with_suffix(f".{os.getpid()}.new")
        new.write_text(json.dumps(rows), "utf8")
        for i in range(10):
            try:
                return os.replace(new, FILE)
            except PermissionError:  # a virus scanner looks at it
                time.sleep(0.03)
        new.unlink(missing_ok=True)
        raise Lent("the list of lent windows cannot be written, so no window is touched")

    # --- windows
    def _mine(self, rows: dict, window: int) -> str:
        """The number of the window in the list. Raises when another task has it."""
        h = str(self.root(window) or window)
        row = rows["windows"].get(h)
        if row and row["task"] != self.me.id:
            raise Lent(f"this window is lent to the task {row['name']!r} until that task ends. Use another window or another file, or say that you wait for it")
        return h

    def look(self, window: int) -> None:
        self.check()
        with self._open() as rows:
            self._mine(rows, window)

    def lend(self, window: int) -> None:
        """From now on this window belongs to my task."""
        self.check()
        with self._open() as rows:
            rows["windows"][self._mine(rows, window)] = {"task": self.me.id, "name": self.me.name, "program": self.program(self.root(window) or window)}

    def lent(self) -> tuple[set[int], dict[int, str]]:
        """My windows, and the windows of other tasks with the names of these tasks."""
        with self._open() as rows:
            all_ = rows["windows"].items()
            return {int(h) for h, r in all_ if r["task"] == self.me.id}, {int(h): r["name"] for h, r in all_ if r["task"] != self.me.id}

    # --- mouse, keyboard and the window in front; the clipboard
    @contextmanager
    def turn(self, seconds: float = TURN_S, thing: str = HANDS) -> Iterator[None]:
        lock = self.locks[thing]
        if not lock.take(seconds):
            raise Lent(f"another task is using the {thing} all the time. Try it again later, or use buttons and fill")
        try:
            self.check()
            yield
        finally:
            lock.give()

    # --- what stays between two commands: the picture of a window, and who has copied
    def claim(self, thing: str, seconds: float, wait: float = 0) -> None:
        end = time.monotonic() + wait
        while True:
            self.check()
            with self._open() as rows:
                row = rows["claims"].get(thing)
                if not row or row["task"] == self.me.id or row["until"] < time.time() or not lives(row["task"]):
                    rows["claims"][thing] = {"task": self.me.id, "name": self.me.name, "until": time.time() + seconds}
                    return
            if time.monotonic() > end:
                raise Lent(f"the {thing} is used by the task {row['name']!r} right now, try it again in a moment")
            time.sleep(0.1)

    def copied(self, number: int) -> None:
        """`number` is the count of Windows for changes of the clipboard."""
        with self._open() as rows:
            rows["claims"]["copied"] = {"task": self.me.id, "name": self.me.name, "number": number}

    def may_paste(self, number: int) -> None:
        """What another task has copied is not pasted by mistake. What the owner has copied since then is fine."""
        with self._open() as rows:
            row = rows["claims"].get("copied")
            if row and row["task"] != self.me.id and row["number"] == number and lives(row["task"]):
                raise Lent(f"the clipboard now holds something of the task {row['name']!r}. Copy it again, then paste")


def clear() -> None:
    """At the start of Jarvis: nothing is lent yet."""
    FILE.unlink(missing_ok=True)
