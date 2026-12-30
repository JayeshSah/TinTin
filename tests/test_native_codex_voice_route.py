"""Mocked native terminal lifecycle and offscreen tile; no CLI, device, model or live UI."""
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import pytest
import native_codex_voice as N
import jarvis as J

class Child:
    pid=12345
    dead=False
    def poll(self): return 0 if self.dead else None

class Fixture:
    def __init__(self):
        self.mode=None; self.call=None; self.loaded={}; self.gave_way=False
        self.hub=SimpleNamespace(changed=threading.Event())
        self.messages=[]
    def same(self): return not self.hub.changed.is_set()
    def show(self,kind,text,**more):self.messages.append((kind,text,more))

@pytest.fixture
def active(monkeypatch):
    p=Fixture(); child=Child(); launches=[]; reveals=[]
    monkeypatch.setattr(N.Codex,'exe',lambda self:'fixture-codex.exe')
    monkeypatch.setattr(N.private,'load',lambda:None)
    monkeypatch.setattr(N.listener,'calls',lambda:[])
    monkeypatch.setattr(N.subprocess,'Popen',lambda args,**kw:launches.append((args,kw)) or child)
    monkeypatch.setattr(N,'reveal',lambda pid:reveals.append(pid) or True)
    mode=N.NativeVoice(p);p.mode=mode
    yield p,mode,child,launches,reveals
    child.dead=True

def test_scope_and_exact_interactive_args():
    assert N.workspace()==N.WORK.resolve()
    args=N.command('codex.exe',N.WORK)
    assert args==['codex.exe','-C',str(N.WORK),'-s','read-only','-a','never','--disable','hooks','--disable','plugins','--disable','apps']
    assert not any(x in args for x in ('exec','resume','fork','/voice'))

def test_start_owner_only_and_terminal_single_writer(active):
    p,m,child,launches,reveals=active
    assert not m.status()['available']
    assert not m.show_window();m.click('tap');m.click('unmute');assert not launches
    assert m.start();assert len(launches)==1 and m.running()
    args,kw=launches[0];assert args==N.command('fixture-codex.exe',N.WORK.resolve())
    assert kw['cwd']==N.WORK.resolve() and kw['creationflags']==N.subprocess.CREATE_NEW_CONSOLE
    assert m.status()['available'];assert p.messages[-1][2]['mic_on'] is False
    assert m.start() and len(launches)==1 and reveals==[child.pid]
    m.click('mute');assert p.messages[-1][2]['native_voice'] is True
    assert '/voice mute' in p.messages[-1][1]
    m.click('hangup');assert '/voice stop' in p.messages[-1][1] and '/quit' in p.messages[-1][1]
    assert m.running() and not child.dead and '/quit' in m.status()['reason']
    child.dead=True;m.tick();assert not m.running() and not m.status()['available']

def test_private_previous_claude_and_route_change_block_start(active,monkeypatch):
    p,m,child,launches,_=active
    monkeypatch.setattr(N.private,'load',lambda:object());assert not m.start()
    monkeypatch.setattr(N.private,'load',lambda:None);monkeypatch.setattr(N.listener,'calls',lambda:[object()]);assert not m.start()
    monkeypatch.setattr(N.listener,'calls',lambda:[]);p.call=SimpleNamespace(opening=True);assert not m.start()
    p.call=None;p.hub.changed.set();assert not m.start();assert not launches

def test_switch_waits_for_exact_child_exit(active):
    p,m,child,launches,_=active;assert m.start()
    stopped=threading.Event(); t=threading.Thread(target=lambda:(m.retire(),stopped.set()),daemon=True)
    t.start()
    try:
        until=time.monotonic()+2
        while not m.retiring and time.monotonic()<until:time.sleep(.01)
        assert m.retiring and not stopped.wait(.1);assert m.running() and len(launches)==1
        assert '/quit' in m.status()['reason']
    finally:child.dead=True;t.join(2)
    assert stopped.is_set() and not m.start() and len(launches)==1

def test_run_call_installs_only_native_callbacks_and_defers_switch(monkeypatch):
    p=Fixture();child=Child();seen=[]
    monkeypatch.setattr(N.Codex,'exe',lambda self:'fixture-codex.exe')
    monkeypatch.setattr(N.private,'load',lambda:None);monkeypatch.setattr(N.listener,'calls',lambda:[])
    monkeypatch.setattr(N.subprocess,'Popen',lambda *a,**kw:seen.append('spawn') or child)
    p.loaded={'voice':'placeholder'}
    t=threading.Thread(target=N.run_call,args=(p,{}),daemon=True);t.start()
    try:
        until=time.monotonic()+2
        while p.mode is None and time.monotonic()<until:time.sleep(.01)
        assert p.mode is not None and not seen and p.loaded=={}
        p.mode.click('start');assert seen==['spawn'] and p.hub.codex_window_status()['available']
        p.hub.changed.set();time.sleep(.25);assert t.is_alive() and p.mode.running()
        assert '/quit' in p.hub.codex_window_status()['reason']
    finally: child.dead=True;p.hub.changed.set();t.join(2)
    assert not t.is_alive() and p.mode is None and not p.hub.show_window()

