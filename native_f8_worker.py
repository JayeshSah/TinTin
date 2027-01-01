"""Start a dedicated Windows Codex CLI voice call. No global input or separate audio client."""

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

import psutil
import win32api
import win32con
import win32console
import win32event
import win32gui
import win32job
import win32process

import private
import settings
from coders import environment
from audio.native_audio_status import owners

BUILD = "0.180.0"
EXE = Path(os.environ["LOCALAPPDATA"]) / "Programs/OpenAI/Codex/bin/codex.exe"
WORK = None
STOP = threading.Event()
MUTE = threading.Event()
PROMPT = "› Ask Codex to do anything"


def selected_project():
    # Keep the native worker independent of the local speech engine and its
    # console initialization. The control pipe must remain available to hang up.
    raw = settings.load()["codex_folder"]
    path = Path(raw)
    if not raw or not path.is_absolute() or raw.startswith(("\\\\", "//")):
        raise ValueError("Select an existing local project folder for Codex.")
    folder = path.resolve(strict=True)
    if (
        not folder.is_dir()
        or folder in (Path(folder.anchor), Path.home().resolve())
        or not (folder / ".git").exists()
        or not folder.drive
        or not re.fullmatch(r"[a-zA-Z]:", folder.drive)
        or kernel.GetDriveTypeW(str(folder.anchor)) != 3
    ):
        raise ValueError("Choose a local Git project on a fixed drive.")
    return folder


def command(folder):
    return [
        str(EXE),
        "--no-daemon",
        "-C",
        str(folder),
        "-s",
        "read-only",
        "-a",
        "never",
        "--disable",
        "hooks",
        "--disable",
        "plugins",
        "--disable",
        "apps",
    ]


def authorized():
    return (
        not STOP.is_set()
        and os.environ.get("TINTIN_MARK3_AUDIO_TEST") == "1"
        and settings.load()["harness"] == "codex_voice"
        and private.load() is None
        and selected_project() == WORK
    )


def controls():
    try:
        # The host owns the only write end. EOF means cancellation or host exit.
        while sys.stdin.buffer.readline(64) == b"mute\n":
            MUTE.set()
    finally:
        STOP.set()


def report(state, **values):
    print(json.dumps({"state": state, **values}), flush=True)


class Input(ctypes.Structure):
    _fields_ = [
        ("event", w.WORD),
        ("down", w.BOOL),
        ("repeat", w.WORD),
        ("vk", w.WORD),
        ("scan", w.WORD),
        ("char", w.WCHAR),
        ("control", w.DWORD),
    ]


class Screen(ctypes.Structure):
    _fields_ = [
        ("size", w._COORD),
        ("cursor", w._COORD),
        ("attributes", w.WORD),
        ("window", w.SMALL_RECT),
        ("largest", w._COORD),
    ]


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetDriveTypeW.argtypes = [w.LPCWSTR]
kernel.CreateFileW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    w.LPVOID,
    w.DWORD,
    w.DWORD,
    w.HANDLE,
]
kernel.CreateFileW.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.GetConsoleScreenBufferInfo.argtypes = [w.HANDLE, ctypes.POINTER(Screen)]
kernel.ReadConsoleOutputCharacterW.argtypes = [
    w.HANDLE,
    w.LPWSTR,
    w.DWORD,
    w._COORD,
    ctypes.POINTER(w.DWORD),
]
kernel.GetNumberOfConsoleInputEvents.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
for fn in [kernel.PeekConsoleInputW, kernel.WriteConsoleInputW]:
    fn.argtypes = [w.HANDLE, ctypes.POINTER(Input), w.DWORD, ctypes.POINTER(w.DWORD)]


def checked(ok):
    if not ok:
        raise OSError("console operation unavailable")


def clean_row(text):
    # Codex 0.180 draws braille dots (U+2800-U+28FF): a static logo during startup,
    # then dots beside the ready prompt. Captures differ: dots changed for 2 to 5 s
    # and then vanished (about 3 s in one capture, about 17 s in another). Their
    # meaning (intro animation or background loading) is NOT confirmed. Remove only
    # the dots so the screen can match; the first live call must show F8 followed by
    # microphone_active, otherwise wait for the dots to stop before F8.
    return re.sub(r"[\u2800-\u28ff]", " ", text).strip()


