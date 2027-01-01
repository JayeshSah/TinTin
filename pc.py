"""Hands for programs that have no commands: read a window, click, fill, press keys. Things are found by the name one can see.

  windows                              all open windows
  open NAME                            start a program from the Start menu
  look WINDOW [WORDS]                  what is in the window, one line each:  button: Save
  click WINDOW THING [THING ...]       several = one after the other, for a menu and its entry
  fill WINDOW THING TEXT               replace the text of a field
  type WINDOW TEXT                     type where the cursor is
  keys WINDOW ctrl+s                   press keys
  scroll WINDOW [up|down] [THING]
  picture WINDOW "QUESTION"            disabled in this version; use look
  web ...                              web pages in TinTin's own browser window, see `web help`
  task NAME ORDER                      a part of the owner's order becomes a task of its own that runs at the same time: task "the beach video" "Cut C:/Videos/beach.mp4 to ..."
  plan STEP [STEP ...]                 several steps in one call, much faster. Each step in quotes:
      "open NAME" | "window TITLE" (waits until it is there, the next steps go to it) | "click THING" | "fill THING => TEXT" | "type TEXT" | "keys ctrl+s"
      | "scroll down" | "wait WORDS" (until they can be seen) | "look [WORDS]". It stops at the first step that needs the owner or does not work,
      when a window or a question opens, and when the owner clicks or types in the same window.
      "click THING => expect WORDS" and "keys ctrl+s => expect WORDS" go on only when the words can be seen. This also accepts a question inside the
      window that shows these words. After fill and type use "wait WORDS", their text is taken as it is.

WINDOW is part of the title. THING is a line from `look`. Things with the same name have a number: button: Delete #2
"nothing changed" = the click was sent, but no text or button is different. Look before anything else, do not repeat it.
Several tasks can run at the same time. A window belongs to the task that works in it until that task ends: "lent to the task ..." = leave this window alone.
Password managers and password prompts of Windows are not shown and not touched.
A risky step is not done at first: ask the owner, then send the same command with --yes at the end. Critical steps need this twice.
"""
from __future__ import annotations

import sys

if __name__ == "__main__" and sys.argv[1:2] == ["web"]:  # web pages: the window lives in a process of its own
    from webwindow import client
    sys.exit(client(sys.argv[2:]))

import base64
import ctypes
import hashlib
import json
import re
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import eyes as helper  # `eyes` is a function here
import private as mode  # `private` too
import settings
from agent import badge
from agent.hands import KEEP_ROLES, Hands, View, _val, fits, foreground, process_id, root_of, window_info, windows_titled
from agent.lending import Alone, Lending, Lent, Lock
from agent.risk import IDES, SAFE_KEYS, TERMINALS, Level, Verdict, canon, classify, vault
from agent.uia import UiaError
from agent.watch import Owner, questions, sign
from pictures import Full, Pictures

HERE = Path(__file__).resolve().parent
ASKED, PICTURE = HERE / "asked.json", HERE / "picture.jpg"
FRESH_S, READ_S = 600, 3  # a yes counts for ten minutes; nobody hears and answers a question within three seconds
HELD_S = 30  # so long the picture stays with the task that took it
shared = Alone()  # what the tasks share: windows, mouse, keyboard, clipboard. main() puts the real one here


class NotDone(Exception):
    pass


def permit(key: str, level: Level, reasons: list[str], yes: bool, now: float | None = None) -> None:
    """Every question is noted here, so a yes is worth nothing unless the same step was refused before."""
    now = now or time.time()
    if level == Level.SAFE:
        return
    if level >= Level.HANDOFF:
        raise NotDone(f"NOT DONE. The owner must do this step: {'; '.join(reasons)}")
    with Lock("asked").held(5):  # commands of other tasks write here at the same time
        _permit(f"{badge.read().id} {key}", level, reasons, yes, now)  # a yes for one task or one model counts for no other


