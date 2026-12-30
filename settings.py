"""The owner's choices, and keys in the Windows credential store. A key is never written to a file or a log and never shown again."""
from __future__ import annotations

import ctypes
import json
import threading
from ctypes import wintypes
from pathlib import Path

FILE = Path(__file__).resolve().parent / "settings.json"
SERVERS = FILE.with_name("servers.json")  # other model servers: name and address, never the key
CALL = "claude-call"  # the fast voice call of Claude Code
# The separate Eyes/model screenshot feature is deferred; preserve old stored settings for rollback.
EYES_ENABLED = False
DEFAULTS = {"setup_seen": False, "setup_suppressed": False, "model": CALL, "listen": False, "pause": 1.0, "voice": "aru-female-0", "speech_rate": 1.5, "asr": "whisper-cuda", "kitten_enabled": True, "kitten_legacy_art": False, "kitten_coat": "Ginger Cream", "kitten_scale": 1.5, "harness": "companion", "codex_folder": "", "codex_session": "fresh", "reuse_jarvis_openrouter": False, "input_device": "", "output_device": "", "speak": True, "pictures": False, "local": True, "tasks": 3,
            "diary": True, "search": False, "keep_days": 90,  # see memory.py
            "study_goal": "", "study_tasks": [], "study_done": [], "study_focus": 25, "study_rest": 5, "study_reminders": False,
            "brain": [CALL], "eyes": [], "pictures_hour": 60}  # see slots.py. `model` is always the first of `brain`
_lock = threading.Lock()


def _names(rows) -> list[str]:
    return list(dict.fromkeys(x for x in rows if isinstance(x, str) and x)) if isinstance(rows, list) else []


def load() -> dict:
    try:
        d = json.loads(FILE.read_text("utf8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    s = {k: d[k] if type(d.get(k)) is type(v) else v for k, v in DEFAULTS.items()}
    # Existing pre-harness settings retain the previous OpenCode default; only a new/empty profile is Companion-only.
    if d and type(d.get("harness")) is not str:
        s["harness"] = "opencode"
    if d and type(d.get("kitten_enabled")) is not bool:
        s["kitten_enabled"] = False
    s["brain"], s["eyes"] = _names(d.get("brain")) or [s["model"]], _names(d.get("eyes"))  # a file from before the lists has only `model`
    s["model"] = s["brain"][0]
    if not 0.8 <= s["speech_rate"] <= 2.5:
        s["speech_rate"] = DEFAULTS["speech_rate"]
    return s


def change(**new) -> dict:
    """Unknown names and wrong types are refused, so the page cannot write anything else."""
    with _lock:
        d = load()
        previous_harness = d["harness"]
        for k, v in new.items():
            if k not in DEFAULTS or type(v) is not type(DEFAULTS[k]):
                raise ValueError(f"not a setting: {k}")
            if isinstance(v, list) and _names(v) != v or k == "brain" and not v:
                raise ValueError(f"not a list of models: {k}")
            if k == "speech_rate" and not 0.8 <= v <= 2.5:
                raise ValueError("Speech speed must be from 0.80 to 2.50 times")
            d[k] = v
        if "model" in new and "brain" not in new:  # chosen before: to the front. Otherwise it takes the first place, so that a model that was only replaced never stands in unasked
            m, row = d["model"], d["brain"]
            d["brain"] = [m, *([x for x in row if x != m] if m in row else row[1:])]
        d["model"] = d["brain"][0]
        d["pictures_hour"] = min(600, max(1, d["pictures_hour"]))
        d["pause"] = min(4.0, max(0.7, d["pause"]))
        d["kitten_scale"] = min(1.5, max(0.5, d["kitten_scale"]))
        if d["harness"] not in ("claude", "codex", "codex_voice", "opencode", "companion") or d["codex_session"] not in ("fresh", "resume"):
            raise ValueError("Unknown harness or session mode")
        if "harness" in new and previous_harness != d["harness"]:
            d["listen"] = False  # switching providers never activates the microphone
        if "harness" in new and d["harness"] == "companion":
            d["listen"] = False
            d["kitten_enabled"] = True  # explicit companion selection; visual launcher gate still applies
        if d["asr"] not in ("whisper-cuda", "voz", "nemotron"):
            raise ValueError("Unknown local recognizer")
        if d["voice"] not in ("aru-female-0", "one", "two", "kokoro-bf_emma"):
            raise ValueError("Unknown local voice")
        d["tasks"] = min(5, max(1, d["tasks"]))  # at the same time
        FILE.write_text(json.dumps(d, indent=1), "utf8")
        return d


def servers() -> list[dict]:
    try:
        d = json.loads(SERVERS.read_text("utf8"))
        return [x for x in d if isinstance(x, dict) and {"id", "name", "url", "models"} <= x.keys()] if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def save_servers(rows: list[dict]) -> None:
    SERVERS.write_text(json.dumps(rows, indent=1), "utf8")


class _Credential(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("type", wintypes.DWORD), ("target", wintypes.LPWSTR), ("comment", wintypes.LPWSTR), ("written", wintypes.FILETIME), ("size", wintypes.DWORD),
                ("blob", ctypes.POINTER(ctypes.c_ubyte)), ("persist", wintypes.DWORD), ("count", wintypes.DWORD), ("attributes", ctypes.c_void_p), ("alias", wintypes.LPWSTR), ("user", wintypes.LPWSTR)]


def _name(maker: str) -> str:
    return f"TinTinMark3/{maker}"


def save_key(maker: str, key: str) -> None:
    raw = key.strip().encode("utf8")
    if not 8 <= len(raw) <= 2000 or any(c < 33 or c > 126 for c in raw):
        raise ValueError("this does not look like a key")
    blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    c = _Credential(type=1, target=_name(maker), size=len(raw), blob=blob, persist=2, user="jarvis")  # 2 = only on this PC
    if not ctypes.WinDLL("advapi32", use_last_error=True).CredWriteW(ctypes.byref(c), 0):
        raise OSError(f"Windows did not store the key ({ctypes.get_last_error()})")


def _read_credential(target: str) -> str:
    a, p = ctypes.WinDLL("advapi32"), ctypes.POINTER(_Credential)()
    if not a.CredReadW(target, 1, 0, ctypes.byref(p)):
        return ""
    try:
        return ctypes.string_at(p.contents.blob, p.contents.size).decode("utf8")
    finally:
        a.CredFree(p)


def read_key(maker: str) -> str:
    value = _read_credential(_name(maker))
    if not value and maker == "openrouter" and load()["reuse_jarvis_openrouter"]:
        return _read_credential("HeyJarvis/openrouter")
    return value


def delete_key(maker: str) -> None:
    ctypes.WinDLL("advapi32").CredDeleteW(_name(maker), 1, 0)
