"""Clean source package gates; no native routes, providers, devices, credentials or UI OS launch."""
from pathlib import Path
import json
import pytest
import app,hub,settings

def test_fresh_profile_is_model_free_without_provider_or_device_discovery(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"FILE",tmp_path/"settings.json")
    assert settings.load()["harness"]=="companion" and settings.load()["listen"] is False
    assert settings.load()["kitten_enabled"] is True
    monkeypatch.setattr(settings,"read_key",lambda *_:pytest.fail("Fresh Companion must not read keys"))
    h=hub.Hub(make=lambda *_:pytest.fail("Fresh Companion must not start a provider"))
    monkeypatch.setattr(h,"refresh_audio",lambda:pytest.fail("Fresh Companion must not discover audio"))
    s=h.state();assert s["active"]=="companion" and s["makers"]==[] and not s["audio_test"] and s["audio_devices"]=={}
    assert not settings.FILE.exists()
    h.set("harness","opencode");seen=[]
    monkeypatch.setattr(h,"refresh_audio",lambda:seen.append("audio discovery"));monkeypatch.setattr(h,"list",lambda:seen.append("explicit OpenCode discovery") or []);monkeypatch.setattr(settings,"read_key",lambda *_:"")
    h.state();assert seen==["audio discovery","explicit OpenCode discovery"]

def test_existing_migration_preserves_harness_and_preferences(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"FILE",tmp_path/"settings.json")
    settings.FILE.write_text(json.dumps({"model":"legacy/model","listen":False}),encoding="utf8")
    s=settings.load();assert s["harness"]=="opencode" and s["model"]=="legacy/model" and s["kitten_enabled"] is False
    settings.FILE.write_text(json.dumps({"harness":"claude","kitten_enabled":False,"asr":"whisper-cuda","listen":True}),encoding="utf8")
    s=settings.load();assert s["harness"]=="claude" and s["listen"] and not s["kitten_enabled"] and s["asr"]=="whisper-cuda"

def test_dashboard_icon_optional_without_unproven_asset(tmp_path,monkeypatch):
    x=tmp_path/"icon.ico";monkeypatch.setattr(app,"ICON",x);assert app.webview_options()=={"private_mode":True}
    x.write_bytes(b"fixture");assert app.webview_options()=={"private_mode":True,"icon":str(x)}

def test_native_terminal_pending_route_actual_hub_no_provider_or_mic(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"FILE",tmp_path/"settings.json");settings.change(harness="codex_voice")
    monkeypatch.setattr(settings,"read_key",lambda *_:pytest.fail("Native voice must not read model keys"))
    h=hub.Hub(make=lambda *_:pytest.fail("Native voice must not start OpenCode"));h.active="codex-native-voice";h.status="Use /voice stop and /quit in terminal";seen=[]
    h.refresh_audio=lambda:pytest.fail("Native voice must not enumerate local audio");h.list=lambda:pytest.fail("Native voice must not discover OpenCode")
    h.codex_window_status=lambda:{"available":True,"reason":"Use /voice stop and /quit"};h.show_window=lambda:seen.append("reveal") or True
    before=h.state();assert before["active"]=="codex-native-voice" and not before["audio_test"] and before["makers"]==[] and before["codex_window"]["available"]
    h.set("harness","opencode");assert settings.load()["harness"]=="opencode";pending=h.state();assert pending["active"]=="codex-native-voice" and pending["codex_window"]["available"] and not pending["audio_test"] and pending["makers"]==[]
    for what in ("play","refresh_audio","refresh_catalog","use","key","rag_index"):
        with pytest.raises(hub.Refused):h.do(what,{})
    with pytest.raises(hub.Refused):h.set("asr","whisper-cuda")
    h.do("window",{});assert seen==["reveal"]
    h.active="";h.list=lambda:seen.append("OpenCode discovery") or [];h.refresh_audio=lambda:seen.append("local audio discovery");monkeypatch.setattr(settings,"read_key",lambda *_:"")
    after=h.state();assert not after["codex_window"]["available"] and seen==["reveal","local audio discovery","OpenCode discovery"]
