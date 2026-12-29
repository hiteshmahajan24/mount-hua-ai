import copy,os,time,unittest
from unittest.mock import patch
from hosted_cloudflare_image import Config,Held,day,digest,credential_fingerprint,credential_expiry_recovery_evidence
import test_cloudflare_image as tc
class TypedAuthTests(unittest.TestCase):
 def fixture(self,challenge):
  f=tc.CloudflareAdapterTests();f.setUp();self.addCleanup(f.doCleanups);f.login_alt();token='cfoat_'+'x'*40+'.'+'y'*46;env={**f.env,'MOUNT_HUA_CF_TOKEN':token,'MOUNT_HUA_CF_NEURON_BUDGET':'800'}
  response=tc.FakeResponse(401);response.headers['WWW-Authenticate']=challenge
  with patch.dict(os.environ,env),patch('hosted_cloudflare_image.httpx.stream',return_value=response) as post:
   r=f.client.post(f.alt+'scene-001/generate-cloudflare-batch',json={'confirm':True,'context':f.get_context(1)['context'],'resume':False},headers=f.headers);self.assertEqual(r.status_code,202,r.text);post.assert_called_once()
  cfg=Config('a'*32,token,800,day(time.time()));new=Config('a'*32,'cfoat_'+'z'*40+'.'+'w'*46,800,day(time.time()))
  return f,env,cfg,new
 def diagnostic(self,f,env,challenge):
  response=tc.FakeResponse(401);response.headers['WWW-Authenticate']=challenge
  with patch.dict(os.environ,env),patch('hosted_cloudflare_image.httpx.stream',return_value=response):
   r=f.client.post('/api/recovery/cloudflare-credential-diagnostic',json={'confirm':True},headers=f.headers);self.assertEqual(r.status_code,200,r.text);self.assertNotIn('fingerprint',r.text)
 def test_typed_future_exact_auth_proof_only_no_retry_authorized(self):
  header='Bearer realm="example", error="invalid_token"'
  f,env,cfg,new=self.fixture(header);self.diagnostic(f,env,header);doc=f.q.ledger.read()[0];usage=doc['cloudflare_image_usage'];old=list(usage['attempts'].values())[0]
  self.assertEqual(old['code'],'cf_provider_invalid_token');self.assertEqual(old['provider_http_status'],401);self.assertEqual(old['credential_fingerprint'],credential_fingerprint(f.q,cfg));self.assertNotIn(cfg.token,str(doc))
  proof={'account':digest(cfg.account.encode()),'new_fingerprint':credential_fingerprint(f.q,new),'replacement_readback':{'http_status':200,'category':'cf_credential_model_catalog_read_ok'},'same_account_refresh_confirmed':True}
  before=copy.deepcopy(doc);result=credential_expiry_recovery_evidence(doc,**proof);self.assertEqual(result['scene'],'scene-001');self.assertFalse(result['inference_retry_authorized']);self.assertTrue(result['generation_still_held']);self.assertEqual(doc,before)
  for bad in [{**proof,'new_fingerprint':old['credential_fingerprint']},{**proof,'same_account_refresh_confirmed':False},{**proof,'account':'0'*64},{**proof,'replacement_readback':{'http_status':403,'category':'cf_credential_permission_denied'}}]:
   with self.assertRaises(Held):credential_expiry_recovery_evidence(doc,**bad)
  for field,value in [('code','cf_provider_denied'),('provider_auth_error',None)]:
   altered=copy.deepcopy(doc);altered['cloudflare_image_usage']['hold'][field]=value
   with self.assertRaises(Held):credential_expiry_recovery_evidence(altered,**proof)
  altered=copy.deepcopy(doc);altered['cloudflare_image_usage']['attempts']['a'*64]={'status':'failed','code':'cf_provider_rate_limited'}
  with self.assertRaises(Held):credential_expiry_recovery_evidence(altered,**proof)
 def test_bare401_then_later_invalid_diagnostic_cannot_retrofit(self):
  f,env,cfg,new=self.fixture('');self.diagnostic(f,env,'Bearer error="invalid_token"');doc=f.q.ledger.read()[0]
  self.assertEqual(doc['cloudflare_image_usage']['hold']['code'],'cf_provider_unauthenticated_unverified')
  with self.assertRaises(Held):credential_expiry_recovery_evidence(doc,account=digest(cfg.account.encode()),new_fingerprint=credential_fingerprint(f.q,new),replacement_readback={'http_status':200,'category':'cf_credential_model_catalog_read_ok'},same_account_refresh_confirmed=True)
if __name__=='__main__':unittest.main()
