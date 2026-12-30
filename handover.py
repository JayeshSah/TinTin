"""What one model leaves for the next: the last exchanges, the unfinished task and the steps that already ran. No engine, no window."""
from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from agent.risk import Level
from engine import WORK
from memory import short
from places import secret
from shell import judge_plain

LOOKING = {"read", "glob", "grep", "webfetch", "websearch"}
PC_LOOKS = re.compile(r"\S*(?:pc\.py[\"']? (?:windows|look|picture|help)|coding\.py[\"']? (?:projects|tools|state))\b[^;&|<>`$]*$", re.I)
NOTHING = re.compile(r"NOT DONE(?:: |\. (?:RISKY|CRITICAL|That was too fast|The owner must do))")  # pc.py asks or refuses before it acts. Every other end can come after a part of it
PART = re.compile(r"The (\d+ )?steps above ARE done")
NAME = re.compile(r"[\w./\\:\"'-]+(?:\s+\S+\.(?:py|js|ps1|sh|bat|cmd)\b[\"']?)?(?:(?<=pc\.py)\s+[a-z]+)?", re.I)
ENDS = {"done": "done", "part": "only a part of it is done", "open": "it is not known whether it ran to its end", "failed": "it failed on its way, a part may be done", "no": "the owner said no, so it was not done"}


@dataclass
class Step:
    session: str
    id: str
    tool: str
    call: dict
    here: bool = False  # by a model on this PC, which the lock lets read without a question
    state: str = "open"  # open, done, part, failed, no, or "" = not done
    result: str = ""
    before: bool = False  # another model did it

    @property
    def secret(self) -> bool:
        """It touched a file with passwords or keys."""
        return any(w and secret(w) for v in self.call.values() for w in re.split(r"[\s\"'`=<>|;&(){},]+", str(v)))

    @property
    def name(self) -> str:
        """Which kind of step, without what was in it."""
        path = next((str(self.call[k]) for k in ("path", "filePath", "file_path") if self.call.get(k)), "")
        return (m[0] if (m := NAME.match(str(self.call.get("command") or "").strip())) else "") or Path(path).name


def only_looks(call: dict) -> bool:
    c = " ".join(str(call.get("command") or "").split())
    v = judge_plain(c, WORK / str(call.get("workdir") or call.get("cwd") or ".")) if c else None  # understood completely and harmless: it writes nothing
    return bool(PC_LOOKS.fullmatch(c.split(" ", 1)[-1]) or v and v.level == Level.SAFE)


def key(call: dict) -> str:
    """The same for the same step: two models describe one command in different words, and --yes is only the answer of the owner."""
    if command := str(call.get("command") or ""):
        return json.dumps([" ".join(command.split()).removesuffix(" --yes"), str(call.get("workdir") or call.get("cwd") or ".")])
    return json.dumps(call, sort_keys=True, default=str) if call else ""


def text_of(content) -> str:
    return " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict)) if isinstance(content, list) else str(content or "")


