"""TinTin: one dot, one dashboard, any model. The Claude call uses `listener.py`, every other model `conversation.py`. Both can be changed while TinTin runs."""
from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
import winsound
from pathlib import Path

import eyes
import handover
import hub as H
import local_commands
import listener as L
import private
import settings
import slots
import webwindow
from bubble import Bubble
from agent import lending
from agent.pointer import signal
from conversation import CallConversation, Conversation
from dashboard import Dashboard
from guard import write_rules
from engine import PROGRAM, WORK, EngineError
from relay import Relay

HERE = Path(__file__).resolve().parent
STATUS = {"idle": 'Waiting for a call', "call": "In a call", "thinking": "Thinking", "working": "Working", "ask": "Waiting for your answer", "phrase": "Waiting for your answer", "need": "Waiting for your answer",
          "muted": "Microphone off", "loading": "Getting ready", "listening": "Listening", "error": "Something is wrong, see the dot"}


# Preview-only candidate: no idle microphone lifecycle has been validated.
IDLE_WAKE_LIFECYCLE_VERIFIED = False
# Owner decision, 30 Dec 2026: a Claude call is ended, not muted, until a live test of /voice mute passed. Codex has its own way.
CLAUDE_MUTE_FIRST = False

CALM_S = 60  # so long nothing was said, before the Claude call gets its place back
BUSY = {STATUS[k] for k in ("thinking", "working", "ask")}


class Twice:
    """True when a key was let go twice within 0.6 seconds."""
    def __init__(self) -> None:
        self.down, self.last = False, -9.0

    def __call__(self, down: bool, now: float) -> bool:
        up, self.down = self.down and not down, down
        if not up:
            return False
        again, self.last = now - self.last < 0.6, now
        if again:
            self.last = -9.0
        return again