def test_real_program_watch_native_start_hangup_quit_no_mic_or_kill(active,monkeypatch):
    p,m,child,launches,reveals=active
    q=J.Program.__new__(J.Program);m.program=q;q.mode=m;q.call=None;q.gave_way=q.insists=False;q.over=threading.Event()
    q.call_session_open=False;q.clicks=['start','mute','hangup','quit'];q.show_sign=lambda:None
    q.same=lambda:True;q.publish_mic_activity=lambda _:None;q.web=SimpleNamespace(keep=lambda:pytest.fail('not native'))
    q.hub=SimpleNamespace(show_window=m.show_window,study_tick=lambda:None,tidy=lambda:None)
    q.show=p.show
    loops=[True,False]; seen_quit=[]
    def alive():
        seen_quit.append(q.over.is_set())
        return loops.pop(0) if loops else False
    q.alive=alive
    monkeypatch.setenv('TINTIN_MARK3_AUDIO_TEST','1');monkeypatch.setattr(J.L,'log',lambda *_:None)
    q.watch()
    assert len(launches)==1 and child.poll() is None
    assert seen_quit==[False,False] and not q.call_session_open
    assert any('/voice mute' in x[1] for x in p.messages) and '/quit' in p.messages[-1][1]

def test_offscreen_native_tile_honest_controls(tmp_path,monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    import bubble as B
    app=QApplication.instance() or QApplication([])
    got=[];body=B.ui().Body(lambda e,i:got.append((e,i)),place=tmp_path/'tile.json',still=True,call_tile=True,audio_enabled=True)
    try:
        body.handle({'kind':'muted','native_voice':True,'call_active':True,'mic_on':False,'mute_supported':False})
        assert body.tile_open and body.native_voice and not body.mic_on
        assert ('show','Terminal') in [(x[0],x[1]) for x in body.view['buttons']]
        assert ('hangup','Stop info') in [(x[0],x[1]) for x in body.view['buttons']]
        assert any('Voice in terminal'==x[3] for x in body.view['texts'])
        assert not any('Mic on' in x[3] or 'Mic off' in x[3] for x in body.view['texts'])
        body.tell('hangup');assert got==[('hangup',0)] and body.tile_open and not body.closing_call
        body.handle({'kind':'muted','text':'Use /voice stop and /quit','native_voice':True,'call_active':True,'mic_on':False,'mute_supported':False})
        assert any('Stop in terminal'==x[3] for x in body.view['texts'])
        body.handle({'kind':'call','native_voice':False,'call_active':True,'mic_on':True,'mute_supported':True})
        assert not body.native_voice and body.mic_on
    finally:body.close();body.shadow.close()


def test_real_program_run_routes_native_before_local_audio(monkeypatch):
    p=J.Program.__new__(J.Program); p.call=None;p.mode=None;p.watch=lambda:None
    p.hub=SimpleNamespace(changed=threading.Event(),best=lambda **_:pytest.fail('not OpenCode'),close=lambda:None)
    p.dash=SimpleNamespace(close=lambda:None);p.web=SimpleNamespace(close=lambda:None);p.dot=SimpleNamespace(close=lambda:None)
    rounds=iter((True,False));p.alive=lambda:next(rounds,False)
    monkeypatch.setenv('TINTIN_MARK3_AUDIO_TEST','1')
    monkeypatch.setattr(J.settings,'load',lambda:{'harness':'codex_voice'})
    import local_audio
    monkeypatch.setattr(local_audio,'set_endpoint_preferences',lambda *_:pytest.fail('no local endpoint selection'))
    monkeypatch.setattr(local_audio,'validate_endpoint_preferences',lambda:pytest.fail('no local endpoint validation'))
    called=[];monkeypatch.setattr(N,'run_call',lambda program,choice:called.append((program.hub.active,choice['harness'])))
    p.run()
    assert called==[('codex-native-voice','codex_voice')]


def test_program_show_does_not_claim_native_mic_off(active):
    p,m,child,launches,_=active
    q=J.Program.__new__(J.Program);q.mode=m;q.companion_only=False
    q.hub=SimpleNamespace(status='');events=[];q.dot=SimpleNamespace(show=lambda k,t,**more:events.append((k,t,more)))
    q.show('muted','Native Codex terminal controls voice.')
    assert q.hub.status=='Native Codex terminal controls voice.'
    assert events[0][2]['native_voice'] is True and not events[0][2]['mute_supported']
