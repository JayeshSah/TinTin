import pytest

import settings as s
from audio.voice import speakable


def test_only_known_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "FILE", tmp_path / "s.json")
    assert s.load()["model"] == s.CALL and s.change(pause=9.0)["pause"] == 4.0 and s.load()["pause"] == 4.0
    assert s.load()["tasks"] == 3 and s.change(tasks=9)["tasks"] == 5 and s.change(tasks=0)["tasks"] == 1 and s.change(tasks=3)
    for bad in ({"x": 1}, {"speak": "yes"}, {"model": 3}):
        with pytest.raises(ValueError): s.change(**bad)
    s.FILE.write_text('{"pictures": "on", "voice": "one"}'); assert s.load()["pictures"] is False and s.load()["voice"] == "one"
    s.FILE.write_text("[]"); assert s.load() == s.DEFAULTS


def test_the_list_of_models_and_files_from_before(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "FILE", tmp_path / "s.json"); s.FILE.write_text('{"model": "a/x"}')
    assert s.load()["brain"] == ["a/x"] and s.load()["eyes"] == []
    assert s.change(model="b/y")["brain"] == ["b/y"]  # replaced, not kept as a stand-in that nobody asked for
    d = s.change(brain=["a/x", "b/y", "c/z"]); assert d["model"] == "a/x" and s.load() == d
    assert s.change(model="c/z")["brain"] == ["c/z", "a/x", "b/y"] and s.change(model="d/n")["brain"] == ["d/n", "a/x", "b/y"]
    for bad in ({"brain": []}, {"brain": "a"}, {"eyes": [3]}, {"eyes": ["a", "a"]}):
        with pytest.raises(ValueError): s.change(**bad)
    s.FILE.write_text('{"brain": [3, "", "a/x", "a/x"], "eyes": "no"}'); assert s.load()["brain"] == ["a/x"] and s.load()["eyes"] == []
    assert s.change(pictures_hour=9999)["pictures_hour"] == 600 and s.change(pictures_hour=0)["pictures_hour"] == 1


def test_invalid_key_refused_before_any_credential_store_access(monkeypatch):
    def no_store(*args,**kwargs): pytest.fail("Offline clean-release tests must never touch Windows Credential Manager")
    monkeypatch.setattr(s.ctypes,"WinDLL",no_store)
    for bad in ("short", "with space inside", "line\nbreak-12345"):
        with pytest.raises(ValueError): s.save_key("fixture", bad)


def test_nothing_unspeakable():
    assert speakable("Saved in `C:/Users/x/Documents/list.txt`.") == "Saved in list.txt in Documents ."
    assert speakable("**Done**\n```py\nx=1\n```\n- see [the page](https://a.b/c)") == "Done see the page"


def test_mark3_openrouter_reuses_legacy_only_after_opt_in(tmp_path, monkeypatch):
    import settings
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    reads = []
    def fake(target):
        reads.append(target)
        return "mock-legacy" if target == "HeyJarvis/openrouter" else ""
    monkeypatch.setattr(settings, "_read_credential", fake)
    assert settings.read_key("openrouter") == ""
    assert reads == ["TinTinMark3/openrouter"]
    settings.change(reuse_jarvis_openrouter=True)
    assert settings.read_key("openrouter") == "mock-legacy"
    assert reads[-2:] == ["TinTinMark3/openrouter", "HeyJarvis/openrouter"]
    assert settings.read_key("nvidia") == ""
    assert reads[-1] == "TinTinMark3/nvidia"
    assert settings._name("openrouter") == "TinTinMark3/openrouter"

def test_mark3_speech_rate_range_and_default(tmp_path,monkeypatch):
    monkeypatch.setattr(s,"FILE",tmp_path/"settings.json")
    assert s.load()["speech_rate"]==1.5
    for rate in (0.8,1.14,1.5,2.0,2.5):
        assert s.change(speech_rate=rate)["speech_rate"]==rate and s.load()["speech_rate"]==rate
    for bad in (0.79,2.51,float("nan"),float("inf"),True,"1.2"):
        with pytest.raises(ValueError):
            s.change(speech_rate=bad)
    assert s.load()["speech_rate"]==2.5
    s.FILE.write_text('{"speech_rate":99.0}')
    assert s.load()["speech_rate"]==1.5