class Program:
    """Holds what both ways of talking share."""
    web = webwindow.Helper()  # starts nothing yet

    def __init__(self) -> None:
        self.clicks: list[str] = []
        self.dot = Bubble(self.clicked)
        self.hub = H.Hub()
        self.dash = Dashboard(self.hub)
        self.mode = None  # takes the clicks: listener.TinTinCall or conversation.Conversation
        self.over = threading.Event()
        self.loaded: dict[str, object] = {}  # speech recognition and voice: slow to load, kept while a model of this page is used
        self.call: L.TinTinCall | None = None
        self.gave_way, self.insists = False, False  # muted because of a Claude call in another window; the owner opened the microphone all the same
        self.hub.play, self.hub.keep_to = self.play, self.keep_to
        self.hub.kitten_appearance = self.dot.kitten_appearance
        self.hub.kitten_action = self.dot.kitten_action
        self.hub.study_view = getattr(self.dot, "update_focus", lambda _snapshot: None)
        self.trail = handover.Trail()  # goes with the owner from model to model
        self.why: tuple[str, slots.Trouble] | None = None  # the Claude call gave up
        self.carry = ""  # what the Claude call does not know yet
        self.calling, self.sign = True, ""
        self.call_session_open = False  # a Claude call knows no private mode, so it shows no sign of it
        self.companion_only = False

    def clicked(self, event: str) -> None:
        """An answer goes to its question at once: a moment later the question of another task can be open."""
        talk = self.mode
        if event in ("yes", "no", "cancel") and isinstance(talk, Conversation):
            L.log("click " + event)
            return talk.click(event)
        self.clicks.append(event)

    def show(self, kind: str, text: str = "", **extra) -> None:
        self.hub.status = STATUS.get(kind, self.hub.status)
        talk = self.mode
        extra["companion_only"] = getattr(self, "companion_only", False)
        if extra["companion_only"]:
            extra.update(call_active=False, mic_on=False, mute_supported=False)
        elif os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1" and isinstance(talk, Conversation):
            active = getattr(self, "call_session_open", False) and not talk.quit.is_set()
            extra.update(call_active=active, mic_on=bool(active and not talk.muted.is_set()), mute_supported=True)
        self.dot.show(kind, text, **extra)

    def busy(self) -> bool:
        """There is something that Esc twice stops, also when the dot shows something else or the microphone is closed."""
        crew = getattr(self.mode, "crew", None)
        return self.hub.status in BUSY or bool(crew and crew.busy())

    def alive(self) -> bool:
        return self.dot.alive() and not self.over.is_set()

    def same(self) -> bool:
        return self.alive() and not self.hub.changed.is_set()

    def voice(self, name: str):
        if self.loaded.get("voice name") != name:
            from audio.voice import Voice
            self.loaded.update({"voice": Voice(name), "voice name": name})
        return self.loaded["voice"]

    def play(self, name: str) -> None:
        if os.environ.get("TINTIN_MARK3_AUDIO_TEST") != "1":
            raise RuntimeError("Live audio is disabled for this preview")
        from audio.voice import Voice
        (self.loaded["voice"] if self.loaded.get("voice name") == name else Voice(name)).say("Good evening. This is how I sound.")

    # --- private mode -------------------------------------------------------------
    def keep_to(self, only: private.Only | None) -> None:
        """From the dashboard, the menu of the dot and the voice."""
        if only and self.hub.testing:
            raise private.Unclear("A model is being tested and needs other programs. Say it again when that is over.")
        talk = self.mode
        if only and getattr(talk, "native_voice_route", False):
            raise private.Unclear("Choose a local call before enabling private mode.")
        if not isinstance(talk, Conversation):
            return private.save(only)
        try:
            talk.keep_to(only)
        except EngineError as e:
            L.log(f"private mode: {e}")
            raise H.Refused("Private mode is on, but a command from before may still run. Quit TinTin to be sure.") from None

    def show_sign(self) -> None:
        """Read again and again, so the dot always tells what really counts."""
        only = None if self.calling else private.load()
        name = f"{only.name}: {only.title}" if only and only.title else only.name if only else ""
        if name != self.sign:
            self.sign = name
            self.dot.limit(name)

    def private_click(self, event: str) -> None:
        try:
            if event == "only_this" and self.calling:
                raise private.Unclear("Private mode does not work in a Claude call.")
            self.keep_to(private.front() if event == "only_this" else None)
        except (private.Unclear, H.Refused) as e:
            self.show("error", str(e))

    # --- clicks and the clock ---------------------------------------------------
    def publish_mic_activity(self, now: float) -> None:
        """Visual-only activity from the existing capture, gated by the real local call."""
        publish = getattr(self.dot, "update_mic_activity", None)
        if not callable(publish):
            return
        talk = self.mode
        if os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1" and isinstance(talk, Conversation) and getattr(self, "call_session_open", False) and not getattr(self, "companion_only", False) and not talk.muted.is_set() and not talk.quit.is_set():
            activity = getattr(talk.ears, "activity", None)
            if isinstance(activity, tuple) and len(activity) == 3:
                stamp, speech, level = activity
                if type(stamp) in (int, float) and 0 <= now - stamp <= .35 and type(speech) is bool:
                    publish(speech, level)
                    return
        publish(None)

    def click_mode(self, event: str) -> None:
        """An explicit successful call start brings its existing OpenCode window forward once."""
        talk = self.mode
        if not talk:
            return
        if event == "tap":  # a click on a message: only Start call and Unmute may open a microphone
            # The Codex "window" hands the conversation over to the Codex app, so a message never opens it.
            if settings.load()["harness"] == "codex" or not self.hub.show_window():
                self.dash.open()
            return
        if (isinstance(talk, Conversation) and event in ("start", "unmute")
                and os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1"):
            was_open = getattr(self, "call_session_open", False)
            self.call_session_open = True  # wake's first UI update must see an active call
            talk.click(event)
            if talk.muted.is_set() or talk.quit.is_set():
                self.call_session_open = was_open and not talk.quit.is_set()
                return  # declined microphone start: do not raise a terminal
            if not was_open and self.mode is talk and self.same() and settings.load()["harness"] == "opencode":
                if not self.hub.show_window():
                    L.log("existing OpenCode command window could not be shown; use Show command window")
            return
        talk.click(event)

    def watch(self) -> None:
        last = last_mic = 0.0
        while self.alive():
            try:
                while self.clicks:
                    event = self.clicks.pop(0)
                    L.log("click " + event)
                    if event == "quit":
                        self.over.set()
                    elif event in ("only_this", "everywhere"):
                        threading.Thread(target=self.private_click, args=(event,), daemon=True).start()  # the list of programs takes a second
                    elif event == "dashboard":
                        self.dash.open()
                    elif event == "hangup":
                        self.call_session_open = False
                        self.gave_way, self.insists = False, False
                        if os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1":
                            if getattr(self.mode, "native_voice_route", False):
                                self.mode.click("hangup")
                            elif isinstance(self.mode, Conversation):
                                self.mode.click("mute")
                                self.mode.click("stop")
                            elif self.call and self.mode is self.call:
                                CLAUDE_MUTE_FIRST and self.call.mute() or self.call.quit()
                    elif event == "show" and self.mode is not self.call:
                        self.hub.show_window()
                    elif event in ("mute", "unmute") and self.gave_way:
                        self.gave_way, self.insists = False, True
                        self.click_mode(event)
                    elif self.mode:
                        self.click_mode(event)
                self.show_sign()
                now = time.monotonic()
                if now - last_mic >= .1:
                    last_mic = now
                    self.publish_mic_activity(now)
                if time.monotonic() - last >= 1:
                    last = time.monotonic()
                    self.hub.study_tick()
                    self.hub.tidy()
                    if not getattr(self, "companion_only", False) and os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1":
                        self.web.keep()
                    # Harness selection is explicit; never switch between harnesses automatically.
                    if getattr(self.mode, "native_voice_route", False):
                        if self.call and self.call.aside():
                            self.mode.click("stop")  # ends it: a hang up would only mute
                    elif self.call and not getattr(self, "companion_only", False):
                        self.call.look() if self.mode is self.call else self.give_way(self.call.aside())
            except Exception as e:  # one failed click must not end the watching
                L.log(f"watch failed: {type(e).__name__}: {e}")
            time.sleep(0.05)
        self.over.set()

    def give_way(self, other_call: bool) -> None:
        """Two open microphones would both answer. While a Claude call runs in another window, this one is closed."""
        talk = self.mode
        if not other_call:
            self.insists = False
        if talk is None:
            return
        if other_call and not self.insists and not talk.muted.is_set():
            self.gave_way = True
            L.log("microphone closed: a Claude call runs in another window")
            talk.sound("mute")
            self.busy() or self.show("muted", "Muted, a Claude call is open")
        elif not other_call and self.gave_way:
            self.gave_way = False
            # Only an owner click may reopen the microphone in a live test.
            self.show("muted", "Click Unmute to resume")

    def claude(self) -> L.TinTinCall:
        if not self.call:
            _, url = L.server(self.reported, self.not_known)
            self.call = L.TinTinCall(L.Window(L.settings_for(url)), self.show)
            self.call.at_limit = lambda line: self.call_failed({"type": "rate_limit", "message": line})
        return self.call

    # --- the Claude call and its stand-ins --------------------------------------------
    def reported(self, m: dict) -> None:
        if self.mode is not self.call:
            return
        handover.from_call(self.trail, m)
        self.call.event(m)
        if m.get("hook_event_name") == "StopFailure":
            self.call_failed({"type": m.get("error"), "message": f"{m.get('last_assistant_message') or ''} {m.get('error_details') or ''}"})

    def not_known(self, m: dict) -> str:
        """Existing native Claude prompt hook: call identity and one-time stand-in handover."""
        if (m.get("hook_event_name") != "UserPromptSubmit" or self.call is None
                or self.mode is not self.call or str(m.get("prompt") or "").startswith("/")):
            return ""
        from live_context import identity
        text, self.carry = self.carry, ""
        if getattr(self, "identity_call", None) is self.call:
            return text  # identity goes out once per call; later prompts carry only pending text
        self.identity_call = self.call
        return "\n\n".join(filter(None, (identity("native Claude Code voice; underlying model not confirmed"), text)))

    def call_failed(self, error: dict) -> None:
        if self.mode is not self.call or self.hub.changed.is_set() or not (t := self.hub.tired("brain", settings.CALL, error)):
            return
        L.log(f"Claude call: {t.kind}")
        if t.kind == "offline":
            self.show("error", slots.OFFLINE)
        elif self.hub.best():
            self.why = settings.CALL, t
            self.hub.changed.set()
        else:
            self.show("error", f"Claude {slots.STATE[t.kind]}. {self.hub.nothing()}")

    def look_again(self) -> None:
        """Once a second. Between the Claude call and the other models the whole way of talking changes, so this waits for a quiet moment."""
        talk, now, first = self.mode, self.hub.now(), self.hub.best()
        if talk is None or not first or first == now or settings.CALL not in (first, now):
            return
        if isinstance(talk, Conversation):
            if not talk.idle or talk.crew and talk.crew.busy() or time.monotonic() - talk.idle < CALM_S or talk.muted.is_set() or talk.quiet or talk.ears.window or not talk.ears.commands.empty():
                return
            H.note(first, ["Claude is back"], 0, "Changed")
        elif talk.helper:  # a call that still goes on is not cut off
            return
        L.log(f"{first} takes over from {now}")
        self.hub.changed.set()

    # --- the two ways of talking ----------------------------------------------------
    def with_call(self, choice: dict) -> None:
        if private.load():  # the call knows no private mode, so it could touch everything
            self.loaded.clear()
            self.show("muted", "Private mode is on. A Claude call does not know it, choose another model")
            while self.same() and private.load():
                time.sleep(0.2)
            return self.hub.changed.set()
        self.loaded.clear()  # gives the graphics memory back
        call = self.claude()
        if not call.helper and (found := L.calls()):
            call.helper = found[0]
        self.carry = self.trail.report(True, follows=False)
        self.mode, self.gave_way = call, False
        self.hub.show_window = lambda: self.call.window.ask("--show")
        self.call.rest()
        if not choice["listen"] or not IDLE_WAKE_LIFECYCLE_VERIFIED or not L.wake_available():
            if not self.call.helper:
                self.show("muted", "Hey TinTin wake unavailable; click to call" if choice["listen"] else "Muted")
            while self.same():
                time.sleep(0.1)
            return

        def start() -> None:
            L.log("heard the name")
            winsound.MessageBeep()
            self.call.start()
        L.listen(L.microphone(self.same, lambda: self.show("error", "I cannot reach the microphone")), L.detector(), start)

    def recover_local_engine(self, engine, talk, crew, off) -> bool:
        """A lost/replaced localhost service is not a provider quota or retry.
        End the old call; Program.run reacquires the local service but starts muted.
        Never replay a possibly already accepted request.
        """
        if self.hub.engine_current(engine):
            return False
        process = getattr(engine, "process", None)
        code = process.poll() if process is not None else "not retained"
        L.log(f"local model service lost/replaced: exit={code}; old call closed")
        self.call_session_open = False
        talk.stopped.set()
        talk.quit.set()
        talk.muted.set()
        talk.working = False
        off.set()
        self.hub.changed.set()
        talk.voice.hush()
        talk.ears.forget()
        talk.ears.answer(None)
        call = getattr(self, "call", None)
        if call and (call.helper or call.opening):
            CLAUDE_MUTE_FIRST and call.mute() or call.quit()  # the Claude window holds its own microphone; end it with the old call
        crew.lost()
        self.show("muted", "Local model service reconnecting. Click Start for a fresh call.")
        return True

    def open_relay_window(self, engine, session: str):
        # Preserve the established two-argument creation path for initial standby.
        if getattr(self, "call_session_open", False):
            return open_window(engine, session, visible=True)
        return open_window(engine, session)

    def with_model(self, choice: dict, model: str) -> None:
        from audio import ears as E
        self.mode, self.gave_way = None, False
        if self.claude().helper or self.call.opening:
            self.call.quit()  # two microphones at once would confuse everybody
        self.show("loading", "Getting ready")
        engine = self.hub.need()
        asr = choice["asr"]
        if self.loaded.get("text model") != asr:
            self.loaded["text"] = E.transcriber(asr)
            self.loaded["text model"] = asr
        off, muted = threading.Event(), threading.Event()
        ears = E.Ears(E.microphone(off, muted), lambda frame: 0.0, E.speech_detector(), self.loaded["text"], call_mode=True)
        ears.silence = choice["pause"]
        talk = CallConversation(ears, self.voice(choice["voice"]), engine, "", self.show, self.dot.alive, choice["speak"])
        talk.can_open = lambda: self.same() and not L.calls()
        talk.kitten_action = self.dot.kitten_action
        if choice["local"]:
            talk.study_action = self.hub.study.spoken
        talk.muted, talk.log, talk.begin = muted, L.log, self.keep_to
        if choice["local"]:
            talk.local = local_commands
            local_commands.warm()
        from live_context import bind
        bind(talk, self, choice)
        desk = eyes.Desk(self.hub, engine, log=L.log)
        relay = Relay(self.hub, engine, talk, self.trail, desk, self.open_relay_window, close, L.log)
        relay.links = self.web.tell
        talk.before, talk.failed = relay.before, relay.failed
        talk.allowed = lambda task=None: self.same() and relay.allowed(task)
        talk.note = lambda steps, seconds, end: H.note(relay.model, steps, seconds, end)
        memory = self.hub.memory
        memory.log = L.log

        only: list[private.Only | None] = [None]  # private mode at the beginning of the task
        doc_recall = [False]  # document-derived text must not enter diary or a fallback handover

        def recall(said: str) -> str:
            doc_recall[0] = False
            only[0] = private.load()
            if only[0]:
                return ""
            from mark3_rag import recall_context
            return recall_context(self.hub.rag, memory, said,
                                  current_model=lambda: relay.model, private_now=private.load,
                                  diary_search=lambda: settings.load()["search"],
                                  on_document_attempt=lambda: doc_recall.__setitem__(0, True))

        def diary(*row) -> None:
            _, answer, result, *_ = row
            if doc_recall[0]:
                # Do not persist the RAG query/answer or relay derived snippets to a
                # fallback model. The answer remains audible in the current call.
                relay.trail.task, relay.trail.asked = "", 0
                relay.trail.steps.clear()
                if result != "failed":
                    relay.done(answer if result != "stopped" else "")
                doc_recall[0] = False
                return
            if result != "failed":
                relay.done(answer if result != "stopped" else "")
            record(relay.model, *row)

        def record(model: str, *row) -> None:
            s, now = settings.load(), private.load() or only[0]
            if s["diary"]:
                memory.record(model + (f" (private mode, only {now.name})" if now else ""), *row)
            memory.prune(s["keep_days"])
        talk.recall, talk.diary = recall, diary
        crew = relay.crew
        crew.log, crew.mark = L.log, lambda slot: signal("stopped", slot)

        def noted(task) -> None:
            """A further task has ended."""
            result = {"stopped": "stopped", "done": "refused" if task.refused else "done"}.get(task.state, "failed")
            seconds = time.monotonic() - task.began
            if result != "failed" and task.said:
                self.hub.rest.clear(task.model)
            H.note(task.model, task.steps, seconds, result.capitalize() if result != "refused" else "Done")
            record(task.model, task.source + task.order, task.said, result, task.first - task.began if task.first else None, seconds, task.tools)
        crew.note = noted
        self.hub.running, self.hub.stop_task = crew.rows, crew.stop_id
        self.trail.hand_over({"call": True})
        unfinished = self.trail.task if self.why else ""  # the Claude call left a task behind
        relay.sit(model)
        relay.why, relay.changes, self.why = self.why, int(bool(unfinished)), None
        self.hub.show_window = lambda: show(relay.window)

        def missed() -> None:
            try:
                off.is_set() or crew.catch_up()
            except EngineError as e:
                L.log(f"open questions not read: {e}")

        def follow() -> None:
            while not off.is_set():
                if not self.same() or self.recover_local_engine(engine, talk, crew, off):
                    return
                try:
                    late = threading.Timer(1.5, missed)  # what was asked before this connection stood
                    late.daemon = True
                    late.start()
                    for e in engine.events(3600):
                        if off.is_set():
                            return
                        kind, data = e.get("type") or "", e.get("data") or {}
                        relay.event(kind, data)
                    # A clean EOF can also mean the local service disappeared.
                    if not self.same() or self.recover_local_engine(engine, talk, crew, off):
                        return
                    off.wait(0.2)
                except Exception as e:
                    if off.is_set() or not self.same():
                        return
                    L.log(f"events lost: {type(e).__name__}: {e}")
                    if self.recover_local_engine(engine, talk, crew, off):
                        return  # old connection cannot deliver a new session
                    crew.lost()
                    if talk.working:  # nobody would hear the end
                        talk.event("session.execution.failed", {"sessionID": talk.session, "error": {"message": "connection lost"}})
                    time.sleep(1)

        def end() -> None:
            while self.same() and not talk.quit.is_set():
                time.sleep(0.1)
            if not off.is_set() and (talk.working or crew.busy()):
                talk.halt()
            talk.quit.set()
            off.set()
        for f in (follow, end, lambda: desk.run(lambda: not off.is_set()), lambda: relay.watch(off)):
            threading.Thread(target=f, daemon=True).start()
        self.mode = talk
        muted.set()
        ear_thread = ears.start()
        self.show("muted", "Muted — click Start call")
        L.log("ready with " + model)
        try:
            if not unfinished:
                relay.tell()
            talk.run(unfinished)
        finally:
            talk.quit.set()
            muted.set()
            off.set()
            talk.voice.hush()
            ears.forget()
            try:
                ear_thread.join(8)
                if ear_thread.is_alive():
                    self.over.set()
                    raise EngineError("Previous audio worker did not close; refusing another call.")
            finally:
                self.mode = None
                self.hub.running, self.hub.stop_task = list, lambda id_: False
                desk.close()
                relay.retire()
                close(relay.window)

    def run(self) -> None:
        threading.Thread(target=self.watch, daemon=True).start()
        while self.alive():
            self.hub.changed.clear()
            # Never retain a previous harness window/status across a route start.
            # run_call installs the real Codex callbacks only after its guarded setup.
            self.hub.show_window = lambda: False
            self.hub.codex_window_status = lambda: {"available": False, "reason": "Codex call is not ready."}
            choice = settings.load()
            self.call_session_open = False
            harness = choice["harness"]
            self.companion_only = harness == "companion"
            if self.companion_only:
                # Close only resources owned by the preceding Mark3 call. The
                # existing Bubble, local Study watch/timer and dashboard stay alive.
                if self.call and self.mode is self.call:
                    self.call.quit()
                self.mode, self.calling = None, False
                self.loaded.clear()
                self.hub.active = "companion"
                self.hub.close()
                self.hub.show_window = lambda: False
                self.show("muted", "Companion only - no microphone or account")
                while self.same():
                    self.hub.changed.wait(0.5)
                continue
            model = self.hub.active = ("codex-native-voice" if harness == "codex_voice" else "codex-native" if harness == "codex" else settings.CALL if harness == "claude" else self.hub.best(call=False) or choice["model"])
            self.calling = harness == "claude"
            if os.environ.get("TINTIN_MARK3_AUDIO_TEST") != "1":
                self.mode = None
                self.show("muted", "Mark 3 preview: microphone off")
                # Stay in this state until a real change, rather than relayout the tile twice a second.
                while self.same():
                    self.hub.changed.wait(0.5)
                continue
            try:
                if harness == "codex_voice":
                    from native_codex_voice import run_call
                    run_call(self, choice)
                    continue
                from audio.local_audio import EndpointChoiceRequired, set_endpoint_preferences, validate_endpoint_preferences
                set_endpoint_preferences(choice.get("input_device", ""), choice.get("output_device", ""))
                if harness in ("opencode", "codex"):
                    try:
                        validate_endpoint_preferences()
                    except EndpointChoiceRequired as e:
                        self.mode = None
                        self.hub.refresh_audio()
                        self.hub.audio_status = f"Choose the {e.direction} device in the Voice panel before starting a call."
                        self.show("muted", self.hub.audio_status)
                        self.clicks.append("dashboard")
                        while self.same():
                            self.hub.changed.wait(0.5)
                        continue
                if harness == "codex":
                    from codex_call import run_call
                    run_call(self, choice)
                elif harness == "claude":
                    self.with_call(choice)
                elif model != settings.CALL:
                    self.with_model(choice, model)
                else:
                    self.show("muted", "Choose an OpenCode model in the dashboard")
                if self.same():  # ended by itself, for example without a microphone
                    self.hub.changed.wait(5)
            except Exception as e:
                L.log(f"{model} failed: {type(e).__name__}: {e}")
                self.mode = None
                if harness == "opencode" and isinstance(e, EngineError) and self.hub.engine and not self.calling and (t := self.hub.tired("brain", model, {"message": str(e)})) and t.kind != "offline" and self.hub.best():
                    continue
                self.show("error", "This model does not work now. Open the dashboard." if not self.calling else "I could not start")
                rests = bool(self.hub.rest.until(model, time.time()))
                while self.same() and not (harness == "opencode" and (first := self.hub.best(call=False)) and (first != model or rests)):  # until the owner changes something or a model is back
                    time.sleep(0.2)
        if self.call:
            self.call.quit()
        self.dash.close()
        self.web.close()
        self.hub.close()
        self.dot.close()


def open_window(engine, session: str, *, visible: bool = False) -> subprocess.Popen:
    """The actual relay session; initial standby stays minimized; replacement in an active call stays visible."""
    # SW_SHOWNOACTIVATE=4; avoid stealing focus on automatic model/session replacement.
    info = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=4 if visible else 7)
    return subprocess.Popen(["conhost.exe", str(PROGRAM), "--server", engine.url, "--session", session], cwd=WORK, env={**engine.without_keys(), "OPENCODE_SERVER_PASSWORD": engine.password}, startupinfo=info, creationflags=subprocess.CREATE_NEW_CONSOLE)


