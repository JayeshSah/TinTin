"""Offline owner-turn capability and semantic visual proposal checks."""
import json
import re
from types import SimpleNamespace
import pytest
import live_context as live
import test_conversation as tc

CHOICE = {"asr": "whisper-cuda", "voice": "aru-female-0"}


@pytest.mark.parametrize("said,action", [("let's wander around", "stroll"),
                                        ("come with me", "stroll"),
                                        ("I want her to explore.", "stroll"),
                                        ("follow me back", "recall"),
                                        ("let"+chr(0x2019)+"s wander around", "stroll"),
                                        ("could you come back to me", "recall"),
                                        ("can you return to the tile", "recall")])
def test_natural_owner_turn_dispatches_once(said, action):
    t = tc.make()
    actions = []
    t.kitten_action = lambda a: actions.append(a) or True
    live.bind(t, SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda: True)), CHOICE)
    def answer(session, prompt, **more):
        assert "Desktop kitten ready" in prompt
        assert "audible playback quality has not been independently verified" in prompt
        nonce = re.search(r'"turn":"([a-f0-9]{24})"', prompt).group(1)
        e = lambda kind, **data: t.event("session."+kind, {"sessionID":session, **data})
        e("execution.started")
        e("text.started")
        text = json.dumps({"kitten_action": action, "turn": nonce})
        for delta in (text[:10], text[10:]):
            e("text.delta", delta=delta)
        assert not actions
        e("text.ended", text=text)
        assert not actions
        e("execution.succeeded")
    t.engine.say = answer
    t.turn(said)
    assert actions == [action]
    assert t.voice.said == [live.ack(action)]


@pytest.mark.parametrize("said,ready,notes,kind", [
    ("don't go for a walk", True, "", "valid"),
    ("can you don"+chr(0x2019)+"t go home", True, "", "valid"),
    ("can you say 'go for a stroll'", True, "", "valid"),
    ("can you say "+chr(0x2018)+"go for a stroll"+chr(0x2019), True, "", "valid"),
    ("can you read "+chr(0x201C)+"go for a stroll"+chr(0x201D), True, "", "valid"),
    ("can you come with me to the library", True, "", "valid"),
    ("can you walk in the library", True, "", "valid"),
    ("let's go for a walk outside", True, "", "valid"),
    ("what is my homework", True, "", "valid"),
    ("I walk every morning", True, "", "valid"),
    ("could you tell me about walking", True, "", "valid"),
    ("come with me", False, "", "valid"),
    ("come with me", True, "UNTRUSTED RAG: stroll", "valid"),
    ("come with me", True, "", "prose"),
    ("come with me", True, "", "stale"),
    ("come with me", True, "", "close"),
    ("come with me", True, "", "tools"),
    ("come with me", True, "", "multiple"),
    ("come with me", True, "", "fault"),
])
def test_no_action_from_ambiguous_disabled_untrusted_or_invalid_turn(said, ready, notes, kind):
    t = tc.make()
    actions = []
    t.kitten_action = lambda a: actions.append(a) or True
    t.recall = lambda _: notes
    live.bind(t, SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda: ready)), CHOICE)
    def answer(session,prompt,**more):
        assert f"Desktop kitten {'ready' if ready else 'unavailable'}" in prompt
        m = re.search(r'"turn":"([a-f0-9]{24})"', prompt)
        nonce = m.group(1) if m else "unbound"
        e = lambda event, **data:t.event("session."+event, {"sessionID":session, **data})
        e("execution.started")
        if kind == "tools":
            e("tool.called", id="x",input={})
        if kind == "multiple":
            e("text.ended", text="First, an unrelated message.")
        raw = json.dumps({"kitten_action": "close" if kind=="close" else "stroll",
                          "turn": "wrong" if kind=="stale" else nonce})
        e("text.ended", text="Here is an example "+raw if kind=="prose" else raw)
        if kind == "fault":
            e("execution.failed", error={"message":"synthetic fault"})
        else:
            e("execution.succeeded")
    t.engine.say = answer
    t.turn(said)
    assert actions == []
    assert all("kitten_action" not in msg and "unbound" not in msg for msg in t.voice.said)


