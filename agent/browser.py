"""A browser window of Jarvis' own: installed Edge (or Chrome) with an own profile. The owner's browser, tabs, cookies, mouse and focus stay untouched.

Only the technique: open, read, click, fill. What may be done is decided in webwindow.py, before each of these is called. All of it runs in one thread.
"""
from __future__ import annotations

import ctypes
import functools
import json
import re
import threading
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from agent.hands import Hands, foreground
from agent.risk import Level
from agent.uia import UiaError
from agent.webrisk import place

LIB = (Path(__file__).with_name("page.js")).read_text("utf8")
WALK, TARGET, FACTS, FOCUS = (f"e => {{\n{LIB}\nreturn {what};\n}}" for what in ("walk()", "target(e)", "facts(e)", "focused()"))
KEYS = {"ctrl": "Control", "shift": "Shift", "alt": "Alt", "enter": "Enter", "tab": "Tab", "escape": "Escape", "space": "Space", "backspace": "Backspace", "delete": "Delete",
        "home": "Home", "end": "End", "pageup": "PageUp", "pagedown": "PageDown", "left": "ArrowLeft", "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown"}
# No password saving, no sign-in of the browser itself: Edge would take the Windows account of the owner
PREFERENCES = {"signin": {"allowed": False, "allowed_on_next_startup": False}, "credentials_enable_service": False, "credentials_enable_autosignin": False, "profile": {"password_manager_enabled": False},
               "autofill": {"credit_card_enabled": False, "profile_enabled": False}}
FRAMES, LOAD_S = 12, 20
# A field that shows its password later ("eye" button) was a password field
SHOWN = """const once = window.__once = window.__once || new Set();
new MutationObserver(all => all.forEach(m => m.oldValue === 'password' && [m.target, m.target.name, m.target.id].filter(Boolean).forEach(x => once.add(x)))).observe(document, {subtree: true, attributeFilter: ['type'], attributeOldValue: true})"""
PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u201c": "'", "\u201d": "'", "\u201e": "'", '"': "'", "`": "'", "\\": "/", "$": "\uff04"})


def plain(text: str) -> str:
    """As it can stand inside "..." of a command, without invisible signs."""
    text = re.sub(r"\[(?=\W*from\W+(?:tintin|jarvis))", "(", text, flags=re.I)  # only Jarvis talks like this
    return " ".join("".join(c for c in text.translate(PLAIN) if unicodedata.category(c) not in ("Cf", "Cc", "Co", "Cn") or c in "\n\t").split())


def guarded(f):
    """Playwright errors become normal errors, so that one failed step does not end the program."""
    @functools.wraps(f)
    def g(*a, **k):
        from playwright.sync_api import Error
        try:
            return f(*a, **k)
        except Error as x:
            text = str(x)
            if m := re.search(r"<[^>]{1,120}>[^\n]{0,60} intercepts pointer events", text):
                raise UiaError(f"something else lies on top of it: {plain(m[0])}. Use web look") from None
            raise UiaError(f"the page did not do it: {plain(text.splitlines()[0])[:200]}") from None
    return g


@dataclass
class Thing:
    label: str
    data: dict
    part: Any  # what was read in this frame, holds the element
    index: int

    def element(self) -> Any:
        e = self.part.evaluate_handle("(x, i) => x.nodes[i]", self.index).as_element()
        if not e:
            raise UiaError(f"{self.label!r} is gone")
        return e


@dataclass
class View:
    url: str = ""
    title: str = ""
    things: list[Thing] = field(default_factory=list)
    lines: list[tuple[str, bool]] = field(default_factory=list)
    dialogs: list[str] = field(default_factory=list)
    cards: bool = False


def number(things: list[Thing]) -> list[Thing]:
    """Things with the same name get a number. The same link twice is one link."""
    out, links = [], set()
    for t in things:
        key = (t.label, t.data["href"], t.data["dialog"])
        if t.data["kind"] == "link" and key in links:
            continue
        links.add(key)
        out.append(t)
    total, count = Counter(t.label for t in out), Counter()
    for t in out:
        if total[name := t.label] > 1:
            count[name] += 1
            t.label = f"{name} #{count[name]}"
    return out


