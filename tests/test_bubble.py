"""The bubble: messages between the agent and its window, which clicks count, and that no text breaks it. Runs without a visible window."""
import json
import math
import os
import subprocess
import sys
import time

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # also for the child process
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402

import bubble as B  # noqa: E402


class FakeChild:
    def __init__(self, dead=False):
        self.dead, self.lines, self.stdin, self.stdout = dead, [], self, iter(())

    def poll(self): return 1 if self.dead else None
    def wait(self, t): return 0
    def write(self, line): self.lines.append(json.loads(line))
    def flush(self): pass
    def close(self): pass


@pytest.fixture
def parent(monkeypatch):
    child, got = FakeChild(), []
    monkeypatch.setattr(B.subprocess, "Popen", lambda *a, **k: child)
    b = B.Bubble(got.append)
    b.child, b.got = child, got
    yield b
    b.close()


def sent(b, n):
    end = time.monotonic() + 2
    while len(b.child.lines) < n and time.monotonic() < end:
        time.sleep(0.005)
    return b.child.lines


def test_messages_are_one_json_line_each_and_questions_get_rising_ids(parent):
    parent.show("working", "Opening the page", step=4)
    parent.show("ask", "Send it?", seconds=15, reason="It leaves the PC")
    parent.show("phrase", "Pay?", phrase="copper lantern", seconds=20)
    parent.show("nonsense", "x")
    parent.show("idle")
    a, b, c, d = sent(parent, 4)
    assert a == {"kind": "working", "text": "Opening the page", "step": 4}
    assert (b["kind"], b["id"], b["seconds"], b["reason"]) == ("ask", 1, 15.0, "It leaves the PC")
    assert (c["kind"], c["id"], c["phrase"]) == ("phrase", 2, "copper lantern")
    assert d == {"kind": "idle", "text": ""}


def test_only_the_open_question_is_answered_and_only_once(parent):
    parent.show("ask", "First?", seconds=9)
    parent.show("ask", "Second?", seconds=9)
    parent._event({"event": "yes", "id": 1})
    assert parent.got == []
    parent._event({"event": "yes", "id": 2})
    parent._event({"event": "yes", "id": 2})
    parent._event({"event": "no", "id": 2})
    assert parent.got == ["yes"]


def test_an_answer_after_the_end_is_dropped(parent):
    parent.show("ask", "Send?", seconds=9)
    parent.show("working", "Going on")
    parent._event({"event": "yes", "id": 1})
    parent.show("ask", "Send?", seconds=0.01)
    time.sleep(0.03)
    parent._event({"event": "yes", "id": 2})
    parent._event({"event": "yes"})
    assert parent.got == []


def test_a_phrase_can_be_cancelled_but_never_confirmed(parent):
    parent.show("phrase", "Pay?", phrase="copper lantern", seconds=9)
    for event in ("yes", "no", "ok"):
        parent._event({"event": event, "id": 1})
    assert parent.got == []
    parent._event({"event": "cancel", "id": 1})
    assert parent.got == ["cancel"]


def test_stop_quit_and_mute_always_arrive(parent):
    for event in ("stop", "quit", "mute", "unmute"):
        parent._event({"event": event, "id": 99})
    assert parent.got == ["stop", "quit", "mute", "unmute"]


def test_nothing_arrives_after_close(parent):
    parent.close()
    parent._event({"event": "stop"})
    assert parent.got == []


@pytest.mark.parametrize("seconds", [None, "soon", -1, float("nan"), float("inf")])
def test_strange_values_do_not_raise(parent, seconds):
    parent.show("ask", None, seconds=seconds, reason=object())
    assert sent(parent, 1)[0]["seconds"] == 15.0


def test_a_missing_or_dead_child_is_harmless(monkeypatch):
    def fail(*a, **k): raise OSError("no")
    monkeypatch.setattr(B.subprocess, "Popen", fail)
    b = B.Bubble()
    b.show("ask", "x")
    assert not b.alive()
    b.close()
    monkeypatch.setattr(B.subprocess, "Popen", lambda *a, **k: FakeChild(dead=True))
    b = B.Bubble()
    b.show("say", "x")
    assert not b.alive()
    b.close()


