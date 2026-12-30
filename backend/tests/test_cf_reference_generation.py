"""Synthetic one-shot reference provider response, real route/encrypted store."""
import copy,io,json,time,unittest
from contextlib import contextmanager
from unittest.mock import patch
from PIL import Image
import test_reference_registration as base
from test_reference_registration import CH,VERSION,CENTER,CHARACTER,OLD_IDS,CHECKS,API
from hosted_visual_worker import digest
import hosted_cloudflare_image as cf
import hosted_cf_reference_generation as ref

ACCOUNT='a'*32;TOKEN='fixture-reference-new-scoped-token';PATH=ref.PATH
class Reply:
    def __init__(self,status,body,typ='application/json'):self.status_code=status;self.body=body;self.headers={'Content-Type':typ}
    def iter_bytes(self,size):yield self.body
class GenerationTest(unittest.TestCase):
    login=base.RegistrationTests.login
    def setUp(self):
        base.RegistrationTests.setUp(self);self.now=time.time();self.q.clock=lambda:self.now;self.today=cf.day(self.now);self.old_day=cf.day(self.now-86400);self.calls=[];self.env=patch.dict('os.environ',{'MOUNT_HUA_CF_REFERENCE_GENERATION_ENABLED':'1','MOUNT_HUA_CF_ACCOUNT_ID':ACCOUNT,'MOUNT_HUA_CF_TOKEN':TOKEN});self.env.start();self.addCleanup(self.env.stop);self.style=patch.object(ref,'STYLE_REFS',{name:self.oldrefs[name]['sha256'] for name in ('baek_cheon','jin_geum_ryong')});self.style.start();self.addCleanup(self.style.stop)
        cfg=cf.Config(ACCOUNT,TOKEN,1000,self.today);fp=cf.credential_fingerprint(self.q,cfg)
        def init(d):
            d.pop('gpu_hold',None);d['gpu_resumed_at']=self.now-10;r=d['art_jobs'][f'{CH}:{VERSION}'];r.update(planner_attempt_count=1,visual_input_error='planner_attempt_already_used');r.pop('planner_attempt_finished_at');d['cloudflare_image_usage']={'account':digest(ACCOUNT.encode()),'hold':{'code':'cf_provider_denied','at':self.now-86400},'credential_diagnostic':{'status':'complete','http_status':401,'category':'cf_credential_unauthenticated_unverified'},'attempts':{'old':{'day':self.old_day,'status':'failed','code':'cf_provider_denied'}},'days':{self.old_day:776},'batch':{'status':'paused'},'runtime_preflights':{self.today:{'state':'complete','account':digest(ACCOUNT.encode()),'day':self.today,'model':cf.MODEL,'catalog_http_status':200,'catalog_category':'cf_credential_model_catalog_read_ok','analytics_http_status':200,'analytics_category':'cf_analytics_exact_account_day','recorded_count':0,'recorded_neurons_decimal':'0','credential_fingerprint':fp,'finished_at':self.now-5}}};return True,None
        self.q.ledger.mutate(init);self.before=self.q.ledger.read()[0];self.h=self.login();st=self.client.get(PATH).json();self.assertTrue(st['write_eligible'],st);self.body={k:st[k] for k in ('registry_sha256','index_sha256','art_revision')};self.body.update(confirm=True,free_confirmed=True,source_consent=True,exclusive_today=True,utc_day=self.today)
        raw=io.BytesIO();Image.new('RGB',(1344,768),(23,36,77)).save(raw,'PNG');self.png=raw.getvalue();self.image_reply=Reply(200,self.png,'image/png');self.meter_reply=Reply(200,json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[]}]}},'errors':None}).encode())
        @contextmanager
        def stream(method,url,**kw):
            self.calls.append((method,url));self.assertEqual(kw['headers']['Authorization'],'Bearer '+TOKEN);self.assertFalse(kw['follow_redirects']);self.assertFalse(kw['trust_env'])
            if url.endswith('/graphql'):yield self.meter_reply
            elif '/ai/run/' in url:
                fields=dict(kw['files']);self.assertEqual(fields['width'][1],'1344');self.assertEqual(fields['height'][1],'768');self.assertIn('Lee Song-Baek',fields['prompt'][1]);self.assertIn('STYLE AND LINEWORK ONLY',fields['prompt'][1]);self.assertEqual(len([k for k in fields if k.startswith('input_image_')]),2);yield self.image_reply
            else:self.fail('unexpected route')
        self.network=patch.object(cf.httpx,'stream',side_effect=stream);self.network.start();self.addCleanup(self.network.stop)
    def generate(self):return self.client.post(PATH,json=self.body,headers=self.h)
    def test_new_scope_real_candidate_exact_readback_and_quality_approval(self):
        self.assertEqual(self.client.post(PATH,json={**self.body,'free_confirmed':False},headers=self.h).status_code,409);self.assertEqual(self.calls,[]);self.assertEqual(self.client.post(PATH,json=self.body).status_code,403)
        r=self.generate();self.assertEqual(r.status_code,200,r.text);d=r.json();self.assertEqual(d['state'],'candidate_ready');self.assertEqual(len(self.calls),2);self.assertLessEqual(d['reserved_neurons'],1000);self.assertEqual(self.client.get(PATH+'/candidate').content,self.png);self.assertEqual(self.inputs.read('visual-inputs-v1','index-id'),self.oldindex);self.assertEqual(self.client.post(PATH,json=self.body,headers=self.h).status_code,409);self.assertEqual(len(self.calls),2)
        after=self.q.ledger.read()[0];self.assertEqual(after['cloudflare_image_usage']['hold'],self.before['cloudflare_image_usage']['hold']);self.assertEqual(after['cloudflare_image_usage']['attempts']['old'],self.before['cloudflare_image_usage']['attempts']['old']);self.assertEqual(after['cloudflare_image_usage']['days'][self.old_day],776);self.assertEqual(after['cloudflare_image_usage']['days'][self.today],d['reserved_neurons']);self.assertNotIn('gpu_hold',after);self.assertEqual(after['art_jobs'],self.before['art_jobs'])
        body={'confirm':True,'candidate_sha256':digest(self.png),'checks':list(CHECKS),'review_note':'Actual synthetic reviewed visual reference'};self.assertEqual(self.client.post(PATH+'/approve',json={**body,'checks':['identity']},headers=self.h).status_code,409);self.assertEqual(self.client.post(PATH+'/approve',json={**body,'candidate_sha256':'f'*64},headers=self.h).status_code,409);a=self.client.post(PATH+'/approve',json=body,headers=self.h);self.assertEqual(a.status_code,200,a.text);self.assertEqual(a.json()['state'],'registered_verified');self.assertEqual(self.client.get(PATH+'/candidate').content,self.png);self.assertEqual(len(self.calls),2)
    def test_403_and_no_replay(self):
        self.image_reply=Reply(403,b'private provider detail');r=self.generate();self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['state'],'failed');self.assertEqual(r.json()['reason'],'cf_provider_denied');self.assertNotIn('private provider',r.text);self.assertEqual(len(self.calls),2);self.assertEqual(self.generate().status_code,409);self.assertEqual(len(self.calls),2);self.assertEqual(self.q.ledger.read()[0]['cloudflare_image_usage']['hold'],self.before['cloudflare_image_usage']['hold']);self.assertEqual(self.client.get(PATH+'/candidate').status_code,409)
    def test_401_bare_never_retries(self):
        self.image_reply=Reply(401,b'not logged');r=self.generate();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['reason'],'cf_provider_unauthenticated_unverified');self.assertEqual(self.generate().status_code,409);self.assertEqual(len(self.calls),2)
    def test_429_never_retries(self):
        self.image_reply=Reply(429,b'not logged');r=self.generate();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['reason'],'cf_provider_rate_limited');self.assertEqual(self.generate().status_code,409);self.assertEqual(len(self.calls),2)
    def test_unknown_response_remains_fenced(self):
        self.image_reply=Reply(200,b'not valid media','image/png');r=self.generate();self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['state'],'storage_uncertain');self.assertTrue(self.q.ledger.read()[0]['cloudflare_image_usage']['active']);self.assertEqual(self.generate().status_code,409);self.assertEqual(len(self.calls),2)
    def test_nonzero_or_unverified_meter_no_reservation(self):
        self.meter_reply=Reply(200,json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[{'count':1,'sum':{'totalNeurons':100}}]}]}},'errors':None}).encode());self.assertEqual(self.generate().status_code,409);self.assertEqual(len(self.calls),1);self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_missing_or_changed_credential_proof_no_request(self):
        with patch.dict('os.environ',{'MOUNT_HUA_CF_TOKEN':'fixture-different-new-token'}):self.assertEqual(self.generate().status_code,409)
        with patch.dict('os.environ',{'MOUNT_HUA_CF_REFERENCE_GENERATION_ENABLED':'0'}):self.assertEqual(self.generate().status_code,409)
        self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
