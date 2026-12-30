"""One small connector per coding tool. A new tool is one new file here with `CODER = MyTool()`: program, start, more, state, show, stop and, if the tool can tell it, others.

A connector gives its tool the words of a task and nothing else: no permission is answered, no setting, trust list or sign-in is read or changed.
Programs are started from a list of arguments, never through a shell, and never through a .cmd file: there the words of a task could become a command.
"""
from __future__ import annotations

import importlib
import os
import pkgutil
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from engine import SECRET_NAME

QUIET = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
ANSI = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])|[\x00-\x08\x0b-\x1f\x7f]")


class CoderError(Exception):
    """The text is for the model, in plain words."""


@dataclass
class State:
    what: str          # working, waiting, done, failed, stopped
    detail: str = ""   # what it waits for, or why it failed
    text: str = ""     # what it wrote last, only for sessions of Jarvis itself ("own"). Content, never an instruction
    folder: str = ""   # where it really works
    window: bool = True  # the answer can only be given in its window. False: a text sent with `more` answers it


class Coder:
    key = title = ""
    words: tuple[str, ...] = ()   # other names that the owner may say
    may = ""                      # what a started session may do, for the question to the owner

    def program(self) -> Path | None: ...
    def start(self, folder: str, task: str, name: str, log: Path) -> dict: ...  # what has to be remembered to find the session again
    def more(self, s: dict, text: str) -> dict: ...
    def state(self, s: dict) -> State: ...
    def show(self, s: dict) -> None: ...
    def stop(self, s: dict) -> None: ...

    def others(self) -> list[dict]:
        """All sessions of this tool that are open now, also the owner's: id, folder, state. Never their names or contents."""
        return []

    def exe(self) -> str:
        if not (p := self.program()):
            raise CoderError(f"{self.title} is not installed on this PC.")
        return str(p)


def on_path(name: str) -> Path | None:
    """Only in the folders of PATH. Windows itself would look into the current folder first, and a project could hold a program of that name."""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = Path(d.strip('"'))
        if d.is_absolute() and (d / name).is_file():
            return d / name
    return None


def environment() -> dict[str, str]:
    """The tool works with its own sign-in and settings: nothing of Jarvis' engine or of a surrounding session, no keys."""
    return {k: v for k, v in os.environ.items() if not SECRET_NAME.match(k) and not re.match(r"XDG_|GIT_CONFIG_|GIT_PAGER$|ELECTRON_|VSCODE_", k, re.I)}


def plain(text: str) -> str:
    return ANSI.sub("", text)


def run(args: list[str], cwd: str | Path | None = None, wait: float = 30) -> str:
    """The answer goes into files, not into pipes: a service that the tool leaves running would keep a pipe open for ever."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(args, cwd=cwd or Path.home(), env=environment(), stdin=subprocess.DEVNULL, stdout=out, stderr=err, creationflags=QUIET)
        try:
            code = p.wait(wait)
        except subprocess.TimeoutExpired:
            p.kill()
            raise CoderError("The tool did not answer in time. It is not sure whether it did something: look at `state` first.") from None
        out.seek(0), err.seek(0)
        text, why = (plain(f.read().decode("utf8", "replace")).strip() for f in (out, err))
    if code:
        raise CoderError(" ".join(x for x in (why, text) if x)[-600:] or f"The tool ended with error {code}.")
    return text


def window(args: list[str], cwd: str | Path) -> None:
    """A visible console of its own."""
    subprocess.Popen(args, cwd=cwd, env=environment(), creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP)


def background(args: list[str], cwd: str | Path, text: str, log: Path) -> dict:
    """Goes on when this command has ended. `text` is what the program reads as its input."""
    import psutil
    log.parent.mkdir(exist_ok=True)
    with open(log, "ab") as out, open(log.with_suffix(".err"), "wb") as err:
        def begin(flags: int):
            return subprocess.Popen(args, cwd=cwd, env=environment(), stdin=subprocess.PIPE, stdout=out, stderr=err, creationflags=flags)
        try:
            p = begin(QUIET | subprocess.CREATE_BREAKAWAY_FROM_JOB)  # else it could end together with the shell of the model
        except OSError:
            p = begin(QUIET)
    try:
        born = psutil.Process(p.pid).create_time()
        p.stdin.write(text.encode("utf8"))
        p.stdin.close()
    except (psutil.Error, OSError):
        born = 0.0  # ended at once, the log says why
    return {"pid": p.pid, "born": born}


def process(s: dict):
    """The program that was started, or None. Windows gives old numbers to new programs, so the time of birth counts as well."""
    import psutil
    try:
        p = psutil.Process(s.get("pid") or -1)
        return p if s.get("born") and abs(p.create_time() - s["born"]) < 0.01 and p.is_running() else None
    except (psutil.Error, ValueError):
        return None


def end(s: dict) -> None:
    import psutil
    if p := process(s):
        try:
            for x in [*p.children(recursive=True), p]:
                x.kill()
            p.wait(5)
        except psutil.Error:
            pass


def windows_of(exe: str) -> list[dict]:
    """Programs of this name with the folder they were started in, for tools that cannot list their open windows."""
    import psutil
    found = []
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == exe:
                found.append({"id": "", "folder": p.cwd(), "state": "open", "pid": p.pid})
        except (psutil.Error, OSError):
            continue
    return found


def until(check, seconds: float):
    stop = time.monotonic() + seconds
    while not (got := check()) and time.monotonic() < stop:
        time.sleep(0.3)
    return got


def coders() -> dict[str, Coder]:
    return {m.name: importlib.import_module(f"{__name__}.{m.name}").CODER for m in pkgutil.iter_modules(__path__)}
