
"""Owner-turn regressions from physical focus timer feedback, no audio/provider/desktop launch."""
from __future__ import annotations

import json
import queue
import threading

import pytest
import hub
import settings
from bubble import Bubble
from study import Study
from test_conversation import make


@pytest.fixture
def study(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path/"settings.json")
    monkeypatch.setattr(settings, "SERVERS", tmp_path/"servers.json")
    monkeypatch.setattr(hub, "RESTING", tmp_path/"resting.json")
    settings.change(study_reminders=True)
    clock = [0.0]
    h = hub.Hub(make=lambda *_: (_ for _ in ()).throw(AssertionError("no provider")))
    h.study = Study(clock=lambda: clock[0])
    t = make()
    t.study_action = h.study.spoken
    return h, t, clock


def test_exact_live_owner_phrase_turn_to_bubble_deadline(study):
    h, t, clock = study
    # This is the actual parent Bubble IPC method, no child process.
    dot = Bubble.__new__(Bubble)
    dot._lock, dot._out, dot._focus_state = threading.RLock(), queue.Queue(), None
    dot.alive = lambda: True
    h.study_view = dot.update_focus
    t.turn("I want a focus session for two minutes so can I see it on the screen the timer")
    assert not t.engine.got
    assert "2 minutes" in t.voice.said[-1] and "countdown" in t.voice.said[-1]
    assert h.study.state()["tasks"] == [] and h.study.state()["active"]
    h.study_tick()
    assert json.loads(dot._out.get_nowait()) == {"focus":{"phase":"focus","seconds":120,"active":True,"paused":False,"notice":""}}
    clock[0] = 120
    h.study_tick()
    assert json.loads(dot._out.get_nowait()) == {"focus":{"phase":"break","seconds":300,"active":True,"paused":False,"notice":"Time for a short break."}}
    h.study_tick()
    assert dot._out.empty() and h.engine is None


@pytest.mark.parametrize("phrase,duration",[
    ("Could you please start a twenty-five-minute focus session and show me the countdown?",25),
    ("So can you start a focus session for two minutes please?",2),
    ("Hey TinTin, start a 3 minute focus session.",3),
    ("I would like a focus session for one hundred and twenty minutes",120),
    ("Start a focus timer for one minute",1),
    ("Start Pomodoro",25),
    ("I want to focus for two minutes",2),
    ("I want to focus for a minute",1),
    ("Can you start focus for two minutes",2),
])
def test_natural_whole_requests(study, phrase, duration):
    h,t,_=study
    assert t.locally(phrase)
    assert h.study.timer_state()["seconds"] == duration * 60


@pytest.mark.parametrize("phrase",[
    "Don't start a two-minute focus session", "Please do not start a focus session for two minutes",
    "I don't want a focus session for two minutes", "If I want a focus session for two minutes",
    'Explain "start a two-minute focus session"', "Explain how to start a focus session",
    "I want a focus session for two minutes but not now", "start a two-minute focus session and send an email",
    "I had a two-minute focus session yesterday", "A focus session for two minutes could help",
    "I want focus", "Can you focus for two minutes", "Focus for two minutes",
])
def test_negated_quoted_unrelated_or_compound_are_not_actions(study, phrase):
    h,t,_=study
    assert not t.locally(phrase)
    assert not h.study.timer_state()["active"]


@pytest.mark.parametrize("phrase",["start focus session for zero minutes", "start a focus session for one or two minutes", "start focus session for 181 minutes"])
def test_duration_invalid_or_ambiguous_never_starts(study, phrase):
    h,t,_=study
    assert t.locally(phrase)
    assert not h.study.timer_state()["active"]


def test_ambiguous_regular_timer_local_clarification(study):
    h,t,_=study
    t.turn("So can you set a timer for two minutes?")
    assert not t.engine.got
    assert "focus session" in t.voice.said[-1] and "regular countdown" in t.voice.said[-1]
    assert not h.study.timer_state()["active"]


def test_study_capability_is_truthful_and_contains_no_task_text(study):
    from types import SimpleNamespace
    import live_context
    h,t,_=study
    h.study.action("add", "Synthetic secret study goal")
    assert t.locally("start focus session for two minutes")
    program = SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda: True),hub=h)
    live_context.bind(t, program, {"asr":"fixture","voice":"fixture","local":True})
    prompt = t.live_context()
    assert "countdown is displayed on the existing desktop tile" in prompt
    assert "Local Study timer currently focus; 120 seconds remaining" in prompt
    assert "start a two-minute focus session" in prompt
    assert "Synthetic secret study goal" not in prompt
    live_context.bind(t, program, {"asr":"fixture","voice":"fixture","local":False})
    assert "local voice controls are disabled" in t.live_context()
