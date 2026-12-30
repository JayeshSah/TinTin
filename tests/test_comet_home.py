"""No-device regression for the exact explicit Comet + YouTube failure."""
from pathlib import Path
from types import SimpleNamespace as NS
from contextlib import contextmanager
import pytest
import local_commands as lc
from agent.risk import Facts, Level, Verdict

URL = "https://www.youtube.com/"
REGISTERED_COMET = lc._comet_executable

@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    seen=[]
    class Lock:
        @contextmanager
        def turn(self, seconds):
            yield
    monkeypatch.setattr(lc, "_lending", lambda: Lock())
    monkeypatch.setattr(lc.private,"load",lambda:None)
    monkeypatch.setattr(lc,"warm",lambda:None)  # disable unrelated background inventory in launch assertions
    exe=tmp_path/"comet.exe"
    monkeypatch.setattr(lc,"_comet_executable",lambda:exe)
    monkeypatch.setattr(lc.subprocess,"Popen",lambda args, **kw: seen.append((args,kw)))
    seen_permit=[]
    monkeypatch.setattr(lc.pc,"permit",lambda key, level, reasons, yes:seen_permit.append((key,level,yes)))
    return NS(seen=seen,permitted=seen_permit,exe=exe,hands=NS(no_window=lambda:Facts(),act=lambda *_:pytest.fail("no second app launch or keys")))

@pytest.mark.parametrize("said",["So, can you open comment browser and open YouTube?", "Open YouTube on Comet browser.", "TinTin, open YouTube in the Comet browser.","Please open Comet and visit YouTube for me.","Open the Comet browser to go to YouTube."])
def test_exact_owner_named_home_is_one_fixed_launch(said,isolate):
    assert lc.match(said)=={"do":"comet_home"}
    reply=lc.run(lc.match(said),isolate.hands)
    assert isolate.seen==[([str(isolate.exe),URL],{"shell":False})]
    assert len(isolate.permitted)==2 and all(level==Level.SAFE and not yes for _,level,yes in isolate.permitted)
    assert "haven't verified" in reply and "asked Comet" in reply

@pytest.mark.parametrize("said",["Don't open YouTube in Comet",'"open YouTube in Comet"', 'say "open YouTube in Comet"',"Open YouTube in Comet and play songs", "Open Comet and visit YouTube then download a file", "Open youtube.com.evil.example in Comet", "Open https://example.com in Comet", "Open YouTube via Edge", "Open Comet and click sign in"])
def test_no_fixed_home_action_for_negated_quoted_other_targets_or_extra_actions(said,isolate):
    step=lc.match(said)
    assert not step or step.get("do")!="comet_home"
    assert isolate.seen==[]

@pytest.mark.parametrize("why",["private","unsafe_app","unsafe_url","missing_install","untrusted_override"])
def test_fail_closed_before_launch(why,isolate,monkeypatch):
    step={"do":"comet_home"}
    if why=="private": monkeypatch.setattr(lc.private,"load",lambda:NS(name="Private",app_id="Other"))
    if why=="unsafe_app": monkeypatch.setattr(lc,"classify",lambda *_:Verdict(Level.RISKY,["test"]))
    if why=="unsafe_url": monkeypatch.setattr(lc,"classify_url",lambda *_:Verdict(Level.RISKY,["test"]))
    if why=="missing_install":
        def missing(): raise lc.Refused("No verified installed Comet.")
        monkeypatch.setattr(lc,"_comet_executable",missing)
    if why=="untrusted_override": step["url"]="https://evil.example/"
    with pytest.raises(lc.Refused): lc.run(step,isolate.hands)
    assert isolate.seen==[] and isolate.permitted==[]

@pytest.mark.parametrize("said",["So, can you open comment browser and open YouTube?","open YouTube on Comet browser"])
def test_actual_managed_conversation_never_sends_this_to_model(said,isolate):
    import test_conversation as tc
    t=tc.make(); t.local=NS(match=lc.match,run=lc.run,hands=lambda:isolate.hands)
    t.engine.say=lambda *_: pytest.fail("must not fall through to provider")
    t.turn(said)
    assert isolate.seen==[([str(isolate.exe),URL],{"shell":False})]
    assert len(t.voice.said)==1 and "asked Comet" in t.voice.said[0]

@pytest.mark.parametrize("scenario",["valid","mismatch","extra_arguments","nonstandard_path","nonstring_registry","absent"])
def test_installed_comet_registration_only(scenario,monkeypatch,tmp_path):
    import winreg
    pf=tmp_path/"Program Files"; exe=pf/"Perplexity"/"Comet"/"Application"/"comet.exe"
    exe.parent.mkdir(parents=True); exe.write_bytes(b"not executable")
    monkeypatch.setenv("ProgramFiles",str(pf)); monkeypatch.delenv("ProgramFiles(x86)",raising=False)
    app=str(exe); client='"'+app+'"'; kind=winreg.REG_SZ
    if scenario=="mismatch": client='"'+str(tmp_path/"other.exe")+'"'
    elif scenario=="extra_arguments": client+=' --evil'
    elif scenario=="nonstandard_path":
        other=tmp_path/"comet.exe"; other.write_bytes(b"no"); app=str(other); client='"'+app+'"'
    elif scenario=="nonstring_registry": kind=winreg.REG_EXPAND_SZ
    class Entry:
        def __init__(self,key): self.key=key
        def __enter__(self): return self
        def __exit__(self,*_): pass
    def openkey(root,key,*args):
        assert root==winreg.HKEY_LOCAL_MACHINE
        if scenario=="absent": raise FileNotFoundError
        return Entry(key)
    def query(h,_): return (app if "App Paths" in h.key else client,kind)
    monkeypatch.setattr(winreg,"OpenKey",openkey); monkeypatch.setattr(winreg,"QueryValueEx",query)
    if scenario=="valid": assert REGISTERED_COMET()==exe
    else:
        with pytest.raises(lc.Refused): REGISTERED_COMET()