def test_the_real_process_starts_survives_garbage_and_can_be_killed():
    b = B.Bubble()
    try:
        b._out.put("not json\n")
        b._out.put('["a list"]\n')
        b._out.put('{"kind": 5}\n')
        for kind in B.KINDS:
            b.show(kind, "x \ud83d 🎉", seconds="?", step=[1])
        time.sleep(2)
        assert b.alive()
        b.p.kill()
        b.p.wait(5)
        t = time.monotonic()
        b.show("ask", "Still there?")
        assert time.monotonic() - t < 0.05 and not b.alive()
    finally:
        b.close()


def test_the_child_ends_with_its_parent():
    p = subprocess.Popen([sys.executable, str(B.ROOT / "bubble.py")], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, cwd=B.ROOT, creationflags=0x08000000)
    p.stdin.close()
    assert p.wait(15) == 0


# ---- the window ----

@pytest.fixture(scope="session")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def body(app, tmp_path):
    now, got = [100.0], []
    b = B.ui().Body(lambda e, i: got.append((e, i)), place=tmp_path / "place.json", light=False, still=True, clock=lambda: now[0])
    b.now, b.got = now, got
    b.appear()
    yield b
    b.tick.stop()
    b.calm.stop()
    b.shadow.close()


def mouse(b, kind, at, button=Qt.MouseButton.LeftButton):
    held = button if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    QtWidgets.QApplication.sendEvent(b, QMouseEvent(kind, at, at + QPointF(b.pos()), button, held, Qt.KeyboardModifier.NoModifier))


def click(b, event=None):
    at = b.shape.topLeft() - QPointF(b.pos()) + QPointF(22, 22)
    if event:
        x, y, w, h = next(r for e, _, r in b.view["buttons"] if e == event)
        at = b.shape.topLeft() - QPointF(b.pos()) + QPointF(x + w / 2, y + h / 2)
    mouse(b, QEvent.Type.MouseButtonPress, at)
    mouse(b, QEvent.Type.MouseButtonRelease, at)


def names(b): return [e for e, *_ in b.view["buttons"]]
def words(b): return [t[3] for t in b.view["texts"]]


def test_yes_counts_only_after_600_ms(body):
    body.handle({"kind": "ask", "text": "Send?", "id": 7, "seconds": 15})
    click(body, "yes")
    body.grab()  # now it has been painted
    body.now[0] += 0.55
    click(body, "yes")
    assert body.got == []
    body.now[0] += 0.1
    click(body, "yes")
    assert body.got == [("yes", 7)]


def test_a_press_before_600_ms_does_not_count_when_released_later(body):
    body.handle({"kind": "ask", "text": "Send?", "id": 7, "seconds": 15})
    body.grab()
    x, y, w, h = next(r for e, _, r in body.view["buttons"] if e == "yes")
    at = body.shape.topLeft() - QPointF(body.pos()) + QPointF(x + 9, y + 9)
    mouse(body, QEvent.Type.MouseButtonPress, at)
    body.now[0] += 2
    mouse(body, QEvent.Type.MouseButtonRelease, at)
    assert body.got == []


def test_a_second_question_starts_the_600_ms_again(body):
    for i in (1, 2):
        body.handle({"kind": "ask", "text": "Send?", "id": i, "seconds": 15})
        body.grab()
        if i == 1:
            body.now[0] += 5
    click(body, "yes")
    assert body.got == []


def test_yes_is_dead_when_the_time_is_over(body):
    body.handle({"kind": "ask", "text": "Send?", "id": 7, "seconds": 5})
    body.grab()
    body.now[0] += 5.1
    click(body, "yes")
    assert body.got == []


def test_no_counts_at_once(body):
    body.handle({"kind": "ask", "text": "Send?", "id": 7, "seconds": 15})
    click(body, "no")
    assert body.got == [("no", 7)]


def test_a_phrase_has_only_cancel(body):
    body.handle({"kind": "phrase", "text": "Pay?", "phrase": "copper lantern", "id": 3, "seconds": 20})
    assert names(body) == ["cancel"] and "copper lantern" in " ".join(words(body))  # the test platform has no fonts and may break the line
    click(body, "cancel")
    assert body.got == [("cancel", 3)]


def test_stop_while_working_and_the_step(body):
    body.handle({"kind": "working", "text": "Opening the page", "step": 4})
    assert words(body) == ["Opening the page", "Step 4"]
    click(body, "stop")
    assert body.got == [("stop", 0)] and body.view["kind"] == "stopped"


