"""Actual scoped 42-scene metadata/candidate pipeline with synthetic CF media."""
import copy,io,json,threading,tempfile,unittest
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
from PIL import Image
import test_cf_reference_quality_revision as qa
import test_cf_reference_generation as base
from hosted_visual_worker import canonical,digest,CandidateStore
from hosted_catalog import encode
from hosted_forward_owner_plan import INDEPENDENT_298_MODE,independent_298_receipt,independent_gpu_evidence,POLICY
from hosted_alt_candidate import context,upload
import hosted_cf_298_epoch as ep
import hosted_cloudflare_image as cf

class EpochTests(unittest.TestCase):
    login=qa.QualityRevisionTests.login;generate=qa.QualityRevisionTests.generate;correct=qa.QualityRevisionTests.correct
    def setUp(self):
        qa.QualityRevisionTests.setUp(self);r=self.correct();self.assertEqual(r.status_code,200,r.text);self.assertTrue(r.json()['quality_revision']);sheet=self.client.get(qa.ref.PATH+'/composed-sheet');self.assertEqual(sheet.status_code,200);a=self.client.post(qa.ref.PATH+'/approve-composed-sheet',json={'confirm':True,'candidate_sha256':digest(sheet.content),'checks':list(base.CHECKS),'review_note':'Actual synthetic corrected reference independently reviewed.'},headers=self.h);self.assertEqual(a.status_code,200,a.text)
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name);raw=[{'start':i,'end':i+.8,'text':f'Synthetic cue {i}'} for i in range(163)];blob=json.dumps(raw).encode();(root/'timestamps.json').write_bytes(blob)
        @contextmanager
        def lease(ch,v):yield root
        self.archive.lease=lease;self.reader.store=self.store;self.reader.prepare=lambda *a:None;self.reader.broker.visual_worker.storage=CandidateStore(self.mem,self.inputs.key)
        before=self.q.ledger.read()[0];r=before['art_jobs'][ep.row_key()];beats=[]
        for i in range(163):
            action=min(i,41);name='lee_song_baek';beats.append({'cue':f'cue-{i+1:04d}','location':'synthetic hall','cast':[name],'action':f'fixture change {action}','memory':'present','emotion':'calm','prompt':'Original synthetic visual fixture with grounded distinct state','negative':'text','characters':[{'id':name,'region':[.1,.1,.9,.9]}],'seed':action+1})
        plan={'approved':True,'chapter':ep.CH,'version':ep.VERSION,'cue_hash':digest(blob),'art_revision':r['art_revision'],'beats':beats,'origin':'owner_grounding_reviewed_visual_draft','scene_review_policy':POLICY};ph=digest(canonical(plan));self.mem.seed('plan298-fixture',encode('visual-plan-v1',plan,self.inputs.key));idx=self.inputs.read('visual-inputs-v1','index-id');idx['plans'][ep.row_key()]='plan298-fixture';self.mem.seed('index-id',encode('visual-inputs-v1',idx,self.inputs.key))
        def bind(d):
            row=d['art_jobs'][ep.row_key()];row['cue_hash']=digest(blob);row['cue_count']=163;row['owner_plan_import']={'mode':INDEPENDENT_298_MODE,'state':'complete','center':295,'scene_review_policy':POLICY,'prior_error':'planner_attempt_already_used','historical_planner_receipt':independent_298_receipt(row),'prior_gpu_evidence':independent_gpu_evidence(d,self.q.clock()),'plan_sha256':ph};return True,None
        self.q.ledger.mutate(bind);self.before_epoch=self.q.ledger.read()[0];self.env2=patch.dict('os.environ',{'MOUNT_HUA_CF_298_EPOCH_ENABLED':'1','MOUNT_HUA_CF_FREE_CONFIRMED':'1','MOUNT_HUA_CF_SOURCE_CONSENT':'1','MOUNT_HUA_CF_DEDICATED_USAGE_CONFIRMED':'1','MOUNT_HUA_CF_NEURON_BUDGET':'6000','MOUNT_HUA_CF_BUDGET_UTC_DAY':self.today,'MOUNT_HUA_CF_FACE_CROPS_JSON':'{}','MOUNT_HUA_CF_SCENE_FACE_CROPS_JSON':json.dumps({f'scene-{i:03d}':[] for i in range(1,43)}),'MOUNT_HUA_CF_CROP_PLAN_HASH':ph,'MOUNT_HUA_CF_CROP_ART_REVISION':r['art_revision']});self.env2.start();self.addCleanup(self.env2.stop)
        m=patch('hosted_forward_owner_plan.verify_text_array',return_value='synthetic fixture verified');m.start();self.addCleanup(m.stop);self.count=2;self.sent=[];self.mutex=threading.Lock();self.deny=None;self.meter_mismatch=False;self.meter_lag=False
        @contextmanager
        def stream(method,url,**kw):
            if url.endswith('/graphql'):
                with self.mutex:count=self.count+(1 if self.meter_mismatch else -1 if self.meter_lag and self.count>2 else 0)
                yield base.Reply(200,json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[{'count':count,'sum':{'totalNeurons':count*111.304}}]}]}},'errors':None}).encode())
            elif '/ai/run/' in url:
                seed=int(dict(kw['files'])['seed'][1]);
                with self.mutex:self.count+=1;self.sent.append(seed)
                if seed==self.deny:yield base.Reply(429,b'private limit')
                else:
                    b=io.BytesIO();Image.new('RGB',(1344,768),(seed,50,90)).save(b,'PNG');yield base.Reply(200,b.getvalue(),'image/png')
            else:self.fail('unexpected provider operation')
        network=patch.object(cf.httpx,'stream',side_effect=stream);network.start();self.addCleanup(network.stop)
        st=self.client.get(ep.API).json();self.assertTrue(st['write_eligible'],st);self.body={'confirm':True,'free_confirmed':True,'source_consent':True,'exclusive_today':True,'utc_day':self.today,'context':st['context']}
    def start(self):return self.client.post(ep.API,json=self.body,headers=self.h)
    def test_full42_actual_encrypted_unique_receipts_and_meter(self):
        r=self.start();self.assertEqual(r.status_code,202,r.text);u=self.q.ledger.read()[0]['cloudflare_image_usage'];e=u['scene_epoch_298'];row=self.q.ledger.read()[0]['art_jobs'][ep.row_key()];self.assertEqual(e['state'],'complete',e);self.assertEqual(row['done'],42);self.assertEqual(len(row['candidate_batches']),42);self.assertEqual(len(self.sent),42);self.assertEqual(len(set(self.sent)),42);self.assertEqual(u['hold'],self.before_epoch['cloudflare_image_usage']['hold']);self.assertGreater(len(u['analytics_reconciliations'][self.today]),1);self.assertFalse(cf.provider_active(u));self.assertEqual(self.start().status_code,409)
    def test_actual429_halts_new_sibling_work_preserves_checkpoint(self):
        self.deny=2;r=self.start();self.assertEqual(r.status_code,202,r.text);u=self.q.ledger.read()[0]['cloudflare_image_usage'];e=u['scene_epoch_298'];self.assertEqual(e['state'],'paused');self.assertEqual(e['hold']['code'],'cf_provider_rate_limited');self.assertLessEqual(len(self.sent),3);self.assertEqual(u['hold'],self.before_epoch['cloudflare_image_usage']['hold']);self.assertEqual(self.start().status_code,409);self.assertEqual(self.client.post(ep.API+'/resume',json={'confirm':True,'utc_day':self.today},headers=self.h).status_code,409)
    def test_meter_lag_pauses_then_exact_resume_never_duplicates(self):
        self.meter_lag=True;r=self.start();self.assertEqual(r.status_code,202,r.text);u=self.q.ledger.read()[0]['cloudflare_image_usage'];e=u['scene_epoch_298'];self.assertEqual(e['state'],'paused');self.assertEqual(e['reason'],'cf_298_epoch_budget_exhausted');self.assertFalse(cf.provider_active(u));saved=list(self.sent);self.assertGreater(len(saved),0);self.assertLess(len(saved),42)
        self.meter_lag=False;r=self.client.post(ep.API+'/resume',json={'confirm':True,'utc_day':self.today},headers=self.h);self.assertEqual(r.status_code,202,r.text);u=self.q.ledger.read()[0]['cloudflare_image_usage'];self.assertEqual(u['scene_epoch_298']['state'],'complete');self.assertEqual(len(self.sent),42);self.assertEqual(len(set(self.sent)),42);self.assertEqual(self.sent[:len(saved)],saved)
    def test_meter_mismatch_no_scene_grant(self):
        self.meter_mismatch=True;self.assertEqual(self.start().status_code,409);self.assertFalse(self.sent);self.assertEqual(self.q.ledger.read()[0],self.before_epoch)
if __name__=='__main__':unittest.main()
