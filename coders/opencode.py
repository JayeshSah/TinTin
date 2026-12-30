"""The owner's own OpenCode (version 2): a session in its background service. Its questions stay open until the owner answers them in the window of the session."""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from coders import Coder, CoderError, State, on_path, run, until, window, windows_of

# OpenCode allows everything without a rule, also what plugins and servers add. These rules count for this one session and its helpers, nothing of the owner's settings is changed.
# The last rule that fits counts.
ASK = [{"action": a, "resource": r, "effect": e} for a, r, e in (
    ("*", "*", "ask"), *((x, "*", "allow") for x in ("read", "glob", "grep", "skill", "websearch")), ("read", "*.env", "ask"), ("read", "*.env.*", "ask"), ("read", "*.env.example", "allow"),
    ("question", "*", "deny"))]  # no form in a window that nobody sees: it asks in its text instead, and `more` answers
ID = re.compile(r"ses_\w+")


def with_denials(theirs: list[dict]) -> list[dict]:
    """Rules of a session come after those of the owner and its agent, so an "allow" or "ask" here would loosen an "ask" or "deny" there. Each "ask" and everything from their first "deny" on is said again, their exceptions as "ask"."""
    first = next((i for i, r in enumerate(theirs) if r.get("effect") == "deny"), len(theirs))
    return [*ASK, *({"action": r["action"], "resource": r["resource"], "effect": "deny" if r["effect"] == "deny" else "ask"} for i, r in enumerate(theirs) if i >= first or r.get("effect") == "ask")]


class OpenCode(Coder):
    key, title, words = "opencode", "OpenCode", ("open code",)
    may = "it asks before it changes files or runs commands, except for what your own settings always allow"

    def program(self):
        if p := on_path("opencode.exe"):
            return p
        shim = on_path("opencode.cmd")  # npm: the real program is beside it
        p = shim and shim.parent / "node_modules/@opencode/cli/bin/opencode.exe"
        return p if p and p.is_file() else None

    def api(self, method: str, path: str, body: dict | None = None):
        out = run([self.exe(), "api", method, path, *(["--data", json.dumps(body)] if body is not None else [])])
        try:
            answer = json.loads(out) if out else {}
        except ValueError:
            raise CoderError(f"OpenCode answered something unknown: {out[:200]}") from None
        if not isinstance(answer, dict) or "data" not in answer and (answer.get("error") or answer.get("_tag") or answer.get("name")):
            raise CoderError(f"OpenCode refused: {str(answer)[:300]}")
        return answer.get("data")

    def path(self, s: dict, rest: str = "") -> str:
        if not ID.fullmatch(str(s.get("ref"))):
            raise CoderError("OpenCode gave no session.")
        return f"/api/session/{s['ref']}{rest}"

    def agent(self, folder: str) -> dict:
        """The one that works, with all rules that count for it in this folder. Named on the start, so that the rules are really those of this one."""
        def ask():
            try:
                found = self.api("GET", "/api/agent?" + urlencode({"location[directory]": folder})) or []
            except CoderError:  # it loads a new folder for a moment
                return None
            good = [a for a in found if a.get("mode") != "subagent" and not a.get("hidden") and isinstance(a.get("permissions"), list)]
            return next((a for a in good if a["id"] == "build"), good[0] if good else None)
        if not (a := until(ask, 10)):
            raise CoderError("OpenCode does not tell its rules for this folder, so nothing was started. The owner can open OpenCode there once and try again.")
        return a

    def start(self, folder, task, name, log):
        agent = self.agent(folder)
        s = {"ref": (self.api("POST", "/api/session", {"location": {"directory": folder}, "title": name, "agent": agent["id"], "permissions": with_denials(agent["permissions"])}) or {}).get("id")}
        self.api("POST", self.path(s, "/prompt"), {"text": task})
        return s

    def running(self, s: dict) -> bool:
        return s["ref"] in (self.api("GET", "/api/session/active") or {})

    def more(self, s, text):
        self.api("POST", self.path(s, "/prompt"), {"text": text, **({"delivery": "steer"} if self.running(s) else {})})
        return {"ref": s["ref"]}

    def state(self, s):
        info = self.api("GET", self.path(s)) or {}
        folder = str((info.get("location") or {}).get("directory") or "")
        text = ""
        for m in self.api("GET", self.path(s, "/message?type=assistant&order=desc&limit=1")) or [] if s.get("own") else []:
            text = "\n".join(str(c.get("text") or "") for c in m.get("content") or [] if c.get("type") == "text")
        asked = self.api("GET", self.path(s, "/permission")) or []
        if asked:
            what = "; ".join(f"{q.get('action')} {', '.join(str(r) for r in q.get('resources') or [])}"[:200] for q in asked[:3])
            return State("waiting", f"a permission: {what}", text, folder)
        if self.api("GET", self.path(s, "/form")):
            return State("waiting", "an answer in an open form", text, folder)
        if self.running(s):
            return State("working", "", text, folder)
        return State({"succeeded": "done", "failed": "failed", "interrupted": "stopped"}.get(info.get("outcome"), "working"), "", text, folder)

    def show(self, s):
        self.path(s)
        window([self.exe(), "--session", s["ref"]], s["folder"])

    def stop(self, s):
        self.api("POST", self.path(s, "/interrupt"))

    def others(self):
        found = windows_of("opencode.exe")
        if "http" in run([self.exe(), "service", "status"]):  # do not start the service only to ask
            for ref in list(self.api("GET", "/api/session/active") or {})[:10]:
                where = ((self.api("GET", self.path({"ref": ref})) or {}).get("location") or {}).get("directory")
                found.append({"id": ref, "folder": where or "", "state": "working"})
        return found


CODER = OpenCode()
