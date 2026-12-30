"""Simple spoken commands that run at once, without asking a model. Only a whole sentence counts; in doubt the model gets it.

Some phrases are ported from Opensky (https://github.com/saadkamal/opensky), MIT License,
Copyright (c) 2026 Saad Kamal and Opensky contributors. Full text: THIRD_PARTY.md
"""
from __future__ import annotations

import ctypes
import functools
import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import pc
import private
from agent import keys
from agent.hands import Hands, foreground
from agent.lending import Lending, Lent
from agent.risk import IDES, TERMINALS, UAC, Element, Facts, Level, classify, classify_url, vault
from agent.uia import ROLES
from private import norm
from live_context import normalize_quotes, pet_address, quoted

FOLLOW_S, FRESH_S = 15, 600  # "a little more" after a scroll; how long the program list is good
# On top of the rules of agent/risk.py: no keys into these.
EDITORS = {"notepad++.exe", "sublime_text.exe", "code - insiders.exe", "vscodium.exe", "zed.exe", "webstorm64.exe", "clion64.exe", "goland64.exe", "phpstorm64.exe", "rider64.exe",
           "rubymine64.exe", "studio64.exe", "rstudio.exe", "eclipse.exe", "emacs.exe", "gvim.exe", "nvim-qt.exe", "powershell_ise.exe", "tabby.exe", "hyper.exe", "warp.exe", "conemu64.exe", "conemu.exe"}
PICKS = {"combo_box", "slider", "spinner", "radio_button"}  # here the scroll keys would change a value

KEYS = {  # sentence: keys
    **dict.fromkeys(("new tab", "open new tab", "open a new tab"), "ctrl t"),
    **dict.fromkeys(("next tab", "go to the next tab", "switch to the next tab"), "ctrl tab"),
    **dict.fromkeys(("previous tab", "go to the previous tab", "switch to the previous tab"), "ctrl shift tab"),
    **dict.fromkeys(("reopen closed tab", "reopen the closed tab", "reopen the last tab", "reopen the last closed tab"), "ctrl shift t"),
    "go back": "alt left", "go forward": "alt right", "zoom in": "ctrl +", "zoom out": "ctrl -",
    **dict.fromkeys(("reset zoom", "reset the zoom", "zoom reset", "actual size"), "ctrl 0"),
    "page down": "pagedown", "page up": "pageup",
}
VOLUME = {0xAD, 0xAE, 0xAF}
MEDIA = {  # sentence: (virtual key, answer). These go to Windows, no window receives them.
    **dict.fromkeys(("volume up", "turn the volume up", "turn up the volume"), (0xAF, "Louder.")),
    **dict.fromkeys(("volume down", "turn the volume down", "turn down the volume"), (0xAE, "Quieter.")),
    # "mute" alone is for Jarvis himself (ears.py)
    **dict.fromkeys(("volume off", "mute the sound", "mute the sound of the pc", "mute the pc", "mute the computer"), (0xAD, "Sound switched.")),
    **dict.fromkeys(("play pause", "pause the music", "pause the video", "play the music", "resume the music", "resume the video"), (0xB3, "Done.")),
    **dict.fromkeys(("next track", "next song", "skip this song"), (0xB0, "Next track.")),
    **dict.fromkeys(("previous track", "previous song"), (0xB1, "Previous track.")),
}
FOLDERS = {"downloads": "374DE290-123F-4565-9164-39C4925E467B", "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
           "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "music": "4BD8D571-6D19-48D3-BE97-422220080E43", "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC"}
TIME = {"what time is it", "what time is it now", "whats the time", "what is the time"}
DATE = {"what date is it", "what is the date", "whats the date", "what is todays date", "whats todays date", "what day is it", "what day is it today"}
DESKTOP = {"show desktop", "show the desktop", "show my desktop"}

_SCROLL = re.compile(r"scroll (up|down)( a little(?: bit)?| a bit)?(?: more| again)?")
_END = re.compile(r"(?:scroll|go) to the (top|bottom)")
_WINDOW = re.compile(r"(minimi[sz]e|maximi[sz]e) (?:this |the )?window")
_FOLDER = re.compile(rf"open (?:my |the )?({'|'.join(FOLDERS)})(?: folder)?")
_OPEN = re.compile(r"(?:open|start) (.+)")
_POLITE_START = re.compile(r"^(?:(?:please|can you|could you) )+")
_POLITE_END = re.compile(r"(?: (?:please|for me))+$")
# This app's isolated web tool is Edge/Chrome, not the owner's named browser.
# Open exactly the requested installed browser; never silently send a compound
# request to the model's different browser.
_BROWSER_NAMES = {"comet": "comet", "comment": "comet", "chrome": "google chrome",
                  "google chrome": "google chrome", "edge": "microsoft edge",
                  "microsoft edge": "microsoft edge", "firefox": "mozilla firefox",
                  "mozilla firefox": "mozilla firefox"}
_BROWSER = r"(?:the )?(" + "|".join(sorted(_BROWSER_NAMES, key=len, reverse=True)) + r")(?: browser)?"
_NAMED_OPEN = re.compile(r"(?:open|start) " + _BROWSER + r"(?:(?:,? and| to) (.+))?")
_NAMED_USE = re.compile(r"use " + _BROWSER + r"(?: instead of " + _BROWSER + r")?(?: to .+)?")
# Explicit owner request for the fixed, public YouTube homepage in the named
# desktop browser. Never translate this into a generic shell or isolated-web call.
_COMET = r"(?:the )?(?:comet|comment)(?: browser)?"
_YOUTUBE = r"(?:youtube|you tube)(?: (?:home(?:page)?|website))?"
_COMET_HOME = re.compile(r"(?:(?:open|start) " + _COMET + r"(?:,? and| to) (?:open|visit|go to) " + _YOUTUBE
                         + r"|(?:open|visit|go to) " + _YOUTUBE + r" (?:on|in|using|with) " + _COMET + r")")
_YOUTUBE_HOME = "https://www.youtube.com/"



_apps: dict[str, tuple[str, str]] = {}  # spoken name: (name, id)
_read_at, _reading = 0.0, threading.Lock()
_last: tuple[float, dict] | None = None  # the last scroll that worked
_hands: Hands | None = None


class Refused(Exception):
    pass


def _start_menu() -> list[dict]:
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, encoding="utf8", timeout=20, creationflags=0x08000000).stdout
    rows = json.loads(out or "[]")
    return rows if isinstance(rows, list) else [rows]