def test_after_a_question_the_running_task_comes_back(body):
    body.handle({"kind": "working", "text": "Opening the page"})
    body.handle({"kind": "ask", "text": "Send?", "id": 1, "seconds": 9})
    click(body, "no")
    assert body.view["kind"] == "working"


def test_muted_sleeps_without_timers_and_a_click_is_reported(body):
    body.handle({"kind": "muted", "text": "Muted until 15:20"})
    assert body.view["size"] == (B.ORB, B.ORB) and not body.tick.isActive() and not body.calm.isActive()
    click(body)
    assert body.got == [("tap", 0)]
    body.handle({"kind": "idle"})
    click(body)
    assert body.got == [("tap", 0)] * 2


def test_questions_while_muted_are_answered_by_click_only(body):
    body.handle({"kind": "muted", "text": ""})
    body.handle({"kind": "ask", "text": "Send?", "id": 1, "seconds": 9, "voice": False})
    assert "Click yes or no" in words(body) and names(body) == ["yes", "no"]
    body.handle({"kind": "phrase", "text": "Pay?", "phrase": "copper lantern", "id": 2, "seconds": 9, "voice": False})
    assert "Wake me up to confirm by voice" in words(body) and "copper lantern" not in words(body) and names(body) == ["cancel"]
    click(body, "cancel")
    assert body.view["kind"] == "muted"
    body.handle({"kind": "ask", "text": "Send?", "id": 3, "seconds": 9, "voice": False})
    body.handle({"kind": "muted"})
    assert body.view["kind"] == "muted"


@pytest.mark.parametrize("on_call", [False, True])
def test_the_menu_offers_a_call_only_when_none_runs(body, on_call):
    menu = B.ui().Menu(body, body.got.append, B.DARK, False, True, on_call)
    assert [e for e, *_ in menu.rows] == ["start", "dashboard", "show", "stop", "quit"] and menu.rows[0][2] is not on_call
    menu.grab()


def test_a_call_is_the_state_at_rest_until_it_ends(body):
    body.handle({"kind": "call"})
    assert body.view["size"] == (B.ORB, B.ORB)
    body.handle({"kind": "say", "text": "Hello"})
    body.back()
    assert body.view["kind"] == "call"
    body.handle({"kind": "idle"})
    body.handle({"kind": "say", "text": "Hello"})
    body.back()
    assert body.view["kind"] == "idle"


def test_a_need_stays_until_it_is_solved(body):
    body.handle({"kind": "need", "text": "I need your answer"})
    assert not body.calm.isActive() and "I need your answer" in words(body)
    click(body)
    assert body.got == [("tap", 0)] and body.view["kind"] == "need"
    body.handle({"kind": "call"})
    assert body.view["kind"] == "call"


def test_a_drag_moves_remembers_and_sends_nothing(body, app):
    body.handle({"kind": "muted"})
    before, at = QPointF(body.orb), body.shape.center() - QPointF(body.pos())
    mouse(body, QEvent.Type.MouseButtonPress, at)
    mouse(body, QEvent.Type.MouseMove, at + QPointF(-60, -40))
    mouse(body, QEvent.Type.MouseButtonRelease, at)
    assert body.got == [] and body.orb == before + QPointF(-60, -40)
    assert body.load() == body.orb


@pytest.mark.parametrize("saved", ["", "[]", '{"x": 1}', '{"x": "a", "y": 2}', '{"x": 99999, "y": -99999}'])
def test_a_broken_or_far_away_place_still_ends_on_the_screen(body, saved):
    body.place.write_text(saved)
    assert body.area(body.load()).contains(body.load().toPoint())


@pytest.mark.parametrize("text", ["", " \n\t ", "word " * 400, "x" * 3000, "🎉👩‍👩‍👧" * 300, "\ud83d broken \0", "مرحبا " * 80])
@pytest.mark.parametrize("kind", B.KINDS)
def test_no_text_breaks_a_state(body, kind, text):
    body.handle({"kind": kind, "text": text, "reason": text, "phrase": text, "step": 12345678901, "id": 1, "seconds": 5})
    w, h = body.view["size"]
    assert w <= 460 and h <= B.MAX_H and not body.grab().isNull()
    tones = [t[5] for t in body.view["texts"] if t[2] == 20]
    assert len(tones) <= {"ask": 15, "phrase": 8}.get(kind, 3)


