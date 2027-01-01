"""Small local voice adapters for the existing Jarvis conversation.
No model download, device or native import before an explicitly enabled test.
Model files stay in the existing local stores; only the selected backend loads.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import sys
import sysconfig
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

import numpy as np

HOME = Path.home()
MODEL_HOME = Path(os.environ.get("TINTIN_MODEL_HOME", str(HOME / "TinTinModels")))
FF = Path(os.environ.get("TINTIN_AUDIO_VENV", str(Path(__file__).resolve().parent.parent / ".venv")))
AUDIO_TEST = "TINTIN_MARK3_AUDIO_TEST"
WHISPER_DIR = HOME / ".cache/huggingface/hub/models--Systran--faster-distil-whisper-large-v3/snapshots/c3058b475261292e64a0412df1d2681c06260fab"
PIPER_DIR = MODEL_HOME / "aru"
KOKORO_DIR = MODEL_HOME / "kokoro"
WHISPER_FILES = {
    "config.json": "90C55F775CC4E0BB17293D0BF12F96557A486F20DEA886FABD8E6075A3588B21",
    "model.bin": "B79368E19B6623813609431A6E5EE309A71506701EBC49FD7820E692DEC7C5F5",
    "preprocessor_config.json": "7CCC62C6F2765AF1F3B46C00C9B5894426835A05021C8B9C01EECB6DFB542711",
    "tokenizer.json": "6D8CBD7CD0D8D5815E478DAC67B85A26BBE77C1F5E0C6D76D1CE2ABC0E5F21CA",
    "vocabulary.json": "C69260F2AB26D659B7C398F9A2B2B48ED0DF16C3B47D7326782FD9CBA71690C1",
}
ARU = "en_GB-aru-medium.onnx"
ARU_FILES = {
    ARU: "CBDEEEC713222DC17FB8F52212B62B30B8DDBAA521A6781022ED86A4A136E5BC",
    ARU+".json": "3575C270D9BC0F8B3FE4E9A0190EEF03492A4F35D4DFFE5F1CBD0DE258B6F3C8",
}
KOKORO_FILES = {
    "kokoro.onnx": "6E742170D309016E5891A994E1CE1559C702A2CCD0075E67EF7157974F6406CB",
    "voices.bin": "BCA610B8308E8D99F32E6FE4197E7EC01679264EFED0CAC9140FE9C29F1FBF7D",
}
NORTH = "en_GB-northern_english_male-medium.onnx"
ALAN = "en_GB-alan-medium.onnx"
LEGACY_FILES = {
    NORTH: "41199D55776C142C151E018CF77BEA80CA5F01B7B834F81CD781DF5B751BF2FB",
    NORTH+".json": "0159D481609238E47E31114496D004B86D7B49D1F95A81ADFB6E5FF758D99013",
    ALAN: "149984ff0aedb53d9d5a0051f5ce5d0532bca5237d7a8f16ec624d4d98904dd1",
    ALAN+".json": "7031e69a78c5341023de991664157704abc5c2e1e8068cdf0e91c7338fcfe685",
}
CUDA_DLLS = (
    ("cublasLt64_12.dll", 668673536, "71705a7cf0923f4ab034d0d2620bbfc989ff669ac3d79f868b7a7c597ca559c5"),
    ("cublas64_12.dll", 102518272, "52ce5ba0ec5327d39be6021f0f9362d2ed4d64d7206f9b5afc06398d827b8e82"),
)
_lock = threading.RLock()
_backend = None
_cuda = None


def require_live_audio():
    if os.environ.get(AUDIO_TEST) != "1":
        raise RuntimeError("Mark 3 audio requires an explicitly approved test run")


def _runtime():
    if Path(sys.prefix).resolve() != FF.resolve():
        raise RuntimeError("Use the explicitly configured TinTin audio environment")


def verified(path: Path, digest: str):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest().lower() != digest.lower():
            raise RuntimeError("Local model or dependency changed: " + path.name)
    return path


def model_dir(key, default, files):
    folder = Path(os.environ.get(key, str(default))).resolve(strict=True)
    if not folder.is_dir():
        raise RuntimeError("Selected model folder missing")
    for name, digest in files.items():
        verified(folder / name, digest)
    return folder


def _bind_cuda():
    global _cuda
    with _lock:
        if _cuda is not None:
            return
        from audio._audio_pins import _kernel, _lease, _mapped_path
        site = Path(sysconfig.get_paths()["purelib"]).absolute()
        directories = [site / "nvidia" / part / "bin" for part in ("cublas", "cuda_nvrtc", "cudnn")]
        if not all(d.is_dir() for d in directories):
            raise RuntimeError("Reviewed CUDA libraries are missing")
        dirs = [os.add_dll_directory(str(d)) for d in directories]
        k = _kernel()
        handles = []
        try:
            for name, size, digest in CUDA_DLLS:
                path = directories[0] / name
                if path.resolve(strict=True) != path or k.GetModuleHandleW(name):
                    raise RuntimeError("Unexpected prior CUDA binding: " + name)
                with _lease(k, path, size, digest):
                    h = k.LoadLibraryExW(str(path), None, 0x900)
                    if not h:
                        raise RuntimeError("CUDA binding failed: " + name)
                    handles.append(h)
                    if _mapped_path(k, h) != path:
                        raise RuntimeError("CUDA mapped path differs")
        except BaseException:
            for h in reversed(handles):
                k.FreeLibrary(h)
            for d in dirs:
                d.close()
            raise
        _cuda = (dirs, handles)  # kept alive for the process; no PATH mutation


def recognizer(name):
    require_live_audio()
    _runtime()
    if name == "nemotron":
        from audio.nemotron_local import load
        return load()
    if name == "voz":
        from audio.voz import load
        return load()
    if name not in ("whisper-cuda", "distil-large-v3"):
        raise ValueError("Unknown recognition model")
    folder = model_dir("TINTIN_WHISPER_DIR", WHISPER_DIR, WHISPER_FILES)
    _bind_cuda()
    from faster_whisper import WhisperModel
    import ctranslate2
    if not ctranslate2.get_cuda_device_count():
        raise RuntimeError("Whisper CUDA unavailable; no silent fallback")
    model = WhisperModel(str(folder), device="cuda", compute_type="int8_float16", local_files_only=True)

    def text(sound):
        parts, _ = model.transcribe(np.asarray(sound, np.float32) / 32768,
            language="en", beam_size=1, condition_on_previous_text=False, hotwords="Jarvis, TinTin")
        return " ".join(p.text.strip() for p in parts if p.no_speech_prob < .6 and p.avg_logprob > -1.)
    return text


def _prepare_espeak(espeak):
    """Reuse the reviewed per-instance eSpeak loader: validate copied DLLs too."""
    import ctypes
    import tempfile
    from audio._audio_pins import _kernel, _lease, _mapped_path
    import phonemizer.backend.espeak.api as api
    import kokoro_onnx.tokenizer as tokenizer
    os.environ["PHONEMIZER_ESPEAK_LIBRARY"] = str(espeak)
    audio = Path(tempfile.gettempdir()).resolve(strict=True)
    digest = "646d387acbc7ac2aa45e3625aa00a6835ae5d446ff8b0748298c3900b4dde258"

    class ExactLoader:
        @staticmethod
        def LoadLibrary(name):
            path = Path(name)
            if not path.is_absolute() or path.resolve(strict=True) != path:
                raise RuntimeError("Unexpected eSpeak DLL path")
            if path != espeak and (path.name != "espeak-ng.dll" or path.parent.parent != audio or not path.parent.name.startswith("tmp")):
                raise RuntimeError("Unexpected eSpeak copy location")
            k = _kernel()
            with _lease(k, path, 419328, digest):
                lib = ctypes.CDLL(str(path), winmode=0x900)
                if _mapped_path(k, lib._handle) != path:
                    raise RuntimeError("Unexpected mapped eSpeak DLL")
            return lib

    class ExactCtypes:
        cdll = ExactLoader()
        def __getattr__(self, attr):
            return getattr(ctypes, attr)
    api.ctypes = tokenizer.ctypes = ExactCtypes()


def _speech_rate():
    # Read the saved slider at synthesis time; no model reload or microphone change.
    from settings import load
    return load()["speech_rate"]


def windows_voices():
    # Installed Windows (SAPI) voice names, for the voice list. Empty when PowerShell or SAPI is missing.
    import subprocess
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }; $s.Dispose()")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _windows_voice(voice_name=""):
    # Windows built-in voice (SAPI through PowerShell). Text and voice name go through environment variables, never into the script.
    import subprocess, tempfile, wave, os
    rate = max(-10, min(10, round((_speech_rate() - 1) * 4)))
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"$s.Rate = {rate}; "
              "if ($env:TINTIN_TTS_VOICE) { $s.SelectVoice($env:TINTIN_TTS_VOICE) }; "
              "$s.SetOutputToWaveFile($env:TINTIN_TTS_OUT); "
              "$s.Speak($env:TINTIN_TTS_TEXT); $s.Dispose()")

    def make(text):
        fd, path = tempfile.mkstemp(suffix=".wav")  # one file per sentence: sentences may synthesize in parallel
        os.close(fd)
        try:
            env = dict(os.environ, TINTIN_TTS_OUT=path, TINTIN_TTS_TEXT=text, TINTIN_TTS_VOICE=voice_name)
            subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, check=True, timeout=60)
            with wave.open(path) as w:
                raw = w.readframes(w.getnframes())
                rate_hz = w.getframerate()
                width, chans = w.getsampwidth(), w.getnchannels()
        finally:
            os.remove(path)
        data = np.frombuffer(raw, dtype="<i2" if width == 2 else np.uint8).astype(np.float32)
        if width == 2:
            data = data / 32768.0
        else:
            data = (data - 128.0) / 128.0
        if chans > 1:
            data = data.reshape(-1, chans).mean(axis=1)
        return data, int(rate_hz)
    return make


def synthesizer(name):
    require_live_audio()
    _runtime()
    if name == "windows" or name.startswith("windows:"):
        return _windows_voice(name.split(":", 1)[1] if ":" in name else "")
    if name == "kokoro-bf_emma":
        folder = model_dir("TINTIN_KOKORO_DIR", KOKORO_DIR, KOKORO_FILES)
        # Reuse the reviewed local phonemizer; fail closed if its exact files differ.
        site = Path(sysconfig.get_paths()["purelib"])
        espeak = verified(site/"espeakng_loader/espeak-ng.dll", "646d387acbc7ac2aa45e3625aa00a6835ae5d446ff8b0748298c3900b4dde258")
        verified(site/"phonemizer/backend/espeak/api.py", "51fb4bbd0c49732247a951c9d034969da6cd2591e76c343b8427a59ebc0e28eb")
        verified(site/"kokoro_onnx/tokenizer.py", "fc77a61f5ebb0f09d337bbe66d19984b1d1e96a67ebbd2a8f026b084eaf48dab")
        _prepare_espeak(espeak)
        from kokoro_onnx import Kokoro
        model = Kokoro(str(folder/"kokoro.onnx"), str(folder/"voices.bin"))
        def make(text):
            data, rate = model.create(text, voice="bf_emma", lang="en-gb", speed=_speech_rate())
            return np.asarray(data, np.float32), int(rate)
        return make
    if name == "aru-female-0":
        folder = model_dir("TINTIN_ARU_DIR", PIPER_DIR, ARU_FILES)
        path, speaker_id = folder/ARU, 0
        cfg = json.loads(Path(str(path)+".json").read_bytes())
        if cfg.get("num_speakers") != 12 or cfg.get("speaker_id_map", {}).get("03") != 0 or cfg.get("audio", {}).get("sample_rate") != 22050:
            raise RuntimeError("Unexpected ARU speaker identity")
    elif name in ("one", "two"):
        file = ALAN if name == "one" else NORTH
        folder = model_dir("TINTIN_LEGACY_PIPER_DIR", MODEL_HOME/"voices",
                           {k:v for k,v in LEGACY_FILES.items() if k.startswith(file)})
        path, speaker_id = folder/file, None
    else:
        raise ValueError("Unknown local voice")
    from piper import PiperVoice, SynthesisConfig
    model = PiperVoice.load(str(path), config_path=str(path)+".json")
    def make(text):
        chunks = model.synthesize(text, syn_config=SynthesisConfig(speaker_id=speaker_id, length_scale=1/_speech_rate()))
        parts = list(chunks)
        if not parts:
            return np.empty(0, dtype=np.float32), 22050
        rates = {int(p.sample_rate) for p in parts}
        if len(rates) != 1:
            raise RuntimeError("Unexpected mixed Piper sample rates")
        return np.concatenate([p.audio_float_array for p in parts]).astype(np.float32), rates.pop()
    return make


def audio_backend():
    """Only explicit test mode can initialize the previously reviewed native wrapper."""
    global _backend
    require_live_audio()
    _runtime()
    with _lock:
        if _backend is None:
            from audio._audio_pins import bind_before_initialization, load_pinned_cffi
            from audio._audio_wrapper import prepare_bound_wrapper
            lifetime = ExitStack()
            try:
                handle, _ = lifetime.enter_context(bind_before_initialization())
                backend, lib = prepare_bound_wrapper(handle, load_pinned_cffi)
                backend._lib = lib
                backend._initialize()
                lifetime.callback(backend._terminate)
            except BaseException:
                lifetime.close()
                raise
            atexit.register(lifetime.close)
            _backend = backend
        return _backend


# Device discovery uses the Windows MMDevice metadata only; it never opens a stream.
_preferences = {"input": None, "output": None}
_streams = 0
_inventory = None
_topology = None
_refresh_pending = False
_audio_fault = False


class AudioRefreshPending(RuntimeError):
    """A failed capture needs a fresh backend once all current streams close."""


def request_audio_refresh():
    global _refresh_pending
    with _lock:
        _refresh_pending = True


def mark_audio_fault():
    """Unverified native close: do not activate another device in this process."""
    global _audio_fault
    with _lock:
        _audio_fault = True


def portaudio_codes(error):
    """Bounded numeric PortAudio/host diagnostics only; never raw driver/user strings."""
    args=getattr(error,"args",())
    result={}
    if len(args)>1 and type(args[1]) is int:
        result["pa_code"]=args[1]
    if len(args)>2 and isinstance(args[2],tuple) and len(args[2])>=2:
        if type(args[2][0]) is int:
            result["host_api"]=args[2][0]
        if type(args[2][1]) is int:
            result["host_code"]=args[2][1]
    return result


def audio_failure(stage,error):
    codes=portaudio_codes(error)
    detail=", ".join(f"{key}={value}" for key,value in codes.items())
    return f"Audio {stage} failed ({detail or type(error).__name__})"


def set_endpoint_preferences(input_name="", output_name=""):
    """Application-local preferences. Empty means follow Windows on the next call."""
    if not all(isinstance(n,str) and len(n)<=256 and not any(ord(c)<32 for c in n) for n in (input_name,output_name)):
        raise ValueError("Invalid endpoint name")
    with _lock:
        _preferences.update(input=input_name.strip(),output=output_name.strip())


def _preferred(direction):
    with _lock:
        name = _preferences[direction]
    return (os.environ.get("TINTIN_"+direction.upper()+"_DEVICE","") if name is None else name).strip()


def _eligible(name):
    """Exclude obvious software loopback/streaming endpoints, never assume a brand."""
    n=name.casefold()
    return bool(n.strip()) and not any(x in n for x in ("steam streaming","virtual audio","virtual cable","vb-audio","voicemeeter","cable input","cable output","remote audio","obs virtual"))


def windows_inventory(selected_output=None):
    """Read-only endpoint names/roles; optionally read the selected output master level."""
    import ctypes as C
    import uuid
    if sys.platform!="win32":
        raise RuntimeError("Windows endpoint metadata is unavailable")
    class GUID(C.Structure):
        _fields_=[("data",C.c_ubyte*16)]
    def guid(value):
        return GUID.from_buffer_copy(uuid.UUID(value).bytes_le)
    class Key(C.Structure):
        _fields_=[("fmtid",GUID),("pid",C.c_uint32)]
    class Variant(C.Structure):
        _fields_=[("vt",C.c_ushort),("reserved",C.c_ushort*3),("pointer",C.c_void_p),("more",C.c_void_p)]
    P,H,U=C.c_void_p,C.c_long,C.c_uint32
    PP=C.POINTER(P)
    ole=C.WinDLL("ole32")
    def call(obj,i,restype,*types):
        address=C.cast(obj,C.POINTER(C.POINTER(P))).contents[i]
        return C.WINFUNCTYPE(restype,P,*types)(address)
    def good(rc):
        if rc<0:
            raise OSError("Windows endpoint query failed")
    def release(obj):
        if obj:
            call(obj,2,U)(obj)
    def friendly(dev):
        store=P()
        good(call(dev,4,H,U,PP)(dev,0,C.byref(store)))
        try:
            key=Key(guid("a45c254e-df1c-4efd-8020-67d146a850e0"),14)
            value=Variant()
            good(call(store,5,H,C.POINTER(Key),C.POINTER(Variant))(store,C.byref(key),C.byref(value)))
            try:
                if value.vt!=31 or not value.pointer:
                    raise RuntimeError("Unexpected endpoint name property")
                return C.wstring_at(value.pointer)
            finally:
                ole.PropVariantClear(C.byref(value))
        finally:
            release(store)
    def output_level(dev):
        # IAudioEndpointVolume read methods only; no stream, setters or volume changes.
        target=P()
        try:
            iid=guid("5CDF2C82-841E-4546-9722-0CF74078229A")
            good(call(dev,3,H,C.POINTER(GUID),U,P,PP)(dev,C.byref(iid),23,None,C.byref(target)))
            scalar,muted=C.c_float(),C.c_int()
            good(call(target,9,H,C.POINTER(C.c_float))(target,C.byref(scalar)))
            good(call(target,15,H,C.POINTER(C.c_int))(target,C.byref(muted)))
            return float(scalar.value),bool(muted.value)
        except (OSError,RuntimeError):
            return None  # endpoint metadata may be denied; warning is best-effort
        finally:
            release(target)
    ole.CoInitializeEx.restype=H
    hr=ole.CoInitializeEx(None,0)
    if hr<0 and hr!=-2147417850: # RPC_E_CHANGED_MODE: already initialized in this thread
        good(hr)
    enum=P()
    result={}
    try:
        cls=guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid=guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        ole.CoCreateInstance.restype=H
        good(ole.CoCreateInstance(C.byref(cls),None,1,C.byref(iid),C.byref(enum)))
        for direction,flow in (("output",0),("input",1)):
            collection=P()
            good(call(enum,3,H,U,U,PP)(enum,flow,1,C.byref(collection)))
            names=[]
            selected_level=None
            try:
                count=U()
                good(call(collection,3,H,C.POINTER(U))(collection,C.byref(count)))
                for i in range(count.value):
                    dev=P()
                    good(call(collection,4,H,U,PP)(collection,i,C.byref(dev)))
                    try:
                        name=friendly(dev)
                        if _eligible(name):
                            names.append(name)
                            if direction=="output" and selected_output==name:
                                selected_level=output_level(dev)
                    finally:
                        release(dev)
            finally:
                release(collection)
            roles={}
            for role in (0,1,2):
                dev=P()
                if call(enum,4,H,U,U,PP)(enum,flow,role,C.byref(dev))>=0:
                    try:
                        roles[role]=friendly(dev)
                    finally:
                        release(dev)
            result[direction]={"names":names,"roles":roles}
            if direction=="output" and selected_output is not None:
                result[direction]["selected_level"]=selected_level if names.count(selected_output)==1 else None
    finally:
        release(enum)
        if hr>=0:
            ole.CoUninitialize()
    return result


def selected_output_warning(output_name):
    """Informational Windows mixer warning; never prevents a call or changes audio."""
    if not output_name:
        return ""
    try:
        level=windows_inventory(output_name)["output"].get("selected_level")
        if level is not None and (level[1] or level[0]<=0):
            return "The selected Windows output is muted or at zero volume. Adjust it in Windows Volume Mixer."
    except (OSError,RuntimeError,ValueError,TypeError,KeyError):
        pass
    return ""


def endpoint_choices(direction, inventory=None):
    """JSON-safe choices. UI can query before a call without setting the live audio gate."""
    if direction not in ("input","output"):
        raise ValueError("Invalid audio direction")
    info=(windows_inventory() if inventory is None else inventory)[direction]
    names=info["names"]
    roles=info["roles"]
    return [{"name":n,"rate":None,"hostapi":"Windows WASAPI",
             "is_default":n==roles.get(1),"is_communications_default":n==roles.get(2)}
            for n in sorted(set(names),key=str.casefold)]


class EndpointChoiceRequired(RuntimeError):
    def __init__(self,direction,choices,reason="Select an active audio endpoint"):
        super().__init__(reason)
        self.direction,self.choices=direction,choices


def _family(name):
    """Only pair unambiguous headset/headphone endpoint families."""
    if not name or not re.search(r"headset|headphone|hands[- ]free",name,re.I):
        return ""
    m=re.search(r"\(([^()]*)\)\s*$",name)
    if not m:
        return ""
    family=re.sub(r"\s+(?:hands[- ]free(?:\s+ag audio)?|stereo)$","",m[1].casefold()).strip()
    return family if len(family)>3 and family not in ("headset","headphones","usb audio","bluetooth audio") else ""


def _auto_names(inventory):
    """Favor a matching communications headset, otherwise unanimous Windows role defaults."""
    def role(direction,r):
        part=inventory[direction]
        n=part["roles"].get(r)
        return n if n in part["names"] and part["names"].count(n)==1 else ""
    preferred={d:role(d,1) or role(d,0) for d in ("input","output")}
    ci,co=role("input",2),role("output",2)
    if _family(ci) and _family(ci)==_family(co):
        return {"input":ci,"output":co}
    # If the communications role has only one side of the headset, match its other side.
    for d,other,n in (("input","output",ci),("output","input",co)):
        family=_family(n)
        if not family:
            continue
        partners=[x for x in inventory[other]["names"] if _family(x)==family]
        media=preferred[other]
        if media and media in partners and partners.count(media)==1:
            return {d:n,other:media}
        if len(partners)==1:
            return {d:n,other:partners[0]}
        if partners:
            return {d:n,other:""} # genuinely ambiguous headset: dashboard must choose
    return _safe_defaults(inventory)


def _safe_defaults(inventory):
    """Honor a unanimous, unique Windows default; otherwise ask the owner."""
    result={}
    for d,info in inventory.items():
        roles=info["roles"]
        n=roles.get(0)
        result[d]=n if (n and roles.get(1)==n and roles.get(2)==n
                       and _eligible(n) and info["names"].count(n)==1) else ""
    return result


def _choose_name(direction,info,preferred_name=None,other_name=None):
    if direction not in ("input","output"):
        raise ValueError("Invalid audio direction")
    choices=endpoint_choices(direction,info)
    override=_preferred(direction) if preferred_name is None else preferred_name.strip()
    other="output" if direction=="input" else "input"
    other_override=_preferred(other) if other_name is None else other_name.strip()
    auto=_auto_names(info)
    if other_override:
        family=_family(other_override)
        partners=[n for n in info[direction]["names"] if family and _family(n)==family]
        auto[direction]=partners[0] if len(partners)==1 else _safe_defaults(info)[direction]
    wanted=override or auto[direction]
    if not wanted or not _eligible(wanted):
        raise EndpointChoiceRequired(direction,choices)
    active=[n for n in info[direction]["names"] if n.casefold()==wanted.casefold()]
    if len(active)!=1:
        raise EndpointChoiceRequired(direction,choices,"Requested audio endpoint is unavailable or ambiguous")
    return active[0]


def validate_endpoint_preferences(inventory=None,input_name=None,output_name=None):
    """Resolve both names device-off; explicit arguments inspect settings without changing the route."""
    info=windows_inventory() if inventory is None else inventory
    return {"input":_choose_name("input",info,input_name,output_name),
            "output":_choose_name("output",info,output_name,input_name)}


def endpoint(backend,direction,preferred_name=None,inventory=None):
    """Always use an exact eligible WASAPI endpoint; never silently fall back."""
    info=windows_inventory() if inventory is None else inventory
    wanted=_choose_name(direction,info,preferred_name)
    choices=endpoint_choices(direction,info)
    hosts=backend.query_hostapis()
    found=[(i,d) for i,d in enumerate(backend.query_devices())
           if d["name"].casefold()==wanted.casefold() and d["max_"+direction+"_channels"]>0
           and hosts[d["hostapi"]]["name"].casefold()=="windows wasapi"]
    if len(found)!=1:
        raise EndpointChoiceRequired(direction,choices,"Requested Windows audio endpoint is not uniquely available in WASAPI; reconnect the call")
    i,d=found[0]
    return i,int(round(d["default_samplerate"]))


@contextmanager
def audio_route(direction):
    """Refresh only after all reservations close, including recovery from a same-name WASAPI error."""
    global _streams,_inventory,_topology,_refresh_pending
    with _lock:
        if _audio_fault:
            raise RuntimeError("Previous audio stream closure not verified; refusing another stream")
        backend=audio_backend()
        if backend is _backend:
            if _refresh_pending and _streams:
                raise AudioRefreshPending("Waiting for current TinTin audio stream to close before recovery")
            if not _streams:
                info=windows_inventory()
                signature=tuple((d,tuple(sorted(info[d]["names"]))) for d in ("input","output"))
                if _refresh_pending or (_topology is not None and signature!=_topology):
                    try:
                        backend._terminate()
                        backend._initialize()
                    except backend.PortAudioError as e:
                        _refresh_pending=True
                        audio_event("BACKEND_REFRESH_FAILED",stage="refresh",error_type=type(e).__name__,**portaudio_codes(e))
                        raise RuntimeError(audio_failure("backend refresh",e)) from None
                    _refresh_pending=False
                    audio_event("BACKEND_REFRESH",result="ready")
                _topology,_inventory=signature,info
        # The snapshot remains stable while another stream is active. Mock backends are test-only.
        device,rate=endpoint(backend,direction,inventory=_inventory) if backend is _backend else endpoint(backend,direction)
        _streams+=1
    try:
        yield backend,device,rate
    finally:
        with _lock:
            _streams-=1
            if not _streams:
                _inventory=None


def audio_event(event, **fields):
    """Only bounded event codes/metrics, never speech text or exception messages."""
    if os.environ.get(AUDIO_TEST)!="1":
        return
    try:
        from listener import log
        allowed={"stage","error_type","rate","source_rate","samples","underflows","device_index","result","peak","channels","dtype","pa_code","host_api","host_code"}
        safe={k:v for k,v in fields.items() if k in allowed and isinstance(v,(str,int,float,bool))}
        log("AUDIO "+event+" "+" ".join(f"{k}={v}" for k,v in safe.items()))
    except Exception:
        pass


def resample(samples, source, target):
    """A complete fixed-duration block or a complete sentence; never changes playback speed."""
    x = np.asarray(samples).reshape(-1)
    if not (source>0 and target>0):
        raise ValueError("Invalid audio sample rate")
    if len(x)==0:
        return np.empty(0, np.float32)
    y = x.astype(np.float32)
    n = round(len(y)*target/source)
    if source!=target:
        # Existing SciPy is required for downsampling (anti-aliasing), linear upsampling is adequate for speech.
        if target<source:
            from scipy.signal import resample_poly
            from math import gcd
            common = gcd(source,target)
            y = resample_poly(y,target//common,source//common)
            y = y[:n] if len(y)>=n else np.pad(y,(0,n-len(y)),mode="edge")
        else:
            y = np.interp(np.arange(n)*source/target, np.arange(len(y)), y).astype(np.float32)
    return np.ascontiguousarray(y)
