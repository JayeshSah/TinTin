"""TinTin: opens an explicitly owner-started Claude Code voice call and shows a dot with what Claude is doing.

The waiting sound is only compared with the name, never stored or sent. Claude Code does the work; owner-clicked calls open the actual console visibly.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterable

HERE = Path(__file__).resolve().parent
CLAUDE = Path(shutil.which("claude") or Path.home() / ".local/bin/claude.exe")
CALL, MUTE, ESC = "/voice call", "/voice mute", "\x1b"
FRAME, RATE = 1280, 16000  # 80 ms
WAKE_AT, PAUSE_S = 0.5, 5.0
START_S = 45  # a call that has not started by then needs the owner
MUTE_S = 4  # so long Claude Code may take to confirm that the microphone is off
SEARCH_S = 5  # looking through all programs takes 0.14 s, so not every second
EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "Notification", "Stop", "StopFailure", "SessionEnd")
ENDED = re.compile(r"^[ ●⎿]*(Call ended\b.*?) *$", re.M)  # Claude Code draws a dot in front of its own lines
MUTED = re.compile(r"^[ ●⎿]*Muted the microphone\. *$", re.M)  # the answer of Claude Code to /voice mute (2.1.358)
AT_LIMIT = re.compile(r"Call ended\. Usage limit reached(\. Resets [\w :,()/]{1,40})?\.?")
PRIVATE = re.compile(r"\S*@\S+|\w+://\S+|\b[A-Za-z]:[\\/].*|\\.*|(?<!\w)~?/.*|(?=[\w-]*\d)[\w-]{16,}")  # not for the log
WAITS = {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"}
TOOLS = {"Read": "Reading {}", "Edit": "Changing {}", "Write": "Writing {}", "Glob": "Looking for files", "Grep": "Searching in files", "WebSearch": "Searching the web",
         "WebFetch": "Reading a web page", "Agent": "A helper is working", "Skill": "Preparing", "ToolSearch": "Preparing"}


def log(text: str) -> None:
    with open(HERE / "log.txt", "a", encoding="utf8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")


def calls() -> list:
    """During a call Claude Code runs a helper program that holds the microphone."""
    import psutil
    found = []
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == "claude.exe" and "--voice-call-helper" in p.cmdline():
                found.append(p)
        except psutil.Error:
            pass
    return found


def describe(tool: str, data: dict) -> str:
    """One short line for the dot. Commands show their description, never their text."""
    if said := str(data.get("description") or "").strip():
        return said[:120]
    name = Path(str(data.get("file_path") or "a file")).name
    if tool in TOOLS:
        return TOOLS[tool].format(name)
    return "Working in the browser" if "chrome" in tool else "Working on it"


class Waiting(Exception):
    """The Claude window shows a question instead of its input line."""


class Window:
    """The one Claude Code window that this program opened. Reused for later calls, without duplicate consoles."""

    def __init__(self, settings: Path):
        self.settings, self.host = settings, None

    def pid(self) -> int | None:
        import psutil
        if not self.host or self.host.poll() is not None:
            return None
        try:
            return next((c.pid for c in psutil.Process(self.host.pid).children() if c.name().lower() == "claude.exe"), None)
        except psutil.Error:
            return None

    def open(self, *, visible: bool = False) -> None:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CLAUDE")}
        # Explicit owner click can show the new console; background wake keeps its old minimized behavior.
        info = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=1 if visible else 7)
        self.host = subprocess.Popen(["conhost.exe", str(CLAUDE), "--settings", str(self.settings), CALL], cwd=HERE / "talk", env=env, startupinfo=info,
                                     creationflags=subprocess.CREATE_NEW_CONSOLE)

    def ask(self, what: str, text: str = "") -> bool:
        pid = self.pid()
        if pid is None:
            return False
        args = [sys.executable, str(HERE / "listener.py"), what, str(pid), text]
        if what == "--show" or text == MUTE:  # a stuck console may not hold up the end of a call
            try:
                return subprocess.run(args, creationflags=subprocess.CREATE_NO_WINDOW, timeout=1.5 if what == "--show" else 5).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False
        return subprocess.run(args, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0

    def read(self) -> str:
        """What the window shows now."""
        pid = self.pid()
        return "" if pid is None else subprocess.run([sys.executable, str(HERE / "listener.py"), "--read", str(pid)], capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("utf8", "replace")

    def call(self, *, visible: bool = False) -> None:
        if self.pid() is None:
            self.open(visible=visible)
        else:
            accepted = self.ask("--type", CALL)
            if visible:
                self.ask("--show")  # actual owned console, once; also reveals a blocked input line
            if not accepted:
                raise Waiting()


class TinTinCall:
    """Knows whether a call is open and what Claude is doing, and tells the dot."""

    def __init__(self, window: Window, show: Callable[..., None], find: Callable[[], list] = calls, clock: Callable[[], float] = time.monotonic):
        self.window, self.show, self.find, self.clock = window, show, find, clock
        self.helper, self.opening, self.lock = None, 0.0, threading.RLock()
        self.asks, self.stalled, self.searched = False, False, -SEARCH_S
        self.muted = None  # the call that was muted instead of ended
        self.at_limit: Callable[[str], None] | None = None
        self.ends: list[str] = []

    def need(self, text: str) -> None:
        """Only the dot tells it: the window would take the focus, so it waits for the click."""
        self.asks = True
        self.show("need", text)

    def rest(self) -> None:
        """Nothing to do. An open question stays on the dot, whatever happens to the call."""
        if self.asks and self.window.pid():
            return self.need("I need your answer. Click here.")
        self.asks = False
        self.show("idle" if not self.helper else "muted" if self.helper is self.muted else "call")

    def start(self, *, visible: bool = False) -> None:
        with self.lock:
            if self.opening:
                return
            if self.helper or (found := self.find()):
                if not self.helper:
                    self.helper = found[0]  # a call in another window
                    self.rest()
                elif visible and self.helper is self.muted:  # only the owner unmutes, in the window itself
                    self.muted = None
                    self.window.ask("--show")
                    self.rest()
                    self.show("say", "Claude is muted. Type /voice unmute in its window")
                return
            if self.asks and self.window.pid():  # typing now would answer the open question
                self.need("Claude waits for an answer first. Click here.")
                return
            self.opening, self.stalled = self.clock(), False
            self.show("thinking", "Opening the call")
            try:
                self.window.call(visible=True) if visible else self.window.call()
            except Waiting:
                self.opening = 0.0
                log("call not started: the window waits for an answer")
                self.need("Claude waits for an answer first. Click here.")
            except OSError as e:
                self.opening = 0.0
                log(f"call failed: {e}")
                self.show("error", "I could not open the call")

    def why(self) -> None:
        """A call that ends at the limit of Claude writes it into its window and reports it nowhere. Old lines stay there, so only a new last one counts."""
        old, self.ends = self.ends, ENDED.findall(self.window.read())
        if self.ends != old and self.ends:
            if AT_LIMIT.fullmatch(self.ends[-1]):
                self.at_limit(self.ends[-1])
            if re.match(r"Call ended(\.| unexpectedly\.| after a long silence\.| because the conversation got too long\.)", self.ends[-1]):  # other rows can be spoken text
                log("call end reason: " + PRIVATE.sub("...", self.ends[-1])[:120])

    def look(self) -> None:
        """Once a second. Finds every call, also one that starts late or in another window: an open microphone must be visible."""
        with self.lock:
            search = not self.helper and (self.opening or self.clock() - self.searched >= SEARCH_S)
            if search:
                self.searched = self.clock()
            if self.helper and not self.helper.is_running():
                self.helper = None
                log("call ended")
                self.rest()
                if self.at_limit:
                    threading.Thread(target=self.why, daemon=True).start()
            elif search and (found := self.find()):
                self.helper, self.opening, self.stalled = found[0], 0.0, False
                log("call started")
                self.rest()
            elif self.opening and self.clock() - self.opening > START_S:
                self.opening = 0.0
                self.stalled = True  # no question is known: the next click shows the window, the name tries again
                self.show("need", "The call did not start. Click here to see why.")

    def aside(self) -> bool:
        """Once a second while another model is the brain. Ends a call of the own window, also one that was just opening. True: a call runs in another window."""
        import psutil
        with self.lock:
            if self.helper and not self.helper.is_running():
                self.helper = None
            if self.opening and self.clock() - self.opening > START_S:
                self.opening = 0.0
            if self.opening or self.clock() - self.searched >= SEARCH_S:
                self.searched, self.helper = self.clock(), None
                for p in self.find():
                    try:
                        if p.ppid() == self.window.pid():
                            p.terminate()
                            self.opening = 0.0
                            log("call ended: another model is in use")
                        else:
                            self.helper = p
                    except psutil.Error:
                        pass
            return self.helper is not None

    def event(self, m: dict) -> None:
        """What Claude Code reports about itself."""
        kind, tool = m.get("hook_event_name"), str(m.get("tool_name") or "")
        with self.lock:
            if kind == "UserPromptSubmit" and m.get("prompt") != MUTE:
                self.muted = None  # somebody talks to Claude again: rather show a call too much than hide an open microphone
            if kind == "PermissionRequest" or kind == "PreToolUse" and tool in ("AskUserQuestion", "ExitPlanMode") or kind == "Notification" and m.get("notification_type") in WAITS:
                self.need("I need your answer. Click here.")
            elif kind == "PreToolUse":
                self.asks = False
                self.show("working", describe(tool, m.get("tool_input") or {}))
            elif kind in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure") and not self.opening:
                self.asks = False
                self.show("thinking", "Thinking")
            elif kind in ("Stop", "StopFailure", "SessionEnd") or self.asks and m.get("notification_type") == "idle_prompt":  # a cancelled question reports only the last one
                self.asks = False
                self.rest()

    def mute(self) -> bool:
        """Mutes the call of the own window instead of ending it. False: nothing was typed or the mute is not confirmed, so the caller ends the call."""
        import psutil
        helper = self.helper
        if not helper or self.opening or self.asks:  # typing now could answer the open question
            return False
        try:
            if helper.ppid() != self.window.pid():
                return False
            before = self.window.read()
            if not before.strip() or not self.window.ask("--type", MUTE):
                return False
            end = self.clock() + MUTE_S
            while self.clock() < end:
                if len(MUTED.findall(self.window.read())) > len(MUTED.findall(before)):  # an old line does not count
                    self.muted = helper
                    log("call muted")
                    self.rest()
                    return True
                time.sleep(0.2)
        except (psutil.Error, OSError, subprocess.SubprocessError):
            pass
        return False

    def quit(self) -> None:
        """Without the dot nobody would see the open microphone, so the call of the own window ends too. Also when another model takes over."""
        import psutil
        helper = self.helper  # aside() may clear self.helper on another thread
        try:
            if helper and helper.ppid() == self.window.pid():
                helper.terminate()
        except psutil.Error:
            pass
        self.window.ask("--show")  # never leave a hidden window behind

    def click(self, event: str) -> None:
        """Clicks on the dot. Runs in its own thread, so that the dot never waits."""
        if event == "stop":
            self.window.ask("--type", ESC)
        elif event == "tap" and self.stalled and self.window.ask("--show"):
            self.stalled = False
        elif event == "start":  # never "tap": a click on a message may not open the microphone
            self.start(visible=True)
        elif event in ("tap", "show") and not self.window.ask("--show"):
            self.show("say", "This call runs in another window" if self.helper else "No Claude window is open")


def server(tell: Callable[[dict], None], context: Callable[[dict], str] = lambda m: "") -> tuple[ThreadingHTTPServer, str]:
    """Claude Code reports its steps here. Only this PC can reach it, and only with the random word in the address. `context`: what Claude should know with this report."""
    word = "/" + secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            small = size < 20_000_000
            body = self.rfile.read(size) if small else b""  # read before a refusal too, else Windows breaks the connection off
            good = small and secrets.compare_digest(self.path.encode(), word.encode())
            m, more = None, ""
            try:
                m = json.loads(body) if good else None
                more = context(m) if isinstance(m, dict) else ""
            except Exception as e:
                log(f"report not read: {type(e).__name__}: {e}")
            answer = json.dumps({"hookSpecificOutput": {"hookEventName": m["hook_event_name"], "additionalContext": more}} if more else {}).encode()
            self.send_response(200 if good else 404)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
            try:
                if isinstance(m, dict):
                    tell(m)
            except Exception as e:  # the dot is a nicety, Claude works without it
                log(f"event failed: {type(e).__name__}: {e}")

        def log_message(self, *_):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # a free port, so it never collides with Mark2
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}{word}"


def settings_for(url: str) -> Path:
    """Only for the window that this program opens. The owner's own Claude settings are not touched."""
    hook = [{"hooks": [{"type": "http", "url": url, "timeout": 3}]}]
    path = HERE / "window-settings.json"
    path.write_text(json.dumps({"hooks": {e: hook for e in EVENTS}}, indent=1), "utf8")
    return path


