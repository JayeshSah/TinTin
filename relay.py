"""Keeps a task going when its model cannot: puts the next model of the owner's list in its place and tells it what happened. Later the conversation goes back.

Several tasks can run (tasks.py): each has its own model, its own lock and its own trail, so a change moves only the task whose model stopped. The safety lock is new for every model, so no yes, no known file and no known address of the old one counts. It is only stricter than the usual one.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import private
import settings
import slots
from conversation import describe
from engine import WORK, EngineError
from exam import LIMIT_S, LOCAL_LIMIT_S
from guard import Guard, hands
from handover import Trail
from hub import full, local, note
from tasks import Crew, Task, titled

MOST = 2  # changes for one task
TRY_S, AGAIN_S = 60, 3  # without internet
GONE = "Not done: another model has taken over this task."


class Lock(Guard):
    """The usual safety lock, and before it: nothing for a model that was replaced, and no step that already ran for the model before."""

    def __init__(self, trail: Trail, engine, ask, *rest):
        super().__init__(engine, self.put, *rest)
        self.trail, self.owner, self.over = trail, ask, False

    def event(self, kind: str, data: dict) -> None:
        self.trail.event(kind, data)  # first: the lock looks at the step
        super().event(kind, data)

    def put(self, question, again: bool) -> bool:
        if self.over:
            return False
        good = self.owner(question, again)
        if not good and not self.over:
            self.trail.refused(question.step.call)
        return good

    def settle(self, data: dict) -> tuple[bool, str]:
        call = self.calls.get((data["sessionID"], str((data.get("source") or {}).get("id"))), {})
        if self.over:
            return False, GONE
        if why := self.trail.refuses(call):
            return False, why
        answer = super().settle(data)
        return (False, GONE) if self.over else answer  # the owner can answer after the change


class Relay:
    def __init__(self, hub, engine, talk, trail: Trail, desk, open_window: Callable, close_window: Callable, log: Callable[[str], None] = lambda text: None):
        self.hub, self.engine, self.talk, self.trail, self.desk, self.log = hub, engine, talk, trail, desk, log
        self.open_window, self.close_window = open_window, close_window
        self.crew = talk.crew = Crew(engine, self.first, talk.send, lambda: settings.load()["tasks"], lambda: private.line(now) if (now := private.load()) else "", describe, hands)
        self.crew.moved, self.crew.changed, self.crew.drop_front = self.moved, talk.crew_changed, talk.drop
        self.crew.front.trail, engine.badge = trail, self.crew.badge
        self.window = None
        self.links: Callable[[set[str]], None] = lambda links: None  # to Jarvis' browser window
        self.changes, self.fresh = 0, True  # changes for this task; the model in place knows nothing yet
        self.why: tuple[str, slots.Trouble] | None = None  # who gave up, not told to the owner yet

    @property
    def model(self) -> str:
        """Of the conversation itself, like the lock."""
        return self.crew.front.model

    @property
    def lock(self) -> Lock:
        return self.crew.front.guard

    # --- one model takes its place ------------------------------------------------
    def seat(self, t: Task, model: str) -> None:
        """This task gets this model. An error leaves everything as it was."""
        if model not in {full(m) for m in self.hub.list()}:
            raise EngineError(f"{model} is not connected")
        session, here = self.engine.session(model, WORK), local(model)
        self.retire(t)
        t.trail = t.trail or Trail()
        t.trail.here, t.model, t.patience = here, model, LOCAL_LIMIT_S if here else LIMIT_S
        self.crew.place(t, session, Lock(t.trail, self.engine, lambda q, again: self.talk.ask(q, again, t), lambda: self.pictures(here), lambda s: "" if here else model.split("/")[0], session))
        t.guard.tell = self.links
        self.look_mode(t)

    def sit(self, model: str) -> None:
        """The conversation itself: also its window and its place on the dashboard."""
        front, old = self.crew.front, self.window
        self.seat(front, model)
        self.hub.active, self.fresh = model, True
        self.talk.sit(front.session, front.patience)
        self.window = self.open_window(self.engine, front.session)
        if old:
            self.close_window(old)

    def retire(self, t: Task | None = None) -> None:
        t = t or self.crew.front
        if t.guard and not t.guard.over:
            t.guard.over = True
            if self.talk.asker is t.over:  # not the question of another task
                self.talk.click("no")
            t.trail.hand_over(t.guard.family)
            t.trail.here = False

    def event(self, kind: str, data: dict) -> None:
        self.crew.event(kind, data)  # first: it knows which task the session works for, and which lock looks at the step
        if kind == "session.execution.started" and data.get("sessionID"):
            self.engine.clean(data["sessionID"])  # also for what was typed in the command window
        self.desk.event(kind, data)
        self.talk.event(kind, data)

    def pictures(self, here: bool) -> bool:
        """Deferred model picture sharing has a fixed off policy; local safety checks are separate."""
        return settings.EYES_ENABLED and (settings.load()["pictures"] or here and all(local(m) for m in settings.load()["eyes"]))

    def look_mode(self, t: Task | None = None) -> None:
        t = t or self.crew.front
        if not settings.EYES_ENABLED:
            self.desk.set("blind", t.id)
            return
        sees = t.model in {full(m) for m in self.hub.seers} or not self.hub.seers
        self.desk.set("desk" if settings.load()["eyes"] else "own" if sees else "blind", t.id)

    # --- called by the conversation -------------------------------------------------
    def before(self, said: str, new: bool) -> bool:
        """Right before a sentence goes to the model. False: nobody can take it, and the owner was told."""
        if new:
            self.changes, self.why = 0, None
            self.trail.end()
            self.back()
        self.trail.begin(said, new)
        if not self.allowed():
            self.back()
        if self.fresh or self.talk.handover:  # written right before it is sent: private mode can have changed
            self.talk.handover, self.fresh = self.trail.report(not local(self.model), private.load()), False
        if not self.allowed() or self.hub.rest.sure(self.model) and self.hub.rest.until(self.model, time.time()):
            self.trail.end()
            self.talk.say(self.hub.nothing())
            return False
        self.look_mode()
        self.tell()
        return True

    def tell(self) -> None:
        if self.why:
            (old, t), self.why = self.why, None
            self.talk.say(slots.changed(self.hub.title(old), t, self.hub.title(self.model)))

    def allowed(self, t: Task | None = None) -> bool:
        """Only the currently selected OpenCode model may receive a turn."""
        model = (t or self.crew.front).model
        return model != settings.CALL and model in self.hub.selected_models("brain") and self.hub.fits("brain", model)

    def back(self) -> None:
        """Between two tasks the first model that is ready gets its place again."""
        while (first := self.hub.best(call=False)) and first != self.model:
            rested = self.hub.rest.why(first)
            if self.take(first) and rested:
                note(first, [f"{self.hub.title(first)} is back"], 0, "Changed")
                self.talk.say(f"{self.hub.title(first)} is back.")

    def take(self, model: str, t: Task | None = None) -> bool:
        """An error of OpenCode itself goes up: it would be the same with every model."""
        try:
            self.seat(t, model) if t else self.sit(model)
            return True
        except EngineError as e:
            self.log(f"{model} does not start: {e}")
            t = self.hub.tired("brain", model, {"message": str(e)})
            if not t or t.kind == "offline":
                raise
            return False

    def failed(self, error: dict) -> str:
        """See Conversation.failed. When nobody can go on, the model keeps its place and its memory of the talk."""
        old = self.model
        t = self.hub.tired("brain", old, error)
        if not t:
            self.trail.end()
            return ""
        try:
            self.engine.interrupt(self.talk.session)  # nothing of it may go on beside the new one
        except EngineError as e:
            self.log(f"{old} not stopped: {e}")
            self.trail.end()
            return ""
        offline = t.kind == "offline"
        name, self.changes = self.hub.title(old), self.changes + 1
        if self.changes > MOST:
            self.trail.end()
            self.talk.say(f"{slots.OFFLINE if offline else name + ' ' + slots.STATE[t.kind] + '.'} I tried {self.changes} times, so I stop this task.")
            return "told"
        try:
            while new := self.hub.best(call=False, here=offline):  # a Claude call cannot take over in the middle by itself
                if self.take(new):
                    self.why = old, t
                    if offline:  # otherwise the hub has written it down
                        note(old, [slots.changed(name, t, self.hub.title(new))], 0, "Changed")
                    return "next"
        except EngineError:
            self.trail.end()
            return ""
        if offline:
            return self.wait()
        if self.hub.best() and self.crew.others():  # a Claude call would end them
            self.trail.end()
            self.talk.say(f"{name} {slots.STATE[t.kind]}. Claude can go on when the other tasks are done.")
        elif self.hub.best() and not self.talk.muted.is_set() and not self.talk.quiet:  # a Claude call opens the microphone and speaks
            self.talk.say(slots.changed(name, t, "Claude") + ' Please start a TinTin call again.')
            self.hub.changed.set()
        else:
            self.trail.end()
            self.talk.say(f"{name} {slots.STATE[t.kind]}. {self.hub.nothing()}")
        return "told"

    def wait(self) -> str:
        self.trail.hand_over(self.lock.family)  # what already ran does not run again
        self.fresh = True
        self.talk.say(f"{slots.OFFLINE} I try again for a minute.")
        end = time.monotonic() + TRY_S
        while time.monotonic() < end and not self.talk.quit.is_set() and not self.talk.dropped and not self.talk.stopped.wait(AGAIN_S):
            if self.hub.online():
                return "next"
        self.trail.end()
        return "told"

    # --- the further tasks: nobody waits for an answer here, so everything is told as news ------------
    def first(self, t: Task) -> None:
        while model := self.hub.best(call=False):
            if self.take(model, t):
                return
        t.why = self.hub.nothing()
        raise EngineError("no model for a further task")

    def moved(self, t: Task, error: dict) -> bool:
        """The model of this task stopped. Another one goes on, or t.why says why not."""
        old, trouble = self.hub.title(t.model), self.hub.tired("brain", t.model, error)
        if not trouble:
            return False
        self.engine.interrupt(t.session)  # nothing of it may go on beside the new one
        t.why, t.changes = f"{old} {slots.STATE[trouble.kind]}.", t.changes + 1
        while t.changes <= MOST and (new := self.hub.best(call=False, here=trouble.kind == "offline")):
            if self.take(new, t):
                t.trail.task = t.order
                t.handover, t.why = t.trail.report(not local(new), private.load()), ""
                self.crew.news.put((None, f"{titled(t.name)}: {slots.changed(old, trouble, self.hub.title(new))}"))
                return True
        return False

    def watch(self, off: threading.Event) -> None:
        """A model that was taken off the list stops at once, and one without a sign of life is given up."""
        while not off.wait(1):
            for t in self.crew.others():
                if t.session and not self.allowed(t):
                    self.crew.give_up(t, "Its model is not on your list any more.")
                elif t.silent():
                    self.crew.broken(t, {"type": "provider.timeout", "message": f"no sign of life for {t.patience:.0f} seconds"})

    def done(self, answer: str) -> None:
        self.trail.end(answer)
        if answer:
            self.hub.rest.clear(self.model)
