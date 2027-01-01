"""Listening: wake word, recording until silence, speech to text. Everything here runs on this PC; sound is never stored or sent."""
from __future__ import annotations

import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Callable, Iterable

import numpy as np

from audio.voice import speakable

RATE, FRAME = 16000, 1280  # 80 ms
FRAME_S = FRAME / RATE
WAKE_AT, SPEECH_AT = 0.5, 0.5
SILENCE_S, START_S, MAX_S = 1.5, 5.0, 60.0  # the pause that ends a sentence can be changed in the dashboard
EARLY_S, COMPLETE_S = 0.5, 1.1  # after this much silence the words are turned into text already; a clearly complete sentence ends after the second one
BUSY_MAX_S = 10.0  # while a task runs, a call ends sooner, so that music in the room cannot hold back a stop
PEEK_S = 1.2  # while a task runs, a call is checked for "stop" this often before it is finished
PAUSE_S = 0.24  # an answer starts after a pause; the end of somebody else's sentence is no answer
CALL_SILENCE_S, CALL_EARLY_S, CALL_THINK_S = 2.0, .8, 4.0
FRAGMENT_S, FRAGMENT_CHARS, CALL_QUEUE = 20.0, 3000, 8
BARGE_S, BARGE_PREROLL = 0.6, 12  # this much speech without a gap interrupts my own voice; frames kept from before that moment
ECHO_SHARE = 0.6  # so much of what was heard is what I was saying: it is my own voice from the loudspeaker
FILLERS = {"um", "uh", "erm", "er", "hmm", "mm", "mhm", "ah"}
CALL_OPEN_END = {"and","or","but","because","so","then","the","a","an","to","of","in","on","at","for","from","with","by","if","when","which","whether","my","your","his","her","our","their","into","about","called","named","containing","titled","saying","says","without","until","between","need","want","would","could","should"}
HOLD = re.compile(r"(?:^|\s)(?:hold on(?: a second| for a moment)?|wait a second|wait a moment|one moment|let me think)(?:[.!?, ]|$)*$", re.I)
END_CALLS = {"end call", "end the call", "end this call", "hang up", "hangup", "hang up the call", "stop the call", "disconnect the call", "bye", "bye bye", "byebye", "goodbye", "good bye"}
CALL_HUSH = {"stop talking", "stop speaking", "stop reading", "please stop talking", "please stop speaking", "stop talking please", "stop speaking please"}
CALL_CANCEL = {"cancel task", "cancel the task", "cancel this task", "cancel current task", "cancel the current task", "please cancel the task"}

NAME = r"tin\s*tin|jarvis|jervis|harvis|jarvi|javis|jarvas|garvis|charvis"
NAME_LIKE = r"harvest|harvey|travis|service|jervais|carvers"  # real words: only dropped after "hey" or before a comma or full stop
WAKE_WORDS = re.compile(rf"^\W*(?:(?:hey|hi|okay|ok|a|hay)\W+)?(?:{NAME})\b\W*|^\W*(?:hey|hi|okay|ok|hay)\W+(?:{NAME_LIKE})\b\W*|^\W*(?:{NAME_LIKE})\s*[,.!?]\W*", re.I)
CALL_STOP_TASK = CALL_CANCEL | {"stop the task", "stop this task", "stop the current task", "please stop the task"}  # only while a task runs
STOP_WORDS = {"stop", "stop it", "stop that", "stop now", "cancel", "cancel that", "halt", "abort", "stopp", "please stop"}
STOPPERS, NOT = {"stop", "stopp", "cancel", "halt", "abort"}, {"dont", "never", "not"}
_MIN = r"(?: for (?P<n>\d+|an?|one|two|three|five|ten|fifteen|twenty|thirty|half an) (?P<unit>minutes?|hours?|hour))?"
MUTE = re.compile(rf"^(?:please )?(?:mute|mute yourself|mute everything|go to sleep|sleep|sleep mode|go to sleep mode|stop listening|(?:(?:turn|switch) off|stop|close|mute|disable|shut off) (?:the |your )?(?:microphone|mic|audio)|(?:turn|switch) (?:the |your )?(?:microphone|mic|audio) off|(?:microphone|mic) off|privacy please){_MIN}(?: please| now)?$")
QUIET = re.compile(r"^(?:please )?(?:be quiet|quiet|silence|be silent|stop talking|voice off|dont talk|do not talk)(?: please| now)?$")
TALK = re.compile(r"^(?:please )?(?:unmute|voice on|talk again|speak again|you can (?:talk|speak)(?: again)?|start talking)(?: please| now)?$")
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "half an": 0.5}
OPEN_END = {"and", "or", "but", "because", "so", "then", "the", "a", "an", "to", "of", "in", "on", "at", "for", "from", "with", "my", "your", "his", "her", "this", "that", "if", "when", "which", "who", "is", "are", "called", "named", "into", "about",
            "saying", "say", "says", "containing", "contains", "titled", "between", "without", "until", "please", "also", "like", "um", "uh", "und", "oder", "aber", "der", "die", "das", "mit", "zu"}  # nobody ends a sentence with these