def _read() -> None:
    global _apps, _read_at
    try:
        found = {norm(x["Name"]): (x["Name"], x["AppID"]) for x in _start_menu()}
        _apps, _read_at = found, time.monotonic()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass  # the model can still open programs
    finally:
        _reading.release()


def warm() -> None:
    """Reads the program list in the background. Never waits."""
    if (not _read_at or time.monotonic() - _read_at > FRESH_S) and _reading.acquire(blocking=False):
        threading.Thread(target=_read, daemon=True).start()


def _safe(combo: list[str]) -> bool:
    return classify({"action": "hotkey", "keys": combo}, Facts(process="app.exe")).level == Level.SAFE


def _keys(combo: str, times: int = 1, **more) -> dict | None:
    return {"do": "keys", "keys": combo.split(), "times": times, **more} if _safe(combo.split()) else None


def _find(text: str) -> dict | None:
    if text in KEYS:
        return _keys(KEYS[text])
    if m := _SCROLL.fullmatch(text):
        way, little = m[1], bool(m[2])
        return _keys(way if little else f"page{way}", 5 if little else 1, scroll=way)
    if m := _END.fullmatch(text):
        return _keys("ctrl home" if m[1] == "top" else "ctrl end", scroll="up" if m[1] == "top" else "down")
    if text in MEDIA:
        return {"do": "media", "vk": MEDIA[text][0], "say": MEDIA[text][1]}
    if text in TIME:
        return {"do": "time"}
    if text in DATE:
        return {"do": "date"}
    if text in DESKTOP:
        return {"do": "desktop"}
    if m := _WINDOW.fullmatch(text):
        return {"do": "window", "how": "minimise" if m[1].startswith("mini") else "maximise"}
    if m := _FOLDER.fullmatch(text):
        return {"do": "folder", "name": m[1]}
    if m := _OPEN.fullmatch(text):
        warm()
        name = "comet" if m[1] in ("comet browser", "comment browser", "the comet browser", "the comment browser") else m[1]
        if hit := _apps.get(name):
            step = {"do": "app", "name": hit[0], "app_id": hit[1]}
            return step if classify({"action": "open_app", **step}, Facts()).level == Level.SAFE else None
    return None


def named_browser(text: str) -> dict | None:
    if m := _NAMED_USE.fullmatch(text):
        return {"do": "browser_notice", "name": _BROWSER_NAMES[m[1]].title(),
                "say": "My automated web tool uses its own browser. I can open the browser you named, but cannot promise to automate it."}
    if not (m := _NAMED_OPEN.fullmatch(text)):
        return None
    name = _BROWSER_NAMES[m[1]]
    warm()
    hit = _apps.get(name) or (_apps.get("firefox") if name == "mozilla firefox" else None)
    if not hit:
        return {"do": "browser_notice", "name": name.title(),
                "say": f"I couldn't verify {name.title()} in the installed app list. I won't open a different browser."}
    step = {"do": "app", "name": hit[0], "app_id": hit[1]}
    if classify({"action": "open_app", **step}, Facts()).level != Level.SAFE:
        return {"do": "browser_notice", "name": hit[0], "say": "That browser needs a question first."}
    if m[2]:
        step["browser_followup"] = True
    return step


