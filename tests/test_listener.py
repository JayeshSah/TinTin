import json, subprocess, sys, time, urllib.error, urllib.request

import pytest

import listener as l


class Helper:
    on = True
    def is_running(self): return self.on


class Win:
    def __init__(self): self.done, self.reach, self.fail, self.open = [], True, False, True
    def pid(self): return 7 if self.open else None
    def call(self, *, visible=False):
        if self.fail: raise OSError("no")
        self.done.append("call")
    def ask(self, what, text=""):
        self.done.append((what, text)); return self.reach


@pytest.fixture
def j():
    j = l.Jarvis(Win(), lambda kind, text="": j.seen.append((kind, text)), lambda: j.found, lambda: j.now)
    j.seen, j.found, j.now = [], [], 1.0
    return j


def in_call(j):
    j.start(); j.found = [Helper()]; j.look(); j.seen.clear(); j.window.done.clear()
    return j.helper


def wakes(scores):
    n = []; l.listen(scores, lambda f: f, lambda: n.append(1)); return len(n)


def test_name_is_heard_once_and_again_after_the_pause():
    assert wakes([0.1, 0.6, 0.9, 0.9, 0.2]) == 1 and wakes([0.0, 0.3, 0.49] * 50) == 0 and wakes([0.9] + [0.0] * 70 + [0.9]) == 2


def test_a_call_opens_runs_and_ends(j):
    j.start(); j.start()
    assert j.window.done == ["call"] and j.seen == [("thinking", "Opening the call")]
    j.look(); assert len(j.seen) == 1
    j.found = [Helper()]; j.look(); assert j.seen[-1][0] == "call"
    j.start(); assert j.window.done == ["call"]
    j.helper.on, j.found = False, []; j.look(); assert j.seen[-1][0] == "idle"
    j.start(); assert j.window.done == ["call", "call"]


def test_a_call_in_another_window_is_left_alone(j):
    j.found = [Helper()]; j.start()
    assert j.window.done == [] and j.seen[-1][0] == "call"


def test_a_call_that_does_not_start_is_reported(j):
    j.start(); j.now += l.START_S + 1; j.look()
    assert j.seen[-1][0] == "need" and j.window.done == ["call"] and not j.opening


def test_a_failed_start_can_be_tried_again(j):
    j.window.fail = True; j.start(); assert j.seen[-1][0] == "error"
    j.window.fail = False; j.start(); assert j.window.done == ["call"]


