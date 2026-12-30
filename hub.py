"""What the dashboard shows and does: makers, their models, sign-ins, keys, tests and settings. No key and no login ever leaves here."""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

import exam
import private
import settings
import slots
from engine import Engine, EngineError
from memory import Memory

HERE = Path(__file__).resolve().parent
ACTIVITY, RESTING = HERE / "activity.json", HERE / "resting.json"
GET_KEY = {"google": "https://aistudio.google.com/apikey", "openrouter": "https://openrouter.ai/keys", "nvidia": "https://build.nvidia.com/settings/api-keys", "anthropic": "https://platform.claude.com/settings/keys",
           "openai": "https://platform.openai.com/api-keys"}
KEYS = {"google": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "nvidia": "NVIDIA_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
# id, name, group, how it is connected, best first choice
MAKERS = [("claude", "Claude", "plan", "call", ""), ("claude-agent", "Claude with the voice on this PC", "plan", "claude", "haiku|sonnet"), ("openai", "OpenAI API", "key", "key", r"mini|luna|terra|gpt"),
          ("google", "Gemini", "key", "key", "flash"), ("openrouter", "OpenRouter", "key", "key", "haiku|flash|mini"), ("nvidia", "NVIDIA", "key", "key", "nemotron.*super-vl|nemotron.*lightning"),
          ("anthropic", "Claude with a key", "key", "key", "haiku|sonnet"),
          ("opencode", "Free models of OpenCode", "free", "none", "flash-free"), ("ollama", "Ollama", "pc", "none", "qwen|gemma")]
HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "google": "generativelanguage.googleapis.com", "openrouter": "openrouter.ai", "nvidia": "integrate.api.nvidia.com", "opencode": "opencode.ai"}
IDLE_S = 300  # with the Claude call the engine is only needed while the dashboard is open


def nemotron_ready() -> bool:
    """Cheap local availability check only; no model, mic, download or provider."""
    try:
        from nemotron_local import available
        return bool(available())
    except (ImportError, OSError):
        return False


class Refused(Exception):
    """Shown to the owner as it is."""


