import time
from types import SimpleNamespace as NS

import pytest

from audio import ears
import local_commands as lc
from agent import risk
from agent.risk import Element

APPS = [{"Name": n, "AppID": n + "!id"} for n in ("Google Chrome", "Notepad", "Calculator", "Paint", "Notepad++", "Paint 3D", "Uninstall Zoom", "Terminal", "Mute")]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    """Nothing real: no keys, no windows, no programs."""
    done = []
    monkeypatch.setattr(lc, "_apps", {lc.norm(a["Name"]): (a["Name"], a["AppID"]) for a in APPS})
    monkeypatch.setattr(lc, "_read_at", time.monotonic())
    monkeypatch.setattr(lc, "_last", None)
    monkeypatch.setattr(lc, "_start_menu", lambda: APPS)
    monkeypatch.setattr(lc.keys, "press", lambda k: done.append("+".join(k)))
    monkeypatch.setattr(lc, "_media", lambda vk: done.append(vk))
    monkeypatch.setattr(lc, "_show_desktop", lambda: done.append("desktop"))
    monkeypatch.setattr(lc.os, "startfile", lambda p: done.append(p), raising=False)
    monkeypatch.setattr(lc, "folder", lambda n: "X:/OneDrive/" + n)
    monkeypatch.setattr(lc, "foreground", lambda: (5, "chrome.exe", "News"))
    monkeypatch.setattr(lc, "focused", lambda h: Element("page", "document"))
    return done


HANDS = NS(no_window=lambda: risk.Facts(), act=lambda a, v: "opened")

NO = [
    "open downloads and delete the old files", "don't open downloads", "do not open chrome", "open the letter from Anna", "open downloads folder and sort it",
    "open chrome. then close it", "open", "open my", "open anna", "open chrom", "open the calculator", "open uninstall zoom",
    "can you open the file", "open downloads tomorrow", "scroll down and click save", "scroll", "scroll left", "don't scroll down", "close window", "close this tab",
    "close tab", "new window", "delete this", "press enter", "type hello", "paste", "cut", "print", "send it", "send the mail", "copy", "select all",
    "mute", "mute yourself", "unmute the pc", "stop", "quiet", "be quiet", "cancel", "turn off the audio", "what time is it in Tokyo", "what is the date of the meeting",
    "go back to the last email", "go", "louder", "play despacito", "minimise all windows", "shut down the computer", "lock the pc", "again", "a little more",
    "zoom in on the chart", "next", "yes", "",
]


@pytest.mark.parametrize("said", NO)
def test_anything_else_goes_to_the_model(said):
    assert lc.match(said) is None


@pytest.mark.parametrize("said, step", [
    ("Open Google Chrome.", "app"), ("Can you open Notepad++ for me?", "app"), ("please start paint 3d", "app"), ("Open Downloads, please.", "folder"),
    ("could you open my pictures folder", "folder"), ("Scroll down.", "keys"), ("scroll up a little", "keys"), ("scroll to the top", "keys"), ("new tab", "keys"),
    ("Next tab", "keys"), ("reopen closed tab", "keys"), ("go back", "keys"), ("go forward", "keys"), ("zoom in", "keys"), ("zoom out", "keys"), ("reset zoom", "keys"),
    ("page down", "keys"), ("page up", "keys"), ("Volume up!", "media"), ("volume down", "media"), ("mute the sound of the PC", "media"), ("volume off", "media"),
    ("pause the music", "media"), ("next track", "media"), ("previous track", "media"), ("show desktop", "desktop"), ("What time is it?", "time"),
    ("what's today's date", "date"), ("minimise this window", "window"), ("Maximize the window", "window"),
])
def test_commands(said, step):
    assert lc.match(said)["do"] == step


def test_folder_beats_nothing_and_every_folder_is_known():
    assert all(lc.match(f"open {n}") == {"do": "folder", "name": n} for n in lc.FOLDERS)