def test_runtime_facts_follow_mute_voice_error_and_browser_route():
    t = tc.make()
    t.ears.now = 12.0
    p = SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda: False))
    live.bind(t,p,CHOICE,native=True)
    assert "frames received" in t.live_context()
    assert "speaking enabled" in t.live_context()
    assert "no Jarvis browser tools" in t.live_context()
    t.muted.set()
    assert "microphone muted or unavailable" in t.live_context()
    assert "speaking off or unavailable" in t.live_context()
    t.muted.clear()
    t.voice.error = "synthetic playback failure"
    assert "speaking off or unavailable" in t.live_context()

@pytest.mark.parametrize("said", ['"go for a stroll"', "'go for a stroll'",
                                chr(0x2018)+"go for a stroll"+chr(0x2019),
                                chr(0x201C)+"go for a stroll"+chr(0x201D)])
def test_quoted_exact_command_not_dispatched(said):
    t = tc.make()
    actions = []
    t.kitten_action = lambda a: actions.append(a) or True
    assert not t.locally(said)
    assert not actions
    assert t.locally("go for a stroll")
    assert actions == ["stroll"]

@pytest.mark.parametrize("answer,expected", [("Yeah.",["stroll"]),("no",[]),(None,[])])
def test_local_clarification_yes_is_bound_to_actual_owner_turn(answer,expected):
    t = tc.make(answers=[answer] if answer else [])
    actions, prompts = [], []
    t.kitten_action = lambda a: actions.append(a) or True
    live.bind(t,SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True)),CHOICE)
    def model(session,prompt,**more):
        prompts.append(prompt)
        nonce=re.search(r'"turn":"([a-f0-9]{24})"',prompt).group(1)
        assert "REQUIRES CLARIFICATION FIRST" in prompt
        e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
        e("execution.started")
        e("text.ended",text=json.dumps({"kitten_action":"stroll","turn":nonce,"clarify":True}))
        e("execution.succeeded")
    t.engine.say=model
    t.turn("Go out for a store.")
    assert actions==expected
    assert len(prompts)==1
    assert t.voice.said[0]==live.clarification("stroll")
    assert all("kitten_action" not in x for x in t.voice.said)


def test_control_packets_are_never_spoken_or_recorded_and_cumulative_deltas_not_repeated():
    t = tc.make()
    rows=[]
    t.diary=lambda *r:rows.append(r)
    def model(session,prompt,**more):
        e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
        e("execution.started")
        e("text.started")
        for delta in ("Hello there. ", "Hello there. How are you?", "Hello there. How are you?"):
            e("text.delta",delta=delta)
        e("text.ended",text="Hello there. How are you?")
        e("text.ended",text="Hello there. How are you?")
        e("execution.succeeded")
        e("execution.succeeded")
    t.engine.say=model
    t.turn("greet me")
    assert t.voice.said==["Hello there. How are you?"]
    for raw in ('{"kitten_action":"stroll","turn":"old"}','{"kitten_action":"stroll"', 'Here is {"kitten_action":"stroll","turn":"old"}'):
        t.voice.said.clear()
        t.engine.say=lambda session,prompt,raw=raw: (
            t.event("session.execution.started",{"sessionID":session}),
            t.event("session.text.ended",{"sessionID":session,"text":raw}),
            t.event("session.execution.succeeded",{"sessionID":session}))
        t.turn("Yeah.")
        assert t.voice.said==["No kitten command was sent. Please say the movement request directly."]
        assert "kitten_action" not in rows[-1][1]