def listen(frames: Iterable, score: Callable, start: Callable[[], None]) -> None:
    now, quiet_until = 0.0, 0.0
    for frame in frames:
        now += FRAME / RATE
        if score(frame) >= WAKE_AT and now >= quiet_until:
            quiet_until = now + PAUSE_S
            start()


# --- the real parts -------------------------------------------------------
def microphone(alive: Callable[[], bool], lost: Callable[[], None]) -> Iterable:
    """Opens the microphone again when it was unplugged or changed. Ends with the dot: nobody may listen without showing it."""
    import queue
    import sounddevice as sd
    while alive():
        q: queue.Queue = queue.Queue()
        try:
            with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, callback=lambda data, *_: q.put(data[:, 0].copy())):
                while alive():
                    yield q.get(timeout=3)
        except (sd.PortAudioError, queue.Empty) as e:
            log(f"microphone not available: {type(e).__name__}: {e}")
            lost()
            time.sleep(5)
            sd._terminate()
            sd._initialize()  # find new devices


WAKE_MODEL = HERE / "wake" / "hey_tintin.onnx"


def wake_available() -> bool:
    # Never substitute the bundled Hey Jarvis classifier for TinTin.
    return WAKE_MODEL.is_file()


def detector() -> Callable:
    if not wake_available():
        raise RuntimeError("Hey TinTin wake model unavailable; use manual call")
    from openwakeword.model import Model
    m = Model(wakeword_models=[str(WAKE_MODEL)], inference_framework="onnx")
    return lambda frame: float(m.predict(frame).get(WAKE_MODEL.stem, 0.0))