def test_nothing_runs_while_idle(body):
    body.force_still = False
    body.handle({"kind": "thinking"})
    assert body.tick.isActive()
    body.handle({"kind": "idle"})
    assert not body.tick.isActive() and not body.calm.isActive()


# --- review 2026-12-24: nobody may agree to something that is not shown in full -------------------
def layout(**m):
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    b = B.ui().Body(lambda *a: None)
    v = b.lay({"kind": "ask", "id": 1, "seconds": 9, **m})
    b.close()
    return [event for event, *_ in v["buttons"]], " ".join(t[3] for t in v["texts"]), v["size"]


def test_a_long_command_is_shown_to_its_end():
    text = "Run the command: Get-ChildItem C:\\Users\\me\\Documents -Recurse " + "and copy one more folder " * 8 + "; Remove-Item old"
    events, shown, size = layout(text=text)
    assert events == ["yes", "no"] and "Remove-Item old" in shown and size[1] <= B.MAX_H


@pytest.mark.parametrize("m", [{"text": "x " * 299 + "x" * 300}, {"text": "short", "cut": True}, {"text": "short", "reason": "word " * 200}])
def test_no_yes_button_when_something_is_cut(m):
    events, shown, size = layout(**m)
    assert events == ["no"] and "Too long to show" in shown and size[1] <= B.MAX_H


def test_text_over_the_limit_is_marked(parent):
    parent.show("ask", "x" * 900, seconds=5)
    parent.show("ask", "short", seconds=5)
    a, b = sent(parent, 2)
    assert a["cut"] and not b["cut"]


def test_direction_signs_are_removed(): assert B.clean("invoice\u202efdp.exe") == "invoicefdp.exe"



def test_mark3_call_tile_preview_and_controls(app, tmp_path, parent):
    now, got = [100.0], []
    b = B.ui().Body(lambda e, i: got.append((e, i)), place=tmp_path / "tile.json", still=True,
                    clock=lambda: now[0], call_tile=True, audio_enabled=False)
    b.appear()  # QT_QPA_PLATFORM=offscreen only
    try:
        m = {"kind": "muted", "text": "Preview", "call_active": True, "mic_on": True}
        b.handle(m)
        assert b.view["size"] == (B.ORB, B.ORB) and b.call_started is None
        click(b)
        assert b.view["size"] == (178.0, 102.0) and got == []
        assert "Mic off · Preview" in words(b) and not b.tick.isActive()
        view = b.view
        b.handle(m.copy()); b.handle(m.copy())
        assert b.view is view  # identical preview update did not rebuild layout
        click(b, "start")
        assert got == []  # preview never asks backend to start audio
        click(b, "dashboard")
        assert got == [("dashboard", 0)]
        click(b, "hangup")
        assert b.view["size"] == (B.ORB, B.ORB) and got == [("dashboard", 0)]
        b.handle(m.copy())
        assert b.view["size"] == (B.ORB, B.ORB)
        click(b)
        assert b.view["size"] == (178.0, 102.0)
        b.audio_enabled = True  # simulated UI state only; no audio backend
        b.handle({"kind": "call", "call_active": True, "mic_on": True, "mute_supported": True})
        assert b.call_started == now[0] and b.tick.isActive()
        click(b, "mute")
        now[0] += 5
        b.handle({"kind": "call", "call_active": True, "mic_on": False, "mute_supported": True})
        assert b.call_started == 100.0 and "Mic off · In call" in words(b)
        click(b, "unmute")
        assert b.grab() is not None
        click(b, "hangup")
        assert got[-3:] == [("mute", 0), ("unmute", 0), ("hangup", 0)]
        parent._event({"event": "hangup"})
        assert parent.got == ["hangup"]
        assert b.view["size"] == (B.ORB, B.ORB)
        b.handle({"kind": "call", "call_active": True, "mic_on": True, "mute_supported": False})
        assert b.view["size"] == (B.ORB, B.ORB)  # late active state does not reopen
        b.handle({"kind": "muted", "call_active": False, "mic_on": False})
        b.handle({"kind": "call", "call_active": True, "mic_on": True, "mute_supported": False})
        assert b.view["size"] == (178.0, 102.0)
        click(b, "mute")
        assert got[-1] == ("hangup", 0)  # unsupported native mute not sent
        b.handle({"kind": "ask", "id": 71, "text": "Send?", "seconds": 3})
        assert names(b) == ["yes", "no"]
        click(b, "yes")
        assert got[-1] == ("hangup", 0)  # original arm delay protected
        click(b, "no")
        assert got[-1] == ("no", 71)
        b.handle({"kind": "muted", "call_active": False, "mic_on": False})
        assert b.call_started is None and not b.tick.isActive()
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()



