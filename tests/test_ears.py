"""Listening with a scripted sound track: "W" wake word, any other letter speech, "." silence. One sign = 80 ms."""
import threading
import time

import numpy as np
import pytest

from audio.ears import Ears, Window, clean, complete, is_stop_call, sound_command
from audio.voice import Voice

GAP = "." * 20  # longer than the pause that ends a sentence


def ears(track, texts, **k):
    frames = [np.full(4, ord(c), np.int16) for c in track]
    texts = iter(texts)
    e = Ears(frames, lambda f: 1.0 if chr(f[0]) == "W" else 0.0, lambda f: 0.0 if chr(f[0]) == "." else 1.0, lambda s: next(texts))
    for name, value in k.items(): setattr(e, name, value)
    return e


def commands(e):
    e.run(); out = []
    while not e.commands.empty(): out.append(e.commands.get())
    return out


@pytest.mark.parametrize("raw,want", [("Hey Jarvis, open my downloads.", "open my downloads."), ("Jarvis stop", "stop"), ("Harvis, delete it.", "delete it."), ("Hey, Travis. What time is it?", "What time is it?"), ("Yes.", "Yes."), ("Search for Jarvis Cocker", "Search for Jarvis Cocker")])
def test_the_name_is_removed(raw, want): assert clean(raw) == want


def test_only_speech_after_the_name_is_transcribed():
    assert commands(ears("ttttt" + GAP + "Wccccc" + GAP + "ttttt" + GAP, ["Hey Jarvis, open Notepad"])) == ["open Notepad"]


def test_only_the_name(): assert commands(ears("W" + "." * 70, ["Hey Jarvis."])) == [""]


@pytest.mark.parametrize("said,stops", [("Harvest stop.", 1), ("Hey, Travis, please cancel.", 1), ("Garbage, stop.", 1), ("Stop!", 1), ("Hey Jarvis, stop.", 1), ("Stop the music in Spotify", 0), ("Don't stop", 0)])
def test_stop(said, stops):
    hits = []
    e = ears("Wccc" + GAP, [said], on_stop=lambda: hits.append(1)); got = commands(e)
    assert len(hits) == stops and len(got) == 1 - stops


def answer(track, texts, seconds=3, opened=0.0, **k):
    """The question ends at `opened`, by default when the track starts."""
    e = ears(track, texts, **k); w = Window(opened, opened + seconds)
    if opened: e.speech = lambda f, old=e.speech: (setattr(e, "window", w) if e.now >= opened and not hasattr(e, "asked") else None, setattr(e, "asked", 1) if e.now >= opened else None, old(f))[2]
    else: e.window = w
    e.run()
    return e.answers.get_nowait()[1]


def test_answer_without_the_name(): assert answer("...yyy" + GAP, ["Yes."]) == "Yes."
def test_silence_is_no_answer(): assert answer("." * 60, []) is None
def test_noise_is_no_answer(): assert answer("nn" + GAP + "." * 40, [""]) is None
def test_stop_is_no_answer(): assert answer("sss" + GAP, ["stop"]) is None
def test_own_voice_is_no_answer():
    talking = iter([True] * 10 + [False] * 500)
    assert answer("v" * 10 + "." * 60, [], speaking=lambda: next(talking)) is None


class FakeEars:
    recording = pending = False
    during = staticmethod(lambda: None)
    def __init__(self, *answers): self.a, self.asked, self.flushed = list(answers), 0, 0
    def flush(self): self.flushed += 1
    def answer(self, t): pass
    def forget(self): pass
    def listen(self, s, cancelled=lambda: False): self.asked += 1; self.during(); return self.a.pop(0) if self.a else None


# --- findings of the review of the voice part, 2026-12-24 ---------------------
def test_a_sentence_from_before_the_question_is_no_answer():
    assert answer("Wccccc" + "." * 40, ["Hey Jarvis, yes."], opened=0.3) is None   # called before, finished after the question
    assert answer("ttttttt" + "." * 50, [], opened=0.3) is None                      # somebody was in the middle of a sentence


def test_a_new_command_during_a_question_is_a_no_and_a_command():
    e = ears("..Wccc" + GAP, ["Hey Jarvis, open the folder with my holiday pictures"]); e.window = Window(0, 9); e.run()
    assert e.answers.get_nowait()[1] is None and e.commands.get_nowait().startswith("open the folder")


def test_words_before_the_name_do_not_count():
    assert commands(ears("Wccc" + GAP, ["and that is why we stop. Hey Jarvis, open Notepad."])) == ["open Notepad."]
    hits = []; e = ears("Wccc" + GAP, ["and so on and so forth. Hey Jarvis, stop."]); e.on_stop = lambda: hits.append(1); e.run(); assert hits == [1]


def test_a_bare_yes_without_a_question_is_nothing(): assert commands(ears("Wccc" + GAP, ["Hey Jarvis, yes."])) == []


