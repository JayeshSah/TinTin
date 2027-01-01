import pytest
import listener
from audio import ears

def test_missing_tintin_classifier_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(listener, "WAKE_MODEL", tmp_path/"hey_tintin.onnx")
    assert not listener.wake_available()
    with pytest.raises(RuntimeError, match="wake model unavailable"):
        listener.detector()
    with pytest.raises(RuntimeError, match="wake model unavailable"):
        ears.wake_word()

def test_native_call_does_not_open_mic_without_classifier(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import tintin as jarvis
    monkeypatch.setattr(listener, "WAKE_MODEL", tmp_path/"hey_tintin.onnx")
    monkeypatch.setattr(listener, "calls", lambda: [])
    monkeypatch.setattr(listener, "microphone", lambda *_: pytest.fail("mic must remain closed"))
    monkeypatch.setattr(jarvis.private, "load", lambda: None)
    p = jarvis.Program.__new__(jarvis.Program)
    call = SimpleNamespace(helper=None, rest=lambda:None)
    p.call, p.claude = call, lambda:call
    p.loaded = {}
    p.trail = SimpleNamespace(report=lambda *_a, **_kw:"")
    p.hub = SimpleNamespace()
    p.same = lambda:False
    shown = []
    p.show = lambda *a:shown.append(a)
    p.with_call({"listen":True})
    assert shown == [("muted", "Hey TinTin wake unavailable; click to call")]