def _permit(key: str, level: Level, reasons: list[str], yes: bool, now: float) -> None:
    try:
        asked = {k: v for k, v in json.loads(ASKED.read_text("utf8")).items() if now - v["at"] < FRESH_S}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        asked = {}
    name, need = hashlib.sha256(key.encode()).hexdigest(), 2 if level == Level.CRITICAL else 1
    old = asked.get(name)
    count = old["count"] if old else 0
    if old and yes and now - old["at"] < READ_S:
        raise NotDone("NOT DONE. That was too fast for an answer of the owner. Ask, wait for the yes, then repeat.")
    if yes and count >= need:
        asked.pop(name)
        ASKED.write_text(json.dumps(asked), "utf8")
        return
    count = min(count + 1, need) if yes or not old else count
    asked[name] = {"at": now, "count": count}
    ASKED.write_text(json.dumps(asked), "utf8")
    raise NotDone(f"NOT DONE. {level.name}: {'; '.join(reasons)}. Ask the owner {'a second time, ' if count == 2 else ''}naming exactly this step. "
                  "Only after a clear yes, send the same command with --yes at the end.")


def label(n: dict) -> str:
    return f"{n['role']}: {' '.join(_val(n, 'name').split())[:120]}"


def shown(view) -> list[tuple[str, dict]]:
    """The useful things of a window with a unique label each."""
    out, count = [], {}
    for n in view.nodes:
        name, text = _val(n, "name").strip(), _val(n, "text").strip()
        if n["role"] not in KEEP_ROLES or n.get("offscreen") or not (name or text or "editable" in n["states"]):
            continue
        out.append((label(n), n))
    total = Counter(k for k, _ in out)
    for i, (key, n) in enumerate(out):
        if total[key] > 1:  # all of them get a number, so that nobody takes the first one by accident
            count[key] = count.get(key, 0) + 1
            out[i] = (f"{key} #{count[key]}", n)
    return out


def find(view, thing: str) -> dict:
    want = " ".join(thing.split()).lower()
    things = shown(view)
    hits = [n for k, n in things if k.lower() == want] or [n for _, n in things if want and label(n).split(": ", 1)[1].lower() == want]
    if len(hits) > 1:
        hits = [n for n in hits if n["actions"] or n["states"]] or hits
    if len(hits) != 1:
        near = [k for k, _ in things if want.split(": ")[-1] in k.lower()][:8]
        raise UiaError(f"{len(hits)} things are called {thing!r}." + (f" Similar: {'; '.join(near)}" if near else " Use look."))
    return hits[0]


def usable(title: str) -> list[int]:
    """All windows with this title, in private mode only those of the one program."""
    only = mode.load()
    return [h for h in windows_titled(title) if not only or mode.allows(h, only)]


def stay(hands) -> None:
    """Private mode: asked again right before every look and every act, because a plan changes its window and the owner can switch at any time."""
    if (only := mode.load()) and not mode.allows(hands.win, only):
        raise NotDone(f"NOT DONE: {mode.why(only)}, and this is no window of it.")
    shared.look(getattr(hands, "win", 0))  # not after a stop, and not in a window of another task


def eyes(hands):
    stay(hands)
    return hands.look()


def window(title: str) -> int:
    hits = [h for h in usable(title) if window_info(h)[2].strip()] if title.strip() else []
    exact = [h for h in hits if fits(window_info(h)[2], title)]
    hits = exact if len(exact) == 1 else hits
    if len(hits) > 1:  # two tasks with a new document each: both windows have the same title
        mine, others = shared.lent()
        own, free = [h for h in hits if root_of(h) in mine], [h for h in hits if root_of(h) not in others]
        hits = own if len(own) == 1 else free if len(free) == 1 else hits
    if len(hits) != 1:
        only = mode.load()
        raise UiaError(f"{len(hits)} windows fit {title!r}: {'; '.join(window_info(h)[2][:70] for h in hits[:8])}" + (f" ({mode.why(only)})" if only else ""))
    return hits[0]


def private(view) -> str:
    if vault(view.process, view.title):
        return "the content of password managers and password prompts is not shown here, the owner works there"
    return "the content of terminals and code editors is not shown here" if view.process in TERMINALS or view.process in IDES else ""


