"""Two microphones, two ways of talking. Without a window, a microphone and a model."""
import threading

import pytest

import tintin as J
import listener as L


class Call:
    def __init__(self, parent): self.parent, self.ended = parent, False
    def ppid(self): return self.parent
    def is_running(self): return not self.ended
    def terminate(self): self.ended = True


class Window:
    def pid(self): return 7
    def ask(self, *a): return True


class Talk:
    def __init__(self): self.muted, self.did = threading.Event(), []
    def sound(self, what, minutes=0): self.did.append(what); self.muted.set() if what == "mute" else self.muted.clear()
    def click(self, name): self.sound("mute" if name == "mute" else "wake")


@pytest.fixture
def quiet(monkeypatch): monkeypatch.setattr(L, "log", lambda t: None)


def test_a_call_that_was_just_opening_is_ended_after_the_switch(quiet):
    now, found = [100.0], []
    j = L.Jarvis(Window(), lambda *a, **k: None, lambda: [c for c in found if not c.ended], lambda: now[0]); j.opening = 99.0
    assert j.aside() is False
    mine = Call(7); found.append(mine); now[0] += 1
    assert j.aside() is False and mine.ended and not j.opening


def test_a_call_in_another_window_is_seen_and_left_alone(quiet):
    now, other = [100.0], Call(99)
    j = L.Jarvis(Window(), lambda *a, **k: None, lambda: [other] if not other.ended else [], lambda: now[0])
    assert j.aside() is True and not other.ended
    other.ended = True; now[0] += 1; assert j.aside() is False


def program():
    p = J.Program.__new__(J.Program); p.gave_way = p.insists = False; p.mode = Talk(); p.hub = type("Hub", (), {"status": ""}); p.shown = []; p.show = lambda k, t="", **x: p.shown.append((k, t)); return p


def test_the_microphone_gives_way_and_waits_for_owner_unmute(quiet):
    p = program(); p.give_way(False); assert p.mode.did == []
    p.give_way(True); p.give_way(True); assert p.mode.did == ["mute"] and "call is open" in p.shown[-1][1]
    p.give_way(False); assert p.mode.did == ["mute"] and p.mode.muted.is_set()
    assert "Click Unmute" in p.shown[-1][1]


def test_the_owner_decides_about_the_microphone(quiet):
    p = program(); p.mode.muted.set(); p.give_way(True); p.give_way(False); assert p.mode.did == []  # muted by the owner: stays
    p = program(); p.insists = True; p.give_way(True); assert p.mode.did == []
    p.give_way(False); assert p.insists is False


def test_the_command_window_gets_no_keys(monkeypatch):
    from engine import Engine
    got = {}; monkeypatch.setattr(J.subprocess, "Popen", lambda *a, **k: got.update(k)); e = Engine(keys={"NVIDIA_API_KEY": "nv-value"}); J.open_window(e, "s")
    assert "nv-value" not in str(got["env"]) and got["env"]["OPENCODE_SERVER_PASSWORD"] == e.password


def test_escape_twice():
    t = J.Twice()
    def press(at): t(True, at); return t(False, at + 0.05)
    assert [press(x) for x in (1, 1.3)] == [False, True] and press(1.5) is False and press(3) is False and press(4) is False
    assert not t(False, 4.1) and not t(True, 4.2) and not t(True, 5)  # held down is no second press


def test_no_claude_call_while_private_mode_is_on(monkeypatch):
    p = program(); p.loaded, on, called = {}, [True], []
    p.hub = type("Hub", (), {"changed": threading.Event()})()
    p.same = lambda: True
    monkeypatch.setattr(J.private, "load", lambda: on.pop() if on else None)
    monkeypatch.setattr(J.Program, "claude", lambda self: called.append(1))
    p.with_call({"listen": True})
    assert not called and p.shown[0][0] == "muted" and p.hub.changed.is_set()  # looked at again as soon as private mode ends


