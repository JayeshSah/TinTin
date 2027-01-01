"""Combined bridge seams, all fake: no provider, devices or credentials."""
from types import SimpleNamespace
import threading
import pytest
import codex_call; import hub; import settings; import tintin as jarvis; from audio import local_audio

def test_scoped_codex_guidance_agrees_with_shared_identity():
    import live_context
    for phrase in ("desktop assistant", "animated kitten", "not another assistant"):
        assert phrase in codex_call.scoped_guidance()
        assert phrase in live_context.native_compact_identity(live_context.NATIVE_ROUTE)
    assert "animated desktop kitten." not in codex_call.scoped_guidance()

def test_real_hub_state_and_dispatch_codex_window_only_selected(monkeypatch):
    s=dict(settings.DEFAULTS); s['harness']='codex'
    monkeypatch.setattr(settings,'load',lambda:dict(s));monkeypatch.setattr(settings,'servers',lambda:[])
    monkeypatch.setattr(settings,'read_key',lambda *_:"");monkeypatch.setattr(hub.exam,'saved',lambda:{})
    monkeypatch.setattr(hub.private,'load',lambda:None);monkeypatch.setattr(hub,'activity',lambda:[])
    calls=[];h=hub.Hub.__new__(hub.Hub);h.catalog_error='';h.models=[];h.audio_scanned=True;h.engine=None
    h.list=lambda:pytest.fail('native route must not discover OpenCode models')
    h.now=lambda:'codex-native';h.lists=lambda:{};h.testing=None;h.login=None;h.rag=SimpleNamespace(status=lambda:{})
    h.study=SimpleNamespace(state=lambda _:{}) ;h.kitten_appearance_status='';h.audio_choices={};h.audio_status='';h.status='Ready';h.running=lambda:[]
    h.codex_window_status=lambda:calls.append('status') or {'available':True,'reason':'Ready'}
    h.show_window=lambda:calls.append('open') or True
    assert h.state()['codex_window']=={'available':True,'reason':'Ready'};assert calls==['status']
    h.do('window',{});assert calls==['status','open']
    s['harness']='companion';assert not h.state()['codex_window']['available'];assert calls==['status','open']
    with pytest.raises(hub.Refused):h.do('window',{})
    assert calls==['status','open']

def test_program_run_retires_stale_callbacks_before_actual_codex_entry(monkeypatch):
    p=jarvis.Program.__new__(jarvis.Program);p.call=None;p.mode=None;p.watch=lambda:None
    p.show=lambda *_:None;p.dash=p.web=p.dot=SimpleNamespace(close=lambda:None)
    p.hub=SimpleNamespace(changed=threading.Event(),close=lambda:None,show_window=lambda:True,codex_window_status=lambda:{'available':True},best=lambda **_:pytest.fail('wrong engine'))
    alive=iter((True,False));p.alive=lambda:next(alive,False);p.same=lambda:False
    choice={'harness':'codex','codex_folder':'C:/fixture','codex_session':'fresh'}
    monkeypatch.setattr(settings,'load',lambda:choice);monkeypatch.setenv('TINTIN_MARK3_AUDIO_TEST','1')
    monkeypatch.setattr(local_audio,'set_endpoint_preferences',lambda *_:None);monkeypatch.setattr(local_audio,'validate_endpoint_preferences',lambda:None)
    observed=[]
    def enter(program,selected):
        observed.append((program.hub.show_window(),program.hub.codex_window_status()['available'],selected['harness']))
    monkeypatch.setattr(codex_call,'run_call',enter);p.run();assert observed==[(False,False,'codex')]


def test_idle_wake_remains_closed_even_with_a_classifier_asset(monkeypatch):
    import listener
    monkeypatch.setattr(listener,'wake_available',lambda:True)
    monkeypatch.setattr(listener,'calls',lambda:[])
    monkeypatch.setattr(listener,'microphone',lambda *_:pytest.fail('idle mic must stay closed'))
    monkeypatch.setattr(jarvis.private,'load',lambda:None)
    p=jarvis.Program.__new__(jarvis.Program);call=SimpleNamespace(helper=None,rest=lambda:None)
    p.call,p.claude=call,lambda:call;p.loaded={};p.trail=SimpleNamespace(report=lambda *_a,**_k:'');p.hub=SimpleNamespace();p.same=lambda:False
    shown=[];p.show=lambda *a:shown.append(a);p.with_call({'listen':True})
    assert shown==[('muted','Hey TinTin wake unavailable; click to call')]


def test_nemotron_setting_opt_in_and_disappearance_preserves_choice(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,'FILE',tmp_path/'settings.json');h=hub.Hub.__new__(hub.Hub);h.changed=threading.Event()
    assert settings.load()['asr']=='whisper-cuda'
    monkeypatch.setattr(hub,'nemotron_ready',lambda:False)
    with pytest.raises(hub.Refused,match='unavailable'):h.set('asr','nemotron')
    assert settings.load()['asr']=='whisper-cuda' and not h.changed.is_set()
    monkeypatch.setattr(hub,'nemotron_ready',lambda:True);h.set('asr','nemotron')
    assert settings.load()['asr']=='nemotron' and h.changed.is_set();h.changed.clear()
    monkeypatch.setattr(hub,'nemotron_ready',lambda:False);assert settings.load()['asr']=='nemotron'
    h.set('asr','whisper-cuda');assert settings.load()['asr']=='whisper-cuda'
