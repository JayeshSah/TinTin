"""Compatibility alias for the existing TinTin launcher; new code uses audio._audio_wrapper."""
import sys as _sys
from importlib import import_module as _import_module
_sys.modules[__name__] = _import_module("audio._audio_wrapper")
