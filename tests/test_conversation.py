import queue
import threading
import time

import pytest

from guard import Question
import conversation as c


class Ears:
    def __init__(self, answers=()):
        self.answers, self.commands, self.window, self.done = list(answers), queue.Queue(), None, threading.Event()
        self.flushed = 0
    def listen(self, seconds, cancelled): return self.answers.pop(0) if self.answers and not cancelled() else None
    def answer(self, text): pass
    def flush(self): self.flushed += 1
    def forget(self): pass


class Voice:
    def __init__(self): self.said = []
    def say(self, text, wait=True): self.said.append(text); return True
    def hush(self): pass
    def speaking(self): return False


class Engine:
    """Answers at once, like the real events."""
    def __init__(self, *replies): self.replies, self.got, self.stops, self.talk = list(replies), [], 0, None
    def say(self, session, text):
        self.got.append(text); r = self.replies.pop(0)
        if r is None: return  # never answers
        e = self.talk.event
        e("session.execution.started", {"sessionID": "s"})
        if isinstance(r, Exception): return e("session.execution.failed", {"sessionID": "s", "error": {"message": str(r)}})
        e("session.text.ended", {"sessionID": "s", "text": r}); e("session.execution.succeeded", {"sessionID": "s"})
    def interrupt(self, session): self.stops += 1


def make(answers=(), replies=(), **k):
    seen, e, v = [], Engine(*replies), Voice()
    t = e.talk = c.Conversation(Ears(answers), v, e, "s", lambda kind, text="", **x: seen.append((kind, text, x)), **k)
    t.seen = seen
    return t


def test_a_sentence_becomes_an_answer():
    t = make(replies=["It is ten."]); t.turn("what time is it")
    assert t.engine.got == ["what time is it"] and t.voice.said == ["It is ten."] and t.seen[-1][0] == "idle"


def test_a_question_of_the_model_is_answered_without_the_name():
    t = make(["the blue one"], ["Which one?", "Done."]); t.turn("open the file")
    assert t.engine.got == ["open the file", "the blue one"] and t.voice.said[-1] == "Done."


def test_only_a_clear_yes_counts():
    for said, good in (("Yes.", True), ("yes, go ahead", True), ("no", False), (None, False), ("yes but not that one", False), ("maybe", False)):
        assert make([said]).ask(Question("May I run: x?", "y.", None), False) is good


def test_critical_needs_the_shown_words_and_a_click_is_not_enough(monkeypatch):
    monkeypatch.setattr(c.secrets, "choice", lambda w: w[0])
    assert make(["Amber falcon."]).ask(Question("May I delete?", "y.", None), True)
    assert not make(["yes"]).ask(Question("May I delete?", "y.", None), True)
    t = make(); t.phrase = "amber falcon"; t.click("yes"); assert t.clicked is None
    t = make(["yes"]); t.ask(Question("May I delete?", "y.", None), True)
    assert not any("falcon" in x for x in t.voice.said) and t.phrase == ""


def test_stop_reaches_the_model_and_is_no_yes():
    t = make(["yes"]); t.halt()
    assert t.engine.stops == 1 and not t.ask(Question("May I run: x?", "y.", None), False)


def test_stop_ends_a_model_that_hangs():
    t = make(replies=[None]); threading.Timer(0.3, t.halt).start(); began = time.monotonic(); t.turn("go")
    assert time.monotonic() - began < 2 and t.voice.said == []


def test_a_failing_model_is_told_plainly():
    t = make(replies=[RuntimeError("429 quota")]); t.turn("go"); assert "limit is used up" in t.voice.said[0]
    t = make(replies=[RuntimeError("boom")]); t.turn("go"); assert "dashboard" in t.voice.said[0]


def test_muted_nothing_is_heard_or_spoken_and_a_click_still_answers():
    t = make(["yes"]); t.sound("mute")
    threading.Timer(0.2, lambda: t.click("yes")).start()
    assert t.ask(Question("May I run: x?", "y.", None), False) and t.voice.said == [] and t.ears.answers == ["yes"]


