import copy, unittest, os
from pathlib import Path
from test_onboarding_ux import BASE, STAGE
import dashboard
from playwright.sync_api import sync_playwright,expect
class Endpoint(unittest.TestCase):
 def test_actual_loopback_csp_and_explicit_dispatch(self):
  class Fixture:
   data=copy.deepcopy(BASE); calls=[]
   def state(self):return self.data
   def do(self,what,data):
    self.calls.append((what,data.copy()))
    if what=='set': self.data['settings'][data['name']]=data['value']
  hub=Fixture(); server=dashboard.Dashboard(hub);self.addCleanup(server.server.server_close);self.addCleanup(server.close)
  self.assertEqual(dashboard.PAGE.parent,STAGE)
  with sync_playwright() as pw:
   exe=os.environ.get("TINTIN_TEST_CHROMIUM")
   browser=pw.chromium.launch(headless=True,**({"executable_path":exe} if exe else {}))
   page=browser.new_page();errors=[];external=[]
   page.on('pageerror',lambda e: errors.append(str(e)))
   page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(server.url) else (external.append(r.request.url),r.abort()))
   response=page.goto(server.url);self.assertEqual(response.status,200);self.assertIn("script-src 'nonce-",response.headers['content-security-policy']);page.locator('#setup').wait_for(state='visible');self.assertEqual(hub.calls,[])
   page.get_by_role('button',name='Use without AI').click();expect(page.locator("#cur")).to_have_text("Companion only")
   self.assertEqual(hub.calls,[('set',{'name':'harness','value':'companion'})]);page.get_by_role('button',name='Skip for now').click();page.get_by_role('button',name='Kitten',exact=True).click();page.locator(".coat-thumbnail").first.wait_for(state="visible");page.wait_for_timeout(300);self.assertTrue(page.locator(".coat-thumbnail").evaluate_all("images=>images.every(i=>i.complete&&i.naturalWidth>0)"));self.assertEqual(page.locator('.coat-thumbnail').count(),15);page.get_by_role('button',name='Black',exact=True).click();expect(page.locator("#coat-preview-name")).to_have_text("Black");self.assertEqual(hub.calls,[('set',{'name':'harness','value':'companion'}),('set',{'name':'kitten_coat','value':'Black'})]);self.assertEqual(errors,[]);self.assertEqual(external,[])
   browser.close()
if __name__=='__main__':unittest.main(verbosity=2)
