"""Talking with any model: hears a sentence on this PC, hands the text to the engine, shows the steps on the dot and speaks the answer.

Questions about risky steps come from `guard.py`. Only an answer to a question that was heard to its end counts. Silence, noise and "stop" are no yes.
"""
from __future__ import annotations

import queue
import re
import secrets
import threading
import time
from agent.pointer import signal
from pathlib import Path
from typing import Callable

import private
import slots
from audio.ears import FILLERS, is_stop_call
from engine import WORK, EngineError
from guard import Question
from tasks import ALL, Crew, Task, plain, titled
from audio.voice import speakable
import live_context as live

YES = {"yes", "yes please", "yes go ahead", "go ahead", "ja", "ja bitte"}
# replies to a question that are no new command: in a call, anything else said to an open question is queued
BARE_REPLIES = YES | {"no", "no thanks", "no thank you", "nope", "nein", "cancel", "stop", "yeah", "yep", "sure", "ok", "okay", "correct"}
W1 = ["amber", "silver", "copper", "violet", "crimson", "golden", "frozen", "quiet", "rapid", "hollow", "velvet", "northern"]
W2 = ["falcon", "river", "lantern", "garden", "meadow", "comet", "anchor", "tiger", "canyon", "orchid", "glacier", "piano"]
STEPS = {"read": "Reading {}", "write": "Writing {}", "edit": "Changing {}", "patch": "Changing files", "glob": "Looking for files", "grep": "Searching in files", "webfetch": "Reading a web page",
         "websearch": "Searching the web", "subagent": "A helper is working"}
SLOW_S = 12  # say something when nothing was heard for this long
STEER_S = 2  # a change can cross the end of the task on its way


class Stopped(Exception):
    pass


def norm(s: str | None) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (s or "").lower()).split())


def finished(text: str, start: int) -> int:
    """Up to where whole sentences are written. Code waits for its end, a number like "1." is no sentence."""
    if text.count("```") % 2 or "`" in text[start:] and text[start:].count("`") % 2:
        return start
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s+\S)", text[start:]) if len(text[start:start + m.end()].split()) >= 3 and not re.search(r"(?:^|\s)(?:\d+|[A-Za-z]|e\.g|i\.e|etc|Mr|Mrs|Dr|approx|ca|z\.B)\.$", text[start:start + m.end()])]
    return start + ends[-1] if ends else start


def describe(tool: str, data: dict) -> str:
    if tool == "shell":
        return str(data.get("description") or "Running a command")[:120]
    return STEPS.get(tool, "Working on it").format(Path(str(data.get("path") or data.get("filePath") or "a file")).name)