def read_screen():
    # The TUI swaps buffers during startup. Always open the current one.
    h = kernel.CreateFileW("CONOUT$", 0x80000000, 3, None, 3, 0, None)
    checked(h and h != ctypes.c_void_p(-1).value)
    try:
        info = Screen()
        checked(kernel.GetConsoleScreenBufferInfo(h, ctypes.byref(info)))
        width = info.size.X
        checked(40 <= width <= 800 and 4 <= info.window.Bottom - info.window.Top <= 300)
        b = ctypes.create_unicode_buffer(width + 1)
        n = w.DWORD()
        rows = []
        for y in range(info.window.Top, info.window.Bottom + 1):
            checked(
                kernel.ReadConsoleOutputCharacterW(
                    h, b, width, w._COORD(0, y), ctypes.byref(n)
                )
                and n.value == width
            )
            clean = clean_row(b.value)
            if clean:
                rows.append(clean)
        return tuple(rows)
    finally:
        kernel.CloseHandle(h)


def pending(h):
    total = w.DWORD()
    read = w.DWORD()
    checked(kernel.GetNumberOfConsoleInputEvents(h, ctypes.byref(total)))
    if not total.value:
        return False
    if total.value > 96:
        return True
    buf = (Input * total.value)()
    checked(kernel.PeekConsoleInputW(h, buf, total.value, ctypes.byref(read)))
    return any(i.event in (1, 2) for i in buf[: read.value])


def idle(rows):
    if not rows or rows[0] != f">_ OpenAI Codex (v{BUILD})":
        return False
    prompt = PROMPT
    if rows.count(prompt) != 1 or rows.index(prompt) < 2:
        return False
    path = str(WORK).replace(str(Path.home()), "~", 1)
    if rows[1] not in {str(WORK), path}:
        return False
    # Match the complete fresh screen. An overlay, waiting question, extra text,
    # typed draft, stale history or changed release cancels automatic input.
    at = rows.index(prompt)
    for line in rows[2:at]:
        if line == "Local  ctrl+x b cycle":
            continue
        if re.fullmatch(
            r"⚠ Heads up, you have less than \d{1,3}% of your (?:\d+h|weekly|daily) limit left\. Run /status for a breakdown\.",
            line,
        ):
            continue
        if re.fullmatch(
            r"⚠ (?:\d+h|Weekly|Daily) limit: \d{1,3}% left · resets at \d\d?:\d\d · /status",
            line,
        ):
            continue
        return False
    if len(rows) != at + 3:
        return False
    return (
        re.fullmatch(r"GPT-[a-zA-Z0-9 ._-]+ [·•] " + re.escape(rows[1]), rows[-2])
        is not None
        and re.fullmatch(
            r". for agents [·•] \? for shortcuts(?: +. \d+ warnings? [·•] f2 to view)?",
            rows[-1],
        )
        is not None
    )


def f8_once(h):
    # One press and release for the new console, never SendInput or SendKeys.
    events = (Input * 2)(*[Input(1, down, 1, 0x77, 0x42, "\0", 0) for down in (1, 0)])
    n = w.DWORD()
    checked(kernel.WriteConsoleInputW(h, events, 2, ctypes.byref(n)) and n.value == 2)


def type_keys(h, text):
    # Only into the console handle of the owned Codex, never SendInput or SendKeys.
    events = (Input * (2 * len(text)))(
        *[Input(1, down, 1, 0x0D if c == "\r" else 0, 0, c, 0) for c in text for down in (1, 0)]
    )
    n = w.DWORD()
    checked(
        kernel.WriteConsoleInputW(h, events, len(events), ctypes.byref(n))
        and n.value == len(events)
    )


def mute_once(snapshot, write):
    # idle() matches only a fresh screen without a call. During a call the rule is:
    # the owned console shows its one empty prompt, and Enter follows only when
    # exactly the command stands there. A draft, question or overlay cancels.
    typed = "› /voice mute"
    before = snapshot()
    if before.count(PROMPT) != 1:
        return False
    write("/voice mute")
    time.sleep(0.5)  # Enter in the same moment would count as pasted text
    rows = snapshot()
    if PROMPT in rows or rows.count(typed) != before.count(typed) + 1:
        return False
    write("\r")
    return True