def match(said: str) -> dict | None:
    """The step for a sentence that is nothing but a simple command, else None."""
    global _last
    text = _POLITE_END.sub("", _POLITE_START.sub("", norm(pet_address(normalize_quotes(said)))))
    if _last and time.monotonic() - _last[0] < FOLLOW_S:
        if text == "again":
            return dict(_last[1])
        if text in ("a little more", "a bit more", "scroll a little more", "scroll a bit more"):
            way = _last[1]["scroll"]
            return _keys(way, 5, scroll=way)
    # Preserve quotes in the raw browser clause. A quoted whole command or
    # quoted browser identity cannot match; quotes in an unexecuted suffix may.
    raw_browser = " ".join(pet_address(normalize_quotes(said)).lower().split()).rstrip(".!?")
    browser_text = _POLITE_END.sub("", _POLITE_START.sub("", raw_browser))
    # Allow the owner’s observed leading discourse marker only for this exact
    # full-sentence route; quoted, negated or additional actions cannot match.
    home_text = _POLITE_END.sub("", _POLITE_START.sub("", re.sub(r"^(?:so|okay|ok), +", "", raw_browser)))
    step = ({"do": "comet_home"} if not quoted(said) and _COMET_HOME.fullmatch(home_text)
            else named_browser(browser_text))
    if step is None:
        step = _find(text) if not quoted(said) else None
    if not step or "scroll" not in step:
        _last = None  # something else came in between
    return step


def hands() -> Hands:
    global _hands
    _hands = _hands or Hands()
    _hands.only = private.allows
    return _hands


def _focus(uia) -> Element:
    """Only the element that has the keyboard, much faster than reading the window. Runs in the thread of uia."""
    uia._init()
    e = uia.api.GetFocusedElement()
    role = ROLES.get(e.CurrentControlType, "custom")
    return Element(e.CurrentName or "", role, bool(e.CurrentIsPassword), role in ("edit", "combo_box"))


def focused(hands) -> Element:
    return hands.uia._do(_focus, hands.uia)


def _stay(good: bool) -> None:
    if (only := private.load()) and not good:
        raise Refused(f"Private mode is on, I work only in {only.name}.")


def _press(step: dict, hands) -> None:
    """Into the window that the owner has in front now, after the rules have looked at it."""
    hwnd, process, title = foreground()
    if not hwnd or not process:
        raise Refused("I cannot tell which window is in front.")
    _stay(private.allows(hwnd))
    if process in TERMINALS | IDES | EDITORS:
        raise Refused("I press no keys in terminals or code editors.")
    if vault(process, title):
        raise Refused("I press no keys in password managers.")
    try:
        el = focused(hands)
    except Exception:
        raise Refused("I cannot check where the keys would go.") from None
    if el.protected or el.editable and re.search(r"password|passwort|kennwort|passphrase|\bpin\b", el.name, re.I):
        raise Refused("I press no keys in a password field.")
    if "scroll" in step and el.role in PICKS:
        raise Refused("That would change a value, not scroll.")
    verdict = classify({"action": "hotkey", "keys": step["keys"]}, Facts(process, title, focused=el))
    if verdict.level != Level.SAFE:
        raise Refused("I do not press that in this window.")
    for _ in range(step["times"]):
        if foreground()[0] != hwnd:
            raise Refused("Another window came to the front.")
        keys.press(step["keys"])


def folder(name: str) -> str:
    """Where Windows keeps it, also when it was moved to OneDrive."""
    guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(FOLDERS[name]).bytes_le)
    out = ctypes.c_wchar_p()
    error = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
    path = out.value
    ctypes.windll.ole32.CoTaskMemFree(out)
    if error or not path or not os.path.isdir(path):
        raise Refused(f"I cannot find the {name} folder.")
    return path


def _media(vk: int) -> None:
    ctypes.windll.user32.keybd_event(vk, 0, 1, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 3, 0)


def _show_desktop() -> None:
    """Asks the task bar to minimise all. No keys, so nothing can land in a window."""
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    tray = u.FindWindowW("Shell_TrayWnd", None)
    if not tray or not u.PostMessageW(ctypes.c_void_p(tray), 0x111, 419, 0):
        raise Refused("I cannot show the desktop.")


def _size(how: str) -> None:
    hwnd, process, title = foreground()
    if not hwnd or not process or process in UAC or process == "explorer.exe" and title in ("", "Program Manager"):
        raise Refused("There is no window in front.")
    _stay(private.allows(hwnd))
    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 6 if how == "minimise" else 3)


