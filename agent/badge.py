"""Which task a command of pc.py belongs to. Jarvis writes it into the environment of the task's session. A model cannot change it: guard.py refuses such a command line."""
from __future__ import annotations

import os
from typing import NamedTuple

ENV = "JARVIS_TASK"
HANDED = "Handed over."  # pc.py says it when a part of an order may become a task of its own, tasks.py waits for it


class Badge(NamedTuple):
    id: str = ""         # random, so nobody can guess the one of another task
    slot: int = 0        # chooses the colour of the pointer
    part: bool = False   # made from a larger order, so it cannot be split again
    name: str = ""       # "the letter"

    def text(self) -> str:
        return f"{self.id}|{self.slot}|{int(self.part)}|{self.name}"


def read(text: str | None = None) -> Badge:
    """Without a task: an empty badge, for example in a Claude call."""
    id_, slot, part, name = ((os.environ.get(ENV, "") if text is None else text).split("|", 3) + [""] * 4)[:4]
    return Badge(id_, int(slot), part == "1", name) if id_ and slot.isdigit() else Badge()
