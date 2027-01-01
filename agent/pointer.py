"""What Jarvis does right now, shown at the place where it happens: a frame around the target, a label beside it and a glass arrow that flies there.
Never moves the real mouse, never takes the focus, lets every click through and never delays the agent.

Parent side (pc.py, hands.py), every call returns in well under a millisecond:
    p = Pointer()
    p.step = (3, 7)                                                       # only in a plan
    p.show(box, doing(action, name, protected), program(process, title), window=hwnd)     # as soon as the target is known
    p.show(..., click=True)                                               # the same again when it is clicked: a ripple after the landing
    p.state("done" | "ask" | "yours" | "stopped" | "owner")               # stays at the place of the last show
    p.hide()
From any other program of Jarvis: signal("stopped") or signal("hide"), with a slot only for the pointer of that task.
Tasks at the same time: each has its own pointer with its colour and its name, see badge.py. Without a task it looks as before.
Child side: main(), one JSON line per message on stdin. It outlives pc.py for a moment (a question: 60 s) and leaves when the next one has taken over.
Texts go only through that pipe. The state file holds a position and a time, nothing else.
"""
from __future__ import annotations

import json
import os
import sys

from agent.badge import Badge, read

TITLE, SIGNAL = "agent pointer", 0x8001  # the window titles of all pointers begin with it, then comes the slot of the task; and the message between them
STATES = ("hide", "working", "done", "ask", "yours", "stopped", "owner")
HOLD = {"working": 20.0, "done": 1.6, "ask": 60.0, "yours": 60.0, "stopped": 4.0, "owner": 4.0}  # seconds on the screen
LINGER_S = 1.5  # working: so long after the end of pc.py, the next command often comes at once
READ_S = 0.6  # every step can be seen this long before "done" replaces it


# ---- words: pure, and the only place where a text for the screen is made ----

MODIFIERS = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Windows"}
PROGRAMS = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "outlook": "Outlook", "olk": "Outlook",
            "explorer": "File Explorer", "code": "VS Code", "notepad": "Notepad", "calculatorapp": "Calculator", "systemsettings": "Settings", "mspaint": "Paint"}


def readable(text: object, most: int = 60) -> str:
    """Only letters that the font has: no line breaks, no signs that turn the reading direction, no empty boxes."""
    keep = "".join(c if 32 <= ord(c) < 127 or 160 < ord(c) < 0x530 and ord(c) != 0xAD or 0x1E00 <= ord(c) < 0x2000 or c in "–—‘’“”„•…€™" else " " for c in str(text or ""))
    keep = " ".join(keep.split())
    return keep if len(keep) <= most else keep[:most - 1].rstrip() + "…"


def key_names(keys: list) -> str:
    """Shortcuts by name. A key that writes a letter is typed text, and Ctrl+Alt writes letters on many keyboards."""
    keys = [str(k).lower() for k in keys]
    mods = [k for k in keys if k in MODIFIERS]
    rest = [k for k in keys if k not in MODIFIERS]
    named = {MODIFIERS[m] for m in mods}
    writes = not named & {"Ctrl", "Alt", "Windows"} or {"Ctrl", "Alt"} <= named
    if writes and any(len(k) == 1 or any(c.isdigit() for c in k) and not (k[0] == "f" and k[1:].isdigit()) for k in rest):
        return "a key"
    return readable("+".join([MODIFIERS[m] for m in mods] + [k.upper() if len(k) == 1 else k.capitalize() for k in rest]), 30) or "a key"


def doing(action: dict, name: object = "", protected: bool = False) -> dict | None:
    """The words for one step: now, afterwards, as a question. None: the owner does it, so nothing about it is shown. The typed text is never looked at."""
    if protected:
        return None
    kind, name = action.get("action"), readable(name)
    if kind in ("key", "hotkey"):
        keys = key_names(action.get("keys") or [action.get("key") or ""])
        a, b, c = "Pressing", "Pressed", "Press"
        rest = f" {keys}"
    elif kind in ("set_text", "type"):
        a, b, c = "Typing", "Typed", "Type"
        rest = f" in {name}" if name else ""
    elif kind == "scroll":
        a, b, c = "Scrolling", "Scrolled", "Scroll"
        rest = " up" if action.get("direction") == "up" else " down"
    elif kind == "look":
        a, b, c = "Looking at", "Looked at", "Look at"
        rest = f" {name or 'the window'}"
    elif kind == "wait":
        a, b, c = "Waiting for", "Waited for", "Wait for"
        rest = f" {name or 'the program'}"
    else:
        a, b, c = "Clicking", "Clicked", "Click"
        rest = f" {name or 'here'}"
    return {"now": a + rest, "past": b + rest, "ask": f"{c}{rest}?"}


def program(process: str, title: str = "") -> str:
    """"Letter - Word" and winword.exe are both Word. The name of the open file is not shown."""
    stem = process.lower().removesuffix(".exe")
    if stem in PROGRAMS:
        return PROGRAMS[stem]
    last = title.replace(" – ", " - ").replace(" — ", " - ").split(" - ")[-1]
    if stem == "applicationframehost" or " - " in title.replace(" – ", " - ").replace(" — ", " - "):
        return readable(last, 24)
    return readable(process[:-4] if process.lower().endswith(".exe") else process, 24).capitalize()


def lines(kind: str, words: dict | None, where: str = "", step: tuple | None = None, task: str = "") -> tuple[str, str]:
    """The two lines of the label. With a task the second one begins with its name."""
    task = readable(task, 24)
    task = task[:1].upper() + task[1:]
    if kind == "yours" or not words:
        return "You do this step", task
    where = " · ".join(x for x in (task, where) if x)
    n, of = step or (0, 0)
    count = f"step {n} of {of}" if of > 1 else ""
    if kind == "ask":
        return words["ask"], f"{where} · waiting for your yes" if task else " · ".join(x for x in ("Waiting for your yes", where) if x)
    if kind == "owner":
        return "You have it", f"{task or 'TinTin'} has stopped"
    if kind == "done" and count and n >= of:
        return f"All {of} steps done", where
    second = " · ".join(x for x in (where, count) if x)
    return {"done": words["past"], "stopped": "Stopped"}.get(kind, words["now"]), second[:1].upper() + second[1:]


