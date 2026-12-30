"""The safety lock for every model: OpenCode asks here before each step. Harmless steps pass, risky ones need one yes of the owner, critical ones two."""
from __future__ import annotations

import json
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Callable, NamedTuple

import coding
import private
import webwindow
from agent.risk import BULK, DB_FILES, Level, Verdict
from engine import WORK, Engine, EngineError
from places import RUNS_LATER, elsewhere, inside, new_file, odd, own, secret, windows_device_path
from shell import AWAY, CURLY, OWN, SAFE, judge_line, searches
from web import addresses, judge_address

HERE = Path(__file__).resolve().parent
PYTHON = Path(sys.executable).with_name("python.exe")  # Jarvis itself runs without a console
# One word of a pc.py command. Nothing inside can start another command: PowerShell also takes the curly quotes for quotes.
WORD = rf"""(?:'[^'\r\n{CURLY}]*'|"[^"$`\\\r\n{CURLY}]*"|[\w.:/+=-]+)"""
HANDS = re.compile(rf"[\"']?{re.escape(PYTHON.as_posix())}[\"']?[ \t]+[\"']?{re.escape((HERE / 'pc.py').as_posix())}[\"']?((?:[ \t]+{WORD})+)", re.I)
@dataclass
class Step:
    """One question of OpenCode, together with the call of the model that led to it."""
    action: str
    resources: list[str]
    call: dict = field(default_factory=dict)      # what the model really wrote
    files: list[dict] = field(default_factory=list)
    folder: Path = WORK


def hands(command: str) -> list[str]:
    """The words of a command that is nothing but one call of pc.py, else nothing."""
    c = command.strip()
    m = HANDS.fullmatch(" ".join([*(w.replace("\\", "/") for w in c.split(" ")[:2]), *c.split(" ")[2:]]))
    return [w.strip("\"'") for w in re.findall(WORD, m[1])] if m else []


def judge_private(step: Step, only: private.Only) -> Verdict:
    """Private mode: pc.py on windows of the one program, nothing else. Then the usual rules. The place of a command is asked before the command itself, so it counts the same."""
    words = hands(str(step.call.get("command") or "")) if step.action in ("shell", "external_directory") else []
    folder = str(step.folder / str(step.call.get("workdir") or step.call.get("cwd") or "."))
    good = words and private.fits(words, only) and not elsewhere(folder)
    return SAFE if good else Verdict(Level.BLOCKED, [private.why(only)])


def judge_command(command: str, pictures: bool, folder: Path = WORK) -> Verdict:
    c = command.strip()
    if words := coding.read(c):
        return coding.judge(words)
    if words := hands(c):
        if words[0] == "web":
            if "--yes" not in c:  # webwords.py judges the step itself, on the page that is really there
                return SAFE
            why = webwindow.asked(words[1:])  # the owner sees what is really there, not only what the model wrote
            return Verdict(Level.RISKY, [why]) if why else Verdict(Level.BLOCKED, ["the browser window has not asked about exactly this command: send it alone and without --yes first"])
        if words[0] == "picture" and not pictures:
            return Verdict(Level.BLOCKED, ["window picture sharing is disabled; use look"])
        # pc.py judges the step itself. Its --yes stands for the owner's answer, so the owner is asked here.
        return Verdict(Level.RISKY, ["a step inside a program that pc.py found risky"]) if "--yes" in c else SAFE
    return judge_line(c, folder)


def judge_edit(step: Step, created: set[Path]) -> Verdict:
    known = {str(f.get("file")): f.get("status") for f in step.files}
    paths = {r: step.folder / r for r in {*step.resources, *known}}
    worst = SAFE
    for name, path in paths.items():
        if elsewhere(str(path)):
            worst = max(worst, Verdict(Level.CRITICAL, ["writes to another computer"]), key=lambda x: x.level)
            continue
        suffix, real = PurePath(name).suffix.lower(), path.resolve()
        exists = path.exists()
        if own(path):
            return OWN
        level, why = new_file(path, name)
        if secret(str(real)):
            v = Verdict(Level.CRITICAL, ["changes a file with passwords or keys"])
        elif odd(name) or RUNS_LATER.search(real.as_posix()):
            v = Verdict(Level.CRITICAL, [why])
        elif exists and suffix in DB_FILES:
            v = Verdict(Level.CRITICAL, ["changes a database file"])
        elif known.get(name) == "deleted":
            v = Verdict(Level.CRITICAL if len(paths) > BULK else Level.RISKY, ["deletes a file"])
        elif exists and real not in created:
            v = Verdict(Level.CRITICAL if len(paths) > BULK else Level.RISKY, ["changes an existing file"])
        else:
            v = Verdict(Level(level), [why] if why else [])
        worst = max(worst, v, key=lambda x: x.level)
    return worst if paths else Verdict(Level.RISKY, ["changes files"])


