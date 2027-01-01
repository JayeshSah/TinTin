"""Several tasks at the same time: which ones run, what they are called, how far they are, and what the owner says about them. No window, no network, no sound here.

`Crew.front` is the conversation itself. Every other task has a model session of its own, and a lock of its own (guard.py) that knows only this session and its helpers.
"""
from __future__ import annotations

import json
import queue
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from itertools import dropwhile, takewhile
from pathlib import Path
from typing import Callable

import slots
from agent.badge import HANDED, Badge
from agent.lending import Life
from agent.pointer import COLOURS

ACTIVE = ("working", "asking")  # these take one of the places
MOST_PARTS = 10  # of one order
SHOWN_S = 20  # a finished task stays on the dashboard so long

# --- names -------------------------------------------------------------------------------
POINTS = {"a", "an", "the", "my", "our", "his", "her", "their", "this", "that", "these", "those", "both", "all", "some"}
NUMBERS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
ORDINALS = ["second", "third", "fourth", "fifth", "sixth"]
ENDS = {"to", "of", "in", "on", "at", "for", "from", "with", "and", "or", "but", "then", "into", "about", "called", "named", "by", "so", "which", "who", "where", "when", "as", "if", "is", "are", "will", "while", "until", "using", "through", "again",
        "now", "please", "it", "them", "me", "us", "you", "i", "also", "not", "between", "after", "before", "there", "here", "what", "how", "why"}
