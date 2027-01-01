"""Claude Code: background sessions of its own service. It keeps its own permission questions, the owner answers them in the window of the session."""
from __future__ import annotations

import json
import re

from coders import Coder, CoderError, State, on_path, run, until, window

SHORT = re.compile(r"backgrounded\W+([0-9a-f]{8})\b")
ASKS = {"permission prompt": "a permission", "sandbox request": "a permission of its sandbox", "worker request": "a permission of a helper", "input needed": "an answer to its question", "dialog open": "an answer in an open dialog"}
STATES = {"working": "working", "blocked": "waiting", "done": "done", "failed": "failed", "stopped": "stopped"}


class Claude(Coder):
    key, title, words = "claude", "Claude Code", ("claude code", "claudecode")
    may = "it asks before it changes files or runs commands, except for what your own settings allow"

    def program(self):
        return on_path("claude.exe")

    def entries(self) -> list[dict]:
        try:
            return [e for e in json.loads(run([self.exe(), "agents", "--json", "--all"])) if isinstance(e, dict)]
        except ValueError:
            raise CoderError("Claude Code gave no readable list of its sessions.") from None

    def entry(self, s: dict) -> dict:
        for e in self.entries():
            if e.get("id") == s["ref"]:
                return e
        raise CoderError("Claude Code does not list this session any more.")

    def begin(self, args: list[str], folder: str, text: str) -> dict:
        try:
            # "default" = it asks. Said on every start, so that a looser setting of the project does not count
            out = run([self.exe(), "--bg", *args, "--permission-mode", "default", "--", text], folder, 100)
        except CoderError as e:
            if "not trusted" in str(e):
                raise CoderError("Claude Code does not know this folder yet. The owner has to start Claude Code there once and answer its question about trust.") from None
            raise
        if not (m := SHORT.search(out)):
            raise CoderError("Claude Code answered something unknown, the session may be running. Look at `state` before anything else.")
        return {"ref": m[1]}

    def start(self, folder, task, name, log):
        return self.begin(["--name", name], folder, task)

    def more(self, s, text):
        e = self.entry(s)
        if e.get("waitingFor") in ASKS and e["waitingFor"] != "input needed" or e.get("status") == "waiting" and not e.get("waitingFor"):
            raise CoderError(f"It waits for {ASKS.get(e.get('waitingFor'), 'the owner')}, more text is no answer to that. The owner answers in its window: `show`.")
        if e.get("state") == "working" or e.get("status") == "busy":
            raise CoderError("It is still working and takes nothing in between. Wait until it is done, or `stop` it first when the owner wants the change now.")
        if e.get("pid"):  # finished, but its program is still there: the same session would only be copied
            if not s.get("own"):
                raise CoderError("This session is open and was not started by TinTin. The owner goes on in its window: `show`.")
            self.stop(s)
            if not until(lambda: not self.entry(s).get("pid"), 10):
                raise CoderError("The session could not be continued, its program is still open.")
        return self.begin(["--resume", e["sessionId"]], s["folder"], text)

    def state(self, s):
        e = self.entry(s)
        what = "waiting" if e.get("status") == "waiting" else "working" if e.get("status") == "busy" else STATES.get(e.get("state"), "waiting")
        detail = ASKS.get(e.get("waitingFor"), "an answer") if what == "waiting" else ""
        try:
            text = run([self.exe(), "logs", s["ref"]]) if s.get("own") else ""
        except CoderError:
            text = ""  # kept only while its program is there
        # blocked without an open prompt = it asked something in its text
        return State(what, detail, text, str(e.get("cwd") or ""), e.get("waitingFor", "input needed") != "input needed" or e.get("status") == "waiting" and "waitingFor" not in e)

    def show(self, s):
        window([self.exe(), "attach", s["ref"]], s["folder"])

    def stop(self, s):
        run([self.exe(), "stop", s["ref"]])

    def others(self):
        return [{"id": e.get("id") or "", "folder": e.get("cwd") or "", "state": "waiting" if e.get("status") == "waiting" else "open" if e.get("status") == "idle" else "working"}
                for e in self.entries() if e.get("state") == "working" or e.get("pid") and e.get("state") not in ("done", "failed", "stopped")]


CODER = Claude()
