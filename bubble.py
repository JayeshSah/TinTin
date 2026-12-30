"""The dot: a small glass orb that grows into a capsule when there is something to see. It never takes the keyboard focus.

Parent side: b = Bubble(on_event); b.show("working", "Opening the page"); b.show("idle"); b.close()
Child side:  python bubble.py   (one JSON line per state on stdin, one JSON line per click on stdout, ends when stdin closes)

"idle" waits for the name, "call" (green) means that a voice call is open, "need" (amber) waits for the owner until the next state.
"""
from __future__ import annotations

import functools
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

ROOT = Path(__file__).resolve().parent
PLACE = ROOT / "place.json"
KINDS = ("loading", "idle", "muted", "listening", "heard", "thinking", "working", "ask", "phrase", "say", "stopped", "error", "call", "need")
ANSWERS = {"ask": ("yes", "no"), "phrase": ("cancel",)}  # a click can never confirm a phrase
ALWAYS = ("stop", "quit", "mute", "unmute", "hangup", "show", "tap", "start", "dashboard", "only_this", "everywhere")
ARM_S = 0.6  # Yes must have been visible this long, so that a click meant for something else cannot confirm
MIC_QUIET_S, MIC_SPEECH_S = 150.0, .18
MIC_MANUAL_S = MIC_QUIET_S  # reopening or using the controls is real interaction



def seconds_of(v) -> float:
    try:
        s = float(v)
    except (TypeError, ValueError):
        return 15.0
    return s if 0 < s <= 3600 else 15.0


def focus_snapshot(value):
    """Only timer state and the two fixed reminders cross the display pipe."""
    if not isinstance(value, dict):
        raise ValueError("Invalid focus snapshot")
    phase, seconds = value.get("phase"), value.get("seconds")
    active, paused = value.get("active"), value.get("paused")
    if phase not in ("ready", "focus", "break", "finished") or type(seconds) is not int or not 0 <= seconds <= 10800 or type(active) is not bool or type(paused) is not bool or active != (phase in ("focus", "break")) or (not active and (seconds or paused)):
        raise ValueError("Invalid focus snapshot")
    notice = value.get("notice", "")
    if notice not in ("", {"break": "Time for a short break.", "finished": "Break finished. Start again when you're ready."}.get(phase, "")):
        raise ValueError("Invalid focus notice")
    return {"phase": phase, "seconds": seconds, "active": active, "paused": paused, "notice": notice}