# ---- places: pure ----

ARROW, GAP, BIG = 26, 8, 120  # size of the arrow, distance of the label, height from which a target gets only the upper part of a frame


def visible_part(box: dict, window: tuple | None) -> tuple[int, int, int, int]:
    """Bounds of an element as left, top, right, bottom. A long page is cut to its window; a menu may reach out of it."""
    l, t, r, b = int(box["x"]), int(box["y"]), int(box["x"] + box["width"]), int(box["y"] + box["height"])
    if window:
        L, T, R, B = window
        if r - l > R - L or b - t > B - T or b - t > 400:
            cut = max(l, L), max(t, T), min(r, R), min(b, B)
            if cut[2] - cut[0] > 0 and cut[3] - cut[1] > 0:
                return cut
    return l, t, r, b


def landing(box: tuple, screen: tuple, s: float) -> tuple[int, int]:
    """Where the tip lands: in the lower right corner, so that the name of a button stays readable. On the upper edge of large things."""
    l, t, r, b = box
    if b - t > BIG * s:
        x, y = l + (r - l) * 0.75, t + 5 * s
    else:
        x, y = r - min(12 * s, (r - l) / 4), b - min(7 * s, (b - t) / 4)
    return int(max(screen[0], min(x, screen[2] - ARROW * s))), int(max(screen[1], min(y, screen[3] - ARROW * s)))


def label_place(box: tuple, size: tuple, tip: tuple, work: tuple, s: float, avoid: tuple | None = None) -> tuple[int, int]:
    """The first free side: inside the work area, not on the target, not under the arrow and not on the owner's mouse."""
    l, t, r, b = box
    w, h = size
    a, g = -int(-ARROW * s // 1), round(GAP * s)
    under, over = [(tip[0] + a, b + g), (tip[0] - g - w, b + g)], [(l, t - g - h), (r - w, t - g - h)]
    beside = [(r + max(g, tip[0] + a + g / 2 - r), (t + b - h) / 2), (l - g - w, (t + b - h) / 2)]
    large = b - t > BIG * s
    if large:  # always near its upper edge, where frame and arrow are: this also keeps the window small
        under, over, beside = [], [(tip[0] - w / 2, t - g - h)], [(r + g, t), (l - g - w, t)]
    spots = []
    for x, y in [*under, *over, *beside]:
        spots.append((max(work[0] + g, min(x, work[2] - g - w)), max(work[1] + g, min(y, work[3] - g - h))))

    def free(x, y, *things) -> bool:
        return all(x >= R or x + w <= L or y >= B or y + h <= T for L, T, R, B in things)
    arrow = (tip[0], tip[1], tip[0] + a, tip[1] + a)
    mouse = [(avoid[0] - g, avoid[1] - g, avoid[0] + 2 * g, avoid[1] + 3 * g)] if avoid else []
    for things in ([box, arrow, *mouse], [box, arrow], [arrow]):  # a target as large as the screen has no free side
        for x, y in spots if things[0] is box else [(tip[0] + a, tip[1] + 6 * s), (tip[0] - g - w, tip[1] + 6 * s)]:
            if work[0] <= x <= work[2] - w and work[1] <= y <= work[3] - h and free(x, y, *things):
                return int(x), int(y)
    return int(spots[0][0]), int(spots[0][1])


class Flight:
    """A short way with a slight upward bend, fast at first and soft at the end."""

    def __init__(self, a: tuple, b: tuple, at: float, s: float = 1.0):
        far = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        self.a, self.b, self.start, self.far, self.s = a, b, at, far, s
        self.takes = min(0.28, 0.14 + far / s * 0.00012)
        bend = min(0.14 * far, 70 * s) / (far or 1)
        dx, dy = (b[1] - a[1]) * bend, (a[0] - b[0]) * bend
        if dy > 0:
            dx, dy = -dx, -dy
        self.mid = (a[0] + b[0]) / 2 + dx, (a[1] + b[1]) / 2 + dy

    def part(self, now: float) -> float:
        t = max(0.0, min(1.0, (now - self.start) / self.takes))
        return 1 - (1 - t) ** 3

    def point(self, u: float) -> tuple[float, float]:
        return tuple((1 - u) ** 2 * a + 2 * u * (1 - u) * m + u * u * b for a, m, b in zip(self.a, self.mid, self.b))

    def over(self, now: float) -> bool:
        return now >= self.start + self.takes

    def tail(self, now: float, dots: int, longest: float) -> list[tuple[float, float]]:
        """Points behind the tip, the nearest first. The faster it flies the longer they reach."""
        u = self.part(now)
        back = min(u - self.part(now - 0.07), longest / (self.far or 1))
        return [self.point(u - back * (k + 1) / dots) for k in range(dots)] if back * self.far > 6 * self.s else []


# ---- the last position, for the next process ----

def state_file(slot: int = 0) -> str:
    return os.path.join(os.environ.get("TEMP") or ".", f"jarvis-pointer{slot or ''}.json")


def save_place(x: float, y: float, now: float, path: str = "") -> None:
    try:
        with open(path or state_file(), "w", encoding="ascii") as f:
            json.dump({"x": int(x), "y": int(y), "at": int(now)}, f)
    except OSError:
        pass


def last_place(now: float, path: str = "", fresh: float = 60) -> tuple[int, int] | None:
    try:
        with open(path or state_file(), encoding="ascii") as f:
            m = json.loads(f.read(200))
        x, y, at = m["x"], m["y"], m["at"]
        if all(type(v) is int for v in (x, y, at)) and max(abs(x), abs(y)) < 100_000 and 0 <= now - at + 1 <= fresh:
            return x, y
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


# ---- parent side ----

def window_box(hwnd: int) -> tuple[int, int, int, int] | None:
    """What one sees of a window, without its invisible border."""
    import ctypes
    r = (ctypes.c_long * 4)()
    if not hwnd or ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 9, ctypes.byref(r), 16):
        return None
    return tuple(r) if r[2] > r[0] and r[3] > r[1] else None


