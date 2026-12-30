"""Study checklist and a local focus/break pair. Timer and Preferences reused from the tested Mark 2 focus module; no background thread or planner dispatch."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import threading
import time
import settings

@dataclass(frozen=True)
class Preferences:
    focus: int = 25
    rest: int = 5
    reminders: bool = False
    next_step: str = ""

    def __post_init__(self):
        if type(self.focus) is not int or not 1 <= self.focus <= 180:
            raise ValueError("Choose 1–180 minutes for focus.")
        if type(self.rest) is not int or not 1 <= self.rest <= 60:
            raise ValueError("Choose 1–60 minutes for a break.")
        if type(self.reminders) is not bool:
            raise ValueError("Choose whether to show reminders.")
        if not isinstance(self.next_step, str) or len(self.next_step) > 240 or not all(
                c.isprintable() for c in self.next_step):
            raise ValueError("Use one line of up to 240 characters for the next step.")

class Timer:
    """Monotonic deadlines, explicit restart, one dismissible in-app notice."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.phase = "ready"
        self.task = ""
        self.notice = ""
        self.prefs = Preferences()
        self._deadline = None
        self._paused = None

    @property
    def active(self):
        return self.phase in ("focus", "break")

    @property
    def paused(self):
        return self._paused is not None

    def start(self, task: str, prefs: Preferences):
        if self.active:
            raise ValueError("End this session before starting another.")
        if not isinstance(task, str) or not task.strip() or len(task) > 320:
            raise ValueError("Choose one task or enter a short task name.")
        self._deadline = self.clock() + prefs.focus * 60
        self.task = task.strip()
        self.prefs = prefs
        self.phase = "focus"
        self.dismiss()

    def dismiss(self):
        self.notice = ""

    def set_reminders(self, enabled):
        self.prefs = replace(self.prefs, reminders=enabled)
        if not enabled:
            self.dismiss()

    def _advance(self, now):
        if not self.active or self.paused or now < self._deadline:
            return
        if self.phase == "focus":
            self.phase = "break"
            self._deadline += self.prefs.rest * 60
            self.notice = "Time for a short break." if self.prefs.reminders else ""
        if now >= self._deadline:
            self.end()
            self.phase = "finished"
            if self.prefs.reminders:
                self.notice = "Break finished. Start again when you’re ready."

    def tick(self):
        now = self.clock()
        self._advance(now)
        if not self.active:
            return 0
        return math.ceil(self._paused if self.paused else self._deadline - now)

    def pause(self):
        now = self.clock()
        self._advance(now)
        if self.active and not self.paused:
            self._paused = self._deadline - now

    def resume(self):
        if self.paused:
            self._deadline = self.clock() + self._paused
            self._paused = None

    def end(self):
        self._deadline = self._paused = None
        self.task = ""
        self.phase = "ready"
        self.dismiss()


# Whole, affirmative local requests. Reuse the call dispatcher normalization,
# but don't infer intent from a keyword anywhere in an utterance.
import re
from live_context import direct_words, normalize_quotes, quoted