BARE = {"yes", "no", "yes please", "no thanks", "ja", "nein", "okay", "ok"}  # without a question these mean nothing


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", "", text.lower()).split()


def quoted_control(text: str) -> bool:
    scope = text.translate(str.maketrans({chr(0x2018): "'", chr(0x2019): "'", chr(0x201C): '"', chr(0x201D): '"'}))
    return '"' in scope or bool(re.search(r"(?<!\w)'|'(?!\w)", scope))


def is_end_call(text: str) -> bool:
    if quoted_control(text):
        return False
    words=_words(text)
    if words and words[0]=="please":
        words=words[1:]
    if words and words[-1]=="please":
        words=words[:-1]
    return " ".join(words) in END_CALLS


def call_piece(text: str) -> tuple[str, bool]:
    """Only explicit pause words at the end hold the instruction (never a task themselves)."""
    if " ".join(_words(text)) in ("wait","please wait","wait please"):
        return "",True
    match=HOLD.search(text.strip())
    if match:
        return text.strip()[:match.start()].rstrip(" ,.!?"), True
    return text.strip(), False


def incomplete_call(text: str) -> bool:
    piece,hold=call_piece(text)
    words=_words(piece)
    if len(words)>1 and words[-1]=="please":
        words=words[:-1]
    dangling_request=len(words)<=3 and words and words[0] in ("can","could","would","will","may") and words[-1]=="you"
    return hold or not words or dangling_request or all(w in FILLERS for w in words) or words[-1] in (CALL_OPEN_END | FILLERS)


def sound_command(text: str) -> tuple[str, float] | None:
    """("mute" | "quiet" | "talk", minutes) for commands about Jarvis's own ears and voice. "Mute the video" is not one."""
    t = " ".join(_words(text))
    if m := MUTE.match(t):
        n = m["n"]
        return "mute", (float(n) if n and n.isdigit() else NUMBERS.get(n or "", 0)) * (60 if (m["unit"] or "").startswith("hour") else 1)
    return ("quiet", 0) if QUIET.match(t) else ("talk", 0) if TALK.match(t) else None


def after_name(text: str) -> str:
    """The recording begins a little before the name, so it can start with the end of another sentence."""
    found = list(re.finditer(rf"\b(?:hey|hi|okay|ok|hay)\W+(?:{NAME}|{NAME_LIKE})\b\W*", text, re.I))
    return text[found[-1].end():] if found else text


def clean(text: str) -> str:
    return WAKE_WORDS.sub("", " ".join(text.split()), count=1).strip()


def complete(text: str) -> bool:
    """Sounds like a finished sentence: long enough, an end mark, and no word that needs a next one."""
    words = _words(text)
    return len(words) >= 3 and bool(re.search(r"[^.\s][.!?]$", text.strip())) and words[-1] not in OPEN_END


def is_stop(text: str) -> bool:
    return " ".join(_words(text)) in STOP_WORDS