def test_steps_questions_and_the_end_of_a_turn(j):
    in_call(j)
    j.event({"hook_event_name": "UserPromptSubmit"})
    j.event({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "secret", "description": "Sort the files"}})
    j.event({"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {}})
    assert j.window.done == []  # never takes the focus by itself
    j.event({"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion"})
    j.event({"hook_event_name": "Stop"})
    assert [k for k, _ in j.seen] == ["thinking", "working", "need", "thinking", "call"] and j.seen[1][1] == "Sort the files"


def test_a_permission_question_shows_on_the_dot_and_a_reminder_does_not(j):
    j.event({"hook_event_name": "Notification", "notification_type": "idle_prompt"}); assert j.seen == [] and j.window.done == []
    j.event({"hook_event_name": "Notification", "notification_type": "permission_prompt"}); assert j.seen[-1][0] == "need" and j.window.done == []
    j.helper = Helper(); j.click("tap"); assert j.window.done == [("--show", "")]


def test_descriptions_never_show_the_command():
    assert l.describe("Bash", {"command": "echo key123"}) == "Working on it"
    assert l.describe("Read", {"file_path": r"C:\a\list.txt"}) == "Reading list.txt" and "browser" in l.describe("mcp__claude-in-chrome__navigate", {})


def test_clicks(j):
    j.click("tap"); assert j.window.done == ["call"]
    in_call(j); j.click("tap"); j.click("stop"); assert j.window.done == [("--show", ""), ("--type", l.ESC)]
    j.window.reach = False; j.click("show"); assert "another window" in j.seen[-1][1]


def test_reports_need_the_secret_address():
    got = []; s, url = l.server(got.append)
    post = lambda u, b=b'{"a":1}': urllib.request.urlopen(urllib.request.Request(u, b), timeout=3).status
    assert post(url) == 200 and post(url, b"broken") == 200
    with pytest.raises(urllib.error.HTTPError): post(url[:-1] + "!")
    time.sleep(0.1); assert got == [{"a": 1}]; s.shutdown()


@pytest.mark.parametrize("text", ["/voice call", l.ESC])
def test_typing_reaches_a_real_console(tmp_path, text):
    out = tmp_path / "got.txt"
    code = f"import msvcrt\ns=''\nwhile not s.endswith(('\\r','\\x1b')): s+=msvcrt.getwche()\nopen(r'{out}','w').write(repr(s))"
    p = subprocess.Popen([sys.executable, "-c", code], creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=subprocess.STARTUPINFO(dwFlags=1, wShowWindow=7)); time.sleep(1.5)
    r = subprocess.run([sys.executable, l.__file__, "--type", str(p.pid), text], creationflags=subprocess.CREATE_NO_WINDOW); p.wait(10)
    assert r.returncode == 0 and out.read_text() == repr(text + ("" if text == l.ESC else "\r"))


def test_a_waiting_question_is_never_answered_by_a_click(j):
    j.event({"hook_event_name": "PermissionRequest", "tool_name": "Bash"})
    j.click("tap"); assert j.window.done == [("--show", "")]
    j.event({"hook_event_name": "PostToolUse"}); j.event({"hook_event_name": "Stop"}); j.click("tap"); assert j.window.done[-1] == "call"


def test_a_window_with_an_open_question_is_reported(j):
    def call(): raise l.Waiting()
    j.window.call = call; j.start()
    assert j.seen[-1][0] == "need" and j.asks and not j.opening


def test_a_late_or_foreign_call_is_found(j):
    j.start(); j.now += l.START_S + 1; j.look(); assert j.seen[-1][0] == "need"
    j.found = [Helper()]; j.now += 1; j.look(); assert j.seen[-1][0] == "need"
    j.now += l.SEARCH_S; j.look(); assert j.seen[-1][0] == "call" and not j.stalled


def test_enter_is_not_pressed_when_the_text_did_not_land(tmp_path):
    out = tmp_path / "got.txt"
    code = f"import msvcrt\ns=''\nfor _ in range(11): s+=msvcrt.getwch()\nimport time; time.sleep(2)\nopen(r'{out}','w').write(repr(s+('ENTER' if msvcrt.kbhit() else '')))"
    p = subprocess.Popen([sys.executable, "-c", code], creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=subprocess.STARTUPINFO(dwFlags=1, wShowWindow=7)); time.sleep(1.5)
    r = subprocess.run([sys.executable, l.__file__, "--type", str(p.pid), "/voice call"], creationflags=subprocess.CREATE_NO_WINDOW); p.wait(10)
    assert r.returncode == 1 and out.read_text() == "'/voice call'"


@pytest.mark.parametrize("way", ["name", "start"])
def test_nothing_is_typed_while_a_question_is_open(j, way):
    j.event({"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion"})
    j.start() if way == "name" else j.click("start")
    assert j.window.done == [] and j.seen[-1][0] == "need"
    j.event({"hook_event_name": "Notification", "notification_type": "idle_prompt"}); j.start(); assert j.window.done == ["call"]


def test_a_closed_window_with_a_question_does_not_block_the_next_call(j):
    j.event({"hook_event_name": "PermissionRequest"}); j.window.open = False; j.start()
    assert j.window.done == ["call"]


def test_an_open_question_survives_the_end_and_the_start_of_a_call(j):
    helper = in_call(j); j.event({"hook_event_name": "PermissionRequest"})
    helper.on, j.found = False, []; j.look(); assert j.seen[-1][0] == "need"
    j.start(); j.click("tap"); assert j.window.done == [("--show", "")]
    j.found = [Helper()]; j.now += l.SEARCH_S; j.look(); assert j.seen[-1][0] == "need" and j.helper
    j.event({"hook_event_name": "PostToolUse"}); j.event({"hook_event_name": "Stop"}); assert j.seen[-1][0] == "call"


def test_a_stalled_start_shows_the_window_once_and_can_be_repeated(j):
    j.start(); j.now += l.START_S + 1; j.look(); j.click("tap"); assert j.window.done == ["call", ("--show", "")]
    j.click("tap"); assert j.window.done[-1] == "call"


def test_every_new_call_end_line_is_logged_redacted_and_only_a_limit_acts(j, monkeypatch):
    logged, limits = [], []
    monkeypatch.setattr(l, "log", logged.append)
    j.at_limit = limits.append
    screen = ["● Call ended. Lost C:\\Users\\Some One\\x.txt for me@example.org at https://x.test/a?k=1 code abc123def456ghi789"]
    j.window.read = lambda: screen[0]
    j.why()
    assert len(logged) == 1 and logged[0].startswith("call end reason: Call ended. Lost")
    for private in ("Users", "example.org", "x.test", "abc123def456ghi789", "x.txt"):
        assert private not in logged[0]
    j.why()  # the old line is still on the screen
    assert len(logged) == 1 and limits == []
    screen[0] += "\n● Call ended. " + "very long " * 40
    j.why()
    assert len(logged[1]) <= len("call end reason: ") + 120
    screen[0] += "\n● Call ended. Usage limit reached. Resets 5:40pm."
    j.why()
    assert logged[2] == "call end reason: Call ended. Usage limit reached. Resets 5:40pm." and limits == ["Call ended. Usage limit reached. Resets 5:40pm."]


@pytest.mark.parametrize("secret", ["me@example.org", "https://x.test/a?k=1", "abc123def456ghi789", "C:/Users/Some One/x.txt", "\\\\host\\share\\x.txt", "/home/some one/x.txt"])
def test_each_kind_of_private_text_is_redacted_on_its_own(j, monkeypatch, secret):
    logged = []
    monkeypatch.setattr(l, "log", logged.append)
    j.window.read = lambda: f"● Call ended. Lost {secret}"
    j.why()
    assert logged[0].startswith("call end reason: Call ended. Lost ...")
    assert not any(part in logged[0] for part in ("example", "x.test", "abc123", "One", "one", "share", "x.txt"))


def test_reply_text_is_not_logged_and_a_failing_log_does_not_block_the_limit(j, monkeypatch):
    logged, limits = [], []
    monkeypatch.setattr(l, "log", logged.append)
    j.at_limit = limits.append
    screen = ["● Call ended early yesterday, you said"]
    j.window.read = lambda: screen[0]
    j.why()
    assert logged == []

    def broken(text):
        raise OSError("disk full")

    monkeypatch.setattr(l, "log", broken)
    screen[0] += "\n● Call ended. Usage limit reached."
    with pytest.raises(OSError):
        j.why()
    assert limits == ["Call ended. Usage limit reached."]


@pytest.mark.parametrize("line", ["Call ended unexpectedly. Run /voice call to retry.", "Call ended after a long silence.",
                                  "Call ended because the conversation got too long. Run /voice call to start again."])
def test_the_end_reasons_without_a_dot_after_ended_are_logged(j, monkeypatch, line):
    logged = []
    monkeypatch.setattr(l, "log", logged.append)
    j.window.read = lambda: f"● {line}"
    j.why()
    assert logged and logged[0].startswith("call end reason: " + line.split(".")[0])
