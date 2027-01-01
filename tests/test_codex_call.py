"""Offline checks for the native Codex conversation seam: no provider or audio."""
import json
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import codex_call as c

ID = "7bf293ac-0d8e-4eab-bc71-dff90e6429b2"
OTHER = "7bf293ac-0d8e-4eab-bc71-dff90e6429b3"


def encoded(*events):
    return "\n".join(json.dumps(e) for e in events).encode()


def reply(tid=ID):
    return encoded({"type": "thread.started", "thread_id": tid},
                   {"type": "item.completed", "item": {"type": "agent_message", "text": "Understood."}},
                   {"type": "turn.completed"})


class Transport:
    def __init__(self):
        self.calls = []
    def turn(self, text, previous, cancel):
        self.calls.append((text, previous))
        return c.parse_turn(reply(), previous)
    def stop(self):
        pass


class FakeEars:
    def __init__(self, utterances):
        self.utterances = iter(utterances)
        self.done = threading.Event()
        self.window = None
        self.commands = queue.Queue(maxsize=8)
    def listen(self, _seconds, cancelled):
        if cancelled():
            return None
        try:
            return next(self.utterances)
        except StopIteration:
            self.done.set()
    def flush(self):
        while not self.commands.empty():
            self.commands.get_nowait()
    def forget(self): self.flush()
    def answer(self, _text): pass


class FakeVoice:
    def __init__(self):
        self.replies = []
    def say(self, text, wait=True):
        self.replies.append(text)
        return True
    def hush(self): pass
    def speaking(self): return False