def test_every_keys_phrase_is_safe_by_the_rules_or_left_to_the_model(monkeypatch):
    for said, combo in lc.KEYS.items():
        assert (lc.match(said) is not None) == lc._safe(combo.split())
    monkeypatch.setattr(risk, "SAFE_HOTKEYS", risk.SAFE_HOTKEYS - {("ctrl", "shift", "tab")})
    assert lc.match("previous tab") is None
    monkeypatch.setattr(risk, "SAFE_HOTKEYS", risk.SAFE_HOTKEYS | {("ctrl", "shift", "tab")})
    assert lc.match("previous tab")["keys"] == ["ctrl", "shift", "tab"]


def test_nothing_of_mine_is_taken_by_jarvis_own_commands():
    said = [*lc.KEYS, *lc.MEDIA, *lc.TIME, *lc.DATE, *lc.DESKTOP, "scroll down", "open downloads", "minimise this window"]
    assert not [s for s in said if ears.sound_command(s) or ears.is_stop(s)]
    assert ears.sound_command("mute")[0] == "mute"


def test_run(fake):
    assert lc.run(lc.match("open downloads"), HANDS) == "Downloads is open."
    assert lc.run(lc.match("open notepad"), HANDS) == "Notepad is open."
    assert lc.run(lc.match("volume up"), HANDS) == "Louder."
    assert lc.run(lc.match("show desktop"), HANDS) == "Here is the desktop."
    assert lc.run(lc.match("new tab"), HANDS) == "Done."
    assert lc.run(lc.match("what time is it"), HANDS).startswith("It is ")
    assert lc.run(lc.match("what day is it"), HANDS).startswith("Today is ")
    assert fake == ["X:/OneDrive/downloads", 0xAF, "desktop", "ctrl+t"]


def test_a_little_more_only_shortly_after_a_scroll_that_worked(fake, monkeypatch):
    step = lc.match("scroll down")
    assert lc.match("a little more") is None  # not run yet
    lc.run(step, HANDS)
    lc.run(lc.match("a little more"), HANDS)
    lc.run(lc.match("again"), HANDS)
    assert fake == ["pagedown"] + ["down"] * 10
    monkeypatch.setattr(lc, "_last", (time.monotonic() - 16, lc._last[1]))
    assert lc.match("again") is None


def test_another_sentence_ends_the_follow_up():
    lc.run(lc.match("scroll up"), HANDS)
    assert lc.match("tell me a joke") is None and lc.match("again") is None


@pytest.mark.parametrize("process, title", [("windowsterminal.exe", "x"), ("code.exe", "x"), ("notepad++.exe", "x"), ("keepassxc.exe", "x"), ("chrome.exe", "Bitwarden"),
                                            ("chrome.exe", "Claude"), ("consent.exe", "x"), ("", "")])
def test_no_keys_into_these_windows(fake, monkeypatch, process, title):
    monkeypatch.setattr(lc, "foreground", lambda: (5, process, title))
    with pytest.raises(lc.Refused): lc.run(lc.match("new tab"), HANDS)
    assert not fake


@pytest.mark.parametrize("el", [Element("", "edit", protected=True), Element("Password", "edit", editable=True)])
def test_no_keys_into_password_fields(fake, monkeypatch, el):
    monkeypatch.setattr(lc, "focused", lambda h: el)
    with pytest.raises(lc.Refused): lc.run(lc.match("page down"), HANDS)
    assert not fake


def test_unknown_focus_or_a_list_of_values_is_refused(fake, monkeypatch):
    monkeypatch.setattr(lc, "focused", lambda h: Element("Country", "combo_box"))
    with pytest.raises(lc.Refused): lc.run(lc.match("scroll down"), HANDS)
    monkeypatch.setattr(lc, "focused", lambda h: 1 / 0)
    with pytest.raises(lc.Refused): lc.run(lc.match("new tab"), HANDS)
    assert not fake


def test_a_step_that_is_not_safe_is_never_done(fake):
    with pytest.raises(lc.Refused): lc.run({"do": "keys", "keys": ["ctrl", "w"], "times": 1}, HANDS)
    with pytest.raises(lc.Refused): lc.run({"do": "app", "name": "Uninstall Zoom", "app_id": "z"}, HANDS)
    assert not fake