RESERVED = {"everything", "all", "task", "tasks", "jarvis", "microphone", "mic", "yes", "no", "thing", "things"}


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", re.sub(r"['\u2019]", "", text.lower())).split())


def called(text: str, taken: set[str] = frozenset()) -> str:
    """A short name that can be spoken: "write a letter to Anna" is "the letter"."""
    # ponytail: English word lists. Let the model give the name if they are wrong too often
    words = plain(text).split()
    after = next((i + 1 for i, w in enumerate(words) if w in POINTS), 0)
    noun = list(takewhile(lambda w: w not in ENDS | POINTS, dropwhile(lambda w: w in ENDS | POINTS, words[after or 1:])))  # without "the" or "a" the first word is the verb
    return unique([w for w in noun if w not in NUMBERS and not w.isdigit()][-2 if after else -1:], taken)


def unique(words: list[str], taken: set[str]) -> str:
    base = " ".join(w[:14] for w in words if w not in RESERVED) or "task"
    names = [f"the {base}", *(f"the {n} {base}" for n in ORDINALS)]
    return next((n for n in names if n not in taken), f"the {base} {secrets.randbelow(900) + 100}")


def titled(name: str) -> str:
    return name[:1].upper() + name[1:]


def count(n: int, word: str) -> str:
    return f"{NUMBERS[n] if 0 < n < len(NUMBERS) else n} {word}{'' if n == 1 else 's'}"


# --- what the owner says -------------------------------------------------------------------
_PLEASE = r"(?:please |can you |could you |now )*"
ALL = re.compile(rf"{_PLEASE}(?:stop|cancel|end|abort|halt) (?:everything|all|it all|all of (?:it|them)|(?:all|every) (?:the |running )?tasks?|every ?one)(?: please| now| at once)*")
_STOP = re.compile(rf"{_PLEASE}(?:stop|cancel|end|abort|halt) (?P<name>.+)")
_WHAT = re.compile(r"(?:what are you doing|how far are you)(?: now| right now| at the moment)?")
_FAR = re.compile(r"how far (?:is|are) (?P<name>.+?)(?: now| right now)?")
_BESIDE = re.compile(r"\W*(?:(?:and|please)\W+)*(?:at the same time|meanwhile|in parallel|(?P<also>also))\b\W*(?P<order>.+)", re.I | re.S)
_BACK = re.compile(r"\b(?:it|its|them|that|this|there|one|ones)\b", re.I)  # "also make it bold" is about the running task


def beside(said: str) -> str:
    """The order for a further task, or nothing: then the sentence belongs to the running one."""
    m = _BESIDE.fullmatch(said.strip())
    return m["order"] if m and len(m["order"].split()) > 1 and not (m["also"] and _BACK.search(m["order"])) else ""


@dataclass(eq=False)
class Task:
    order: str
    name: str
    part: str = ""  # the name of the task whose model wrote this order
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    slot: int = 0
    state: str = "waiting"  # working, asking, waiting (for its turn), done, failed, stopped
    session: str = ""
    said: str = ""
    why: str = ""  # it did not work: what the owner hears
    refused: bool = False
    steps: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    began: float = 0.0
    first: float = 0.0
    parts: int = 0
    typed: bool = False  # began in the command window
    guard: object = None
    life: Life | None = None
    model: str = ""
    trail: object = None  # what the next model must know, see relay.py
    handover: str = ""  # the same as a text, sent once
    changes: int = 0
    moving: bool = False  # another model is just taking over
    running: set[str] = field(default_factory=set)  # steps on their way
    alive: float = 0.0  # the last sign of life, and how long to wait for the next one. 0 = for ever
    patience: float = 0.0
    over: threading.Event = field(default_factory=threading.Event)  # set by a stop. A question that is open then gets no yes any more

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    def silent(self) -> bool:
        return bool(self.active and self.alive and self.patience and not self.running and not self.moving and time.monotonic() - self.alive > self.patience)

    @property
    def badge(self) -> Badge:
        return Badge(self.id, self.slot, bool(self.part), self.name)

    @property
    def source(self) -> str:
        """Stands before the order, for the model and in the diary: what a model has written is never taken for the owner's words."""
        return f"[From the model of the task {self.part!r}, not the owner's words] " if self.part else ""


class Crew:
    """`first` gives a new task its model and calls `place`. `send(text, task)` is the only way to a model."""

    def __init__(self, engine, first: Callable[[Task], None], send: Callable[[str, Task], None], limit: Callable[[], int] = lambda: 3, rule: Callable[[], str] = lambda: "",
                 describe: Callable[[str, dict], str] = lambda tool, data: tool, words: Callable[[str], list[str]] = str.split):
        self.engine, self.first, self.send, self.limit, self.rule, self.describe, self.words = engine, first, send, limit, rule, describe, words
        self.lock, self.turn = threading.RLock(), threading.Lock()  # turn: one question at a time, over all tasks
        self.front, self.stopped_at = Task("", "the task", state="done"), -9.0
        self.tasks: list[Task] = []                                 # waiting and active ones, in the order in which they were given
        self.known: dict[str, Task] = {}                            # by session, also finished ones
        self.gone: deque[tuple[float, Task, dict]] = deque(maxlen=5)
        self.news: queue.Queue[tuple[Task | None, str]] = queue.Queue()  # what is still to be said
        self.calls: dict[tuple[str, str], str] = {}                 # names of the tools
        self.handed: dict[tuple[str, str], tuple[str, str]] = {}    # parts whose command still runs
        self.files: dict[Path, Task] = {}                           # lent to the task that changes them, like a window
        self.changed: Callable[[], None] = lambda: None
        self.drop_front: Callable[[], None] = lambda: None          # ends only the exchange of the conversation
        self.mark: Callable[[int], None] = lambda slot: None        # the pointer of a stopped task
        self.note: Callable[[Task], None] = lambda task: None       # diary and activity
        self.moved: Callable[[Task, dict], bool] = lambda task, error: False  # its model stopped: does another one go on?
        self.log: Callable[[str], None] = lambda text: None

    def place(self, t: Task, session: str, guard) -> None:
        """This session works for this task from now on, before the first word reaches the model."""
        with self.lock:
            if self.known.pop(t.session, None):  # another model: with a new id no yes, no picture and no running command of the old one counts any more
                t.id = secrets.token_hex(6)
                if t.life:
                    t.life.end()
                    t.life = Life(t.id)
            t.session, t.guard, self.known[session], guard.turn = session, guard, t, self.turn
            t.alive = time.monotonic()  # the silence of the model before does not count

    # --- begin and end
    def _running(self) -> list[Task]:
        return [t for t in self.tasks if t.active]

    def others(self) -> list[Task]:
        """All but the conversation itself."""
        with self.lock:
            return [t for t in self.tasks if t is not self.front]

    def busy(self) -> bool:
        return bool(self.tasks)

    def full(self) -> bool:
        with self.lock:
            return len(self._running()) >= self.limit()

    def _names(self) -> set[str]:
        return {t.name for t in self.tasks}

    def _place(self, task: Task) -> None:
        """Takes a free colour and a sign of life."""
        used = {t.slot for t in self._running() if t is not task}
        task.slot = next((i for i in range(len(COLOURS)) if i not in used), 0)
        task.state, task.steps, task.said, task.why, task.began, task.first = "working", [], "", "", time.monotonic(), 0.0
        task.life = task.life or Life(task.id)

    def begin(self, said: str, typed: bool = False) -> None:
        """An exchange of the conversation. Goes on when it already runs."""
        with self.lock:
            t = self.front
            if t.active:
                return
            t.order, t.name, t.typed, t.over, t.parts = said, called(said, self._names()), typed, threading.Event(), 0
            self._place(t)
            self.tasks.append(t)

    def finish(self, state: str) -> None:
        """The end of that exchange."""
        self._end(self.front, state)

    def add(self, order: str, name: str = "", part: str = "") -> Task:
        with self.lock:
            t = Task(order, unique([w for w in plain(name).split() if w not in POINTS][:3], self._names()) if name else called(order, self._names()), part)
            self.tasks.append(t)
        self._next()
        return t

    def _next(self) -> None:
        """Gives free places to those who wait."""
        with self.lock:
            while not self.full() and (t := next((t for t in self.tasks if t.state == "waiting"), None)):
                self._place(t)
                threading.Thread(target=self._go, args=(t,), daemon=True).start()
        self.changed()

    def _go(self, t: Task, text: str = "") -> None:
        """Without a text: the whole order, for a model that knows nothing yet."""
        try:
            if not t.session:
                self.first(t)
            if t.over.is_set():
                return
            text = text or "\n\n".join(filter(None, (self.rule(), self.beside(t), t.handover, t.source + t.order)))
            t.handover, t.alive = "", time.monotonic()
            t.running.clear()
            self.send(text, t)
            if t.over.is_set():  # the stop came while the order was on its way
                self.engine.interrupt(t.session)
        except Exception as e:
            self.log(f"task not sent: {type(e).__name__}: {e}")
            t.why = t.why or "I cannot reach the model."
            self.broken(t, {"message": str(e)})

    # --- its model stopped
    def broken(self, t: Task, error: dict) -> None:
        """Another model goes on with this task, the others notice nothing. Otherwise it ends."""
        with self.lock:
            if t.moving or not t.active:
                return
            t.moving = True
        threading.Thread(target=self._move, args=(t, error), daemon=True).start()

    def _move(self, t: Task, error: dict) -> None:
        try:
            went = bool(t.session) and self.moved(t, error)
        except Exception as e:
            self.log(f"no change of model: {type(e).__name__}: {e}")
            went = False
        t.moving = False
        if went:
            self._go(t)
        elif self._end(t, "failed"):
            self.note(t)

    def give_up(self, t: Task, why: str) -> None:
        with self.lock:
            self._clear([t] if t in self.tasks else [], "failed", why)

    def _end(self, t: Task, state: str) -> bool:
        with self.lock:
            if t not in self.tasks:
                return False
            t.state = state
            self.tasks.remove(t)
            self.stopped_at = time.monotonic() if t is self.front and state == "stopped" else self.stopped_at
            if t.life:
                t.life.end()  # its windows are free, and a command that still runs does nothing more
                t.life = None
            self.gone.append((time.monotonic(), t, self._row(t)))
            if state in ("done", "failed") and t is not self.front:
                self.news.put((t, t.said if state == "done" else t.why or "The model did not answer."))
        self._next()
        return True

    # --- stop
    def stop(self, t: Task) -> None:
        with self.lock:
            t.over.set()
            if not self._end(t, "stopped"):
                return
        self.mark(t.slot) if t.began else None
        if t is self.front:
            self.drop_front()
        elif t.session:
            threading.Thread(target=self._interrupt, args=(t,), daemon=True).start()

    def stop_all(self) -> None:
        """At once: first nobody may do a further step, then every model is told. The conversation itself is told by its own stop."""
        with self.lock:
            self.handed = {}
            self._clear(list(self.tasks), "stopped")
            while not self.news.empty():
                self.news.get_nowait()

    def _clear(self, tasks: list[Task], state: str, why: str = "") -> None:
        for t in tasks:
            t.over.set()
        for t in sorted(tasks, key=lambda t: t.active):  # the waiting ones first, so that none of them gets a free place
            t.why = why
            self._end(t, state)
            if t is not self.front and t.session:
                threading.Thread(target=self._interrupt, args=(t,), daemon=True).start()

    def _interrupt(self, t: Task) -> None:
        try:
            self.engine.interrupt(t.session)
        except Exception as e:
            self.log(f"stop did not reach {t.name}: {e}")
            self.news.put((None, f"The model of {t.name} did not take the stop. It can do no more steps, but quit TinTin to be sure."))

    # --- events of the engine
    def event(self, kind: str, data: dict) -> None:
        session = str(data.get("sessionID"))
        mine = self.whose(session) if kind == "permission.asked" or kind.startswith("session.tool.") else self.known.get(session)  # a helper can hand over a part too, but its end is not the end of the task
        if mine:
            self._follow(mine, kind, data)
        if mine and kind == "permission.asked" and (why := self._not_now(mine, data)):
            return threading.Thread(target=self._refuse, args=(session, str(data.get("id")), why), daemon=True).start()
        for guard in [mine.guard] if mine else self._guards():
            guard.event(kind, data)

    def _not_now(self, t: Task, data: dict) -> str:
        """Why this step is refused before the lock of its task has looked at it, or nothing."""
        if t.over.is_set() or not t.active and t is not self.front:  # stopped or lost: not even a harmless step
            return "The owner has stopped this task. Do nothing more."
        if data.get("action") != "edit":
            return ""
        try:
            folder = t.guard.folder(str(data.get("sessionID")))
            files = {(folder / str(r)).resolve() for r in data.get("resources") or []}
        except Exception:
            return "Not done: the files of this step could not be checked."
        with self.lock:
            for f in files:
                if (other := self.files.get(f)) and other is not t and other.active:
                    return f"Not done: {f.name} is lent to the task {other.name!r} until that task ends. Use another file, or say that you wait for it."
            self.files.update(dict.fromkeys(files, t))
        return ""

    def _refuse(self, session: str, request: str, why: str) -> None:
        try:
            self.engine.decide(session, request, False, why)
        except Exception:
            pass  # it is over already

    def _guards(self) -> list:
        with self.lock:
            return [t.guard for t in self.known.values() if t.guard and (t.active or t is self.front)]

    def whose(self, session: str) -> Task | None:
        """Also for the helpers that a model starts: they belong to its task."""
        if t := self.known.get(session):
            return t
        with self.lock:
            tasks = [t for t in self.known.values() if t.guard]
        for t in tasks:
            try:
                if t.guard.mine(session):
                    return t
            except Exception:
                pass  # not to be found out now
        return None

    def badge(self, session: str) -> str:
        """For the commands of this session. The id of a finished task opens nothing any more."""
        t = self.whose(session)
        return t.badge.text() if t else ""

    def catch_up(self) -> None:
        """Questions that were asked while the connection was away."""
        for data in self.engine.call("GET", "/api/permission/request") or []:
            self.event("permission.asked", data)

    def lost(self) -> None:
        """Without the connection nobody would hear how the other tasks end."""
        with self.lock:
            self._clear(self.others(), "failed", "I lost the connection to the model.")

    def _follow(self, t: Task, kind: str, data: dict) -> None:
        call, t.alive = (str(data.get("sessionID")), str(data.get("id"))), time.monotonic()
        if kind in ("session.tool.success", "session.tool.failed"):
            t.running.discard(call[1])
        if kind == "session.execution.started":
            self._started(t)
        elif kind == "session.tool.input.started":
            self.calls[call] = str(data.get("name") or "")
        elif kind == "session.tool.called":
            tool, given = self.calls.pop(call, ""), data.get("input") or {}
            t.said = ""  # preceding narration is not a final answer
            t.tools.append(tool)
            t.running.add(call[1])
            t.steps.append(self.describe(tool, given))
            words = self.words(str(given.get("command") or "")) if tool == "shell" else []
            if len(words) == 3 and words[0] == "task":
                self.handed[call] = words[1], words[2]
            self.changed()
        elif kind == "session.tool.success" and call in self.handed:
            name, order = self.handed.pop(call)
            if HANDED in json.dumps(data.get("content")):
                self._part(t, name, order)
        elif kind == "session.text.ended":
            t.first = t.first or time.monotonic()
            from live_context import control, audible
            text = str(data.get("text") or "")
            if text and data.get("role") in (None, "assistant") and data.get("channel") not in ("analysis", "reasoning", "tool", "commentary"):
                t.said = "No kitten command was sent." if control(text) else audible(text)
        elif kind == "session.retry.scheduled" and t is not self.front and slots.hopeless(data, time.time()):
            self.broken(t, data["error"])
        elif kind.startswith("session.execution."):
            self._ended(t, kind, data)

    def _started(self, t: Task) -> None:
        if t is self.front:
            if time.monotonic() - self.stopped_at > 5:  # else it is the end of what was just stopped
                self.begin("the command window", typed=True)
        elif t.over.is_set():  # a last word was still on its way when it was stopped
            threading.Thread(target=self._interrupt, args=(t,), daemon=True).start()

    def _ended(self, t: Task, kind: str, data: dict) -> None:
        if t is self.front:
            return self.finish("done") if t.typed else None  # otherwise the conversation knows the end
        if not t.over.is_set() and (not kind.endswith("succeeded") or not t.said):
            problem = data.get("error")
            return self.broken(t, problem if isinstance(problem, dict) else {"message": "" if kind.endswith("succeeded") else kind})
        if self._end(t, "done") or t.over.is_set():
            self.note(t)

    def _part(self, t: Task, name: str, order: str) -> None:
        with self.lock:  # nothing begins after a stop
            if t.part or t.over.is_set() or not t.active:
                return
            t.parts += 1
            if t.parts <= MOST_PARTS:
                self.add(order, name, part=t.name)
            elif t.parts == MOST_PARTS + 1:
                self.news.put((None, f"I do only {count(MOST_PARTS, 'part')} of one order. The rest was not started."))

    # --- questions of the lock
    def asks(self, t: Task, on: bool) -> None:
        with self.lock:
            if t.active:
                t.state = "asking" if on else "working"
        self.changed()

    # --- words
    def beside(self, t: Task | None = None) -> str:
        """What the model of a task is told about the others."""
        with self.lock:
            others = [x.name for x in self._running() if x is not (t or self.front)]
        return (f"[From TinTin: you are {(t or self.front).name}. At the same time these run: {', '.join(others)}. Do only your own order, in your own windows and files.]") if others else ""

    def find(self, name: str, also_gone: bool = False) -> list[Task]:
        """The tasks that this name can mean."""
        want = re.sub(r"^(?:the|my|your) |(?: (?:task|please|now|at once|too))+$", "", plain(name))
        with self.lock:
            tasks = list(self.tasks) + ([t for _, t, _ in reversed(self.gone) if t not in self.tasks] if also_gone else [])
        key = {t: t.name.removeprefix("the ") for t in tasks}
        for test in (lambda k: k == want, lambda k: want and f" {want} " in f" {k} "):
            if hits := [t for t in tasks if test(key[t])]:
                return hits
        return []

    def one_stop(self, said: str, whole: bool = True) -> bool:
        """For the ears: "stop the letter" ends one task and not all of them. It is done here at once.
        whole=False: the sentence is still being spoken, only look whether it may become one."""
        m = re.match(r"(?:\w+ ){0,2}?(?P<stop>(?:stop|cancel|end|abort|halt)\b(?P<rest>.*))", plain(said))
        if len(self.tasks) < 2 or not m or ALL.search(m["stop"]) or re.match(r"(?:\w+ )?(?:dont|never|not)\b", plain(said)):
            return False
        rest = m["rest"].strip()
        if not whole:
            rest = re.sub(r"^the\b ?", "", rest)
            return any((name := t.name.removeprefix("the ") + " ").startswith(rest) or (rest + " ").startswith(name) for t in self.tasks) or bool(self.find(rest))
        if not rest or not self.find(rest):
            return False
        self.news.put((None, self._stop_named(rest)))
        return True

    def _stop_named(self, name: str) -> str:
        hits = self.find(name)
        if len(hits) > 1:
            return f"Which one do you mean: {' or '.join(t.name for t in hits)}? Say the whole name."
        self.stop(hits[0])
        return f"I stopped {hits[0].name}."

    def far(self, t: Task) -> str:
        name, n = titled(t.name), len(t.steps)
        if t.state == "waiting":
            return f"{name} waits for its turn."
        if not t.active:
            return {"done": f"{name} is done.", "failed": f"{name} did not work.", "stopped": f"{name} was stopped."}[t.state]
        since = round((time.monotonic() - t.began) / 60)
        now = "waits for your answer" if t.state == "asking" else f"is at step {n}: {t.steps[-1]}" if n else "is thinking"
        return f"{name} {now}" + (f". It has been running for {count(since, 'minute')}." if since else ".")

    def hears(self, said: str) -> str | None:
        """What Jarvis answers, or None: then the sentence is not about the tasks."""
        text = plain(said)
        if _WHAT.fullmatch(text):
            with self.lock:
                tasks = list(self.tasks)
            return " ".join(map(self.far, tasks)) or "Nothing at the moment."
        if (m := _FAR.fullmatch(text)) and (hits := self.find(m["name"], also_gone=True)):
            return " ".join(map(self.far, hits))
        if (m := _STOP.fullmatch(text)) and self.find(m["name"]):
            return self._stop_named(m["name"])
        if self.tasks and (order := beside(said)):
            return self.accept(order)
        return None

    def accept(self, order: str) -> str:
        t = self.add(order)
        return f"{titled(t.name)} runs too." if t.active else f"{titled(count(len(self._running()), 'task'))} already {'runs' if len(self._running()) == 1 else 'run'}, so {t.name} waits for its turn."

    def next_news(self) -> tuple[Task | None, str] | None:
        """One thing to say. Results of a stopped task are not said."""
        while True:
            try:
                t, text = self.news.get_nowait()
            except queue.Empty:
                return None
            if t is None or t.state != "stopped":
                return t, f"{titled(t.name)}: {text}" if t else text

    def answer(self, t: Task, said: str) -> None:
        """The model has asked something at the end of its text, this is the answer. The task goes on where it was."""
        with self.lock:
            if t in self.tasks or t.over.is_set():
                return
            t.order += " Then: " + said
            self._place(t)
            self.tasks.append(t)
        threading.Thread(target=self._go, args=(t, said), daemon=True).start()

    # --- the dot and the dashboard
    def short(self) -> str:
        """One line for the dot."""
        with self.lock:
            running = self._running()
            if len(running) == 1:
                return f"{titled(running[0].name)}: {running[0].steps[-1] if running[0].steps else 'thinking'}"
            return f"{titled(count(len(running), 'task'))}: {', '.join(t.name for t in running)}"

    def _row(self, t: Task) -> dict:
        n = len(t.steps)
        return {"id": t.id, "name": titled(t.name), "model": t.model, "state": t.state, "colour": "#%02x%02x%02x" % COLOURS[t.slot] if t.state != "waiting" else "", "step": t.steps[-1] if n else "", "count": n, "seconds": round(time.monotonic() - t.began) if t.began else 0}

    def rows(self) -> list[dict]:
        with self.lock:
            active = {t.id for t in self.tasks}
            ended = [row for at, t, row in self.gone if time.monotonic() - at < SHOWN_S and t.id not in active]
            return [self._row(t) for t in self.tasks] + ended[::-1]

    def stop_id(self, id_: str) -> bool:
        t = next((t for t in list(self.tasks) if t.id == id_), None)
        if t:
            self.stop(t)
        return bool(t)