def test_mark3_drag_constraint(app, tmp_path):
    b = B.ui().Body(lambda *a: None, place=tmp_path / "tile-drag.json", still=True,
                    call_tile=True, audio_enabled=False)
    b.appear()  # QT_QPA_PLATFORM=offscreen only
    try:
        b.handle({"kind": "muted", "text": "Preview"})
        click(b)  # circle -> tile
        before, seen = QPointF(b.orb), []
        def stop_right(dx, dy):
            seen.append((dx, dy))
            return min(dx, 0), dy
        b.kitten_drag_constraint = stop_right
        b.shift(QPointF(1, 0))
        assert not seen and b.orb == before + QPointF(1, 0)  # non-owner motion unchanged
        before = QPointF(b.orb)
        at = b.shape.topLeft() - QPointF(b.pos()) + QPointF(25, 30)
        mouse(b, QEvent.Type.MouseButtonPress, at)
        mouse(b, QEvent.Type.MouseMove, at + QPointF(200, 0))
        assert seen and b.orb == before  # large pointer step blocked at obstacle
        left = b.area(before).center().x() - before.x() - 70
        mouse(b, QEvent.Type.MouseMove, at + QPointF(left, 0))
        assert b.orb.x() < before.x()  # retreat remains possible
        at_release = QRectF(b.shape)
        mouse(b, QEvent.Type.MouseButtonRelease, at + QPointF(left, 0))
        assert b.shape == at_release  # the release-side flip cannot tunnel across obstacle
        assert not b.grip
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()



def test_kitten_visual_ipc_does_not_change_open_approval(parent):
    parent.show("ask", "Send?", seconds=10)
    q = parent._open
    assert not parent.kitten_action("stroll")
    parent._event({"event": "kitten_ready", "id": 0})
    assert parent.kitten_available()
    assert not parent.kitten_action("wake")
    assert not parent.kitten_action("mute")
    for name in ("recall", "stroll", "idle", "close"):
        assert parent.kitten_action(name)
    assert parent._open == q
    assert not parent.kitten_available()
    lines = sent(parent, 5)
    assert lines[1:] == [{"kitten_action": n} for n in ("recall", "stroll", "idle", "close")]
    parent._event({"event": "yes", "id": q[0]})
    assert parent.got == ["yes"]
    parent.child.dead = True
    assert not parent.kitten_action("recall")



def test_mark3_tight_surface_fits_visible_shape(app, tmp_path):
    b = B.ui().Body(lambda *a: None, place=tmp_path / "tile-fit.json", still=True,
                    call_tile=True, audio_enabled=False)
    b.appear()  # QT_QPA_PLATFORM=offscreen only
    def check_frame():
        rect = b.geometry()
        assert rect.contains(b.shape.toAlignedRect())
        assert rect.width() <= math.ceil(b.shape.width()) + 6
        assert rect.height() <= math.ceil(b.shape.height()) + 6
        assert not b.grab().isNull()
    try:
        b.handle({"kind": "muted", "text": "Preview"})
        check_frame()
        click(b)
        assert b.view["size"] == (178.0, 102.0)
        check_frame()
        for name, _, (x, y, w, h) in b.view["buttons"]:
            center = b.shape.topLeft() - QPointF(b.pos()) + QPointF(x + w/2, y + h/2)
            assert b.rect().contains(center.toPoint()) and b.button_at(center) == name
        click(b, "hangup")
        check_frame()
        b.handle({"kind": "ask", "id": 26, "text": "Approve this local test?", "seconds": 10})
        check_frame()
        assert names(b) == ["yes", "no"]
        # Mid-morph bounds reserve both shapes and do not clip the overshoot.
        b.force_still = False
        click(b, "no")
        b.anim.pause()
        b.step(0.6)
        assert b.geometry().contains(b.shape.toAlignedRect())
        b.anim.stop(); b.step(1.0); check_frame()
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()