@functools.cache
def _lending() -> Lending:
    """One for the whole program: each one holds four handles of Windows."""
    return Lending()


def _comet_executable() -> Path:
    """Only a matching machine-registered, installed Comet executable, no args.

    Do not execute arbitrary registry commands or user-writable App Paths.
    A per-user or custom installation needs a separate verified mechanism.
    """
    import winreg

    def values(key: str) -> set[str]:
        got = set()
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as h:
                    value, kind = winreg.QueryValueEx(h, "")
                    if kind != winreg.REG_SZ or not isinstance(value, str):
                        raise Refused("Comet's registered executable is not a plain installed path.")
                    got.add(value)
            except OSError:
                continue
        return got

    apps = values(r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\comet.exe")
    clients = values(r"SOFTWARE\Clients\StartMenuInternet\Comet\shell\open\command")
    if len(apps) != 1:
        raise Refused("I couldn't verify the installed Comet executable. I won't open a different browser.")
    raw = next(iter(apps))
    if clients != {'"' + raw + '"'}:
        raise Refused("Comet's browser registration doesn't match its installed executable.")
    path = Path(raw)
    expected = {Path(p) / "Perplexity" / "Comet" / "Application" / "comet.exe"
                for name in ("ProgramFiles", "ProgramFiles(x86)") if (p := os.environ.get(name))}
    try:
        if path not in expected or not path.is_file() or path.resolve(strict=True) != path:
            raise Refused("I couldn't verify a standard installed Comet executable.")
    except OSError:
        raise Refused("I couldn't verify the installed Comet executable.") from None
    return path


def _open_comet_home(hands) -> str:
    path = _comet_executable()
    app = {"action": "open_app", "name": "Comet", "app_id": "Comet"}
    verdict, site = classify(app, hands.no_window()), classify_url(_YOUTUBE_HOME)
    if verdict.level != Level.SAFE or site.level != Level.SAFE:
        raise Refused("Opening Comet or YouTube would need a question first.")
    pc.permit(json.dumps(["open", "Comet"]), verdict.level, verdict.reasons, False)
    pc.permit(json.dumps(["address", "Comet", _YOUTUBE_HOME]), site.level, site.reasons, False)
    try:
        subprocess.Popen([str(path), _YOUTUBE_HOME], shell=False)
    except OSError:
        raise Refused("I couldn't start Comet with YouTube.") from None
    return "I asked Comet to open YouTube. I haven't verified that the page loaded."


def run(step: dict, hands) -> str:
    """Does the step and says so in a very short sentence, or raises with a short reason. What uses the window in front waits until no task is typing."""
    if step["do"] not in ("keys", "app", "folder", "desktop", "window", "comet_home"):
        return _run(step, hands)
    try:
        with _lending().turn(5):
            return _run(step, hands)
    except Lent:
        raise Refused("A task is using the keyboard right now. Please say it again in a moment.") from None


def _run(step: dict, hands) -> str:
    global _last
    do = step["do"]
    if do == "browser_notice":
        return step["say"]
    if only := private.load():  # the song or the desktop belongs to other programs. Keys and window sizes are checked where the window is known
        _stay(do in ("keys", "window", "time", "date") or do == "media" and step["vk"] in VOLUME or do == "app" and step["app_id"] == only.app_id)
    if do == "keys":
        _press(step, hands)
        if "scroll" in step:
            _last = time.monotonic(), dict(step)
        return "Done."
    if do == "comet_home":
        if step != {"do": "comet_home"}:
            raise Refused("That browser action is not the fixed YouTube homepage request.")
        return _open_comet_home(hands)
    if do == "app":
        action = {"action": "open_app", "name": step["name"], "app_id": step["app_id"]}
        verdict = classify(action, hands.no_window())
        if verdict.level != Level.SAFE:  # not through permit: it would note a question that nobody asked
            raise Refused("That program needs a question first.")
        pc.permit(json.dumps(["open", step["app_id"]]), verdict.level, verdict.reasons, False)
        hands.act(action, None)
        return (f"{step['name']} is open. I haven't done the rest of the request in it."
                if step.get("browser_followup") else f"{step['name']} is open.")
    if do == "folder":
        os.startfile(folder(step["name"]))
        return f"{step['name'].title()} is open."
    if do == "media":
        _media(step["vk"])
        return step["say"]
    if do == "desktop":
        _show_desktop()
        return "Here is the desktop."
    if do == "window":
        _size(step["how"])
        return f"Window {step['how']}d."
    now = datetime.now()
    if do == "time":
        return f"It is {now:%H:%M}."
    if do == "date":
        return f"Today is {now:%A}, {now.day} {now:%B %Y}."
    raise Refused("I do not know that step.")
