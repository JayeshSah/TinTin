"""Persona and routing contract: exact scoped guidance, no provider or audio."""
from pathlib import Path
from types import SimpleNamespace
import live_context as live
import codex_call
import tintin as jarvis

HERE=Path(__file__).resolve().parents[1]
def test_same_canonical_guidance_across_three_scoped_files(tmp_path,monkeypatch):
    stable=(HERE/"rules.md").read_text(encoding="utf-8").split(live.GUIDANCE_MARKER,1)[1].strip()
    # Generated local talk/CLAUDE.md is deliberately not shipped. Verify generation in a temporary folder.
    import guard, shutil
    shutil.copyfile(HERE/"rules.md", tmp_path/"rules.md")
    monkeypatch.setattr(guard,"HERE",tmp_path)
    guard.write_rules()
    claude=(tmp_path/"talk"/"CLAUDE.md").read_text(encoding="utf-8").split(live.GUIDANCE_MARKER,1)[1].strip()
    codex=codex_call.scoped_guidance().split("# TinTin native companion guidance",1)[1].strip()
    assert stable==claude==codex
    assert "desktop assistant" in stable and "not another assistant" in stable
    assert "Claim completion only after a real acknowledgement" in stable
    assert "local study checklist" in stable and "not physical travel" in stable
    assert "internal packets" in stable and "never conversational speech" in stable
def test_native_claude_hook_is_truthful_not_action_execution():
    p=jarvis.Program.__new__(jarvis.Program)
    p.call=p.mode=object();p.carry=""
    q={"hook_event_name":"UserPromptSubmit","prompt":"TinTin, take a little stroll"}
    s=p.not_known(q)
    assert "desktop assistant" in s and "no verified TinTin local-action dispatcher" in s
    assert "Do not emit action packets" in s
    assert p.not_known({"hook_event_name":"UserPromptSubmit","prompt":"/voice"})==""
    p.mode=None
    assert p.not_known(q)==""
    assert "no verified TinTin local-action dispatcher" in live.native_direct_identity("native Codex voice")
def test_each_common_provider_identity_retains_owner_action_contract():
    for s in (live.identity("OpenCode; current model fixture"),live.identity("Mistral"),live.native_compact_identity(live.NATIVE_ROUTE)):
        assert "desktop assistant" in s and "not another assistant" in s
        assert "proposal" in s or "propose" in s
        assert "acknowledgement" in s or "verified local controls" in s

def test_actual_bound_context_does_not_contradict_persona():
    import test_conversation as tc
    for native in (False,True):
        talk=tc.make()
        program=SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True),
                                hub=SimpleNamespace(active="fixture"))
        live.bind(talk,program,{"asr":"whisper-cuda","voice":"aru-female-0"},native=native)
        prompt=talk.live_context()
        assert "desktop assistant" in prompt
        assert "not another assistant" in prompt
        assert "TinTin is a desktop animated kitten" not in prompt
        assert "not a physical assistant" not in prompt
        assert "commands" in prompt and "terminal" in prompt