def is_echo(heard: str, said: str) -> bool:
    """Mostly words I was just saying, in the same order: the microphone hears my own voice. Nothing heard counts too."""
    mine, got = _words(speakable(said)), _words(heard)
    runs = SequenceMatcher(None, mine, got, autojunk=False).get_matching_blocks()
    return sum(m.size for m in runs if m.size >= min(2, len(got))) >= ECHO_SHARE * len(got)


def is_stop_call(text: str, busy: bool = False) -> bool:
    """After the wake word a short phrase that ends in a stop word is enough, whatever became of the name. While a task runs, a stop word
    among the first words is enough too, because other voices in the room may follow. A needless stop is harmless, a missed one is not."""
    words = _words(text)
    if is_stop(text) or is_stop(clean(text)):
        return True
    if NOT & set(words[:5]):
        return False
    return 0 < len(words) <= 4 and words[-1] in STOPPERS or busy and bool(STOPPERS & set(words[:3]))


@dataclass
class Window:
    """The time in which an answer without the wake word is accepted."""
    opened: float
    until: float


@dataclass
class Recording:
    frames: list[np.ndarray]
    started: float
    called: bool
    heard: bool = False
    quiet: float = 0.0
    peeked: float = 0.0
    window: Window | None = None  # the question that was open when it started
    stopped: bool = False  # it already stopped the task, its rest is noise
    whole: "Recording | None" = None  # set in a copy that is only checked for "stop", or read early
    pauses: int = 0  # counts up whenever speech goes on after a pause
    doubted: bool = False  # "stop" was heard while several tasks run: "... the letter" may still come
    asked: int = -1  # the pause in which the words were read early
    early: tuple[int, str] | None = None  # (which pause, the words)
    generation: int = 0  # discarded on mute/forget
    call_turn: bool = False  # wake-less full instruction, never an approval answer
    capped: bool = False  # do not execute a cut-off recording
    own: str = ""  # what my voice was saying while this was recorded
    hushed: bool = False  # it already interrupted my voice