def judge(step: Step, created: set[Path] = frozenset(), pictures: bool = False, maker: str = "", links: set[str] = frozenset(), only: private.Only | None = None) -> Verdict:
    """`maker` is empty when the model runs on this PC. `only`: private mode is on."""
    paths = [*step.resources, *(str(f.get("file") or "") for f in step.files)]
    if step.action == "shell":
        paths.append(str(step.call.get("command") or ""))
    if any(windows_device_path(path) for path in paths):
        return Verdict(Level.BLOCKED, ["Windows device and extended-length paths are blocked"])
    if only and (v := judge_private(step, only)).level > Level.SAFE:
        return v
    a = step.action
    if a == "shell":
        whole = str(step.call.get("command") or "")
        if not whole:
            return Verdict(Level.BLOCKED, ["the safety check did not see this command, send it once more"])
        folder = step.folder / str(step.call.get("workdir") or step.call.get("cwd") or ".")
        return judge_command(whole, pictures, folder)
    if a == "read":
        for r in step.resources:
            path = step.folder / r
            if elsewhere(str(path)):
                return AWAY
            if own(path) and not (pictures and path.resolve() == HERE / "picture.jpg"):
                return OWN
            if (secret(str(path.resolve())) or odd(r)) and maker:
                return Verdict(Level.CRITICAL, [f"reads a file with passwords or keys, and its content would go to {maker}"])
        return SAFE
    if a == "edit":
        return judge_edit(step, created)
    if a == "grep":
        where = step.folder / str(step.call.get("path") or ".")
        if elsewhere(str(where)):
            return AWAY
        if secret(str(where.resolve())):
            return Verdict(Level.BLOCKED, ["search in a narrower folder, this one holds protected files"])
        only = [str(step.call[k]) for k in ("include", "glob") if step.call.get(k)]
        return (searches(where, only, step.resources) if maker or own(where) or inside(HERE, where) else None) or SAFE
    if a == "external_directory":  # only the place. The step itself is asked right after it, except a search for file names
        return AWAY if any(elsewhere(r) for r in step.resources) else SAFE
    if a == "webfetch":
        return max((judge_address(r, links) for r in step.resources), key=lambda v: v.level, default=SAFE)
    if a in ("subagent", "skill"):  # their steps are asked one by one
        return SAFE
    if a in ("glob", "websearch"):  # only names of files, only words for the search service
        return SAFE
    return Verdict(Level.RISKY, [f"an unknown kind of step: {a}"])


MOST_LETTERS = 340  # fits on the dot with every letter visible, measured with wide letters


def room(text: str) -> int:
    """Wide letters and foreign signs count twice."""
    return sum(2 if x in "MWmw@%" or ord(x) > 126 else 1 for x in text)


class Question(NamedTuple):
    """What the owner reads and hears. Always the real command or path, never a description by the model."""
    what: str
    reason: str
    step: Step
    short: str = ""  # spoken instead when `what` is too long to be read aloud


def question(step: Step, verdict: Verdict) -> Question | None:
    """None when it cannot be shown completely: nobody may agree to something that is not visible."""
    short = ""
    if step.action == "shell":
        folder = step.folder / str(step.call.get("workdir") or step.call.get("cwd") or ".")
        raw = str(step.call.get("command") or "").strip()
        what = "run: " + raw + (f" (in the folder {folder.as_posix()})" if folder.resolve() != step.folder.resolve() else "")
        if words := coding.read(raw):
            what, short = coding.question(words)
    else:
        verb = {"edit": "change", "read": "read", "webfetch": "open", "grep": "search for", "external_directory": "look into"}.get(step.action, step.action)
        raw = ", ".join(step.resources)
        what = f"{verb} {raw}"
    if room(what) > MOST_LETTERS or len(raw.splitlines()) > 6 or re.search(r"[ \t]{12}", raw) or any(unicodedata.category(x)[0] in "CZ" and x not in " \r\n\t" for x in raw):
        return None
    return Question("May I " + re.sub(r"\s*\r?\n\s*", " \u23ce ", what) + "?", "; ".join(verdict.reasons) + ".", step, f"May I {short}? The task is on the screen." if short else "")


def write_rules() -> None:
    """The rules that every model gets, with the real paths of this PC."""
    text = (HERE / "rules.md").read_text("utf8").replace("{PC}", f"{PYTHON.as_posix()} {(HERE / 'pc.py').as_posix()}").replace("{CODING}", f"{PYTHON.as_posix()} {(HERE / 'coding.py').as_posix()}")
    (HERE / "talk").mkdir(exist_ok=True)
    (HERE / "talk/CLAUDE.md").write_text(text, "utf8")