def test_ambiguous_audio_waits_for_owner_before_live_start(monkeypatch):
    from audio import local_audio; import settings
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1")
    monkeypatch.setattr(settings, "load", lambda: {"harness":"opencode", "model":"openai/test", "input_device":"", "output_device":""})
    monkeypatch.setattr(local_audio, "set_endpoint_preferences", lambda *_: None)
    def ambiguous(): raise local_audio.EndpointChoiceRequired("output", [{"name":"Monitor"},{"name":"Speakers"}])
    monkeypatch.setattr(local_audio, "validate_endpoint_preferences", ambiguous)
    p = program(); p.call=None; p.clicks=[]; p.watch=lambda:None
    alive=iter((True,False)); p.alive=lambda:next(alive,False); p.same=lambda:False
    h=type("Hub",(),{"changed":threading.Event(),"best":lambda self,**_:"openai/test","refresh_audio":lambda self:None,"close":lambda self:None})()
    p.hub=h; p.dash=p.web=p.dot=type("X",(),{"close":lambda self:None})()
    p.with_model=lambda *_:pytest.fail("opened live conversation with ambiguous devices")
    p.run()
    assert p.clicks==["dashboard"] and "output device" in h.audio_status
    assert p.shown[-1][0]=="muted"

def test_lost_or_replaced_local_engine_closes_old_call_without_replaying(quiet):
    from types import SimpleNamespace
    p=program()
    p.call_session_open=True
    old=SimpleNamespace(process=SimpleNamespace(poll=lambda:7))
    changed=threading.Event()
    p.hub=SimpleNamespace(engine_current=lambda engine:False, changed=changed)
    calls=[]
    talk=SimpleNamespace(stopped=threading.Event(),quit=threading.Event(),muted=threading.Event(),
                         working=True,voice=SimpleNamespace(hush=lambda:calls.append("hush")),
                         ears=SimpleNamespace(forget=lambda:calls.append("forget"),
                                              answer=lambda a:calls.append(("answer",a))))
    crew=SimpleNamespace(lost=lambda:calls.append("lost"))
    off=threading.Event()
    assert p.recover_local_engine(old,talk,crew,off)
    assert talk.stopped.is_set() and talk.quit.is_set() and talk.muted.is_set()
    assert off.is_set() and changed.is_set() and not p.call_session_open and not talk.working
    assert calls==["hush","forget",("answer",None),"lost"]
    assert p.shown[-1][0]=="muted" and "Click Start" in p.shown[-1][1]
    p.hub.engine_current=lambda engine:True
    calls.clear()
    assert not p.recover_local_engine(old,talk,crew,off)
    assert not calls

def test_companion_only_program_startup_never_loads_provider_or_audio(monkeypatch):
    from types import SimpleNamespace
    from audio import local_audio; import settings
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST","1")
    monkeypatch.setattr(settings,"load",lambda:{"harness":"companion"})
    monkeypatch.setattr(local_audio,"set_endpoint_preferences",lambda *_:pytest.fail("companion audio preflight"))
    p=program(); p.call=None; p.mode=None; p.loaded={}; p.watch=lambda:None
    alive=iter((True,False)); p.alive=lambda:next(alive,False); p.same=lambda:False
    calls=[]
    p.hub=SimpleNamespace(changed=threading.Event(),best=lambda **_:pytest.fail("companion chose model"),
                          need=lambda:pytest.fail("companion started provider"),close=lambda:calls.append("close"))
    p.dash=p.web=p.dot=SimpleNamespace(close=lambda:None)
    p.with_call=lambda *_:pytest.fail("companion Claude call")
    p.with_model=lambda *_:pytest.fail("companion OpenCode call")
    p.run()
    assert p.companion_only and not p.call_session_open and p.mode is None
    assert p.hub.active=="companion" and p.shown[0]==("muted","Companion only - no microphone or account")
    assert calls==["close","close"]


