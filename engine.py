"""The exchangeable brain: a private OpenCode server with Jarvis' own settings. The owner's OpenCode is not touched.

Only this PC reaches the server, on a free port and with a new password at every start.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import urlencode

from agent.badge import ENV

HERE = Path(__file__).resolve().parent
HOME = HERE / "opencode"
WORK = Path.home() / "Jarvis"  # where models work when no other folder is named. Outside of Jarvis' own protected files
# Reuse the freshly verified global CLI; Mark 3 still owns its isolated settings/state.
_GLOBAL_PROGRAM = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "npm/opencode.cmd"
PROGRAM = Path(os.environ["TINTIN_OPENCODE_PROGRAM"]) if os.environ.get("TINTIN_OPENCODE_PROGRAM") else _GLOBAL_PROGRAM
# Everything is asked, in every session. `guard.py` answers: harmless at once, the rest only after the owner's yes, in private mode nothing but the one program.
ASK = [{"action": "*", "resource": "*", "effect": "ask"},
       {"action": "execute", "resource": "*", "effect": "deny"},  # several steps in one program: every step must be seen alone
       {"action": "question", "resource": "*", "effect": "deny"}]  # a form in a hidden window: the model asks in its answer instead, that is spoken
ONCE = [{"action": "experimental.permission.save", "resource": "*", "effect": "deny"}]  # "always" in the command window counts once: a saved yes would go around the guard
CHECK = HERE / "first_check"  # lets a command run only with a pass from `allow`, because OpenCode itself never asks for `cd . > file`
# Without a SHELL variable, as from the desktop icon, OpenCode takes PowerShell, and the gate refuses that. Git's own bash, not the one of Windows.
BASH = next((b.as_posix() for up in Path(shutil.which("git") or "C:/Program Files/Git/cmd/git.exe").parents if (b := up / "bin/bash.exe").is_file() and "system32" not in str(b).lower()), "C:/Program Files/Git/bin/bash.exe")
SEARCH = "exa"  # without a choice OpenCode opens a form in the command window and waits for ever
# Without these the owner's private Claude rules and skills go to every maker, and a project folder could loosen the permissions.
CLOSED = {"OPENCODE_DISABLE_CLAUDE_CODE": "1", "OPENCODE_DISABLE_PROJECT_CONFIG": "1"}


class EngineError(Exception):
    pass


SKIPS_GATE = re.compile(r"POSIXLY_CORRECT|SHELLOPTS|BASHOPTS|PS4|SSH2?_CLIENT|BASH_FUNC_.*", re.I)  # the same list as in first_check/index.js
SECRET_NAME = re.compile(r"CLAUDE|OPENCODE|ANTHROPIC|OPENAI|.*(?:API_?KEY|TOKEN|SECRET|PASSWORD)", re.I)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def environment(home: Path, keys: dict[str, str] | None = None) -> dict[str, str]:
    """Own folders for settings, logins and history. Nothing of a surrounding Claude or OpenCode session gets in."""
    env = {k: v for k, v in os.environ.items() if not SECRET_NAME.match(k) and not SKIPS_GATE.fullmatch(k)}
    return {**env, **{f"XDG_{k.upper()}_HOME": str(home / k) for k in ("config", "data", "state", "cache")}, **(keys or {}), **CLOSED}


class Engine:
    badge: Callable[[str], str] = staticmethod(lambda session: "")  # which task a session works for, see tasks.py

    def __init__(self, home: Path = HOME, keys: dict[str, str] | None = None, settings: dict | None = None):
        self.home, self.password, self.port, self.process = home, secrets.token_urlsafe(24), 0, None
        self.cleaned: set[str] = set()  # sessions whose commands see no keys
        self.passes, self.probed = home / "passes", False
        self.hidden = {*(keys or {}).values(), self.password, str(self.passes)} - {"", "none"}
        self.env = {**environment(home, keys), "OPENCODE_SERVER_PASSWORD": self.password, "JARVIS_PASSES": str(self.passes)}
        self.settings = {"$schema": "https://opencode.ai/config.json", "shell": BASH, "share": "disabled", "autoupdate": False, "permissions": ASK, "policies": ONCE, "plugins": [CHECK.as_posix()], "websearch": {"provider": SEARCH}, "instructions": [(HERE / "talk/CLAUDE.md").as_posix()], **(settings or {})}
        WORK.mkdir(exist_ok=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, wait: float = 20) -> "Engine":
        for k in ("config/opencode", "data/opencode/log", "state", "cache", "passes"):
            (self.home / k).mkdir(parents=True, exist_ok=True)
        (self.home / "config/opencode/opencode.jsonc").write_text(json.dumps(self.settings, indent=1), "utf8")
        if not PROGRAM.exists():
            raise EngineError("OpenCode is not installed")
        for old in self.passes.iterdir():
            old.unlink()
        self.port, self.probed = free_port(), False
        with open(self.home / "server.log", "w", encoding="utf8") as log:
            self.process = subprocess.Popen([str(PROGRAM), "serve", "--hostname", "127.0.0.1", "--port", str(self.port)], cwd=self.home, env=self.env,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        end = time.monotonic() + wait
        while time.monotonic() < end and self.process.poll() is None:
            try:
                if self.models():  # empty for the first second or two, until all makers are loaded
                    return self
            except EngineError:
                pass
            time.sleep(0.15)
        self.stop()
        raise EngineError("OpenCode did not start, see server.log")

    def stop(self) -> None:
        import psutil
        if not self.process:
            return
        # A terminated process handle is conclusive; do not resolve a possibly
        # reused PID when the old local service has already exited.
        if self.process.poll() is not None:
            self.process = None
            return
        try:
            for p in [*psutil.Process(self.process.pid).children(recursive=True), self.process]:
                p.kill()
        except psutil.Error:
            pass
        self.process = None

    def __enter__(self) -> "Engine":
        return self.start()

    def __exit__(self, *_) -> None:
        self.stop()

    # --- requests -----------------------------------------------------------
    def _open(self, method: str, path: str, body: dict | None, timeout: float):
        r = urllib.request.Request(self.url + path, method=method, data=None if body is None else json.dumps(body).encode())
        r.add_header("Authorization", "Basic " + base64.b64encode(f"opencode:{self.password}".encode()).decode())
        r.add_header("Content-Type", "application/json")
        try:
            return urllib.request.urlopen(r, timeout=timeout)
        except urllib.error.HTTPError as e:
            raise EngineError(f"{e.code} {e.read()[:400].decode('utf8', 'replace')}") from None
        except OSError as e:
            raise EngineError(f"no connection: {e}") from None

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 15):
        with self._open(method, path, body, timeout) as r:
            text = r.read()
        answer = json.loads(text) if text.strip() else None
        return answer["data"] if isinstance(answer, dict) and "data" in answer else answer

    def events(self, timeout: float = 60) -> Iterator[dict]:
        """What happens in all sessions, as it happens. Ends with the server."""
        with self._open("GET", "/api/event", None, timeout) as r:
            for line in r:
                if line.startswith(b"data:"):
                    try:
                        yield json.loads(line[5:])
                    except ValueError:
                        continue

    # --- what Jarvis needs ----------------------------------------------------
    def models(self) -> list[dict]:
        return self.call("GET", "/api/model")

    def checked(self, folder: Path, wait: float = 10) -> None:
        """No conversation without the check. It is loaded for each folder on its own, a moment after the first request."""
        end, state = time.monotonic() + wait, None
        while time.monotonic() < end:
            found = self.call("GET", "/api/plugin?" + urlencode({"location[directory]": str(folder)})) or []
            state = next((p.get("state") for p in found if p.get("id") == "jarvis-first-check"), None)
            if (state or {}).get("status") == "active":
                return self.probe(folder)
            time.sleep(0.1)
        raise EngineError(f"the check of commands is not active, so no model may work: {state or 'not loaded'}")

    def probe(self, folder: Path) -> None:
        """A command without a pass has to stop at the gate. Tried for real once, because a gate that is not there would be silent."""
        if self.probed:
            return
        where = "?" + urlencode({"location[directory]": str(folder)})
        shell, end = self.call("POST", "/api/shell" + where, {"command": "exit 7", "cwd": str(folder), "timeout": 10_000}), time.monotonic() + 10
        while shell["status"] == "running" and time.monotonic() < end:
            time.sleep(0.05)
            shell = self.call("GET", f"/api/shell/{shell['id']}{where}")
        if shell.get("exit") != 126:
            raise EngineError(f"a command could start without the lock, so no model may work: {shell['status']} {shell.get('exit')}")
        self.probed = True

    def session(self, model: str, folder: Path, rules: list[dict] = ASK) -> str:
        self.checked(folder)
        provider, _, name = model.partition("/")
        s = self.call("POST", "/api/session", {"model": {"providerID": provider, "id": name}, "location": {"directory": str(folder)}, "permissions": rules})["id"]  # on top of the rules of its agent, and helpers inherit them
        self.clean(s)
        return s

    def without_keys(self) -> dict[str, str]:
        return {k: "" if SECRET_NAME.match(k) or v in self.hidden else v for k, v in self.env.items()}

    def clean(self, session: str) -> None:
        """Commands of the model see no key and no password of this server, only empty values. Counts for commands that are sent after this call.
        Git takes no orders from a folder that only looks like a git folder."""
        self.call("PUT", f"/api/session/{session}/environment", {"variables": {**self.without_keys(), ENV: self.badge(session), "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "safe.bareRepository", "GIT_CONFIG_VALUE_0": "explicit",
                                                                             "GIT_CONFIG_KEY_1": "core.fsmonitor", "GIT_CONFIG_VALUE_1": "false", "GIT_PAGER": "cat"}})
        self.cleaned.add(session)

    def say(self, session: str, text: str, steer: bool = False, files: list[dict] = ()) -> None:
        """steer: the model gets it in the middle of its task, before its next step."""
        self.clean(session)  # the command window has sent its own environment in the meantime
        self.call("POST", f"/api/session/{session}/prompt", {"text": text, **({"delivery": "steer"} if steer else {}), **({"files": files} if files else {})})

    def allow(self, command: str) -> Path:
        """The lock has agreed: this line may start once."""
        name = hashlib.sha256(command.encode("utf8")).hexdigest() + "-" + secrets.token_hex(6)
        (self.passes / name).touch()
        return self.passes / name

    def interrupt(self, session: str) -> None:
        self.call("POST", f"/api/session/{session}/interrupt")

    def end_commands(self, folder: Path) -> None:
        """Commands that still run, also in the background."""
        where = "?" + urlencode({"location[directory]": str(folder)})
        for s in self.call("GET", "/api/shell" + where) or []:
            self.call("DELETE", f"/api/shell/{s['id']}" + where)

    def close_form(self, session: str, form: str) -> None:
        self.call("DELETE", f"/api/session/{session}/form/{form}")

    def decide(self, session: str, request: str, yes: bool, why: str = "") -> None:
        """Always for this one time only: a saved permission would go around the guard."""
        self.call("POST", f"/api/session/{session}/permission/{request}/reply", {"decision": "once" if yes else "reject", **({"message": why} if why else {})})