def test_events_of_other_sessions_do_not_count():
    t = make(); t.event("session.execution.failed", {"sessionID": "other"}); assert not t.ended.is_set()


def test_steps_are_shown_in_plain_words():
    t = make(); t.event("session.tool.input.started", {"sessionID": "s", "id": "1", "name": "read"})
    t.event("session.tool.called", {"sessionID": "s", "id": "1", "input": {"path": "C:/a/letter.txt"}}); assert t.seen[-1][:2] == ("working", "Reading letter.txt")


# --- speaking while the model still writes
def test_only_canonical_final_reply_is_spoken_once():
    t = make(replies=[None]); e = t.event; order = []
    t.voice.say = lambda text, wait=True: order.append((text.strip(), t.ended.is_set())) or True
    def model():
        e("session.execution.started", {"sessionID": "s"}); e("session.text.started", {"sessionID": "s"})
        for d in ("The sky", " is blue today. It", " scatters light. So it"): e("session.text.delta", {"sessionID": "s", "delta": d})
        time.sleep(0.4)
        e("session.text.ended", {"sessionID": "s", "text": "The sky is blue today. It scatters light. So it goes."}); e("session.execution.succeeded", {"sessionID": "s"})
    threading.Timer(0.05, model).start(); t.turn("why")
    assert order == [("The sky is blue today. It scatters light. So it goes.", True)] and t.said.endswith("goes.")


def test_intermediate_tool_narration_is_not_spoken():
    t = make(replies=[None]); e = t.event
    def model():
        e("session.execution.started", {"sessionID": "s"}); e("session.text.ended", {"sessionID": "s", "text": "I look."}); e("session.tool.called", {"sessionID": "s", "id": "1", "input": {}})
        e("session.text.ended", {"sessionID": "s", "text": "Found it."}); e("session.execution.succeeded", {"sessionID": "s"})
    threading.Timer(0.05, model).start(); t.turn("find it"); assert t.voice.said == ["Found it."]


def test_nothing_of_a_stopped_answer_is_spoken_later():
    t = make(replies=[None, "Fresh."]); t.ready.put(("old", "old")); threading.Timer(0.1, t.halt).start(); t.turn("a"); t.ready.put(("old", "old")); t.voice.said.clear(); t.turn("b")
    assert t.voice.said == ["Fresh."]


def test_where_sentences_end():
    assert c.finished("Pi is 3.14 today. And", 0) == 17 and c.finished("1. Open the", 0) == 0 and c.finished("Ask Dr. Smith about it. Then", 0) == 23
    assert c.finished("Run ```a. b c d. e", 0) == 0 and c.finished("Yes. It is", 0) == 0 and c.finished("One two three.", 0) == 0  # more could follow


def test_nothing_takes_the_place_of_an_open_question():
    t = make()
    def listen(seconds, cancelled):
        t.event("session.tool.input.started", {"sessionID": "s", "id": "1", "name": "read"}); t.event("session.tool.called", {"sessionID": "s", "id": "1", "input": {}}); return "yes"
    t.ears.listen = listen
    assert t.ask(Question("May I run: x?", "y.", None), False)
    kinds = [k for k, *_ in t.seen]; assert "working" not in kinds and t.steps
    t.event("session.tool.called", {"sessionID": "s", "id": "2", "input": {}}); assert t.seen[-1][0] == "working"


def test_an_old_mute_timer_does_not_open_the_microphone():
    t = make(); t.sound("mute", 0.004); t.sound("wake"); t.sound("mute"); time.sleep(0.5); assert t.muted.is_set()