_SMALL = {n: i for i, n in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_SMALL["a"] = 1
_TENS = {n: i * 10 for i, n in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_AMOUNT = r"(?:[0-9]{1,3}|[a-z]+(?:[ -][a-z]+){0,4})"
_REQUEST = r"(?:(?:start|begin|set(?: up)?) |i (?:want|need|would like)(?: to (?:start|begin|set(?: up)?))? )"
_ARTICLE = r"(?:a |an |the |my )?"
_FOCUS = r"(?:focus session|focus timer|pomodoro(?: session)?)"
# Explicitly permit the same-request display clarification, not arbitrary
# compound commands or a second action.
_DISPLAY = (r"(?:[,]? (?:(?:so|and) )?(?:(?:can|could) i see (?:it|the timer|the countdown)"
            r" on (?:the|my) screen(?: (?:the )?timer)?|show(?: me)? (?:the )?(?:timer|countdown)"
            r"(?: on (?:the|my) screen)?))?")
_REMIND = r"(?P<remind> and (?:remind|notify) me when (?:it|the focus session|the timer) (?:ends|finishes))?"
_FOCUS_POST = re.compile(_REQUEST + _ARTICLE + _FOCUS + rf"(?: for (?P<amount>{_AMOUNT}) minutes?)?" + _DISPLAY + _REMIND)
_FOCUS_PRE = re.compile(_REQUEST + _ARTICLE + rf"(?P<amount>{_AMOUNT})[- ]minutes? " + _FOCUS + _DISPLAY + _REMIND)
_FOCUS_DIRECT = re.compile(r"(?:start focus|begin focus|i (?:want|need|would like) to focus) for " + rf"(?P<amount>{_AMOUNT}) minutes?" + _DISPLAY + _REMIND)
# The purpose clause makes an otherwise generic timer an explicitly requested focus session.
_FOCUS_TIMER = re.compile(r"(?:set|start|begin) " + _ARTICLE + rf"timer for (?P<amount>{_AMOUNT}) minutes? (?:for|as) " + _ARTICLE + _FOCUS + r"(?: for (?:my |the )?stud(?:y|ies))?" + _DISPLAY + _REMIND)
_LEFT = (r"(?:how (?:much time|many (?:minutes|seconds)) (?:is |are )?(?:left|remaining)|"
         r"how long (?:is )?left|(?:what is|what's) (?:the )?time (?:left|remaining))")
_TARGET = r"(?: (?:on|in|for) (?:the |my )?(?:focus session|focus timer|pomodoro|timer|countdown))?"
_STATUS = re.compile(r"(?:tell me |show me )?" + _LEFT + _TARGET + r"|(?:show(?: me)?|check) (?:the |my )?(?:focus timer|timer|countdown)|is (?:the |my )?focus timer running")
# The reported observation is not permission to start anything; the remaining
# phrase must be strictly a same-topic status query.
_STATUS_OBSERVATION = re.compile(r"i (?:don't|do not|can't|cannot) see (?:the |my )?(?:timer|countdown)[, ]+(?:do we have a count[?, ]+)?(" + _LEFT + _TARGET + r")")
_CHECKLIST = r"(?:study )?(?:plan|tasks|to[- ]do list|checklist)"
_TODAY = r"(?: (?:for )?today)?"
_TASKS_QUERY = re.compile(r"(?:(?:tell me )?(?:what is|what are|what's|what're) (?:my|the) " + _CHECKLIST + _TODAY +
                          r"|(?:show(?: me)?|list|tell me) (?:my|the) " + _CHECKLIST + _TODAY +
                          r"|(?:my )?(?:study )?(?:tasks|plan) today|(?:show(?: me)?|list|tell me) (?:my )?today's " + _CHECKLIST + r")")
_GENERIC = re.compile(r"(?:set|start|begin) " + _ARTICLE + rf"timer for (?P<amount>{_AMOUNT}) minutes?" + _DISPLAY)


def minutes(value):
    """Bounded whole-number minutes; reject alternatives, fractions and guesses."""
    if value.isascii() and value.isdigit():
        number = int(value)
    else:
        words = value.replace("-", " ").split()
        number = 0
        if words[:2] == ["one", "hundred"]:
            number, words = 100, words[2:]
            if words[:1] == ["and"]:
                words = words[1:]
                if not words:
                    raise ValueError("Choose 1–180 whole minutes for focus.")
        if len(words) == 1 and words[0] in (_SMALL | _TENS):
            number += (_SMALL | _TENS)[words[0]]
        elif len(words) == 2 and words[0] in _TENS and 1 <= _SMALL.get(words[1], 0) <= 9:
            number += _TENS[words[0]] + _SMALL[words[1]]
        elif words or not number:
            raise ValueError("Choose 1–180 whole minutes for focus.")
    if not 1 <= number <= 180:
        raise ValueError("Choose 1–180 whole minutes for focus.")
    return number

class Study:
    """One local goal/checklist and reusable focus/break timer; settings already persist."""
    def __init__(self, clock=time.monotonic):
        self.timer = Timer(clock)
        self.lock = threading.RLock()

    @staticmethod
    def _line(value, limit=160):
        if not isinstance(value, str) or not (value := value.strip()) or len(value) > limit or not value.isprintable():
            raise ValueError(f"Use one short line (up to {limit} characters).")
        return value

    @staticmethod
    def _prefs(s):
        try:
            return Preferences(s["study_focus"], s["study_rest"], s["study_reminders"])
        except (ValueError, KeyError, TypeError):
            return Preferences()

    def timer_state(self):
        """Advance from the shared monotonic clock; no dashboard or task text required."""
        with self.lock:
            seconds = self.timer.tick()
            return {"phase": self.timer.phase, "seconds": seconds, "paused": self.timer.paused,
                    "active": self.timer.active, "notice": self.timer.notice.replace("\u2019", "'")}

    def state(self, s=None):
        with self.lock:
            s = settings.load() if s is None else s
            tasks = list(dict.fromkeys(t for t in s["study_tasks"] if isinstance(t, str) and 0 < len(t) <= 160 and t.isprintable()))[:80]
            done = [t for t in tasks if t in s["study_done"]]
            prefs = self._prefs(s)
            snapshot = self.timer_state()
            return {"goal": s["study_goal"], "tasks": tasks, "done": done,
                    "focus": prefs.focus, "rest": prefs.rest, "reminders": prefs.reminders,
                    "task": self.timer.task, **snapshot}

    def action(self, name, value=None):
        with self.lock:
            s = self.state()
            tasks, done = s["tasks"], s["done"]
            if name in ("add", "plan"):
                if name == "plan":
                    if not isinstance(value, dict) or set(value) != {"goal", "steps"} or not isinstance(value["steps"], list) or len(value["steps"]) > 12:
                        raise ValueError("Choose one goal and up to twelve short steps.")
                    goal = self._line(value["goal"], 100)
                    steps = [self._line(x) for x in value["steps"]] or [
                        f"Review and outline: {goal}", f"Practice from memory: {goal}", f"Review mistakes: {goal}"]
                else:
                    goal, steps = s["goal"], [self._line(value)]
                merged = list(dict.fromkeys(tasks + steps))
                if len(merged) > 80:
                    raise ValueError("Keep the checklist to 80 steps.")
                settings.change(study_goal=goal, study_tasks=merged)
            elif name in ("complete", "reopen"):
                if value not in tasks:
                    raise ValueError("Choose a study task.")
                settings.change(study_done=[t for t in tasks if t in (set(done) | {value} if name == "complete" else set(done) - {value})])
            elif name == "start":
                if self.timer.active:
                    raise ValueError("End this session before starting another.")
                if not isinstance(value, dict) or set(value) != {"task", "focus", "rest", "reminders"}:
                    raise ValueError("Choose a task, focus length and break length.")
                raw_task = value["task"]
                task = "Focus session" if raw_task == "" else self._line(raw_task)
                if raw_task != "" and (task not in tasks or task in done):
                    raise ValueError("Choose an unfinished study task.")
                prefs = Preferences(value["focus"], value["rest"], value["reminders"])
                settings.change(study_focus=prefs.focus, study_rest=prefs.rest, study_reminders=prefs.reminders)
                self.timer.start(task, prefs)
            elif name in ("pause", "resume", "end", "dismiss"):
                getattr(self.timer, name)()
            else:
                raise ValueError("Unknown study action.")
            return self.state()

    def _time_left(self):
        state = self.timer_state()
        if not state["active"]:
            return ("The last focus and break session is finished. No TinTin focus session is running."
                    if state["phase"] == "finished" else "No TinTin focus session is running.")
        mins, secs = divmod(state["seconds"], 60)
        pieces = []
        if mins:
            pieces.append(f"{mins} minute{'s' if mins != 1 else ''}")
        if secs or not pieces:
            pieces.append(f"{secs} second{'s' if secs != 1 else ''}")
        phase = "break" if state["phase"] == "break" else "focus session"
        paused = "Paused. " if state["paused"] else ""
        return paused + " and ".join(pieces) + f" left in your {phase}. This is the local TinTin timer."

    def _checklist(self):
        s = self.state()
        pending = [task for task in s["tasks"] if task not in s["done"]]
        lines = ["Your local study checklist" + (f" for {s['goal']}." if s["goal"] else ".")]
        if not s["tasks"]:
            lines.append("There are no study tasks saved.")
        for label, rows in (("Pending", pending), ("Completed", s["done"])):
            if rows:
                lines.append(f"{label} ({len(rows)}): " + "; ".join(rows[:6]) + ("; more on the Study page." if len(rows) > 6 else "."))
        return " ".join(lines) + " This is not a dated calendar or daily schedule."

    def spoken(self, said):
        """Whole local owner commands only; no model, device or external call."""
        if not isinstance(said, str) or not said or len(said) > 250 or quoted(said):
            return None
        text = normalize_quotes(said)
        text = re.sub(r"^(?:(?:so|okay|ok|well|um|uh|yeah|please|now)[, ]+)+", "", text, flags=re.I)
        text = re.sub(r"^for (?:the |my )?(?:focus|study) task[, ]+", "", text, flags=re.I)
        text = " ".join(direct_words(text).strip().rstrip(".!?").split())
        command = text.lower()
        controls = {f"{verb} {kind}": action for verb, action in
                    (("pause", "pause"), ("resume", "resume"), ("end", "end"), ("stop", "end"))
                    for kind in ("pomodoro", "focus session", "focus timer")}
        try:
            if _STATUS.fullmatch(command) or _STATUS_OBSERVATION.fullmatch(command):
                return self._time_left()
            if _TASKS_QUERY.fullmatch(command):
                return self._checklist()
            if command.startswith("add study task "):
                self.action("add", text[len("add study task "):])
                return "Study task added."
            if match := (_FOCUS_POST.fullmatch(command) or _FOCUS_PRE.fullmatch(command) or _FOCUS_DIRECT.fullmatch(command) or _FOCUS_TIMER.fullmatch(command)):
                s = self.state()
                # A focus session can be useful by itself. Use the existing next
                # unfinished step if present; never add a checklist entry implicitly.
                task = next((t for t in s["tasks"] if t not in s["done"]), "")
                pomodoro = "pomodoro" in command
                focus = minutes(match["amount"]) if match["amount"] else (25 if pomodoro else s["focus"])
                rest = 5 if pomodoro else s["rest"]
                reminders = s["reminders"] or bool(match.groupdict().get("remind"))
                self.action("start", {"task": task, "focus": focus, "rest": rest, "reminders": reminders})
                return (f"Focus started for {focus} minute{'s' if focus != 1 else ''}. Look at the countdown on the TinTin tile."
                        + (" I'll show a local visual break reminder." if match.groupdict().get("remind") else ""))
            if match := _GENERIC.fullmatch(command):
                duration = minutes(match["amount"])
                return f"Do you mean a {duration}-minute focus session, or a regular countdown? For focus, say start a {duration}-minute focus session."
            if command in controls:
                action = controls[command]
                s = self.state()
                if not s["active"]:
                    return "No focus session is running."
                self.action(action)
                return {"pause": "Focus paused.", "resume": "Focus resumed.", "end": "Focus ended."}[action]
        except ValueError as exc:
            return str(exc)
        return None
