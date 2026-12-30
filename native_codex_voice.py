"""TinTin Mark 3 call tile adapter for a single owned Codex console."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import listener
import private
import settings

HERE = Path(__file__).resolve().parent
TRACE = HERE / "log.txt"  # same app log as the owner's clicks


def trace(text):
    # Worker state trace for diagnosing a call that opens but has no microphone.
    import datetime
    try:
        with TRACE.open("a", encoding="utf-8") as out:
            out.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " native-codex: " + text + "\n")
    except OSError:
        pass
MUTE_S = 4  # so long Codex may take to confirm that the microphone is off
READY = "Start call opens a fresh read-only Codex terminal and starts voice."
FAILURES = {
    "another_microphone_session": "Another app is using the microphone. End that call first.",
    "busy": "A native Codex call is already open.",
    "unsupported_cli": "This Codex version needs a new voice readiness check.",
    "unverified_workspace": "Check the Codex installation and selected project.",
    "not_ready": "Codex did not reach a verified empty prompt. Check sign-in and project trust.",
    "no_owned_cli": "Codex could not open the selected project.",
    "unconfirmed": "Codex voice did not connect. No second F8 was sent.",
    "failed": "Codex voice could not start. Check the project and default audio device.",
}


class NativeCall:
    native_voice_route = True

    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.process = None
        self.closing = False
        self.retired = False
        self.muting = False  # hang up asked for a mute, not confirmed yet
        self.kept = False  # muted instead of ended: Codex stays open, the tile is closed
        self.terminal = None
        self.phase = "ready"
        self.reason = READY

    def render(self, phase, message):
        self.phase, self.reason = phase, message
        if self.retired or self.app.mode is not self:
            return
        live = phase in ("opening", "active", "muted", "ending") and not self.kept
        self.app.show(
            "call" if live else "muted",
            message,
            native_voice=phase,
            call_active=live,
            mic_on=phase == "active",
            mute_supported=False,
        )
        self.app.hub.status = message

    def status(self):
        return {
            "available": self.terminal is not None and not self.closing,
            "reason": self.reason,
        }

    def show_window(self):
        with self.lock:
            if (
                not self.terminal
                or self.closing
                or not self.process
                or self.process.poll() is not None
            ):
                return False
            try:
                if not self.terminal.is_running():
                    return False
                return (
                    subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            str(HERE / "listener.py"),
                            "--show",
                            str(self.terminal.pid),
                        ],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=1.5,
                    ).returncode
                    == 0
                )
            except (OSError, subprocess.TimeoutExpired):
                return False

    def click(self, event):
        if event == "hangup" and self.mute():
            return
        if event in ("hangup", "stop", "quit"):
            self.stop()
            return
        if event in ("show", "tap"):
            self.show_window()
            return
        if event != "start":
            return
        with self.lock:
            if self.kept:  # only the owner unmutes, in the terminal itself
                self.kept = False
                self.render("muted", "Codex is muted. Type /voice unmute in its terminal.")
                self.show_window()
                return
            if (
                self.retired
                or self.process is not None
                or not self.app.same()
                or self.app.mode is not self
            ):
                return
            if (
                settings.load()["harness"] != "codex_voice"
                or os.getenv("TINTIN_MARK3_AUDIO_TEST") != "1"
            ):
                return
            if private.load() is not None:
                self.render("blocked", "Turn off private mode before a Codex call.")
                return
            if listener.calls() or getattr(
                getattr(self.app, "call", None), "opening", False
            ):
                self.render("blocked", "End the Claude call first.")
                return
            try:
                from native_f8_worker import selected_project

                selected_project()
            except Exception:
                self.render("blocked", "Select a local Git project in Models.")
                return
            self.closing = False
            self.terminal = None
            try:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-u",
                        str(HERE / "native_f8_worker.py"),
                        "--host",
                    ],
                    cwd=HERE,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            except OSError:
                self.render("blocked", FAILURES["failed"])
                return
            self.process = proc
            trace("worker started pid=%s" % proc.pid)
            threading.Thread(target=self.drain_errors, args=(proc,), daemon=True).start()
            self.render("opening", "Connecting to Codex…")
            threading.Thread(target=self.monitor, args=(proc,), daemon=True).start()
            try:
                proc.stdin.write(b"start\n")
                proc.stdin.flush()
            except OSError:
                self.stop()

    def drain_errors(self, proc):
        for line in proc.stderr:
            trace("worker stderr: " + line.decode("utf-8", "replace").rstrip())

    def monitor(self, proc):
        reason = None
        confirmed = False
        try:
            for line in proc.stdout:
                event = json.loads(line)
                state = event["state"]
                trace("worker state: " + json.dumps(event, ensure_ascii=False))
                with self.lock:
                    if self.process is not proc:
                        return
                    if state == "closed":
                        confirmed = all(
                            event.get(key) is True
                            for key in ("capture_stopped", "cli_exited", "host_exited")
                        )
                    if self.closing or self.retired:
                        continue
                    if state in FAILURES:
                        reason = FAILURES[state]
                    if state == "mute_refused" and self.muting:
                        self.stop()
                        continue
                    if state == "f8_sent":
                        import psutil

                        try:
                            p = psutil.Process(event["pid"])
                            if p.name().lower() == "codex.exe" and any(
                                a.pid == proc.pid for a in p.parents()
                            ):
                                self.terminal = p
                        except psutil.Error:
                            pass
                    if state == "microphone_active":
                        self.render(
                            "active",
                            "Codex voice connected. Use the terminal for native mute.",
                        )
                    if state == "status" and self.phase in ("active", "muted"):
                        muted = "muted" in event.get("markers", []) or not event.get(
                            "capture_in_job"
                        )
                        # A closed microphone alone is no mute: the worker then ends the call.
                        self.kept = muted and (
                            self.kept or self.muting and "muted" in event.get("markers", [])
                        )
                        self.muting = self.muting and not self.kept
                        self.render(
                            "muted" if muted else "active",
                            "Codex microphone paused."
                            if muted
                            else "Codex voice connected.",
                        )
        except (OSError, KeyError, ValueError, TypeError):
            reason = FAILURES["failed"]
        finally:
            self.finish(proc, reason, confirmed)

    def finish(self, proc, reason, confirmed):
        try:
            if not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        try:
            rc = proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait()
        proc.stdout.close()
        with self.lock:
            if self.process is not proc:
                return
            if not confirmed and self.terminal is not None:
                reason = "Voice shutdown unconfirmed. Check Codex."
            elif rc and not self.closing:
                reason = reason or FAILURES["failed"]
            self.terminal = None
            self.process = None
            self.closing = self.muting = self.kept = False
            self.render("blocked" if reason else "ready", reason or READY)

    def mute(self):
        """Hang up mutes a connected call first. False: the caller ends the call."""
        with self.lock:
            proc = self.process
            if not proc or self.closing or self.muting or self.phase != "active":
                return False
            try:
                proc.stdin.write(b"mute\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                return False
            self.muting = True
            timer = threading.Timer(MUTE_S, self.mute_timeout, (proc,))
            timer.daemon = True
            timer.start()
            return True

    def mute_timeout(self, proc):
        with self.lock:
            if self.process is proc and self.muting:
                self.stop()

    def stop(self):
        with self.lock:
            proc = self.process
            if not proc or self.closing:
                return
            self.closing = True
            self.muting = self.kept = False
            self.render("ending", "Ending Codex call…")
            try:
                proc.stdin.close()
            except OSError:
                pass
            threading.Thread(
                target=self.stop_timeout, args=(proc,), daemon=True
            ).start()

    @staticmethod
    def stop_timeout(proc):
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            if proc.poll() is None:
                proc.kill()

    def retire(self):
        with self.lock:
            self.retired = True
            self.stop()
            proc = self.process
        if proc:
            self.stop_timeout(proc)


def run_call(app, choice):
    app.loaded.clear()
    call = NativeCall(app)
    app.mode = call
    app.gave_way = False
    app.hub.show_window = call.show_window
    app.hub.codex_window_status = call.status
    call.render("ready", READY)
    try:
        while app.same():
            if call.process and private.load() is not None:
                call.stop()
            app.hub.changed.wait(0.25)
    finally:
        call.retire()
        app.hub.show_window = lambda: False
        app.hub.codex_window_status = lambda: {
            "available": False,
            "reason": "Codex voice is closed.",
        }
        app.mode = None
