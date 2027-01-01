"""Opt-in native Codex conversation backend for existing Jarvis Conversation.

Text is sent only after the owner's local call control permits a turn. Native
Codex keeps its own conversation history. This first adapter is read-only,
does not expose tool approvals or arbitrary existing sessions, and does not
claim realtime response streaming or barge-in.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from coders import QUIET, environment, process, end
from coders.codex import ALONE, FIXED, Codex
from engine import EngineError
from conversation import CallConversation, Conversation
import private

MODEL = "codex-native"
SESSION = "tintin-codex"
STATE = Path(__file__).with_name("codex_call_session.json")
NATIVE_GUIDANCE = Path(__file__).with_name("codex-guidance.md")
NATIVE_GUIDANCE_SHA256 = "40dddacdb126d8fc10d546cece46efd26b2d4c470cbf63c1ee0dc80d3822bc69"


def scoped_guidance() -> str:
    """Only the exact bundled additive Markdown, never arbitrary user/project instructions."""
    try:
        raw = NATIVE_GUIDANCE.read_bytes()
        if hashlib.sha256(raw).hexdigest() == NATIVE_GUIDANCE_SHA256:
            return raw.decode("utf-8")
    except (OSError, UnicodeError):
        pass
    return ""  # stale/missing file uses the safe full/compact self-contained fallback
MAX_PROMPT = 12000
MAX_OUTPUT = 2 * 1024 * 1024
TIMEOUT = 300


def workspace(raw: str) -> Path:
    p = Path(raw)
    if not raw or not p.is_absolute() or raw.startswith(("\\\\", "//")):
        raise EngineError("Select an existing local project folder for Codex.")
    try:
        p = p.resolve(strict=True)
    except OSError as exc:
        raise EngineError("The selected Codex folder is unavailable.") from exc
    if str(p).startswith(("\\\\", "//")) or not p.is_dir() or p == Path(p.anchor) or p == Path.home().resolve():
        raise EngineError("Select a project folder, not a drive root or your whole home.")
    return p


def thread_id(value) -> str:
    try:
        if isinstance(value, str) and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise EngineError("Invalid native Codex thread identifier.")


def saved_thread(path: Path, folder: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = None
    if isinstance(data, dict) and data.get("folder") == str(folder):
        if set(data) == {"folder", "thread", "handed_off"} and data["handed_off"] is True:
            # Never silently reacquire a desktop writer across restart or provider switch.
            raise EngineError("This conversation is reserved for the Codex app. Choose Fresh for TinTin.")
        if set(data) == {"folder", "thread"}:
            try:
                return thread_id(data["thread"])
            except EngineError:
                pass
    raise EngineError("No matching TinTin Codex conversation to resume. Choose Fresh.")


def save_thread(path: Path, folder: Path, thread: str, *, handed_off: bool = False) -> None:
    data = {"folder": str(folder), "thread": thread_id(thread)}
    if handed_off:
        data["handed_off"] = True  # permanent for this UUID; Fresh replaces metadata only after a new successful turn
    else:
        # A wrong Fresh result (or stale caller) must not silently clear the old reservation.
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, TypeError):
            existing = None
        if (isinstance(existing, dict) and existing.get("thread") == data["thread"]
                and existing.get("handed_off") is True):
            raise EngineError("A conversation reserved for Codex cannot be saved as a new TinTin session.")
    # Only metadata, never a transcript or credentials.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".codex-call-", delete=False) as out:
        tmp = Path(out.name)
        json.dump(data, out)
    try:
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def command(exe: str, folder: Path, previous: str | None, *, guidance: str = "") -> list[str]:
    # Reuse the native connector restrictions. Never load owner hooks/plugins,
    # never request expanded sandbox permissions, never pass prompt text as argv.
    restrictions = ["-s", "read-only", *ALONE,
                    *(x for opt in [*FIXED, "windows.sandbox=elevated"] for x in ("-c", opt))]
    if guidance:
        # Additive provider-native developer instructions; do NOT replace the built-in system instructions.
        restrictions += ["-c", "developer_instructions=" + json.dumps(guidance)]
    root = [exe, "exec", *restrictions, "-C", str(folder)]
    if previous:
        return [*root, "resume", "--json", thread_id(previous), "-"]
    return [*root, "--json", "-"]


def parse_turn(raw: bytes, previous: str | None, *, metadata: dict | None = None) -> tuple[str, str]:
    if len(raw) > MAX_OUTPUT:
        raise EngineError("Codex response exceeded the local call limit.")
    tid, answer, done, failed = previous, "", False, False
    used_tools, messages = False, 0
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(e, dict):
            continue
        kind = e.get("type")
        if metadata is not None and (kind in ("thread.compacted", "context.compacted", "context_compaction")
                or (isinstance(e.get("item"), dict) and e["item"].get("type") in
                    ("context_compaction", "contextCompaction", "context.compaction"))):
            metadata["compacted"] = True  # known signals; short guidance is still self-contained if a signal is absent
        if kind == "thread.started":
            candidate = thread_id(e.get("thread_id"))
            if tid and tid != candidate:
                raise EngineError("Codex returned a different thread.")
            tid = candidate
        elif kind in ("item.started", "item.completed"):
            item = e.get("item")
            if isinstance(item, dict) and item.get("type") not in ("agent_message", "reasoning"):
                used_tools = True
            if kind == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
                messages += 1
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    answer = text.strip()
        elif kind == "turn.completed":
            done = True
        elif kind in ("turn.failed", "error"):
            failed = True
    if failed or not done or not tid or not answer:
        raise EngineError("Codex did not complete a response.")
    if (used_tools or messages != 1) and answer.lstrip().startswith("{") and "kitten_action" in answer:
        answer = "No kitten command was sent: this response was not a standalone direct action."
    return thread_id(tid), answer


class NativeTransport:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.RLock()
        self.child, self.identity = None, None
        self.last_compacted = False
        self.guidance = scoped_guidance()  # immutable snapshot for this local call

    def stop(self) -> None:
        with self.lock:
            child = self.child
            if child is None or child.poll() is not None:
                return
            # Reuse the connector's PID/birth-checked process tree cleanup.
            try:
                if self.identity and process(self.identity):
                    end(self.identity)
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
            except Exception as exc:
                raise EngineError("Codex could not be stopped safely.") from exc

    def turn(self, prompt: str, previous: str | None,
             cancel: threading.Event) -> tuple[str, str]:
        self.last_compacted = False
        args = command(Codex().exe(), self.folder, previous, guidance=self.guidance)
        with tempfile.TemporaryFile() as inp, tempfile.TemporaryFile() as out:
            inp.write(prompt.encode("utf-8"))
            inp.seek(0)
            with self.lock:
                if cancel.is_set():
                    raise EngineError("Codex turn cancelled.")
                child = self.child = subprocess.Popen(
                    args, cwd=str(self.folder), env=environment(),
                    stdin=inp, stdout=out, stderr=subprocess.DEVNULL,
                    creationflags=QUIET)
                import psutil
                try:
                    born = psutil.Process(child.pid).create_time()
                    self.identity = {"pid": child.pid, "born": born} if child.poll() is None else None
                except psutil.Error:
                    self.identity = None
            try:
                deadline = time.monotonic() + TIMEOUT
                while child.poll() is None:
                    if cancel.wait(0.10) or time.monotonic() >= deadline:
                        self.stop()
                        raise EngineError("Codex turn stopped or timed out.")
                    if os.fstat(out.fileno()).st_size > MAX_OUTPUT:
                        self.stop()
                        raise EngineError("Codex response exceeded the local call limit.")
                if cancel.is_set() or child.returncode != 0:
                    raise EngineError("Codex turn failed or was cancelled.")
                out.seek(0)
                metadata = {}
                result = parse_turn(out.read(MAX_OUTPUT + 1), previous, metadata=metadata)
                self.last_compacted = bool(metadata.get("compacted"))
                return result
            finally:
                with self.lock:
                    if self.child is child:
                        self.child, self.identity = None, None


class CallEngine:
    """The established Conversation.send/event/interrupt contract, one turn at a time."""
    def __init__(self, folder: Path, mode: str, permitted: Callable[[], bool],
                 *, state: Path = STATE, transport=None):
        if mode not in {"fresh", "resume"}:
            raise EngineError("Choose Fresh or Resume.")
        self.folder, self.state, self.permitted = folder, state, permitted
        self.previous = saved_thread(state, folder) if mode == "resume" else None
        self.transport = transport if transport is not None else NativeTransport(folder)
        self.event: Callable[[str, dict], None] = lambda kind, data: None
        self.lock = threading.RLock()
        self.worker: threading.Thread | None = None
        self.cancel = threading.Event()
        self.closed = False
        self.handed_off = False  # no second writer after explicit visible-app handoff
        self.in_turn = False
        self._guidance_thread = None  # not persisted; explicit resume starts with full guidance

    def native_guidance_ready(self) -> bool:
        with self.lock:
            return not self.closed and self.previous is not None and self._guidance_thread == self.previous

    def native_guidance_configured(self) -> bool:
        # First successful full-context turn on the exact thread is still required.
        guidance = getattr(self.transport, "guidance", "")
        return self.native_guidance_ready() and hashlib.sha256(guidance.encode("utf-8")).hexdigest() == NATIVE_GUIDANCE_SHA256

    def can_open(self) -> bool:
        with self.lock:
            if self.closed or self.handed_off or not self.permitted():
                return False
            if self.previous is not None:
                try:
                    return saved_thread(self.state, self.folder) == self.previous
                except EngineError:
                    return False
            return True

    def _handoff_check(self, idle: Callable[[], bool]) -> tuple[str | None, str]:
        """Called under self.lock. IDs stay local; the UI gets only a safe reason."""
        if self.handed_off:
            return None, "Conversation reserved for Codex; TinTin voice is paused. Choose Fresh."
        if not self.can_open():
            return None, "Codex call is not ready."
        if self.in_turn or (self.worker is not None and self.worker.is_alive()):
            return None, "Wait for the current Codex turn to finish."
        if self.previous is None:
            return None, "New session: complete the first prompt before opening Codex."
        if not idle():
            return None, "End the TinTin call and let queued prompts finish first."
        try:
            tid = saved_thread(self.state, self.folder)
        except EngineError:
            return None, "No matching completed TinTin Codex conversation."
        if tid != self.previous:
            return None, "The saved conversation no longer matches this call."
        return tid, "Open the completed TinTin conversation in Codex. Voice will pause."

    def handoff_status(self, idle: Callable[[], bool]) -> dict:
        with self.lock:
            tid, reason = self._handoff_check(idle)
            return {"available": tid is not None, "reason": reason}

    def handoff(self, idle: Callable[[], bool], launch=None) -> bool:
        """Explicitly hand the exact completed TinTin thread to the app; never create one.

        Local calls remain disabled after successful handoff. No daemon/model call.
        `idle` is a local-state check, not an external app/process probe.
        """
        with self.lock:
            tid, reason = self._handoff_check(idle)
            if tid is None:
                return False
            # Persist the handoff before requesting the OS launch. Even a failed/uncertain
            # URI dispatch must not silently reacquire a writer. Fresh is the recovery route.
            try:
                save_thread(self.state, self.folder, tid, handed_off=True)
            except OSError:
                return False  # no URI launch if a durable reservation could not be established
            self.handed_off = True
            try:
                opener = launch if launch is not None else os.startfile
                opener("codex://threads/" + tid)
            except (OSError, AttributeError):
                return False
            return True

    def emit(self, kind: str, **data) -> None:
        self.event("session." + kind, {"sessionID": SESSION, **data})

    def say(self, session: str, text: str, steer: bool = False, files=()) -> None:
        if session != SESSION or files:
            raise EngineError("Native Codex call accepts only text in its selected conversation.")
        if steer:
            raise EngineError("Stop the current Codex turn before changing its request.")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_PROMPT:
            raise EngineError("The Codex call prompt is empty or too long.")
        with self.lock:
            if not self.can_open() or self.in_turn:
                raise EngineError("Codex not permitted or already working.")
            self.cancel = threading.Event()
            self.in_turn = True
            self.emit("execution.started")
            self.worker = threading.Thread(target=self._turn, args=(text, self.cancel), daemon=True)
            self.worker.start()

    def _turn(self, text: str, cancel: threading.Event) -> None:
        try:
            if not self.can_open() or cancel.is_set():
                raise EngineError("Native Codex call is no longer permitted.")
            previous = self.previous
            tid, answer = self.transport.turn(text, previous, cancel)
            if previous is not None and tid != previous:
                raise EngineError("Codex returned a different thread.")
            with self.lock:
                if cancel.is_set() or not self.can_open():
                    return
                save_thread(self.state, self.folder, tid)
                from live_context import NATIVE_ROUTE, identity, native_compact_identity, native_config_identity
                # Record only evidence of a complete prompt on this exact thread, not a local intent to send it.
                full = text.startswith(identity(NATIVE_ROUTE) + " ")
                compact = (text.startswith(native_compact_identity(NATIVE_ROUTE) + " ")
                           or (self.native_guidance_configured() and text.startswith(native_config_identity(NATIVE_ROUTE) + " ")))
                self._guidance_thread = (tid if not getattr(self.transport, "last_compacted", False)
                                         and (full or (compact and previous is not None and previous == self._guidance_thread))
                                         else None)
                self.previous = tid
                self.emit("text.started")
                self.emit("text.ended", text=answer)
                self.in_turn = False
                self.emit("execution.succeeded")
        except Exception:
            with self.lock:
                self._guidance_thread = None
                if not cancel.is_set() and not self.closed:
                    self.in_turn = False
                    self.emit("execution.failed", error={"message": "Native Codex did not complete the turn."})
        finally:
            with self.lock:
                if self.cancel is cancel:
                    self.in_turn = False

    def interrupt(self, session: str) -> None:
        if session != SESSION:
            raise EngineError("Not the active Codex call.")
        with self.lock:
            self.cancel.set()
            self._guidance_thread = None
            busy = bool(self.worker and self.worker.is_alive())
        self.transport.stop()
        with self.lock:
            if busy:
                self.emit("execution.interrupted")

    def end_commands(self, _folder=None) -> None:
        self.interrupt(SESSION)

    def close(self) -> None:
        with self.lock:
            self.closed = True
        self.interrupt(SESSION)
        if self.worker and self.worker is not threading.current_thread():
            self.worker.join(5)
            if self.worker.is_alive():
                raise EngineError("The Codex call worker did not stop.")


class CodexConversation(CallConversation):
    def keep_to(self, only) -> None:
        if only:
            raise private.Unclear("Native Codex cannot enforce private mode; change harness first.")
        super().keep_to(only)


def run_call(program, choice: dict) -> None:
    """Program.run's Codex-only branch; retains Bubble/Conversation and local audio."""
    import settings
    from audio import ears as E
    import listener as L

    def blocked(text: str) -> None:
        hub = getattr(program, "hub", None)
        if hub is not None:
            hub.show_window = lambda: False
            hub.codex_window_status = lambda: {"available": False, "reason": text}
        try:
            program.show("muted", text)
            while program.same():
                time.sleep(0.2)
        finally:
            if hub is not None:
                hub.codex_window_status = lambda: {"available": False, "reason": "Codex call is not ready."}

    # The reviewed runtime gate is separate from selecting a harness.
    if os.environ.get("TINTIN_MARK3_AUDIO_TEST") != "1":
        return blocked("Codex local audio is not enabled for this reviewed test.")
    if private.load():
        return blocked("Native Codex call is unavailable in private mode.")
    if (program.call and (program.call.helper or program.call.opening)) or L.calls():
        return blocked("Close the existing Claude call before starting Codex.")
    try:
        folder = workspace(choice.get("codex_folder", ""))
        engine = CallEngine(folder, choice.get("codex_session", "fresh"),
                            lambda: program.same() and private.load() is None
                            and settings.load().get("harness") == "codex")
    except EngineError as e:
        return blocked(str(e))
    off, muted = threading.Event(), threading.Event()
    muted.set()  # every call requires a new owner unmute
    program.show("loading", "Preparing local audio")
    model = choice["asr"]
    key = "text:" + model
    if key not in program.loaded:
        program.loaded[key] = E.transcriber(model)
    # Continuous owner-controlled listen windows need no separate wake model.
    ears = E.Ears(E.microphone(off, muted), lambda frame: 0.0, E.speech_detector(), program.loaded[key], call_mode=True)
    ears.silence = choice["pause"]

    talk = CodexConversation(ears, program.voice(choice["voice"]), engine, SESSION,
                             program.show, program.dot.alive, choice["speak"])
    talk.muted, talk.log = muted, L.log
    talk.can_open = lambda: engine.can_open() and not L.calls()
    talk.kitten_action = getattr(program.dot, "kitten_action", lambda _name: False)
    if choice.get("local"):
        talk.study_action = program.hub.study.spoken
    from live_context import bind
    bind(talk, program, choice, native=True)
    talk.allowed = lambda task=None: task is None and engine.can_open() and not muted.is_set()
    talk.before = lambda *_: engine.can_open() and not muted.is_set()
    # RAG shares minimized context only for an explicitly granted native route.
    # No legacy diary sharing or automatic local PC commands in native mode.
    from mark3_rag import recall_context
    talk.recall = lambda q: recall_context(program.hub.rag, program.hub.memory, q,
                                            current_model=lambda: MODEL if engine.permitted() else "",
                                            private_now=private.load)
    engine.event = talk.event
    program.mode, program.gave_way = talk, False
    def handoff_idle() -> bool:
        return (program.mode is talk and muted.is_set()
                and not getattr(program, "call_session_open", False)
                and not talk.followup_waiting())

    def show_completed() -> bool:
        if not engine.handoff(handoff_idle):
            return False
        program.show("muted", "Opening Codex app; TinTin voice paused. Choose Fresh for a new TinTin session.")
        return True

    program.hub.show_window = show_completed
    program.hub.codex_window_status = lambda: engine.handoff_status(handoff_idle)

    def watch_end() -> None:
        while program.same() and not talk.quit.is_set() and not private.load():
            if not muted.is_set() and L.calls():
                talk.sound("mute")
            off.wait(0.5)
        off.set()
        talk.quit.set()
        ears.answer(None)

    threading.Thread(target=watch_end, daemon=True).start()
    ear_thread = None
    try:
        ear_thread = ears.start()
        program.show("muted", "Codex read-only: click Unmute to talk" if engine.previous else
                     "New Codex session: talk to create the conversation")
        talk.run()
    finally:
        off.set()
        talk.quit.set()
        talk.voice.hush()
        ears.forget()
        try:
            engine.close()
            if ear_thread:
                ear_thread.join(8)
                if ear_thread.is_alive():
                    # Do not let another harness take over a microphone whose
                    # previous worker hasn't been verified closed.
                    program.over.set()
                    raise EngineError("Audio worker cleanup could not be verified.")
        finally:
            program.hub.show_window = lambda: False
            program.hub.codex_window_status = lambda: {"available": False, "reason": "Codex call is not ready."}
            program.mode = None