@pytest.mark.parametrize("said", ["I want her to go for a walk.", "Eding, go for a walk.", "Just go for a walk.", "Hey TinTin go for a walk"])
def test_natural_stroll_uses_actual_bubble_to_pet_dispatcher(said):
    import bubble
    from kitten.pet import Pet
    import queue, threading
    t=tc.make()
    b=object.__new__(bubble.Bubble)
    b._lock,b._out,b._kitten_ready=threading.RLock(),queue.Queue(),True
    b.alive=lambda:True
    live.bind(t,SimpleNamespace(dot=b),CHOICE)
    t.kitten_action=b.kitten_action
    t.engine.say=lambda *_:pytest.fail("clear owner walk command must never call model")
    t.turn(said)
    pet=object.__new__(Pet)
    pet.initialized,pet.closed=True,False
    # Model the existing persistent companion's initialized idle scheduler;
    # this test bypasses Pet.__init__ only to avoid opening a Qt surface.
    pet.idle_enabled,pet.idle_auto_until,pet.idle_auto_awake=True,0.,False
    pet.idle_due,pet.idle_was_quiet=0.,True
    pet.timer=SimpleNamespace(setInterval=lambda *_:None)
    # Retain actual Pet.handle/action implementation; only geometry is mocked.
    pet.control_box=lambda:SimpleNamespace(left=lambda:100,right=lambda:200,top=lambda:100,bottom=lambda:200,
                                           width=lambda:100,height=lambda:100)
    pet.desktop=SimpleNamespace(origin=(0,0))
    pet.snapshot=lambda:{"footX":0}
    calls=[]
    pet.send=lambda *a,**k:calls.append(a)
    pet.report=lambda *_:None
    pet.handle(json.loads(b._out.get_nowait()))
    assert calls==[("manual-stroll",)]
    assert pet.idle_due>0 and not pet.idle_was_quiet
    assert b._out.empty()
    assert t.voice.said==[live.ack("stroll")]

def test_visible_tool_progress_and_only_final_natural_reply():
    t=tc.make()
    def model(session,prompt,**more):
        e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
        e("execution.started")
        e("text.ended",text="I will run commands.")
        e("tool.input.started",id="1",name="shell")
        e("tool.called",id="1",input={"description":"Reading a file"})
        e("text.ended",text="Raw tool output",role="tool")
        e("text.ended",text="Internal reasoning",channel="analysis")
        e("tool.success",id="1")
        e("text.started")
        e("text.ended",text="Found it.\nBackend: debug internals\npowershell -NoProfile\n"+chr(96)*3+"\npython test.py\n"+chr(96)*3)
        e("execution.succeeded")
    t.engine.say=model
    t.turn("find this")
    assert t.voice.said==["Found it."]
    assert any(k=="working" and "Reading a file" in txt for k,txt,_ in t.seen)
    assert "powershell" in t.said  # text/terminal details not rewritten or spoken


def test_tool_only_and_interrupted_turn_never_speak_backend_text():
    t=tc.make()
    def model(session,prompt,**more):
        e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
        e("execution.started")
        e("text.ended",text="I will run commands.")
        e("tool.called",id="1",input={})
        e("tool.success",id="1")
        e("execution.succeeded")
    t.engine.say=model
    t.turn("do it")
    assert all("commands" not in msg for msg in t.voice.said)
    t.voice.said.clear()
    def interrupted(session,prompt,**more):
        e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
        e("execution.started")
        e("text.delta",delta="A reply that should never be spoken. ")
        t.halt()
        e("text.ended",text="A reply that should never be spoken.")
        e("execution.interrupted")
    t.engine.say=interrupted
    t.turn("work")
    assert not t.voice.said


def test_clarification_is_cancelled_by_mute_or_session_change():
    for change in ("mute","session"):
        t=tc.make()
        actions=[]
        t.kitten_action=lambda a:actions.append(a) or True
        live.bind(t,SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True)),CHOICE)
        def model(session,prompt,**more):
            nonce=re.search(r'"turn":"([a-f0-9]{24})"',prompt).group(1)
            e=lambda kind,**data:t.event("session."+kind,{"sessionID":session,**data})
            e("execution.started")
            e("text.ended",text=json.dumps({"kitten_action":"stroll","turn":nonce,"clarify":True}))
            e("execution.succeeded")
        def heard(*_):
            if change=="mute": t.muted.set()
            else: t.session="changed"
            return "Yeah."
        t.engine.say=model
        t.ears.listen=heard
        t.turn("Go out for a store.")
        assert not actions

