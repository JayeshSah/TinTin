from pathlib import Path
import copy, json, os, re, sys, tempfile, unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT
# Stage-first imports; no production app launched.
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(STAGE))
from playwright.sync_api import sync_playwright
HTML=(STAGE/"dashboard.html").read_text("utf8")
TASKS=["check one","check two","check three","check four","check five","check six"]
BASE={
"active":"claude-call","nemotron_available":False,"codex_window":{"available":False,"reason":"No completed TinTin Codex conversation."},"settings":{
 "harness":"opencode","model":"claude-call","setup_seen":False,"setup_suppressed":False,"codex_folder":"","codex_session":"fresh","reuse_jarvis_openrouter":False,
 "listen":False,"pause":1.0,"voice":"aru-female-0","speech_rate":1.5,"asr":"whisper-cuda","input_device":"","output_device":"",
 "speak":True,"local":True,"kitten_enabled":True,"kitten_coat":"Ginger Cream","kitten_scale":1.2,"diary":False,"search":False,"tasks":3
},
"makers":[{"id":"openai","name":"OpenAI API","group":"key","how":"key","connected":True,"key":"","pick":"openai/test","models":[{"id":"openai/test","name":"Example model","mark":{"result":"ready","passed":{n:True for n in TASKS},"answer_s":0.4,"at":"synthetic"}},{"id":"openai/next","name":"Next model","mark":None}]},
{"id":"google","name":"Gemini API","group":"key","how":"key","connected":False,"key":"","models":[],"pick":""},
{"id":"ollama","name":"Ollama","group":"pc","how":"none","connected":False,"key":"","models":[],"pick":""}],
"tasks":TASKS,"testing":None,"login":None,"study":{"goal":"","tasks":[],"done":[],"focus":25,"rest":5,"reminders":False,"seconds":0,"phase":"ready","active":False,"paused":False,"task":"","notice":""},
"private":None,"rag":{"state":"Disabled"},"audio_devices":{"input":[{"name":"Fixture mic"}],"output":[{"name":"Fixture speaker"}]},"audio_status":"Select a device.","audio_test":True,"kitten_appearance_status":"","status":"Microphone off","error":"","activity":[],"running":[]}
class Dashboard(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.p=sync_playwright().start()
  exe=os.environ.get("TINTIN_TEST_CHROMIUM")
  cls.browser=cls.p.chromium.launch(headless=True,**({"executable_path":exe} if exe else {}))
 @classmethod
 def tearDownClass(cls):
  cls.browser.close(); cls.p.stop()
 def make(self,width=560,height=760,scale=1,route="opencode",seen=False):
  self.state=copy.deepcopy(BASE); self.state["settings"]["harness"]=route;self.state["settings"]["setup_seen"]=seen
  self.calls=[];self.errors=[];self.unexpected=[]
  ctx=self.browser.new_context(viewport={"width":width,"height":height},device_scale_factor=scale,service_workers="block")
  self.addCleanup(ctx.close); page=ctx.new_page()
  page.on("pageerror",lambda e:self.errors.append(str(e)))
  def respond(r):
   req=r.request
   if req.url=="http://tin.invalid/": return r.fulfill(status=200,content_type="text/html; charset=utf-8",body=HTML)
   if req.url=="http://tin.invalid/state": return r.fulfill(json=self.state)
   if req.url=="http://tin.invalid/do":
    d=req.post_data_json;self.calls.append(d)
    if d["do"]=="set": self.state["settings"][d["name"]]=d["value"]
    if d["do"]=="refresh_catalog": self.state["error"]=""
    if d["do"]=="use": self.state["settings"].update(model=d["model"],harness="opencode");self.state["active"]=d["model"]
    return r.fulfill(json={})
   self.unexpected.append(req.url);r.abort()
  page.route("**/*",respond)
  page.goto("http://tin.invalid/")
  page.locator("#cur").wait_for()
  page.wait_for_function("document.querySelector('#cur').textContent!=='Loading'")
  assert page.locator("#cur").inner_text()!="TinTin is not running"
  return page
 def assert_clean(self):
  self.assertEqual(self.errors,[]);self.assertEqual(self.unexpected,[])
 def test_first_run_close_reopen_review_finish_no_provider_or_mic_side_effect(self):
  p=self.make(); self.assertTrue(p.locator("#setup").is_visible());self.assertEqual(self.calls,[])
  p.get_by_role("button",name="Skip for now").click();self.assertFalse(p.locator("#setup").is_visible());self.assertEqual(self.calls,[])
  p.get_by_role("button",name="Setup guide").click();self.assertTrue(p.locator("#setup").is_visible());self.assertEqual(p.evaluate("document.activeElement.id"),"setup-title")
  p.get_by_role("button",name="Next",exact=True).click();self.assertIn("Step 2",p.locator("#guide-progress").inner_text())
  self.assertTrue(p.locator("#setup").is_visible());self.assertTrue(p.locator("#voice").is_visible())
  p.get_by_role("button",name="Review this panel").click();self.assertFalse(p.locator("#setup").is_visible());self.assertTrue(p.locator("#voice").is_visible())
  p.get_by_role("button",name="Setup guide").click();self.assertIn("Step 2",p.locator("#guide-progress").inner_text())
  for _ in range(4):p.get_by_role("button",name="Next",exact=True).click()
  self.assertIn("Step 6",p.locator("#guide-progress").inner_text());p.get_by_role("button",name="Finish setup").click();p.locator("#setup").wait_for(state="hidden")
  self.assertEqual(self.calls,[{"do":"set","name":"setup_seen","value":True}]);p.reload();p.wait_for_function("document.querySelector('#cur').textContent!=='Loading'");self.assertFalse(p.locator("#setup").is_visible());self.assert_clean()
 def test_first_run_offline_choice_is_explicit_and_needs_no_account(self):
  p=self.make();p.get_by_role("button",name="Use without AI").click();p.wait_for_function("document.querySelector('#cur').textContent==='Companion only'")
  self.assertEqual(self.calls,[{"do":"set","name":"harness","value":"companion"}]);self.assertFalse(p.locator("#groups").is_visible());self.assertTrue(p.locator("#setup").is_visible());self.assert_clean()
 def test_companion_only_and_explicit_provider_model(self):
  p=self.make(route="companion",seen=True);self.assertEqual(p.locator("#cur").inner_text(),"Companion only");self.assertFalse(p.locator("#groups").is_visible())
  p.get_by_role("button",name="Voice",exact=True).click();self.assertTrue(p.locator("#voice-disabled").is_visible());self.assertTrue(p.locator("[data-set=listen]").is_disabled())
  p.get_by_role("button",name="Models",exact=True).click();p.locator("#harness-choice").select_option("opencode");p.wait_for_function("document.querySelector('#groups').style.display!=='none'")
  p.locator("[data-row=openai]").click();p.locator('[data-pick=openai]').select_option('openai/next');self.assertTrue(p.get_by_role("button",name="Test model").is_visible());self.assertFalse(p.get_by_role("button",name="Use this model").is_visible())
  p.locator('[data-pick=openai]').select_option('openai/test');p.get_by_role("button",name="Use this model",exact=True).click();p.wait_for_function("document.querySelector('#cur').textContent==='Example model'")
  self.assertEqual(self.calls,[{"do":"set","name":"harness","value":"opencode"},{"do":"use","model":"openai/test"}]);self.assert_clean()
 def test_codex_setup_is_not_ready_and_selected_only_after_save(self):
  p=self.make(seen=True);self.assertFalse(p.locator("#codex-config").is_visible());p.locator("#harness-choice").select_option("codex");self.assertTrue(p.locator("#codex-config").is_visible());self.assertIn("native Codex default model, separate from OpenCode selection",p.locator("#codex-config").inner_text());self.assertFalse(p.locator("#groups").is_visible());self.assertEqual(self.calls,[])
  p.get_by_role("textbox",name="Codex project folder").fill("C:/fixture/project");p.locator("[data-codex] button").click();p.wait_for_function("document.querySelector('#cur').textContent==='ChatGPT / Codex'")
  self.assertTrue(p.get_by_role("button",name="Open completed Codex conversation").is_disabled());self.assertIn("No completed",p.locator("#window-help").inner_text());self.assertEqual(self.calls,[{"do":"set","name":"codex_folder","value":"C:/fixture/project"},{"do":"set","name":"harness","value":"codex"}]);self.state["codex_window"]={"available":True,"reason":"Ready"};p.wait_for_function("!document.querySelector('[data-do=window]').disabled");p.get_by_role("button",name="Open completed Codex conversation").click();p.wait_for_timeout(200);self.assertEqual(self.calls[-1],{"do":"window"});self.assert_clean()
 def test_agent_selector_visibility_and_empty_models(self):
  p=self.make(seen=True);p.locator("#harness-choice").select_option("claude");p.wait_for_function("document.querySelector('#cur').textContent==='Claude Code'");self.assertFalse(p.locator("#groups").is_visible());self.assertFalse(p.locator("#codex-config").is_visible());self.assertTrue(p.locator("#claude-config").is_visible());p.locator("#harness-choice").select_option("opencode");p.wait_for_function("document.querySelector('#groups').style.display!=='none'")
  self.state['makers'][0]['models']=[];p.wait_for_function("document.querySelector('[data-row=openai]').textContent.includes('no models available')");p.locator('[data-row=openai]').click();self.assertIn('no model is available',p.locator('#d-openai').inner_text());self.assert_clean()
 def test_coat_selection_persists_and_no_model_call(self):
  p=self.make(route="companion",seen=True);p.get_by_role('button',name='Kitten',exact=True).click();coat=p.get_by_role('group',name='Kitten coat / fur colour');self.assertEqual(coat.get_by_role('button').count(),15);p.wait_for_function("[...document.querySelectorAll('.coat-thumbnail')].every(i=>i.complete&&i.naturalWidth>0)");self.assertEqual(p.locator('.coat-thumbnail').count(),15);self.assertEqual(p.evaluate("new Set([...document.querySelectorAll('.coat-thumbnail')].map(i=>i.src)).size"),15);before=p.locator('#coat-preview').get_attribute('src');coat.get_by_role('button',name='Black',exact=True).click();p.wait_for_function("document.querySelector('[data-value=Black]').getAttribute('aria-pressed')==='true'");self.assertNotEqual(p.locator('#coat-preview').get_attribute('src'),before);self.assertEqual(p.locator('#coat-preview-name').inner_text(),'Black');self.assertEqual(p.locator('#coat-preview').get_attribute('src'),coat.get_by_role('button',name='Black',exact=True).locator('img').get_attribute('src'));self.assertEqual(self.calls,[{"do":"set","name":"kitten_coat","value":"Black"}]);self.assert_clean()
 def test_suppression_independent_and_reopen(self):
  p=self.make();p.get_by_role('checkbox',name="Don't show this again automatically").check();p.wait_for_timeout(300);self.assertEqual(self.calls,[{"do":"set","name":"setup_suppressed","value":True}]);p.get_by_role('button',name='Skip for now').click();p.reload();p.wait_for_function("document.querySelector('#cur').textContent!=='Loading'");self.assertFalse(p.locator('#setup').is_visible());self.assertFalse(self.state['settings']['setup_seen']);p.get_by_role('button',name='Setup guide').click();self.assertTrue(p.locator('#setup').is_visible());p.get_by_role('checkbox',name="Don't show this again automatically").uncheck();p.wait_for_timeout(300);p.get_by_role('button',name='Skip for now').click();p.reload();p.wait_for_function("document.querySelector('#cur').textContent!=='Loading'");self.assertTrue(p.locator('#setup').is_visible());self.assert_clean()

 def test_unavailable_wake_phrase_and_legacy_disable_only(self):
  p=self.make(seen=True);p.get_by_role('button',name='Voice',exact=True).click();self.assertFalse(p.locator('#legacy-wake').is_visible());self.assertTrue(p.get_by_text('Wake word unavailable',exact=True).is_visible());self.state['settings']['listen']=True;p.locator('#legacy-wake').wait_for(state='visible');p.locator('[data-set=listen]').uncheck();p.locator('#legacy-wake').wait_for(state='hidden');self.assertEqual(self.calls,[{"do":"set","name":"listen","value":False}]);self.assert_clean()
 def test_companion_study_without_task_and_unavailable_ai_controls(self):
  p=self.make(route="companion",seen=True);p.get_by_role('button',name='Study',exact=True).click();self.assertEqual(p.locator('#studyTarget').input_value(),"");self.assertFalse(p.locator('#studyStart').is_disabled());p.locator('#studyStart').click();p.wait_for_timeout(200);self.assertEqual(self.calls,[{"do":"study","name":"start","value":{"task":"","focus":25,"rest":5,"reminders":False}}]);p.get_by_role('button',name='Safety',exact=True).click();self.assertFalse(p.locator('#rag-controls').is_visible());self.assertTrue(p.locator('#rag-unavailable').is_visible());self.assertFalse(p.locator('#model-memory-search').is_visible());p.get_by_role('button',name='Activity',exact=True).click();self.assertFalse(p.locator('#parallel-tasks').is_visible());self.assert_clean()
 def test_catalog_retry_is_explicit_not_a_model_test(self):
  p=self.make(seen=True);self.state['error']='fixture discovery failed';p.get_by_text('Model discovery failed.',exact=False).wait_for();self.assertEqual(self.calls,[]);p.get_by_role('button',name='Refresh model list').click();p.get_by_text('Checks available models, not model compatibility.',exact=True).wait_for();self.assertEqual(self.calls,[{'do':'refresh_catalog'}]);self.assert_clean()
 def test_native_claude_local_index_only_and_no_parallel_setting(self):
  p=self.make(route='claude',seen=True);p.get_by_role('button',name='Safety',exact=True).click();self.assertTrue(p.locator('#rag-controls').is_visible());self.assertFalse(p.locator('#rag-share-label').is_visible());self.assertTrue(p.locator('#ragshare').is_disabled());self.assertTrue(p.locator('#rag-share-unavailable').is_visible());p.get_by_role('button',name='Activity',exact=True).click();self.assertFalse(p.locator('#parallel-tasks').is_visible());self.assert_clean()
 def test_render_error_distinct_from_network_error_and_recovers(self):
  p=self.make(seen=True);prior=self.state['makers'];self.state['makers']=None;p.get_by_text('TinTin responded, but the dashboard could not display its data.',exact=False).wait_for();self.assertEqual(self.calls,[]);self.state['makers']=prior;p.locator('#load-error').wait_for(state='hidden');self.assert_clean()
 def test_optional_nemotron_availability_selection_and_no_fallback(self):
  p=self.make(seen=True);p.get_by_role('button',name='Voice',exact=True).click();sel=p.get_by_role('combobox',name='Speech recognizer');self.assertEqual(sel.input_value(),'whisper-cuda');self.assertEqual(sel.locator('option[value=nemotron]').count(),0);self.assertEqual(self.calls,[])
  self.state['nemotron_available']=True;sel.locator('option[value=nemotron]').wait_for(state='attached');self.assertEqual(sel.input_value(),'whisper-cuda');self.assertEqual(self.calls,[]);sel.select_option('nemotron');p.wait_for_function("document.querySelector('[data-set=asr]').value==='nemotron'");p.wait_for_timeout(200);self.assertEqual(self.calls,[{'do':'set','name':'asr','value':'nemotron'}]);self.state['nemotron_available']=False;p.get_by_text('Nemotron local files unavailable.',exact=False).wait_for();self.assertEqual(sel.input_value(),'nemotron');self.assertTrue(sel.locator('option[value=nemotron]').is_disabled());sel.select_option('whisper-cuda');p.wait_for_timeout(200);self.assertEqual(self.calls[-1],{'do':'set','name':'asr','value':'whisper-cuda'});self.assert_clean()
 def test_native_terminal_route_pending_switch_preserves_real_owner_controls(self):
  p=self.make(route="companion",seen=True);p.locator('#harness-choice').select_option('codex_voice');p.wait_for_function("document.querySelector('#cur').textContent==='Codex native voice (terminal)'");self.assertFalse(p.locator('#groups').is_visible());self.assertFalse(p.locator('#codex-config').is_visible());self.assertTrue(p.locator('#codex-voice-config').is_visible());self.assertTrue(p.get_by_role('button',name='Show native Codex terminal').is_disabled());self.state['active']='codex-native-voice';self.state['codex_window']={'available':True,'reason':'Native terminal open; /voice stop and /quit.'};p.wait_for_function("!document.querySelector('[data-do=window]').disabled")
  p.locator('#harness-choice').select_option('opencode');p.wait_for_timeout(200);self.assertEqual(p.locator('#harness-choice').input_value(),'opencode');self.assertEqual(p.locator('#cur').inner_text(),'Codex native voice (terminal)');self.assertFalse(p.locator('#groups').is_visible());self.assertIn('Quit the native',p.locator('#codex-native-readiness').inner_text());p.get_by_role('button',name='Show native Codex terminal').click()
  p.get_by_role('button',name='Voice',exact=True).click();self.assertTrue(p.locator('[data-set=asr]').is_disabled());self.assertTrue(p.locator('#voice-disabled').is_visible());self.assertIn('Native Codex controls its own microphone and voice',p.locator('#voice-disabled').inner_text());self.assertFalse(p.locator('#voiceOptions').is_visible());p.get_by_role('button',name='Safety',exact=True).click();self.assertFalse(p.locator('#rag-controls').is_visible());p.get_by_role('button',name='Activity',exact=True).click();self.assertFalse(p.locator('#parallel-tasks').is_visible());p.get_by_role('button',name='Models',exact=True).click();self.state['active']='claude-call';self.state['codex_window']={'available':False,'reason':'Not selected'};p.wait_for_function("document.querySelector('#groups').style.display!=='none'");self.assertEqual(self.calls,[{'do':'set','name':'harness','value':'codex_voice'},{'do':'set','name':'harness','value':'opencode'},{'do':'window'}]);self.assert_clean()
 def test_keyboard_navigation_and_compact_layout(self):
  for width,scale in [(320,1.5),(360,1.25),(480,1.5),(560,1),(1240,1.25)]:
   with self.subTest(width=width,scale=scale):
    p=self.make(width=width,height=600,scale=scale,seen=False); self.assertTrue(p.locator('#setup').is_visible());p.get_by_role('button',name='Skip for now').click()
    for title in ["Models","Voice","Kitten","Study","Safety","Activity"]:
     b=p.get_by_role("button",name=title,exact=True);b.focus();p.keyboard.press("Enter")
     p.wait_for_function("""() => [...document.querySelectorAll('main>section')].filter(s=>!s.hidden).length===1""")
     measurements=p.evaluate("""() => ({doc:document.documentElement.scrollWidth, viewport:innerWidth, main:document.querySelector('main').scrollWidth, mainWidth:document.querySelector('main').clientWidth, focus:document.activeElement.textContent.trim()})""")
     self.assertLessEqual(measurements["doc"],measurements["viewport"]+1,(title,measurements));self.assertLessEqual(measurements["main"],measurements["mainWidth"]+1,(title,measurements));self.assertEqual(measurements["focus"],title)
     nav=p.evaluate("""() => ({width:document.querySelector('nav').clientWidth,scroll:document.querySelector('nav').scrollWidth})""");self.assertLessEqual(nav["scroll"],nav["width"]+1,nav)
    self.assertEqual(self.calls,[]);self.assert_clean()
 def test_live_status_refresh_preserves_exact_button_focus(self):
  p=self.make(seen=True);p.locator("[data-row=openai]").click()
  test_button=p.locator("[data-model=\"openai/test\"][data-do=test]");test_button.focus()
  self.state["makers"][0]["models"][0]["mark"]["at"]="second synthetic status"
  p.wait_for_function("document.querySelector('#d-openai').textContent.includes('second synthetic status')")
  self.assertEqual(p.evaluate("document.activeElement.dataset.do"),"test")
  self.assertEqual(p.evaluate("document.activeElement.dataset.model"),"openai/test");self.assert_clean()
 def test_no_hidden_technical_controls(self):
  p=self.make(seen=True)
  for title in ["Brain","Eyes","Harness"]: self.assertEqual(p.get_by_role("heading",name=title,exact=True).count(),0)
  self.assertEqual(p.locator("canvas").count(),0)
  duplicates=p.evaluate("""() => [...document.querySelectorAll('[id]')].map(e=>e.id).filter((id,i,ids)=>ids.indexOf(id)!==i)""")
  self.assertEqual(duplicates,[])
  self.assertEqual(p.locator('[data-set="pictures"]').count(),0)
  self.assertEqual(p.locator('[data-set="pictures_hour"]').count(),0)
  self.assertTrue(p.get_by_role("button",name="Safety",exact=True).is_visible());self.assert_clean()
class Persist(unittest.TestCase):
 def test_dismiss_flag_persists_without_model_or_listener_change(self):
  import settings,hub
  from types import SimpleNamespace
  import threading
  self.assertEqual(Path(settings.__file__).parent,STAGE)
  self.assertEqual(Path(hub.__file__).parent,STAGE)
  with tempfile.TemporaryDirectory() as tmp,patch.object(settings,"FILE",Path(tmp)/"s.json"):
   before=settings.load();self.assertFalse(before["setup_seen"])
   h=hub.Hub.__new__(hub.Hub);h.changed=threading.Event()
   h.set("setup_seen",True)
   h.set("setup_suppressed",True)
   after=settings.load()
   self.assertTrue(after.pop("setup_seen"));before.pop("setup_seen");self.assertTrue(after.pop("setup_suppressed"));before.pop("setup_suppressed")
   self.assertEqual(after,before);self.assertFalse(h.changed.is_set())
 def test_catalog_refresh_resets_discovery_only(self):
  import settings,hub,threading
  from unittest.mock import patch
  h=hub.Hub.__new__(hub.Hub);h.lock=threading.RLock();h.testing=None;h.models_at=100;h.catalog_attempted=True;h.catalog_error='fixture failure';h.engine=object();h.changed=threading.Event()
  with patch.object(settings,'load',return_value={'harness':'opencode'}):h.refresh_catalog()
  self.assertEqual(h.models_at,0);self.assertFalse(h.catalog_attempted);self.assertEqual(h.catalog_error,'');self.assertFalse(h.changed.is_set());self.assertIsNotNone(h.engine)
  with patch.object(settings,'load',return_value={'harness':'claude'}):
   with self.assertRaises(hub.Refused):h.refresh_catalog()
if __name__=="__main__": unittest.main(verbosity=2)