def focus_state(phase="focus", seconds=1500, paused=False, notice=""):
    return {"phase": phase, "seconds": seconds, "paused": paused, "active": phase in ("focus", "break"), "notice": notice}


def test_focus_display_ipc_only_authoritative_state(parent):
    parent.show("ask", "Send?", seconds=10)
    approval = parent._open
    assert parent.update_focus({**focus_state(), "task": "private text"})
    assert parent.update_focus(focus_state())  # duplicate second not published
    assert not parent.update_focus(focus_state(seconds=-1))
    assert not parent.update_focus({**focus_state(), "paused": 1})
    assert not parent.update_focus(focus_state("break", 1, notice="Private task text"))
    assert parent.update_focus(focus_state(seconds=1499, paused=True))
    notice = "Break finished. Start again when you're ready."
    assert parent.update_focus(focus_state("finished", 0, notice=notice))
    assert parent._open == approval
    assert sent(parent, 4)[1:] == [
        {"focus": focus_state()}, {"focus": focus_state(seconds=1499, paused=True)},
        {"focus": focus_state("finished", 0, notice=notice)}]
    assert len(parent.child.lines) == 4


def test_focus_countdown_visible_without_new_clock_or_hit_target(app, tmp_path):
    # The Windows offscreen QPA has no installed font catalogue unless registered.
    # Load the existing UI font just for this raster test, not the live application.
    from PySide6.QtGui import QFontDatabase
    font = os.path.join(os.environ["WINDIR"], "Fonts", "segoeui.ttf")
    font_id = QFontDatabase.addApplicationFont(font)
    assert font_id >= 0
    sent_events = []
    b = B.ui().Body(lambda *a: sent_events.append(a), place=tmp_path / "focus.json",
                    still=True, call_tile=True, audio_enabled=False)
    b.appear()
    try:
        # Test both sides and vertical edges using the real available screen.
        a = b.area(b.orb)
        for corner in (a.topLeft(), a.bottomRight()):
            b.orb = b.keep(QPointF(corner))
            b.go()
            b.handle({"focus": focus_state()})
            assert b.view["size"] == (156.0, 44)
            assert a.contains(b.shape.toAlignedRect())
            assert b.view.get("focus_rect") and b.geometry().contains(b.shape.toAlignedRect())
            before = b.grab().toImage()
            old_view, old_shape = b.view, QRectF(b.shape)
            b.handle({"focus": focus_state(seconds=1499)})
            assert b.view is old_view and b.shape == old_shape and not b.anim.state().value
            assert b.grab().toImage() != before
            b.handle({"focus": focus_state(seconds=1499, paused=True)})
            assert b.view is old_view and b.focus_state["paused"] and not b.tick.isActive()
            click(b)
            assert b.view["size"] == (178.0, 124.0)
            assert a.contains(b.shape.toAlignedRect())
            assert b.view["focus_rect"] == (11, 99, 156, 20)
            for name, _, (x, y, w, h) in b.view["buttons"]:
                center = b.shape.topLeft() - QPointF(b.pos()) + QPointF(x + w/2, y + h/2)
                assert b.button_at(center) == name and b.rect().contains(center.toPoint())
            click(b, "hangup")
            assert b.view["size"] == (156.0, 44)
            assert not sent_events and not b.mic_on
            b.handle({"kind": "ask", "id": 29, "text": "Test?", "seconds": 10})
            old_view, old_end = b.view, b.end
            b.handle({"focus": focus_state("break", 299)})
            assert b.view is old_view and b.end == old_end and names(b) == ["yes", "no"]
            click(b, "no")
            assert b.view["focus_rect"] and b.focus_state["phase"] == "break"
            sent_events.clear()
            b.handle({"focus": focus_state("finished", 0)})
            assert b.view["size"] == (B.ORB, B.ORB)
            assert not b.view.get("focus_rect") and not b.tick.isActive()
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()


