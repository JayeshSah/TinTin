"""Codex without a window: nobody can answer a question there, so nothing may need one. It writes inside the project only (its own sandbox) and whatever wants more simply fails."""
from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from coders import Coder, CoderError, State, background, end, on_path, plain, process, until, window, windows_of

LIMITS = ["-s", "workspace-write"]
# The sandbox holds only the commands of Codex, not the servers, plugins, hooks and the `notify` program of the owner, and rules can let commands out of it.
# So a run of Jarvis goes without them. The sign-in stays. Projects are trusted in the settings of the owner, so their own .codex folder is not loaded either.
ALONE = ["--ignore-user-config", "--ignore-rules", *(x for f in ("hooks", "plugins", "apps") for x in ("--disable", f))]
# never ask = never get more than the sandbox gives
FIXED = ["approval_policy=never", "sandbox_workspace_write.network_access=false"]
KEEP = {"model": r"[\w./:-]{1,60}", "model_reasoning_effort": r"\w{1,12}", "windows.sandbox": "mxc|elevated|unelevated"}


def events(s: dict, new: bool = False) -> list[dict]:
    """new: only what came after the last thing that was sent."""
    out = []
    try:
        for line in Path(s["log"]).read_bytes()[s.get("from", 0) if new else 0:].decode("utf8", "replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    except OSError:
        pass
    return out


def pinned() -> list[str]:
    """Without the owner's settings, but with the model and the kind of sandbox that were chosen there. Nothing else is taken from that file."""
    try:
        mine = tomllib.loads((Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml").read_text("utf8"))
    except (OSError, ValueError):
        mine = {}
    windows = mine.get("windows") if isinstance(mine.get("windows"), dict) else {}
    found = {"windows.sandbox": windows.get("sandbox") or "elevated", **({} if mine.get("model_provider") else {k: mine.get(k) for k in ("model", "model_reasoning_effort")})}
    kept = [f"{k}={v}" for k, v in found.items() if isinstance(v, str) and re.fullmatch(KEEP[k], v)]
    return [*ALONE, *(x for v in [*FIXED, *kept] for x in ("-c", v))]


def thread(s: dict) -> str:
    return next((str(e["thread_id"]) for e in events(s) if e.get("type") == "thread.started" and e.get("thread_id")), "")


class Codex(Coder):
    key, title, words = "codex", "Codex", ("codex cli", "openai codex")
    may = "it runs commands and changes or deletes files in this folder without asking, and it can read other files on this PC"

    def program(self):
        return on_path("codex.exe")

    def begin(self, args: list[str], folder: str, text: str, log: Path) -> dict:
        s = {"log": str(log), "from": log.stat().st_size if log.exists() else 0, "stopped": False, **background([self.exe(), "exec", *args], folder, text, log)}
        until(lambda: events(s, True) or not process(s), 10)
        if not process(s) and not events(s, True):
            raise CoderError("Codex did not start: " + (self.state(s).detail or "it gave no reason"))
        return s

    def start(self, folder, task, name, log):
        # the task is read from the input ("-"), so nothing in it can be an option
        return self.begin(["--json", *LIMITS, *pinned(), "-C", folder, "-"], folder, task, log)

    def more(self, s, text):
        if process(s):
            raise CoderError("It is still working and takes nothing in between. Wait until it is done, or `stop` it first when the owner wants the change now.")
        if not (t := thread(s)):
            raise CoderError("This session never really began, start a new one.")
        return self.begin([*LIMITS, "-C", s["folder"], "resume", "--json", *pinned(), t, "-"], s["folder"], text, Path(s["log"]))

    def state(self, s):
        what, why, text = "", "", ""
        for e in events(s, True):
            kind, item = e.get("type"), e.get("item") or {}
            if kind == "turn.started":
                what = why = ""
            elif kind == "turn.completed":
                what = "done"
            elif kind in ("turn.failed", "error"):
                why = str((e.get("error") or {}).get("message") if isinstance(e.get("error"), dict) else e.get("message") or "")
                what = "failed" if kind == "turn.failed" else what
            elif kind == "item.completed" and item.get("type") == "agent_message":
                text = str(item.get("text") or "")
        if process(s):
            return State("working", "", text, s.get("folder", ""))
        if s.get("stopped"):
            return State("stopped", "", text, s.get("folder", ""))
        if not what:
            what = "failed"
            try:
                why = why or plain(Path(s["log"]).with_suffix(".err").read_text("utf8", "replace")).strip()[-400:]
            except OSError:
                pass
        return State(what, why[:400] if what == "failed" else "", text, s.get("folder", ""))

    def show(self, s):
        if process(s):
            raise CoderError("Codex works without a window until it is done. `state` tells how far it is.")
        if not (t := thread(s)):
            raise CoderError("There is nothing to show, this session never really began.")
        window([self.exe(), "resume", "-C", s["folder"], t], s["folder"])

    def stop(self, s):
        end(s)

    def others(self):
        return windows_of("codex.exe")


CODER = Codex()