def test_the_name_silences_the_rest_of_the_answer_but_not_the_next_one():
    t = make(replies=["One two three. Four five six.", "Next one here."]); said = t.voice.said
    e, real = t.event, t.voice.say
    def say(text, wait=True): said.append(text.strip()); t.woken(); return False
    def model(session, text):
        e("session.execution.started", {"sessionID": "s"}); e("session.text.started", {"sessionID": "s"})
        for d in ("One two three. ", "Four five six. ", "Seven"): e("session.text.delta", {"sessionID": "s", "delta": d})
        e("session.text.ended", {"sessionID": "s", "text": "One two three. Four five six. Seven"}); e("session.execution.succeeded", {"sessionID": "s"})
    t.voice.say, t.engine.say = say, model; t.turn("a")
    assert said == ["One two three. Four five six. Seven"] and any("Seven" in str(x[1]) for x in t.seen)  # still shown
    t.voice.say = real; t.turn("b"); assert "".join(said[1:]).startswith("One two three.") and "Seven" in said[-1]


def test_a_question_of_the_lock_is_heard_after_the_name():
    t = make(["yes"]); t.woken(); assert t.ask(Question("May I run: x?", "y.", None), False) and any("May I run" in x for x in t.voice.said)


# --- a change while the task runs
class Busy(Engine):
    """Works until it is told otherwise."""
    def __init__(self, after): super().__init__(); self.after, self.steers = after, []
    def say(self, session, text, steer=False):
        self.got.append(text); e = self.talk.event
        if not steer:
            e("session.execution.started", {"sessionID": "s"}); e("session.text.started", {"sessionID": "s"}); e("session.text.delta", {"sessionID": "s", "delta": "I take the red one. "})
            threading.Timer(0.2, lambda: (self.talk.woken(), self.talk.ears.commands.put(self.change))).start(); return
        self.steers.append(text); self.after(e)


def busy(after, change="no, the blue one", answers=()):
    t = make(answers); t.engine = Busy(after); t.engine.talk, t.engine.change = t, change; return t


def ending(e, text="Blue it is."):
    e("session.text.started", {"sessionID": "s"}); e("session.text.ended", {"sessionID": "s", "text": text}); e("session.execution.succeeded", {"sessionID": "s"})


def test_a_change_goes_into_the_running_task(monkeypatch):
    monkeypatch.setattr(c, "STEER_S", 0.3); t = busy(ending); rows = []; t.diary = lambda *r: rows.append(r); t.turn("take one")
    assert t.engine.steers == ["no, the blue one"] and t.voice.said[-1] == "Blue it is." and t.ears.commands.empty()
    assert rows[0][:3] == ("take one Then: no, the blue one", "Blue it is.", "done")


def test_a_change_that_crosses_the_end_is_still_answered(monkeypatch):
    monkeypatch.setattr(c, "STEER_S", 1)
    def late(e):
        e("session.execution.succeeded", {"sessionID": "s"})
        threading.Timer(0.3, lambda: (e("session.execution.started", {"sessionID": "s"}), ending(e))).start()
    t = busy(late); t.turn("take one"); assert t.voice.said[-1] == "Blue it is."


def test_only_the_name_opens_the_ears_for_the_change(monkeypatch):
    monkeypatch.setattr(c, "STEER_S", 0.2); t = busy(ending, "", ["the green one"]); t.turn("take one"); assert t.engine.steers == ["the green one"]


def test_a_stop_is_never_turned_into_a_change():
    t = busy(ending); t.engine.say = lambda s, x, steer=False: (Busy.say(t.engine, s, x, steer), t.halt())
    t.turn("take one"); assert t.engine.steers == []


def test_a_change_waits_while_a_question_is_open(monkeypatch):
    monkeypatch.setattr(c, "STEER_S", 0.2); t = busy(ending); t.asking = True
    threading.Timer(0.6, lambda: setattr(t, "asking", False)).start(); began = time.monotonic(); t.turn("take one")
    assert t.engine.steers and time.monotonic() - began > 0.55


def test_a_sentence_for_the_model_is_no_answer_to_a_question():
    t = make(["yes"]); order = []
    real = t.ears.listen; t.ears.listen = lambda *a: (order.append("in"), time.sleep(0.2), order.append("out"), real(*a))[3]
    a = threading.Thread(target=t.hear, args=(1,)); a.start(); time.sleep(0.4); good = t.ask(Question("May I run: x?", "y.", None), False); a.join()
    assert order == ["in", "out", "in", "out"] and good is False  # the yes belonged to the sentence before