def test_companion_only_tile_expands_but_cannot_start_call(app, tmp_path):
    sent_events = []
    b = B.ui().Body(lambda *a: sent_events.append(a), place=tmp_path / "companion.json",
                    still=True, call_tile=True, audio_enabled=True)
    b.appear()
    try:
        b.handle({"kind": "muted", "companion_only": True, "call_active": False, "mic_on": False})
        click(b)
        assert "Companion | Mic off" in words(b) and "start" in b.view["disabled"]
        click(b, "start")
        b.tell("start")  # context-menu path also denied
        b.tell("unmute")
        click(b, "hangup")
        assert not sent_events and not b.tile_open and not b.mic_on
        b.handle({"kind": "muted", "companion_only": False})
        click(b)
        click(b, "start")
        assert sent_events == [("start", 0)]
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()

def test_focus_expiry_notice_visible_dismissible_and_cannot_replay(app, tmp_path):
    from PySide6.QtGui import QFontDatabase
    font = os.path.join(os.environ["WINDIR"], "Fonts", "segoeui.ttf")
    assert QFontDatabase.addApplicationFont(font) >= 0
    events = []
    b = B.ui().Body(lambda *a: events.append(a), place=tmp_path / "notice.json",
                    still=True, call_tile=True, audio_enabled=False)
    b.appear()
    try:
        # Break transition has a visible cue and remains the same authoritative countdown.
        b.handle({"focus": focus_state("break", 60)})
        prior = b.grab().toImage().copy()
        b.handle({"focus": focus_state("break", 60, notice="Time for a short break.")})
        assert b.grab().toImage() != prior and b.accessibleDescription() == "Time for a short break."
        notice = "Break finished. Start again when you're ready."
        done = {"focus": focus_state("finished", 0, notice=notice)}
        b.handle(done)
        assert b.view["size"] == (156.0, 44) and b.focus_state["notice"] == notice
        assert b.accessibleDescription() == notice and not b.tick.isActive()
        click(b)  # call tile opens, the completion hint remains local
        assert b.view["size"] == (178.0, 124.0)
        assert names(b) == ["start", "hangup", "dashboard"]
        x, y, w, h = b.view["focus_rect"]
        at = b.shape.topLeft() - QPointF(b.pos()) + QPointF(x + w/2, y + h/2)
        assert b.button_at(at) == "focus_dismiss"
        mouse(b, QEvent.Type.MouseButtonPress, at)
        mouse(b, QEvent.Type.MouseButtonRelease, at)
        assert b.focus_state is None and b.view["size"] == (178.0, 102.0)
        assert not events and not b.mic_on
        b.handle(done)  # persistent backend reminder must not reopen dismissed visual cue
        assert b.focus_state is None
        b.handle({"focus": focus_state("ready", 0)})
        b.handle({"focus": focus_state("focus", 60)})
        b.handle(done)
        b.handle({"kind": "ask", "id": 31, "text": "Test?", "seconds": 10})
        assert len(b.view["buttons"]) == 2 and not b.view.get("focus_rect")
        old_end = b.end
        b.handle(done)
        assert b.end == old_end
        click(b, "no")
        assert b.focus_state["notice"] == notice and b.view.get("focus_rect")
        b.handle({"focus": focus_state("finished", 0)})  # dashboard dismissal also clears
        assert b.focus_state is None and not b.view.get("focus_rect")
        assert events == [("no", 31)]
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()

def test_mic_visual_ipc_is_levels_only_and_approval_untouched(parent):
    parent.show("ask", "Send?", seconds=10)
    approval = parent._open
    assert parent.update_mic_activity(None)  # idle does not generate repeated IPC
    assert not parent.update_mic_activity(True, float("nan"))
    assert not parent.update_mic_activity(1, .2)
    assert parent.update_mic_activity(False, .01)
    assert parent.update_mic_activity(True, .25)
    assert parent.update_mic_activity(None)
    assert parent.update_mic_activity(None)
    assert sent(parent, 4)[1:] == [
        {"mic_activity": {"speech": False, "level": .01}},
        {"mic_activity": {"speech": True, "level": .25}},
        {"mic_activity": None}]
    assert len(parent.child.lines) == 4 and parent._open == approval