def ready_once(snapshot, write, deadline):
    previous = None
    while time.monotonic() < deadline:
        rows = snapshot()
        if idle(rows) and rows == previous and snapshot() == rows:
            write()
            return True
        previous = rows
        time.sleep(0.18)
    return False


def run(live):
    global WORK
    WORK = selected_project()
    ARGS = command(WORK)
    if not EXE.is_file() or (live and not authorized()):
        report("unverified_workspace")
        return 2
    version = (
        subprocess.check_output(
            [str(EXE), "--version"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            cwd=WORK,
            timeout=6,
        )
        .decode()
        .strip()
    )
    if version != "codex-cli " + BUILD:
        report("unsupported_cli")
        return 2
    mutex = win32event.CreateMutex(None, False, "tintin-mark3-native-codex-call")
    if win32api.GetLastError() == 183:
        report("busy")
        return 2
    if live and owners():
        report("another_microphone_session")
        return 2
    job = win32job.CreateJobObject(None, "TinTin-Call-" + os.urandom(16).hex())
    limits = win32job.QueryInformationJobObject(
        job, win32job.JobObjectExtendedLimitInformation
    )
    limits["BasicLimitInformation"]["LimitFlags"] |= (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    win32job.SetInformationJobObject(
        job, win32job.JobObjectExtendedLimitInformation, limits
    )
    host = Path(win32api.GetSystemDirectory()) / "conhost.exe"
    env = {
        k: v
        for k, v in environment().items()
        if not (k.upper() == "TERM" and v == "dumb")
    }
    p = t = h = cli = None
    mic_pids = set()
    attached = False

    def alive():
        return win32event.WaitForSingleObject(p, 0) == win32event.WAIT_TIMEOUT

    try:
        startup = win32process.STARTUPINFO()
        startup.dwFlags = win32con.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_SHOWNOACTIVATE
        p, t, hostpid, _ = win32process.CreateProcess(
            str(host),
            subprocess.list2cmdline([str(host), *ARGS]),
            None,
            None,
            False,
            win32con.CREATE_SUSPENDED | win32con.CREATE_NEW_CONSOLE,
            env,
            str(WORK),
            startup,
        )
        try:
            win32job.AssignProcessToJobObject(job, p)
        except Exception:
            win32process.TerminateProcess(p, 2)
            raise
        win32process.ResumeThread(t)
        report("opening")
        deadline = time.monotonic() + 12
        while alive() and not STOP.is_set() and time.monotonic() < deadline:
            candidates = [
                c
                for c in psutil.Process(hostpid).children()
                if c.name().lower() == "codex.exe" and c.cmdline() == ARGS
            ]
            if len(candidates) == 1:
                cli = candidates[0]
                break
            time.sleep(0.08)
        if not cli:
            report("no_owned_cli")
            return 3
        try:
            win32console.FreeConsole()
        except Exception:
            pass
        while True:
            try:
                win32console.AttachConsole(cli.pid)
                attached = True
                break
            except win32api.error as exc:
                if (
                    exc.winerror not in (6, 31, 87)
                    or not cli.is_running()
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(0.10)
        while not win32console.GetConsoleWindow() and time.monotonic() < deadline:
            time.sleep(0.08)
        hwnd = win32console.GetConsoleWindow()
        h = kernel.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)
        checked(h and h != ctypes.c_void_p(-1).value)

        def identity():
            return (
                alive()
                and cli.is_running()
                and cli.ppid() == hostpid
                and cli.cmdline() == ARGS
                and Path(cli.exe()).resolve() == EXE.resolve()
                and set(win32console.GetConsoleProcessList()) == {os.getpid(), cli.pid}
                and hwnd
                and win32console.GetConsoleWindow() == hwnd
                and win32gui.IsWindowVisible(hwnd)
                and not win32gui.IsIconic(hwnd)
                and win32gui.GetClassName(hwnd) == "ConsoleWindowClass"
                and win32process.GetWindowThreadProcessId(hwnd)[1] in (hostpid, cli.pid)
            )

        last = ()

        def snapshot():
            nonlocal last
            if not alive() or STOP.is_set():
                raise InterruptedError
            last = read_screen()
            if not identity() or pending(h):
                return ()
            return last

        def start():
            if live:
                prior = last
                if (
                    not authorized()
                    or owners()
                    or snapshot() != prior
                    or not idle(prior)
                    or STOP.is_set()
                ):
                    raise RuntimeError("changed readiness")
                f8_once(h)
                report("f8_sent", count=1, pid=cli.pid)

        if not ready_once(snapshot, start, deadline):
            report(
                "not_ready",
                owned=bool(identity()),
                pending=pending(h),
                idle=idle(last),
                rows=len(last),
                header=bool(last and "OpenAI Codex" in last[0]),
                prompt="› Ask Codex to do anything" in last,
            )
            return 3
        if not live:
            report("ready", foreground=win32gui.GetForegroundWindow() == hwnd)
            return 0
        start_time = time.monotonic()
        active = False
        consecutive = 0
        missing = 0

        def member(pid):
            try:
                ph = win32api.OpenProcess(
                    win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid
                )
                try:
                    return win32job.IsProcessInJob(ph, job)
                finally:
                    ph.Close()
            except win32api.error:
                return False

        previous = None
        while alive() and not STOP.is_set():
            captures = owners()
            playing = owners(False)
            here = {pid for pid in captures if member(pid)}
            mic_pids.update(here)
            mic = bool(here)
            out = any(member(pid) for pid in playing)
            # "unmuted" must not count as muted: that would hide an open microphone
            footer = [r.lower().replace("unmuted", "") for r in read_screen()[-5:]]
            status = tuple(
                x
                for x in (
                    "listening",
                    "voice mode",
                    "voice chat",
                    "connecting",
                    "speaking",
                    "muted",
                    "esc to",
                    "f8",
                    "/voice",
                )
                if any(x in s for s in footer)
            )
            signature = (mic, out, bool(captures - here), status)
            if signature != previous:
                report(
                    "status",
                    capture_in_job=mic,
                    render_in_job=out,
                    other_capture=bool(captures - here),
                    markers=status,
                )
                previous = signature
            consecutive = consecutive + 1 if mic else 0
            missing = missing + 1 if not mic else 0
            if not active and consecutive >= 2:
                active = True
                report(
                    "microphone_active",
                    playback_session=out,
                    via_child=cli.pid not in here,
                )
            if active and missing >= 4:
                report("capture_ended")
                break
            if not active and time.monotonic() - start_time >= 12:
                low = "\n".join(read_screen()).lower()
                report(
                    "unconfirmed",
                    markers=[
                        m
                        for m in (
                            "voice",
                            "microphone",
                            "f8",
                            "sign in",
                            "connect",
                            "trust",
                            "permission",
                            "failed",
                            "error",
                            "listening",
                            "unavailable",
                            "audio",
                            "press enter",
                            "allow",
                        )
                        if m in low
                    ],
                )
                break
            if MUTE.is_set():
                MUTE.clear()
                if not (
                    active
                    and authorized()
                    and mute_once(snapshot, lambda text: type_keys(h, text))
                ):
                    report("mute_refused")
            STOP.wait(0.35)
        return 0 if active else 4
    finally:
        if h:
            kernel.CloseHandle(h)
        if attached:
            win32console.FreeConsole()
        if p and alive():
            win32job.TerminateJobObject(job, 0)
            win32event.WaitForSingleObject(p, 3000)
        job.Close()
        if p:
            time.sleep(0.25)
            report(
                "closed",
                host_exited=not alive(),
                cli_exited=cli is None or not cli.is_running(),
                capture_stopped=not bool(
                    owners() & (mic_pids | ({cli.pid} if cli else set()))
                ),
            )
        mutex.Close()


if __name__ == "__main__":
    if sys.argv[1:] not in (["--probe"], ["--host"]):
        sys.exit(2)
    live = sys.argv[1] == "--host"
    if live:
        if sys.stdin.buffer.readline(64) != b"start\n":
            sys.exit(2)
        threading.Thread(target=controls, daemon=True).start()
    try:
        code = run(live)
    except (InterruptedError, KeyboardInterrupt):
        report("cancelled")
        code = 5
    except Exception as exc:
        report("failed", reason=type(exc).__name__)
        code = 5
    sys.stdout.flush()
    # The host pipe reader may still be blocked at interpreter shutdown.
    os._exit(code)
