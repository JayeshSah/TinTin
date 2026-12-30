"""No audio or CLI. Exercise the real call tile, integration gates and handoff."""

import io
import re
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import native_codex_voice as native
import native_f8_worker as worker
import settings


@pytest.fixture
def call(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    (folder / ".git").mkdir(parents=True)
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    settings.change(harness="codex_voice", codex_folder=str(folder))
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1")
    monkeypatch.setattr(native.listener, "calls", lambda: [])
    monkeypatch.setattr(native.private, "load", lambda: None)
    app = SimpleNamespace(hub=SimpleNamespace(), same=lambda: True, show=Mock())
    c = native.NativeCall(app)
    app.mode = c
    return c


def test_real_start_action_once_and_hangup(call, monkeypatch):
    proc = Mock(stdin=io.BytesIO())
    spawn = Mock(return_value=proc)
    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(threading.Thread, "start", lambda self: None)
    call.click("tap")
    call.click("unmute")
    spawn.assert_not_called()
    call.click("start")
    call.click("start")
    spawn.assert_called_once()
    assert proc.stdin.getvalue() == b"start\n"
    assert call.phase == "opening" and not call.app.show.call_args.kwargs["mic_on"]
    call.click("hangup")
    assert proc.stdin.closed and call.phase == "ending"


def test_active_requires_confirmation(call):
    def events():
        yield b'{"state":"opening"}\n'
        yield b'{"state":"status","capture_in_job":true}\n'
        assert call.phase == "opening"
        yield b'{"state":"microphone_active"}\n'
        assert call.phase == "active" and call.app.show.call_args.kwargs["mic_on"]
        yield b'{"state":"status","markers":["muted"],"capture_in_job":true}\n'
        assert call.phase == "muted" and not call.app.show.call_args.kwargs["mic_on"]
        yield b'{"state":"closed","capture_stopped":true,"cli_exited":true,"host_exited":true}\n'

    call.process = Mock(stdin=io.BytesIO(), stdout=events())
    call.process.wait.return_value = 0
    call.render("opening", "connecting")
    call.monitor(call.process)
    assert call.phase == "ready" and call.process is None


@pytest.mark.parametrize(
    "reason", ["private", "other", "retired", "off", "changed", "folder"]
)
def test_blocked(call, reason, monkeypatch):
    if reason == "private":
        monkeypatch.setattr(native.private, "load", lambda: True)
    if reason == "other":
        monkeypatch.setattr(native.listener, "calls", lambda: [1])
    if reason == "retired":
        call.retire()
    if reason == "off":
        monkeypatch.delenv("TINTIN_MARK3_AUDIO_TEST")
    if reason == "changed":
        settings.change(harness="opencode")
    if reason == "folder":
        settings.change(codex_folder="")
    spawn = Mock()
    monkeypatch.setattr(subprocess, "Popen", spawn)
    call.click("start")
    spawn.assert_not_called()


def test_real_qt_tile(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    import bubble

    app = QApplication.instance() or QApplication([])
    got = []
    tile = bubble.ui().Body(
        lambda event, ident: got.append(event),
        place=tmp_path / "loc",
        light=False,
        still=True,
        call_tile=True,
        audio_enabled=True,
    )
    try:
        tile.appear()

        def render(phase):
            tile.handle(
                {
                    "kind": "muted" if phase == "ready" else "call",
                    "native_voice": phase,
                    "call_active": phase != "ready",
                    "mic_on": phase == "active",
                    "mute_supported": False,
                }
            )

        render("ready")
        assert tile.tile_open and tile.view["buttons"][0][0] == "start" and not got
        tile.tell("start")
        render("opening")
        assert not tile.mic_on
        render("active")
        assert tile.mic_on and tile.view["buttons"][0][0] == "show"
        tile.tell("hangup")
        assert got == ["start", "hangup"]
        render("ready")
        assert not tile.mic_on and not tile.tile_open
    finally:
        tile.close()
        app.processEvents()


def test_dashboard():
    html = Path("dashboard.html").read_text(encoding="utf-8")
    assert 'value="codex_voice"' in html
    script = re.search(r"<script\b[^>]*>(.*?)</script>", html, re.S).group(1)
    subprocess.run(["node", "--check"], input=script.encode("utf-8"), check=True)


def test_worker_gate(call, monkeypatch):
    monkeypatch.setattr(worker, "WORK", worker.selected_project())
    monkeypatch.setattr(worker, "STOP", threading.Event())
    assert worker.authorized()
    worker.STOP.set()
    assert not worker.authorized()


def test_project_lookup_does_not_wait_for_hangup():
    # Keep the host control pipe open. The former local speech import hung here
    # until the controller closed the pipe, preventing Codex from ever opening.
    import sys

    code = """
import native_f8_worker as worker
import threading, tempfile, pathlib, os
with tempfile.TemporaryDirectory() as scratch:
    p = pathlib.Path(scratch)
    (p / '.git').mkdir()
    worker.settings.load = lambda: {'codex_folder':str(p)}
    threading.Thread(target=worker.controls, daemon=True).start()
    assert worker.selected_project() == p.resolve()
    assert not worker.STOP.is_set()
    print('ready',flush=True)
os._exit(0)
"""
    with subprocess.Popen(
        [sys.executable, "-B", "-u", "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        try:
            assert child.wait(10) == 0
            assert child.stdout.read().strip() == b"ready"
        finally:
            if child.poll() is None:
                child.kill()


def test_real_cli_config_is_bounded(call):
    folder = worker.selected_project()
    argv = worker.command(folder)
    assert argv[argv.index("-C") + 1] == str(folder)
    assert argv[argv.index("-s") + 1] == "read-only"
    assert "--no-daemon" in argv and "/voice" not in argv
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv


def _ready_rows(prompt_tail=""):
    dots = "\u2801 \u2802 \u2840 \u2808"
    return (
        ">_ OpenAI Codex (v0.180.0)",
        "~\\TinTin Codex Voice Test",
        "Local  ctrl+x b cycle",
        dots,
        "\u203a Ask Codex to do anything" + prompt_tail,
        "GPT-6.3 Astra xhigh \u00b7 ~\\TinTin Codex Voice Test",
        "\u2190 for agents \u00b7 ? for shortcuts",
    )


@pytest.fixture
def worker_folder(monkeypatch):
    monkeypatch.setattr(worker, "WORK", Path.home() / "TinTin Codex Voice Test")


def test_braille_logo_is_removed_so_ready_prompt_is_idle(worker_folder):
    rows = tuple(filter(None, (worker.clean_row(r) for r in _ready_rows())))
    assert worker.idle(rows)


def test_braille_dots_on_prompt_row_do_not_block_idle(worker_folder):
    rows = tuple(filter(None, (worker.clean_row(r) for r in _ready_rows(prompt_tail="   \u2802\u2808"))))
    assert worker.idle(rows)


def test_busy_text_still_blocks_idle_even_with_braille(worker_folder):
    base = list(_ready_rows())
    base.insert(4, "Working (esc to interrupt)")
    rows = tuple(filter(None, (worker.clean_row(r) for r in base)))
    assert not worker.idle(rows)


def test_question_text_still_blocks_idle(worker_folder):
    base = list(_ready_rows())
    base.insert(4, "Trust this folder? (y/n)")
    rows = tuple(filter(None, (worker.clean_row(r) for r in base)))
    assert not worker.idle(rows)


def test_clean_row_keeps_text_exact():
    assert worker.clean_row("\u2801\u2802 Ask Codex \u2808") == "Ask Codex"


# --- hang up mutes first; no console, audio or CLI ---
@pytest.fixture
def on_call(call, monkeypatch, tmp_path):
    """A connected call with a fake worker. `call.timers`: what would run after the wait."""
    monkeypatch.setattr(native, "TRACE", tmp_path / "native-trace.log")
    call.timers = []
    monkeypatch.setattr(
        native.threading, "Timer", lambda s, f, args=(): call.timers.append((s, lambda: f(*args))) or Mock()
    )
    monkeypatch.setattr(native.threading.Thread, "start", lambda self: None)
    call.process = Mock(stdin=io.BytesIO())
    call.process.wait.return_value = 0
    call.render("active", "connected")
    return call


def feed(call, *lines):
    """The worker's reports, then a look at the call before the worker is gone."""
    def events():
        yield from (line.encode() + b"\n" for line in lines)
        call.seen = (call.phase, call.kept, call.process.stdin.closed, dict(call.app.show.call_args.kwargs), call.app.show.call_args.args[0])
    call.process.stdout = events()
    call.monitor(call.process)
    return call.seen


ON = '{"state":"status","markers":["listening","/voice"],"capture_in_job":true}'
OFF = '{"state":"status","markers":["muted","/voice"],"capture_in_job":true}'
CLOSED = '{"state":"status","markers":["/voice"],"capture_in_job":false}'


def test_a_closed_microphone_alone_does_not_keep_codex(on_call):
    c = on_call; c.click("hangup")
    phase, kept, ended, tile, _ = feed(c, ON, CLOSED)
    assert (phase, kept, ended) == ("muted", False, False) and not tile["mic_on"]
    # the worker reports capture_ended and closed about 1.4 s later
    assert c.phase in ("ready", "blocked") and c.process is None


def test_a_confirmed_mute_closes_the_tile_and_keeps_codex(on_call):
    c = on_call; c.click("hangup")
    assert c.process.stdin.getvalue() == b"mute\n" and c.timers[0][0] == 4
    phase, kept, ended, tile, kind = feed(c, ON, OFF)
    assert (phase, kept, ended, kind) == ("muted", True, False, "muted")
    assert not tile["call_active"] and not tile["mic_on"]


def test_an_unconfirmed_mute_ends_the_call_after_the_wait(on_call):
    c = on_call; c.click("hangup"); assert not c.process.stdin.closed
    c.timers[0][1]()
    assert c.process.stdin.closed and c.closing and c.phase == "ending"


def test_a_refused_mute_ends_the_call_at_once(on_call):
    on_call.click("hangup")
    phase, kept, ended, *_ = feed(on_call, '{"state":"mute_refused"}')
    assert (phase, kept, ended) == ("ending", False, True)


def test_the_wait_does_not_end_a_confirmed_call(on_call):
    c = on_call; c.click("hangup"); process = c.process
    process.stdout = iter(())
    c.muting, c.kept = False, True
    c.timers[0][1](); assert not process.stdin.closed


@pytest.mark.parametrize("event", ["hangup", "stop", "quit"])
def test_a_second_hang_up_and_the_other_ends_still_end_the_call(on_call, event):
    if event == "hangup": on_call.click("hangup")
    on_call.click(event); assert on_call.process.stdin.closed and on_call.phase == "ending"


@pytest.mark.parametrize("phase", ["opening", "muted"])
def test_only_a_connected_open_microphone_is_muted(on_call, phase):
    on_call.render(phase, ""); on_call.click("hangup"); assert on_call.process.stdin.closed


def test_an_unmute_in_the_terminal_shows_the_call_again(on_call):
    on_call.click("hangup")
    phase, kept, ended, tile, kind = feed(on_call, OFF, ON)
    assert (phase, kept, kind) == ("active", False, "call") and tile["mic_on"]


def test_start_on_a_kept_call_shows_the_terminal_and_starts_nothing(on_call, monkeypatch):
    spawn = Mock(); monkeypatch.setattr(subprocess, "Popen", spawn)
    on_call.kept, on_call.show_window = True, Mock()
    on_call.click("start")
    spawn.assert_not_called(); on_call.show_window.assert_called_once()
    assert not on_call.kept and "/voice unmute" in on_call.reason and on_call.process.stdin.getvalue() == b""


PROMPT_ROW, TYPED_ROW = "\u203a Ask Codex to do anything", "\u203a /voice mute"


def type_mute(monkeypatch, *screens):
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    screens, wrote = list(screens), []
    return worker.mute_once(lambda: screens.pop(0), wrote.append), wrote


def test_the_worker_types_the_mute_into_the_empty_prompt(monkeypatch):
    assert type_mute(monkeypatch, ("hello", PROMPT_ROW, "listening"), ("hello", TYPED_ROW, "listening")) == (True, ["/voice mute", "\r"])


@pytest.mark.parametrize("rows", [(), ("Trust this folder? (y/n)",), ("\u203a my draft", "listening"), (PROMPT_ROW, PROMPT_ROW)])
def test_the_worker_types_nothing_without_the_empty_owned_prompt(monkeypatch, rows):
    assert type_mute(monkeypatch, rows) == (False, [])


@pytest.mark.parametrize("rows", [(), (PROMPT_ROW,), ("\u203a my draft/voice mute",), ("Allow? (y/n)",), (TYPED_ROW, PROMPT_ROW)])
def test_the_worker_never_presses_enter_on_anything_else(monkeypatch, rows):
    assert type_mute(monkeypatch, (PROMPT_ROW,), rows) == (False, ["/voice mute"])


def test_the_worker_keys_go_to_the_given_console_handle_only(monkeypatch):
    got = []
    def write(h, events, n, wrote):
        got.append((h, [(e.down, e.vk, e.char) for e in events])); wrote._obj.value = n; return 1
    monkeypatch.setattr(worker, "kernel", SimpleNamespace(WriteConsoleInputW=write))
    worker.type_keys(5, "/"); worker.type_keys(5, "\r")
    assert got == [(5, [(1, 0, "/"), (0, 0, "/")]), (5, [(1, 13, "\r"), (0, 13, "\r")])]


@pytest.mark.parametrize("sent, muted", [(b"", False), (b"x\n", False), (b"mute\n", True), (b"mute\nmute\n", True)])
def test_the_control_pipe_knows_mute_and_every_other_end_stops(monkeypatch, sent, muted):
    monkeypatch.setattr(worker, "STOP", threading.Event()); monkeypatch.setattr(worker, "MUTE", threading.Event())
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(sent)))
    worker.controls(); assert worker.STOP.is_set() and worker.MUTE.is_set() is muted
