"""Mocked native handoff contract. No OS launch, provider, or audio."""
import threading
import unittest
from pathlib import Path
import tempfile
from codex_call import CallEngine, EngineError, SESSION, save_thread

TID="7bf293ac-0d8e-4eab-bc71-dff90e6429b2"
OTHER="7bf293ac-0d8e-4eab-bc71-dff90e6429b3"
class Transport:
    def __init__(self): self.calls=[]
    def turn(self, prompt, prior, cancel):
        self.calls.append((prompt, prior)); return TID,"Done"
    def stop(self): pass

class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name); self.state=self.folder/"state.json"
        self.transport=Transport(); self.launched=[]; self.permitted=True
    def build(self, mode):
        return CallEngine(self.folder, mode, lambda:self.permitted,
                          state=self.state,transport=self.transport)
    def open(self, engine, idle=lambda:True):
        return engine.handoff(idle, self.launched.append)
    def test_fresh_never_reveals_old_saved_session(self):
        save_thread(self.state,self.folder,TID); engine=self.build("fresh")
        self.assertFalse(self.open(engine)); self.assertEqual(self.launched,[])
        self.assertEqual(self.transport.calls,[])
    def test_exact_resume_without_model_and_blocks_second_writer(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        self.assertTrue(self.open(engine)); self.assertEqual(self.launched,["codex://threads/"+TID])
        self.assertFalse(engine.can_open()); self.assertFalse(self.open(engine))
        with self.assertRaises(EngineError): engine.say(SESSION,"do not send")
        self.assertEqual(self.transport.calls,[])
    def test_fresh_works_after_one_completed_turn(self):
        engine=self.build("fresh"); engine.say(SESSION,"fixture")
        engine.worker.join(3); self.assertFalse(engine.worker.is_alive())
        self.assertEqual(self.transport.calls,[("fixture",None)])
        self.assertTrue(self.open(engine)); self.assertEqual(self.launched,["codex://threads/"+TID])
    def test_idle_policy_and_worker_gate(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        self.assertFalse(self.open(engine,lambda:False)); engine.in_turn=True
        self.assertFalse(self.open(engine)); engine.in_turn=False
        e=threading.Event(); engine.worker=threading.Thread(target=e.wait)
        engine.worker.start(); self.addCleanup(engine.worker.join,3); self.addCleanup(e.set)
        self.assertFalse(self.open(engine)); self.assertEqual(self.launched,[])
    def test_stale_saved_id_or_workspace_cannot_launch(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        save_thread(self.state,self.folder,OTHER); self.assertFalse(self.open(engine))
        save_thread(self.state,self.folder/"other",TID); self.assertFalse(self.open(engine))
        self.assertEqual(self.launched,[])
    def test_permission_denied_or_closed_cannot_launch(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        self.permitted=False; self.assertFalse(self.open(engine))
        self.permitted=True; engine.close(); self.assertFalse(self.open(engine))
        self.assertEqual(self.launched,[])
    def test_launch_error_keeps_durable_reservation(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        def fail(uri): raise OSError("fixture")
        self.assertFalse(engine.handoff(lambda:True,fail)); self.assertFalse(engine.can_open())
        with self.assertRaisesRegex(EngineError,"Choose Fresh"): self.build("resume")
        self.assertFalse(self.open(engine)); self.assertEqual(self.launched,[])
    def test_restart_switch_and_fresh_session(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        older=self.build("resume")  # another already loaded runtime may not write stale state
        self.assertTrue(self.open(engine)); engine.close()
        self.assertFalse(older.can_open()); self.assertFalse(self.open(older))
        with self.assertRaises(EngineError): older.say(SESSION,"do not send")
        with self.assertRaisesRegex(EngineError,"reserved.*Fresh"): self.build("resume")
        self.assertEqual(self.transport.calls,[])
        # Fresh is the explicit escape; it must not resume the old identifier.
        fresh=self.build("fresh")
        self.assertTrue(fresh.can_open()); self.assertFalse(self.open(fresh))
        self.transport.turn=lambda prompt,prior,cancel: (self.transport.calls.append((prompt,prior)) or (OTHER,"Done"))
        fresh.say(SESSION,"new fixture"); fresh.worker.join(3)
        self.assertEqual(self.transport.calls,[("new fixture",None)])
        resumed=self.build("resume"); self.assertEqual(resumed.previous,OTHER)
        self.assertFalse(older.can_open())
    def test_fresh_must_not_clear_reservation_on_same_uuid(self):
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        self.assertTrue(self.open(engine)); fresh=self.build("fresh")
        with self.assertRaisesRegex(EngineError,"reserved"):
            save_thread(self.state,self.folder,TID)
        fresh.say(SESSION,"wrong id fixture"); fresh.worker.join(3)
        self.assertIsNone(fresh.previous)
        with self.assertRaisesRegex(EngineError,"reserved.*Fresh"): self.build("resume")
    def test_failed_reservation_never_dispatches_uri(self):
        from unittest.mock import patch
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        with patch("codex_call.save_thread",side_effect=OSError("fixture")):
            self.assertFalse(self.open(engine))
        self.assertTrue(engine.can_open()); self.assertEqual(self.launched,[])
    def test_status_uses_same_guard_without_exposing_uuid(self):
        save_thread(self.state,self.folder,TID); fresh=self.build("fresh")
        fs=fresh.handoff_status(lambda:True)
        self.assertFalse(fs["available"]); self.assertIn("first prompt",fs["reason"])
        engine=self.build("resume")
        self.assertFalse(engine.handoff_status(lambda:False)["available"])
        engine.in_turn=True
        self.assertFalse(engine.handoff_status(lambda:True)["available"])
        engine.in_turn=False
        ready=engine.handoff_status(lambda:True)
        self.assertTrue(ready["available"]); self.assertNotIn(TID,str(ready))
        self.assertEqual(self.launched,[])
        self.assertTrue(self.open(engine)); self.assertFalse(engine.handoff_status(lambda:True)["available"])
        self.assertEqual(self.transport.calls,[])
    def test_actual_call_entry_and_explicit_dashboard_callback(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        import codex_call as c
        from test_codex_call import FakeEars, FakeVoice
        save_thread(self.state,self.folder,TID); engine=self.build("resume")
        ears=FakeEars([]); voice=FakeVoice(); results=[]
        def start():
            t=threading.Thread(target=lambda:None); t.start(); return t
        ears.start=start
        class Program:
            def __init__(self):
                self.call=self.mode=None; self.loaded={}; self.over=threading.Event()
                self.dot=SimpleNamespace(alive=lambda:True)
                self.hub=SimpleNamespace(rag=None,memory=None)
                self.call_session_open=True; self.checked=False
            def same(self): return not self.over.is_set()
            def voice(self,name): return voice
            def show(self,kind,text="",**more):
                if kind!="muted" or self.mode is None or self.checked: return
                self.checked=True
                results.append(self.hub.codex_window_status()["available"])
                results.append(self.hub.show_window())  # active call: no handoff
                self.call_session_open=False
                ears.commands.put_nowait("queued fixture")
                results.append(self.hub.show_window())  # queue must not be discarded
                self.assert_queue=ears.commands.qsize(); ears.flush()
                results.append(self.hub.codex_window_status()["available"])
                results.append(self.hub.show_window())  # idle explicit opening only
                self.mode.click("unmute")  # app and TinTin cannot write simultaneously
                results.append(self.mode.muted.is_set())
                ears.done.set(); self.over.set()
        program=Program()
        with patch.dict(os.environ,{"TINTIN_MARK3_AUDIO_TEST":"1"}), \
                patch("private.load",return_value=None),patch("listener.calls",return_value=[]), \
                patch("listener.log"),patch("audio.ears.transcriber"),patch("audio.ears.microphone"), \
                patch("audio.ears.speech_detector"),patch("audio.ears.Ears",return_value=ears), \
                patch.object(c,"CallEngine",return_value=engine), \
                patch.object(c.os,"startfile",side_effect=self.launched.append):
            c.run_call(program,{"codex_folder":str(self.folder),"codex_session":"resume",
                                "asr":"fixture","voice":"fixture","pause":0.9,"speak":False})
        self.assertEqual(results,[False,False,False,True,True,True])
        self.assertEqual(program.assert_queue,1)
        self.assertFalse(program.hub.show_window())  # callback retired on cleanup
        self.assertFalse(program.hub.codex_window_status()["available"])
        self.assertEqual(self.launched,["codex://threads/"+TID]); self.assertEqual(self.transport.calls,[])

if __name__ == "__main__": unittest.main()