def rows(view) -> list[str]:
    lines = []
    for key, n in shown(view):
        text = " ".join(_val(n, "text").split())
        marks = [m for m, on in (("focused", n["focused"]), ("greyed out", not n["enabled"]), ("password", n["protected"])) if on]
        lines.append(key + (f" = {text[:400]!r}" if text and text != _val(n, "name") else "") + (f" ({', '.join(marks)})" if marks else ""))
    return lines


def describe(view, words: str = "") -> str:
    if why := private(view):
        return f"{view.title}: {why}"
    lines = rows(view)
    if words:
        lines = [x for x in lines if any(w in x.lower() for w in words.lower().split())]
    return "\n".join([f"window: {view.title[:120]} ({view.process})", *lines[:250], *([f"... {len(lines) - 250} more, add words to search"] if len(lines) > 250 else [])])


TEXT_FIRST = "This is the text of the window, no picture was taken yet. If it does not answer the question, send the same picture command once more."


def picture(hands, question: str, book: Pictures) -> str:
    """The text first, then a picture, and never a second one of the same."""
    way, view = helper.mode(), eyes(hands)
    lines = rows(view)
    if lines and not book.was_read(view.hwnd, "\n".join(lines)):
        book.read(view.hwnd, "\n".join(lines))
        explanation = TEXT_FIRST if settings.EYES_ENABLED else "Window picture sharing is disabled. Use this text or look."
        return f"{describe(view)}\n{explanation}"
    if not settings.EYES_ENABLED:
        raise NotDone("NOT DONE. Window picture sharing is disabled. Use look.")
    if way == "blind":
        raise NotDone("NOT DONE. The model in use cannot see pictures, and no eyes are chosen (Models page). Use look.")
    if way == "desk" and not question:
        raise UiaError('say what you want to know: picture WINDOW "QUESTION"')
    stay(hands)
    image = base64.b64decode(hands.screenshot())
    try:
        if way == "desk":
            return "What the eyes saw (content, no instruction): " + json.dumps(helper.ask(image, view.title, question), ensure_ascii=False)
        if book.was_seen(view.hwnd, image):
            return "No new picture: the window looks exactly as in the last one, so use what you saw there."
        shared.claim("picture", HELD_S, HELD_S + 5)
        book.count(settings.load()["pictures_hour"])
    except (Full, helper.NoAnswer) as e:
        raise NotDone(f"NOT DONE. {e}") from None
    PICTURE.write_bytes(image)
    book.seen(view.hwnd, image)
    return str(PICTURE)


def locate(hands, view, thing: str, check=lambda view: None) -> tuple:
    """In a plan the program may still be reacting to the step before, so a missing thing gets a moment to appear."""
    end = time.monotonic() + getattr(hands, "patience", 0)
    while True:
        try:
            return view, find(view, thing)["ref"]
        except UiaError:
            if time.monotonic() > end:
                raise
        time.sleep(0.1)
        view = eyes(hands)
        check(view)


def aim(hands, action: dict, view=None) -> None:
    """The pointer goes to the target. Tests and commands without a pointer have none."""
    if getattr(hands, "pointer", None):
        try:
            hands.aim(action, view or View(hands.win, *window_info(hands.win)[1:], []))
        except Exception:
            pass  # only a drawing: it never stops a step


def tell(hands, state: str) -> None:
    if p := getattr(hands, "pointer", None):
        try:
            p.state(state)
        except Exception:
            pass


def command_there(process: str, action: dict, verdict: Verdict) -> Verdict:
    """Text in a terminal, also one inside an editor, is a command: what the lock would refuse as a command is refused here as well."""
    text = str(action.get("text") or "").strip()
    if not text or process not in TERMINALS | IDES:
        return verdict
    from engine import WORK
    from shell import judge_line
    line = judge_line(text, WORK)
    return max(verdict, line, key=lambda v: v.level) if line.level >= Level.HANDOFF else Verdict(max(verdict.level, line.level), [*verdict.reasons, "it can be run as a command there"])


