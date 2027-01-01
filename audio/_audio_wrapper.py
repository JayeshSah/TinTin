"""Review the exact wrapper against a borrowed native binding, without devices."""
import ast
import hashlib
import sys
import sysconfig
import types
from pathlib import Path

WRAPPER_SHA = 'd77bf40ba945491538dd6a93b5fb8f45d051c10689f0e10c0b928ef89f172891'
DECLARATIONS_SHA = 'd9b58ccf74bdb1c2487eed3cdd47a367f252929cc5079090ebd343b779483531'


def _compile_bound_preview(raw, path):
    if hashlib.sha256(raw).hexdigest() != WRAPPER_SHA:
        raise RuntimeError('Unreviewed sounddevice wrapper bytes')
    tree = ast.parse(raw, filename=str(path))
    # Exact SHA covers the whole upstream source. These line/shape checks make
    # the small, reviewable adaptation refuse to run against any changed layout.
    by_line = {node.lineno: node for node in tree.body}
    expected = {59: ast.ImportFrom, 60: ast.ImportFrom, 63: ast.Try, 2972: ast.Expr, 2973: ast.Expr, 2975: ast.If}
    if any(not isinstance(by_line.get(line), kind) for line, kind in expected.items()):
        raise RuntimeError('Unexpected sounddevice bootstrap layout')
    if [ast.unparse(by_line[line]) for line in (59, 60, 2972, 2973)] != [
            'from ctypes.util import find_library as _find_library',
            'from _sounddevice import ffi as _ffi',
            '_atexit.register(_exit_handler)', '_initialize()']:
        raise RuntimeError('Unexpected sounddevice lifecycle bootstrap')
    replace = {line: ast.copy_location(ast.parse(code).body[0], by_line[line]) for line, code in
               ((60, '_ffi = _verified_review_ffi'), (63, '_lib = _verified_review_library'))}
    tree.body = [replace.get(node.lineno, node) for node in tree.body
                 if node.lineno not in {59, 2972, 2973, 2975}]
    return compile(ast.fix_missing_locations(tree), str(path), 'exec')


class _ConstantsOnly:
    """Prevent all native calls through the reviewed wrapper, including Pa_Initialize."""

    def __init__(self, library):
        self._library = library

    def __getattr__(self, name):
        if name not in {'paFloat32', 'paInt32', 'paInt24', 'paInt16', 'paInt8', 'paUInt8',
                        'paFramesPerBufferUnspecified'}:
            raise RuntimeError('Native functions are unavailable in wrapper preview')
        value = getattr(self._library, name)
        if not isinstance(value, int):
            raise RuntimeError('Expected an integer PortAudio constant')
        return value


def _verified_declarations(path, native_cffi):
    if path.resolve(strict=True) != path:
        raise RuntimeError('Unexpected sounddevice declaration path')
    with path.open('rb') as stream:
        raw = stream.read(13838)
    if len(raw) != 13837 or hashlib.sha256(raw).hexdigest() != DECLARATIONS_SHA:
        raise RuntimeError('Unreviewed sounddevice declaration bytes')
    tree = ast.parse(raw, filename=str(path))
    if not tree.body or ast.unparse(tree.body[0]) != 'import _cffi_backend':
        raise RuntimeError('Unexpected generated CFFI declaration layout')
    tree.body = tree.body[1:]
    scope = {'__name__': '_tintin_sounddevice_declarations', '_cffi_backend': native_cffi}
    exec(compile(tree, str(path), 'exec'), scope)
    return scope['ffi']


def prepare_bound_wrapper(handle, load_pinned_cffi):
    """Construct an unpublished wrapper while native calls are unavailable."""
    if {'sounddevice', '_sounddevice'}.intersection(sys.modules):
        raise RuntimeError('Sounddevice wrapper must not already be loaded')
    site = Path(sysconfig.get_paths()['purelib']).absolute()
    path = site / 'sounddevice.py'
    if path.resolve(strict=True) != path:
        raise RuntimeError('Unexpected sounddevice wrapper path')
    code = _compile_bound_preview(path.read_bytes(), path)
    ffi = _verified_declarations(site / '_sounddevice.py', load_pinned_cffi())
    # Use the already-mapped native handle; no DLL search or fallback discovery.
    lib = ffi.dlopen(ffi.cast('void *', handle))
    module = types.ModuleType('_tintin_bound_sounddevice')
    module.__file__ = str(path)
    namespace = module.__dict__
    namespace['_verified_review_ffi'] = ffi
    namespace['_verified_review_library'] = _ConstantsOnly(lib)
    exec(code, namespace)
    if (namespace['__version__'] != '0.5.6' or namespace['_initialized'] != 0
            or 'sounddevice' in sys.modules
            or not issubclass(namespace['InputStream'], namespace['_StreamBase'])
            or not issubclass(namespace['OutputStream'], namespace['_StreamBase'])):
        raise RuntimeError('Unexpected bound sounddevice preview state')
    return module, lib


def verify_wrapper_bootstrap(handle, load_pinned_cffi):
    """Exercise the bound wrapper's import path, returning evidence, not a backend."""
    module, _ = prepare_bound_wrapper(handle, load_pinned_cffi)
    # Do not publish module, native function proxy, or handle to any caller.
    return {'version': module.__version__, 'bound_wrapper_preview': 'PASS',
            'wrapper_native_calls_allowed': False, 'audio_backend_initialized': False,
            'activation_authorized': False}