class Hub:
    def __init__(self, make: Callable[[dict, dict], Engine] = lambda keys, more: Engine(keys=keys, settings=more), browse: Callable[[str], object] = webbrowser.open):
        self.make, self.browse = make, browse
        self.engine: Engine | None = None
        self.lock = threading.RLock()
        self.used, self.models, self.seers, self.models_at = 0.0, [], [], 0.0
        self.catalog_attempted, self.catalog_error = False, ""
        self.audio_choices, self.audio_scanned, self.audio_status = {"input": [], "output": []}, False, ""
        self.rest, self.active = slots.Resting(RESTING), ""  # active: who thinks now, that can be a stand-in
        self.testing: dict | None = None
        self.login: dict | None = None
        self.memory = Memory()
        from mark3_rag import Mark3Recall
        self.rag = Mark3Recall()
        from study import Study
        self.study = Study()
        self.study_view: Callable[[dict], object] = lambda _snapshot: None
        self._study_last = None
        self.status, self.changed = "Starting", threading.Event()  # changed: the listener must begin again with the new choice
        self.show_window: Callable[[], bool] = lambda: False
        self.codex_window_status: Callable[[], dict] = lambda: {"available": False, "reason": "Codex call is not ready."}
        self.play: Callable[[str], None] = lambda name: None
        self.kitten_appearance: Callable[[float, str], bool] = lambda scale, coat: False
        self.kitten_action: Callable[[str], bool] = lambda name: False
        self.kitten_appearance_status = "Updates an open kitten; saved for the next launch."
        self.keep_to: Callable[[private.Only | None], None] = private.save
        self.running: Callable[[], list[dict]] = list  # the tasks that run now, see tasks.py
        self.stop_task: Callable[[str], bool] = lambda id_: False

    # --- engine ---------------------------------------------------------------
    def engine_current(self, engine) -> bool:
        process = getattr(engine, "process", None)
        return self.engine is engine and (not hasattr(engine, "process") or process is not None and process.poll() is None)

    def native_voice_route(self, s=None) -> bool:
        choice = settings.load() if s is None else s
        return choice["harness"] == "codex_voice" or getattr(self,"active","") == "codex-native-voice"

    def need(self) -> Engine:
        with self.lock:
            if self.native_voice_route():
                raise Refused("Native Codex voice owns its terminal. Quit it before using OpenCode.")
            if settings.load()["harness"] == "companion":
                raise Refused("Companion only: choose a model backend for conversation or model tasks.")
            self.used = time.monotonic()
            if self.engine is not None and not self.engine_current(self.engine):
                self.engine.stop()
                self.engine = None
                self.models_at = 0.0
            if self.engine is None:
                own = settings.servers()
                keys = {KEYS[m]: k for m in KEYS if (k := settings.read_key(m))} | {variable(s["id"]): settings.read_key(s["id"]) or "none" for s in own}
                self.engine = self.make(keys, {"providers": {s["id"]: {"name": s["name"], "env": [variable(s["id"])], "package": "@opencode/ai/providers/openai-compatible", "settings": {"baseURL": s["url"]},
                                                                      "models": {m: {"name": m} for m in s["models"]}} for s in own}} if own else {}).start()
                self.models_at = 0.0
            return self.engine

    def close(self) -> None:
        with self.lock:
            if self.engine:
                self.engine.stop()
            self.engine = None

    def restart(self) -> None:
        if self.testing:
            raise Refused("A test is running. Please wait until it is done.")
        self.close()
        self.models_at = 0.0
        self.catalog_attempted, self.catalog_error = False, ""
        self.changed.set()

    def tidy(self) -> None:
        if self.engine and self.now() == settings.CALL and not self.testing and not self.login and time.monotonic() - self.used > IDLE_S:
            self.close()

    def refresh_catalog(self) -> None:
        """Explicit retry of local model discovery, not a model test or session restart."""
        if settings.load()["harness"] != "opencode" or self.native_voice_route():
            raise Refused("Select OpenCode and quit a native terminal before refreshing its model list.")
        if self.testing:
            raise Refused("A model compatibility test is running. Please wait until it is done.")
        with self.lock:
            self.models_at = 0.0
            self.catalog_attempted, self.catalog_error = False, ""

    def list(self) -> list[dict]:
        if time.monotonic() - self.models_at > 5:
            chat = [m for m in self.need().models() if m.get("enabled", True) and m.get("type", "chat") == "chat"]
            self.models = [m for m in chat if (m.get("capabilities") or {}).get("tools", True)]
            self.seers = [m for m in chat if "image" in ((m.get("capabilities") or {}).get("input") or [])]
            self.models_at = time.monotonic()
        return self.models

    # --- the two lists ------------------------------------------------------------
    def now(self) -> str:
        s = settings.load()
        if getattr(self,"active","") == "codex-native-voice":
            return "codex-native-voice"
        return "companion" if s["harness"] == "companion" else self.active or s["model"]

    def fits(self, slot: str, model: str) -> bool:
        """May it work at all? Whether it is ready is another question."""
        if settings.load()["harness"] == "companion":
            return False
        if slot == "eyes" and not settings.EYES_ENABLED:
            return False
        if model == settings.CALL:
            return slot == "brain" and not private.load()
        known = {full(m) for m in (self.models if slot == "brain" else self.seers)}  # empty while the engine rests
        if self.models and model not in known:
            return False
        return passed(model) if slot == "brain" else local(model) or settings.load()["pictures"]

    @staticmethod
    def selected_models(slot: str) -> list[str]:
        """Use the explicitly selected model only. Keep old saved priority lists unchanged."""
        saved = settings.load()
        route = saved["harness"]
        if slot == "brain":
            if route == "claude":
                return [settings.CALL]
            # CALL is the saved no-model sentinel when the route is OpenCode.
            return saved[slot][:1] if route == "opencode" and saved["model"] != settings.CALL else []
        return saved[slot] if route == "opencode" and settings.EYES_ENABLED else []

    def best(self, slot: str = "brain", call: bool = True, here: bool = False) -> str:
        """`here`: only a model on this PC."""
        return slots.best(self.selected_models(slot), lambda m: self.fits(slot, m) and (call or m != settings.CALL) and (not here or local(m)), self.rest, time.time())

    def nothing(self, slot: str = "brain") -> str:
        first, end = slots.soonest(self.selected_models(slot), lambda m: self.fits(slot, m), self.rest, time.time())
        return slots.nothing_left(first and self.title(first), end, time.time(), self.rest.sure(first))

    def online(self) -> bool:
        """Asks only makers on the owner's lists, and sends nothing."""
        if settings.load()["harness"] == "companion":
            return False
        hosts = {HOSTS[k] for m in self.selected_models("brain") + self.selected_models("eyes") if (k := slots.maker(m)) in HOSTS}
        for h in hosts:
            try:
                socket.create_connection((h, 443), 2).close()
                return True
            except OSError:
                pass
        return not hosts

    def tired(self, slot: str, model: str, error) -> slots.Trouble | None:
        """Notes a limit or an outage. None: it was an ordinary error. Without internet it is nobody's fault, so nobody rests."""
        t = slots.trouble(error, time.time())
        if t and t.kind == "outage" and not local(model) and not (isinstance(error, dict) and error.get("status")) and not self.online():
            return slots.Trouble("offline", 0)
        if t:
            self.rest.mark(model, t, time.time())
            new = self.best(slot)
            note(model, [slots.changed(self.title(model), t, self.title(new)) if new else f"{self.title(model)} {slots.STATE[t.kind]}. {self.nothing(slot)}"], 0, "Changed")
        return t

    def title(self, model: str) -> str:
        """The name for the owner, short enough to be spoken."""
        if model == settings.CALL:
            return "Claude"
        text = re.sub(r"\s*\(.*?\)", "", next((m.get("name") or "" for m in self.models + self.seers if full(m) == model), "")).strip() or model.split("/")[-1].removesuffix("-free").replace("-", " ")
        return f"Claude {text}" if model.startswith("claude-agent/") and "claude" not in text.lower() else text

    def slot(self, name: str, value: list) -> None:
        """The owner's list in its new order. Being on it is the consent that the data may go to this maker."""
        if name not in ("brain", "eyes") or not isinstance(value, list) or not all(isinstance(m, str) for m in value):
            raise Refused("Unknown list")
        old = settings.load()[name]
        for m in value:
            if m not in old and m != settings.CALL and not (passed(m) if name == "brain" else m in {full(x) for x in self.seers}):
                raise Refused("This model has not passed the test yet." if name == "brain" else "This model cannot see pictures, or it is not connected.")
        if name == "eyes" and settings.CALL in value:
            raise Refused("The Claude call looks for itself, it cannot be the eyes of another model.")
        if name == "brain" and value and not any(self.fits("brain", m) for m in value):
            self.not_private("The Claude call cannot keep to one program.")
        try:
            settings.change(**{name: value})
        except ValueError:
            raise Refused("One model must stay on this list.") from None
        if name == "brain" and (self.now() not in value or self.best() != self.now() and settings.CALL in (self.best(), self.now())):  # who is off the list stops at once. Other changes wait for the next task
            self.changed.set()

    def lists(self) -> dict:
        s, now, known = settings.load(), time.time(), {full(m) for m in self.models + self.seers}

        def row(slot: str, m: str) -> dict:
            end = self.rest.until(m, now)
            state = ("rest" if end else "ready" if self.fits(slot, m) or m == settings.CALL else "away" if known and m not in known else "untested" if slot == "brain" else "off")
            return {"id": m, "name": self.title(m), "maker": of(m), "state": state, "until": slots.clock(end, now) if end else "", "why": slots.STATE.get(self.rest.why(m), "") if end else "", "active": slot == "brain" and m == self.now()}

        def of(m: str) -> str:
            return next((n for i, n, *_ in MAKERS if i == m.split("/")[0]), "") or next((x["name"] for x in settings.servers() if x["id"] == m.split("/")[0]), "") if m != settings.CALL else "Fast voice call"
        more = {"brain": [settings.CALL, *(x for m in self.models if passed(x := full(m)))], "eyes": [full(m) for m in self.seers]}
        return {k: {"rows": [row(k, m) for m in s[k]], "more": [{"id": m, "name": self.title(m), "maker": of(m)} for m in more[k] if m not in s[k]]} for k in ("brain", "eyes")}

    # --- what the page shows ------------------------------------------------------
    def state(self) -> dict:
        s, error, models = settings.load(), self.catalog_error, self.models
        companion = s["harness"] == "companion"
        native_voice = self.native_voice_route(s)
        local_disabled = companion or native_voice
        if not local_disabled and not self.audio_scanned:
            self.refresh_audio()
        # The selected OpenCode catalog is local discovery, not a live conversation.
        # Never retry a failed startup on every dashboard poll.
        if not native_voice and s["harness"] == "opencode" and (not self.catalog_attempted or (self.engine is not None and not self.catalog_error)):
            self.catalog_attempted = True
            try:
                models = self.list()
                self.catalog_error = error = ""
            except EngineError as e:
                self.catalog_error = error = f"The model program does not run: {e}"
        marks, makers = ({} if local_disabled else exam.saved()), []
        models = [] if local_disabled else [m for m in models if marks.get(full(m), {}).get("result") != "unsuitable"]  # tested and not safe for tasks: not offered any more
        for id_, name, group, how, first in ([] if local_disabled else MAKERS + [(x["id"], x["name"], "key", "own", "") for x in settings.servers()]):
            mine = sorted(({"id": f"{id_}/{m['id']}", "name": m.get("name") or m["id"]} for m in models if m["providerID"] == id_), key=lambda m: m["name"])
            for m in mine:
                m["mark"] = marks.get(m["id"])
            tested = [m for m in mine if m["mark"]]
            pick = next((m for m in mine if m["id"] == s["model"]), None) or max(tested, key=lambda m: ({"ready": 2, "limited": 1}.get(m["mark"]["result"], 0), m["mark"]["at"]), default=None)
            pick = pick or next((m for p in first.split("|") if p for m in mine if re.search(p, m["id"], re.I)), None) or (mine[0] if mine else None)
            key = settings.read_key(id_) if how in ("key", "own", "chatgpt") else ""
            makers.append({"id": id_, "name": name, "group": group, "how": how, "connected": how == "call" or bool(mine), "key": key[-4:] if key else "", "models": mine, "pick": pick["id"] if pick else ""})
        only = private.load()
        return {"active": self.now(), "nemotron_available": not local_disabled and nemotron_ready(), "codex_window": self.codex_window_status() if s["harness"] == "codex" or native_voice else {"available": False, "reason": "Codex is not selected."}, "slots": {k: {"rows": [], "more": []} for k in ("brain", "eyes")} if local_disabled else self.lists(), "private": only and {"name": only.name, "title": only.title}, "settings": s, "makers": makers, "tasks": [t.name for t in exam.TASKS], "testing": self.testing, "login": self.login and {k: self.login[k] for k in ("maker", "status", "text")},
                "rag": self.rag.status(), "study": self.study.state(s), "kitten_appearance_status": self.kitten_appearance_status, "audio_devices": {} if local_disabled else self.audio_choices, "audio_status": "Native Codex controls its own audio; TinTin cannot observe microphone state." if native_voice else "No microphone in Companion only." if companion else self.audio_status, "audio_test": not local_disabled and os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1", "status": self.status if native_voice else "No account or AI model needed." if companion else self.status, "error": "" if local_disabled else error, "activity": activity(), "running": self.running()}

    # --- what the page can do --------------------------------------------------------
    def do(self, what: str, data: dict) -> None:
        if what == "slot":
            raise Refused("Priority lists are disabled. Use the Models page to choose one model.")
        if self.native_voice_route():
            if what not in ("set", "study", "kitten", "window", "everywhere", "rag_disable", "forget_memory"):
                raise Refused("Native Codex voice uses its own terminal controls; quit it before choosing local model/audio tools.")
        elif settings.load()["harness"] == "companion" and what not in ("set", "study", "kitten", "private", "everywhere", "rag_disable", "forget_memory"):
            raise Refused("Companion only: choose a model backend for this action.")
        action = {"use": self.use, "test": self.test, "key": self.key, "server": self.server, "key_page": self.key_page, "forget": self.forget, "sign_in": self.sign_in, "set": self.set, "slot": self.slot, "window": self.window, "play": self.hear, "forget_memory": self.forget_memory,
                  "private": self.private, "everywhere": self.everywhere, "stop_task": self.stop_one, "rag_index": self.rag_index, "rag_disable": self.rag_disable, "refresh_audio": self.refresh_audio, "refresh_catalog": self.refresh_catalog, "study": self.study_action, "kitten": self.kitten_command}.get(what)
        if not action:
            raise Refused("Unknown action")
        action(**{k: v for k, v in data.items() if k in ("model", "maker", "key", "name", "value", "url")})

    def use(self, model: str) -> None:
        if model != settings.CALL and not passed(model):
            raise Refused("This model has not passed the test yet.")
        if model == settings.CALL:
            self.not_private("The Claude call cannot keep to one program.")
        self.rest.clear(model)  # the owner wants to try it
        # A dashboard model choice is explicit; API/free/local models use OpenCode.
        # Do not silently leave a native subscription selected after choosing a model.
        route = "claude" if model == settings.CALL else "opencode"
        switch = settings.load()["harness"] != route
        settings.change(model=model, harness=route)
        if switch:
            self.rag.disable()
            self.catalog_attempted, self.catalog_error = False, ""
        self.changed.set()

    def private(self, name: str) -> None:
        if self.now() == settings.CALL:
            raise Refused("Private mode does not work in a Claude call. Choose another model first.")
        try:
            self.keep_to(private.find(*private.names(private.norm(name))))
        except private.Unclear as e:
            raise Refused(str(e)) from None

    def stop_one(self, value: str) -> None:
        if not self.stop_task(str(value)):
            raise Refused("This task is over already.")

    def everywhere(self) -> None:
        self.keep_to(None)

    @staticmethod
    def not_private(why: str) -> None:
        if private.load():
            raise Refused(f"{why} End private mode first, on the Safety page.")

    def refresh_audio(self) -> None:
        from local_audio import endpoint_choices, selected_output_warning, validate_endpoint_preferences
        self.audio_scanned = True
        try:
            self.audio_choices = {d: endpoint_choices(d) for d in ("input", "output")}
            self.audio_status = "Choose an input or output if Auto reports multiple devices."
        except Exception as e:
            self.audio_choices = {"input": [], "output": []}
            self.audio_status = f"Audio devices could not be listed ({type(e).__name__})."
            return
        try:  # informational only; inaccessible level metadata must never hide device choices
            s=settings.load()
            selected=s["output_device"]
            if not selected:
                selected=validate_endpoint_preferences(input_name=s["input_device"],output_name="")["output"]
            if selected in {d["name"] for d in self.audio_choices["output"]}:
                warning=selected_output_warning(selected)
                if warning:
                    self.audio_status=warning
        except Exception:
            pass

    def set(self, name: str, value) -> None:
        if self.native_voice_route() and name in ("asr", "voice", "input_device", "output_device", "listen", "local", "speak", "pause", "speech_rate", "reuse_jarvis_openrouter", "codex_folder", "codex_session"):
            raise Refused("Quit native Codex voice before changing local audio or local Codex settings.")
        if settings.load()["harness"] == "companion" and name == "reuse_jarvis_openrouter":
            raise Refused("Choose OpenCode before changing model account reuse.")
        if name == "reuse_jarvis_openrouter" and self.testing:
            raise Refused("Wait for the current model test before changing legacy key reuse.")
        if name == "harness" and value in ("companion", "codex_voice") and (self.testing or self.login and self.login.get("status") == "pending"):
            raise Refused("Wait for the current model test or sign-in to finish before switching.")
        if isinstance(name, str) and name.startswith("study_"):
            raise Refused("Use the Study page to change study settings.")
        if name in ("input_device", "output_device") and value:
            self.refresh_audio()
            direction = name.split("_")[0]
            if not isinstance(value, str) or value not in {d["name"] for d in self.audio_choices[direction]}:
                raise Refused("Choose an available device or Auto; refresh the device list if needed.")
        if name == "asr" and value == "nemotron" and not nemotron_ready():
            raise Refused("Nemotron local files are unavailable. Choose Whisper or Voz.")
        if name in ("model", "brain", "eyes"):
            raise Refused("Models are chosen on the Models page")
        if name in ("pictures", "pictures_hour") and not settings.EYES_ENABLED:
            raise Refused("Window picture sharing is disabled in this version.")
        if name == "pause" and isinstance(value, (int, float)):
            value = float(value)
        if name in ("speech_rate", "kitten_scale") and type(value) in (int,float):
            value = float(value)
        try:
            if name in ("kitten_scale", "kitten_coat"):
                from kitten.pet import appearance
                appearance({**settings.load(), name: value})
            saved = settings.change(**{name: value})
        except ValueError as e:
            raise Refused(str(e)) from None
        if name in ("kitten_scale", "kitten_coat"):
            queued = self.kitten_appearance(saved["kitten_scale"], saved["kitten_coat"])
            self.kitten_appearance_status = "Update sent to the open kitten." if queued else "Saved; applies the next time the kitten opens."
            return  # purely visual; never restart the current call
        if name in ("input_device", "output_device"):
            self.audio_scanned = False  # next dashboard state refreshes the selected level once
        if name == "harness":
            self.changed.set()
            self.rag.disable()
            self.catalog_attempted, self.catalog_error = False, ""
        if name == "reuse_jarvis_openrouter":
            self.restart()
            if value:
                if not settings.read_key("openrouter"):
                    raise Refused("No saved Jarvis OpenRouter key found. You can enter one for Mark 3.")
                try:
                    self.list()
                except EngineError:
                    raise Refused("OpenRouter reuse enabled, but the local OpenCode service could not start. Reopen Mark 3 from its local launcher.") from None
        if name not in ("setup_seen", "setup_suppressed", "diary", "search", "keep_days", "pictures_hour", "tasks", "speech_rate"):  # these are read for every task
            self.changed.set()

    def study_tick(self) -> None:
        """One frame per changed second/state, also while the dashboard is closed."""
        snapshot = self.study.timer_state()
        if snapshot != self._study_last:
            self.study_view(snapshot)
            self._study_last = snapshot

    def kitten_command(self, name: str) -> None:
        if name not in ("stroll", "recall", "idle"):
            raise Refused("Unknown visual kitten command.")
        if not self.kitten_action(name):
            raise Refused("Kitten is not open. Enable the kitten and reopen TinTin using the local launcher.")

    def study_action(self, name: str, value=None) -> None:
        try:
            self.study.action(name, value)
        except (ValueError, TypeError) as e:
            raise Refused(str(e)) from None

    def rag_disable(self) -> None:
        self.changed.set()
        self.rag.disable()

    def rag_index(self, name: str, value: bool = False, model: str = "") -> None:
        if not isinstance(name, str) or type(value) is not bool:
            raise Refused("Choose a folder explicitly")
        if value and (not isinstance(model, str) or not model or model != self.now()):
            raise Refused("Active model changed; approve the new destination explicitly")
        model = model if value else ""
        if model == settings.CALL:
            raise Refused("Document context is not connected to the native Claude call")
        if private.load():
            raise Refused("End restricted-program mode before selecting documents")
        try:
            self.changed.set()
            self.rag.approve_and_index(name, model=model, owner_confirmed=True)
        except (ValueError, OSError, PermissionError) as e:
            raise Refused(str(e)) from None

    def forget_memory(self) -> None:
        if not self.memory.forget():
            raise Refused("The memory is in use. Please try again.")

    def key(self, maker: str, key: str) -> None:
        if maker not in KEYS:
            raise Refused("This maker needs no key")
        try:
            settings.save_key(maker, key)
        except (ValueError, OSError) as e:
            raise Refused(str(e)) from None
        self.rest.clear(of=maker)
        self.restart()
        # Saving a key is an explicit request to discover its models, even with audio off.
        try:
            self.list()
        except EngineError:
            raise Refused("Key saved. The local OpenCode model service could not start; reopen Mark 3 from its local launcher and retry.") from None

    def key_page(self, maker: str) -> None:
        if maker in GET_KEY:
            self.browse(GET_KEY[maker])

    def forget(self, maker: str) -> None:
        own = settings.servers()
        if maker in KEYS or maker in {s["id"] for s in own}:
            if self.testing:
                raise Refused("Wait for the current model test before removing a provider.")
            saved = settings.load()
            left = {k: [m for m in saved[k] if not m.startswith(maker + "/")] for k in ("brain", "eyes")}
            selected_removed = saved["model"].startswith(maker + "/")
            if selected_removed:
                # Preserve other legacy rows without silently promoting any of them.
                left["brain"] = [settings.CALL, *[m for m in left["brain"] if m != settings.CALL]]
                if saved["harness"] == "opencode":
                    left["listen"] = False
            else:
                left["brain"] = left["brain"] or [settings.CALL]
                if not any(self.fits("brain", m) for m in left["brain"]):
                    self.not_private("The Claude call cannot keep to one program.")
            if maker == "openrouter":
                settings.change(reuse_jarvis_openrouter=False)
            settings.delete_key(maker)
            settings.save_servers([s for s in own if s["id"] != maker])
            settings.change(**left)
            self.rest.clear(of=maker)
            self.restart()

    def server(self, name: str, url: str, key: str = "") -> None:
        """Any other address that speaks the usual OpenAI format: LM Studio, vLLM, a company server, another maker."""
        name, url = " ".join(name.split())[:40], url.strip().rstrip("/")
        if not name:
            raise Refused("Please give the server a name.")
        if not re.fullmatch(r"https://[\w.-]+(?::\d+)?(?:/[\w./-]*)?|http://(?:localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(?::\d+)?(?:/[\w./-]*)?", url):
            raise Refused("The address must start with https://, or with http:// for a server on this PC or in your home network.")
        try:
            found = models_of(url, key.strip())
        except Exception as e:
            raise Refused(f"No model list came from {url}/models ({type(e).__name__}). Check the address and the key. Many addresses end in /v1.") from None
        if not found:
            raise Refused("The server answers but offers no models.")
        id_ = "own-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "server")
        if key.strip():
            try:
                settings.save_key(id_, key)
            except (ValueError, OSError) as e:
                raise Refused(str(e)) from None
        settings.save_servers([s for s in settings.servers() if s["id"] != id_] + [{"id": id_, "name": name, "url": url, "models": found[:300]}])
        self.restart()

    def window(self) -> None:
        if not self.show_window():
            raise Refused("No command window is open right now.")

    def hear(self, value: str) -> None:
        threading.Thread(target=self.play, args=(str(value),), daemon=True).start()

    def test(self, model: str) -> None:
        if self.testing and not self.testing.get("over"):
            raise Refused("Another test is still running.")
        if model not in {f"{m['providerID']}/{m['id']}" for m in self.list()}:
            raise Refused("This model is not connected.")
        self.not_private("The test uses files and the Calculator.")
        mine = self.testing = {"model": model, "done": {}, "over": False}

        def work() -> None:
            try:
                r = exam.run(self.need(), model, local(model), lambda task, good, note: mine["done"].__setitem__(task, good))
                exam.save(model, r)
                if r["result"] in ("ready", "limited"):
                    self.rest.clear(model)
            except Exception as e:
                mine["error"] = f"The test stopped: {type(e).__name__}"
            finally:
                mine["over"], self.testing = True, None
        threading.Thread(target=work, daemon=True).start()

    def sign_in(self, maker: str) -> None:
        """The maker's own page or program does the sign-in. Jarvis only learns whether it worked."""
        try:
            e = self.need()
        except EngineError:
            raise Refused("The local OpenCode service could not start. Reopen Mark 3 from its local launcher; no sign-in happened.") from None
        self.rest.clear(of=maker)
        if maker == "claude-agent":
            try:
                e.call("POST", "/api/integration/claude-agent/connect/external", {"methodID": "claude-login"}, timeout=30)
            except EngineError:
                raise Refused("Claude Code is not signed in. Open Claude Code once and sign in there.") from None
            self.models_at = 0.0
            return
        if maker != "openai":
            raise Refused("This maker has no sign-in, use a key")
        a = e.call("POST", "/api/integration/openai/connect/oauth", {"methodID": "chatgpt-token-sharing"}, timeout=30)
        if not re.match(r"https://(?:[\w-]+\.)*(?:openai|chatgpt)\.com/", a["url"]):
            raise Refused("The sign-in address does not belong to OpenAI, so I did not open it.")
        mine = self.login = {"maker": maker, "status": "pending", "text": a.get("instructions") or "Please finish the sign-in in your browser."}
        self.browse(a["url"])

        def follow() -> None:
            end = time.monotonic() + 600
            while time.monotonic() < end and self.login is mine and mine["status"] == "pending":
                time.sleep(2)
                try:
                    r = e.call("GET", f"/api/integration/openai/connect/oauth/{a['attemptID']}")
                except EngineError:
                    break
                mine["status"] = r["status"]
                mine["text"] = {"complete": "Signed in", "expired": "The sign-in took too long. Please try again."}.get(r["status"], str(r.get("message") or mine["text"])[:200])
            self.models_at = 0.0
            if self.login is mine and mine["status"] in ("complete", "pending"):
                self.login = None
        threading.Thread(target=follow, daemon=True).start()


def full(m: dict) -> str:
    return f"{m['providerID']}/{m['id']}"


def local(model: str) -> bool:
    return model.startswith("ollama/")


def passed(model: str) -> bool:
    return exam.saved().get(model, {}).get("result") in ("ready", "limited")


def variable(maker: str) -> str:
    return "JARVIS_" + re.sub(r"\W", "_", maker).upper() + "_API_KEY"


def models_of(url: str, key: str) -> list[str]:
    class Stay(urllib.request.HTTPRedirectHandler):  # a redirect could carry the key to another address
        def redirect_request(self, *_):
            return None
    r = urllib.request.Request(url + "/models", headers={"User-Agent": "Jarvis", **({"Authorization": "Bearer " + key} if key else {})})
    with urllib.request.build_opener(Stay).open(r, timeout=10) as a:
        rows = json.loads(a.read(5_000_000))
    return sorted({str(m["id"]) for m in (rows.get("data") if isinstance(rows, dict) else rows) if isinstance(m, dict) and m.get("id")})


# --- activity: what was done, never what was said -------------------------------------
def activity() -> list[dict]:
    try:
        d = json.loads(ACTIVITY.read_text("utf8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


_noting = threading.Lock()  # several tasks can end at the same moment


def note(model: str, steps: list[str], seconds: float, end: str) -> None:
    row = {"at": time.strftime("%Y-%m-%d %H:%M"), "model": model, "steps": steps[:6], "count": len(steps), "seconds": round(seconds), "end": end}
    with _noting:
        ACTIVITY.write_text(json.dumps([row, *activity()][:100], indent=1), "utf8")