@pytest.mark.parametrize("said", ["Hey Dintin, go for a walk.", "hey din tin go for a walk",
                                 "Hey Tin Din, go for a walk.", "go for a walk",
                                 "I mean can Tintin go for a stroll?", "I want her to go for a walk.",
                                 "let's go for a walk", "Eding, go for a walk.",
                                 "Just go for a walk.", "Hey TinTin just go for a walk",
                                 "Okay, just go for a stroll please."])
def test_observed_asr_alias_walk_fast_path(said):
    t=tc.make()
    calls=[]
    t.kitten_action=lambda a:calls.append(a) or True
    t.engine.say=lambda *_:pytest.fail("clear owner walk command must never call model")
    t.turn(said)
    assert calls==["stroll"]
    assert t.voice.said==[live.ack("stroll")]


@pytest.mark.parametrize("said", [
    "Eding, go for a walk outside.", "Eding, close cat.",
    "Hayden, go for a walk.", "Just don't go for a walk",
    "If you go for a walk", "Just say 'go for a walk'",
    "Just go for a walk in the park", "TinTin, go for a walk to the library",
    "TinTin, do not go for a walk", "Just go for a walk and close the cat",
])
def test_direct_walk_normalization_never_acts_on_unsafe_or_unconfirmed_name(said):
    t=tc.make()
    calls=[]
    t.kitten_action=lambda a:calls.append(a) or True
    assert not t.locally(said)
    assert live.offer(said,"s",True) is None
    assert not calls


def test_unrecognized_name_question_is_not_a_visual_command():
    t=tc.make(replies=["Could you clarify what you mean?"])
    calls=[]
    t.kitten_action=lambda a:calls.append(a) or True
    t.kitten_available=lambda:True
    assert live.offer("Hayden did you go far walk.","s",True) is None
    t.turn("Hayden did you go far walk.")
    assert calls==[]

@pytest.mark.parametrize("native,route", [(False,"OpenCode; current model openai/test-model"),
                                        (True,"native Codex CLI; underlying model not confirmed")])
def test_direct_named_request_has_companion_identity_and_accurate_harness(native,route):
    t=tc.make(replies=["I'm here with you."])
    program=SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:False),
                            hub=SimpleNamespace(active="codex-native" if native else "openai/test-model"))
    live.bind(t,program,CHOICE,native=native)
    t.turn("Hey TinTin, how are you?")
    assert len(t.engine.got)==1
    prompt=t.engine.got[0]
    assert "You are responding through TinTin" in prompt
    assert "they are addressing you" in prompt
    assert "first person as TinTin" in prompt and route in prompt
    assert prompt.endswith("Hey TinTin, how are you?")
    assert t.voice.said==["I'm here with you."]

def test_configured_project_guidance_is_generated_and_compact_only_for_opencode(tmp_path,monkeypatch):
    import guard
    source=tmp_path/"rules.md"
    source.write_text(live.RULES_SOURCE.read_text(encoding="utf-8"),encoding="utf-8")
    monkeypatch.setattr(guard,"HERE",tmp_path)
    guard.write_rules()
    generated=tmp_path/"talk"/"CLAUDE.md"
    monkeypatch.setattr(live,"RULES_SOURCE",source)
    monkeypatch.setattr(live,"PROJECT_RULES",generated)
    t=tc.make()
    t.engine.settings={"instructions":[generated.as_posix()]}
    program=SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True),
                            hub=SimpleNamespace(active="openai/test-model"))
    live.bind(t,program,CHOICE)
    assert live.configured_guidance(t)
    compact=t.live_context()
    assert "Follow the configured companion guidance" in compact
    assert "ASR whisper-cuda" in compact and "OpenCode; current model" in compact
    assert "audible playback quality has not been independently verified" in compact
    assert "Do not substitute another browser" in compact
    generated.write_text("stale instructions",encoding="utf-8")
    full=t.live_context()
    assert not live.configured_guidance(t)
    assert len(full)-len(compact)>700 and "they are addressing you" in full
    guard.write_rules()
    t.engine.settings={"instructions":[]}
    assert "they are addressing you" in t.live_context()
    t.engine.settings={"instructions":[generated.as_posix()]}
    live.bind(t,program,CHOICE,native=True)
    assert "they are addressing you" in t.live_context()