class Guard:
    """Reads the events of the engine and answers its questions. `ask(question, again)` waits for the owner and returns True only for a clear yes."""

    def __init__(self, engine: Engine, ask: Callable[[Question, bool], bool], pictures: Callable[[], bool] = lambda: False, maker: Callable[[str], str] = lambda session: "the maker of the model", root: str = ""):
        self.engine, self.ask, self.pictures, self.maker, self.root = engine, ask, pictures, maker, root
        self.family: dict[str, bool] = {root: True}
        self.calls: dict[tuple[str, str], dict] = {}
        self.links: set[str] = set()  # addresses that the web itself showed. Others are made up by the model and could carry something out
        self.names: dict[tuple[str, str], str] = {}
        self.folders: dict[str, Path] = {}
        self.created: set[Path] = set()
        self.seen: set[str] = set()
        self.door = threading.Lock()
        self.turn = threading.Lock()  # one question at a time
        self.tell: Callable[[set[str]], None] = lambda links: None  # Jarvis' browser window may open these as well

    def event(self, kind: str, data: dict) -> None:
        if kind == "session.tool.called":
            self.calls[str(data.get("sessionID")), str(data.get("id"))] = data.get("input") or {}
        elif kind == "session.tool.success" and self.names.get((str(data.get("sessionID")), str(data.get("id")))) in ("webfetch", "websearch"):
            self.links |= addresses(json.dumps(data.get("content"), ensure_ascii=False))
            self.tell(self.links)
        elif kind == "session.tool.input.started":
            self.names[str(data.get("sessionID")), str(data.get("id"))] = str(data.get("name"))
        elif kind == "form.created":  # it is only seen in the command window: closed, so that the model goes on instead of waiting for ever
            form = data.get("form") or {}
            threading.Thread(target=self.close_form, args=(str(form.get("sessionID")), str(form.get("id"))), daemon=True).start()
        elif kind == "permission.asked":
            with self.door:  # the events and the look for missed questions run at the same time
                if data.get("id") in self.seen:
                    return
                self.seen.add(data["id"])
            threading.Thread(target=self.handle, args=(data,), daemon=True).start()

    def close_form(self, session: str, form: str) -> None:
        try:
            self.engine.close_form(session, form)
        except EngineError:
            pass  # answered in the command window in the meantime

    def mine(self, session: str) -> bool:
        """Only the own conversation and its helpers. A model test runs in the same engine and has its own lock."""
        if not self.root:
            return True
        if session not in self.family:
            parent = self.engine.call("GET", f"/api/session/{session}").get("parentID")
            self.family[session] = bool(parent) and self.mine(parent)
        return self.family[session]

    def folder(self, session: str) -> Path:
        if session not in self.folders:
            self.folders[session] = Path(self.engine.call("GET", f"/api/session/{session}")["location"]["directory"])
        return self.folders[session]

    def catch_up(self) -> None:
        """Questions that were asked while the connection was away."""
        for data in self.engine.call("GET", "/api/permission/request") or []:
            self.event("permission.asked", data)

    def handle(self, data: dict) -> None:
        session, request = data["sessionID"], data["id"]
        try:
            if not self.mine(session):
                return
            yes, why = self.settle(data)
        except Exception as e:  # an error here is never a yes
            yes, why = False, f"The safety check failed ({type(e).__name__}), so this step was not done."
        used = told = None
        if yes and data.get("action") == "shell":
            try:
                line = str(self.calls[session, str((data.get("source") or {}).get("id"))]["command"])
                words = coding.read(line)
                told = coding.allow(words) if words else None  # coding.py wants to see the yes itself
                used = self.engine.allow(line)
            except Exception as e:
                yes, why = False, f"The safety check failed ({type(e).__name__}), so this step was not done."
        try:
            self.engine.decide(session, request, yes, why)
        except EngineError:  # stopped in the meantime
            for x in (used, told):
                if x:
                    x.unlink(missing_ok=True)

    def settle(self, data: dict) -> tuple[bool, str]:
        source, session = data.get("source") or {}, data["sessionID"]
        step = Step(data.get("action", ""), [str(r) for r in data.get("resources") or []], self.calls.get((session, str(source.get("id"))), {}),
                    (data.get("metadata") or {}).get("files") or [], self.folder(session))
        only = private.load()
        verdict = judge(step, self.created, self.pictures(), self.maker(session), self.links, only)
        if verdict.level >= Level.HANDOFF:
            return False, f"Not allowed: {'; '.join(verdict.reasons)}. Do not try it another way."
        if step.action == "shell" and session not in self.engine.cleaned:  # a helper of the model: this command would still see the keys, the next one not
            self.engine.clean(session)
            return False, "Not done yet: the safety check had to prepare this session first. Send the same command once more."
        new = {(step.folder / r).resolve() for r in step.resources if step.action == "edit" and not (step.folder / r).exists()}
        if verdict.level > Level.SAFE:
            with self.turn:
                q = question(step, verdict)
                if q is None:
                    return False, "Not done: too long or with invisible characters, so the owner cannot check it on the screen. Send shorter steps, or write the text to a new file first."
                if not self.ask(q, False) or verdict.level == Level.CRITICAL and not self.ask(q, True):
                    return False, "The owner said no. Do not do it another way. Say that it was not done."
        if verdict.level > Level.SAFE and judge(step, self.created, self.pictures(), self.maker(session), self.links, only).level > verdict.level:
            return False, "Not done: the file or folder has changed since the question. Look again."
        if private.load() != only:  # the answer was for the time before
            return False, "Not done: the owner has just switched private mode. Wait for the next sentence of the owner."
        self.created |= new
        return True, ""