def test_stop_does_not_wait_for_silence_in_a_noisy_room():
    at = []
    e = ears("W" + "n" * 200, ["Hey Jarvis, stop and the next song"] * 50, busy=lambda: True)
    e.on_stop = lambda: at.append(e.now)
    e.frames = (time.sleep(0.002) or f for f in e.frames)
    e.run(); assert at and at[0] < 4


def test_name_then_pause_then_stop_while_working():
    hits = []; e = ears("W" + "." * 13 + "sss" + GAP, ["Hey Jarvis.", "Stop."], busy=lambda: True); e.on_stop = lambda: hits.append(1)
    e.frames = (time.sleep(0.005) or f for f in e.frames)
    assert not any(commands(e)) and hits == [1]  # the empty one opens the ears for a change; Conversation.halt() takes it out again


@pytest.mark.parametrize("raw", ["Reserve a table for two", "Server status please", "Harvest festivals near me", "Service hours of the city hall"])
def test_real_words_are_not_taken_for_the_name(raw): assert clean(raw) == raw


def test_one_failed_transcription_is_survived_three_are_reported():
    def broken(s): raise RuntimeError("gpu")
    lost = []; e = ears(("Wccc" + GAP + "." * 9) * 2, []); e.to_text, e.on_lost = broken, lost.append; e.run(); assert lost == [] and e.commands.qsize() == 2
    e = ears(("Wccc" + GAP + "." * 10) * 9, []); e.to_text, e.on_lost = broken, lost.append; e.frames = (time.sleep(0.002) or f for f in e.frames); e.run(); assert len(lost) == 1


def quick_voice(play): return Voice(make=lambda s: (np.zeros(10), 100), play=play)


def test_hush_silences_what_was_said_but_not_what_comes():
    played = []
    started, interrupted = threading.Event(), threading.Event()
    markers = {"One.": 1, "Two.": 2, "Three.": 3, "Four.": 4, "Five.": 5}

    def play(sound, rate, cut):
        marker = int(sound[0])
        played.append(marker)
        if marker == 1:
            started.set()
            deadline = time.monotonic() + 3
            while not cut() and time.monotonic() < deadline:
                time.sleep(0.001)
            if cut():
                interrupted.set()

    v = Voice(make=lambda s: (np.full(10, markers[s], dtype=np.float32), 100), play=play)
    v.say("One. Two. Three.", False)
    assert started.wait(3), "initial playback never started"
    v.say("Four.", False)
    v.hush()
    assert v.say("Five.") is True
    assert interrupted.wait(3), "hush did not interrupt the active playback"
    deadline = time.monotonic() + 3
    while v.speaking() and time.monotonic() < deadline:
        time.sleep(0.001)
    assert played == [1, 5] and not v.speaking()

def test_a_voice_that_fails_says_so():
    def play(*a): raise OSError("no loudspeaker")
    v = quick_voice(play); assert v.say("Delete?") is False and "loudspeaker" in v.error


@pytest.mark.parametrize("said,want", [("Mute.", ("mute", 0)), ("Mute for ten minutes, please.", ("mute", 10)), ("Go to sleep for an hour", ("mute", 60)), ("Stop listening", ("mute", 0)), ("mute for 45 minutes", ("mute", 45)),
    ("Be quiet!", ("quiet", 0)), ("You can talk again.", ("talk", 0)), ("Mute the video", None), ("Mute Spotify for ten minutes", None), ("Find a quiet cafe", None),
    ("Stop the mic.", ("mute", 0)), ("Turn the microphone off for ten minutes", ("mute", 10)), ("Mic off", ("mute", 0)), ("Stop the music", None), ("Stop the microphone test in Word", None)])
def test_sound_commands(said, want): assert sound_command(said) == want


def test_muted_microphone_is_closed(monkeypatch):
    import sys, types
    from audio.ears import microphone
    opened = []
    class In:
        samplerate, channels, dtype = 16000, 1, "int16"
        def __init__(self, callback, **k): self.cb = callback
        def start(self):
            opened.append(1); [self.cb(np.zeros((1280, 1), np.int16), 1280, None, None) for _ in range(3)]
        def close(self,ignore_errors=False): opened.append(-1)
    from audio import local_audio
    fake = types.SimpleNamespace(InputStream=In, PortAudioError=OSError)
    monkeypatch.setattr(local_audio, "audio_backend", lambda: fake)
    monkeypatch.setattr(local_audio, "endpoint", lambda *_: (None, 16000))
    off, muted = threading.Event(), threading.Event(); g = microphone(off, muted); next(g); muted.set()
    threading.Timer(0.3, off.set).start()
    assert list(g) == [] and sum(opened) == 0