def attach(pid: int) -> ctypes.WinDLL | None:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FreeConsole()
    return k if k.AttachConsole(pid) else None


def show_window(pid: int) -> bool:
    """Takes the focus. Only after a click of the owner: otherwise an Enter meant for another program could answer a question."""
    if not (k := attach(pid)):
        return False
    k.GetConsoleWindow.restype = wintypes.HWND
    u, h = ctypes.WinDLL("user32"), k.GetConsoleWindow()
    u.ShowWindow(wintypes.HWND(h), 6)  # a window that lies behind others comes to the front only from the minimised state
    u.ShowWindow(wintypes.HWND(h), 9)
    return bool(u.IsWindowVisible(wintypes.HWND(h)))


def screen(k: ctypes.WinDLL) -> str:
    """What the attached console shows right now."""
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes._COORD), ("cursor", wintypes._COORD), ("attributes", wintypes.WORD), ("window", wintypes.SMALL_RECT), ("largest", wintypes._COORD)]
    k.CreateFileW.restype = wintypes.HANDLE
    h, i = wintypes.HANDLE(k.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)), Info()
    k.GetConsoleScreenBufferInfo(h, ctypes.byref(i))
    wide, rows, n = i.size.X, [], wintypes.DWORD()
    for y in range(i.window.Top, i.window.Bottom + 1):
        b = ctypes.create_unicode_buffer(wide + 1)
        k.ReadConsoleOutputCharacterW(h, b, wide, wintypes._COORD(0, y), ctypes.byref(n))
        rows.append(b.value.rstrip())
    k.CloseHandle(h)
    return "\n".join(rows)