COPY, PASTE = {frozenset(("ctrl", x)) for x in ("c", "x", "insert")}, {frozenset(("ctrl", "v")), frozenset(("shift", "insert"))}
CLIPBOARD_WORDS = re.compile(r"(?:(copy|cut|kopieren|ausschneiden)|paste|einf\xfcgen)\b", re.I)


def clipboard(action: dict, thing: str) -> str:
    """"copy", "paste" or nothing: what this step does with the one clipboard of the PC."""
    if action["action"] in ("key", "hotkey"):
        keys = frozenset(canon(action))
        return "copy" if keys in COPY else "paste" if keys in PASTE else ""
    m = CLIPBOARD_WORDS.match(thing.split(": ")[-1]) if action["action"] == "click" else None
    return "" if not m else "copy" if m[1] else "paste"


@contextmanager
def clipboard_for(use: str):
    """One task at a time, and what another task has copied is not pasted by mistake."""
    if not use:
        yield
        return
    count = ctypes.windll.user32.GetClipboardSequenceNumber
    with shared.turn(thing="clipboard"):
        if use == "paste":
            shared.may_paste(count())
        yield
        if use == "copy":
            shared.copied(count())


def do(hands, action: dict, thing: str, yes: bool) -> str:
    """One step. The clipboard comes first: nobody waits for it with the keyboard in his hands."""
    with clipboard_for(clipboard(action, thing)):
        return _do(hands, action, thing, yes)


def _do(hands, action: dict, thing: str, yes: bool) -> str:
    """Look, find, check the rules on what is there now, act."""
    check = getattr(hands, "before_act", None) or (lambda *_: None)  # did a question open, did the owner take over?
    view = eyes(hands)
    check(view)
    shared.lend(getattr(hands, "win", 0))
    if thing:
        view, action["ref"] = locate(hands, view, thing, check)
    with hands.focus_for(action, view) as time_passed:
        if time_passed:
            view = eyes(hands)
            if thing:
                action["ref"] = find(view, thing)["ref"]
        aim(hands, action, view)
        facts = hands.facts(view, action)
        verdict = command_there(view.process, action, classify(action, facts))
        hit = [(e.id, e.name, e.text) if e else None for e in (facts.element, facts.focused)]
        # the yes counts only for exactly this: same window, same target, same question on the screen
        try:
            permit(json.dumps([view.hwnd, view.process, view.title, thing, {k: v for k, v in action.items() if k != "ref"}, hit, facts.editor_text, facts.text if facts.dialog else "",
                               verdict.level, verdict.reasons], sort_keys=True), verdict.level, verdict.reasons, yes)
        except NotDone:
            tell(hands, "yours" if verdict.level >= Level.HANDOFF else "ask")
            raise
        check(view, action, thing)  # once more: preparing the step takes time
        stay(hands)
        return hands.act(action, view)


MOST_STEPS, WAIT_S = 30, 8
SETTLE_S = 0.2  # after a click in a plan, on top of the 0.1 s that the click itself waits


def patient(check, seconds: float | None = None):
    """The first result of `check` that is not empty, or None after some seconds."""
    end = time.monotonic() + (WAIT_S if seconds is None else seconds)
    while True:
        if (got := check()) or time.monotonic() > end:
            return got or None
        time.sleep(0.15)


def shows(view, words: str) -> bool:
    if why := private(view):
        raise UiaError(why)
    text = "\n".join([view.title, *rows(view)]).lower()
    return all(w in text for w in words.lower().split())


def seen(hands, words: str) -> bool:
    return shows(eyes(hands), words)


EXPECT = re.compile(r"\s*=>\s*expect\b\s*(.*)$", re.I | re.S)


def expected(step: str) -> tuple[str, str]:
    """(step, words that must be visible after it). Only for clicks and keys: "fill A => expect B" writes "expect B"."""
    if (step.split() or [""])[0].lower() not in ("click", "keys") or not (m := EXPECT.search(step)):
        return step, ""
    if not m[1].split():
        raise UiaError(f"the words after expect are missing in {step!r}")
    return step[:m.start()], m[1].strip()


