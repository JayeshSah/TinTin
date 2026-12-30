"""Read the owners of active Windows audio sessions without capturing samples."""

import ctypes as c
from contextlib import contextmanager
from uuid import UUID

D, P = c.c_uint32, c.c_void_p
ole = c.OleDLL("ole32")


def iid(value):
    return c.create_string_buffer(UUID(value).bytes_le, 16)


def method(obj, number, *types):
    address = c.cast(obj, c.POINTER(c.POINTER(P)))[0][number]
    return c.WINFUNCTYPE(c.c_long, P, *types)(address)


def invoke(obj, number, types, *args):
    hr = method(obj, number, *types)(obj, *args)
    if hr < 0:
        raise OSError("Audio status unavailable", hr)
    return hr


@contextmanager
def interface(obj, number, types=(), args=()):
    result = P()
    invoke(obj, number, [*types, P], *args, c.byref(result))
    if not result:
        raise OSError("No audio interface")
    try:
        yield result
    finally:
        method(result, 2)(result)


def owners(capture=True):
    """Enumerate active endpoints, then sessions, recording single-process owners only."""
    ole.CoInitializeEx(None, 0x2)
    enum = P()
    try:
        ole.CoCreateInstance(
            iid("BCDE0395-E52F-467C-8E3D-C4579291692E"),
            None,
            1,
            iid("A95664D2-9614-4F35-A746-DE8DB63617E6"),
            c.byref(enum),
        )
        found = set()
        with interface(enum, 3, (D, D), (int(capture), 1)) as devices:
            n = D()
            invoke(devices, 3, [P], c.byref(n))
            for i in range(n.value):
                with (
                    interface(devices, 4, (D,), (i,)) as dev,
                    interface(
                        dev,
                        3,
                        (P, D, P),
                        (iid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), 23, None),
                    ) as manager,
                    interface(manager, 5) as sessions,
                ):
                    count = D()
                    invoke(sessions, 3, [P], c.byref(count))
                    for j in range(count.value):
                        with interface(sessions, 4, (D,), (j,)) as session:
                            state = D()
                            invoke(session, 3, [P], c.byref(state))
                            if state.value != 1:
                                continue
                            with interface(
                                session,
                                0,
                                (P,),
                                (iid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"),),
                            ) as detail:
                                pid = D()
                                if (
                                    invoke(detail, 14, [P], c.byref(pid)) == 0
                                    and pid.value
                                ):
                                    found.add(pid.value)
        return found
    finally:
        if enum:
            method(enum, 2)(enum)
        ole.CoUninitialize()