def input_is(shown: str, text: str) -> bool:
    """Holds the input line of Claude Code exactly this text and nothing else? Every other draft, also one of several rows, and every question is a no."""
    rows = shown.split("\n")
    at = max((i for i, row in enumerate(rows) if re.match(r"[>❯](\s|$)", row)), default=-1)  # the last prompt sign; not yet compared with a real call
    if at < 0 or rows[at][1:].strip() != text:
        return False
    for row in rows[at + 1:]:
        if re.match("[─━]{3}", row):  # the line under the input. A draft is indented, so it cannot look like it
            return True
        if row.strip():
            return False
    return True


def type_into(pid: int, text: str) -> bool:
    """Puts the text and Enter into the console of another program, without touching the keyboard or the focus. Escape goes alone."""
    class Key(ctypes.Structure):
        _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD), ("scan", wintypes.WORD), ("char", wintypes.WCHAR), ("state", wintypes.DWORD)]

    class Record(ctypes.Structure):
        _fields_ = [("type", wintypes.WORD), ("key", Key)]

    if not (k := attach(pid)):
        return False
    k.CreateFileW.restype = wintypes.HANDLE
    k.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Record), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    h = k.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)

    def send(chars: str) -> bool:
        keys = [Record(1, Key(down, 1, {"\r": 0x0D, "\b": 0x08, ESC: 0x1B}.get(c, 0), 0, c, 0)) for c in chars for down in (True, False)]
        n = wintypes.DWORD()
        return bool(k.WriteConsoleInputW(h, (Record * len(keys))(*keys), len(keys), ctypes.byref(n))) and n.value == len(keys)
    if text == ESC:
        return send(text)
    if text == MUTE and not input_is(screen(k), ""):  # a draft of the owner is neither changed nor sent
        return False
    before = screen(k).count(text)
    if not send(text):
        return False
    time.sleep(0.5)  # Enter in the same moment would count as pasted text
    if text == MUTE:
        if not input_is(screen(k), text):
            send("\b" * len(text))  # only what was typed here
            return False
    elif screen(k).count(text) <= before:  # not in the input line: a question is open, and Enter would answer it
        return False
    return send("\r")


# Compatibility for existing integrations and offline tests.
Jarvis = TinTinCall


def main() -> None:
    if sys.argv[1:2] == ["--type"]:
        sys.exit(0 if type_into(int(sys.argv[2]), sys.argv[3]) else 1)
    if sys.argv[1:2] == ["--read"]:
        k = attach(int(sys.argv[2]))
        sys.stdout.buffer.write((screen(k) if k else "").encode("utf8", "replace"))
        sys.exit(0)
    if sys.argv[1:2] == ["--show"]:
        sys.exit(0 if show_window(int(sys.argv[2])) else 1)
    try:
        import tintin
        tintin.run()
    except Exception as e:
        log(f"stopped: {type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    main()