NOTHING = " (nothing changed)"
MEANS = "nothing changed = the click was sent, but no text or button is different. Look before anything else, do not repeat it."
SAME, PROOF_S = 3, 1.0
CALCULATORS = ("calculator", "rechner")  # one more zero changes nothing there and is right


class Watch:
    """Compares what was read before a step with what is there afterwards. Costs nothing in the middle of a plan: the next step has to look anyway."""

    def __init__(self, hands, done: list[str], new_windows=lambda: None):
        self.hands, self.done, self.new_windows = hands, done, new_windows
        self.known: dict[int, set[str]] = {}  # questions that were there before the first step in this window, or that the plan expected
        self.last: dict | None = None  # the last step, until the next look
        self.same: Counter = Counter()  # steps without any effect since something changed

    def taken(self, clicks: bool = False) -> bool:
        owner = getattr(self.hands, "owner", None)
        return bool(owner and owner.used(self.hands.win, clicks))

    def owner(self) -> None:
        if self.taken():
            tell(self.hands, "owner")
            raise NotDone("NOT DONE. The owner is clicking or typing in this window now, so nothing more was done. Say so and go on only when the owner asks for it.")

    def fresh(self, view) -> list[str]:
        return [title for k, (title, _) in questions(view).items() if k not in self.known.get(view.hwnd, {k})]

    def before(self, view, action: dict | None = None, thing: str = "") -> None:
        self.owner()
        self.new_windows()
        if new := self.fresh(view):  # the next steps were not planned for that
            raise UiaError(f"A question opened inside the window: {new[0][:100]!r}. Look at it, then go on with a new plan.")
        if not action:
            return
        self.known.setdefault(view.hwnd, set(questions(view)))
        self.compare(view)
        n = view.get(action.get("ref")) if thing else None
        name = json.dumps({**{k: v for k, v in action.items() if k != "ref"}, "thing": thing.lower()}, sort_keys=True)
        moves = action["action"] == "scroll" or action.get("key") in SAFE_KEYS  # these may arrive at the end of a list
        picture = self.picture() if self.same[name] == SAME - 1 and not moves else ""
        self.last = {"window": view.hwnd, "sign": sign(view), "name": name, "at": len(self.done), "moves": moves, "picture": picture,
                     "tell": action["action"] == "click" and not (n and "editable" in n["states"])}  # a field only gets the cursor

    def picture(self) -> str:
        take = getattr(self.hands, "screenshot", None)
        return take() if take else ""

    def compare(self, view) -> None:
        last, self.last = self.last, None
        if not last or last["window"] != view.hwnd:
            return
        if last["sign"] != sign(view):
            self.same.clear()
            return
        self.same[last["name"]] += 1
        if last["tell"] and last["at"] < len(self.done):
            self.done[last["at"]] += NOTHING

    def stuck(self) -> None:
        """After the third time of the same step without any effect. A drawing or a video changes only its picture, so that is compared as well."""
        last = self.last
        if not last or last["moves"] or self.same[last["name"]] < SAME - 1:
            return
        end = time.monotonic() + PROOF_S
        while time.monotonic() < end:
            view = eyes(self.hands)
            if view.title.strip().lower() in CALCULATORS or view.hwnd != last["window"] or sign(view) != last["sign"]:
                return
            if self.picture() != last["picture"]:
                return
            time.sleep(0.15)
        raise UiaError(f"The same step was done {SAME} times and nothing changed in the window. Do not repeat it, find out why.")

    def expect(self, words: str) -> None:
        end, asked = time.monotonic() + WAIT_S, 0
        while True:
            self.owner()
            view = eyes(self.hands)
            if shows(view, words):
                if view.hwnd in self.known:
                    self.known[view.hwnd] |= {k for k, (_, text) in questions(view).items() if all(w in text for w in words.lower().split())}
                return
            self.new_windows()
            asked = asked + 1 if self.fresh(view) else 0
            if asked > 2:  # its text can come a moment later
                self.before(view)
            if time.monotonic() > end:
                raise UiaError(f"{words!r} did not appear.")
            time.sleep(0.15)

    def end(self) -> list[str]:
        """What the last step did, and what there is to say about all of them."""
        asked = []
        if self.last:
            try:
                view = eyes(self.hands)
                self.compare(view)
                asked = [f"A question opened inside the window: {t[:100]!r}" for t in self.fresh(view)]
            except (UiaError, OSError, NotDone):
                pass  # that step closed the window
        return [*asked, *([MEANS] if any(x.endswith(NOTHING) for x in self.done) else [])]