def test_sound_is_never_written_or_sent():
    import inspect, re as r
    from audio import ears as E; from audio import voice as V
    code = inspect.getsource(E) + inspect.getsource(V)
    assert not r.search(r"open\(|\.write_|\.save|sf\.|wave|socket|requests|urllib|http", code.replace("out.write(", "").replace('r"https?://', ""))


# --- second review round ----------------------------------------------------------
def test_the_rest_of_a_noisy_stop_is_no_command():
    state = {"busy": True}
    e = ears("W" + "n" * 60 + GAP, ["Hey Jarvis, stop"] + ["Hey Jarvis, stop and then delete all my old files tonight"] * 9, busy=lambda: state["busy"])
    e.on_stop = lambda: state.update(busy=False)
    e.frames = (time.sleep(0.003) or f for f in e.frames)
    assert commands(e) == [] and not state["busy"]


def test_mute_drops_a_half_sentence():
    e = ears("Wccc", ["Hey Jarvis, delete"]); f = e.frames
    e.frames = (([e.forget()] if i == 4 else 0) and x or x for i, x in enumerate(f + [np.full(4, ord("."), np.int16)] * 30))
    assert commands(e) == []


def test_an_error_in_the_text_thread_is_reported():
    lost = []; e = ears("Wccc" + GAP * 3, ["Hey Jarvis, stop"]); e.on_lost = lost.append
    def broken(): raise RuntimeError("bubble")
    e.on_stop = broken; e.frames = (time.sleep(0.005) or f for f in e.frames); e.run(); assert lost and "bubble" in lost[0]


def test_stop_after_other_words_and_a_misheard_name():
    from audio.ears import after_name
    assert is_stop_call(after_name("and so we went home. Hey Travis, stop."))


def test_paths_are_spoken_short():
    from audio.voice import speakable
    assert speakable("I am about to run this command: Remove-Item -LiteralPath 'C:\\Users\\me\\My Files\\holiday plan.txt'. Yes or no?") == "I am about to run this command: Remove-Item -LiteralPath 'holiday plan.txt in My Files'. Yes or no?"
    assert speakable("Saved in C:\\Users\\me\\Documents\\a.txt.") == "Saved in a.txt in Documents."
    assert speakable("Free space on C:\\ is low") == "Free space on C: is low"



# --- sooner ---------------------------------------------------------------------------
def slowly(track, heard, pause=1.5):
    """Like a real microphone, only quicker: the text thread keeps up. Returns the command and when each recording was read."""
    e = ears(track, []); e.silence = pause; read = []
    def to_text(sound): read.append(round(e.now, 1)); return heard(sum(chr(int(x)) not in ".W" for x in sound[::4]))
    e.to_text = to_text; ended = []
    put = e.commands.put; e.commands.put = lambda t: (ended.append(round(e.now, 1)), put(t))
    e.frames = (time.sleep(0.004) or f for f in e.frames)
    return commands(e), read, ended


def test_words_are_read_during_the_pause_and_only_once():
    got, read, ended = slowly("Wccccc" + GAP * 2, lambda n: "Hey Jarvis, open the big folder")  # no end mark: the full pause
    assert got == ["open the big folder"] and len(read) == 1 and read[0] < 1.3 and ended[0] >= 1.9


def test_a_complete_sentence_ends_sooner():
    got, read, ended = slowly("Wccccc" + GAP * 2, lambda n: "Hey Jarvis, open the big folder.")
    assert got == ["open the big folder."] and 1.4 <= ended[0] < 1.9


def test_going_on_after_a_short_pause_keeps_everything():
    got, read, ended = slowly("Wccccc" + "." * 10 + "ccccc" + GAP * 2, lambda n: "Hey Jarvis, open the folder." if n <= 5 else "Hey Jarvis, open the folder and delete nothing.")
    assert got == ["open the folder and delete nothing."] and len(read) == 2


def test_a_shorter_pause_of_the_owner_wins():
    got, read, ended = slowly("Wccccc" + GAP * 2, lambda n: "Hey Jarvis, open the big folder.", pause=0.7)
    assert ended[0] < 1.5


@pytest.mark.parametrize("text,yes", [("Open the folder.", True), ("What time is it?", True), ("Open the folder and.", False), ("Open the", False), ("Stop.", False), ("Open the folder...", False), ("Write a mail to.", False)])
def test_complete(text, yes): assert complete(text) is yes


def test_a_longer_pause_of_the_owner_is_always_kept():
    got, read, ended = slowly("Wccccc" + "." * 45, lambda n: "Hey Jarvis, open the big folder.", pause=2.5)
    assert ended[0] >= 2.9


def test_a_half_sentence_with_a_full_stop(): assert not complete("Send a mail to Tom saying.")


def test_name_then_pause_then_a_change_while_working():
    e = ears("W" + "." * 40 + "ccc" + GAP, ["Hey Jarvis.", "not the red one"]); e.busy = lambda: True
    assert "" in commands(e)  # Conversation.steer() listens then