def test_matching_is_fast():
    began = time.perf_counter()
    for _ in range(200):
        lc.match("can you open google chrome for me"), lc.match("open the letter from Anna"), lc.match("scroll down")
    assert (time.perf_counter() - began) / 600 < 0.001


def test_the_program_list_is_read_in_the_background(monkeypatch):
    monkeypatch.setattr(lc, "_apps", {})
    monkeypatch.setattr(lc, "_read_at", 0.0)
    lc.warm()
    with lc._reading:
        pass
    assert lc.match("open paint")["app_id"] == "Paint!id"


def test_mark3_exact_named_comet_alias(monkeypatch):
    monkeypatch.setattr(lc, "_apps", {"comet": ("Comet", "Comet")})
    assert lc.match("open comment browser")["app_id"] == "Comet"
    assert lc.match("open the Comet browser")["app_id"] == "Comet"


@pytest.mark.parametrize("said,name", [
    ("Can you open Comet browser and visit a news page?", "Comet"),
    ("Open the comment browser and search for a recipe", "Comet"),
    ('Open Comet browser and search for "recipe"', "Comet"),
    ("Open Comet browser and search for 'recipe'", "Comet"),
    ('Open Comet browser, and search for '+chr(0x201c)+'recipe'+chr(0x201d), "Comet"),
    ("Hey TinTin, open Comet browser to visit a news page.", "Comet"),
    ("Open Google Chrome and search for shoes", "Google Chrome"),
    ("Open Microsoft Edge and visit a recipe site", "Microsoft Edge"),
])
def test_named_browser_compound_opens_only_requested_verified_app(monkeypatch, said, name):
    monkeypatch.setattr(lc, "_apps", {"comet": ("Comet","Comet"),
        "google chrome": ("Google Chrome","Chrome"), "microsoft edge": ("Microsoft Edge","MSEdge")})
    calls=[]
    hands=NS(no_window=lambda: risk.Facts(), act=lambda action,view: calls.append(action))
    step=lc.match(said)
    answer=lc.run(step,hands)
    assert len(calls)==1 and calls[0]["name"]==name
    assert "haven't done the rest" in answer


def test_named_browser_unavailable_and_use_request_do_not_substitute(monkeypatch):
    monkeypatch.setattr(lc, "_apps", {"microsoft edge": ("Microsoft Edge","MSEdge")})
    hands=NS(no_window=lambda: risk.Facts(), act=lambda *_: pytest.fail("no browser should be opened"))
    assert "won't open a different browser" in lc.run(lc.match("open Comet browser"),hands)
    assert "cannot promise to automate it" in lc.run(lc.match("Can you use Comet browser instead of Edge browser?"),hands)
    assert lc.match("don't open Comet browser and visit a news page") is None
    assert lc.match('"open Comet browser"') is None
    assert lc.match('"open Comet browser and search for recipe"') is None
    assert lc.match('open "Comet browser" and search for recipe') is None
    assert lc.match('say "open Comet browser" and visit a news page') is None
    assert "cannot promise to automate it" in lc.run(lc.match('Use Comet browser to search for "recipe"'),hands)
    assert "cannot promise to automate it" in lc.run(lc.match('Use Comet browser instead of Edge browser to search for a recipe'),hands)


@pytest.mark.parametrize("said", ["Can you open Comet browser and visit a news page?",
    'Open Comet browser and search for "recipe"'])
def test_conversation_named_browser_uses_actual_local_dispatch_without_model(monkeypatch,said):
    import test_conversation as tc
    monkeypatch.setattr(lc, "_apps", {"comet": ("Comet","Comet"),
                                       "microsoft edge": ("Microsoft Edge","MSEdge")})
    calls=[]
    hands=NS(no_window=lambda: risk.Facts(), act=lambda action,view: calls.append(action))
    t=tc.make()
    t.local=NS(match=lc.match,run=lc.run,hands=lambda:hands)
    t.engine.say=lambda *_:pytest.fail("a named browser request cannot fall through to model web helper")
    t.turn(said)
    assert len(calls)==1 and calls[0]["app_id"]=="Comet"
    assert t.voice.said==["Comet is open. I haven't done the rest of the request in it."]