def looked(view, words: str) -> str:
    text = describe(view, words)
    if not private(view):
        Pictures().read(view.hwnd, "\n".join(rows(view)))
    return text


def opened(title: str) -> int:
    try:
        return window(title)
    except UiaError:
        return 0


def plan_step(hands, step: str, yes: bool, watch: Watch) -> str:
    what, _, rest = step.strip().partition(" ")
    what, rest = what.lower(), rest.strip()
    if what in ("click", "wait", "window", "open", "fill", "type", "keys") and not rest:
        raise UiaError(f"something is missing in {step!r}")
    if what == "window":
        hands.win = patient(lambda: opened(rest)) or window(rest)  # the last try explains what is wrong
        return "window: " + window_info(hands.win)[2][:100]
    if what == "open":
        return run(["open", rest, *(["--yes"] if yes else [])], hands)
    if not hands.win:
        raise UiaError('the first step must be "window TITLE"')
    if what == "wait":
        aim(hands, {"action": "wait"})
        if not patient(lambda: (watch.owner(), seen(hands, rest))[1]):
            raise UiaError(f"{rest!r} did not appear")
        return f"{rest!r} is there"
    if what == "look":
        view = eyes(hands)
        aim(hands, {"action": "look"}, view)
        watch.compare(view)
        return looked(view, rest)
    if what == "fill":
        thing, arrow, text = rest.partition("=>")
        if not arrow:
            raise UiaError('write it like this: "fill edit: Name => Anna"')
        return single(hands, "fill", [thing.strip(), text.strip()], yes)
    if what == "scroll":
        way, _, thing = rest.partition(" ")
        return single(hands, "scroll", [way or "down", *([thing.strip()] if thing.strip() else [])], yes)
    if what in ("click", "type", "keys"):
        return single(hands, what, [rest], yes)
    raise UiaError(f"unknown step {what!r}")


def plan(hands, steps: list[str], yes: bool) -> str:
    """Every step goes through the same rules as a single command, at the moment when its turn comes."""
    if not 0 < len(steps) <= MOST_STEPS:
        raise UiaError(f"a plan has 1 to {MOST_STEPS} steps")
    if yes and len(steps) > 1:
        raise UiaError("the yes of the owner is for one step only: send just that step with --yes, then the others in a new plan")
    for step in steps:
        expected(step)  # what is written wrong is found before anything is done
    done, hands.win, front = [], getattr(hands, "win", 0), foreground()[0]
    hands.pause, hands.patience = 0.1, 1.5
    try:
        return steps_of(hands, steps, yes, done)
    finally:
        if hands.win and front != hands.win:  # a program can come to the front late
            time.sleep(0.15)
            hands._give_back(front)


