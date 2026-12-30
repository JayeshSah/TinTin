"""Speech to text with Voz, through the Desert Ant command line program that is already on this PC.

Every program and model file must match its pinned SHA-256 (voz_manifest.json, taken from the official release zip), and no other file may
lie beside the program. Nothing is downloaded. The sound lies in a temporary file only while the program reads it. No words are logged."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

RATE = 16000
LIMIT_S = 8.0  # plus the length of the sound; below the limit of recognisers.py, so that no program is left behind
MANIFEST = Path(__file__).resolve().parent / "voz_manifest.json"
CLI_DIR = Path(os.environ.get("TINTIN_VOZ_CLI_DIR", str(Path.home() / "TinTinModels/voz/cli")))  # existing staged CLI; no download
WEIGHTS_DIR = Path(os.environ.get("TINTIN_VOZ_WEIGHTS_DIR", str(Path.home() / ".cache/desert-ant-models/desert-ant-labs/voz/v0.7.0")))
MANIFEST_SHA256 = "f60bdcabd948847ca27e87ce15d3ee7298c1ef4235d4cb01bb4171f03c5edab4"  # an edited list of pins is refused
NOTES = (".dal-meta/manifest", ".dal-meta/stamps")  # the program writes these beside the model
KEEP = ("SystemRoot", "SystemDrive", "windir", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")


class NotVerified(Exception):
    pass


def _manifest() -> dict:
    data = MANIFEST.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != MANIFEST_SHA256:
        raise NotVerified("the list of pinned files was changed")
    return json.loads(data)


def _files(manifest: dict) -> list[tuple[Path, int, str]]:
    return [(root / name, size, digest) for root, key in ((CLI_DIR, "cli"), (WEIGHTS_DIR, "weights")) for name, (size, digest) in manifest[key].items()]


def _stamp(manifest: dict) -> list:
    """Sizes and change times of all files. No other file may lie beside them; the program's own notes (.dal-meta) are left alone."""
    for root, key in ((CLI_DIR, "cli"), (WEIGHTS_DIR, "weights")):
        there = sorted(n for p in root.rglob("*") if p.is_file() and (n := p.relative_to(root).as_posix()) not in NOTES)
        if there != sorted(manifest[key]):
            raise NotVerified("there are other files than the pinned ones")
    return [(s.st_size, s.st_mtime_ns) for s in (path.stat() for path, _, _ in _files(manifest))]


def present() -> bool:
    """Cheap, for the dashboard: are all files there with the right size. The real check is in load()."""
    try:
        return all(path.stat().st_size == size for path, size, _ in _files(_manifest()))
    except (OSError, ValueError, KeyError, NotVerified):
        return False


def _verify() -> tuple[dict, list]:
    try:
        manifest = _manifest()
        stamp = _stamp(manifest)
        for path, size, digest in _files(manifest):
            with path.open("rb") as f:
                if path.stat().st_size != size or hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise NotVerified("a file differs from the official release")
    except (OSError, ValueError, KeyError):
        raise NotVerified("a file is missing or unreadable") from None
    return manifest, stamp


def load() -> Callable[[np.ndarray], str]:
    _sweep()
    manifest, stamp = _verify()
    env = {k: os.environ[k] for k in KEEP if k in os.environ}  # no keys or tokens of this PC
    env.update(DAL_CACHE_DIR=str(WEIGHTS_DIR.parents[2]), HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9", PATH=str(CLI_DIR))
    running: dict = {}  # process -> cancelled
    lock = threading.Lock()
    ended = [0]  # counts the calls of cancel()

    def text(sound: np.ndarray) -> str:
        began = ended[0]
        try:
            if _stamp(manifest) != stamp:
                raise NotVerified("a file changed since it was checked")
        except OSError:
            raise NotVerified("a file is gone") from None
        with tempfile.TemporaryDirectory(prefix="tintin-mark3-voz-") as folder:
            path = os.path.join(folder, "sound.wav")
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes(np.asarray(sound, np.int16).tobytes())
            with lock:
                if ended[0] != began:
                    return ""
                proc = subprocess.Popen([str(CLI_DIR / "desertant.exe"), "voz", "--json", "--quiet", "--no-color", path], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                running[proc] = False
            end = time.monotonic() + LIMIT_S + len(sound) / RATE
            try:
                while True:
                    try:
                        out, errors = proc.communicate(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() > end:
                            raise TimeoutError("Voz did not answer") from None
            finally:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate(timeout=5)  # the folder can only go when the program is gone
                except subprocess.TimeoutExpired:
                    pass
                finally:
                    with lock:
                        cancelled = running.pop(proc)
        if cancelled:
            return ""
        if proc.returncode and b"no speech found" in errors:  # silence or noise; the text names the file, so it is not logged
            return ""
        if proc.returncode:
            raise RuntimeError("Voz failed")
        words = json.loads(out.decode("utf-8-sig"))["text"]
        if not isinstance(words, str):
            raise TypeError("no text")
        return words.strip()[:4000]

    def cancel() -> None:
        with lock:
            ended[0] += 1
            for proc in running:
                running[proc] = True
                proc.kill()
    text.cancel = cancel
    return text
