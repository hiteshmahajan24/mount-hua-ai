import unittest,os,json
from unittest.mock import patch
from hosted_cloudflare_image import MODEL,model_catalog_credential_check,Config,day,explicit_invalid_bearer_challenge
import time
import test_cloudflare_image as tc
class DiagnosticTests(unittest.TestCase):
 def fixture(self):
  f=tc.CloudflareAdapterTests();f.setUp();self.addCleanup(f.doCleanups);f.login_alt();env={**f.env,'MOUNT_HUA_CF_TOKEN':'cfoat_'+'x'*40+'.'+'y'*46}
  with patch.dict(os.environ,env),patch('hosted_cloudflare_image.httpx.stream',return_value=tc.FakeResponse(403)):
   r=f.client.post(f.alt+'scene-001/generate-cloudflare-batch',json={'confirm':True,'context':f.get_context(1)['context'],'resume':False},headers=f.headers);self.assertEqual(r.status_code,202,r.text)
  self.assertEqual(f.client.get(f.alt+'cloudflare-batch-status').json()['state'],'paused')
  return f,env
 def test_owner_once_durable_403_http_status_no_rearm(self):
  f,env=self.fixture();path='/api/recovery/cloudflare-credential-diagnostic';before=f.q.ledger.read()[0];u=before['cloudflare_image_usage']
  self.assertTrue(f.client.get(path).json()['eligible'])
  with patch.dict(os.environ,env),patch('hosted_cloudflare_image.httpx.stream',return_value=tc.FakeResponse(403)) as get:
   self.assertEqual(f.client.post(path,json={'confirm':True}).status_code,403);get.assert_not_called()
   r=f.client.post(path,json={'confirm':True},headers=f.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['category'],'cf_credential_permission_denied');self.assertTrue(r.json()['generation_still_held']);self.assertFalse(r.json()['resume_authorized'])
   self.assertEqual(get.call_args.args[0],'GET');self.assertIn('/ai/models/search',get.call_args.args[1]);self.assertFalse(get.call_args.kwargs['follow_redirects'])
   self.assertEqual(f.client.post(path,json={'confirm':True},headers=f.headers).status_code,409);get.assert_called_once()
  after=f.q.ledger.read()[0]['cloudflare_image_usage'];self.assertEqual(after['hold'],u['hold']);self.assertEqual(after['attempts'],u['attempts']);self.assertEqual(after['days'],u['days']);self.assertEqual(after['batch'],u['batch']);self.assertNotIn('cfoat_',str(after));self.assertEqual(f.client.get(path).json()['state'],'complete')
 def test_exact_401_header_vs_generic_or_other_error_and_200_catalog(self):
  cfg=Config('a'*32,'cfoat_'+'x'*40+'.'+'y'*46,4000,day(time.time()))
  for header,want in [('Bearer realm="example", error="invalid_token", error_description="expired"','cf_credential_invalid_token'),('Bearer error="insufficient_scope"','cf_credential_unauthenticated_unverified'),('','cf_credential_unauthenticated_unverified'),('Bearer error_description="text error=invalid_token"','cf_credential_unauthenticated_unverified')]:
   r=tc.FakeResponse(401);r.headers['WWW-Authenticate']=header
   self.assertEqual(model_catalog_credential_check(cfg,get=lambda *a,**kw:r)['category'],want)
  r=tc.FakeResponse(200,json.dumps({'success':True,'errors':[],'result':[{'name':MODEL,'description':'private ignored'}]}).encode())
  self.assertEqual(model_catalog_credential_check(cfg,get=lambda *a,**kw:r),{'http_status':200,'category':'cf_credential_model_catalog_read_ok'})
  self.assertEqual(model_catalog_credential_check(cfg,get=lambda *a,**kw:tc.FakeResponse(200,b'{}'))['category'],'cf_credential_catalog_unverified')
  self.assertEqual(model_catalog_credential_check(cfg,get=lambda *a,**kw:tc.FakeResponse(503))['category'],'cf_credential_unverified')
if __name__=='__main__':unittest.main()
