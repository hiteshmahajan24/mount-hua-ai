"""Synthetic owner-authorized sequential chapter rollover; no external calls."""
import copy,time,unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from test_forward_owner_plan import ForwardOwnerPlanTests,VER,V297,V298,PRIOR_REV,FP
from hosted_cloudflare_image import Config,Held,day,start_batch,run_batch,covered_receipts,generate_scene,digest,MODEL
from hosted_alt_candidate import context
from hosted_visual_worker import CandidateStore
from hosted_visual_qa import CHECKS
from hosted_visual_planner import PLANNER_PROTOCOL_REVISION as V2
from hosted_forward_owner_plan import POLICY
from test_cloudflare_image import FakeResponse,png

class ForwardCloudflareTests(unittest.TestCase):
 def setUp(self):
  ForwardOwnerPlanTests.setUp(self)
  self.finish_prior=lambda:ForwardOwnerPlanTests.finish_prior(self)
  self.ctx=lambda path=None:ForwardOwnerPlanTests.ctx(self,path)
  self.body_for=lambda path=None:ForwardOwnerPlanTests.body_for(self,path)
  self.login();self.finish_prior()
  self.today=day(time.time());self.basecfg=Config('a'*32,'fixture_token_only_not_real',10000,self.today)
  self.account=digest(self.basecfg.account.encode());self.prior_ph='9'*64
  def setup_batch(d):
   prior=d['art_jobs'][self.key];prior['candidate_plan_hash']=self.prior_ph
   a={'identity':'1'*64,'run':'2'*32,'status':'complete','day':self.today,'neurons':500,'chapter':296,'version':VER,'art_revision':PRIOR_REV,'scene':'scene-001','model':MODEL}
   prior_batch={'chapter':296,'version':VER,'art_revision':PRIOR_REV,'cue_hash':prior['cue_hash'],'plan_hash':self.prior_ph,'center':295,'total':1,'status':'complete','reason':'visual_qa_required','day':self.today,'budget':10000,'claim':'3'*32,'runner':'4'*32,'parallelism':3}
   u={'account':self.account,'batch':prior_batch,'attempts':{a['identity']:a},'days':{self.today:500},'analytics_baselines':{self.today:{'account':self.account,'count':0,'neurons_micro':0,'budget':10000,'external_reserved_neurons':0}}}
   u['analytics_reconciliations']={self.today:[{'account':self.account,'day':self.today,'baseline_count':0,'baseline_neurons_micro':0,'count':1,'expected_count':1,'ledger_reserved_neurons':500,'neurons_micro':100000000,'covered':covered_receipts(u,self.today)}]};d['cloudflare_image_usage']=u;return True,None
  self.ledger.mutate(setup_batch)
  self.assertEqual(self.client.post(self.fpath,json=self.body_for(),headers=self.headers).status_code,202)
  self.archive.center=lambda:295;self.broker.visual_worker.storage=CandidateStore(self.objects,self.meta.key)
  self.reader=SimpleNamespace(broker=self.broker,archive=self.archive,store=self.store,prepare=lambda *a:None)
  self.prepared=context(self.reader,297,V297,'scene-001');self.info=self.prepared[-1];row=self.prepared[2];specs=self.prepared[4]
  self.cfg=replace(self.basecfg,crop_plan_hash=row['owner_plan_import']['plan_sha256'],crop_art_revision=row['art_revision'],face_crops={'char_a':{'sha256':self.info['identity']['references']['char_a'],'box':[0,0,64,64]}},scene_face_crops={s['id']:['char_a'] for s in specs})
  self.body={'confirm':True,'context':self.info['context'],'resume':False,'forward_advance':True}
 def grant(self,cfg=None,body=None):return start_batch(self.reader,297,V297,'scene-001',body or self.body,config=cfg or self.cfg)
 def test_exact_297_chain_preserves_prior_and_shared_budget(self):
  before=copy.deepcopy(self.ledger.read()[0]);prior=before['cloudflare_image_usage']['batch']
  with patch('hosted_cloudflare_image.httpx.stream') as external:
   g=self.grant();external.assert_not_called()
  self.assertEqual(g['chapter'],297);self.assertEqual(g['parallelism'],3);self.assertIn('forward_crop_scope',g)
  d=self.ledger.read()[0];u=d['cloudflare_image_usage'];old=before['cloudflare_image_usage']
  self.assertEqual(u['batch_history'][-1],prior);self.assertEqual(u['attempts'],old['attempts']);self.assertEqual(u['days'],old['days']);self.assertEqual(u['analytics_reconciliations'],old['analytics_reconciliations']);self.assertEqual(d['gpu_hold'],before['gpu_hold']);self.assertEqual(d['art_jobs'][self.key],before['art_jobs'][self.key]);self.assertEqual(d['art_jobs'][self.nkey],before['art_jobs'][self.nkey])
  with self.assertRaises(Held):self.grant()
  calls=[]
  def fake(url,**kw):calls.append(url);return FakeResponse(200,png(),'image/png')
  run_batch(self.reader,g,config=self.cfg,post=fake)
  d=self.ledger.read()[0];u=d['cloudflare_image_usage'];row=d['art_jobs'][self.nkey]
  self.assertEqual(len(calls),g['total']);self.assertEqual(u['batch']['status'],'complete');self.assertEqual(row['done'],g['total']);self.assertEqual(row['state'],'review_required');self.assertEqual(u['attempts']['1'*64],old['attempts']['1'*64]);self.assertEqual(u['days'][self.today],sum(a['neurons'] for a in u['attempts'].values()));self.assertEqual(d['gpu_hold'],before['gpu_hold'])
 def test_chain_refuses_live_or_unreconciled_or_prior_unapproved(self):
  before=copy.deepcopy(self.ledger.read()[0]);old=before['cloudflare_image_usage'];p=before['art_jobs'][self.key]
  for case in ('running','active','paused','failed','hold','proof_missing','proof_stale','same_day','same_budget','prior_review','opaque_forward','duplicate'):
   def setcase(d):
    d['cloudflare_image_usage']=copy.deepcopy(old);d['art_jobs'][self.key]=copy.deepcopy(p);d['art_jobs'][self.nkey]=copy.deepcopy(before['art_jobs'][self.nkey]);u=d['cloudflare_image_usage'];r=d['art_jobs'][self.key];f=d['art_jobs'][self.nkey]
    if case=='running':u['batch']['status']='running'
    elif case=='active':u['active_runs']={'2'*32:'1'*64};u['attempts']['1'*64]['status']='reserved'
    elif case=='paused':u['batch']['status']='paused'
    elif case=='failed':u['attempts']['1'*64]['status']='failed'
    elif case=='hold':u['hold']={'code':'cf_provider_rate_limited'}
    elif case=='proof_missing':u['analytics_reconciliations']={}
    elif case=='proof_stale':u['analytics_reconciliations'][self.today][-1]['count']=0
    elif case=='same_day':u['batch']['day']='2000-01-01'
    elif case=='same_budget':u['batch']['budget']-=1
    elif case=='prior_review':r['qa_scene_receipts']['scene-001']['decision']='reject'
    elif case=='opaque_forward':f['visual_input_error']='planner_attempt_already_used'
    elif case=='duplicate':u['attempts']['1'*64]['chapter']=297;u['attempts']['1'*64]['version']=V297
    return True,None
   self.ledger.mutate(setcase);state=copy.deepcopy(self.ledger.read()[0]);
   with self.subTest(case=case),patch('hosted_cloudflare_image.httpx.stream') as external:
    with self.assertRaises(Held):self.grant()
    external.assert_not_called();self.assertEqual(self.ledger.read()[0],state)
 def test_crop_scope_and_explicit_advance_fail_closed(self):
  b=copy.deepcopy(self.body);b.pop('forward_advance');bad=[(self.cfg,b),(self.basecfg,self.body),(replace(self.cfg,crop_plan_hash='9'*64),self.body),(replace(self.cfg,scene_face_crops={}),self.body),(replace(self.cfg,face_crops={'char_a':{'sha256':'9'*64,'box':[0,0,64,64]}}),self.body)]
  for config,body in bad:
   with self.assertRaises(Held):self.grant(config,body)
  with self.assertRaises(Held):generate_scene(self.reader,297,V297,'scene-001',{'confirm':True,'context':self.info['context']},config=self.cfg,post=lambda *a,**kw:(_ for _ in ()).throw(AssertionError('forward singleton must never call')))
 def test_forward_resume_exact_crop_only_and_no_request_on_drift(self):
  g=self.grant();self.ledger.mutate(lambda d:(True,d['cloudflare_image_usage']['batch'].update(status='paused',reason='cf_budget_exhausted')))
  b={**self.body,'resume':True,'forward_advance':False};wrong=replace(self.cfg,scene_face_crops={s['id']:[] for s in self.prepared[4]})
  with self.assertRaises(Held):self.grant(wrong,b)
  resumed=self.grant(body=b);self.assertNotEqual(resumed['claim'],g['claim']);self.assertEqual(resumed['forward_crop_scope'],g['forward_crop_scope'])
  with patch('hosted_cloudflare_image.httpx.stream') as external:
   run_batch(self.reader,resumed,config=wrong);external.assert_not_called()
  d=self.ledger.read()[0];self.assertEqual(d['cloudflare_image_usage']['batch']['status'],'paused');self.assertEqual(len(d['cloudflare_image_usage']['attempts']),1)
 def test_exact_298_only_after_fully_reviewed_297_and_new_reconciliation(self):
  g=self.grant();run_batch(self.reader,g,config=self.cfg,post=lambda url,**kw:FakeResponse(200,png(),'image/png'))
  d=self.ledger.read()[0];r=d['art_jobs'][self.nkey];self.assertEqual(r['state'],'review_required');self.assertTrue(self.q.forward_priority_blocked(d,{'chapter':298,'owner_plan_import':{'mode':'forward_metadata_only_v1'}}))
  def settle(d):
   r=d['art_jobs'][self.nkey];r.update(state='complete',phase='approved_in_drive',qa_publish_claim={'candidate':FP},qa_scene_receipts={s['id']:{'decision':'approve','scene':s['id'],'candidate':FP,'image_sha256':'1'*64,'checks':list(CHECKS)} for s in r['scenes']})
   rr=d['art_jobs'][self.nkey298];rr.update(planner_attempted=True,planner_attempt_count=2,planner_protocol_revision=V2,planner_attempt_finished_at=time.time(),visual_input_error='planner_provider_503')
   u=d['cloudflare_image_usage'];covered=covered_receipts(u,self.today);reserved=u['days'][self.today];u['analytics_reconciliations'][self.today].append({'account':self.account,'day':self.today,'baseline_count':0,'baseline_neurons_micro':0,'count':len(covered),'expected_count':len(covered),'ledger_reserved_neurons':reserved,'neurons_micro':200000000,'covered':covered});return True,None
  self.ledger.mutate(settle);r=self.ledger.read()[0]['art_jobs'][self.nkey];self.q.approved_art=lambda:{'296':{'version':VER,'revision':PRIOR_REV,'id':'synthetic-296'},'297':{'version':V297,'revision':r['art_revision'],'id':'synthetic-297'}}
  self.assertEqual(self.client.post(self.fpath298,json=self.body_for(self.fpath298),headers=self.headers).status_code,202)
  prepared=context(self.reader,298,V298,'scene-001');r298=prepared[2];info=prepared[-1];cfg=replace(self.cfg,crop_plan_hash=r298['owner_plan_import']['plan_sha256'],crop_art_revision=r298['art_revision'],scene_face_crops={s['id']:['char_a'] for s in prepared[4]})
  before=copy.deepcopy(self.ledger.read()[0]);grant=start_batch(self.reader,298,V298,'scene-001',{'confirm':True,'context':info['context'],'resume':False,'forward_advance':True},config=cfg)
  after=self.ledger.read()[0];self.assertEqual(grant['chapter'],298);u=after['cloudflare_image_usage'];old=before['cloudflare_image_usage'];self.assertEqual(u['attempts'],old['attempts']);self.assertEqual(u['days'],old['days']);self.assertEqual(u['batch_history'][-1],old['batch']);self.assertEqual(after['art_jobs'][self.nkey],before['art_jobs'][self.nkey])
 def test_298_opaque_and_297_prior_approval_are_both_required(self):
  self.assertFalse(self.ctx(self.fpath298)['write_conditions']['formal_provider_exhaustion'])
  with self.assertRaises(Exception):start_batch(self.reader,298,V298,'scene-001',self.body,config=self.cfg)
