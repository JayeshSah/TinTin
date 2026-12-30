"""Select the pinned PortAudio image without initializing or enumerating audio."""
from __future__ import annotations

import ctypes
import hashlib
import importlib.machinery
import importlib.util
import msvcrt
import os
import stat
import sys
import sysconfig
import _imp
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

DLL_REL = Path('_sounddevice_data/portaudio-binaries/libportaudio64bit.dll')
DLL_SHA256 = 'ec080194f01e4095c7fb43dbd7ed05af922c5b34295056a9ff56782741d65481'
DLL_SIZE = 307712
CFFI_FILE = '_cffi_backend.cp313-win_amd64.pyd'
CFFI_SHA256 = '21b7160d4a6da9590794fdb38718982060b5c92d56fb0e441fc8b62ee789be8d'


def _kernel():
    k = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
    signatures = {
        'CreateFileW': ([wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE),
        'CloseHandle': ([wintypes.HANDLE], wintypes.BOOL),
        'GetModuleHandleW': ([wintypes.LPCWSTR], wintypes.HMODULE),
        'LoadLibraryExW': ([wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD], wintypes.HMODULE),
        'FreeLibrary': ([wintypes.HMODULE], wintypes.BOOL),
        'GetModuleFileNameW': ([wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD], wintypes.DWORD),
    }
    for name, (args, ret) in signatures.items():
        fn = getattr(k, name)
        fn.argtypes, fn.restype = args, ret
    return k


@contextmanager
def _lease(k, path, size=DLL_SIZE, digest=DLL_SHA256):
    # Read sharing only, while hashing and mapping the file by absolute path.
    handle = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        k.CloseHandle(handle)
        raise
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size
                or getattr(info, 'st_file_attributes', 0) & 0x400
                or hashlib.file_digest(stream, 'sha256').hexdigest() != digest):
            raise RuntimeError(f'Pinned native image failed byte verification: {path.name}')
        yield


def _mapped_path(k, handle):
    actual = ctypes.create_unicode_buffer(32768)
    n = k.GetModuleFileNameW(handle, actual, len(actual))
    if not n or n >= len(actual):
        raise RuntimeError('Mapped native image path could not be verified')
    return Path(actual.value)


def load_pinned_cffi():
    """Load exactly the reviewed isolated extension; do not use import discovery."""
    name = '_cffi_backend'
    path = Path(sysconfig.get_paths()['purelib']).absolute() / CFFI_FILE
    if sysconfig.get_platform().lower() != 'win-amd64' or path.resolve(strict=True) != path:
        raise RuntimeError('Unexpected CFFI extension path or platform')
    k = _kernel()
    _imp.acquire_lock()
    try:
        if name in sys.modules or k.GetModuleHandleW(path.name):
            raise RuntimeError('CFFI extension was loaded before exact binding')
        with _lease(k, path, 180736, CFFI_SHA256):
            loader = importlib.machinery.ExtensionFileLoader(name, str(path))
            spec = importlib.util.spec_from_file_location(name, str(path), loader=loader)
            if spec is None:
                raise RuntimeError('Could not construct exact CFFI extension loader')
            module = importlib.util.module_from_spec(spec)
            loader.exec_module(module)
            handle = k.GetModuleHandleW(path.name)
            if not handle or _mapped_path(k, handle) != path or Path(module.__file__) != path:
                raise RuntimeError('Loaded CFFI extension identity differs from the pinned path')
            sys.modules[name] = module
            return module
    finally:
        _imp.release_lock()


def load_pinned_vec0(connection):
    """Use the staged sqlite-vec image directly, with no Python package discovery."""
    path = Path(sysconfig.get_paths()['purelib']).absolute() / 'sqlite_vec/vec0.dll'
    if sysconfig.get_platform().lower() != 'win-amd64' or path.resolve(strict=True) != path:
        raise RuntimeError('Unexpected sqlite-vec extension path or platform')
    with _lease(_kernel(), path, 289280, 'fcf98662a7ad9dce394b96a88f91032047823831b951c76636787c312a6476e6'):
        connection.load_extension(str(path))


@contextmanager
def bind_before_initialization():
    """Yield the verified module handle; never call Pa_Initialize or load sounddevice."""
    if sysconfig.get_platform().lower() != 'win-amd64':
        raise RuntimeError('Only Windows AMD64 PortAudio is covered')
    if {'sounddevice', '_sounddevice'}.intersection(sys.modules) or 'SD_ENABLE_ASIO' in os.environ:
        raise RuntimeError('Expected an isolated non-ASIO process before audio imports')
    path = Path(sysconfig.get_paths()['purelib']).absolute() / DLL_REL
    if path.resolve(strict=True) != path:
        raise RuntimeError('Pinned PortAudio path is not canonical')
    k = _kernel()
    if k.GetModuleHandleW(path.name):
        raise RuntimeError('A PortAudio module with the candidate name is already loaded')
    with _lease(k, path):
        # Search only this DLL's directory and System32 for dependencies.
        handle = k.LoadLibraryExW(str(path), None, 0x100 | 0x800)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if _mapped_path(k, handle) != path:
                raise RuntimeError('Windows did not bind the exact PortAudio candidate')
            yield handle, path
        finally:
            if not k.FreeLibrary(handle):
                raise ctypes.WinError(ctypes.get_last_error())