class Ears:
    """Three threads: the frame loop never waits, a second one turns recordings into text, the owner's program reads the results.

    After the wake word the sentence goes to `commands`, or straight to `on_stop`. `listen()` takes one answer without the wake word.
    """

    def __init__(self, frames: Iterable[np.ndarray], wake: Callable[[np.ndarray], float], speech: Callable[[np.ndarray], float], to_text: Callable[[np.ndarray], str], *, call_mode: bool = False):
        self.frames, self.wake, self.speech, self.to_text = frames, wake, speech, to_text
        self.call_mode = call_mode
        self.on_end_call: Callable[[], None] = lambda: None
        self.on_overflow: Callable[[], None] = lambda: None
        self.fragment, self.fragment_until = "", 0.0
        # Latest existing capture metadata only; UI treats stale timestamps as inactive.
        self.activity = (time.monotonic(),False,0.0)
        self.on_wake: Callable[[], None] = lambda: None
        self.on_stop: Callable[[], None] = lambda: None
        self.on_stop_task: Callable[[], None] | None = None  # in a call: ends what runs now, what is queued stays
        self.on_lost: Callable[[str], None] = lambda error: None
        self.on_sound: Callable[[str, float], None] = lambda what, minutes: None
        self.speaking: Callable[[], bool] = lambda: False
        # the words my voice is saying, to know an echo; empty = unknown, then nothing is heard while I speak
        self.spoken: Callable[[], str] = lambda: getattr(getattr(self.speaking, "__self__", None), "last", "") or getattr(getattr(self.on_wake, "__self__", None), "said", "")
        self.busy: Callable[[], bool] = lambda: False
        self.one_stop: Callable[[str, bool], bool] = lambda said, whole: False  # a stop for one of several tasks, see tasks.py
        self.commands: queue.Queue[str] = queue.Queue(maxsize=CALL_QUEUE if call_mode else 0)
        self.answers: queue.Queue[tuple[Window, str | None]] = queue.Queue()
        self.jobs: queue.Queue[tuple[Recording, bool | None] | None] = queue.Queue()
        self.window: Window | None = None
        self.stop_until = 0.0  # after the bare name during a task: "Hey Jarvis" ... "stop"
        self.pending = 0  # finished recordings that are not text yet
        self.silence = SILENCE_S
        self.now = 0.0  # seconds of sound heard so far; also works for recordings
        self.recording = False
        self.error = ""
        self.failures = 0
        self.lock = threading.RLock()
        self.done, self.fresh = threading.Event(), threading.Event()
        self.generation = 0

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, daemon=True)
        t.start()
        return t

    def listen(self, seconds: float, cancelled: Callable[[], object] = lambda: False) -> str | None:
        """One spoken answer, or None. Call it only after the question was spoken. `cancelled` is asked after the window is open, so nothing falls in between."""
        with self.lock:
            mine = self.window = Window(self.now, self.now + seconds)
        end = time.monotonic() + seconds + MAX_S
        while time.monotonic() < end and not self.done.is_set() and not cancelled():
            try:
                window, text = self.answers.get(timeout=0.1)
            except queue.Empty:
                continue
            if window is mine:  # anything else belongs to an older question
                return text
        with self.lock:
            if self.window is mine:
                self.window = None
        return None

    def answer(self, text: str | None) -> None:
        """Ends the open question, also for a click in the bubble."""
        with self.lock:
            if self.window:
                self.answers.put((self.window, text))
                self.window = None

    def forget(self) -> None:
        """Drops a half recorded sentence, for the time around a mute."""
        with self.lock:
            self.generation += 1
            self.fresh.set()
            self.activity=(time.monotonic(),False,0.0)
            self.flush()
        cancel = getattr(self.to_text, "cancel", None)
        if callable(cancel):
            cancel()

    def flush(self) -> None:
        """Forget queued commands and any incomplete thought on mute, stop or hangup."""
        with self.lock:
            self.fragment, self.fragment_until = "", 0.0
            while not self.commands.empty():
                try:
                    self.commands.get_nowait()
                except queue.Empty:
                    break

    # --- frame loop -------------------------------------------------------
    def run(self) -> None:
        worker = threading.Thread(target=self._texts, daemon=True)
        worker.start()
        try:
            self._run()
        except Exception as e:  # a lost microphone must be told, not hidden
            self.error = f"{type(e).__name__}: {e}"
        finally:
            # The for-loop may return while a generator is suspended in a live stream.
            close_frames = getattr(self.frames, "close", None)
            if callable(close_frames):
                try:
                    close_frames()
                except Exception as e:
                    self.error = self.error or f"{type(e).__name__}: {e}"
            if self.error:
                try:
                    self.forget()  # do not deliver pending recognition after a capture/worker failure
                except Exception:
                    pass  # still signal/join the text worker if the recognizer cancel itself fails
            self.jobs.put(None)
            worker.join(30)
            release = getattr(self.to_text, "release", None)
            if callable(release) and not worker.is_alive():
                try:
                    release()
                except Exception as e:
                    self.error = self.error or f"Recognizer release failed: {type(e).__name__}"
            elif callable(release):
                self.error = self.error or "Recognition worker did not stop; refusing native unload"
            self.activity=(time.monotonic(),False,0.0)
            self.done.set()
            self.answer(None)
            if self.error:
                self.on_lost(self.error)

    def _run(self) -> None:
        before: deque[np.ndarray] = deque(maxlen=16)  # the whole name: the detector fires at its end
        rec: Recording | None = None
        woke, pause = -9.0, 1.0
        unbroken = 0.0  # seconds of speech without a gap while my voice speaks
        for frame in self.frames:
            generation = self.generation
            if self.error:  # the text thread gave up
                return
            self.now += FRAME_S
            if self.fresh.is_set():
                self.fresh.clear()
                before.clear()
                rec, self.recording, unbroken = None, False, 0.0
            if rec and rec.stopped:
                rec, self.recording = None, False
            own = ""  # what my voice is saying, while the owner may interrupt it
            if self.call_mode and self.speaking():
                own = "" if self.window else self.spoken()
            if self.call_mode and self.speaking() and not own:
                # A question waits, or an echo could not be told apart: do not record our own output; require a short quiet boundary afterward.
                before.clear()
                rec, self.recording, pause, unbroken = None, False, 0.0, 0.0
                self.activity=(time.monotonic(),False,0.0)
                with self.lock:
                    if self.window:
                        self.window.until += FRAME_S
                continue
            score = self.wake(frame)
            hit = score >= WAKE_AT and self.now - woke > 1.5
            loud = self.speech(frame) >= SPEECH_AT
            unbroken = unbroken + FRAME_S if own and loud else 0.0
            if self.call_mode:
                v=np.asarray(frame,dtype=np.float32)
                level=float(np.sqrt(np.mean(v*v))/32768) if len(v) else 0.0
                self.activity=(time.monotonic(),bool(loud),max(0.0,min(1.0,level)))
            if hit:
                woke = self.now
                self.on_wake()  # also silences my own voice
                rec = Recording(list(before), self.now, True, window=self.window, generation=generation)
            elif rec is None:
                rec = self._start_without_name(loud, pause, before, generation)
                if rec is None and unbroken >= BARGE_S:
                    rec = Recording(list(before)[-BARGE_PREROLL:], self.now, False, True, generation=generation, call_turn=True)
            pause = 0.0 if loud else pause + FRAME_S
            before.append(frame)
            self.recording = rec is not None
            if rec is None:
                continue
            rec.frames.append(frame)
            if own and own not in rec.own:
                rec.own = f"{rec.own} {own}"
            if loud and rec.quiet:
                rec.pauses += 1
            rec.heard, rec.quiet = rec.heard or loud, 0.0 if loud else rec.quiet + FRAME_S
            early = rec.early if rec.early and rec.early[0] == rec.pauses else None
            silence = min(self.silence, COMPLETE_S) if early and self.silence <= SILENCE_S and complete(clean(after_name(early[1]))) else self.silence
            length, busy = self.now - rec.started, rec.called and self.busy()
            end_pause = 0.7 if busy or rec.window else silence
            if rec.call_turn:
                end_pause = max(self.silence,CALL_SILENCE_S)
                if early and incomplete_call(early[1]):
                    end_pause = max(end_pause,CALL_THINK_S)
            capped = length > (BUSY_MAX_S if busy else MAX_S)
            if capped or rec.heard and rec.quiet >= end_pause or not rec.heard and length > START_S:
                rec.capped = bool(rec.call_turn and capped and rec.quiet < end_pause)
                with self.lock:
                    self.pending += 1
                self.jobs.put((rec, True))
                rec, self.recording = None, False
            elif rec.call_turn and rec.heard and rec.quiet >= CALL_EARLY_S and rec.asked != rec.pauses and self.jobs.empty():
                rec.asked=rec.pauses
                # Provisional recognition informs only the pause/explicit end-call decision.
                self.jobs.put((Recording(list(rec.frames),rec.started,False,True,whole=rec,pauses=rec.pauses,
                                         generation=rec.generation,call_turn=True,own=rec.own),None))
            elif rec.called and not busy and not rec.window and rec.heard and rec.quiet >= EARLY_S and rec.asked != rec.pauses and self.jobs.empty():
                rec.asked = rec.pauses
                self.jobs.put((Recording(list(rec.frames), rec.started, True, True, whole=rec, pauses=rec.pauses, generation=rec.generation), None))
            elif unbroken >= BARGE_S and not rec.hushed and self.jobs.empty():
                unbroken = 0.0  # look again after as much speech
                self.jobs.put((Recording(list(rec.frames), rec.started, False, True, whole=rec, generation=rec.generation, own=rec.own), False))
            elif busy and length - rec.peeked >= PEEK_S and self.jobs.empty():
                rec.peeked = length
                self.jobs.put((Recording(list(rec.frames), rec.started, True, rec.heard, whole=rec, generation=rec.generation), False))

    def _start_without_name(self, loud: bool, pause: float, before: deque, generation: int) -> Recording | None:
        with self.lock:
            w = self.window
            if w:
                if self.speaking():
                    w.until += FRAME_S  # my own voice is no answer
                    return None
                if self.now > w.until and not self.pending:
                    self.answer(None)
                    return None
            elif self.call_mode:
                if self.speaking():
                    return None
                return Recording(list(before)[-5:],self.now,False,True,generation=generation,call_turn=True) if loud and pause>=PAUSE_S else None
            elif self.now > self.stop_until or self.speaking():
                return None
            return Recording(list(before)[-5:], self.now, False, True, window=w, generation=generation) if loud and pause >= PAUSE_S else None

    # --- text thread --------------------------------------------------------
    def _texts(self) -> None:
        while job := self.jobs.get():
            rec, final = job
            if rec.generation != self.generation:
                if final:
                    with self.lock:
                        self.pending -= 1
                continue
            try:
                known = rec.early if final and rec.early and rec.early[0] == rec.pauses else None  # only silence came after it
                raw = known[1] if known else self.to_text(np.concatenate(rec.frames)) if rec.heard else ""
                if final is None and rec.generation != self.generation:
                    continue
                if final is None and rec.whole:
                    with self.lock:
                        if rec.generation==self.generation:
                            if rec.own and is_echo(raw, rec.own):
                                rec.whole.stopped = True
                            elif self.call_mode and rec.call_turn and is_end_call(raw):
                                rec.whole.stopped=True
                                self._end_call()
                            elif rec.call_turn and self._stops_task(raw):
                                rec.whole.stopped=True
                                self._stop_task()
                            else:
                                rec.whole.early = (rec.pauses, raw)
                    continue
                raw = after_name(raw) if rec.called else raw
                self.failures = 0
            except Exception as e:  # one failure is no answer, several in a row are a broken voice path
                if rec.generation != self.generation:
                    if final:
                        with self.lock:
                            self.pending -= 1
                    continue
                if final is None:
                    continue  # it is tried again at the end of the sentence
                raw, self.failures = "", self.failures + 1
                if self.failures >= 3:
                    self.error = f"{type(e).__name__}: {e}"
            try:
                with self.lock:
                    if rec.generation != self.generation:
                        continue
                    if final:
                        self._deliver(raw, rec)
                    elif rec.own:  # looked at while my voice speaks
                        if not is_echo(raw, rec.own):
                            self._barge(rec.whole)
                        elif raw:  # nothing read, or a failed look, decides nothing
                            rec.whole.stopped = True  # my own voice is dropped; listening starts afresh
                    elif is_stop_call(raw, busy=True) and rec.whole and not rec.whole.stopped and not self._for_one(raw, rec.whole):
                        rec.whole.stopped = True
                        self._stop()
            except Exception as e:  # without this thread nobody hears a stop
                self.error = f"{type(e).__name__}: {e}"
                return
            finally:
                if final:
                    with self.lock:
                        self.pending -= 1

    def _barge(self, rec: Recording) -> None:
        """The owner speaks over my voice: silence it, once for each recording."""
        if not rec.hushed:
            rec.hushed = True
            self.on_wake()

    def _for_one(self, raw: str, whole: Recording) -> bool:
        """Still being spoken: "stop the let..." stops nothing yet. A bare "stop" waits once for the next look, 1.2 seconds."""
        said = clean(after_name(raw))
        if not self.one_stop(said, False):
            return False
        first, whole.doubted = not whole.doubted, True
        return first or not is_stop(said)

    def _stop(self) -> None:
        self.stop_until = 0.0
        if self.call_mode:
            self.flush()
        self.on_stop()
        self.answer(None)

    def _stops_task(self, raw: str) -> bool:
        """A stop said in a call while a task runs."""
        return (self.on_stop_task is not None and self.busy() and not quoted_control(raw)
                and (" ".join(_words(clean(raw))) in CALL_STOP_TASK or is_stop_call(raw)))

    def _stop_task(self) -> None:
        self.fragment, self.fragment_until = "", 0.0  # a half sentence from before the stop is off
        self.on_stop_task()
        self.answer(None)  # an open question gets no yes

    def _end_call(self) -> None:
        self.flush()
        self.answer(None)
        self.on_end_call()

    def _deliver_call(self,text: str,rec: Recording) -> None:
        # Store only an explicitly unfinished thought, never coalesce completed FIFO turns.
        until=self.fragment_until
        prior=self.fragment if self.now<=until else ""
        self.fragment,self.fragment_until="",0.0
        piece,hold=call_piece(text)
        words=_words(piece)
        if not words or all(w in FILLERS for w in words) or " ".join(words) in BARE:
            # A filler/hold alone does not run anything or extend stale context forever.
            if prior:
                self.fragment,self.fragment_until=prior,until
            return
        combined=" ".join(x for x in (prior,piece) if x)
        if len(combined)>FRAGMENT_CHARS:
            self.on_overflow()
            return
        if hold or rec.capped or incomplete_call(combined):
            self.fragment,self.fragment_until=combined,self.now+FRAGMENT_S
            return
        try:
            self.commands.put_nowait(combined)
        except queue.Full:
            self.on_overflow()

    def _deliver(self, raw: str, rec: Recording) -> None:
        if rec.stopped:
            return
        if rec.own:
            if is_echo(raw, rec.own):
                return
            self._barge(rec)  # it ended before the look in between
        if self.call_mode and quoted_control(raw):
            # Quoted phrases are not local controls or approval answers.
            if rec.call_turn:
                self._deliver_call(clean(raw), rec)
            return
        if self.call_mode and is_end_call(raw):
            self._end_call()
            return
        if self.call_mode:
            exact = " ".join(_words(raw))
            if exact in CALL_HUSH:
                self.on_sound("hush", 0)
                return
            if self._stops_task(raw):
                self._stop_task()
                return
            if exact in CALL_CANCEL:
                self._stop()
                return
        if rec.called and self.one_stop(clean(raw), True):
            return
        if is_stop_call(raw, self.busy()) if rec.called else is_stop(raw):
            self._stop()
            return
        text = clean(raw)
        if (rec.called or self.call_mode) and (cmd := sound_command(text)):
            # Local mute/quiet never goes to the model. Call unmute remains explicit owner gesture.
            if rec.called or cmd[0] in ("mute","quiet"):
                self.on_sound(*cmd)
            return
        if rec.call_turn:
            self._deliver_call(text,rec)
            return
        if self.call_mode and rec.window:
            piece,hold=call_piece(text)
            if hold and not piece:
                with self.lock:
                    if rec.window is self.window:
                        rec.window.until+=CALL_THINK_S  # local pause, not an approval answer
                return
        with self.lock:
            asked = rec.window is not None and rec.window is self.window and rec.started >= rec.window.opened
            if asked and text and (not rec.called or len(text.split()) <= 4):
                self.answer(text)
                return
            if not rec.called:
                return  # noise is no answer, keep waiting
            if asked and text:
                self.answer(None)  # a new command instead of an answer
        if self.busy() and not text:
            self.stop_until = self.now + 4
            self.commands.put("")  # what comes next is a change for the task
            return
        if " ".join(_words(text)) in BARE:
            return
        self.commands.put(text)  # empty = only the name was said