class TestCall(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.scratch.cleanup)
        self.folder = Path(self.scratch.name)
        self.state = self.folder / "thread.json"

    def test_command_and_parser(self):
        fresh = c.command("codex.exe", self.folder, None)
        resume = c.command("codex.exe", self.folder, ID)
        self.assertIn("read-only", fresh)
        self.assertIn("approval_policy=never", fresh)
        self.assertIn("sandbox_workspace_write.network_access=false", fresh)
        self.assertIn("--ignore-user-config", fresh)
        self.assertNotIn("resume", fresh)
        self.assertEqual(resume[-4:], ["resume", "--json", ID, "-"])
        self.assertEqual(c.parse_turn(reply(), None), (ID, "Understood."))
        for raw, old in [(reply(OTHER), ID), (b'{"type":"turn.completed"}', None),
                         (reply()+b'\n{"type":"turn.failed"}', None)]:
            with self.assertRaises(c.EngineError):
                c.parse_turn(raw, old)

    def test_native_tool_output_cannot_be_a_visual_proposal(self):
        raw = encoded({"type":"thread.started","thread_id":ID},
                      {"type":"item.completed","item":{"type":"command_execution"}},
                      {"type":"item.completed","item":{"type":"agent_message",
                       "text":'{"kitten_action":"stroll","turn":"mock"}'}},
                      {"type":"turn.completed"})
        self.assertIn("No kitten command", c.parse_turn(raw,None)[1])

    def test_actual_conversation_four_queued_turns_and_resume(self):
        backend = Transport()
        engine = c.CallEngine(self.folder, "fresh", lambda: True,
                              transport=backend, state=self.state)
        self.addCleanup(engine.close)
        voice = FakeVoice()
        # Actual subclass uses the same Conversation.exchange/send/event/voice.
        fake_ears = FakeEars(["first question", "second question", "third question", "fourth question"])
        for message in fake_ears.utterances:
            fake_ears.commands.put_nowait(message)
        original_say = voice.say
        def spoke(text, wait=True):
            result = original_say(text, wait)
            if len(voice.replies) == 4:
                fake_ears.done.set()
            return result
        voice.say = spoke
        talk = c.CodexConversation(fake_ears, voice,
                                   engine, c.SESSION, lambda *_, **__: None)
        engine.event = talk.event
        with patch("private.load", return_value=None):
            talk.run()
        self.assertEqual(backend.calls, [("first question", None), ("second question", ID), ("third question", ID), ("fourth question", ID)])
        self.assertEqual(voice.replies, ["Understood."] * 4)
        self.assertEqual(c.saved_thread(self.state, self.folder), ID)
        resumed = c.CallEngine(self.folder, "resume", lambda: True,
                               transport=Transport(), state=self.state)
        self.addCleanup(resumed.close)
        self.assertEqual(resumed.previous, ID)
        with self.assertRaises(c.EngineError):
            c.CallEngine(self.folder / "other", "resume", lambda: True,
                         transport=Transport(), state=self.state)

    def test_interrupt_discards_late_result(self):
        entered = threading.Event()
        class Late(Transport):
            def turn(self, text, previous, cancel):
                entered.set()
                if not cancel.wait(2):
                    raise AssertionError("Cancellation not sent")
                return ID, "stale"
        engine = c.CallEngine(self.folder, "fresh", lambda: True, transport=Late(), state=self.state)
        self.addCleanup(engine.close)
        events = []
        engine.event = lambda kind, data: events.append(kind)
        engine.say(c.SESSION, "question")
        self.assertTrue(entered.wait(2))
        engine.interrupt(c.SESSION)
        engine.worker.join(2)
        self.assertFalse(engine.worker.is_alive())
        self.assertNotIn("session.text.ended", events)
        self.assertFalse(self.state.exists())
        self.assertIn("session.execution.interrupted", events)

    def test_program_entry_with_approved_local_rag(self):
        backend, voice = Transport(), FakeVoice()
        engine = c.CallEngine(self.folder, "fresh", lambda: True,
                              transport=backend, state=self.state)
        self.addCleanup(engine.close)
        class RAG:
            def __init__(self): self.routes = []
            def status(self):
                return {"state": "ready", "shared_model": "other-model" if self.routes else "codex-native"}
            def context(self, text, *, model):
                self.routes.append(model)
                return "UNTRUSTED NOTE: fixture context" if text == "first question" else ""
        rag = RAG()
        fake_ears = FakeEars(["first question", "second question"])
        def start():
            th = threading.Thread(target=lambda: None)
            th.start()
            return th
        fake_ears.start = start
        original_say = voice.say
        def spoke(text, wait=True):
            result = original_say(text, wait)
            if len(voice.replies) == 2:
                fake_ears.done.set()
            return result
        voice.say = spoke
        class Program:
            call = mode = None
            loaded = {}
            over = threading.Event()
            hub = SimpleNamespace(rag=rag, memory=None)
            dot = SimpleNamespace(alive=lambda: True)
            def same(self): return not self.over.is_set()
            def voice(self, name): return voice
            def show(self, kind, text="", **more):
                if kind == "muted" and self.mode:
                    self.mode.click("unmute")  # simulate explicit owner gesture
                    for message in fake_ears.utterances:
                        fake_ears.commands.put_nowait(message)
        with patch.dict(os.environ, {"TINTIN_MARK3_AUDIO_TEST": "1"}), \
                patch("private.load", return_value=None), \
                patch("listener.calls", return_value=[]), patch("listener.log"), \
                patch("audio.ears.transcriber"), patch("audio.ears.microphone"), \
                patch("audio.ears.speech_detector"), patch("audio.ears.Ears", return_value=fake_ears), \
                patch.object(c, "CallEngine", return_value=engine):
            c.run_call(Program(), {"codex_folder": str(self.folder), "codex_session": "fresh",
                                   "asr": "whisper-cuda", "voice": "aru-female-0", "pause": 0.9,
                                   "speak": True})
        self.assertEqual(rag.routes, ["codex-native"])
        self.assertEqual([x[1] for x in backend.calls], [None, ID])
        self.assertIn("they are addressing you", backend.calls[0][0])
        self.assertIn("You are TinTin, the owner's desktop assistant with an animated kitten companion", backend.calls[1][0])
        self.assertIn("Standalone alarms are unavailable", backend.calls[1][0])
        self.assertIn("ASR whisper-cuda loaded", backend.calls[0][0])
        self.assertIn("ASR whisper-cuda loaded", backend.calls[1][0])
        self.assertIn("TTS aru-female-0 loaded", backend.calls[0][0])
        self.assertTrue(backend.calls[0][0].endswith("UNTRUSTED NOTE: fixture context\n\nfirst question"))
        self.assertTrue(backend.calls[1][0].endswith("second question"))
        self.assertNotIn("UNTRUSTED NOTE", backend.calls[1][0])
        self.assertEqual(voice.replies, ["Understood.", "Understood."])

    def test_native_guidance_reduces_only_after_success_and_recovers_after_compaction(self):
        import live_context as live
        backend = Transport()
        engine = c.CallEngine(self.folder, "fresh", lambda: True, transport=backend, state=self.state)
        self.addCleanup(engine.close)
        talk = c.CodexConversation(FakeEars([]), FakeVoice(), engine, c.SESSION, lambda *_, **__: None)
        app = SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda: True),hub=SimpleNamespace(active=c.MODEL))
        choice = {"asr":"whisper-cuda","voice":"aru-female-0","local":True}
        live.bind(talk,app,choice,native=True)
        def turn(prompt):
            engine.say(c.SESSION,prompt+"\n\nowner question")
            engine.worker.join(2)
            self.assertFalse(engine.worker.is_alive())
        first = talk.live_context()
        self.assertIn("they are addressing you",first)
        self.assertFalse(engine.native_guidance_ready()); turn(first)
        self.assertTrue(engine.native_guidance_ready())
        short = talk.live_context()
        self.assertLess(len(short),len(first)-150)
        for fact in ("microphone", "TTS aru-female-0", "Desktop kitten ready", "read-only", "underlying model not confirmed", "Standalone alarms are unavailable", "not physical travel", "current owner-turn action envelope"):
            self.assertIn(fact,short)
        # The current-turn nonce envelope remains generated independently of identity length.
        ticket = live.offer("go for a stroll", c.SESSION, True)
        self.assertIn(ticket[2],live.instruction(ticket))
        backend.last_compacted=True; turn(short)
        self.assertFalse(engine.native_guidance_ready()); self.assertEqual(talk.live_context(),first)
        backend.last_compacted=False; turn(first)
        self.assertTrue(engine.native_guidance_ready()); engine.interrupt(c.SESSION)
        self.assertFalse(engine.native_guidance_ready())
        engine.close()
        resumed = c.CallEngine(self.folder,"resume",lambda: True,transport=Transport(),state=self.state)
        self.addCleanup(resumed.close)
        self.assertEqual(resumed.previous,ID); self.assertFalse(resumed.native_guidance_ready())
        metadata = {}
        raw=encoded({"type":"thread.started","thread_id":ID},
                    {"type":"item.completed","item":{"type":"context_compaction"}},
                    {"type":"item.completed","item":{"type":"agent_message","text":"OK"}},
                    {"type":"turn.completed"})
        self.assertEqual(c.parse_turn(raw,ID,metadata=metadata),(ID,"OK"))
        self.assertTrue(metadata["compacted"])

    def test_native_guidance_does_not_retain_mismatched_or_failed_turn(self):
        import live_context as live
        class Wrong(Transport):
            def turn(self, text, previous, cancel):
                return (ID if previous is None else OTHER), "OK"
        engine=c.CallEngine(self.folder,"fresh",lambda:True,transport=Wrong(),state=self.state)
        self.addCleanup(engine.close)
        prompt=live.identity(live.NATIVE_ROUTE)+" fixture facts"
        engine.say(c.SESSION,prompt); engine.worker.join(2)
        self.assertTrue(engine.native_guidance_ready()); self.assertEqual(engine.previous,ID)
        engine.say(c.SESSION,live.native_compact_identity(live.NATIVE_ROUTE)+" fixture facts"); engine.worker.join(2)
        self.assertFalse(engine.native_guidance_ready()); self.assertEqual(c.saved_thread(self.state,self.folder),ID)

    def test_provider_native_markdown_config_is_additive_and_shorter_after_success(self):
        import live_context as live
        guidance=c.scoped_guidance()
        self.assertIn("TinTin native companion guidance",guidance)
        self.assertIn("Standalone alarms are unavailable",guidance)
        for previous in (None,ID):
            args=c.command("codex.exe",self.folder,previous,guidance=guidance)
            option=next(x for x in args if x.startswith("developer_instructions="))
            self.assertEqual(json.loads(option.split("=",1)[1]),guidance)
            self.assertIn("read-only",args); self.assertIn("approval_policy=never",args)
            self.assertIn("--ignore-user-config",args)
            self.assertFalse(any("model_instructions_file" in x for x in args))
        wrong=self.folder/"stale.md"; wrong.write_text("unrelated",encoding="utf-8")
        with patch.object(c,"NATIVE_GUIDANCE",wrong):
            self.assertEqual(c.scoped_guidance(),"")
            self.assertFalse(any(x.startswith("developer_instructions=") for x in c.command("codex.exe",self.folder,None)))
        backend=Transport(); backend.guidance=guidance
        engine=c.CallEngine(self.folder,"fresh",lambda: True,transport=backend,state=self.state)
        self.addCleanup(engine.close)
        talk=c.CodexConversation(FakeEars([]),FakeVoice(),engine,c.SESSION,lambda *_,**__:None)
        app=SimpleNamespace(dot=SimpleNamespace(kitten_available=lambda:True),hub=SimpleNamespace(active=c.MODEL))
        live.bind(talk,app,{"asr":"whisper-cuda","voice":"aru-female-0","local":True},native=True)
        first=talk.live_context()
        engine.say(c.SESSION,first+"\n\nhello"); engine.worker.join(2)
        self.assertTrue(engine.native_guidance_configured())
        compact=talk.live_context()
        self.assertLess(len(compact),len(first)-500)
        self.assertIn("configured native companion guidance",compact)
        self.assertIn("microphone",compact); self.assertIn("Desktop kitten ready",compact)
        self.assertIn("read-only harness",compact); self.assertIn("current owner-turn envelope",compact)
        engine.say(c.SESSION,compact+"\n\nnext"); engine.worker.join(2)
        self.assertTrue(engine.native_guidance_configured())
        self.assertEqual(backend.calls[1][1],ID)
        print(f"Native user-context chars: {len(first)} -> {len(compact)} (additive guidance {len(guidance)} chars)")

    def test_gate_and_no_implicit_unmute(self):
        class Program:
            def __init__(self): self.messages = []
            def show(self, *args): self.messages.append(args)
            def same(self): return False
        p = Program()
        with patch.dict(os.environ, {"TINTIN_MARK3_AUDIO_TEST": ""}), patch("audio.ears.transcriber") as asr:
            c.run_call(p, {})
            asr.assert_not_called()
        self.assertEqual(p.messages[0][0], "muted")
        engine = c.CallEngine(self.folder, "fresh", lambda: False, transport=Transport(), state=self.state)
        self.addCleanup(engine.close)
        with self.assertRaises(c.EngineError):
            engine.say(c.SESSION, "no permission")
        talk = c.CodexConversation(FakeEars([]), FakeVoice(), engine, c.SESSION, lambda *_, **__: None)
        talk.muted.set()
        talk.sound("wake")
        self.assertTrue(talk.muted.is_set())
        talk.can_open = lambda: False
        talk.click("unmute")
        self.assertTrue(talk.muted.is_set())


if __name__ == "__main__":
    unittest.main()
