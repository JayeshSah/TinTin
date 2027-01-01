import threading
import numpy as np
import pytest
from audio import nemotron_local as n

class Native:
    def __init__(self,records):
        self.records=records
        records.append("load")
    def transcribe(self,a,event):
        assert a.dtype==np.float32 and a.ndim==1 and a[0]==-1
        self.records.append("decode")
        return "fixture",{}
    def close(self):self.records.append("close")

def test_reuse_release_reopen():
    records=[]
    r=n.Recognizer(lambda:Native(records))
    x=np.array([-32768,32767],np.int16)
    assert r(x)==r(x)=="fixture"
    assert records==["load","decode","decode"]
    r.release()
    assert records[-1]=="close"
    assert r(x)=="fixture"
    r.release()
    assert records.count("load")==2 and records.count("close")==2

def test_cancel_active_and_no_unsafe_unload():
    started=threading.Event();released=threading.Event();result=[]
    class Slow:
        def transcribe(self,a,event):
            started.set();event.wait(2)
            return "stale",{}
        def close(self):released.set()
    r=n.Recognizer(Slow)
    worker=threading.Thread(target=lambda:result.append(r(np.zeros(4,np.int16))))
    worker.start();assert started.wait(1)
    r.cancel();worker.join(2)
    assert result==[""] and not released.is_set()
    r.release();assert released.is_set()

def test_missing_or_changed_adapter_fails_closed(tmp_path,monkeypatch):
    monkeypatch.setattr(n,"ADAPTER",tmp_path/"missing.py")
    assert not n.available()
    with pytest.raises(RuntimeError,match="unavailable"):n.load()

def test_optional_route_device_off_gate(monkeypatch):
    from audio import local_audio
    monkeypatch.delenv("TINTIN_MARK3_AUDIO_TEST",raising=False)
    with pytest.raises(RuntimeError,match="explicitly approved"):local_audio.recognizer("nemotron")
    monkeypatch.setenv("TINTIN_MARK3_AUDIO_TEST","1")
    monkeypatch.setattr(n,"load",lambda:"mocked recognizer")
    assert local_audio.recognizer("nemotron")=="mocked recognizer"

def test_ears_release_only_on_join():
    from audio import ears
    class Recognize:
        def __init__(self):self.released=0
        def __call__(self,_):return ""
        def release(self):self.released+=1
    r=Recognize()
    e=ears.Ears([],lambda _:0,lambda _:0,r,call_mode=True)
    t=e.start();t.join(2)
    assert e.done.is_set() and r.released==1

def test_ears_release_error_does_not_skip_closed_state():
    from audio import ears
    class Recognize:
        def __call__(self,_):return ""
        def release(self):raise RuntimeError("fixture")
    e=ears.Ears([],lambda _:0,lambda _:0,Recognize(),call_mode=True)
    t=e.start();t.join(2)
    assert e.done.is_set() and "release failed" in e.error