# --- the real parts -------------------------------------------------------
def microphone(stopped: threading.Event, muted: threading.Event) -> Iterable[np.ndarray]:
    """Opens the microphone again when it was unplugged or changed. Gives up after three tries in a row.
    While muted the microphone is really closed: Windows shows it as not in use."""
    from audio.local_audio import (audio_route, audio_event, resample, AudioRefreshPending,
                             request_audio_refresh, mark_audio_fault, portaudio_codes, audio_failure)
    tries = 0
    pending_since = None
    while not stopped.is_set():
        if muted.is_set():
            tries = 0
            pending_since = None
            stopped.wait(0.1)
            continue
        retry = False
        try:
            # Reservation remains held until every native close succeeds.
            with audio_route("input") as (sd,device,rate):
                pending_since = None
                q = queue.Queue(maxsize=200)
                dropped = threading.Event()
                source_frame = max(1, round(rate * FRAME_S))

                def cb(data, n, t, status, q=q, dropped=dropped):
                    if status:
                        dropped.set()
                    try:
                        q.put_nowait(data[:, 0].copy())
                    except queue.Full:
                        dropped.set()
                stage = "open"
                try:
                    if muted.is_set() or stopped.is_set():
                        continue
                    audio_event("INPUT_ROUTE",device_index=device,rate=rate)
                    stream = sd.InputStream(device=device, samplerate=rate, channels=1, dtype="int16", blocksize=source_frame, callback=cb)
                    try:
                        if muted.is_set() or stopped.is_set():
                            continue
                        stage = "start"
                        stream.start()
                        stage = "capture"
                        if abs(float(stream.samplerate)-rate)>.01 or stream.channels!=1 or str(stream.dtype)!="int16":
                            raise RuntimeError("Unexpected negotiated microphone format")
                        last = time.monotonic()
                        while not stopped.is_set() and not muted.is_set():
                            if dropped.is_set():
                                raise RuntimeError("Microphone frames dropped; capture stopped")
                            try:
                                samples = q.get(timeout=0.25)
                            except queue.Empty:
                                if time.monotonic()-last<2:
                                    continue
                                raise
                            last = time.monotonic()
                            if len(samples) != source_frame:
                                raise RuntimeError("Unexpected microphone block size")
                            data = resample(samples, rate, RATE)
                            if len(data) != FRAME:
                                raise RuntimeError("Input device rate cannot yield a fixed recognizer frame")
                            if not stopped.is_set() and not muted.is_set():
                                yield np.clip(data, -32768, 32767).astype(np.int16)
                                tries = 0
                    finally:
                        # PortAudio closes active input directly (discard pending frames).
                        # Unlike __enter__, this always closes if start() failed.
                        try:
                            stream.close(ignore_errors=False)
                        except sd.PortAudioError as e:
                            mark_audio_fault()
                            audio_event("INPUT_FAILED",stage="close",error_type=type(e).__name__,**portaudio_codes(e))
                            raise RuntimeError(audio_failure("microphone close",e)) from None
                        audio_event("INPUT_CLOSED",device_index=device)
                except queue.Empty:
                    if stopped.is_set() or muted.is_set():
                        continue
                    request_audio_refresh()
                    tries += 1
                    audio_event("INPUT_TIMEOUT",stage="capture")
                    if tries >= 3:
                        raise RuntimeError("Microphone opened but sent no frames") from None
                    retry = True
                except sd.PortAudioError as e:
                    request_audio_refresh()
                    audio_event("INPUT_FAILED",stage=stage,error_type=type(e).__name__,**portaudio_codes(e))
                    if stopped.is_set() or muted.is_set():
                        continue
                    tries += 1
                    if tries >= 3:
                        raise RuntimeError(audio_failure("microphone "+stage,e)) from None
                    retry = True
        except AudioRefreshPending:
            # Never refresh while any other TinTin stream is reserved.
            now=time.monotonic()
            pending_since=now if pending_since is None else pending_since
            if now-pending_since>5:
                raise RuntimeError("Microphone recovery waiting for current audio; mute and try again")
            stopped.wait(0.1)
        if retry and stopped.wait(1):
            return


def wake_word() -> Callable[[np.ndarray], float]:
    from listener import detector
    return detector()


def speech_detector() -> Callable[[np.ndarray], float]:
    from openwakeword.vad import VAD
    v = VAD()
    return lambda frame: float(v.predict(frame, frame_size=640))


def transcriber(model: str = "whisper-cuda") -> Callable[[np.ndarray], str]:
    from audio.local_audio import recognizer
    return recognizer(model)
