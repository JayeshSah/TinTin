"""Optional local CPU Nemotron recognizer, backed by the pinned isolated lab.
No downloads, path discovery, microphone access, or default-engine changes.
"""
from pathlib import Path
import hashlib
import os
import threading
import types
import weakref
import numpy as np

LAB=Path(os.environ.get("TINTIN_NEMOTRON_LAB", str(Path.home()/"TinTinModels"/"nemotron")))
ADAPTER=LAB/"voice-ab-nemotron"/"nemotron_adapter.py"
ADAPTER_SHA="a80af19d976e392eb73af5a756e6ff58e61fd08eafa498a0d0ddab5b35325944"
MODEL=LAB/"nemotron-speech-streaming-en-0.6b.q8_0.gguf"
ARCHIVE=LAB/"nemo-speech-0.4.0-windows-x86_64-cpu.zip"
DLL=LAB/"runtime"/"nemo-speech-0.4.0-windows-x86_64-cpu"/"bin"/"nemo_speech_asr_c-3.dll"

def available():
    """Cheap dashboard check. Full archive/model/runtime hashes are checked on load."""
    try:
        return (MODEL.stat().st_size==699872960 and ARCHIVE.stat().st_size==7921002
                and DLL.stat().st_size==61952 and hashlib.sha256(ADAPTER.read_bytes()).hexdigest()==ADAPTER_SHA)
    except OSError:
        return False

def _factory():
    if not available():
        raise RuntimeError("Pinned Nemotron lab unavailable; select Whisper or restore its verified assets")
    source=ADAPTER.read_bytes()
    if hashlib.sha256(source).hexdigest()!=ADAPTER_SHA:
        raise RuntimeError("Pinned Nemotron adapter changed")
    # Execute exact verified bytes; do not modify sys.path or emit bytecode.
    module=types.ModuleType("_tintin_pinned_nemotron")
    module.__file__=str(ADAPTER)
    exec(compile(source,str(ADAPTER),"exec"),module.__dict__)
    return module.NativeASR

class Recognizer:
    """One native model per active capture lifetime; one cancellable stream at a time."""
    def __init__(self,factory):
        self.factory=factory
        self._running=threading.Lock()
        self._state=threading.Lock()
        self._generation=0
        self._event=None
        self._native=None
        self._dispose=None
        self._open()
    def _open(self):
        if self._native is None:
            native=self.factory()
            self._native=native
            self._dispose=weakref.finalize(self,native.close)
            self._dispose.atexit=False  # never unload native code underneath an exiting worker
    def __call__(self,samples):
        raw=np.asarray(samples)
        if raw.ndim!=1 or raw.dtype!=np.int16:
            raise ValueError("Nemotron expects mono 16 kHz signed PCM16")
        if not len(raw):
            return ""
        with self._state:
            generation=self._generation
        with self._running:
            with self._state:
                if generation!=self._generation:
                    return ""
                event=self._event=threading.Event()
            try:
                self._open()
                if event.is_set():
                    return ""
                text,_=self._native.transcribe(np.asarray(raw,np.float32)/32768.0,event)
                return "" if event.is_set() else text
            except InterruptedError:
                return ""
            finally:
                with self._state:
                    self._event=None
    def cancel(self):
        with self._state:
            self._generation+=1
            if self._event is not None:
                self._event.set()
    def release(self):
        """Called only after capture worker join. Cached wrapper may open anew next call."""
        self.cancel()
        with self._running:
            if self._dispose is not None:
                self._dispose()
            self._dispose=self._native=None
def load():
    return Recognizer(_factory())
