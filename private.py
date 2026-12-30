"""Private mode: "Hey Jarvis, work only in Word". The limit is one program, optionally one window title. The process decides, never the title alone.

Only the owner sets and ends it: with a spoken sentence, on the dashboard or in the menu of the dot. It lies in a file in Jarvis' own folder, which is closed for models.
`guard.py` and `pc.py` read it before every step, so a change counts at once. A file that cannot be read allows nothing. It stays when Jarvis starts again.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

from agent.hands import foreground, owner_of, programs, window_info, windows_titled
from agent.risk import DELETE, canon

FILE = Path(__file__).resolve().parent / "private.json"
# These run anything, or are only a door to another program, so they say nothing about what is open in them. Python is Jarvis himself.
HOSTS = re.compile(r"(?:_proxy|\\(?:update|cmd|conhost|powershell|pwsh|pythonw?|wscript|cscript|mshta|mmc|rundll32|msiexec|unins\w*))\.exe$")


class Only(NamedTuple):
    name: str
    program: str      # path of the program or name of its Store package, see hands.programs
    app_id: str = ""  # for the Start menu. Empty: it can only be used while it is open
    title: str = ""   # part of the window title, as norm() writes it


class Unclear(Exception):
    """Said to the owner as it is. Nothing was changed."""


def load() -> Only | None:
    try:
        d = json.loads(FILE.read_text("utf8"))
        return None if d is None else Only(**{k: str(d[k]) for k in Only._fields})
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return Only("a program that I cannot read any more", "")


def save(only: Only | None) -> None:
    FILE.write_text(json.dumps(only and only._asdict()), "utf8")  # half written it cannot be read, and that allows nothing


# --- the sentences of the owner ---------------------------------------------------------
_START = re.compile(r"(?:(?:work|stay) only|only (?:work|stay)) (?:in|with|inside) (?P<a>.+)|(?:work|stay) (?:in|inside) (?P<b>.+) only|(?:(?:start|turn on|switch on) )?(?:the )?private mode(?: (?:in|with|for) (?P<c>.+)| on)?")
_END = re.compile(r"(?:you can )?work (?:everywhere|anywhere|in all programs)|(?:end|stop|leave|turn off|switch off) (?:the )?private mode|(?:turn |switch )?(?:the )?private mode off")
_BEFORE, _AFTER = re.compile(r"^(?:(?:please|now|from now on|can you|could you) )+"), re.compile(r"(?: (?:please|now|again|from now on))+$")


def norm(said: str) -> str:
    text = re.sub(r"['’]", "", said.lower())
    text = re.sub(r"[,!?;:\"]|\.(?=\s|$)", " ", text)  # a dot inside a name stays
    return " ".join(text.split())


def names(text: str) -> tuple[str, str]:
    """"Word in the window letter to Anna" is a program and a title."""
    name, _, title = re.sub(r" (?:in|with|and) the window (?:called |named )?", "\n", text, count=1).partition("\n")
    return re.sub(r"^the (?:program |app )?| (?:program|app)$", "", name), title


def order(said: str) -> tuple[str, str] | tuple[()] | None:
    """(program, title), () for the end, None when the sentence is something else."""
    text = _AFTER.sub("", _BEFORE.sub("", norm(said)))
    if _END.fullmatch(text):
        return ()
    m = _START.fullmatch(text)
    return names(m["a"] or m["b"] or m["c"] or "") if m else None


# --- which program is meant --------------------------------------------------------------
def _start_menu() -> list[dict]:
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; ConvertTo-Json -Compress @((New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder').Items() | "
              "ForEach-Object {@{name=$_.Name; id=$_.Path; file=[string]$_.ExtendedProperty('System.Link.TargetParsingPath')}})")
    return json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, encoding="utf8", timeout=20, creationflags=0x08000000).stdout)


def program_of(app: dict) -> str:
    """What a window of this Start menu entry will belong to. Empty: that cannot be told."""
    file, id_ = str(app["file"]).lower(), str(app["id"])
    if id_ == "Microsoft.Windows.Explorer":
        return os.path.expandvars(r"%windir%\explorer.exe").lower()
    if not file and "!" in id_:
        return id_.split("!")[0].lower()
    return file if file.endswith(".exe") and not HOSTS.search(file) else ""


def _apps() -> list[Only]:
    try:
        return [Only(a["name"], p, a["id"]) for a in _start_menu() if (p := program_of(a)) and not DELETE.search(a["name"])]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise Unclear("I cannot read the list of programs.") from None


def find(name: str, title: str = "") -> Only:
    want, title = norm(name), norm(title)
    if not want:
        raise Unclear("Which program? Say for example: work only in Word.")
    apps = _apps()
    hits = [a for a in apps if norm(a.name) == want] or [a for a in apps if f" {want} " in f" {norm(a.name)} "]
    hits = hits or [Only(name, p) for h in windows_titled("") for p in programs(h) if p.endswith(f"\\{want}.exe") and not HOSTS.search(p)]
    if not hits:
        raise Unclear(f"I cannot tell which program {name[:60]} is.")
    if len({a.program for a in hits}) > 1:
        raise Unclear(f"Several programs fit {name[:60]}: {', '.join(sorted({a.name for a in hits})[:4])}. Say the whole name.")
    only = min(hits, key=lambda a: len(a.name))._replace(title=title)
    if title and not any(allows(h, only) for h in windows_titled("")):
        raise Unclear(f"I see no window of {only.name} called {title[:60]}.")
    return only


def front() -> Only:
    """The program that the owner has in front."""
    h, _, title = foreground()
    mine = programs(h) if h and title != DESKTOP else set()
    if not mine:
        raise Unclear("There is no program in front.")
    open_now = [Only(Path(p).stem.capitalize(), p) for p in mine if p.endswith(".exe") and not HOSTS.search(p)]
    hits = [a for a in _apps() if a.program in mine] or open_now
    if not hits:
        raise Unclear("I cannot keep to the program in front.")
    return min(hits, key=lambda a: len(a.name))


# --- the check -----------------------------------------------------------------------------
DESKTOP = "Program Manager"


def allows(h: int, only: Only | None = None) -> bool:
    """A window of the program, or a dialog that such a window has opened. Without private mode: every window."""
    only = only or load()
    if only is None:
        return True
    for _ in range(4):
        if not h:
            return False
        title = window_info(h)[2]
        if only.program and title != DESKTOP and only.program in programs(h) and only.title in norm(title):
            return True
        h = owner_of(h)
    return False


def leaves(combo: str) -> bool:
    """Keys that Windows takes for itself: they open or show other programs."""
    keys = set(canon({"keys": combo.lower().split("+") if combo != "+" else ["+"]}))
    return "win" in keys or "alt" in keys and bool(keys & {"tab", "escape", "ctrl"}) or {"ctrl", "escape"} <= keys


def fits(words: list[str], only: Only) -> bool:
    """A command for pc.py, before it runs. pc.py looks again at the moment of each step, because a plan opens and changes windows on its way."""
    def here(title: str) -> bool:  # no window at all: a dialog that opens later, pc.py will see whose it is
        hits = [h for h in windows_titled(title) if window_info(h)[2].strip()]
        return not hits or any(allows(h, only) for h in hits)

    def start(name: str) -> bool:
        return bool(only.app_id and norm(name) and f" {norm(name)} " in f" {norm(only.name)} ")

    def step(text: str) -> bool:
        what, _, rest = text.strip().partition(" ")
        what, rest = what.lower(), rest.strip()
        if what in ("window", "open"):
            return here(rest) if what == "window" else start(rest)
        return what in ("click", "fill", "type", "scroll", "wait", "look") or what == "keys" and not leaves(rest.split("=>")[0].strip())
    what, rest = words[0], (words[1:-1] if words[-1] == "--yes" else words[1:]) + ["", ""]
    if what == "plan":
        return all(step(s) for s in rest if s)
    if what == "open":
        return start(rest[0])
    return what in ("windows", "help") or what in ("look", "click", "fill", "type", "scroll", "keys") and here(rest[0]) and not (what == "keys" and leaves(rest[1]))


def why(only: Only) -> str:
    return f"private mode is on, the owner allows only {only.name}" + (f" and there only the window {only.title!r}" if only.title else "")


def line(only: Only) -> str:
    """What the model is told with every sentence of the owner."""
    return (f"[From Jarvis: {why(only)}. Only pc.py works, and only on windows of {only.name}. Files, other commands, searches, the web, pictures and helpers are refused. "
            "Do not look for another way. If the task needs more, say so: only the owner can end private mode.]")


OVER = "[From Jarvis: private mode is over, all tools work again.]"
