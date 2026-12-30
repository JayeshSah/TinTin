"""Device-off checks of the common dispatcher, not live-provider acceptance."""
import pytest
import live_context as live
import local_commands as lc
import test_conversation as tc
from test_local_commands import fake, HANDS

@pytest.mark.parametrize("route", ["OpenCode ChatGPT", "Codex", "Claude via common dispatcher", "Mistral", "DeepSeek"])
def test_same_dispatch_contract(route, fake, monkeypatch):
    t = tc.make(replies=["A concise explanation."])
    t.local = lc
    monkeypatch.setattr(lc, "hands", lambda: HANDS)
    moves = []
    t.kitten_action = lambda a: moves.append(a) or True
    t.turn("TinTin, go for a stroll.")
    t.turn("TinTin, scroll down.")
    assert moves == ["stroll"]
    assert fake == ["pagedown"]
    assert t.engine.got == []
    t.turn("TinTin, explain semiconductor memory.")
    assert len(t.engine.got) == 1

@pytest.mark.parametrize("text", ["TinTin, don't scroll down", "TinTin, say 'scroll down'", "TinTin, scroll down and click save", "TinTin, explain scroll down"])
def test_address_does_not_weaken_existing_gates(text, fake):
    assert lc.match(text) is None
    assert fake == []

def test_no_debug_or_command_in_diary():
    raw = "Done.\nBackend: INTERNAL_MARKER\npowershell -NoProfile\n" + chr(96)*3 + "\npython scripted.py\n" + chr(96)*3
    t = tc.make(replies=[raw])
    rows = []
    t.diary = lambda *r: rows.append(r)
    t.turn("Find this.")
    assert t.voice.said == ["Done."]
    assert rows[-1][1] == "Done."

def test_identity_is_assistant_not_merely_kitten():
    assert "desktop assistant" in live.identity("test")
    assert "desktop assistant" in live.native_compact_identity("test")

@pytest.mark.parametrize("route", ["opencode", "codex", "claude-shared-proposed", "mistral-shared-proposed", "deepseek-shared-proposed"])
def test_broad_commands_on_common_dispatcher(route, tmp_path, monkeypatch):
    import settings
    from study import Study
    from types import SimpleNamespace
    monkeypatch.setattr(settings, "FILE", tmp_path/"settings.json")
    clock = [0.0]
    study = Study(clock=lambda: clock[0])
    study.action("add", "Fixture study task")
    t = tc.make(replies=["Do you want me to recall or stop roaming?", "Noted.", "More information."])
    t.study_action = study.spoken
    moves = []
    t.kitten_action = lambda a: moves.append(a) or True
    live.bind(t, SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True), hub=SimpleNamespace(active=route, study=study)), {"asr":"fixture","voice":"fixture","local":True}, native=route=="codex")
    for phrase in ("TinTin, take a little stroll.", "start a one minute focus session",
                   "how much time is left", "show today's tasks"):
        t.turn(phrase)
    assert moves == ["stroll"]
    assert study.timer_state()["seconds"] == 60
    assert "minute" in t.voice.said[-2]
    assert "Fixture study task" in t.voice.said[-1]
    assert not t.engine.got
    for phrase in ("come back and rest", "don't go for a stroll", "Explain ferroelectric memory"):
        t.turn(phrase)
    assert moves == ["stroll"] and len(t.engine.got) == 3
    assert (live.NATIVE_ROUTE if route=="codex" else route) in t.engine.got[-1]