def test_reactive_live_call_tile_waits_expands_and_keeps_permissions(app, tmp_path):
    from PySide6.QtGui import QFontDatabase
    QFontDatabase.addApplicationFont(os.path.join(os.environ["WINDIR"], "Fonts", "segoeui.ttf"))
    now, events = [100.0], []
    b = B.ui().Body(lambda *a: events.append(a), place=tmp_path / "mic-tile.json",
                    clock=lambda:now[0], still=True, call_tile=True, audio_enabled=True)
    b.appear()
    def activity(speech, level=.02):
        b.handle({"mic_activity": {"speech": speech, "level": level}})
        b.beat()
    def advance(t):
        now[0] += t
        b.beat()
    def state(kind="idle", **extra):
        b.handle({"kind": kind, "call_active": True, "mic_on": True, "mute_supported": True, **extra})
    try:
        # A mic-on call initially shows its controls; sustained quiet compacts to the green orb.
        state()
        activity(False)
        assert b.view["size"] == (178.0, 102.0) and b.view.get("mic_wave")
        assert B.MIC_QUIET_S == 150
        advance(149)
        assert b.tile_open and b.mic_on
        advance(1)
        assert not b.tile_open and b.auto_compact and b.mic_on
        assert b.view["size"] == (B.ORB, B.ORB)
        image = b.grab().toImage().copy()
        # A brief noise spike must not reopen.
        activity(True, .8)
        advance(.1)
        activity(False)
        assert not b.tile_open
        activity(True, .15)
        advance(.2)
        assert b.tile_open and b.view.get("mic_wave")
        low = b.grab().toImage().copy()
        activity(True, .8)
        assert b.grab().toImage() != low and b.mic_levels[-1] == .8
        activity(False, .01)
        advance(B.MIC_QUIET_S + .1)
        assert b.grab().toImage() == image
        # The existing collision veto still governs drags of the compact live orb.
        b.kitten_drag_constraint = lambda dx, dy: (min(dx, 0), dy)
        origin = QPointF(b.orb)
        at = b.shape.topLeft() - QPointF(b.pos()) + QPointF(22, 22)
        mouse(b, QEvent.Type.MouseButtonPress, at)
        mouse(b, QEvent.Type.MouseMove, at + QPointF(100, 0))
        assert b.orb == origin
        mouse(b, QEvent.Type.MouseButtonRelease, at + QPointF(100, 0))
        b.kitten_drag_constraint = None
        # Manual expand stays long enough to reach mute/hang-up, no voice command sent.
        click(b)
        assert b.tile_open and names(b) == ["mute", "hangup", "dashboard"] and not events
        assert B.MIC_MANUAL_S == 150
        advance(149)
        assert b.tile_open
        advance(1)
        assert not b.tile_open
        b.handle({"focus": focus_state()})
        assert b.view.get("focus_rect") and b.view["size"] == (156.0, 44)
        state("listening")
        assert b.view["size"] == (156.0, 44)
        # Real approval overrides compact orb, with its normal armed yes/no and no relayout by VAD/focus.
        state("ask", id=55, text="Send?", seconds=15)
        prior, end = b.view, b.end
        activity(True, .5)
        advance(.3)
        b.handle({"focus": focus_state(seconds=1499)})
        assert b.view is prior and b.end == end and names(b) == ["yes", "no"]
        click(b, "no")
        assert events == [("no", 55)]
        state("idle")
        activity(False)
        advance(B.MIC_QUIET_S + .1)
        assert b.auto_compact
        b.handle({"mic_activity": None})  # stale stream restores explicit controls rather than claiming listening
        assert b.tile_open and not b.auto_compact and not b.view.get("mic_wave")
        advance(200)
        assert b.tile_open  # missing measurement is not proof of silence
        activity(False)
        advance(149)
        assert b.tile_open
        advance(1)
        assert not b.tile_open and b.mic_on
        activity(True, .5)
        advance(.19)
        assert b.tile_open and b.mic_on  # speech retains the original prompt expansion debounce
        state("listening")
        click(b, "hangup")
        assert events[-1] == ("hangup", 0) and not b.tile_open
        b.handle({"kind": "muted", "call_active": False, "mic_on": False})
        assert b.call_started is None and not b.mic_on and b.mic_activity is None
        assert b.view["size"] == (156.0, 44)  # still-active Study cue remains
    finally:
        b.tick.stop(); b.calm.stop(); b.shadow.close()