def children(p: subprocess.Popen) -> list:
    import psutil
    try:
        return psutil.Process(p.pid).children(recursive=True) if p.poll() is None else []
    except psutil.Error:
        return []


def show(window: subprocess.Popen) -> bool:
    import sys
    try:
        return any(subprocess.run([sys.executable, str(HERE / "listener.py"), "--show", str(c.pid)],
                                  creationflags=subprocess.CREATE_NO_WINDOW, timeout=1.5).returncode == 0
                   for c in children(window)[:1])
    except (OSError, subprocess.TimeoutExpired):
        return False  # an unseen or stalled console was not successfully shown


def close(window: subprocess.Popen) -> None:
    import psutil
    for c in children(window):
        try:
            c.kill()
        except psutil.Error:
            pass
    if window.poll() is None:
        window.kill()


def run() -> None:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = ctypes.c_void_p
    keep = k.CreateMutexW(None, False, "tintin-mark3-listener")  # noqa: F841  held until the program ends
    first = ctypes.get_last_error() != 183
    ring = ctypes.c_void_p(k.CreateEventW(None, False, False, "tintin-mark3-dashboard"))
    if not first:  # a second click on the icon opens the dashboard of the running Jarvis
        k.SetEvent(ring)
        return
    L.log("start")
    write_rules()
    lending.clear()
    p = Program()

    def bell() -> None:
        while p.alive():
            if k.WaitForSingleObject(ring, 500) == 0:
                p.clicks.append("dashboard")
    threading.Thread(target=bell, daemon=True).start()

    def escape() -> None:
        """Esc twice stops the task. Only looks at that one key, and only during a task: a listener for all keys in this busy program could slow down the keyboard."""
        twice = Twice()
        while p.alive():
            time.sleep(0.03)
            if twice(p.busy() and bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000), time.monotonic()):
                p.clicks.append("stop")
    threading.Thread(target=escape, daemon=True).start()
    p.show("loading", "Getting ready")
    p.clicks.append("dashboard")  # the owner wants to see it at once (25 Dec)
    p.run()
    L.log("end")
    os._exit(0)  # a library thread must not keep a Jarvis without a dot alive