def test_notes_go_to_the_model_but_not_into_the_diary():
    t = make(replies=["Ten."]); rows = []; t.recall, t.diary = lambda said: "[Notes]", lambda *r: rows.append(r); t.turn("when")
    assert t.engine.got == ["[Notes]\n\nwhen"] and rows[0][0] == "when" and rows[0][2] == "done"


class Local:
    def __init__(self): self.done = []
    def match(self, said): return {"do": said} if said == "scroll down" else None
    def hands(self): return None
    def run(self, step, hands): self.done.append(step["do"]); return "Done."


def test_a_simple_command_needs_no_model():
    t = make(); t.local = Local(); t.turn("scroll down"); assert t.local.done == ["scroll down"] and t.engine.got == [] and t.voice.said == ["Done."] and t.seen[-1][0] == "idle"


def test_a_simple_command_beside_a_running_task(monkeypatch):
    t = busy(ending, "scroll down"); t.local = Local()
    threading.Timer(0.6, lambda: ending(t.event)).start(); t.turn("take one")
    assert t.local.done == ["scroll down"] and t.engine.steers == [] and t.voice.said[-2:] == ["Done.", "Blue it is."]


def test_a_stop_while_the_notes_are_looked_up_is_kept():
    t = make(replies=["Ten."]); t.recall = lambda said: t.halt() or ""; t.turn("when"); assert t.engine.got == [] and t.voice.said == []


def test_a_stop_while_the_message_is_on_its_way_reaches_the_model():
    t = make(); t.engine.say = lambda s, x: (t.halt(), t.engine.got.append(x)); t.turn("when"); assert t.engine.got == ["when"] and t.engine.stops == 2


def test_a_stop_empties_the_queue():
    t = make(); real = t.ears.commands; t.ears.flush = lambda: [real.get_nowait() for _ in range(real.qsize())]; real.put(""); t.halt(); assert real.empty()


@pytest.mark.parametrize("said", ["Why, yes.", "Why yes?", "I didn't say yes.", "Yes?  Why?", "What if I say yes?", "yes yes no", ""])
def test_only_a_clear_yes_is_a_yes(said):
    from conversation import YES, norm
    assert norm(said) not in YES


def test_mark3_local_kitten_voice_commands_without_model():
    t = make(); actions = []
    t.kitten_action = lambda name: actions.append(name) or True
    for phrase in ("TinTin, go for a stroll", "TinTin recall", "stop strolling", "close kitten"):
        t.turn(phrase)
    assert actions == ["stroll", "recall", "idle", "close"]
    assert not t.engine.got


def test_mark3_comet_correction_is_exact():
    t = make(replies=("Ready.",)); t.turn("Can you open comment browser and show the home page?")
    assert "Comet browser" in t.engine.got[0] and "comment browser" not in t.engine.got[0]

# Call mode consumes complete owner utterances from the existing Ears FIFO.
def make_fifo_call():
    ears=Ears()
    ears.commands=queue.Queue(maxsize=8)
    def flush():
        while not ears.commands.empty(): ears.commands.get_nowait()
    ears.flush=ears.forget=flush
    seen=[]
    engine=Engine()
    t=c.CallConversation(ears,Voice(),engine,"same",lambda kind,text="",**_:seen.append((kind,text)))
    t.seen=seen
    engine.talk=t
    return t