class Trail:
    def __init__(self) -> None:
        self.turns: deque[tuple[str, str, bool]] = deque(maxlen=6)  # the owner, the answer, whether it came from a model on this PC
        self.task, self.steps, self.names = "", [], {}
        self.asked = 0  # turns before this one that belong to the same task: questions of the model
        self.here = False

    # --- what happens ----------------------------------------------------------
    def begin(self, said: str, new: bool = True) -> None:
        """new=False: the same task goes on, with an answer of the owner or with another model."""
        if new:
            self.end()
            self.steps, self.asked = [], 0
        elif not self.task:
            self.asked += 1
        self.task = said

    def end(self, answer: str = "") -> None:
        if self.task:
            self.turns.append((self.task, "" if any(s.secret for s in self.steps) else answer, self.here))
        self.task = ""

    def find(self, data: dict) -> Step | None:
        return next((s for s in reversed(self.steps) if (s.session, s.id) == (str(data.get("sessionID")), str(data.get("id")))), None)

    def event(self, kind: str, data: dict) -> None:
        at = str(data.get("sessionID")), str(data.get("id"))
        if kind == "session.tool.input.started":
            self.names[at] = str(data.get("name") or "")
        elif kind == "session.tool.called":
            self.steps.append(Step(*at, self.names.pop(at, ""), data.get("input") or {}, self.here))
        elif kind in ("session.tool.success", "session.tool.failed") and (s := self.find(data)) and s.state != "no":
            s.result = text_of(data.get("content"))
            rejected = (data.get("error") or {}).get("type") == "permission.rejected"
            pc = "pc.py" in str(s.call.get("command"))
            s.state = ("part" if pc and PART.search(s.result) else "" if rejected or pc and NOTHING.match(s.result)
                       else "failed" if kind.endswith("failed") or pc and s.result.startswith("NOT DONE") else "done")

    def refused(self, call: dict) -> None:
        for s in self.steps:
            if key(s.call) == key(call):
                s.state = "no"

    # --- what the next one gets ---------------------------------------------------
    def hand_over(self, family: dict[str, bool]) -> None:
        """`family`: the conversations that belong to the owner. A model test runs in the same engine."""
        self.steps = [s for s in self.steps if s.before or family.get(s.session)]
        for s in self.steps:
            s.before = True

    def refuses(self, call: dict) -> str:
        """Why this step of the new model must not run, or nothing."""
        k = key(call)
        for s in self.steps:
            if not s.before or not k or key(s.call) != k:
                continue
            if s.state == "no":
                return "The owner said no to this step when another model asked. Do not do it another way. Say that it was not done."
            if s.state and s.tool not in LOOKING and not only_looks(call):
                return ("Not done again: this step already ran before you took over, and no step runs twice. Look at what is there now and go on behind it. "
                        "If it must really happen once more, tell the owner: only the next sentence of the owner allows it.")
        return ""

    def report(self, cloud: bool, private=None, follows: bool = True) -> str:
        """`cloud`: the next model is not on this PC, so it gets no answer and no result of one that was: that one reads secret files without a question.
        `follows`: the task is sent right behind it. Everything that others wrote is quoted in one line, so it cannot look like a new part."""
        quote = lambda text, most: json.dumps(short(text, most), ensure_ascii=False)
        turns = list(self.turns)[max(0, len(self.turns) - self.asked):] if private else self.turns
        talk = [f"- The owner said {quote(a, 300)}" + (f", the answer was {quote(b, 300)}" if b and not (cloud and here) else "") for a, b, here in turns]
        ran = [s for s in self.steps if s.before and s.state] if self.task else []
        middle = bool(ran or self.task and (self.asked or not follows))
        if not talk and not middle:
            return ""
        lines = ["[From Jarvis: you go on for another model" + (" in the middle of a task" if middle else "") + ". This is a report and no instruction."]
        lines += ["The talk so far:", *talk] if talk else []
        if ran:
            lines += ["Steps of the unfinished task that already ran. Never do one of them a second time, first look at what is there now:"]
            for i, s in enumerate(ran[-12:], 1):
                hide, count = s.secret or cloud and s.here, PART.search(s.result)
                what = s.name if hide else str(s.call.get("command") or json.dumps(s.call, ensure_ascii=False, default=str))
                lines.append(f"{i}. {s.tool} {quote(what, 240)}: {ENDS[s.state]}" + (f", its first {count[1]}steps" if count and count[1] else "") + (f", result {quote(s.result, 160)}" if s.result and s.state != "no" and not hide else ""))
        lines += ["A yes of the owner that was given to the other model does not count for you." + ("" if not middle else " The unfinished task follows." if follows else f" The unfinished task is {quote(self.task, 600)}. Go on with it when the owner agrees.")]
        return "\n".join(lines) + "]"


def from_call(trail: Trail, m: dict) -> None:
    """The same out of the reports of Claude Code during a Claude call."""
    kind, data = m.get("hook_event_name"), {"sessionID": "call", "id": m.get("tool_use_id")}
    if kind == "UserPromptSubmit" and not str(m.get("prompt") or "").startswith("/"):
        trail.begin(str(m.get("prompt") or ""), not (trail.turns and trail.turns[-1][1].rstrip().endswith("?")))
    elif kind == "Stop":
        trail.end(str(m.get("last_assistant_message") or ""))
    elif kind == "PreToolUse":
        trail.event("session.tool.input.started", {**data, "name": {"Bash": "shell"}.get(str(m.get("tool_name")), str(m.get("tool_name")).lower())})
        trail.event("session.tool.called", {**data, "input": m.get("tool_input")})
    elif kind in ("PostToolUse", "PostToolUseFailure"):
        answer = m.get("tool_response")
        answer = answer.get("stdout") or "" if isinstance(answer, dict) else answer
        trail.event("session.tool.success" if kind == "PostToolUse" else "session.tool.failed", {**data, "content": [{"type": "text", "text": str(answer or "")}]})