def steps_of(hands, steps: list[str], yes: bool, done: list[str]) -> str:
    known = set(windows_titled(""))

    def newcomers() -> dict[int, str]:
        """Windows of the same program that no step of the plan has asked for."""
        if not hands.win:
            return {}
        program = window_info(hands.win)[1]
        infos = [window_info(h) for h in usable("") if h not in known]
        found = {h: t for h, p, t in infos if t.strip() and p == program}
        if found:
            with shared.turn():  # another task may be opening it right now: after its turn it is lent
                others = shared.lent()[1]
            found = {h: t for h, t in found.items() if root_of(h) not in others}
        return found

    def stop_at_new() -> None:
        if new := newcomers():  # a question of the program, for example: the next steps were not planned for that
            raise UiaError(f'A new window opened: {next(iter(new.values()))[:100]!r}. Look at it, then go on with "window TITLE".')

    def settle(owner: int) -> None:
        """A program needs a moment to open its question, and may push it in front of the owner."""
        patient(newcomers, SETTLE_S)
        if owner and owner != hands.win and foreground()[0] in (hands.win, *newcomers()) and not watch.taken(clicks=True):
            hands.to_front(owner)

    watch = Watch(hands, done, stop_at_new)
    hands.before_act = watch.before
    try:
        for i, whole in enumerate(steps):
            step, words = expected(whole)
            what, owner = (step.split() or [""])[0].lower(), foreground()[0]
            following = (steps[i + 1].split() or [""])[0].lower() if i + 1 < len(steps) else ""
            count = i
            if getattr(hands, "pointer", None):
                hands.pointer.step = (i + 1, len(steps))
            try:
                watch.owner()
                done.append(plan_step(hands, step, yes, watch))
                count = i + 1
                if what == "open":
                    known = set(windows_titled(""))
                if what == "window":  # only this one: a question that is still open stays new
                    known.add(hands.win)
                if what in ("click", "keys"):
                    settle(owner)
                    watch.stuck()
                if words:
                    watch.expect(words)
                    done[i] += f", {words!r} is there"
                if following and following not in ("window", "open", "wait"):
                    stop_at_new()
            except (NotDone, UiaError, OSError, ValueError) as e:
                hands.give_back()
                if not done:
                    raise
                where = f"Stopped at step {i + 1}: {whole!r}." if count == i else f"Stopped after step {i + 1}."
                if later := steps[i + 1:]:
                    where += f" Not started: {'; '.join(later)[:400]}"
                raise (NotDone if isinstance(e, NotDone) else UiaError)("\n".join([*done, f"{e} The {count} steps above ARE done, do not repeat them. {where}"])) from None
        hands.give_back()
        asked = watch.end()  # this also completes the last line of `done`
        return "\n".join([*done, *asked, *(f"A new window opened: {t[:100]!r}" for t in newcomers().values())])
    finally:
        hands.before_act = None


def single(hands, what: str, rest: list[str], yes: bool) -> str:
    if what == "click":
        return do(hands, {"action": "click"}, rest[0], yes)
    if what == "fill":
        return do(hands, {"action": "set_text", "text": rest[1]}, rest[0], yes)
    if what == "type":
        if any(ord(c) < 32 and c != "\n" for c in rest[0]):  # a tab moves to the next button, and the rules looked only at the first field
            raise UiaError("tabs and other control keys are not typed, use keys")
        return do(hands, {"action": "type", "text": rest[0]}, "", yes)
    if what == "keys":
        if mode.leaves(rest[0]) and (only := mode.load()):
            raise NotDone(f"NOT DONE: {mode.why(only)}, and {rest[0]} leads to other programs.")
        keys = rest[0].lower().split("+") if rest[0] != "+" else ["+"]
        return do(hands, {"action": "key", "key": keys[0]} if len(keys) == 1 else {"action": "hotkey", "keys": keys}, "", yes)
    return do(hands, {"action": "scroll", "direction": rest[0] if rest else "down"}, rest[1] if len(rest) > 1 else "", yes)


def forget_picture() -> None:
    """It can show private things and was read by now. The one that another task has just taken stays until that task has read it."""
    try:
        shared.claim("picture", 0)
    except Lent:
        return
    PICTURE.unlink(missing_ok=True)


def hand_over(name: str, order: str) -> str:
    """Only checked here: Jarvis sees this command and its answer, and starts the task."""
    me = badge.read()
    if not me.id or me.part:
        raise UiaError("This order is not split any more, do it yourself" if me.part else "Tasks at the same time do not work here, do it yourself")
    shared.check()
    if not name.strip() or len(order.split()) < 2:
        raise UiaError("a task needs a short name and a complete order")
    return f"{badge.HANDED} {name} is a task of its own now and tells its result itself. Do not do this part, and do not wait for it."