def test_call_fifo_preserves_active_turn_and_three_followups_same_session():
    t=make_fifo_call()
    sent,before=[],[]
    started,release=threading.Event(),threading.Event()
    t.before=lambda said,new: before.append((said,new)) or True
    def send(session,text,**kw):
        assert not kw.get("steer")
        sent.append((session,text))
        def finish():
            if text=="prompt1":
                started.set()
                assert release.wait(3)
            t.event("session.text.ended",{"sessionID":session,"text":"Done "+text+"."})
            t.event("session.execution.succeeded",{"sessionID":session})
        t.event("session.execution.started",{"sessionID":session})
        threading.Thread(target=finish,daemon=True).start()
    t.engine.say=send
    t.ears.commands.put_nowait("prompt1")
    worker=threading.Thread(target=t.run,daemon=True)
    worker.start()
    assert started.wait(2)
    for x in ("prompt2","prompt3","prompt4"): t.ears.commands.put_nowait(x)
    deadline=time.monotonic()+2
    while not any("3 follow-up" in x[1] for x in t.seen) and time.monotonic()<deadline: time.sleep(.02)
    assert sent==[("same","prompt1")] and t.engine.stops==0
    release.set()
    deadline=time.monotonic()+4
    while len(t.voice.said)<4 and time.monotonic()<deadline: time.sleep(.02)
    t.quit.set(); worker.join(2)
    assert sent==[("same",f"prompt{i}") for i in range(1,5)]
    assert before==[(f"prompt{i}",i==1) for i in range(1,5)]
    assert t.voice.said==[f"Done prompt{i}." for i in range(1,5)]
    assert t.ears.commands.empty() and t.engine.stops==0


def test_call_completion_race_does_not_discard_queued_followup():
    t=make_fifo_call()
    sent=[]
    def send(session,text,**kw):
        sent.append(text)
        t.event("session.execution.started",{"sessionID":session})
        t.event("session.text.ended",{"sessionID":session,"text":"Which one?" if len(sent)==1 else "Done."})
        t.event("session.execution.succeeded",{"sessionID":session})
        if len(sent)==1:
            t.ears.commands.put_nowait("The other one")
    t.engine.say=send
    t.ears.listen=lambda *_:pytest.fail("ordinary model question must not consume FIFO as approval")
    t.ears.commands.put_nowait("first")
    worker=threading.Thread(target=t.run,daemon=True); worker.start()
    deadline=time.monotonic()+3
    while len(t.voice.said)<2 and time.monotonic()<deadline: time.sleep(.02)
    t.quit.set(); worker.join(2)
    assert sent==["first","The other one"]
    assert t.engine.stops==0


def test_call_spoken_approval_does_not_consume_followup_and_hangup_clears_queue():
    t=make_fifo_call()
    t.ears.commands.put_nowait("queued instruction")
    t.ears.answers=["yes"]
    assert t.ask(Question("May I run this specific action?", "Description.", None), False)
    assert t.ears.commands.qsize()==1
    t.working=True
    t.ears.on_end_call()
    assert t.quit.is_set() and t.stopped.is_set() and t.muted.is_set()
    assert t.ears.commands.empty() and t.engine.stops==1
    t.click("unmute")
    assert t.muted.is_set()
    assert not t.ask(Question("May I perform something else?", "", None), False)


def test_call_mute_drops_pending_queue_but_does_not_interrupt_active_task():
    t=make_fifo_call()
    t.ears.commands.put_nowait("queued instruction")
    t.working=True
    t.sound("mute")
    assert t.ears.commands.empty() and t.muted.is_set()
    assert t.engine.stops==0
    t.click("unmute")
    assert t.ears.commands.empty() and not t.muted.is_set()
    t.ears.commands.put_nowait("queued another")
    t.sit("changed",10)
    assert t.ears.commands.empty()

def test_call_end_speech_cancels_pending_approval_immediately():
    t=make_fifo_call()
    listened=threading.Event()
    result=[]
    def listen(seconds,cancelled):
        listened.set()
        deadline=time.monotonic()+3
        while not cancelled() and time.monotonic()<deadline: time.sleep(.01)
        assert cancelled()
        return None
    t.ears.listen=listen
    t.ears.commands.put_nowait("queued step")
    t.working=True
    thread=threading.Thread(target=lambda:result.append(t.ask(Question("May I do this?", "", None),False)),daemon=True)
    thread.start()
    assert listened.wait(2)
    t.ears.on_end_call()
    thread.join(2)
    assert result==[False] and t.ears.commands.empty()
    assert t.quit.is_set() and t.stopped.is_set() and t.muted.is_set()
