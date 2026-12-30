"""Saving pictures: the text of a window comes first, an unchanged window is not sent again, and there is a cap per hour.

`pc.py` runs anew for every command, so what it has to remember lies in a file in Jarvis' own folder, which is closed for models.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Callable

from agent import badge
from agent.lending import Lock

FILE = Path(__file__).resolve().parent / "pictures.json"
HOUR, READ_S, SEEN_S = 3600, 120, 600  # a text that was read counts for two minutes even when it changes all the time, like a clock


class Full(Exception):
    """Said to the model as it is."""


def mark(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf8", "replace") if isinstance(data, str) else data).hexdigest()


class Pictures:
    def __init__(self, file: Path | None = None, clock: Callable[[], float] = time.time):
        self.file, self.clock = file or FILE, clock
        self.me = badge.read().id  # another task, and the next model of the same task, has seen none of them
        self.lock = Lock("pictures")  # commands of several tasks write here at the same time

    def _load(self) -> dict:
        empty = {"sent": [], "read": {}, "seen": {}}
        try:
            d = json.loads(self.file.read_text("utf8"))
            return d if isinstance(d, dict) and all(type(d.get(k)) is type(v) for k, v in empty.items()) else empty
        except (OSError, ValueError):
            return empty

    def _note(self, part: str, window: int, what: str) -> None:
        with self.lock.held(5):
            d, now = self._load(), self.clock()
            d[part] = {k: v for k, v in d[part].items() if now - v[1] < SEEN_S} | {f"{self.me} {window}": [what, now]}
            self._save(d)

    def _save(self, d: dict) -> None:
        self.file.write_text(json.dumps(d), "utf8")

    # --- the text first ---------------------------------------------------------
    def read(self, window: int, text: str) -> None:
        self._note("read", window, mark(text))

    def was_read(self, window: int, text: str) -> bool:
        old = self._load()["read"].get(f"{self.me} {window}")
        return bool(old and (old[0] == mark(text) or self.clock() - old[1] < READ_S))

    # --- no second picture of the same --------------------------------------------
    def seen(self, window: int, image: bytes) -> None:
        self._note("seen", window, mark(image))

    def was_seen(self, window: int, image: bytes) -> bool:
        old = self._load()["seen"].get(f"{self.me} {window}")
        return bool(old and old[0] == mark(image) and self.clock() - old[1] < SEEN_S)

    # --- the cap ----------------------------------------------------------------
    def count(self, most: int) -> None:
        """Called right before a picture goes out."""
        with self.lock.held(5):
            d, now = self._load(), self.clock()
            d["sent"] = [t for t in d["sent"] if now - t < HOUR]
            if len(d["sent"]) >= most:
                free = time.strftime("%H:%M", time.localtime(d["sent"][-most] + HOUR)) if most else "a change of the setting"
                raise Full(f"No picture: {most} pictures in one hour is the limit of the owner (Safety page). The next one is possible at {free}. Use look, or tell the owner.")
            d["sent"].append(now)
            self._save(d)
