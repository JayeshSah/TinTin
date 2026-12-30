"""One owner-controlled native Codex terminal; no TinTin capture or model turn."""
from __future__ import annotations

import hashlib
import subprocess
import sys
import threading
import time
from pathlib import Path

from coders import environment
from coders.codex import Codex
import listener
import private

HERE = Path(__file__).resolve().parent
WORK = HERE / "native-voice-workspace"
GUIDANCE_SHA256 = "79d2f71acc0a4877c642e6c8e007b402047e517b88a56ca95df93aafcfe55b70"
READY = "Native Codex: Start opens terminal. Use /voice or F8 yourself."
ACTIVE = "Native Codex terminal open. Voice controls are in that terminal."
CLOSE = "In Codex, use /voice stop then /quit before changing or ending TinTin."


def command(exe: str, folder: Path) -> list[str]:
    # Interactive CLI, no positional prompt, no resume and no exec writer.
    return [exe, "-C", str(folder), "-s", "read-only", "-a", "never",
            "--disable", "hooks", "--disable", "plugins", "--disable", "apps"]


def workspace() -> Path:
    folder = WORK.resolve(strict=True)
    guide = folder / "AGENTS.md"
    if (folder.parent != HERE.resolve() or not folder.is_dir() or guide.resolve(strict=True).parent != folder
            or hashlib.sha256(guide.read_bytes()).hexdigest() != GUIDANCE_SHA256):
        raise OSError("Native voice identity unavailable")
    return folder


def reveal(pid: int) -> bool:
    # Existing owned console-focus helper, only on explicit owner click.
    try:
        return subprocess.run([sys.executable, str(HERE / "listener.py"), "--show", str(pid)],
                              creationflags=subprocess.CREATE_NO_WINDOW, timeout=1.5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class NativeVoice:
    native_voice_route = True

    def __init__(self, program):
        self.program = program
        self.lock = threading.RLock()
        self.child = None
        self._shown = READY
        self.retiring = False
        self.ready_reason = self.preflight()

    def preflight(self) -> str:
        try:
            workspace()
            Codex().exe()
            return READY
        except Exception:
            return "Native Codex CLI or scoped identity unavailable; no terminal started."

    def running(self) -> bool:
        with self.lock:
            return self.child is not None and self.child.poll() is None

    def status(self) -> dict:
        if self.running():
            return {"available": True, "reason": CLOSE if self.retiring else self._shown}
        return {"available": False, "reason": self._shown}

    def render(self, text: str) -> None:
        # Terminal running is not proof of voice or mic state.
        self._shown = text
        self.program.show("muted", text, native_voice=True,
                          call_active=self.running(), mic_on=False, mute_supported=False)

    def show_window(self) -> bool:
        with self.lock:
            if not self.running():
                return False
            return reveal(self.child.pid)

    def start(self) -> bool:
        with self.lock:
            if self.running():
                self.show_window()
                return True
            if self.retiring or not self.program.same() or self.program.mode is not self:
                return False
            if private.load() is not None:
                self.render("Native Codex is unavailable in private mode.")
                return False
            old = getattr(self.program, "call", None)
            if listener.calls() or (old and getattr(old, "opening", False)):
                self.render("End the other Claude call first.")
                return False
            try:
                folder = workspace()
                args = command(Codex().exe(), folder)
                startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=1)
                self.child = subprocess.Popen(args, cwd=folder, env=environment(), startupinfo=startup,
                                              creationflags=subprocess.CREATE_NEW_CONSOLE)
            except Exception:
                self.child = None
                self.render("Native Codex could not open. Check installed CLI and scoped workspace.")
                return False
            if not self.running():
                self.child = None
                self.render("Native Codex exited before the terminal was ready.")
                return False
            self.render(ACTIVE)
            return True

    def click(self, event: str) -> None:
        if event == "start":
            self.start()
        elif event in ("show", "tap"):
            self.show_window()
        elif event in ("mute", "unmute", "stop", "hangup", "quit"):
            if self.running():
                message = ("Mute or unmute in Codex using /voice mute." if event in ("mute", "unmute")
                           else CLOSE)
                self.render(message)
                self.show_window()
            else:
                self.render(self.preflight())

    def tick(self) -> None:
        with self.lock:
            if self.child is not None and self.child.poll() is not None:
                self.child = None
                self.render(self.preflight())

    def retire(self) -> None:
        # Do not terminate an interactive terminal, send keystrokes or guess that its mic stopped.
        with self.lock:
            self.retiring = True
            if self.running():
                self.render(CLOSE)
        while self.running():
            time.sleep(.15)
        self.tick()


def run_call(program, choice: dict) -> None:
    """Program.run's separate native TUI lifecycle. No Ears, Voice or exec transport."""
    mode = NativeVoice(program)
    program.loaded.clear()
    program.mode, program.gave_way = mode, False
    program.hub.show_window = mode.show_window
    program.hub.codex_window_status = mode.status
    mode.render(mode.ready_reason)
    try:
        while program.same():
            mode.tick()
            program.hub.changed.wait(.15)
    finally:
        # Keep Program and its singleton mutex alive until the exact owned CLI exits.
        # This also fences provider switches after an unsuccessful native-stop request.
        mode.retire()
        program.hub.show_window = lambda: False
        program.hub.codex_window_status = lambda: {"available": False, "reason": "Native Codex terminal is closed."}
        program.mode = None