def test_mic_visual_activity_uses_only_current_unmuted_local_call(monkeypatch):
    from types import SimpleNamespace
    p = program()
    published = []
    p.dot = SimpleNamespace(update_mic_activity=lambda *args: published.append(args))
    p.call_session_open = True
    p.companion_only = False
    talk = J.Conversation.__new__(J.Conversation)
    talk.muted, talk.quit = threading.Event(), threading.Event()
    talk.ears = SimpleNamespace(activity=(99.9, True, .25))
    p.mode = talk
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1")
    p.publish_mic_activity(100)
    assert published[-1] == (True, .25)
    p.publish_mic_activity(100.5)  # stale frames
    assert published[-1] == (None,)
    talk.muted.set()
    p.publish_mic_activity(100)
    assert published[-1] == (None,)
    talk.muted.clear()
    p.companion_only = True
    p.publish_mic_activity(100)
    assert published[-1] == (None,)
    p.companion_only = False
    monkeypatch.delenv("TINTIN_MARK3_AUDIO_TEST")
    p.publish_mic_activity(100)
    assert published[-1] == (None,)


def test_selected_codex_harness_routes_to_existing_native_call(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import codex_call; from audio import local_audio; import settings
    choice = {"harness": "codex", "codex_folder": str(tmp_path), "codex_session": "resume"}
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1")
    monkeypatch.setattr(settings, "load", lambda: choice)
    calls = []
    monkeypatch.setattr(local_audio, "set_endpoint_preferences", lambda *_: calls.append("preferences"))
    monkeypatch.setattr(local_audio, "validate_endpoint_preferences", lambda: calls.append("validated"))
    monkeypatch.setattr(codex_call, "run_call", lambda p, selected: calls.append((p, selected)))
    p = program(); p.call = None; p.watch = lambda: None
    alive = iter((True, False)); p.alive = lambda: next(alive, False); p.same = lambda: False
    p.hub = SimpleNamespace(changed=threading.Event(), close=lambda: None,
                            best=lambda **_: pytest.fail("Codex selected an OpenCode model"))
    p.dash = p.web = p.dot = SimpleNamespace(close=lambda: None)
    p.with_call = lambda *_: pytest.fail("Claude call started with Codex selected")
    p.with_model = lambda *_: pytest.fail("OpenCode call started with Codex selected")
    p.run()
    assert p.hub.active == "codex-native" and not p.call_session_open
    assert calls == ["preferences", "validated", (p, choice)]

@pytest.mark.parametrize("first, muted", [(False, True), (True, True), (True, False)])  # first: CLAUDE_MUTE_FIRST
def test_lost_local_engine_also_ends_claude_window_microphone(quiet, monkeypatch, first, muted):
    first and monkeypatch.setattr(J, "CLAUDE_MUTE_FIRST", True)
    from types import SimpleNamespace
    p=program()
    p.call_session_open=True
    closed=[]
    p.call=SimpleNamespace(helper=object(), opening=False, mute=lambda: closed.append("mute") or muted, quit=lambda: closed.append("quit"))
    old=SimpleNamespace(process=SimpleNamespace(poll=lambda:7))
    p.hub=SimpleNamespace(engine_current=lambda engine:False, changed=threading.Event())
    talk=SimpleNamespace(stopped=threading.Event(),quit=threading.Event(),muted=threading.Event(),working=True,
                         voice=SimpleNamespace(hush=lambda:None),
                         ears=SimpleNamespace(forget=lambda:None,answer=lambda a:None))
    crew=SimpleNamespace(lost=lambda:None)
    assert p.recover_local_engine(old,talk,crew,threading.Event())
    assert closed == (["quit"] if not first else ["mute"] if muted else ["mute", "quit"])


@pytest.mark.parametrize("first, muted", [(False, True), (True, True), (True, False)])  # first: CLAUDE_MUTE_FIRST
def test_hang_up_mutes_first_and_ends_the_call_only_without_a_confirmation(quiet, monkeypatch, first, muted):
    """The real click loop and the real call object, with a fake window and a fake call."""
    from types import SimpleNamespace
    first and monkeypatch.setattr(J, "CLAUDE_MUTE_FIRST", True)
    kept = first and muted
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1")
    now, asked, mine = [100.0], [], Call(7)
    monkeypatch.setattr(J.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    window = Window(); window.ask = lambda *a: asked.append(a) or True
    window.read = lambda: "Muted the microphone." if muted and asked else "> "
    p = program(); p.call_session_open, p.clicks, p.over = True, ["hangup"], threading.Event()
    p.mode = p.call = L.Jarvis(window, p.show, lambda: [] if mine.ended else [mine], lambda: now[0]); p.call.helper = mine
    alive = iter((True, False)); p.alive = lambda: next(alive)
    p.show_sign = lambda: None; p.publish_mic_activity = lambda now: None
    p.hub = SimpleNamespace(study_tick=lambda: None, tidy=lambda: None, close=lambda: pytest.fail("the local model was stopped")); p.web = SimpleNamespace(keep=lambda: None)
    p.watch()
    assert asked == ([("--type", "/voice mute")] if first else []) + ([] if kept else [("--show",)])
    assert mine.ended is not kept and p.shown[-1][0] == ("muted" if kept else "idle")


def test_a_claude_call_is_ended_and_not_muted_until_a_live_test_passed():
    assert J.CLAUDE_MUTE_FIRST is False  # owner decision, 30 Dec 2026


def native_call(monkeypatch, tmp_path, app):
    """A connected native Codex call with a fake worker. Nothing goes into the real log."""
    import io
    from unittest.mock import Mock
    import native_codex_voice as native
    monkeypatch.setattr(native, "TRACE", tmp_path / "native-trace.log")
    monkeypatch.setattr(native.threading, "Timer", lambda *a: Mock()); monkeypatch.setattr(native.threading.Thread, "start", lambda self: None)
    call = native.NativeCall(app); app.mode = call
    call.process = Mock(stdin=io.BytesIO()); call.process.wait.return_value = 0
    call.render("active", "connected")
    return call


def test_a_claude_call_in_another_window_ends_the_codex_call_and_does_not_mute_it(quiet, monkeypatch, tmp_path):
    from types import SimpleNamespace
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST", "1"); monkeypatch.setattr(J.time, "sleep", lambda s: None)
    p = program(); p.clicks, p.over = [], threading.Event()
    p.hub = SimpleNamespace(study_tick=lambda: None, tidy=lambda: None); p.web = SimpleNamespace(keep=lambda: None)
    p.show_sign = lambda: None; p.publish_mic_activity = lambda now: None
    codex = native_call(monkeypatch, tmp_path, p); p.call = SimpleNamespace(aside=lambda: True)
    alive = iter((True, False)); p.alive = lambda: next(alive)
    p.watch()
    assert codex.closing and codex.process.stdin.closed and not codex.muting


@pytest.mark.parametrize("marker, kept", [("muted", True), ("/voice", False)])
def test_only_the_word_muted_keeps_codex_a_closed_microphone_does_not(quiet, monkeypatch, tmp_path, marker, kept):
    import json
    from types import SimpleNamespace
    p = program(); p.hub = SimpleNamespace()
    codex, seen = native_call(monkeypatch, tmp_path, p), []
    codex.click("hangup")
    def worker():
        yield json.dumps({"state": "status", "markers": [marker], "capture_in_job": kept})
        seen.append((codex.kept, codex.muting))
        yield json.dumps({"state": "status", "markers": [], "capture_in_job": False})
        seen.append(codex.kept)
        yield '{"state":"capture_ended"}'  # the worker ends the call about 1.4 s after the microphone closed
        yield '{"state":"closed","capture_stopped":true,"cli_exited":true,"host_exited":true}'
    codex.process.stdout = worker(); codex.monitor(codex.process)
    assert seen == [(kept, not kept), kept] and codex.phase == "ready" and codex.process is None and not codex.kept