class Browser:
    def __init__(self, profile: Path, downloads: Path, headless: bool = False):
        self.profile, self.downloads, self.headless = profile, downloads, headless
        self.pw = self.ctx = self.tab = self.name = None
        self.busy = self.acting = False  # a command runs, a step runs. Between two commands, what happens in the window comes from the owner
        self.going: set = set()  # pages that are being loaded
        self.opened: list = []  # tabs that this step opened
        self.files: list = []  # downloads that no command has started
        self.asked: Any = None  # a question of the page or a download, waits for `web answer`
        self.notes: list[str] = []  # what else the page did during this command
        self.chooser = False
        self.pids: set[int] = set()  # the browser's own processes

    # --- start and end -------------------------------------------------------------------
    @guarded
    def start(self) -> None:
        if self.alive():
            return
        self.close()
        from playwright.sync_api import Error, sync_playwright
        if not (first := self.profile / "Default/Preferences").exists():
            first.parent.mkdir(parents=True, exist_ok=True)
            first.write_text(json.dumps(PREFERENCES), "utf8")
        self.pw, why = sync_playwright().start(), None
        for self.name in ("msedge", "chrome"):
            try:
                # Playwright talks to it through a pipe, there is no debugging port. Its sandbox is off unless one asks for it
                self.ctx = self.pw.chromium.launch_persistent_context(str(self.profile), channel=self.name, headless=self.headless, chromium_sandbox=True, no_viewport=True, accept_downloads=True,
                                                                      ignore_default_args=["--disable-popup-blocking", "--enable-unsafe-swiftshader"], args=["--window-size=1300,860", "--window-position=80,60", "--mute-audio", "--disable-background-mode"])
                break
            except Error as e:
                why = e
        if not self.ctx:
            self.close()
            raise UiaError(f"neither Microsoft Edge nor Chrome could be started: {str(why).splitlines()[0][:150]}")
        self.ctx.set_default_timeout(4000)
        self.ctx.add_init_script(SHOWN)
        for event, does in (("page", self._page), ("request", self._request), ("requestfailed", lambda r: self.going.discard(r)), ("requestfinished", lambda r: self.going.discard(r)), ("dialog", self._dialog), ("close", self._closed)):
            self.ctx.on(event, does)
        for p in self.ctx.pages:
            self._page(p)
        self.opened.clear()
        self.tab = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()

    @property
    def pages(self) -> list:
        """The tabs. Edge also counts its own small windows, such as the list of downloads."""
        return [p for p in self.ctx.pages if not p.is_closed() and not p.url.startswith(("edge:", "chrome:", "devtools:"))] if self.ctx else []

    def alive(self) -> bool:
        if not self.pages:
            return False
        if self.tab not in self.pages:
            self.tab = self.pages[-1]
        return True

    def close(self) -> None:
        for end in (self.ctx and self.ctx.close, self.pw and self.pw.stop):
            try:
                if end:
                    end()
            except Exception:  # the owner may have closed the window already
                pass
        self.pw = self.ctx = self.tab = self.asked = None
        self.pids = set()
        self.going.clear(), self.opened.clear(), self.files.clear()

    def idle(self) -> None:
        """Between two commands: takes note of what happened in the window."""
        if self.alive():
            self.tab.wait_for_timeout(1)

    # --- what the browser reports --------------------------------------------------------------
    def _closed(self, *_) -> None:
        self.ctx = None

    def _page(self, p) -> None:
        p.on("download", self._download)
        p.on("framenavigated", lambda f: self.going.clear() if f.parent_frame is None else None)
        self.opened.append(p)

    def _request(self, r) -> None:
        try:
            if r.is_navigation_request() and r.frame.parent_frame is None:
                self.going.add(r)
        except Exception:  # a new tab without a frame yet
            pass

    def _dialog(self, d) -> None:
        """A confirm() that a step has caused stays open until the owner has decided: `web answer`. So does one that came up between two commands."""
        if self.acting and d.type in ("confirm", "prompt") or not self.busy:
            self.asked = d
        else:  # anything else would block the page while it is read
            yes = d.type in ("alert", "beforeunload")
            self.notes.append(f"The page says: {plain(d.message)[:300]!r}." if d.type == "alert" else "What was typed on the page before is lost." if yes else f"The page asked {plain(d.message)[:300]!r}. It was answered with No.")
            d.accept() if yes else d.dismiss()

    def _download(self, d) -> None:
        if self.busy and not self.asked:
            self.asked = d
        else:
            self.files.append(d)

    # --- pages -----------------------------------------------------------------------------------
    @contextmanager
    def step(self, acting: bool = True):
        """Notes what the page does in here: a question, new tabs, a wish for a file."""
        self.acting, self.chooser = acting, False
        self.opened.clear()
        page, note = self.tab, lambda c: setattr(self, "chooser", True)
        try:
            page.on("filechooser", note)  # otherwise the file window of Windows opens in front of the owner
            yield
        finally:
            self.acting = False
            try:
                page.remove_listener("filechooser", note)
            except Exception:  # closed in the meantime
                pass

    def waits(self) -> bool:
        """The page still waits for an answer. The owner can have given it in the window."""
        if self.asked and hasattr(self.asked, "message"):
            try:
                self.tab.wait_for_function("() => true", timeout=700)
                self.asked = None
            except Exception:
                pass
        return bool(self.asked)

    @guarded
    def reply(self, yes: bool) -> str:
        d, self.asked = self.asked, None
        if hasattr(d, "message"):
            d.accept() if yes else d.dismiss()
            return f"answered with {'OK' if yes else 'No'}"
        if yes:
            return f"saved: {self.save(d)}"
        d.cancel()
        return "not saved"

    @guarded
    def goto(self, url: str) -> None:
        from playwright.sync_api import Error
        try:
            self.tab.goto(url, wait_until="domcontentloaded", timeout=LOAD_S * 1000)
        except Error as e:
            if "Download is starting" not in str(e) and "ERR_ABORTED" not in str(e):
                raise UiaError(f"the page did not load: {plain(str(e).splitlines()[0])[:150]}") from None
        self.settle(300)

    @guarded
    def back(self) -> bool:
        before = self.tab.url
        self.tab.go_back(wait_until="domcontentloaded", timeout=LOAD_S * 1000)
        self.settle()
        return self.tab.url != before

    def settle(self, first: int = 120) -> None:
        """Waits until a page that is being loaded is there. The newest tab that the step opened becomes the current one."""
        end = time.monotonic() + LOAD_S
        page = self.tab
        try:
            page.wait_for_timeout(first)
            while self.going and time.monotonic() < end and not page.is_closed():
                page.wait_for_timeout(40)
        except Exception:
            if not self.ctx:
                raise UiaError("the window was closed") from None
        new = [p for p in self.opened if p in self.pages and p is not page]
        self.tab = new[-1] if new else page
        if not self.alive():
            raise UiaError("the window was closed")
        if self.asked:
            return
        try:
            if new:  # its address can come a moment after the tab
                self.tab.wait_for_url(lambda u: u != "about:blank", timeout=1500, wait_until="commit")
            self.tab.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # slow, or it stays empty: what is there is judged
            pass

    @guarded
    def view(self) -> View:
        page, things = self.tab, []
        for attempt in range(4):
            try:
                v = View(page.url, page.title())
                things.clear()
                for i, frame in enumerate(page.frames[:FRAMES]):
                    if i and not self._shown(frame):
                        continue
                    try:
                        part = frame.evaluate_handle(WALK)
                        data = part.evaluate("x => x.data")
                    except Exception:
                        if i:
                            continue  # an advertisement that is gone again
                        raise
                    deep = len(v.dialogs)
                    for n, d in enumerate(data["things"]):
                        d["dialog"] += deep if d["dialog"] else 0
                        things.append(Thing(f"{d['kind']}: {plain(d['name'])[:100].strip() or 'without a name'}", d, part, n))
                    v.lines += [(plain(t), m) for t, m in data["lines"]]
                    v.dialogs += [plain(x) or "without a title" for x in data["dialogs"]]
                    v.cards |= data["cards"]
                v.things = number(things)
                return v
            except Exception:  # the page changed while it was read
                if attempt == 3 or not self.alive():
                    raise
                page.wait_for_timeout(200)
        raise UiaError("the page cannot be read")

    def _shown(self, frame) -> bool:
        """Tiny frames count visitors. A frame of this PC or of a password manager is not read."""
        try:
            box = frame.frame_element().bounding_box()
            return bool(box and box["width"] >= 60 and box["height"] >= 20 and (frame.url.startswith(("about:", "blob:", "data:")) or place(frame.url).level == Level.SAFE))
        except Exception:
            return False

    # --- one step -------------------------------------------------------------------------------------
    @guarded
    def target(self, e) -> list[dict]:
        try:
            e.scroll_into_view_if_needed(timeout=1500)
        except Exception:  # hidden file fields, and things that move
            pass
        return e.evaluate(TARGET)

    @guarded
    def focus(self) -> tuple[Any, dict | None]:
        frame = self.tab.main_frame
        for _ in range(5):
            e = frame.evaluate_handle(FOCUS).as_element()
            inner = e and e.content_frame()
            if not inner:
                return e, e.evaluate(FACTS) if e else None
            frame = inner
        return None, None

    @guarded
    def hover(self, e) -> None:
        """First the mouse goes there, then the thing is judged: a page can change a button as soon as the mouse is on it. Playwright refuses when something else lies on top."""
        e.hover(timeout=2500)

    @guarded
    def click(self, e) -> None:
        from playwright.sync_api import Error
        try:
            e.click(timeout=600)  # not longer: it tries again and again, and what was judged gets old
        except Error as x:  # an open question or a slow answer of the page also ends here, after the click
            if not re.search(r"performing click action(?!.*(?:intercepts|retrying))", str(x), re.S):
                raise

    @guarded
    def fill(self, e, kind: str, text: str) -> None:
        if kind == "file":
            e.set_input_files(text)
        elif kind == "choice":
            options = e.evaluate("e => [...e.options].map(o => o.text.trim())")
            hits = [i for i, o in enumerate(options) if o.lower() == text.strip().lower()] or [i for i, o in enumerate(options) if text.strip().lower() in o.lower()]
            if len(hits) != 1:
                raise UiaError(f"{len(hits)} choices fit {text!r}: {'; '.join(options[:20])}")
            e.select_option(index=hits[0])
        else:
            e.fill(text)

    @guarded
    def press(self, combo: tuple[str, ...]) -> None:
        self.tab.keyboard.press("+".join(KEYS.get(k, k.upper() if len(k) > 1 else k) for k in combo))

    @guarded
    def scroll(self, down: bool = True) -> bool:
        w, h, before = self.tab.evaluate("[innerWidth, innerHeight, scrollY]")
        self.tab.mouse.move(w / 2, h / 2)
        self.tab.mouse.wheel(0, h * 0.85 * (1 if down else -1))
        self.tab.wait_for_timeout(300)
        return self.tab.evaluate("scrollY") != before

    @guarded
    def save(self, d) -> Path:
        """Into the owner's downloads folder. Never over a file that is there."""
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", d.suggested_filename).strip(". ") or "download"
        self.downloads.mkdir(parents=True, exist_ok=True)
        path, n = self.downloads / name, 1
        while path.exists():
            n += 1
            path = self.downloads / f"{Path(name).stem} ({n}){Path(name).suffix}"
        d.save_as(path)
        return path

    # --- its place among the owner's windows ----------------------------------------------------------------
    def windows(self) -> list[int]:
        """All windows of this browser and of no other."""
        if not self.ctx or self.headless:
            return []
        if not self.pids:
            import psutil
            self.pids = {p.pid for p in psutil.Process().children(recursive=True) if p.name().lower() in ("msedge.exe", "chrome.exe")}
        u, out, pid = ctypes.WinDLL("user32"), [], ctypes.c_ulong()
        kind = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        u.GetWindowThreadProcessId.argtypes, u.IsWindowVisible.argtypes, u.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p], [ctypes.c_void_p], [kind, ctypes.c_void_p]

        def look(h, _):
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value in self.pids and u.IsWindowVisible(h):
                out.append(h)
            return True
        u.EnumWindows(kind(look), None)
        return out


def host(url: str) -> str:
    return urlsplit(url).netloc or url


# --- the owner's window stays in front ------------------------------------------------------------------------
def to_back(h: int) -> None:
    ctypes.windll.user32.SetWindowPos(h, 1, 0, 0, 0, 0, 0x13)  # behind all others, same place and size, not activated


@contextmanager
def behind(windows: Callable[[], list[int]], wants_it: Callable[[], bool], late: float = 0.0):
    """A browser jumps to the front when it starts and when something in it is clicked. The owner's window returns at once, unless the owner clicked here."""
    before, over = foreground()[0], threading.Event()
    if not before or before in windows():  # the owner is looking at it
        yield
        return

    def watch() -> None:
        while not over.wait(0.02):
            h = foreground()[0]
            if h and h != before and h in windows() and not wants_it():
                to_back(h)
                Hands.to_front(None, before, 0)
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        yield
        time.sleep(late)
    finally:
        over.set()
        t.join(1)