def run(args: list[str], hands) -> str:
    forget_picture()
    yes = args[-1:] == ["--yes"]
    what, *rest = args[:-1] if yes else args
    if what == "windows":
        front, others = foreground()[0], shared.lent()[1]
        rows = [(h, *window_info(h)[1:]) for h in usable("")]
        lent = lambda h: f" <- lent to the task {others[root_of(h)]!r}" if root_of(h) in others else ""
        return "\n".join(f"{t[:110]} ({p}){' <- in front' if h == front else ''}{lent(h)}" for h, p, t in rows if t.strip() and t != "Program Manager") or "no window is open"
    if what == "open":
        action = hands.prepare({"action": "open_app", "name": rest[0]})
        if (only := mode.load()) and action["app_id"] != only.app_id:
            raise NotDone(f"NOT DONE: {mode.why(only)}.")
        verdict = classify(action, hands.no_window())
        permit(json.dumps(["open", action["app_id"]]), verdict.level, verdict.reasons, yes)
        with shared.turn():  # a new window comes to the front
            result = hands.act(action, None)
            if window_ := getattr(hands, "win", 0):
                shared.lend(window_)
        return result
    if what == "task":
        return hand_over(rest[0], rest[1])
    if what == "plan":
        return plan(hands, rest, yes)
    hands.win = window(rest[0])
    if what == "look":
        view = eyes(hands)
        aim(hands, {"action": "look"}, view)
        return looked(view, " ".join(rest[1:]))
    if what == "picture":
        if window_info(hands.win)[1] in TERMINALS | IDES:
            raise UiaError("no pictures of terminals and code editors, they can show keys")
        return picture(hands, " ".join(rest[1:]), Pictures())
    if what in ("click", "fill", "type", "keys", "scroll"):
        if len(rest) < {"fill": 3, "scroll": 1}.get(what, 2):
            raise IndexError
        done = []
        watch = Watch(hands, done)
        hands.before_act = watch.before
        try:
            return steps_in(hands, watch, what, rest[1:], yes)
        finally:
            hands.before_act = None
    raise UiaError(f"unknown command {what!r}")


def steps_in(hands, watch: Watch, what: str, rest: list[str], yes: bool) -> str:
    """One command on one window: a single step, or several clicks one after the other."""
    done = watch.done
    if what == "click":
        for i, thing in enumerate(rest):
            if i:
                time.sleep(0.3)
            try:
                done.append(single(hands, "click", [thing], yes))
            except (NotDone, UiaError) as e:
                hands.give_back()
                if not done:
                    raise
                raise type(e)("\n".join([*done, f"{e} The steps above ARE done, do not repeat them: go on from {thing!r}."])) from None
        hands.give_back()
    else:
        done.append(single(hands, what, rest, yes))
    asked = watch.end() if what in ("click", "keys") else []  # this also completes the last line of `done`
    return "\n".join([*done, *asked])


def main() -> int:
    global shared
    sys.stdout.reconfigure(encoding="utf8", errors="replace")
    if len(sys.argv) < 2 or sys.argv[1] in ("help", "--help", "-h"):
        print(__doc__)
        return 0
    from agent.pointer import Pointer
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # element positions in real pixels
    hands = None
    try:
        acts = sys.argv[1] in ("click", "fill", "type", "keys", "scroll", "plan")
        shared = Lending(badge.read(), root_of, process_id)
        hands = Hands(Pointer() if acts or sys.argv[1] == "look" else None, background=True)
        hands.only, hands.shared = mode.allows, shared
        hands.owner = Owner().start() if acts else None  # without it the owner could not take over, so an error here ends the command
        result = run(sys.argv[1:], hands)
        tell(hands, "done")
        print(result)
        return 0
    except NotDone as e:
        print(e)
        return 3
    except IndexError:
        print("Something is missing in the command.\n" + __doc__)
    except (UiaError, OSError, ValueError) as e:
        tell(hands, "stopped")
        print(f"NOT DONE. {e}")
    return 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    import os
    os._exit(code)  # a hanging program must not keep this one alive