class Conversation:
    def __init__(self, ears, voice, engine, session: str, show: Callable[..., None], visible: Callable[[], bool] = lambda: True, speak: bool = True):
        self.ears, self.voice, self.engine, self.session, self.show, self.visible = ears, voice, engine, session, show, visible
        self.muted, self.quiet, self.quit, self.stopped = threading.Event(), not speak, threading.Event(), threading.Event()
        self.clicked: str | None = None
        self.phrase, self.asking = "", False  # while a question is open nothing else may take its place on the dot
        self.timer: threading.Timer | None = None
        self.tools: dict[str, str] = {}
        self.said, self.error, self.ended, self.working, self.began = "", "", threading.Event(), False, 0.0
        self.log: Callable[[str], None] = lambda text: None
        self.note: Callable[[list[str], float, str], None] = lambda steps, seconds, end: None  # what was done, never what was said
        self.steps: list[str] = []
        self.recall: Callable[[str], str] = lambda said: ""  # notes for the model
        self.diary: Callable[..., None] = lambda said, answer, result, first_s, total_s, tools: None
        self.used, self.first, self.refused = [], 0.0, False
        self.hearing = threading.Lock()
        self.local = None  # local_commands: simple commands that need no model
        self.study_action: Callable[[str], str | None] = lambda _said: None
        self.kitten_action = lambda _name: False  # visual-only commands use the existing Bubble
        self.kitten_available = lambda: False
        self.live_context = lambda: ""
        self._visual_ticket, self._visual_action = None, None
        self._visual_segments = self._visual_starts = 0
        self._visual_blocked = False
        self._control_rejected = False
        self._last_text_key, self._text_segment = None, 0
        self._reply_key = None
        self.told = False  # the model knows about private mode
        self.begin: Callable[[private.Only | None], None] = self.keep_to  # the program looks first whether it can begin now
        self.orders: list[str] = []  # what was asked for in this exchange, with changes on the way
        self.steered, self.due = False, 0.0  # due: until then an end can be the one before my last message
        self.part, self.spoken = "", 0  # the text that is being written now, and how much of it was given to the voice
        self.ready: queue.Queue[tuple[str, str]] = queue.Queue()  # (to say, to show)
        self.interjected = False  # the owner spoke in between: the rest of this answer is only shown
        # another model goes on, see relay.py
        self.before: Callable[[str, bool], bool] = lambda said, new: True  # right before a sentence goes to the model
        self.failed: Callable[[dict], str] = lambda error: ""  # "next": another model is ready. "told": none is, and the owner knows it. "": an ordinary error
        self.allowed: Callable[[Task | None], bool] = lambda task=None: True  # asked again at the moment when something is sent
        self.handover, self.failure = "", {}  # what the new model is told; what the engine reported
        self.running: set[str] = set()  # steps on their way
        self.alive, self.patience = 0.0, 0.0  # the last sign of life, and how long to wait for the next one. 0 = for ever
        self.idle = time.monotonic()  # since when nothing is asked. 0 = in the middle of an exchange
        self.crew: Crew | None = None  # further tasks at the same time, see tasks.py
        self.asker: threading.Event | None = None  # set when the task that is asking now was stopped
        self.dropped, self.talking, self.asked_at = False, False, -9.0  # only this exchange was stopped; an exchange runs; end of the last question
        ears.on_wake, ears.on_stop, ears.on_lost, ears.on_sound = self.woken, self.halt, self.deaf, self.sound
        ears.speaking, ears.busy = voice.speaking, lambda: self.working or bool(self.crew) and self.crew.busy()
        ears.one_stop = lambda said, whole: bool(self.crew) and self.crew.one_stop(said, whole)

    # --- called from other threads --------------------------------------------
    def event(self, kind: str, data: dict) -> None:
        """What the engine reports about this conversation. The model can also be spoken to in the command window."""
        if data.get("sessionID") != self.session:
            return
        self.alive = time.monotonic()
        if self._visual_ticket and kind.startswith("session.tool."):
            self._visual_blocked = True
        if kind == "session.execution.started":
            if self._visual_ticket:
                self._visual_starts += 1
                self._visual_blocked |= self._visual_starts != 1
            self.said, self.error, self.working, self.steps, self.began = "", "", True, [], time.monotonic()
            self.failure = {}
            self.running.clear()
            self.part, self.spoken, self.due = "", 0, 0.0
            self._control_rejected = False
            self._last_text_key, self._text_segment = None, 0
            self.ended.clear()
            self.progress("thinking", "Thinking")
        elif kind == "session.text.started":
            if not self.working or self.ended.is_set():
                return
            self._text_segment += 1
            self.part, self.spoken = "", 0
            if self.steered:  # from here on it is about what the owner said last
                self.steered = self.interjected = False
        elif kind == "session.text.delta":
            if self.working and not self.ended.is_set():
                self.first = self.first or time.monotonic()
                # Provider deltas may be cumulative/replayed. Only the canonical
                # completed text from a successful execution reaches speech.
                self.part = str(data.get("delta") or "")[-1000:]
        elif kind == "session.tool.input.started":
            self.said = ""  # intermediate assistant commentary precedes the tool
            self.tools[str(data.get("id"))] = str(data.get("name") or "")
        elif kind == "session.tool.called":
            self.said = ""
            tool = self.tools.pop(str(data.get("id")), "")
            self.used.append(tool)
            self.running.add(str(data.get("id")))
            self.steps.append(describe(tool, data.get("input") or {}))
            self.progress("working", self.steps[-1])
        elif kind == "session.text.ended":
            if (not self.working or self.ended.is_set()
                    or data.get("role") not in (None, "assistant")
                    or data.get("channel") in ("analysis", "reasoning", "tool", "commentary")):
                return
            self.first = self.first or time.monotonic()
            whole = str(data.get("text") or "").strip()
            key = (data.get("id") or data.get("partID") or self._text_segment, whole)
            if not whole or key == self._last_text_key:
                return
            self._last_text_key = key
            if self._visual_ticket:
                self._visual_segments += 1
            if live.control(whole):
                action = live.parse(whole, self._visual_ticket)
                if action:
                    self._visual_action = action
                    self.said = "Kitten request proposed."
                else:
                    self._control_rejected = True
                    self.said = "No kitten command was sent. Please say the movement request directly."
            else:
                self.said = whole
            self.part, self.spoken = "", 0
        elif kind in ("session.tool.success", "session.tool.failed"):
            self.running.discard(str(data.get("id")))
        elif kind == "session.retry.scheduled":
            if slots.hopeless(data, time.time()):
                threading.Thread(target=self.give_up, args=(data["error"], self.session), daemon=True).start()
        elif kind.startswith("session.execution.") and self.working:
            if kind.endswith("succeeded"):
                self.failure = {}
                if self._control_rejected:
                    self.said = "No kitten command was sent. Please say the movement request directly."
                # Valid visual proposals are handled locally after this event;
                # no packet, tool text or partial model prose is queued.
                if self.said and not self._visual_action:
                    key = (self.session, self.said)
                    if key != self._reply_key:
                        self._reply_key = key
                        self.ready.put((live.audible(self.said), self.said))
            elif not self.failure:
                self.failure = data["error"] if isinstance(data.get("error"), dict) else {"message": kind}
            self.error = str(self.failure.get("message") or kind) if self.failure else ""
            self.working = False
            self.ended.set()
            self.note(self.steps, time.monotonic() - self.began, "Stopped" if self.stopped.is_set() or "interrupted" in kind else "Failed" if self.error else "Done")

    def give_up(self, error: dict, session: str) -> None:
        """The model would let the owner wait for long, so this is the end for it."""
        if not self.working or session != self.session:
            return
        self.failure = error
        try:
            self.engine.interrupt(session)
        except EngineError as e:
            self.log(f"model not stopped: {e}")
        self.event("session.execution.failed", {"sessionID": session, "error": error})

    def send(self, text: str, task: Task | None = None, *, expected_session=None, **more) -> None:
        """The only way to a model, also for the further tasks."""
        target_session = task.session if task else self.session
        if expected_session is not None and target_session != expected_session:
            raise EngineError("model session changed during local recall")
        if not self.allowed(task):
            if task:
                task.why = "Its model is not on your list any more."
            raise EngineError("this model is not on the list of the owner any more")
        if expected_session is not None and self.session != expected_session:
            raise EngineError("model session changed during local recall")
        self.engine.say(target_session, text, **more)

    def sit(self, session: str, patience: float) -> None:
        """Another model in the same conversation. What the old one still reports does not count any more."""
        self.session, self.patience = session, patience
        self.tools.clear()
        self.running.clear()

    def progress(self, kind: str, text: str) -> None:
        if not self.asking:
            self.show(kind, text)

    def woken(self) -> None:
        self.interjected = True
        self.voice.hush()
        self.show("listening")

    def halt(self) -> None:
        """Everything, all tasks at once."""
        self.stopped.set()
        self.voice.hush()
        if self.crew:
            self.crew.stop_all()
        self.ears.flush()  # what was asked for before the stop is off as well
        self.show("stopped")
        try:
            self.engine.interrupt(self.session)
        except EngineError as e:
            self.log(f"stop did not reach the model: {e}")
            self.show("error", "The model did not take the stop. Quit TinTin to be sure.")
        signal("stopped")

    def drop(self) -> None:
        """Ends only this exchange, the other tasks go on."""
        self.dropped, self.due = self.talking, 0.0  # a task that was typed in the command window has no exchange here
        while not self.ready.empty():
            self.ready.get_nowait()
        self.voice.hush()
        self.working = False
        self.ended.set()
        try:
            self.engine.interrupt(self.session)
        except EngineError as e:
            self.log(f"stop did not reach the model: {e}")
            self.show("error", "The model did not take the stop. Quit TinTin to be sure.")

    def rest(self) -> None:
        """What the dot shows when this exchange is over: further tasks may still run."""
        if self.crew and self.crew.busy():  # also muted: the dot keeps its Stop
            self.progress("working", ("Muted. " if self.muted.is_set() else "") + self.crew.short())
        elif self.muted.is_set():
            self.show("muted", "Muted")
        else:
            self.show("idle")

    def crew_changed(self) -> None:
        if not self.talking and not self.asking and not self.stopped.is_set():
            self.rest()

    def deaf(self, error: str) -> None:
        """Without ears nobody can say stop, so nothing may go on."""
        self.log(f"audio input failed: {error}")
        self.halt()
        self.show("error", f"I cannot hear you any more: {error}")
        self.quit.set()

    def sound(self, what: str, minutes: float = 0) -> None:
        """Mute closes the microphone, quiet only the voice. A running task goes on."""
        self.voice.hush()
        if self.timer:
            self.timer.cancel()  # an older "mute for five minutes" may not open the microphone later
            self.timer = None
        if what == "mute":
            self.muted.set()
            self.ears.forget()
            self.ears.answer(None)
            self.rest()
            if minutes:
                self.timer = threading.Timer(minutes * 60, self.sound, args=("wake",))
                self.timer.daemon = True
                self.timer.start()
        elif what == "quiet":
            self.quiet = True
            self.show("say", "I will be quiet and write instead.")
        else:
            self.quiet = False if what == "talk" else self.quiet
            self.muted.clear()
            self.rest()

    def click(self, name: str) -> None:
        if name in ("mute", "unmute"):
            self.sound("mute" if name == "mute" else "wake")
        elif name == "yes" and self.phrase:
            return  # only the two words, read aloud, confirm a critical step
        elif name in ("yes", "no", "cancel"):
            self.clicked = "yes" if name == "yes" else "no"
            self.voice.hush()
            self.ears.answer(self.clicked)
        elif name == "stop":
            self.halt()
            self.ears.answer(None)
        elif name in ("start", "tap") and not self.working:
            if self.muted.is_set():
                self.sound("wake")
            self.woken()
            self.ears.commands.put("")

    # --- questions ----------------------------------------------------------------
    def ask(self, q, again: bool, task: Task | None = None) -> bool:
        """The yes counts only for this task and this step: the answer is taken here, and nobody else can ask before it is over."""
        over = task.over if task else threading.Event()
        self.asking = True
        if task:
            self.crew.asks(task, True)
        with self.hearing:
            self.asking, self.asker = True, over  # a question before this one has just ended
            try:
                good = not over.is_set() and self.question(q, again, titled(task.name) if task else "") and not over.is_set()
                if not good:
                    signal("hide", task.slot if task else None)
                who = task if task and task is not self.crew.front else self
                who.refused |= not good
                return good
            finally:
                self.asking, self.asker, self.clicked, self.asked_at = False, None, None, time.monotonic()
                if task:
                    self.crew.asks(task, False)

    def question(self, q, again: bool, name: str = "") -> bool:
        """The guard's question. The second one, for critical steps, needs two words that are only shown, never spoken. The name of the task comes first."""
        q = q._replace(what=f"{name}: {q.what}") if name else q
        if again:
            self.phrase = f"{secrets.choice(W1)} {secrets.choice(W2)}"
            try:
                got = self.answer((f"{name}. " if name else "") + ("This cannot be taken back. " if q.step else "") + "To confirm, read the two words on the screen aloud.", q.what, 20)
                return norm(got) == self.phrase
            finally:
                self.phrase = ""
                self.show("thinking", "Thinking")
        what, reason = q.what, q.reason
        spoken = what if len(what) < 160 else (f"{name}: " if name else "") + (q.short or "May I do the step that is shown on the screen?")
        good = norm(self.answer(f"{spoken} Yes or no?", what, 15, reason)) in YES
        self.show("thinking", "Thinking")
        return good

    def answer(self, spoken: str, shown: str, seconds: float, reason: str = "") -> str | None:
        def put() -> None:
            aloud = not self.muted.is_set()
            extra = {"seconds": seconds + (1 + len(speakable(spoken)) / 13 if aloud else 15), "voice": aloud}
            self.show("phrase", shown, phrase=self.phrase, **extra) if self.phrase else self.show("ask", shown, reason=reason, **extra)
        put()
        self.clicked = None  # only now: a click on the question before this one can no longer arrive, see Bubble._event
        echo = 1.5 if self.quiet and time.monotonic() - self.asked_at < 3 else 0.3  # nobody heard this question, a late yes may be for the one before
        for _ in range(2):  # "Hey Jarvis" in the middle of the question: ask it once more
            if self.muted.is_set():  # only a click can answer now
                end = time.monotonic() + seconds + 15
                while self.visible() and not self.clicked and time.monotonic() < end and not self.called_off() and not self.stopped.wait(0.05):
                    pass
                return None if self.called_off() else self.clicked
            heard = self.visible() if self.quiet else self.voice.say(spoken, True)
            if self.called_off() or self.clicked:
                return None if self.called_off() else self.clicked
            if heard and not self.muted.is_set():
                self.stopped.wait(echo)  # the room still echoes my own voice
                got = self.ears.listen(seconds, self.interrupted)
                if self.called_off():
                    return None
                if got and private.order(got) is not None:  # no answer, but it may not get lost
                    self.later(got)
                    return None
                if got and self.crew and self.crew.busy() and is_stop_call(got, True):  # "stop the letter" is no answer
                    self.crew.one_stop(got, True) or self.halt()
                    return None
                if self.clicked or not self.muted.is_set():
                    return self.clicked or got  # a click counts more than what the room said
            put()
        return None

    def later(self, said: str) -> None:
        try:
            self.ears.commands.put_nowait(said)
        except queue.Full:
            getattr(self.ears, "on_overflow", lambda: None)()

    def interrupted(self) -> bool:
        return bool(self.called_off() or self.clicked or self.muted.is_set())

    def called_off(self) -> bool:
        """Everything was stopped, or the task that is asking."""
        return self.stopped.is_set() or bool(self.asker and self.asker.is_set())

    # --- the main thread -------------------------------------------------------------
    def say(self, text: str, shown: str = "") -> None:
        self.progress("say", re.sub(r"\*\*|__|`|^#+\s*", "", shown or text, flags=re.M))
        if self.interjected:
            return
        if not self.muted.is_set() and not self.quiet:
            self.voice.say(text, True)
        else:
            self.stopped.wait(min(6, 1 + len(text) / 25))  # time to read

    def aloud(self, *text: str) -> None:
        """Never on top of a question of the lock: that one waits until this was said, or this waits for the answer."""
        with self.hearing:
            if not self.stopped.is_set() and not self.dropped:
                self.say(*text)

    def hear(self, seconds: float) -> str:
        if self.muted.is_set() or self.stopped.wait(0.3):
            return ""
        with self.hearing:  # one at a time: a sentence for the model is never taken as the answer to a question
            self.clicked = None
            self.show("listening")
            return self.ears.listen(seconds, self.hear_interrupted) or ""

    def hear_interrupted(self) -> bool:
        return self.interrupted()

    def before_turn(self, said, new):
        return self.before(said, new)

    def can_send_turn(self):
        return True

    def wait_for_model_question(self):
        return True

    def start_turn(self):
        self.stopped.clear()
        return True

    def turn(self, said: str, new: bool = True) -> None:
        """One exchange. A question of the model is answered without the name. new=False: an unfinished task of another model."""
        if not self.start_turn():
            return
        self.talking = True
        try:
            self.rounds(said, new)
        finally:
            self.over()
            self.talking = self.dropped = False
            self._visual_ticket = self._visual_action = None

    def over(self) -> None:
        """This exchange has ended: its windows are free for the other tasks."""
        if self.crew:
            self.crew.finish("stopped" if self.stopped.is_set() or self.dropped else "failed" if self.error else "done")

    def rounds(self, said: str, new: bool) -> None:
        """The order, what the model asks back, and another model that goes on."""
        self.dropped = False
        if not said:
            said = self.hear(8)
        # Owner-confirmed exact browser-name misrecognition, not general word replacement.
        if said:
            said = re.sub(r"\bcomment browser\b", "Comet browser", said, flags=re.I)
        if new and (self.ordered(said) or self.about_tasks(said, True) or self.locally(said)):
            return self.rest()
        while said and not (self.stopped.is_set() or self.dropped or self.quit.is_set()):
            if self.crew:
                self.crew.begin(said)
            self.show("heard", said)
            self.interjected = self.steered = False
            self.orders, self.due = [said], 0.0
            self.ended.clear()
            while not self.ready.empty():  # left over from a stopped answer
                self.ready.get_nowait()
            if not self.before_turn(said, new):
                break
            direct_owner = new
            new = False
            preface = self.rule(), self.crew and self.crew.beside(), self.handover
            recall_session = self.session
            notes = self.recall(said)
            if self.session != recall_session:
                notes = ""
            self._reply_key = None
            self._visual_action = None
            self._visual_segments = self._visual_starts = 0
            self._visual_blocked = False
            self._visual_ticket = live.offer(said, self.session, direct_owner and not notes
                and not any(preface) and not private.load() and self.kitten_available())
            text = "\n\n".join(filter(None, (*preface, self.live_context(),
                        live.instruction(self._visual_ticket), notes, said)))
            if self.stopped.is_set() or self.dropped or not self.can_send_turn():  # while notes were looked up
                break
            self.said, self.used, self.first, self.refused, self.failure = "", [], 0.0, False, {}
            began = self.alive = time.monotonic()
            self.working = True
            try:
                if notes:
                    self.send(text, expected_session=recall_session)
                else:
                    self.send(text)
                self.handover = ""
            except EngineError as e:
                self.working = False
                self.log(f"model not reached: {e}")
                self.diary(said, "", "failed", None, time.monotonic() - began, [])
                if not self.can_send_turn():
                    break
                if (then := self.failed({"message": str(e)})) == "next":
                    continue
                if then:
                    break
                return self.show("error", "I cannot reach the model")
            self.stop_again()
            self.wait()
            followup = self.finish_visual(said)
            result = "stopped" if self.stopped.is_set() or self.dropped else "refused" if self.refused else "failed" if self.error or not self.said else "done"
            self.diary(" Then: ".join(self.orders), live.audible(self.said) if self.said else "", result, self.first - began if self.first else None, time.monotonic() - began, self.used)
            if self.stopped.is_set() or self.dropped:
                break
            if self.error or not self.said:
                self.log(f"model failed: {self.error or 'no answer'}")
                if (then := self.failed(self.failure)) == "next":
                    said = " Then: ".join(self.orders)
                    continue
                if then:
                    break
                self.say("The model did not answer. " + ("Its limit is used up." if re.search(r"limit|quota|429|credit", self.error, re.I) else "Please open the dashboard and test it."))
                break
            said = followup or (self.hear(8) if speakable(self.said).endswith("?") and not self.interjected and self.wait_for_model_question() else "")
            if followup:
                new = True  # unrelated answer to local clarification is a fresh owner request
            if self.ordered(said) or self.about_tasks(said):
                break
        self.over()
        self.rest()

    def finish_visual(self, said: str):
        ticket, proposed = self._visual_ticket, self._visual_action
        self._visual_ticket = self._visual_action = None
        if not proposed:
            return None
        action, clarify = proposed

        def permitted():
            return (ticket and ticket[:2] == (self.session, said)
                and self._visual_segments == self._visual_starts == 1 and not self._visual_blocked
                and not self._control_rejected and self.orders == [said]
                and self.ended.is_set() and not self.error and not self.stopped.is_set()
                and not self.dropped and not self.quit.is_set()
                and not self.muted.is_set() and not self.interjected and not self.asking
                and not private.load() and self.allowed() and self.kitten_available())

        if permitted() and clarify:
            # One locally scoped clarification: no model turn, persistent pending
            # state, approval shortcut, or reuse after mute/session change.
            self.say(live.clarification(action))
            answer = self.hear(8)
            affirmative = norm(answer) in {"yes", "yeah", "yep", "yes please", "correct", "that's right", "thats right", "sure"}
            if not affirmative:
                self.said = "No kitten command was sent."
                if answer and norm(answer) not in {"no", "no thanks", "nope", "cancel"} and permitted():
                    return answer
                return None

        sent = permitted() and self.kitten_action(action)
        self.said = live.ack(action) if sent else "No kitten command was sent."
        if not self.stopped.is_set() and not self.quit.is_set():
            self.say(self.said)
        return None

    def wait(self) -> None:
        """Speaks what is ready while the model goes on, until all of it was said."""
        told = time.monotonic()
        while not self.stopped.is_set() and not self.quit.is_set():
            over = self.ended.is_set()  # looked at first: what was written before the end is in the queue by now
            try:
                if self.asking and (self.crew or not over):  # the answer of the owner comes first, also the one for another task
                    self.stopped.wait(0.05)
                    continue
                self.aloud(*self.ready.get(timeout=0.02 if over else 0.05))
                told = time.monotonic() if told else told
                continue
            except queue.Empty:
                if over and time.monotonic() > self.due:
                    return
            if not over and not self.asking:
                self.steer()
                if self.patience and not self.running and time.monotonic() - self.alive > self.patience:
                    self.give_up({"type": "provider.timeout", "message": f"no sign of life for {self.patience:.0f} seconds"}, self.session)
                elif not self.part and self.ready.empty():
                    self.report()
            if told and not self.interjected and time.monotonic() - told > SLOW_S and not self.quiet and not self.muted.is_set() and not self.ears.window:
                told = 0.0  # once
                self.progress("working", "Still working on it.")

    def stop_again(self) -> None:
        """A stop that came while a message was on its way was too early for the model."""
        if self.stopped.is_set():
            self.halt()
        elif self.dropped:
            self.drop()

    def steer(self) -> None:
        """"Hey Jarvis, not the red one": what the owner says while a task runs goes into that task, not behind it."""
        try:
            more = self.ears.commands.get_nowait()
        except queue.Empty:
            return
        more = more or self.hear(8)
        if not more or self.stopped.is_set():
            return
        if self.ended.is_set():  # finished in the meantime: then it is a new task
            return self.ears.commands.put(more)
        if self.ordered(more) or self.about_tasks(more) or self.locally(more):  # beside the task
            return
        self.show("heard", more)
        while not self.ready.empty():
            self.ready.get_nowait()
        self._visual_blocked = True  # a changed request needs a new direct owner turn
        self.steered, self.due = True, time.monotonic() + STEER_S
        try:
            self.send(more, steer=True)
            self.orders.append(more)
            self.stop_again()
        except EngineError as e:
            self.log(f"change did not reach the model: {e}")
            self.due, self.interjected = 0.0, False
            self.say("The change did not reach the model.")

    # --- further tasks
    def about_tasks(self, said: str, new: bool = False) -> bool:
        """A further order, "stop the letter", "what are you doing": Jarvis' own program answers.
        new: said while nothing runs in this conversation. Then it is an ordinary order, unless all places are taken."""
        if not self.crew or not said or self.stopped.is_set():
            return False
        if ALL.fullmatch(plain(said)):
            self.halt()
            return True
        text = self.crew.hears(said) or (self.crew.accept(said) if new and self.crew.full() else None)
        if text is None:
            return False
        self.show("heard", said)
        self.interjected = False
        with self.hearing:  # not over a question
            self.say(text)
        return True

    def report(self) -> None:
        """Results of the other tasks, one after the other, and never over an open question."""
        while self.crew and not self.asking and not self.dropped and self.ears.commands.empty() and not self.quit.is_set() and (news := self.crew.next_news()):
            task, text = news
            self.interjected = False
            self.aloud(text)
            if not task or not speakable(text).endswith("?") or self.interjected or task.over.is_set():
                continue
            said = self.hear(8)
            if said and not self.ordered(said) and not self.about_tasks(said):
                self.show("heard", said)
                self.crew.answer(task, said)
        if not self.talking and not self.asking and not self.stopped.is_set():
            self.rest()

    # --- private mode
    def rule(self) -> str:
        """What the model is told about it."""
        if only := private.load():
            self.told = True
            return private.line(only)
        was, self.told = self.told, False
        return private.OVER if was else ""

    def keep_to(self, only: private.Only | None) -> None:
        """None: everywhere. What was started before could still reach other programs, so it ends."""
        private.save(only)
        if only:
            self.halt()
            self.engine.end_commands(WORK)

    def ordered(self, said: str) -> bool:
        """"Work only in Word" and "work everywhere again" never go to a model."""
        what = private.order(said) if said and not self.stopped.is_set() else None
        if what is None:
            return False
        self.show("heard", said)
        self.interjected, now = False, private.load()
        try:
            only = private.find(*what) if what else None
            if now == only:
                text = f"I already work only in {now.name}." if now else "I work everywhere."
            elif now and not self.sure(only):
                text = f"I still work only in {now.name}."
            else:
                self.begin(only)
                text = f"From now on I work only in {only.name}." if only else "I work everywhere again."
        except private.Unclear as e:
            text = f"{e} Nothing was changed."
        except Exception as e:
            self.log(f"private mode: {type(e).__name__}: {e}")
            now = private.load()
            text = f"I work only in {now.name}, but something from before may still run." if now else "That did not work. Private mode is off."
        self.say(text)
        return True

    def sure(self, only: private.Only | None) -> bool:
        """A video or a text that is read aloud on this PC can say the name and the sentence too. The two words are only on the dot."""
        before = self.refused
        good = self.ask(Question(f"Work only in {only.name}?" if only else "End private mode?", "", None), True)
        self.refused = before
        return good

    def locally(self, said: str) -> bool:
        """A simple command is done at once and never sent to the model."""
        # Only exact owner visual commands, never generated model text or background tasks.
        phrase = norm(live.direct_words(said or ""))
        action = {"recall": "recall", "recall kitten": "recall", "go home": "recall", "come home": "recall",
                  "go for a walk": "stroll", "go for a stroll": "stroll", "stroll": "stroll", "take a stroll": "stroll",
                  "idle": "idle", "stop strolling": "idle", "close kitten": "close", "close cat": "close"}.get(phrase)
        if action and not live.quoted(said) and not self.stopped.is_set():
            self.show("heard", said)
            self.interjected = False
            self.say(live.ack(action) if self.kitten_action(action) else "The kitten is not available.")
            return True
        if said and not live.quoted(said) and not self.stopped.is_set():
            reply = self.study_action(said)
            if reply is not None:
                self.show("heard", said)
                self.interjected = False
                self.say(reply)
                return True
        step = self.local.match(said) if said and self.local and not self.stopped.is_set() else None
        if not step:
            return False
        self.show("heard", said)
        self.interjected = False
        try:
            text = self.local.run(step, self.local.hands())
        except Exception as e:  # the reason is short
            self.log(f"local command failed: {type(e).__name__}: {e}")
            text = str(e) if type(e).__name__ == "Refused" else "That did not work."
        if not self.stopped.is_set():
            self.say(text)
        return True

    def run(self, unfinished: str = "") -> None:
        if unfinished:
            self.exchange(unfinished, False)
        while not self.quit.is_set() and not self.ears.done.is_set():
            try:
                said = self.ears.commands.get(timeout=0.2)
            except queue.Empty:
                if self.crew and not self.crew.news.empty():
                    self.report()
                continue
            self.exchange(said)

    def exchange(self, said: str, new: bool = True) -> None:
        self.idle = 0.0
        try:
            self.turn(said, new)
        except Exception as e:  # one failed exchange must not end Jarvis
            self.working = False
            self.log(f"exchange failed: {type(e).__name__}: {e}")
            self.show("error", "That did not work")
        finally:
            self.idle = time.monotonic()

