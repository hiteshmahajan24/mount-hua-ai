"""Synthetic real-thread scheduler tests: no network, API key or real chapter."""
import threading,time,unittest,json
from unittest.mock import patch
from pathlib import Path
from test_cloudflare_image import CloudflareAdapterTests,FakeResponse,png
from test_alt_candidate import C,V
from hosted_visual_worker import canonical,digest
from hosted_semantic_art import semantic_scenes
from test_hosted_art_queue import sample_beats
from hosted_cloudflare_image import Config,day,Held,start_batch,run_batch,reserve_scene,MAX_PARALLEL
import hosted_cloudflare_image as cf

class ParallelTests(CloudflareAdapterTests):
 def setUp(self):
  super().setUp()
  self.login_alt()
  count=5
  blob=json.dumps([{'start':i,'end':i+.8,'text':f'Original synthetic scene {i}'} for i in range(count)]).encode()
  (self.archive.root/'timestamps.json').write_bytes(blob)
  plan=self.worker.inputs.read('visual-plan-v1','x');beats=sample_beats(count)
  for i,b in enumerate(beats):
   b['location']=f'courtyard {i}';b['action']=f'grounded action {i}'
  specs=semantic_scenes([f'cue-{i:04d}' for i in range(1,count+1)],beats)
  self.assertEqual(len(specs),count)
  timings=[{k:sp[k] for k in ('id','first_cue','last_cue')} for sp in specs]
  plan.update(beats=beats,cue_hash=digest(blob))
  def modify(doc):
   row=doc['art_jobs'][f'{C}:{V}'];row.update(cue_hash=digest(blob),cue_count=count,semantic_bound=True,scenes=timings,total=count)
   row['owner_plan_import']['plan_sha256']=digest(canonical(plan))
   return True,None
  self.q.ledger.mutate(modify)
  self.cfg=Config('a'*32,'fixture_token_only_not_real',10000,day(time.time()))
 def grant(self,cfg=None):
  info=self.get_context(1)
  return start_batch(self.reader,C,V,'scene-001',{'confirm':True,'context':info['context'],'resume':False},config=cfg or self.cfg)
 def test_forward_stage_blocks_new_cf_grant_before_any_provider_call(self):
  info=self.get_context(1);body={'confirm':True,'context':info['context'],'resume':False}
  self.q.ledger.mutate(lambda d:(True,d.update(forward_plan_stage={'chapter':297,'version':'b'*32,'job':'c'*32,'plan_sha256':'d'*64})))
  with patch.object(cf.httpx,'stream') as post:
   with self.assertRaises(Held) as exc:start_batch(self.reader,C,V,'scene-001',body,config=self.cfg)
   self.assertEqual(exc.exception.code,'cf_forward_metadata_stage_active');post.assert_not_called();self.assertNotIn('cloudflare_image_usage',self.q.ledger.read()[0])
  self.q.ledger.mutate(lambda d:(True,d.pop('forward_plan_stage')));grant=self.grant();self.assertEqual(grant['chapter'],296)
 def test_parallel_real_overlap_and_first_checkpoint_does_not_wait_for_others(self):
  grant=self.grant();self.assertEqual(grant['parallelism'],MAX_PARALLEL)
  started=[];lock=threading.Lock();first=threading.Barrier(3);saved=threading.Event();counter={'active':0,'peak':0}
  raw=png()
  class Response(FakeResponse):
   def __exit__(self,*args):
    with lock:counter['active']-=1
  real_upload=cf.upload
  def checkpoint(*args,**kwargs):
   result=real_upload(*args,**kwargs);saved.set();return result
  def post(url,**kw):
   seed=int(dict(kw['files'])['seed'][1])
   with lock:
    counter['active']+=1;counter['peak']=max(counter['peak'],counter['active']);started.append(seed)
   # Prove each call has its own already committed reservation and budget.
   doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];matched=[r for r in u['attempts'].values() if r['seed']==seed]
   self.assertEqual(len(matched),1);self.assertEqual(matched[0]['status'],'reserved');self.assertIn(matched[0]['run'],u['active_runs'])
   if seed<=3:
    first.wait(5)
    if seed!=1 and not saved.wait(5):raise AssertionError('first completed image was not checkpointed while siblings in flight')
   return Response(200,raw,'image/png')
  with patch.object(cf,'upload',side_effect=checkpoint):
   run_batch(self.reader,grant,config=self.cfg,post=post)
  doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];row=doc['art_jobs'][f'{C}:{V}']
  self.assertEqual(counter['peak'],3);self.assertEqual(counter['active'],0);self.assertEqual(sorted(started),[1,2,3,4,5]);self.assertTrue(saved.is_set())
  self.assertEqual(u['batch']['status'],'complete');self.assertFalse(u.get('active_runs'));self.assertFalse(u.get('active'));self.assertEqual(len(u['attempts']),5)
  self.assertTrue(all(r['status']=='complete' for r in u['attempts'].values()))
  self.assertEqual(u['days'][day(time.time())],sum(r['neurons'] for r in u['attempts'].values()))
  self.assertEqual([r['start'] for r in row['candidate_batches']],list(range(5)));self.assertEqual(row['state'],'review_required');self.assertIsNone(self.art.get_manifest(C,V))
 def test_first_provider_gate_stops_further_admission_preserves_legitimate_inflight(self):
  grant=self.grant();barrier=threading.Barrier(3);held=threading.Event();started=[];lock=threading.Lock();raw=png()
  real_finish=cf.finish_scene
  def finish(res,status,code=None,media=None,**kwargs):
   result=real_finish(res,status,code,media,**kwargs)
   if code=='cf_provider_rate_limited':held.set()
   return result
  def post(url,**kw):
   seed=int(dict(kw['files'])['seed'][1])
   with lock:started.append(seed)
   barrier.wait(5)
   if seed==2:return FakeResponse(429)
   if not held.wait(5):raise AssertionError('provider hold not persisted')
   return FakeResponse(200,raw,'image/png')
  with patch.object(cf,'finish_scene',side_effect=finish):
   run_batch(self.reader,grant,config=self.cfg,post=post)
  doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];row=doc['art_jobs'][f'{C}:{V}']
  self.assertEqual(sorted(started),[1,2,3]);self.assertEqual(u['hold']['code'],'cf_provider_rate_limited')
  self.assertEqual(u['batch']['status'],'paused');self.assertEqual(u['batch']['reason'],'cf_provider_rate_limited')
  self.assertEqual(sorted((r['scene'],r['status']) for r in u['attempts'].values()),[('scene-001','complete'),('scene-002','failed'),('scene-003','complete')])
  self.assertEqual([r['start'] for r in row['candidate_batches']],[0,2]);self.assertEqual(row['done'],2)
  self.assertEqual(u['days'][day(time.time())],sum(r['neurons'] for r in u['attempts'].values()))
  self.assertFalse(u.get('active_runs'));self.assertIsNone(self.art.get_manifest(C,V))
  with self.assertRaises(Held):start_batch(self.reader,C,V,'scene-004',{'confirm':True,'context':self.get_context(4)['context'],'resume':True},config=self.cfg)
 def test_first_number_failed_later_siblings_saved_for_denied_503_uncertain(self):
  for status,code in [(403,'cf_provider_denied'),(503,'cf_provider_unavailable'),(500,'cf_provider_unverified')]:
   with self.subTest(status=status):
    self.setUp();grant=self.grant();barrier=threading.Barrier(3);held=threading.Event();started=[];lock=threading.Lock();raw=png()
    real_finish=cf.finish_scene
    def finish(res,state,error=None,media=None,**kwargs):
     result=real_finish(res,state,error,media,**kwargs)
     if error==code:held.set()
     return result
    def post(url,**kw):
     seed=int(dict(kw['files'])['seed'][1])
     with lock:started.append(seed)
     barrier.wait(5)
     if seed==1:return FakeResponse(status)
     if not held.wait(5):raise AssertionError('provider hold not persisted')
     return FakeResponse(200,raw,'image/png')
    with patch.object(cf,'finish_scene',side_effect=finish):
     run_batch(self.reader,grant,config=self.cfg,post=post)
    doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];row=doc['art_jobs'][f'{C}:{V}']
    self.assertEqual(sorted(started),[1,2,3]);self.assertEqual(u['hold']['code'],code)
    self.assertEqual([r['start'] for r in row['candidate_batches']],[1,2]);self.assertEqual(row['done'],2);self.assertEqual(u['batch']['status'],'paused');self.assertFalse(u.get('active_runs'))
    self.assertEqual(sorted((r['scene'],r['status']) for r in u['attempts'].values()),[('scene-001','failed'),('scene-002','complete'),('scene-003','complete')])
    self.assertIsNone(self.art.get_manifest(C,V))
    with self.assertRaises(Held):start_batch(self.reader,C,V,'scene-001',{'confirm':True,'context':self.get_context(1)['context'],'resume':True},config=self.cfg)
 def test_parallel_global_budget_never_double_allocates(self):
  cfg=Config('a'*32,'fixture_token_only_not_real',800,day(time.time()));grant=self.grant(cfg)
  with patch.object(cf.httpx,'stream',return_value=FakeResponse(200,png(),'image/png')) as post:
   run_batch(self.reader,grant,config=cfg);post.assert_called_once()
  doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];row=doc['art_jobs'][f'{C}:{V}']
  self.assertEqual(u['batch']['status'],'paused');self.assertEqual(u['batch']['reason'],'cf_budget_exhausted')
  self.assertLessEqual(u['days'][day(time.time())],800);self.assertEqual(len(u['attempts']),1);self.assertEqual(row['done'],1)
  self.assertFalse(u.get('active_runs'));self.assertFalse(u.get('hold'))
 def test_crash_reserved_scene_and_duplicate_coordinator_no_retry(self):
  grant=self.grant();runner='c'*32
  self.q.ledger.mutate(lambda d:(True,d['cloudflare_image_usage']['batch'].update(runner=runner)))
  body={'confirm':True,'context':self.get_context(1)['context']}
  reserved=reserve_scene(self.reader,C,V,'scene-001',body,config=self.cfg,batch_claim=grant['claim'],batch_runner=runner,parallel=True)
  self.assertTrue(reserved['parallel'])
  # A forged browser upload cannot race the exact active provider scene.
  manual=self.payload(1,self.get_context(1));manual['provenance']['generation_id']='client-'+reserved['run']
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=manual,headers=self.headers).status_code,409)
  with self.assertRaises(Held):reserve_scene(self.reader,C,V,'scene-001',body,config=self.cfg,batch_claim=grant['claim'],batch_runner=runner,parallel=True)
  with patch.object(cf.httpx,'stream') as post:
   run_batch(self.reader,grant,config=self.cfg);post.assert_not_called()
  with self.assertRaises(Held):start_batch(self.reader,C,V,'scene-001',{**body,'resume':True},config=self.cfg)
  doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage']
  self.assertEqual(list(u['active_runs']),[reserved['run']]);self.assertEqual(len(u['attempts']),1)
  self.assertEqual(next(iter(u['attempts'].values()))['status'],'reserved')
 def test_saved_scene_skipped_from_exact_ledger_and_context_prepared_once_per_missing_scene(self):
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  grant=self.grant();raw=png()
  real_context=cf.context
  with patch.object(cf,'context',wraps=real_context) as contexts,patch.object(cf.httpx,'stream',return_value=FakeResponse(200,raw,'image/png')) as post:
   run_batch(self.reader,grant,config=self.cfg)
   self.assertEqual(post.call_count,4)
   self.assertEqual([call.args[3] for call in contexts.call_args_list],['scene-002','scene-003','scene-004','scene-005'])
  self.assertEqual(self.q.ledger.read()[0]['cloudflare_image_usage']['batch']['status'],'complete')
 def test_one_exact_runner_cache_used_across_generation_and_candidate_storage(self):
  grant=self.grant();raw=png();inputs=self.worker.inputs
  with patch.object(inputs,'_reference',wraps=inputs._reference) as refs,patch.object(self.archive,'lease',wraps=self.archive.lease) as leases,patch.object(cf.httpx,'stream',return_value=FakeResponse(200,raw,'image/png')) as post:
   run_batch(self.reader,grant,config=self.cfg)
   self.assertEqual(post.call_count,5)
   self.assertEqual(refs.call_count,1);self.assertEqual(leases.call_count,1)
  self.assertEqual(self.q.ledger.read()[0]['cloudflare_image_usage']['batch']['status'],'complete')
 def test_prepared_context_rejects_changed_registry_before_reservation(self):
  grant=self.grant();runner='c'*32
  self.q.ledger.mutate(lambda d:(True,d['cloudflare_image_usage']['batch'].update(runner=runner)))
  prepared=cf.context(self.reader,C,V,'scene-001');info=prepared[-1]
  registry=self.worker.inputs.read('visual-inputs-v1',self.worker.inputs.index);registry['different_revision']=True
  with self.assertRaises(Held):reserve_scene(self.reader,C,V,'scene-001',{'confirm':True,'context':info['context']},config=self.cfg,batch_claim=grant['claim'],batch_runner=runner,parallel=True,_prepared=prepared)
  self.assertFalse(self.q.ledger.read()[0]['cloudflare_image_usage']['attempts'])
 def test_readonly_status_revision_race_explicitly_unverified_not_idle(self):
  from services.private_archive import ArchiveError
  from hosted_cloudflare_image import batch_status
  self.grant()
  with patch.object(self.q.ledger,'read',side_effect=ArchiveError('Private metadata changed during download; retry')):
   st=batch_status(self.reader,C,V)
   self.assertEqual(st['state'],'unverified');self.assertIsNone(st['active_count']);self.assertIsNone(st['active_request']);self.assertIsNone(st['provider_held'])
  st=batch_status(self.reader,C,V);self.assertEqual(st['state'],'running');self.assertEqual(st['active_count'],0)
 def test_old_grant_without_parallel_field_remains_serial(self):
  grant=self.grant();grant.pop('parallelism')
  self.q.ledger.mutate(lambda d:(True,d['cloudflare_image_usage']['batch'].pop('parallelism')))
  raw=png();seen=[]
  def post(url,**kw):
   u=self.q.ledger.read()[0]['cloudflare_image_usage'];self.assertTrue(u.get('active'));self.assertFalse(u.get('active_runs'))
   seen.append(int(dict(kw['files'])['seed'][1]));return FakeResponse(200,raw,'image/png')
  run_batch(self.reader,grant,config=self.cfg,post=post)
  self.assertEqual(seen,[1,2,3,4,5]);self.assertEqual(self.q.ledger.read()[0]['cloudflare_image_usage']['batch']['status'],'complete')
 # Existing adapter tests use the original two-scene fixture, tested separately.
 test_exact_route_private_generation_and_durable_storage=None
 test_denied_429_503_hold_and_no_repeat=None
 test_disabled_budget_and_invalid_response=None
 test_batch_auth_all_remaining_saved_and_no_second_start=None
 test_batch_denial_stops_and_explicit_resume_rejected=None
 test_batch_budget_pause_then_explicit_genuinely_unstarted_resume=None
 test_batch_resume_fences_old_claim_without_replaying=None
 test_grounded_style_and_exact_face_crop_inputs=None
 test_native_jpeg_conversion_and_exact_crop_scope=None
 test_original_reference_and_conservative_bound=None
 test_scoped_oauth_dot_token_config_and_private_ui=None
 # Partial QA tests are exercised against their original two-scene unauthenticated fixture.
 test_partial_scene_review_during_generation_persists_into_complete_publish=None
 test_partial_rejection_and_drift_never_publishes=None

if __name__=='__main__':unittest.main()
