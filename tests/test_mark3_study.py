"""Synthetic study workflow through the real loopback Dashboard and settings."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest
import dashboard
import hub
import settings
import exam
from study import Study
from test_conversation import make


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "SERVERS", tmp_path / "servers.json")
    monkeypatch.setattr(settings, "read_key", lambda _maker: "")
    monkeypatch.setattr(hub.private, "load", lambda: None)
    monkeypatch.setattr(exam, "RESULTS", tmp_path / "exam.json")
    monkeypatch.setattr(hub, "ACTIVITY", tmp_path / "activity.json")
    monkeypatch.setattr(hub, "RESTING", tmp_path / "resting.json")
    # The local-only workflow deliberately opens the already configured Companion route.
    settings.change(harness="companion", setup_seen=True)
    now = [0.0]
    h = hub.Hub(make=lambda *_: (_ for _ in ()).throw(AssertionError("provider must stay off")))
    h.audio_scanned = True
    h.study = Study(clock=lambda: now[0])
    page = dashboard.Dashboard(h)
    def get():
        with urllib.request.urlopen(page.url + "state", timeout=5) as r:
            return json.load(r)["study"]
    def action(name, value=None):
        body = json.dumps({"do": "study", "name": name, "value": value}).encode()
        with urllib.request.urlopen(urllib.request.Request(page.url + "do", data=body, headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{page.server.server_port}"}), timeout=5) as r:
            assert r.status == 200
        return get()
    try:
        yield h, page, now, get, action
    finally:
        page.close()

def test_actual_dashboard_workflow(local):
    h, page, now, get, act = local
    with urllib.request.urlopen(page.url, timeout=5) as r:
        html = r.read().decode()
        assert 'id="study"' in html and 'data-p="study"' in html
    assert get()["tasks"] == []
    s = act("plan", {"goal": "Ferroelectrics", "steps": ["Read chapter", "Recall hysteresis", "Solve practice problem"]})
    assert s["goal"] == "Ferroelectrics" and len(s["tasks"]) == 3
    assert act("add", "Review formula")["tasks"][-1] == "Review formula"
    assert act("complete", "Read chapter")["done"] == ["Read chapter"]
    assert act("reopen", "Read chapter")["done"] == []
    s = act("start", {"task": "Recall hysteresis", "focus": 2, "rest": 1, "reminders": True})
    assert s["phase"] == "focus" and s["seconds"] == 120
    now[0] = 30
    assert act("pause")["seconds"] == 90
    now[0] = 130
    assert get()["seconds"] == 90
    assert not act("resume")["paused"]
    now[0] = 220
    s = get()
    assert s["phase"] == "break" and s["seconds"] == 60 and s["notice"]
    assert act("dismiss")["notice"] == ""
    now[0] = 280
    assert get()["phase"] == "finished" and "finished" in get()["notice"].lower()
    act("end")
    assert get()["phase"] == "ready" and not get()["notice"]
    # Reopening restores checklist/preferences, never a running timer.
    restored = Study().state()
    assert restored["tasks"] == s["tasks"] and restored["focus"] == 2 and not restored["active"]
    assert h.engine is None

def test_invalid_and_local_only(local):
    _, _, _, get, act = local
    with pytest.raises(urllib.error.HTTPError) as err:
        act("start", {"task": "unknown", "focus": 25, "rest": 5, "reminders": False})
    assert err.value.code == 400
    assert not get()["active"]
    assert len(act("plan", {"goal": "Quantum theory", "steps": []})["tasks"]) == 3
    task = get()["tasks"][0]
    act("complete", task)
    with pytest.raises(urllib.error.HTTPError):
        act("start", {"task": task, "focus": 25, "rest": 5, "reminders": False})
    with pytest.raises(urllib.error.HTTPError):
        act("plan", {"goal": "bad", "steps": ["line\nbreak"]})
    assert len(get()["tasks"]) == 3

def test_exact_spoken_commands_skip_provider(local):
    h, _, _, get, _ = local
    t = make()
    t.study_action = h.study.spoken
    assert t.locally("add study task Review PUND")
    assert get()["tasks"] == ["Review PUND"] and not t.engine.got
    assert t.locally("start Pomodoro") and get()["seconds"] == 1500
    assert t.locally("pause focus session") and get()["paused"]
    assert t.locally("resume focus session") and not get()["paused"]
    assert t.locally("end focus session") and not get()["active"]
    assert not t.locally("Explain how to start a pomodoro")
    assert not t.engine.got


def test_actual_headless_study_controls(local):
    import os
    from playwright.sync_api import sync_playwright, expect
    _, server, now, get, _ = local
    with sync_playwright() as pw:
        executable = os.environ.get("TINTIN_TEST_CHROMIUM")
        browser = pw.chromium.launch(headless=True, **({"executable_path": executable} if executable else {}))
        page = browser.new_page(viewport={"width": 1000, "height": 780})
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            page.goto(server.url)
            page.get_by_role("button", name="Study", exact=True).click()
            page.locator("#studyGoal").fill("Test study plan")
            page.locator("#studySteps").fill("Read\nRecall")
            page.get_by_role("button", name="Save plan").click()
            page.locator("#studyTasks").get_by_text("Recall", exact=True).wait_for()
            page.locator("#studyTarget").select_option("Recall")
            page.locator("#studyFocus").fill("1")
            page.locator("#studyRest").fill("1")
            page.locator("#studyRemind").check()
            page.locator("#studyStart").click()
            expect(page.locator("#studyTime")).to_contain_text("1:00")
            page.locator("#studyPause").click()
            page.locator("#studyResume").wait_for(state="visible")
            expect(page.locator("#studyResume")).to_be_enabled()
            page.locator("#studyResume").click()
            expect(page.locator("#studyPause")).to_be_enabled()
            now[0] = 60
            expect(page.locator("#studyNotice")).to_contain_text("break")
            page.get_by_role("button", name="Dismiss", exact=True).click()
            page.locator("#studyNoticeRow").wait_for(state="hidden")
            page.locator("#studyEnd").click()
            expect(page.locator("#studyTime")).to_have_text("Ready")
            page.locator("#studyTasks .row").filter(has_text="Recall").get_by_role("button", name="Complete").click()
            expect(page.locator("#studyTasks")).to_contain_text("Completed")
            assert get()["done"] == ["Recall"] and not errors
        finally:
            browser.close()
