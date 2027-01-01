"""Speaking with the selected local voice; can be interrupted at any moment."""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import numpy as np

PATHS = re.compile(r"""(?<=')[A-Za-z]:[\\/][^']+(?=')|(?<=")[A-Za-z]:[\\/][^"]+(?=")|\b[A-Za-z]:[\\/][^\s'"|<>;,`]+""")


def short_path(m: re.Match) -> str:
    parts = [p for p in re.split(r"[\\/]", m[0].rstrip(".\\/")) if p]
    return (f"{parts[-1]} in {parts[-2]}" if len(parts) > 2 else parts[-1]) + ("." if m[0].endswith(".") else "")


def speakable(text: str) -> str:
    """No code, long paths, symbols and web addresses that a voice would spell out."""
    text = re.sub(r"```.*?(?:```|$)", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = PATHS.sub(short_path, text)
    text = re.sub(r"https?://(?:www\.)?([^/\s]+)\S*", r"\1", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.M)
    return " ".join(re.sub(r"[*_`#<>|\\]+", " ", text).split())


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?:])\s+(?=\S)", speakable(text)) if s]


class Voice:
    """`hush()` silences everything that was said up to now, also sentences that still wait, but nothing that comes later."""

    def __init__(self, name: str = "aru-female-0", play: Callable | None = None, make: Callable[[str], tuple] | None = None):
        self.make, self.play = make or piper(name), play or speaker
        self.era, self.active, self.error = 0, 0, ""
        self.turn, self.lock = threading.Lock(), threading.Lock()

    def say(self, text: str, wait: bool = True) -> bool:
        """True when everything was really spoken. Without `wait` the answer is always True."""
        era, out = self.era, [False]
        self.last = text
        with self.lock:
            self.active += 1

        def work() -> None:
            from audio.local_audio import audio_event
            try:
                with self.turn:
                    self.phase = "synthesis"
                    self.error = ""
                    try:
                        out[0] = self._say(text, lambda: self.era != era)
                        audio_event("TTS_END",result="spoken" if out[0] else "not_spoken")
                    except Exception as e:  # no loudspeaker: caller knows nobody heard it
                        self.error = f"{type(e).__name__}: {e}"
                        audio_event("TTS_FAILED",stage=self.phase,error_type=type(e).__name__)
            finally:
                with self.lock:
                    self.active -= 1
        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join()
        return out[0] if wait else True

    def _say(self, text: str, cut: Callable[[], bool]) -> bool:
        phrases=sentences(text)
        if not phrases:
            return False
        with ThreadPoolExecutor(1) as pool:  # the next sentence is made while this one plays
            for job in [pool.submit(lambda s=s: None if cut() else self.make(s)) for s in phrases]:
                self.phase = "synthesis"
                sound = job.result()
                if cut() or sound is None:
                    return False
                if len(sound[0]) == 0 or not np.isfinite(sound[0]).all():
                    raise RuntimeError("Voice synthesis returned no usable PCM")
                self.phase = "playback"
                self.play(*sound, cut)
        return not cut()

    def hush(self) -> None:
        self.era += 1

    def speaking(self) -> bool:
        return self.active > 0


def piper(name: str) -> Callable[[str], tuple]:
    """Legacy factory name; the selected local voice is the only one loaded."""
    from audio.local_audio import synthesizer
    make = synthesizer(name)
    make("Hello.")  # prewarm locally, without speaker output
    return make


def speaker(sound: np.ndarray, rate: int, cut: Callable[[], bool]) -> None:
    from audio.local_audio import audio_route, audio_event, resample
    if cut() or len(sound) == 0:
        return
    with audio_route("output") as (sd,device,target_rate):
        data = np.clip(resample(sound, rate, target_rate), -1.0, 1.0)
        if not len(data) or not np.any(data) or not np.isfinite(data).all():
            raise RuntimeError("Voice synthesis returned silent or invalid PCM")
        maximum = int(sd.query_devices(device)["max_output_channels"])
        if maximum < 1:
            raise RuntimeError("Selected audio endpoint has no output channels")
        channels = 2 if maximum >= 2 else 1
        mono = np.rint(data * 32767).astype(np.int16).reshape(-1, 1)
        # Native stereo PCM16 with identical L/R was physically clear; preserve the 50-ms interruptible writes.
        pcm = np.ascontiguousarray(np.repeat(mono, 2, axis=1) if channels == 2 else mono)
        audio_event("OUTPUT_ROUTE",source_rate=rate,rate=target_rate,device_index=device,samples=len(pcm),
                    peak=round(float(np.max(np.abs(data))),4),channels=channels,dtype="int16")
        with sd.OutputStream(device=device, samplerate=target_rate, channels=channels, dtype="int16", latency="high") as out:
            if abs(float(out.samplerate)-target_rate)>.01 or out.channels!=channels or str(out.dtype)!="int16":
                raise RuntimeError("Unexpected negotiated playback format")
            underflows = 0
            block=max(1,target_rate//20)
            for i in range(0,len(pcm),block):
                if cut():
                    out.abort()
                    return
                underflows += bool(out.write(pcm[i:i+block]))
            audio_event("OUTPUT_WRITTEN",samples=len(pcm),rate=target_rate,underflows=underflows,channels=channels,dtype="int16")
            if underflows:
                raise RuntimeError(f"Playback underflow ({underflows} blocks)")