class CallConversation(Conversation):
    """Call mode: completed owner utterances queue behind one active model turn.

    Existing Ears.commands is the only FIFO; no steering/replaying a task.
    """
    can_open: Callable[[], bool] = lambda self: True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ears.on_end_call = self.end_call
        self.ears.on_stop_task = self.stop_task
        self._stopping = False  # the engine has not yet reported the end of a task that was stopped
        self.ears.on_overflow = lambda: self.progress("working", "Follow-up queue full; please repeat later.")
        self._continuation_session = None
        self._last_queue_count = 0
        self._cleared = ""

    def answer(self, spoken: str, shown: str, seconds: float, reason: str = "") -> str | None:
        """What is not a bare reply may be the next instruction: it is queued. It still approves nothing."""
        got = super().answer(spoken, shown, seconds, reason)
        words = norm(got).split()
        near_miss = len(words) <= 3 and set(words) & set(self.phrase.split())  # of the two words on the screen
        if words and norm(got) not in BARE_REPLIES and not set(words) <= FILLERS and not near_miss:
            self.later(got)
        return got

    def click(self, name: str) -> None:
        if name in {"start", "tap", "unmute"}:
            if self.can_open() and not self.quit.is_set():
                self.stopped.clear()
                super().sound("wake")
        else:
            super().click(name)

    def sound(self, what: str, minutes: float = 0) -> None:
        # Never reopen the microphone by a timer or when another voice app ends.
        if what == "hush":
            self.voice.hush()  # current audio only; preserve tasks, queue, mic and approvals
            return
        if what in {"mute", "quiet"}:
            super().sound(what)
            if what == "mute":
                self.ears.flush()
                self._last_queue_count = 0

    def halt(self) -> None:
        super().halt()
        self.sound("mute")

    def stop_task(self) -> None:
        """A spoken stop while a task runs: the tasks end, the call stays open and what was queued still runs."""
        self._stopping = True
        if self.crew:
            self.crew.stop_all()
        super().drop()  # not self.drop(): that one clears the queue
        self.show("stopped")
        signal("stopped")

    def event(self, kind: str, data: dict) -> None:
        if data.get("sessionID") == self.session:
            if kind == "session.execution.started":
                self._stopping = False
            elif kind == "session.execution.interrupted" and self._stopping:
                self._stopping = False  # it belongs to the stopped task, not to the next command
                return
        super().event(kind, data)

    def drop(self) -> None:
        if count := self.ears.commands.qsize():
            self._cleared = f"{count} follow-up(s) cleared by stop."
            self.progress("error", self._cleared)
        self.ears.flush()
        super().drop()

    def rest(self) -> None:
        if self._cleared and not self.asking:  # once more: the end of the exchange would hide it at once
            self.show("error", self._cleared)
            self._cleared = ""
        else:
            super().rest()

    def end_call(self) -> None:
        self.quit.set()
        self.stopped.set()
        self.sound("mute")
        self.ears.answer(None)
        self.halt()

    def sit(self, session, patience):
        if self.session and self.session != session:
            if self.followup_waiting():
                self.ears.flush()
                self.progress("working", "Session changed; queued follow-ups were cleared. Please repeat them.")
        super().sit(session, patience)

    def start_turn(self):
        return not (self.quit.is_set() or self.stopped.is_set() or self.muted.is_set())

    def can_send_turn(self):
        return self.start_turn()

    def before_turn(self, said, new):
        if not self.start_turn():
            return False
        same = self._continuation_session
        if same is None:
            return super().before_turn(said, new)
        # Keep relay's existing conversation and append the owner instruction.
        if self.session != same or not self.allowed():
            self.progress("error", "The earlier session is unavailable. Please repeat the follow-up.")
            return False
        ready = self.before(said, False)
        if self.session != same:
            self.ears.flush()
            self.progress("error", "Session changed; queued follow-up was not sent. Please repeat it.")
            return False
        return ready

    def send(self, text, task=None, *, expected_session=None, **more):
        if task is None:
            if not self.start_turn():
                raise EngineError("Call muted or ended before the queued prompt was sent.")
            if self._continuation_session is not None:
                expected_session = self._continuation_session
        return super().send(text, task, expected_session=expected_session, **more)

    def wait_for_model_question(self):
        # Ordinary model questions are answered by the next complete FIFO turn,
        # not a window that mistakes an unrelated instruction for approval.
        return False

    def followup_waiting(self):
        return not self.ears.commands.empty()

    def hear_interrupted(self):
        return super().hear_interrupted() or self.quit.is_set() or self.followup_waiting()

    def steer(self):
        # The current turn must finish before the next accepted prompt. Do not
        # consume the FIFO here or use provider-specific midturn steering.
        count = self.ears.commands.qsize()
        if count != self._last_queue_count:
            self._last_queue_count = count
            if count:
                self.progress("working", f"Current task continuing; {count} follow-up(s) queued.")

    def run(self, unfinished: str = "") -> None:
        previous_session = None
        try:
            while not self.quit.is_set() and not self.ears.done.is_set():
                if self.muted.is_set() or self.stopped.is_set():
                    self.ears.flush()
                    self.quit.wait(0.1)
                    continue
                try:
                    said = self.ears.commands.get(timeout=0.1)
                except queue.Empty:
                    continue
                if said and not self.quit.is_set() and not self.muted.is_set() and not self.stopped.is_set():
                    self._continuation_session = self.session if previous_session == self.session else None
                    self._last_queue_count = self.ears.commands.qsize()
                    self._cleared = ""
                    self.exchange(said)
                    previous_session = self.session
        finally:
            self._continuation_session = None
            self.ears.flush()