def signal(state: str, slot: int | None = None) -> None:
    """To every pointer on the screen or to the one of a task, from any program of Jarvis: "stopped" when the owner stopped the task, "hide" after a no."""
    try:
        send(state, slot)
    except Exception:
        pass  # only a drawing: it never stops anything else


def title_of(slot: int) -> str:
    return f"{TITLE} {slot}"


def send(state: str, slot: int | None = None) -> None:
    import ctypes
    u, h, name = ctypes.WinDLL("user32"), None, ctypes.create_unicode_buffer(64)
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.FindWindowExW.restype, u.FindWindowExW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    while h := u.FindWindowExW(None, h, "Static", None if slot is None else title_of(slot)):
        u.GetWindowTextW(h, name, 64)
        if name.value.startswith(TITLE):
            u.PostMessageW(h, SIGNAL, STATES.index(state), 0)


def command() -> list[str]:
    """The Python behind the virtual environment, without its start script and site: that saves about 50 ms."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths = [here, os.path.join(sys.prefix, "Lib", "site-packages")]
    return [getattr(sys, "_base_executable", None) or sys.executable, "-I", "-S", "-c", f"import sys; sys.path += {paths!r}; from agent.pointer import main; main()"]


class Pointer:
    step: tuple[int, int] | None = None  # (3, 7) = step 3 of 7

    def __init__(self):
        import subprocess
        self.p = None
        try:
            self.p = subprocess.Popen(command(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0, creationflags=0x8)  # no console
            import ctypes
            import msvcrt
            # a full pipe refuses at once: a pointer that hangs must not hold the agent
            ctypes.windll.kernel32.SetNamedPipeHandleState(ctypes.c_void_p(msvcrt.get_osfhandle(self.p.stdin.fileno())), ctypes.byref(ctypes.c_uint32(1)), None, None)
        except OSError:
            pass  # the pointer is a nicety, the agent works without it

    def show(self, box: tuple, words: dict | None, where: str = "", window: int = 0, click: bool = False) -> None:
        """box: left, top, right, bottom in real pixels. words: from doing(), None for a password field."""
        self._send({"do": "show", "box": [int(v) for v in box], "words": words, "where": where if words else "", "win": int(window or 0), "click": bool(click and words), "step": self.step})

    def state(self, state: str) -> None:
        self._send({"do": state})

    def hide(self) -> None:
        self._send({"do": "hide"})

    def _send(self, m: dict) -> None:
        if self.p and self.p.stdin:
            try:
                self.p.stdin.write(f"\n{json.dumps(m)}\n".encode())  # the line break in front ends a line that did not fit
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        """No more steps. The picture stays for its time and the process ends by itself."""
        if self.p and self.p.stdin:
            try:
                self.p.stdin.close()
            except OSError:
                pass
            self.p = None


# ---- pictures: Pillow only, no window needed ----

# one colour per state for frame, arrow and sign: each has at least 3 to 1 on white and on black
HUE = {"working": (38, 128, 255), "done": (24, 150, 84), "ask": (208, 112, 0), "yours": (208, 112, 0), "stopped": (222, 58, 50), "owner": (118, 122, 136)}
# tasks at the same time: each has its own calm colour for arrow, ripple and frame. None of them looks like done, ask, stopped or the owner. The first one is the usual blue
COLOURS = [HUE["working"], (139, 92, 246), (0, 143, 150), (196, 72, 152), (120, 128, 20), (160, 104, 72)]
DARK = {"top": (44, 46, 54), "low": (27, 28, 34), "ink": (246, 247, 252), "soft": (190, 194, 206), "lip": (255, 255, 255, 60), "edge": (0, 0, 0, 120), "shade": 110}
LIGHT = {"top": (255, 255, 255), "low": (240, 241, 246), "ink": (20, 21, 26), "soft": (74, 77, 90), "lip": (255, 255, 255, 255), "edge": (0, 0, 0, 56), "shade": 62}
CLEAR = 0.94  # the glass lets the rest through
SS = 4  # drawn four times as large, then reduced: smooth edges
TALL, ORB, MOST_W, MARGIN = 44, 32, 250, 16  # the label is as high as the dot of Jarvis; the margin holds its shadow
TAIL, DOTS, RINGS = 104, 9, 14
SIDE = TAIL + 16  # half of the arrow's own small window, its tip is in the middle


class Art:
    """All pictures for one scaling. Whatever moves is made once and kept."""

    def __init__(self, s: float, light: bool = False, solid: bool = False, own: tuple | None = None):
        """own: the colour of the task. The arrow keeps it in every state, so that nobody mixes up two pointers."""
        self.hue, self.own = {**HUE, "working": own or HUE["working"]}, own
        from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
        self.I, self.C, self.D, self.F, self.T = Image, ImageChops, ImageDraw, ImageFilter, ImageFont
        self.s, self.look, self.alpha, self.kept = s, LIGHT if light else DARK, 1.0 if solid else CLEAR, {}
        self.bold, self.plain = self.font("seguisb.ttf", 14), self.font("segoeui.ttf", 12)

    def font(self, name: str, size: float):
        try:
            return self.T.truetype(name, round(size * self.s), layout_engine=self.T.Layout.BASIC)
        except OSError:
            return self.T.load_default(round(size * self.s))

    def px(self, v: float) -> int:
        return max(1, round(v * self.s))

    def once(self, key: tuple, make):
        if key not in self.kept:
            self.kept[key] = make()
        return self.kept[key]

    def mask(self, w: int, h: int, draw):
        im = self.I.new("L", (w * SS, h * SS), 0)
        draw(self.D.Draw(im))
        return im.reduce(SS)

    def rounded(self, w: int, h: int, radius: float, inset: float = 0):
        k = SS * inset
        return self.mask(w, h, lambda d: d.rounded_rectangle((k, k, w * SS - 1 - k, h * SS - 1 - k), max(0, (radius - inset) * SS), fill=255))

    def tint(self, color: tuple, mask, alpha: float = 1.0):
        im = self.I.new("RGBA", mask.size, (*color[:3], 0))
        im.putalpha(mask.point(lambda v: round(v * alpha)) if alpha < 1 else mask)
        return im

    def ball(self, w: int, h: int, hue: tuple, depth: float = 1.0):
        """Light from the upper left, like the dot on the desktop."""
        def stop(v: int, c: int) -> int:
            v = v / 255
            light, deep = c + (255 - c) * 0.5 * depth, c * (1 - 0.42 * depth)
            return round(light + (c - light) * v / 0.45 if v < 0.45 else c + (deep - c) * (v - 0.45) / 0.55)
        g = self.I.radial_gradient("L").resize((round(w * 1.7), round(h * 1.7))).crop((round(w * 0.5), round(h * 0.55), round(w * 0.5) + w, round(h * 0.55) + h))
        return self.I.merge("RGB", [g.point([stop(v, c) for v in range(256)]) for c in hue])

    # the arrow and what moves with it

    def arrow(self, kind: str):
        def make():
            m = self.px(8)
            n = self.px(ARROW) + 2 * m
            pts = [(m + x * self.s, m + y * self.s) for x, y in ((1.6, 1.6), (23, 9.6), (13.6, 13.6), (9.6, 23))]

            def shape(d, r: float):
                p = [(x * SS, y * SS) for x, y in pts]
                d.polygon(p, fill=255)
                d.line([*p, p[0]], fill=255, width=round(2 * r * self.s * SS))
                for x, y in p:
                    k = r * self.s * SS
                    d.ellipse((x - k, y - k, x + k, y + k), fill=255)
            rim, body = self.mask(n, n, lambda d: shape(d, 1.9)), self.mask(n, n, lambda d: shape(d, 0.5))
            shade = self.I.new("L", (n, n), 0)
            shade.paste(rim, (self.px(1), self.px(3)))
            im = self.tint((8, 14, 34), shade.filter(self.F.GaussianBlur(2.6 * self.s)), 0.5)
            im.alpha_composite(self.tint((255, 255, 255), rim, 0.96))
            fill = self.ball(n, n, self.own or HUE[kind], 0.45).convert("RGBA")
            fill.putalpha(body)
            im.alpha_composite(fill)
            return im
        return self.once(("arrow", kind), make)

    def dot(self, k: int):
        def make():
            r = (4.4 - 3.2 * k / DOTS) * self.s
            n = int(2 * r) + 3
            return self.tint(self.hue["working"], self.mask(n, n, lambda d: d.ellipse(((n / 2 - r) * SS, (n / 2 - r) * SS, (n / 2 + r) * SS, (n / 2 + r) * SS), fill=255)), 0.62 * (1 - k / DOTS) ** 1.2 + 0.04)
        return self.once(("dot", k), make)

    def ring(self, k: int):
        """The ripple of a click. Blue between two thin white lines, so that it can be seen on a blue button too."""
        def make():
            t = k / RINGS
            r, wide, n = (5 + 19 * (1 - (1 - t) ** 2)) * self.s, (3.2 - 1.8 * t) * self.s, 2 * self.px(27)

            def band(d, extra: float):
                q = r + extra
                d.ellipse(((n / 2 - q) * SS, (n / 2 - q) * SS, (n / 2 + q) * SS, (n / 2 + q) * SS), outline=255, width=round((wide + 2 * extra) * SS))
            im = self.tint((255, 255, 255), self.mask(n, n, lambda d: band(d, self.s)), 0.7 * (1 - t))
            im.alpha_composite(self.tint(self.hue["working"], self.mask(n, n, lambda d: band(d, 0)), (1 - t) ** 0.8))
            return im
        return self.once(("ring", k), make)

    def moving(self, kind: str, tail: list = (), ring: int = -1):
        """One picture of the small window around the tip. tail: points relative to the tip."""
        c = self.px(SIDE)
        im = self.I.new("RGBA", (2 * c, 2 * c))
        for k, (x, y) in reversed(list(enumerate(tail))):
            d, x, y = self.dot(k), x + 9 * self.s, y + 9 * self.s  # it comes out of the body, not out of the tip
            at = round(c + x - d.width / 2), round(c + y - d.height / 2)
            if 0 <= min(at) and max(at) + d.width <= 2 * c:
                im.alpha_composite(d, at)
        if ring >= 0:
            d = self.ring(min(ring, RINGS - 1))
            im.alpha_composite(d, (c - d.width // 2, c - d.height // 2))
        im.alpha_composite(self.arrow(kind), (c - self.px(8), c - self.px(8)))
        return im

    # the frame and the label, painted once per step

    def frame(self, w: int, h: int, kind: str):
        """A thin line between a white and a dark one, so that it can be seen on every colour. Large things get only its upper part."""
        cut = h > BIG * self.s
        tall, m = self.px(64) if cut else h, self.px(8)
        radius = min(9 * self.s, h / 2, w / 2)
        q = 2 * (m + int(radius) + 2)  # a small one with the same corners, its middle is stretched

        def make():
            def line(out: float, wide: float):
                a, b = (m - out * self.s) * SS, (m - (out - wide) * self.s) * SS
                r = (radius + out * self.s) * SS

                def draw(d):
                    d.rounded_rectangle((a, a, q * SS - 1 - a, q * SS - 1 - a), r, fill=255)
                    d.rounded_rectangle((b, b, q * SS - 1 - b, q * SS - 1 - b), max(0, r - wide * self.s * SS), fill=0)
                return self.mask(q, q, draw)
            wide = 3 if kind in ("ask", "yours") else 2.2
            shade = self.I.new("L", (q, q), 0)
            shade.paste(line(wide + 1, wide + 2), (0, self.px(1.5)))
            im = self.tint((8, 14, 34), shade.filter(self.F.GaussianBlur(2.2 * self.s)), 0.55)
            hole = self.C.invert(self.mask(q, q, lambda d: d.rounded_rectangle((m * SS, m * SS, (q - m) * SS - 1, (q - m) * SS - 1), radius * SS, fill=255)))
            im.putalpha(self.C.multiply(im.getchannel("A"), hole))  # nothing on the target itself
            im.alpha_composite(self.tint((255, 255, 255), line(wide + 1, wide + 1), 0.85))
            im.alpha_composite(self.tint(self.hue[kind], line(wide, wide)))
            return im
        small = self.once(("frame", kind, q), make)
        W, H, c = w + 2 * m, tall + (m if cut else 2 * m), q // 2
        if W < q or H < q:
            return small.resize((max(W, 1), max(H, 1)))
        im = self.I.new("RGBA", (W, H))
        for x, at, wide in ((0, 0, c), (c, c, 1), (q - c, W - c, c)):
            for y, top, high in ((0, 0, c), (c, c, 1), (q - c, H - c, c)):
                if cut and top == H - c:
                    continue
                size = W - 2 * c if wide == 1 else c, (H - c if cut else H - 2 * c) if high == 1 else c
                if min(size) > 0:
                    im.paste(small.crop((x, y, x + wide, y + high)).resize(size), (at, top))
        if cut:
            fade = self.I.linear_gradient("L").rotate(180).resize((W, H))
            im.putalpha(self.C.multiply(im.getchannel("A"), fade))
        return im

    def orb(self, kind: str, step: tuple | None):
        """The sign of the state in the middle, the steps of the plan as a ring around it."""
        n = self.px(ORB)
        k, hue = n * SS / ORB, self.hue[kind]
        big = self.I.new("RGBA", (n * SS, n * SS))
        d = self.D.Draw(big)
        at, of = step if step and step[1] > 1 else (0, 0)
        if of:
            box, wide = (1 * k, 1 * k, 31 * k, 31 * k), round(2.5 * k)
            rest = (*self.look["soft"], 92)
            ready = at if kind == "done" else at - 1
            if of <= 12:
                each, gap = 360 / of, min(16, 130 / of)
                for i in range(of):
                    d.arc(box, -90 + i * each + gap / 2, -90 + (i + 1) * each - gap / 2, fill=hue if i <= ready and (i < ready or kind != "done") else rest, width=wide)
            else:
                d.arc(box, 0, 360, fill=rest, width=wide)
                d.arc(box, -90, -90 + 360 * min(at, of) / of, fill=hue, width=wide)
        r = (11 if of else 13) * k  # large enough to know the sign without reading
        c, z = 16 * k, r / 12
        core = r * 0.72 if kind == "working" else r
        disc = self.I.new("L", big.size, 0)
        self.D.Draw(disc).ellipse((c - core, c - core, c + core, c + core), fill=255)
        if kind == "working" and not of:
            d.ellipse((c - r, c - r, c + r, c + r), outline=(*hue, 120), width=round(2 * k))
        side = round(2 * core) + 2
        ball = self.I.new("RGB", big.size, hue)
        ball.paste(self.ball(side, side, hue, 1.0 if kind == "working" else 0.25), (round(c - core), round(c - core)))
        big.paste(ball, (0, 0), disc)
        white, w = (255, 255, 255, 255), round(2.7 * z)

        def stroke(*pts):
            p = [(c + x * z, c + y * z) for x, y in pts]
            d.line(p, fill=white, width=w, joint="curve")
            for x, y in (p[0], p[-1]):
                d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=white)
        if kind == "done":
            stroke((-5, 0.4), (-1.5, 4), (5.2, -3.8))
        elif kind == "stopped":
            stroke((-4, -4), (4, 4))
            stroke((-4, 4), (4, -4))
        elif kind == "ask":
            from math import cos, radians, sin
            stroke(*[(3.5 * cos(radians(g)), -3 + 3.5 * sin(radians(g))) for g in range(-175, 71, 12)], (0, 1.6), (0, 2.4))
            d.ellipse((c - 1.6 * z, c + 4.6 * z, c + 1.6 * z, c + 7.8 * z), fill=white)
        elif kind in ("yours", "owner"):  # a person
            d.ellipse((c - 3.3 * z, c - 7.2 * z, c + 3.3 * z, c - 0.6 * z), fill=white)
            d.pieslice((c - 6 * z, c + 1 * z, c + 6 * z, c + 12 * z), 180, 360, fill=white)
        return big.reduce(SS)

    def fit(self, text: str, font, most: float) -> str:
        if font.getlength(text) <= most:
            return text
        while text and font.getlength(text + "…") > most:
            text = text[:-1]
        return text.rstrip() + "…"

    def label(self, kind: str, one: str, two: str, step: tuple | None):
        """Glass like the dot. The picture has a margin for its shadow on every side."""
        s, look, m = self.s, self.look, self.px(MARGIN)
        end = "?" if one.endswith("?") else ""
        one = self.fit(one[:-1] if end else one, self.bold, MOST_W * s - self.bold.getlength(end)) + end
        parts = two.split(" · ")
        long = max(range(len(parts)), key=lambda i: len(parts[i]))  # the longest part is shortened, "step 3 of 7" stays whole
        parts[long] = self.fit(parts[long], self.plain, MOST_W * s - self.plain.getlength(two) + self.plain.getlength(parts[long]))
        two = " · ".join(parts)
        x = 6 + ORB + 9
        w, h = int(x * s + max(self.bold.getlength(one), self.plain.getlength(two)) + 17 * s), self.px(TALL)
        size, radius = (w + 2 * m, h + 2 * m), h / 2
        full, inner = self.rounded(w, h, radius), self.rounded(w, h, radius, 1)
        shade = self.I.new("L", size, 0)
        shade.paste(full, (m, m + self.px(4)))
        im = self.tint((6, 10, 26), shade.filter(self.F.GaussianBlur(5 * s)), look["shade"] / 255)
        glass = self.tint(look["edge"], full, look["edge"][3] / 255)
        down = self.I.linear_gradient("L").resize((w, h))
        body = self.I.composite(self.I.new("RGB", (w, h), look["low"]), self.I.new("RGB", (w, h), look["top"]), down).convert("RGBA")
        body.putalpha(inner.point(lambda v: round(v * self.alpha)))
        glass.paste(body, (0, 0), inner)
        lip = self.C.multiply(self.C.subtract(inner, self.rounded(w, h, radius, 2)), down.point(lambda v: 255 - v * 3 // 4))
        glass.alpha_composite(self.tint(look["lip"], lip, look["lip"][3] / 255))
        d = self.D.Draw(glass)
        if two:
            d.text((x * s, 15.5 * s), one, font=self.bold, fill=look["ink"], anchor="lm")
            d.text((x * s, 31 * s), two, font=self.plain, fill=look["soft"], anchor="lm")
        else:
            d.text((x * s, h / 2 - 0.5 * s), one, font=self.bold, fill=look["ink"], anchor="lm")
        glass.alpha_composite(self.orb(kind, step), (self.px(6), (h - self.px(ORB)) // 2))
        im.paste(glass, (m, m), full)  # the shadow is not seen through the glass
        return im

    def scene(self, box: tuple, kind: str, texts: tuple, step: tuple | None, tip: tuple, work: tuple, avoid: tuple | None = None, framed: bool = True):
        """Frame and label in one picture that is no larger than both, and its upper left corner on the screen."""
        label, m, f = self.label(kind, *texts, step), self.px(MARGIN), self.px(8)
        x, y = label_place(box, (label.width - 2 * m, label.height - 2 * m), tip, work, self.s, avoid)
        parts = [(label, x - m, y - m)]
        if framed:
            parts.insert(0, (self.frame(box[2] - box[0], box[3] - box[1], kind), box[0] - f, box[1] - f))
        left, top = min(p[1] for p in parts), min(p[2] for p in parts)
        im = self.I.new("RGBA", (max(p[1] + p[0].width for p in parts) - left, max(p[2] + p[0].height for p in parts) - top))
        for part, px, py in parts:
            im.alpha_composite(part, (px - left, py - top))
        return im, left, top


# ---- child side: what happens when, without Windows calls ----

FADE_S, RIPPLE_S, NEAR = 0.1, 0.34, (70, 54)


class Show:
    """Gets messages and the time, tells the desktop what to paint. `desk` is Desktop or a fake."""

    def __init__(self, desk, still: bool = False, last: tuple | None = None, save=lambda x, y: None, task: str = ""):
        self.task = task
        self.desk, self.still, self.pos, self.save = desk, still, last, save
        self.kind = ""  # empty: nothing on the screen
        self.m: dict = {}
        self.flight: Flight | None = None
        self.next: tuple | None = None  # (state, when) that waits until the step could be read
        self.click = self.framed = False
        self.ring = self.since = self.shown = 0.0
        self.closed = self.fade = None
        self.hidden = False  # something of the owner lies on the target
        self.art: Art | None = None
        self.rect = None

    def message(self, m: dict, now: float) -> None:
        do = m.get("do")
        if do == "show":
            self.show(m, now)
        elif do == "hide":
            self.leave()
        elif do in HOLD and self.kind:
            if do == "done" and self.kind != "working":
                return
            wait = max(self.shown + READ_S, self.flight.start + self.flight.takes + 0.2 if self.flight else 0) if do == "done" else now
            self.next = (do, wait)
        self.desk.others("hide")  # after the first picture, so that there is no gap

    def show(self, m: dict, now: float) -> None:
        box, step = tuple(m["box"]), tuple(m["step"]) if m.get("step") else None
        kind = "working" if m["words"] else "yours"
        same = self.kind == kind and all(self.m.get(k) == m[k] for k in ("box", "words", "where", "win", "step"))
        self.click, self.next = bool(m["click"]), None
        self.since = now
        if same:
            return
        screen, self.work, s, art = self.desk.screen((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        cut = max(box[0], screen[0]), max(box[1], screen[1]), min(box[2], screen[2]), min(box[3], screen[3])
        self.box = cut if cut[2] > cut[0] and cut[3] > cut[1] else box
        first, moved = not self.kind, not self.kind or self.m.get("box") != m["box"]
        self.m, self.kind, self.step, self.art, self.shown, self.framed, self.hidden = m, kind, step, art, now, True, False
        self.tip = landing(self.box, screen, s)
        self.rect = self.desk.rect(m["win"])
        self.ring = 0.0
        if self.still or not self.pos:
            self.pos = self.tip if self.still else (min(self.tip[0] + NEAR[0] * s, screen[2] - 1), min(self.tip[1] + NEAR[1] * s, screen[3] - 1))
        self.flight = Flight(self.pos, self.tip, now, s) if not self.still and self.pos != self.tip else None
        self.fade = now if moved and not self.still else None
        self.paint(now)
        if first or not self.flight:
            self.move(now)

    def paint(self, now: float) -> None:
        im, x, y = self.art.scene(self.box, self.kind, lines(self.kind, self.m["words"], self.m["where"], self.step, self.task), self.step, self.tip, self.work, self.desk.mouse(), self.framed)
        self.at = x, y
        if not self.hidden:
            self.desk.place(im, x, y, self.strength(now))

    def strength(self, now: float) -> int:
        """The frame starts at almost half its strength: it can be seen at once."""
        return 255 if self.fade is None else min(255, int(110 + 145 * (now - self.fade) / FADE_S))

    def move(self, now: float) -> None:
        tail = [(x - self.pos[0], y - self.pos[1]) for x, y in self.flight.tail(now, DOTS, TAIL * self.art.s)] if self.flight else []
        ring = int((now - self.ring) / RIPPLE_S * RINGS) if self.ring else -1
        if not self.hidden:
            c = self.art.px(SIDE)
            self.desk.arrow(self.art.moving(self.kind, tail, ring if ring < RINGS else -1), round(self.pos[0]) - c, round(self.pos[1]) - c)

    def tick(self, now: float) -> float:
        """Paints what has changed. Returns the seconds until it wants to be called again, 0 = with the next picture of the screen."""
        if not self.kind:
            return 0.0 if self.finished() else 60.0
        if self.next and now >= self.next[1]:
            self.kind, self.next, self.since, self.fade, self.click = self.next[0], None, now, None, False
            self.paint(now)
            self.move(now)
        if self.flight:
            self.pos = self.flight.point(self.flight.part(now))
            if self.flight.over(now):
                self.pos, self.flight = self.tip, None
                self.save(*self.tip)
            self.move(now)
        if self.click and not self.flight:
            self.click, self.ring = False, 0.0 if self.still else now
        if self.ring:
            self.move(now)
            if now - self.ring >= RIPPLE_S:
                self.ring = 0.0
        if self.fade is not None:
            if self.strength(now) == 255:
                self.fade = None
            if not self.hidden:
                self.desk.place(None, *self.at, self.strength(now))
        if self.flight or self.ring or self.fade is not None:
            return 0.0
        end = self.since + HOLD[self.kind]
        if self.kind == "working" and self.closed is not None:
            end = min(end, max(self.closed, self.shown) + LINGER_S)
        if now >= end and not self.next:
            self.leave()
            return 0.0 if self.finished() else 60.0
        moved = self.follow(now)
        return 0.0 if moved else max(0.01, min(0.12, end - now if not self.next else self.next[1] - now))

    def follow(self, now: float) -> bool:
        """The target stays marked when its window is moved, and is not marked when something else lies on it."""
        win = self.m["win"]
        if not win:
            return False
        rect = self.desk.rect(win)
        if not rect:  # the click has closed it: the words stay for their time, the frame does not
            if self.framed:
                self.framed, self.rect = False, None
                self.paint(now)
            return False
        if self.rect and rect != self.rect:
            dx, dy = rect[0] - self.rect[0], rect[1] - self.rect[1]
            self.rect = rect
            if dx or dy:
                self.box = self.box[0] + dx, self.box[1] + dy, self.box[2] + dx, self.box[3] + dy
                self.tip = self.pos = self.tip[0] + dx, self.tip[1] + dy
                self.at = self.at[0] + dx, self.at[1] + dy
                if not self.hidden:
                    self.desk.place(None, *self.at, 255)
                    self.move(now)
                return True
        hidden = self.framed and self.desk.covered(win, *self.tip)
        if hidden != self.hidden:
            self.hidden = hidden
            if hidden:
                self.desk.hide()
            else:
                self.paint(now)
                self.move(now)
        return False

    def leave(self) -> None:
        if self.kind:
            self.save(*self.pos)
            self.desk.hide()
        self.kind, self.flight, self.next, self.fade, self.click, self.ring, self.m = "", None, None, None, False, 0.0, {}

    def finished(self) -> bool:
        return self.closed is not None and not self.kind


# ---- child side: Windows ----

class Layer:
    """A plain window made as "never activate". Tk and others activate their first window, which takes the owner's focus."""

    def __init__(self, desk):
        self.k, c, u = desk, desk.c, desk.u
        # topmost, layered, click-through, no taskbar entry, never activated; "Static" is a window class that always exists
        self.hwnd = c.c_void_p(u.CreateWindowExW(0x8 | 0x80000 | 0x20 | 0x80 | 0x08000000, "Static", desk.title, 0x80000000, 0, 0, 1, 1, None, None, None, None))
        u.SetWindowDisplayAffinity(self.hwnd, 0x11)  # not part of the agent's own screenshots
        self.dc, self.bits, self.bmp, self.size, self.shown = c.c_void_p(desk.g.CreateCompatibleDC(None)), c.c_void_p(), None, (0, 0), False

    def put(self, im, x: int, y: int, alpha: int = 255) -> None:
        """im=None: the same picture at another place or strength."""
        c, u, g = self.k.c, self.k.u, self.k.g
        if im is not None:
            if im.size != self.size:
                head = (c.c_uint32 * 10)(40, im.width, c.c_uint32(-im.height).value, 1 | 32 << 16)
                new = c.c_void_p(g.CreateDIBSection(self.dc, head, 0, c.byref(self.bits), None, 0))
                g.SelectObject(self.dc, new)
                if self.bmp:
                    g.DeleteObject(self.bmp)
                self.bmp, self.size = new, im.size
            raw = im.convert("RGBa").tobytes("raw", "BGRa")  # Windows wants blue first and colours times alpha
            c.memmove(self.bits, raw, len(raw))
        blend = (c.c_ubyte * 4)(0, 0, alpha, 1)
        u.UpdateLayeredWindow(self.hwnd, None, (c.c_long * 2)(x, y), (c.c_long * 2)(*self.size), self.dc, (c.c_long * 2)(0, 0), 0, blend, 2)
        if not self.shown:
            u.SetWindowPos(self.hwnd, c.c_void_p(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)  # to the top and visible, without activating
            self.shown = True

    def hide(self) -> None:
        if self.shown:
            self.k.u.ShowWindow(self.hwnd, 0)
            self.shown = False


class Desktop:
    def __init__(self, me: Badge = Badge()):
        self.title, self.own = title_of(me.slot), COLOURS[me.slot % len(COLOURS)] if me.id else None
        import ctypes
        from ctypes import wintypes as w
        self.c, self.w = ctypes, w
        self.u, self.g, self.dwm, self.k32 = (ctypes.WinDLL(x) for x in ("user32", "gdi32", "dwmapi", "kernel32"))
        u, g, vp, i = self.u, self.g, ctypes.c_void_p, ctypes.c_int
        u.SetProcessDpiAwarenessContext(vp(-4))  # same pixels as the element positions
        u.CreateWindowExW.restype, u.CreateWindowExW.argtypes = vp, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, i, i, i, i, vp, vp, vp, vp]
        u.ShowWindow.argtypes, u.SetWindowDisplayAffinity.argtypes, u.SetWindowPos.argtypes = [vp, i], [vp, w.DWORD], [vp, vp, i, i, i, i, w.UINT]
        u.UpdateLayeredWindow.argtypes = [vp, vp, vp, vp, vp, vp, w.DWORD, vp, w.DWORD]
        u.MonitorFromPoint.restype, u.MonitorFromPoint.argtypes, u.GetMonitorInfoW.argtypes = vp, [w.POINT, w.DWORD], [vp, vp]
        u.WindowFromPoint.restype, u.WindowFromPoint.argtypes = vp, [w.POINT]
        u.GetAncestor.restype, u.GetAncestor.argtypes = vp, [vp, w.UINT]
        u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [vp]
        u.GetWindowThreadProcessId.argtypes = [vp, vp]
        u.FindWindowExW.restype, u.FindWindowExW.argtypes = vp, [vp, vp, w.LPCWSTR, w.LPCWSTR]
        u.PostMessageW.argtypes = [vp, w.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        g.CreateCompatibleDC.restype = g.CreateDIBSection.restype = g.SelectObject.restype = vp
        g.CreateCompatibleDC.argtypes = g.DeleteObject.argtypes = [vp]
        g.SelectObject.argtypes, g.CreateDIBSection.argtypes = [vp, vp], [vp, vp, w.UINT, vp, vp, w.DWORD]
        self.k32.CreateEventW.restype = vp
        self.light, self.solid = self.theme()
        self.arts: dict[float, Art] = {}
        self.last = 0.0
        self.back, self.front = Layer(self), Layer(self)  # frame and label below, the arrow above

    @staticmethod
    def theme() -> tuple[bool, bool]:
        """(light, without transparency), the same settings that the dot follows."""
        import winreg
        out = []
        for name in ("AppsUseLightTheme", "EnableTransparency"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                    out.append(winreg.QueryValueEx(k, name)[0])
            except OSError:
                out.append(1)
        return out[0] == 1, out[1] == 0

    def still(self) -> bool:
        on = self.c.c_int(1)
        self.u.SystemParametersInfoW(0x1042, 0, self.c.byref(on), 0)  # "Animation effects" in the Windows settings
        return not on.value

    def screen(self, x: int, y: int) -> tuple:
        """The monitor at a point: all of it, the part without the taskbar, its scaling, the pictures for it."""
        c = self.c
        h = self.u.MonitorFromPoint(self.w.POINT(x, y), 2)
        info = (c.c_long * 10)(40)
        self.u.GetMonitorInfoW(h, info)
        dx, dy = c.c_uint(96), c.c_uint(96)
        try:
            c.windll.shcore.GetDpiForMonitor(c.c_void_p(h), 0, c.byref(dx), c.byref(dy))
        except OSError:
            pass
        s = dx.value / 96
        if s not in self.arts:
            self.arts[s] = Art(s, self.light, self.solid, self.own)
        return tuple(info[1:5]), tuple(info[5:9]), s, self.arts[s]

    def on_screen(self, at: tuple | None) -> tuple | None:
        return at if at and self.u.MonitorFromPoint(self.w.POINT(*at), 0) else None

    def rect(self, win: int) -> tuple | None:
        h = self.c.c_void_p(win)
        return window_box(win) if win and self.u.IsWindowVisible(h) and not self.u.IsIconic(h) else None

    def program(self, h) -> int:
        pid = self.w.DWORD()
        self.u.GetWindowThreadProcessId(self.c.c_void_p(h), self.c.byref(pid))
        return pid.value

    def covered(self, win: int, x: int, y: int) -> bool:
        top = self.u.GetAncestor(self.u.WindowFromPoint(self.w.POINT(int(x), int(y))), 2)
        return bool(top) and top != win and self.program(top) != self.program(win)

    def mouse(self) -> tuple[int, int]:
        p = self.w.POINT()
        self.u.GetCursorPos(self.c.byref(p))
        return p.x, p.y

    def place(self, im, x: int, y: int, alpha: int) -> None:
        self.back.put(im, x, y, alpha)

    def arrow(self, im, x: int, y: int) -> None:
        self.front.put(im, x, y)

    def hide(self) -> None:
        self.back.hide()
        self.front.hide()

    def others(self, state: str) -> None:
        """The pointers of the commands before this one, of the same task."""
        h, mine = None, (self.back.hwnd.value, self.front.hwnd.value)
        while h := self.u.FindWindowExW(None, h, "Static", self.title):
            if h not in mine:
                self.u.PostMessageW(h, SIGNAL, STATES.index(state), 0)

    def signals(self) -> list[str]:
        out, m = [], self.w.MSG()
        while self.u.PeekMessageW(self.c.byref(m), None, 0, 0, 1):
            if m.message == SIGNAL and m.wParam < len(STATES):
                out.append(STATES[m.wParam])
            self.u.DispatchMessageW(self.c.byref(m))
        return out

    def next_picture(self) -> None:
        """Waits for the screen. On a fast one (144 Hz) every second picture is enough, that halves the load."""
        import time
        while True:
            if self.dwm.DwmFlush():
                time.sleep(0.016)
            now = time.perf_counter()
            if now - self.last > 0.012:
                self.last = now
                return


def main() -> None:
    import threading
    import time
    from collections import deque
    me = read()
    desk, inbox, place = Desktop(me), deque(), state_file(me.slot)
    ready = desk.c.c_void_p(desk.k32.CreateEventW(None, False, False, None))

    def read() -> None:
        for line in sys.stdin.buffer:
            try:
                if line.strip():
                    inbox.append(json.loads(line))
                    desk.k32.SetEvent(ready)
            except ValueError:
                pass  # a line that did not fit
        inbox.append(None)
        desk.k32.SetEvent(ready)
    desk.screen(0, 0)  # loads pictures and fonts while the agent still looks for its target
    threading.Thread(target=read, daemon=True).start()
    show = Show(desk, desk.still(), desk.on_screen(last_place(time.time(), place)), lambda x, y: save_place(x, y, time.time(), place), me.name)
    while not show.finished():
        while inbox:
            m = inbox.popleft()
            if m is None:
                show.closed = time.monotonic()
                continue
            try:
                show.message(m, time.monotonic())
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        for state in desk.signals():
            if state == "hide":
                show.leave()
            elif show.kind and not show.next:
                show.next = (state, 0.0)
        wait = show.tick(time.monotonic())
        if wait:
            desk.u.MsgWaitForMultipleObjectsEx(1, desk.c.byref(ready), int(wait * 1000), 0x4FF, 4)
        else:
            desk.next_picture()
    sys.stdout and sys.stdout.flush()
    os._exit(0)  # the reading thread may still wait


if __name__ == "__main__":
    main()