class Bubble:
    """Used by the agent. Nothing here waits for the window or raises: the bubble is a nicety, the agent works without it."""

    def __init__(self, on_event: Callable[[str], None] = lambda event: None):
        self.on_event, self.p = on_event, None
        self._lock, self._out, self._id = threading.RLock(), queue.Queue(), 0
        self._kitten_ready = False
        self._focus_state = None
        self._mic_published = False
        self._open: tuple[int, tuple[str, ...], float] | None = None  # the question on screen: id, possible answers, end
        try:
            self.p = subprocess.Popen([sys.executable, str(Path(__file__).resolve())], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      cwd=ROOT, text=True, encoding="utf8", errors="replace", creationflags=0x08000000)
        except OSError:
            return
        threading.Thread(target=self._write, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def show(self, kind: str, text: str = "", **extra) -> None:
        if kind not in KINDS:
            return
        msg = {**extra, "kind": kind, "text": str(text or "")[:600]}
        if kind in ANSWERS:
            msg["cut"] = len(str(text or "")) > 600
        with self._lock:
            self._open = None
            if kind in ANSWERS:
                self._id += 1
                msg["id"], msg["seconds"] = self._id, seconds_of(extra.get("seconds"))
                self._open = (self._id, ANSWERS[kind], time.monotonic() + msg["seconds"])
            if self.alive():
                self._out.put(json.dumps(msg, default=str) + "\n")

    def kitten_available(self) -> bool:
        return self._kitten_ready and self.alive()

    def kitten_action(self, name: str) -> bool:
        """Queue only a local visual command; leave all call/approval state alone."""
        if name not in ("recall", "stroll", "idle", "close"):
            return False
        with self._lock:
            if not self.kitten_available():
                return False
            self._out.put(json.dumps({"kitten_action": name}) + "\n")
            if name == "close":
                self._kitten_ready = False
            return True

    def kitten_appearance(self, scale: float, coat: str) -> bool:
        """Queue only a validated visual appearance update for an already open kitten."""
        if type(scale) not in (int, float) or not math.isfinite(scale) or not .5 <= scale <= 1.5 or not isinstance(coat, str) or not 1 <= len(coat) <= 64:
            return False
        with self._lock:
            if not self.kitten_available():
                return False
            self._out.put(json.dumps({"kitten_appearance": {"kitten_scale": float(scale), "kitten_coat": coat}}) + "\n")
            return True

    def update_focus(self, snapshot: dict) -> bool:
        """Publish the Study timer's authoritative display state without changing the open approval."""
        try:
            state = focus_snapshot(snapshot)
        except ValueError:
            return False
        with self._lock:
            if not self.alive():
                return False
            if state == getattr(self, "_focus_state", None):
                return True
            self._focus_state = state
            self._out.put(json.dumps({"focus": state}) + "\n")
            return True

    def update_mic_activity(self, speech: bool | None, level: float = 0.0) -> bool:
        """Only live VAD and normalized RMS, never audio samples or approval state."""
        if speech is not None and (type(speech) is not bool or type(level) not in (int, float) or not math.isfinite(level) or not 0 <= level <= 1):
            return False
        with self._lock:
            if not self.alive():
                return False
            if speech is None and not getattr(self, "_mic_published", False):
                return True
            self._mic_published = speech is not None
            value = None if speech is None else {"speech": speech, "level": round(float(level), 3)}
            self._out.put(json.dumps({"mic_activity": value}) + "\n")
            return True

    def limit(self, name: str) -> None:
        """Private mode: this name stays on the dot in every state. Empty: off."""
        self._out.put(json.dumps({"only": name}) + "\n")

    def alive(self) -> bool:
        return self.p is not None and self.p.poll() is None

    def close(self) -> None:
        with self._lock:
            self._open, self.on_event = None, lambda event: None
        self._out.put(None)
        if self.p:
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def _write(self) -> None:
        try:
            while (line := self._out.get()) is not None:
                self.p.stdin.write(line)
                self.p.stdin.flush()
            self.p.stdin.close()
        except (OSError, ValueError):
            pass  # the child died

    def _read(self) -> None:
        for line in self.p.stdout:
            try:
                self._event(json.loads(line))
            except Exception:  # a broken line or a failing listener must not end the reader
                continue

    def _event(self, m: dict) -> None:
        event = m.get("event")
        with self._lock:
            if event in ("kitten_ready", "kitten_unavailable"):
                self._kitten_ready = event == "kitten_ready"
                return  # child status cannot answer an approval or become a click
            if event not in ALWAYS:
                q = self._open
                if not q or m.get("id") != q[0] or event not in q[1] or time.monotonic() > q[2]:
                    return
                self._open = None  # one answer per question
            self.on_event(event)  # inside the lock: after the next show() no old answer can arrive


# ---- child side ----

ORB, MARGIN, MAX_W, MAX_H, RADIUS = 44, 30, 440, 540, 24
PAD, TEXT_X = 16, 54  # text column starts right of the orb
MORPH_MS = 320
CLEAR = 0.1  # the orb at rest lets this much more light through, there is nothing to read on it
QUESTION = tuple(ANSWERS)
WORDS = {"loading": "Getting ready", "listening": "Listening", "heard": "I did not hear anything", "thinking": "Thinking", "working": "Working on it",
         "ask": "May I go on?", "phrase": "May I go on?", "say": "...", "need": "I need your answer", "stopped": "Stopped", "error": "Something went wrong"}
CALM = {"listening": 30, "heard": 20, "stopped": 2.5, "error": 9}  # seconds until the bubble goes back by itself
DARK = {"top": (44, 46, 54), "low": (27, 28, 34), "alpha": 0.95, "ink": (255, 255, 255, 240), "soft": (235, 238, 248, 178), "rim": (255, 255, 255, 46), "lip": (255, 255, 255, 60),
        "edge": (0, 0, 0, 120), "fill": (255, 255, 255, 30), "hover": (255, 255, 255, 52), "press": (255, 255, 255, 18), "shade": 1.0,
        "blue": (90, 170, 255), "amber": (255, 184, 77), "red": (255, 112, 104), "grey": (165, 168, 180), "green": (88, 214, 141), "on": (20, 18, 16)}
LIGHT = {"top": (255, 255, 255), "low": (240, 241, 246), "alpha": 0.95, "ink": (20, 21, 26, 240), "soft": (40, 42, 54, 190), "rim": (255, 255, 255, 200), "lip": (255, 255, 255, 255),
         "edge": (0, 0, 0, 46), "fill": (20, 22, 40, 20), "hover": (20, 22, 40, 36), "press": (20, 22, 40, 56), "shade": 0.62,
         "blue": (0, 98, 214), "amber": (182, 88, 0), "red": (196, 32, 26), "grey": (104, 106, 118), "green": (14, 128, 66), "on": (255, 255, 255)}
ACCENT = {"ask": "amber", "phrase": "red", "error": "red", "stopped": "grey", "call": "green", "need": "amber"}


def spring(t: float) -> float:
    """A soft spring from 0 to 1 that goes about one percent too far and settles."""
    return 1.0 if t >= 1 else 1 - math.exp(-7 * t) * (math.cos(5 * t) + 1.4 * math.sin(5 * t))


# signs that turn the reading direction: a file name could make a question look like another one
TURNERS = dict.fromkeys([0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])


def clean(s) -> str:
    """One paragraph, without half characters that a text engine could choke on."""
    return " ".join(str(s or "").encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").replace("\0", " ").translate(TURNERS).split())


@functools.cache
def ui() -> SimpleNamespace:
    """The window classes. Qt is loaded only in the child, the agent itself stays light and runs without it."""
    import ctypes
    import winreg

    from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation
    from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                               QRadialGradient, QTextLayout, QTextOption)
    from PySide6.QtWidgets import QWidget

    user = ctypes.WinDLL("user32")
    vp = ctypes.c_void_p
    user.GetWindowLongPtrW.argtypes, user.GetWindowLongPtrW.restype = [vp, ctypes.c_int], ctypes.c_ssize_t
    user.SetWindowLongPtrW.argtypes, user.SetWindowLongPtrW.restype = [vp, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
    user.SetWindowDisplayAffinity.argtypes = [vp, ctypes.c_uint32]
    user.SetWindowPos.argtypes = [vp, vp, *[ctypes.c_int] * 4, ctypes.c_uint]
    real = QGuiApplication.platformName() == "windows"
    families = set(QFontDatabase.families())
    MIDDLE = Qt.AlignmentFlag.AlignVCenter
    CENTER = Qt.AlignmentFlag.AlignCenter

    def font(px: int, bold: bool = False, large: bool = False) -> QFont:
        name = "Segoe UI Variable Display" if large else "Segoe UI Variable Text"
        f = QFont(name if name in families else "Segoe UI")
        f.setPixelSize(px)
        f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return f
    BODY, STRONG, SMALL, LABEL, BIG, COUNT = font(14), font(14, True), font(12), font(13, True), font(28, True, True), font(11, True)

    def color(c, alpha: float = 1.0) -> QColor:
        return QColor(c[0], c[1], c[2], int((c[3] if len(c) > 3 else 255) * max(0.0, min(1.0, alpha))))

    def pen(c: QColor, w: float) -> QPen:
        return QPen(c, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)

    def width(s: str, f: QFont) -> float:
        return math.ceil(QFontMetricsF(f).horizontalAdvance(s)) + 1

    def wrap(s: str, f: QFont, w: float, most: int) -> list[str]:
        """At most `most` lines; what does not fit ends in an ellipsis. Short paragraphs get lines of similar length, no lonely last word."""
        out, cut = broken(s, f, w, most)
        if len(out) == 1 or cut:
            return out
        low, high = w / 2, w
        while high - low > 4:
            mid = (low + high) / 2
            got, cut = broken(s, f, mid, most)
            low, high, out = (mid, high, out) if cut or len(got) > len(out) else (low, mid, got)
        return out

    def broken(s: str, f: QFont, w: float, most: int) -> tuple[list[str], bool]:
        t, raw, out = QTextLayout(s, f), s.encode("utf-16-le"), []
        o = QTextOption()
        o.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        t.setTextOption(o)
        t.beginLayout()
        while (line := t.createLine()).isValid():
            line.setLineWidth(w)
            a, n = line.textStart(), line.textLength()
            if len(out) == most - 1:
                rest = raw[2 * a:].decode("utf-16-le", "replace")
                out.append(QFontMetricsF(f).elidedText(rest, Qt.TextElideMode.ElideRight, w))
                return out, out[-1] != rest
            out.append(raw[2 * a:2 * (a + n)].decode("utf-16-le", "replace").rstrip())
        t.endLayout()
        return out, False

    def motion_off() -> bool:
        on = ctypes.c_int(1)
        user.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # "Animation effects" in the Windows settings
        return not on.value

    def solid() -> bool:
        """"Transparency effects" is switched off in the Windows settings."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "EnableTransparency")[0] == 0
        except OSError:
            return False

    def rounded(r: QRectF, radius: float = RADIUS) -> QPainterPath:
        p = QPainterPath()
        radius = min(radius, r.width() / 2, r.height() / 2)
        p.addRoundedRect(r, radius, radius)
        return p

    def material(p: QPainter, r: QRectF, look: dict, opaque: bool, radius: float = RADIUS, clear: float = 0) -> None:
        """The one material: smoked or frosted glass, lit from above, with a bright inner lip and a dark outer hairline."""
        a = 1.0 if opaque else look["alpha"] - clear
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, color(look["top"], a))
        g.setColorAt(1, color(look["low"], min(1.0, a + 0.03)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(look["edge"]))
        p.drawPath(rounded(r, radius).subtracted(rounded(r.adjusted(1, 1, -1, -1), radius - 1)))
        p.setBrush(g)
        p.drawPath(rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5))
        lip = QLinearGradient(r.topLeft(), r.bottomLeft())
        lip.setColorAt(0, color(look["lip"]))
        lip.setColorAt(min(1.0, 18 / max(r.height(), 1)), color(look["rim"]))
        lip.setColorAt(1, color(look["rim"], 0.45))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(lip), 1))
        p.drawPath(rounded(r.adjusted(1.5, 1.5, -1.5, -1.5), radius - 1.5))

    def asleep(p: QPainter, c: QPointF, look: dict) -> None:
        """A crossed-out microphone, no light in the orb."""
        p.save()
        p.translate(c)
        p.scale(1.15, 1.15)
        x = y = 0.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(look["soft"]))
        p.drawRoundedRect(QRectF(x - 3.4, y - 10, 6.8, 12.6), 3.4, 3.4)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen(color(look["soft"]), 1.8))
        p.drawArc(QRectF(x - 6.8, y - 7.6, 13.6, 13.6), 180 * 16, 180 * 16)
        p.drawLine(QPointF(x, y + 6), QPointF(x, y + 9.6))
        a, b = QPointF(x - 9.2, y - 9.2), QPointF(x + 9.2, y + 9.2)
        p.setPen(QPen(color(look["low"]), 5.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))  # a gap, so that the stroke stands free
        p.drawLine(a, b)
        p.setPen(pen(color(look["red"]), 2.2))
        p.drawLine(a, b)
        p.restore()

    def iris(p: QPainter, c: QPointF, r: float, kind: str, look: dict, t: float, left: float = 0, share: float = 0) -> None:
        """The light inside the orb. One accent colour and one motion per state."""
        if kind == "muted":
            return asleep(p, c, look)
        hue = look[ACCENT.get(kind, "blue")]
        box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen(color(hue, 0.26), 2.2))
        p.drawEllipse(box)
        if kind in QUESTION:  # the ring is the countdown
            p.setPen(pen(color(hue), 2.4))
            p.drawArc(box, 90 * 16, int(share * 360 * 16))
            p.setFont(COUNT)
            p.setPen(color(look["ink"]))
            p.drawText(box, CENTER, str(math.ceil(left)))
            return
        if kind in ("stopped", "error"):
            p.setPen(pen(color(hue, 0.9), 2.2))
            p.drawEllipse(box)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(hue))
            if kind == "stopped":
                p.drawRoundedRect(QRectF(c.x() - 4, c.y() - 4, 8, 8), 2, 2)
            else:
                p.drawRoundedRect(QRectF(c.x() - 1.2, c.y() - 6, 2.4, 7.4), 1.2, 1.2)
                p.drawEllipse(QPointF(c.x(), c.y() + 4.6), 1.5, 1.5)
            return
        if kind in ("loading", "thinking", "working"):  # light that travels round
            g = QConicalGradient(c, -t * (300 if kind == "working" else 200) % 360)
            g.setColorAt(0, color(hue))
            g.setColorAt(0.62, color(hue, 0))
            g.setColorAt(0.93, color(hue, 0))
            g.setColorAt(1, color(hue))
        else:
            g = QConicalGradient(c, 125)  # lit from the upper left, like the glass
            g.setColorAt(0, color(hue))
            g.setColorAt(0.5, color(hue, 0.35))
            g.setColorAt(1, color(hue))
        p.setPen(QPen(QBrush(g), 2.4))
        p.drawEllipse(box)
        beat = {"say": 0.5 + 0.5 * math.sin(t * 7) * math.sin(t * 2.3), "listening": 0.5 + 0.5 * math.sin(t * 4), "call": 0.5 + 0.5 * math.sin(t * 2), "need": 0.5 + 0.5 * math.sin(t * 5), "thinking": 0.5 + 0.5 * math.sin(t * 2.6)}.get(kind, 0.5)
        core = r * (0.34 + 0.16 * beat)
        g = QRadialGradient(QPointF(c.x() - core * 0.35, c.y() - core * 0.45), core * 1.6)
        g.setColorAt(0, color([min(255, int(v + (255 - v) * 0.55)) for v in hue]))
        g.setColorAt(1, color(hue))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawEllipse(c, core, core)

    class Glass(QWidget):
        """A window that is never activated, has no taskbar entry and is not part of screenshots."""

        def __init__(self, owner: QWidget | None = None, through: bool = False):
            f = Qt.WindowType
            flags = f.Tool | f.FramelessWindowHint | f.WindowStaysOnTopHint | f.WindowDoesNotAcceptFocus | f.NoDropShadowWindowHint
            super().__init__(owner, flags | f.WindowTransparentForInput if through else flags)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if real:
                h = int(self.winId())
                user.SetWindowLongPtrW(h, -20, user.GetWindowLongPtrW(h, -20) | 0x08000000 | 0x80)  # never activate, tool window
                user.SetWindowDisplayAffinity(h, 0x11)

        def on_top(self) -> None:
            if real:
                user.SetWindowPos(int(self.winId()), -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # no size, no move, no activate

    class Shadow(Glass):
        """The soft shadow is its own window, because clicks on it must reach the program below."""

        def __init__(self):
            super().__init__(through=True)
            self.shape, self.shade = QRectF(), 1.0

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(-self.pos())
            whole = QPainterPath()
            whole.addRect(QRectF(self.geometry()))
            p.setClipPath(whole.subtracted(rounded(self.shape.adjusted(1, 1, -1, -1))))  # glass lets light through, so nothing dark under it
            p.setPen(Qt.PenStyle.NoPen)
            for spread, down, dark in [(s, 7, 5) for s in range(-4, 20, 2)] + [(s, 1.5, 9) for s in range(0, 4)]:
                p.setBrush(QColor(0, 0, 0, int(dark * self.shade)))
                p.drawPath(rounded(self.shape.adjusted(-spread, -spread, spread, spread).translated(0, down), RADIUS + spread))

    class Menu(Glass):
        """Right click menu. An ordinary menu would need the focus to notice a click elsewhere, this one looks at the mouse button."""
        ROW, W = 30, 204

        def __init__(self, owner, tell, look: dict, opaque: bool, busy: bool, on_call: bool, note: str = "", at: QPoint | None = None, only: str | None = None):
            super().__init__(owner)
            self.rows = [("start", "Talk", not on_call), ("dashboard", "Dashboard", True), ("show", "Show command window", True), ("stop", "Stop task", busy), ("quit", "Quit Jarvis", True)]
            if only is not None:  # None: a Claude call, where it does not apply
                self.rows.insert(1, ("everywhere", "Work everywhere again", True) if only else ("only_this", "Work only in this program", True))
            if note:
                self.rows.insert(0, ("", note, False))
            self.tell, self.look, self.opaque, self.hot = tell, look, opaque, -1
            self.resize(self.W, self.ROW * len(self.rows) + 12)
            self.setMouseTracking(True)
            self.watch = QTimer(self, interval=40, timeout=self.look_away)
            at = at or QCursor.pos()
            area = (QGuiApplication.screenAt(at) or QGuiApplication.primaryScreen()).availableGeometry()
            self.move(max(area.left(), min(at.x(), area.right() - self.width())), at.y() - self.height() if at.y() + self.height() > area.bottom() else at.y())

        def open(self) -> None:
            self.show()
            self.on_top()
            self.watch.start()

        def look_away(self) -> None:
            if not self.geometry().contains(QCursor.pos()) and any(user.GetAsyncKeyState(k) & 0x8000 for k in (1, 2)):
                self.end()

        def end(self) -> None:
            self.watch.stop()
            self.hide()

        def row(self, at: QPointF) -> int:
            i = int((at.y() - 6) // self.ROW)
            return i if self.rect().contains(at.toPoint()) and 0 <= i < len(self.rows) and self.rows[i][2] else -1

        def mouseMoveEvent(self, e):
            self.hot = self.row(e.position())
            self.update()

        def leaveEvent(self, _):
            self.hot = -1
            self.update()

        def mouseReleaseEvent(self, e):
            i = self.row(e.position())
            if i >= 0 and e.button() == Qt.MouseButton.LeftButton:
                self.end()
                self.tell(self.rows[i][0])

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            material(p, QRectF(self.rect()), self.look, self.opaque, 12)
            for i, (event, label, on) in enumerate(self.rows):
                r = QRectF(6, 6 + i * self.ROW, self.W - 12, self.ROW)
                if i == self.hot:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(color(self.look["blue"]))
                    p.drawRoundedRect(r, 7, 7)
                f = BODY if event else SMALL
                p.setFont(f)
                p.setPen(color(self.look["on"]) if i == self.hot else color(self.look["ink"], 1 if on else 0.42) if event else color(self.look["soft"]))
                p.drawText(r.adjusted(10, 0, -8, 0), MIDDLE, wrap(label, f, r.width() - 18, 1)[0])

    class Body(Glass):
        """The visible bubble. The window has a fixed size, the shape inside it moves: no flicker, and clicks beside the shape go to the program below."""

        def __init__(self, send: Callable[[str, int], None], place: Path = PLACE, light: bool | None = None, still: bool | None = None, clock: Callable[[], float] = time.monotonic, *, call_tile: bool = False, audio_enabled: bool = False):
            self.call_tile, self.audio_enabled = call_tile, audio_enabled
            self.tile_open = self.closing_call = False
            self.focus_state = self.focus_received = None
            self.companion_only = False
            self.mic_activity, self.mic_levels = None, [0.0] * 5
            self.mic_since = self.manual_until = 0.0
            self.auto_compact = False
            self.kitten_drag_constraint = None  # optional Pet owns visible bounds and swept collision
            self.call_started, self.mic_on, self.mute_supported = None, False, False
            self.native_voice = False
            self.shadow = Shadow()
            super().__init__(self.shadow)  # owned by the shadow, so it always lies above it
            self.setAccessibleName("TinTin call tile" if call_tile else "Jarvis")
            self.setMouseTracking(True)
            self.send, self.place, self.clock, self.force_light, self.force_still = send, place, clock, light, still
            self.only, self.message = "", {"kind": "idle"}  # the one program of private mode; the message that is on the screen
            self.view = self.old = self.lay(self.message)
            self.task: dict | None = None  # the running task, to go back to after a question
            self.base: dict = {"kind": "idle"}  # the state at rest: waiting for the name, or in a call
            self.sleep: dict | None = None  # the "muted" state, to go back to after a question
            self.heard, self.seen, self.end, self.kept = "", None, 0.0, (None, None)
            self.t, self.grip, self.pressed, self.hot, self.menu = 1.0, None, "", "", None
            self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=MORPH_MS)
            self.anim.valueChanged.connect(self.step)
            self.tick = QTimer(self, timeout=self.beat)
            self.calm = QTimer(self, singleShot=True, timeout=self.back)
            self.orb = self.load()
            self.settings()
            self.start = self.goal = self.shape = self.target()
            self.settle()
            self.step(1.0)
            app = QGuiApplication.instance()
            app.styleHints().colorSchemeChanged.connect(self.repaint_all)
            app.screenRemoved.connect(self.screens)
            app.primaryScreen().availableGeometryChanged.connect(self.screens)

        # --- place on the screen ---
        def load(self) -> QPointF:
            try:
                d = json.loads(self.place.read_text("utf8"))
                return self.keep(QPointF(float(d["x"]), float(d["y"])))
            except (OSError, ValueError, KeyError, TypeError):
                a = QGuiApplication.primaryScreen().availableGeometry()
                return QPointF(a.x() + a.width() - ORB - 20, a.y() + a.height() - ORB - 16)

        def area(self, at: QPointF) -> QRect:
            mid = (at + QPointF(ORB / 2, ORB / 2)).toPoint()
            return (QGuiApplication.screenAt(mid) or QGuiApplication.primaryScreen()).availableGeometry()

        def keep(self, at: QPointF) -> QPointF:
            a = self.area(at)
            return QPointF(max(a.x() + 4, min(at.x(), a.x() + a.width() - ORB - 4)), max(a.y() + 4, min(at.y(), a.y() + a.height() - ORB - 4)))

        def screens(self, *_) -> None:
            self.orb = self.load()
            self.go()

        def sides(self) -> tuple[bool, bool]:
            """Grow to the left when the orb is in the right half, and upwards when it is in the lower half."""
            a = self.area(self.orb)
            return self.orb.x() + ORB / 2 > a.center().x(), self.orb.y() + ORB / 2 > a.center().y()

        def target(self) -> QRectF:
            right, low = self.sides()
            w, h = self.view["size"]
            return QRectF(self.orb.x() + (ORB - w if right else 0), self.orb.y() + (ORB - h if low else 0), w, h)

        def settle(self, final: bool = False) -> None:
            if self.call_tile:
                # The shape stays in global desktop coordinates (also the pet's obstacle).
                # Reserve only the start-to-goal union for a morph; static surfaces fit the actual shape.
                r = self.shape if final else self.start.united(self.goal)
                margin = 2 if final else 8  # antialiasing and the small spring overshoot
                frame = r.adjusted(-margin, -margin, margin, margin)
                self.shadow.setGeometry(frame.adjusted(-20, -20, 20, 27).toAlignedRect())
                self.setGeometry(frame.toAlignedRect())
                return
            right, low = self.sides()
            w, h = MAX_W + 2 * MARGIN, MAX_H + 2 * MARGIN
            x = self.orb.x() + (ORB + MARGIN - w if right else -MARGIN)
            y = self.orb.y() + (ORB + MARGIN - h if low else -MARGIN)
            for win in (self.shadow, self):
                win.setGeometry(round(x), round(y), w, h)

        # --- states ---
        def settings(self) -> None:
            self.still = motion_off() if self.force_still is None else self.force_still
            self.opaque = solid()

        def look(self) -> dict:
            light = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light if self.force_light is None else self.force_light
            return LIGHT if light else DARK

        def limit(self, name: str) -> None:
            """The sign of private mode comes or goes, everything else stays. A question must be visible for a moment again, its buttons have moved."""
            name = clean(name)[:40]
            if self.call_tile and (self.message["kind"] in ("idle", "muted", "call") or self.mic_waiting()) and name == self.only:
                return
            self.only = name
            self.old, self.view = self.view, self.lay(self.message)
            self.seen, self.pressed, self.hot, self.kept = None, "", "", (None, None)
            self.go()

        def handle(self, m: dict) -> None:
            if "mic_activity" in m:
                if set(m) == {"mic_activity"} and self.call_tile:
                    self.set_mic_activity(m["mic_activity"])
                return
            if "focus" in m:
                if set(m) == {"focus"} and self.call_tile:
                    self.set_focus(m["focus"])
                return
            if "only" in m:
                return self.limit(m["only"])
            kind = m.get("kind")
            if kind not in KINDS:
                return
            if self.call_tile:
                if kind in ("idle", "muted", "call") and m == self.message:
                    return  # repeated idle updates must not restart the morph
                # Backend metadata is authoritative; never infer a running microphone in preview.
                if type(m.get("companion_only")) is bool:
                    self.companion_only = m["companion_only"]
                if type(m.get("native_voice")) is bool:
                    self.native_voice = m["native_voice"]
                active = self.audio_enabled and not self.companion_only and m.get("call_active", kind == "call" or (kind not in ("idle", "muted", "loading") and self.call_started is not None))
                previous_kind = self.message["kind"]
                if active and not self.closing_call:
                    # Only the actual unmuted waiting state may compact; tasks/approvals are never hidden.
                    if kind not in ("idle", "call", "listening") or previous_kind not in ("idle", "call", "listening"):
                        self.auto_compact = False
                        self.mic_since = self.clock()
                    if not self.auto_compact:
                        self.tile_open = True
                elif not active:
                    if self.call_started is not None:
                        self.tile_open = False
                    self.closing_call = False
                self.call_started = (self.clock() if self.call_started is None else self.call_started) if active else None
                self.mic_on = bool(self.audio_enabled and not self.companion_only and m.get("mic_on", kind == "call" or (active and kind not in ("muted",))))
                self.mute_supported = bool(m.get("mute_supported", False))
                if not active or not self.mic_on:
                    self.mic_activity, self.mic_levels = None, [0.0] * 5
                    self.auto_compact = False
                    self.manual_until = 0.0
                    if active and not self.closing_call:
                        self.tile_open = True
            if kind in ("idle", "call"):
                self.base = m
            if kind == "heard":
                self.heard = clean(m.get("text"))
            if kind == "thinking" and not m.get("text"):
                m = {**m, "text": self.heard}
            if kind in ("idle", "muted", "loading", "stopped", "error", "working", "call", "need"):
                self.task = m if kind == "working" else None
            if kind == "muted":
                self.sleep = m
            elif m.get("voice") is False:
                self.sleep = self.sleep or {"kind": "muted"}
            elif m.get("voice") or kind in ("idle", "loading", "listening", "heard", "thinking", "say"):  # these need open ears
                self.sleep = None
            self.settings()
            self.message = m
            self.old, self.view = self.view, self.lay(m)
            self.seen, self.pressed, self.hot, self.kept = None, "", "", (None, None)
            wait = CALM.get(kind)
            if kind == "say":
                wait = 4 + len(self.view["text"]) / 11
            if kind in QUESTION:
                wait = self.view["seconds"]
                self.end = self.clock() + wait
            self.calm.start(int(wait * 1000)) if wait else self.calm.stop()
            pace = 100 if kind in QUESTION else 33 if kind in ("loading", "listening", "thinking", "working", "say", "call", "need") else 0
            if self.still:
                pace = 250 if kind in QUESTION else 0
            if self.view.get("tile"):
                pace = 250 if self.call_started is not None else 0
            if self.mic_waiting():
                pace = 100
            self.tick.start(pace) if pace else self.tick.stop()
            self.go()
            if self.isVisible():
                self.shadow.on_top()
                self.on_top()

        def set_focus(self, snapshot: dict) -> None:
            try:
                value = focus_snapshot(snapshot)
            except ValueError:
                return
            if value == self.focus_received:
                return  # also suppress a replay of a locally dismissed completion notice
            self.focus_received = value
            self.apply_focus(value if value["active"] or value["notice"] else None)

        def apply_focus(self, value) -> None:
            was_visible = bool(self.focus_state)
            self.focus_state = value
            self.setAccessibleDescription(value["notice"] if value else "")
            if self.message["kind"] not in ("idle", "muted", "call") and not self.mic_waiting():
                return  # approval / status popovers keep their original hit layout
            if was_visible != bool(value):
                self.relayout_tile()
            else:
                self.update()  # seconds and phase changes never morph or interrupt the controls

        def back(self) -> None:
            self.handle(self.task or self.sleep or self.base)

        def go(self) -> None:
            self.anim.stop()
            self.start, self.goal = QRectF(self.shape), self.target()
            if self.call_tile:
                span = self.start.united(self.goal)
                if span.width() > MAX_W + MARGIN or span.height() > MAX_H + MARGIN:
                    self.step(1.0)  # monitor change: never allocate a desktop-sized morph surface
                    return
            self.settle()
            if self.still or not self.isVisible():
                self.step(1.0)
            else:
                self.step(0.0)
                self.anim.start()

        def step(self, t: float) -> None:
            self.t, k = t, spring(t)
            self.shape = QRectF(*(u + (v - u) * k for u, v in zip(self.start.getRect(), self.goal.getRect())))
            if self.call_tile and t >= 1:
                self.settle(final=True)
            self.repaint_all()

        def repaint_all(self, *_) -> None:
            self.shadow.shape, self.shadow.shade = self.shape, self.look()["shade"]
            self.shadow.update()
            self.update()

        def mic_waiting(self) -> bool:
            return bool(self.call_tile and self.audio_enabled and self.call_started is not None and self.mic_on
                        and not self.companion_only and not self.closing_call and self.mic_activity is not None
                        and self.message["kind"] in ("idle", "call", "listening"))

        def set_mic_activity(self, value) -> None:
            if not (self.audio_enabled and self.call_started is not None and self.mic_on and not self.companion_only and not self.closing_call):
                return
            if value is None:
                if self.mic_activity is None:
                    return
                self.mic_activity, self.mic_levels = None, [0.0] * 5
                if self.auto_compact or self.message["kind"] == "listening":
                    self.auto_compact = False
                    self.tile_open = True
                    self.relayout_tile()
                return
            if not isinstance(value, dict) or set(value) != {"speech", "level"} or type(value["speech"]) is not bool or type(value["level"]) not in (int, float) or not math.isfinite(value["level"]) or not 0 <= value["level"] <= 1:
                return
            first = self.mic_activity is None
            if first or value["speech"] != self.mic_activity:
                self.mic_since = self.clock()
            self.mic_activity = value["speech"]
            self.mic_levels = self.mic_levels[1:] + [float(value["level"])]
            if self.mic_waiting():
                if first:
                    self.relayout_tile()
                if not self.tick.isActive() or self.tick.interval() != 100:
                    self.tick.start(100)
                self.sync_mic_view()

        def sync_mic_view(self) -> None:
            if not self.mic_waiting() or self.grip or self.pressed or self.hot:
                return
            now = self.clock()
            since = now - self.mic_since
            compact = self.auto_compact
            if self.mic_activity and since >= MIC_SPEECH_S:
                compact = False
            elif not self.mic_activity and since >= MIC_QUIET_S and now >= self.manual_until:
                compact = True
            if compact != self.auto_compact:
                self.auto_compact, self.tile_open = compact, not compact
                self.relayout_tile()

        def beat(self) -> None:
            self.sync_mic_view()
            self.update(QRectF(self.shape.x() - self.x(), self.shape.y() - self.y(), self.shape.width(), self.shape.height()).toAlignedRect())

        def armed(self) -> bool:
            return self.seen is not None and self.clock() - self.seen >= ARM_S and self.clock() < self.end

        # --- layout ---
        def lay(self, m: dict) -> dict:
            """Sizes and places of everything in one state, relative to the upper left corner of the shape."""
            kind, said = m["kind"], clean(m.get("text"))
            if self.call_tile and self.closing_call and kind == "listening":
                kind = "idle"  # hang-up collapses immediately even during listening
            v = {"kind": kind, "text": said, "id": m.get("id", 0), "seconds": seconds_of(m.get("seconds")), "texts": [], "buttons": [], "wave": None}
            sign = wrap(f"Only {self.only}", SMALL, 180, 1)[0] if self.only else ""
            waiting = self.mic_waiting()
            if self.call_tile and self.tile_open and (kind in ("idle", "muted", "call") or waiting):
                live = self.call_started is not None
                left = "mute" if self.mic_on else "unmute" if live else "start"
                title = "Mute" if self.mic_on or not self.audio_enabled else "Unmute" if live else "Start call"
                if live and not self.mute_supported:
                    title = "Mute n/a"
                status = ("Mic on" if self.mic_on else "Mic off") + (" · Preview" if not self.audio_enabled else " · In call" if live else " · Ready")
                if self.companion_only:
                    title, status = "Call off", "Companion | Mic off"
                if self.native_voice:
                    left, title = ("show", "Terminal") if live else ("start", "Start Codex")
                    if live:
                        status = ("Stop in terminal" if "/voice stop" in said else
                                  "Mute in terminal" if "/voice mute" in said else "Voice in terminal")
                    else:
                        status = "Native voice ready" if not said or "Start opens terminal" in said else "See dashboard"
                v["texts"].append((13, 30, 18, status, SMALL, "soft" if self.native_voice else "green" if self.mic_on else "red"))
                if sign:
                    v["texts"].append((13, 47, 13, wrap(sign, SMALL, 149, 1)[0], SMALL, "soft"))
                v["buttons"] = [(left, title, (11, 62, 74, 30)), ("hangup", "Stop info" if self.native_voice and live else "Hang up", (93, 62, 74, 30)), ("dashboard", "…", (144, 7, 24, 21))]
                disabled = [] if self.audio_enabled and not self.companion_only and (not live or self.mute_supported or self.native_voice) else [left]
                if waiting:
                    v["mic_wave"] = (132, 40)
                if self.focus_state:
                    v["focus_rect"] = (11, 99, 156, 20)
                return {**v, "tile": True, "disabled": disabled, "size": (178.0, 124.0 if self.focus_state else 102.0), "iris": (22, 22, 10.5)}
            if kind in ("idle", "muted", "call") or waiting:
                if sign:
                    v["texts"].append((ORB - 2, 0, ORB, sign, SMALL, "ink"))
                w = float(ORB + width(sign, SMALL) + 12) if sign else ORB
                if self.focus_state:
                    v["focus_rect"] = (w, 2, 106, 40)
                    w += 112
                return {**v, "size": (w, ORB), "iris": (22, 22, 10.5)}
            said, room, x, y = said or WORDS[kind], MAX_W - TEXT_X - PAD - 2, TEXT_X, 0.0

            def put(lines, f, tone, tall, gap=0.0):
                nonlocal y
                y += gap
                for s in lines:
                    v["texts"].append((x, y, tall, s, f, tone))
                    y += tall
            longest = lambda: max(width(s, f) for *_, s, f, _ in v["texts"])
            if sign and kind != "listening":
                put([sign], SMALL, "blue", 17)
            if kind in QUESTION:
                voice = m.get("voice") is not False
                most, few = (15, 4) if kind == "ask" else (8, 3)  # nobody may agree to something that is not shown in full
                cut = bool(m.get("cut")) or broken(said, STRONG, room, most)[1] or broken(clean(m.get("reason")), SMALL, room, few)[1]
                put(wrap(said, STRONG, room, most), STRONG, "ink", 20)
                if why := clean(m.get("reason")):
                    put(wrap(why, SMALL, room, few), SMALL, "soft", 17, 3)
                if kind == "phrase" and voice:
                    put(["To confirm, say:"], SMALL, "soft", 17, 14)
                    two = clean(m.get("phrase")) or "..."
                    beside = width(two, BIG) <= room - 90  # Cancel stands beside the two words if there is room
                    put(wrap(two, BIG, room, 2), BIG, "ink", 38, 1)
                w = MAX_W if kind == "phrase" and voice else max(340.0, x + PAD + longest())
                y += (-34 if beside else 4) if kind == "phrase" and voice else 14
                hint = ("Too long to show: listen, then say yes or no" if voice else "Too long to show, so only No") if kind == "ask" and cut else ("Say yes or no" if voice else "Click yes or no") if kind == "ask" else "" if voice else "Wake me up to confirm by voice"
                if hint:
                    v["texts"].append((x, y, 30, hint, SMALL, "soft"))
                edge = w - PAD
                for event, label in [("no", "No")] if kind == "ask" and cut else [("yes", "Yes"), ("no", "No")] if kind == "ask" else [("cancel", "Cancel")]:
                    bw = max(68, width(label, LABEL) + 32)
                    v["buttons"].append((event, label, (edge - bw, y + PAD, bw, 30)))
                    edge -= bw + 8
                h, top, v["iris"] = y + 30 + 2 * PAD, PAD, (30, PAD + 14, 14)
            else:
                f = STRONG if kind in ("working", "listening", "stopped", "error", "need") else BODY
                stop = 78 if kind == "working" else 0
                side = stop + 14 if stop else 0
                if kind == "listening":
                    v["wave"] = (x, 25)
                    x += 38
                    if sign:
                        put([sign], SMALL, "blue", 17)
                put(wrap(said, f, room - (x - TEXT_X) - side, 3), f, "soft" if kind == "thinking" and v["text"] else "ink", 20)
                if kind == "working" and m.get("step"):
                    put([f"Step {clean(m['step'])[:6]}"], SMALL, "soft", 16)
                w = x + longest() + PAD + 4 + side
                h = max(50.0, y + 26)
                top, v["iris"] = (h - y) / 2, (27, min(h / 2, 32), 12.5)
                if stop:
                    v["buttons"].append(("stop", "Stop", (w - stop - 11, (h - 30) / 2, stop, 30)))
            v["texts"] = [(a, b + top, *rest) for a, b, *rest in v["texts"]]
            return {**v, "size": (float(w), float(h))}

        def button_at(self, at: QPointF) -> str:
            """The button under a point of this window."""
            at = at + QPointF(self.pos()) - self.shape.topLeft()
            if self.t < 0.5:
                return ""
            if self.focus_state and not self.focus_state["active"] and self.view.get("focus_rect") and QRectF(*self.view["focus_rect"]).contains(at):
                return "focus_dismiss"  # local visual control, never a parent audio/approval event
            return next((e for e, _, r in self.view["buttons"] if QRectF(*r).contains(at)), "")

        # --- painting ---
        def paintEvent(self, _):
            p, look, now = QPainter(self), self.look(), 0.0 if self.still else self.clock()
            if self.t < 1:
                self.face(p, look)
            else:  # only orb and wave move now, the rest is painted once
                key = (id(self.view), id(look), self.hot, self.pressed, self.armed(), self.opaque, self.shape.getRect(), self.pos().toTuple(), self.devicePixelRatioF())
                if self.kept[0] != key:
                    pic = QPixmap(self.size() * self.devicePixelRatioF())
                    pic.setDevicePixelRatio(self.devicePixelRatioF())
                    pic.fill(Qt.GlobalColor.transparent)
                    q = QPainter(pic)
                    self.face(q, look)
                    q.end()
                    self.kept = (key, pic)
                p.drawPixmap(0, 0, self.kept[1])
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(self.shape.topLeft() - QPointF(self.pos()))
            new = min(1.0, max(0.0, (self.t - 0.25) / 0.5))
            if self.view["wave"]:
                self.wave(p, look, now, new)
            k = spring(self.t)
            x, y, r = (a + (b - a) * k for a, b in zip(self.old["iris"], self.view["iris"]))
            left = max(0.0, self.end - self.clock())
            if self.view.get("tile"):
                elapsed = 0 if self.call_started is None else max(0, int(self.clock() - self.call_started))
                p.setPen(color(look["ink"]))
                p.setFont(font(23, True))
                p.drawText(QRectF(13, 4, 125, 29), MIDDLE, "Codex" if self.native_voice else f"{elapsed // 60:02}:{elapsed % 60:02}")
            else:
                pulse = "call" if self.auto_compact and self.mic_waiting() else self.view["kind"]
                iris(p, QPointF(x, y), r, pulse, look, now, left, left / self.view["seconds"])
            if self.view.get("mic_wave") and self.mic_waiting():
                x, y = self.view["mic_wave"]
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color(look["green"], new))
                # Five recent measured RMS levels, no invented waveform or raw microphone samples.
                for i, level in enumerate(self.mic_levels):
                    h = 3 + 18 * math.sqrt(level) if self.mic_activity else 3
                    p.drawRoundedRect(QRectF(x + i * 5.5, y - h / 2, 3, h), 1.5, 1.5)
            if self.view.get("focus_rect") and self.focus_state and new >= 0.5:
                r = QRectF(*self.view["focus_rect"])
                phase = self.focus_state["phase"].title()
                label = f"{phase} paused" if self.focus_state["paused"] else "Short break!" if self.focus_state["notice"] and phase == "Break" else phase
                secs = self.focus_state["seconds"]
                value = f"{secs // 60:02}:{secs % 60:02}"
                done = not self.focus_state["active"]
                p.setPen(color(look["green"] if done else look["blue"] if not self.focus_state["paused"] else look["soft"], new))
                if self.view.get("tile"):
                    p.setFont(LABEL)
                    p.drawText(r, CENTER, "Break finished | Dismiss" if done else f"{label}  {value}")
                else:
                    p.setFont(SMALL)
                    p.drawText(r.adjusted(0, 0, 0, -22), CENTER, "Break finished!" if done else label)
                    p.setFont(SMALL if done else font(18, True))
                    p.drawText(r.adjusted(0, 16, 0, -1), CENTER, "Click to dismiss" if done else value)
            if self.view["kind"] in QUESTION and new >= 1 and self.seen is None and self.isVisible():
                self.seen = self.clock()
                QTimer.singleShot(int(ARM_S * 1000) + 20, self.update)

        def face(self, p: QPainter, look: dict) -> None:
            """Glass, words and buttons."""
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.save()
            p.translate(self.shape.topLeft() - QPointF(self.pos()))
            frame = QRectF(0, 0, self.shape.width(), self.shape.height())
            material(p, frame, look, self.opaque, clear=CLEAR * max(0.0, 1 - (frame.width() - ORB) / 60) if self.view["kind"] in ("idle", "call") else 0)
            p.setClipPath(rounded(frame.adjusted(1, 1, -1, -1)))
            if self.t < 0.4:
                self.words(p, self.old, look, 1 - self.t / 0.4)
            self.words(p, self.view, look, min(1.0, max(0.0, (self.t - 0.25) / 0.5)))
            p.restore()

        def words(self, p: QPainter, v: dict, look: dict, alpha: float) -> None:
            if alpha <= 0:
                return
            p.setOpacity(alpha)
            for x, y, h, s, f, tone in v["texts"]:
                p.setFont(f)
                p.setPen(color(look[tone]))
                p.drawText(QRectF(x, y, MAX_W, h), MIDDLE, s)
            for event, label, r in v["buttons"]:
                p.setOpacity(alpha * (0.45 if event in v.get("disabled", ()) else 1))
                self.button(p, event, label, QRectF(*r), look, v is self.view)
            p.setOpacity(1)

        def wave(self, p: QPainter, look: dict, now: float, alpha: float) -> None:
            x, y = self.view["wave"]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color(look["blue"], alpha))
            for i, tall in enumerate((7, 13, 18, 11, 6)):
                h = tall if self.still else 4 + tall * (0.5 + 0.5 * math.sin(now * (5.2 + i * 0.7) + i * 1.9)) * (0.75 + 0.25 * math.sin(now * 1.7 + i))
                p.drawRoundedRect(QRectF(x + i * 5.5, y - h / 2, 3, h), 1.5, 1.5)

        def button(self, p: QPainter, event: str, label: str, r: QRectF, look: dict, live: bool) -> None:
            hot, down = live and self.hot == event, live and self.pressed == event and self.hot == event
            p.setPen(Qt.PenStyle.NoPen)
            if event == "hangup":
                p.setBrush(color(look["red"], 0.8 if down else 1.0))
                ink = color(look["on"] if look is LIGHT else (26, 19, 21))
            elif event == "yes" and live and self.armed():
                p.setBrush(color(look["amber"], 0.82 if down else 0.92 if hot else 1))
                ink = color(look["on"])
            else:
                late = event == "yes"  # not yet to be clicked
                p.setBrush(color(look["fill"] if late else look["press"] if down else look["hover"] if hot else look["fill"]))
                ink = color(look["soft"] if late else look["ink"])
            p.drawRoundedRect(r, 15, 15)
            if event == "stop":
                p.setBrush(ink)
                p.drawRoundedRect(QRectF(r.x() + 15, r.center().y() - 4.5, 9, 9), 2, 2)
                r = r.adjusted(16, 0, 0, 0)
            p.setPen(ink)
            p.setFont(LABEL)
            p.drawText(r, CENTER, label)

        # --- mouse ---
        def tell(self, event: str) -> None:
            if event == "focus_dismiss":
                if self.focus_state and not self.focus_state["active"]:
                    self.apply_focus(None)
                return
            if self.call_tile and (self.view["kind"] in ("idle", "muted", "call") or self.mic_waiting()):
                if event == "tap" and not self.tile_open:
                    self.auto_compact = False
                    self.manual_until = self.clock() + MIC_MANUAL_S
                    self.tile_open = True  # expanding is not permission to start listening
                    self.relayout_tile()
                    return
                if event == "hangup" and self.tile_open:
                    live = self.audio_enabled and self.call_started is not None
                    if self.native_voice and live:
                        self.send("hangup", self.view["id"])  # native stop is manual; never fake a closed terminal
                        return
                    self.tile_open, self.closing_call = False, live
                    self.auto_compact = False
                    self.relayout_tile()
                    if live:
                        self.send("hangup", self.view["id"])
                    return
            if event in self.view.get("disabled", ()) or (self.call_tile and (not self.audio_enabled or self.companion_only) and event in ("mute", "unmute", "hangup", "start", "tap")):
                return
            self.send(event, self.view["id"])
            if event in ("yes", "no", "cancel"):
                self.back()
            elif event == "stop":
                self.handle({"kind": "stopped", "text": "Stopping"})

        def relayout_tile(self) -> None:
            self.old, self.view = self.view, self.lay(self.message)
            self.pressed, self.hot, self.kept = "", "", (None, None)
            if self.mic_waiting():
                self.tick.start(100)
            elif self.tile_open and self.call_started is not None:
                self.tick.start(250)
            else:
                self.tick.stop()
            self.go()

        def mousePressEvent(self, e):
            if e.button() == Qt.MouseButton.LeftButton:
                if self.mic_waiting():
                    self.manual_until = self.clock() + MIC_MANUAL_S
                b = self.button_at(e.position())
                self.pressed = b if b not in self.view.get("disabled", ()) and (b != "yes" or self.armed()) else ""
                self.grip = None if b else (e.globalPosition(), QPointF(self.orb), False)
                self.update()

        def mouseMoveEvent(self, e):
            if self.grip:
                at, orb, moving = self.grip
                d = e.globalPosition() - at
                if moving or d.manhattanLength() > 5:
                    self.grip = (at, orb, True)
                    self.shift(orb + d - self.orb)
                return
            hot = self.button_at(e.position())
            if hot != self.hot:
                self.hot = hot
                self.update()

        def safe_drag_delta(self, d: QPointF) -> QPointF:
            try:
                x, y = self.kitten_drag_constraint(float(d.x()), float(d.y()))
                return QPointF(x, y) if math.isfinite(x) and math.isfinite(y) else QPointF()
            except Exception:
                return QPointF()  # a failed obstacle check must not move the tile through her

        def shift(self, d: QPointF) -> None:
            """Follow the pointer. While owner-dragging, the optional kitten is an obstacle."""
            if self.grip and callable(self.kitten_drag_constraint):
                d = self.safe_drag_delta(self.keep(self.orb + d) - self.orb)
            old, self.orb = self.orb.toPoint(), self.orb + d
            for r in {id(r): r for r in (self.start, self.goal, self.shape)}.values():
                r.translate(d)
            for win in (self.shadow, self):
                win.move(win.pos() + self.orb.toPoint() - old)
            self.repaint_all()

        def mouseReleaseEvent(self, e):
            if e.button() != Qt.MouseButton.LeftButton:
                return
            b, self.pressed = self.pressed, ""
            grip, self.grip = self.grip, None
            if grip and grip[2]:
                if self.mic_waiting():
                    self.manual_until = self.clock() + MIC_MANUAL_S
                self.orb = self.keep(self.orb)
                self.save()
                self.old = self.view
                if callable(self.kitten_drag_constraint):
                    # Side-switching on release can move an otherwise valid tile across the cat.
                    d = self.target().topLeft() - self.shape.topLeft()
                    if (self.safe_drag_delta(d) - d).manhattanLength() > 0.01:
                        self.anim.stop()
                        self.start = self.goal = self.shape
                        self.step(1.0)
                        self.update()
                        return
                self.go()
            elif grip and not self.view.get("tile"):
                self.tell("tap")
            elif b and self.button_at(e.position()) == b and (b != "yes" or self.armed()):
                self.tell(b)
            self.update()

        def leaveEvent(self, _):
            self.hot = ""
            self.update()

        def contextMenuEvent(self, e):
            if self.menu:
                self.menu.end()
                self.menu.deleteLater()
            self.menu = Menu(self, self.tell, self.look(), self.opaque, self.task is not None or self.view["kind"] == "thinking", self.base["kind"] == "call" or self.companion_only, "", e.globalPos(), None if self.base["kind"] == "call" else self.only)
            self.menu.open()

        def save(self) -> None:
            try:
                self.place.parent.mkdir(exist_ok=True)
                self.place.write_text(json.dumps({"x": round(self.orb.x()), "y": round(self.orb.y())}), "utf8")
            except OSError:
                pass  # it only forgets its place

        def appear(self) -> None:
            self.shadow.show()
            self.show()
            self.on_top()

    return SimpleNamespace(Body=Body, Menu=Menu, iris=iris, material=material)


def main() -> int:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    class Wire(QObject):
        got, over = Signal(object), Signal()

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    def send(event: str, id: int) -> None:
        try:
            print(json.dumps({"event": event, "id": id}), flush=True)
        except OSError:
            app.quit()  # nobody listens any more
    body, wire = ui().Body(send, call_tile=True, audio_enabled=os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1"), Wire()
    wire.got.connect(body.handle)
    wire.over.connect(app.quit)

    def read() -> None:
        for line in sys.stdin:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if isinstance(m, dict):
                wire.got.emit(m)
        wire.over.emit()
    body.appear()
    try:
        from kitten.pet import attach
        kitten = attach(app, body)  # visual only; legacy bubble remains in control
        if kitten is not None:
            wire.got.connect(kitten.handle)
            original_report = kitten.report
            ready = [False]
            def report(reason):
                original_report(reason)
                now = kitten.initialized and not kitten.closed
                if now != ready[0]:
                    ready[0] = now
                    send("kitten_ready" if now else "kitten_unavailable", 0)
            kitten.report = report
            report("attached")
    except Exception:
        kitten = None  # optional renderer must never block the original UI
    threading.Thread(target=read, daemon=True).start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
