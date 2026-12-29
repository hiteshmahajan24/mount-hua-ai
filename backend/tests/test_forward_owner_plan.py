import copy,hashlib,json,time,unittest
from unittest.mock import patch
from hosted_catalog import decode
from hosted_forward_owner_plan import MODE,POLICY,formal_exhausted
from hosted_visual_qa import CHECKS
from hosted_visual_planner import PLANNER_PROTOCOL_REVISION as V2,EVIDENCE_PROTOCOL_REVISION as V3
from test_owner_plan_import import OwnerPlanImportTests,VER
from test_visual_planner_checkpoint import candidate

V297='c'*32;V298='d'*32; PRIOR_REV='e'*32; FP='f'*64
class ForwardOwnerPlanTests(unittest.TestCase):
 def setUp(self):
  # Reuse existing verified source/archive/index fixture and authentication wiring, never production data.
  OwnerPlanImportTests.setUp(self)
  self.login=lambda:OwnerPlanImportTests.login(self)
  txt=hashlib.sha256(json.dumps([r['text'] for r in self.rows],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
  self.addCleanup(patch.stopall)
  patch('hosted_forward_owner_plan.FORWARD',{297:(V297,len(self.rows),txt),298:(V298,len(self.rows),txt)}).start();patch('hosted_forward_owner_plan.PRIOR_VERSION',VER).start()
  self.store.rows['297']['version']=V297;self.store.rows['298']['version']=V298
  self.frow=self.q.enqueue(297,V297,self.blob);self.nkey='297:'+V297;self.fpath='/api/art/297/'+V297+'/owner-plan'
  self.q.enqueue(298,V298,self.blob);self.nkey298='298:'+V298;self.fpath298='/api/art/298/'+V298+'/owner-plan'
  self.hold={'code':'colab_allocate_failed_precondition','at':time.time(),'provider_status':'FAILED_PRECONDITION','provider_reason':'QUOTA_EXCEEDED_USAGE_TIME'}
  def op(d):
   row=d['art_jobs'][self.nkey];row.update(planner_attempted=True,planner_attempt_count=3,planner_evidence_revision_count=1,planner_protocol_revision=V3,planner_evidence_revision_history={'previous_attempt_count':2,'previous_protocol':V2,'previous_failure':'planner_validation_evidence','new_protocol':V3,'center':295},visual_input_error='planner_provider_503',planner_attempt_finished_at=time.time(),phase='waiting_approved_visual_inputs')
   d['art_jobs'][self.nkey298].update(planner_attempted=True,planner_attempt_count=2,planner_attempt_finished_at=time.time(),visual_input_error='planner_attempt_already_used',phase='waiting_approved_visual_inputs')
   d['gpu_hold']=self.hold;return True,None
  self.ledger.mutate(op)
 def finish_prior(self):
  self.q.approved_art=lambda:{'296':{'version':VER,'revision':PRIOR_REV,'id':'synthetic-approved-index'}}
  def op(d):
   prior=d['art_jobs'][self.key];prior.update(state='complete',phase='approved_in_drive',art_revision=PRIOR_REV,done=1,total=1,scenes=[{'id':'scene-001'}],owner_plan_import={'state':'complete','scene_review_policy':POLICY},qa_scene_receipts={'scene-001':{'decision':'approve','candidate':FP,'scene':'scene-001','image_sha256':'1'*64,'checks':list(CHECKS)}},qa_publish_claim={'candidate':FP});return True,None
  self.ledger.mutate(op)
 def ctx(self,path=None):return self.client.get((path or self.fpath)+'-context?center=295').json()
 def body_for(self,path=None):
  ctx=self.ctx(path)
  return {**{k:ctx[k] for k in ('center','cue_hash','art_revision','registry_sha256')},'confirm':True,'source_grounding_reviewed':True,'planner_revision':V2,'decisions':candidate([{'id':f'cue-{i:04d}'} for i in range(1,22)])}
 def test_296_first_then_independent_metadata_only(self):
  self.assertEqual(self.client.get(self.fpath+'-context?center=295').status_code,401);self.login()
  ctx=self.ctx();self.assertFalse(ctx['write_eligible']);self.assertFalse(ctx['write_conditions']['first_priority_296_fully_approved_or_partial_quiescent'])
  self.assertEqual(self.client.post(self.fpath,json=self.body_for(),headers=self.headers).status_code,409);self.finish_prior();self.assertTrue(self.ctx()['write_eligible']);body=self.body_for();self.assertEqual(self.client.post(self.fpath,json=body).status_code,403)
  before=copy.deepcopy(self.ledger.read()[0]);old=before['art_jobs'][self.nkey]
  with patch('hosted_visual_planner.AutomaticVisualPlanner.request') as provider,patch('hosted_colab_client.call') as colab:
   r=self.client.post(self.fpath,json=body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertTrue(r.json()['metadata_only']);self.assertTrue(r.json()['generation_still_held']);self.assertFalse(r.json()['artwork_approved']);provider.assert_not_called();colab.assert_not_called()
  after=self.ledger.read()[0];row=after['art_jobs'][self.nkey];self.assertEqual(after['gpu_hold'],before['gpu_hold']);self.assertEqual(after['groq_usage'],before['groq_usage']);self.assertEqual(after['jobs'],before['jobs']);self.assertEqual(after['art_jobs'][self.key],before['art_jobs'][self.key]);self.assertEqual(row['owner_plan_import']['state'],'complete');self.assertEqual(row['owner_plan_import']['mode'],MODE)
  for k in ('state','phase','planner_attempt_count','planner_evidence_revision_history','planner_attempt_finished_at','visual_input_error','art_revision','cue_hash','done'):
   self.assertEqual(row[k],old[k])
  for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized','candidate_batches','qa_scene_receipts'):
   self.assertNotIn(k,row)
  index=decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key);plan=decode('visual-plan-v1',self.objects.values[index['plans'][self.nkey]],self.meta.key);self.assertEqual(plan['scene_review_policy'],POLICY);self.assertEqual(plan['origin'],'owner_grounding_reviewed_visual_draft');self.assertNotIn('evidence',plan['beats'][0]);self.assertEqual(self.client.post(self.fpath,json=body,headers=self.headers).status_code,409)
 def test_approved_repaired_prior_preserves_only_recorded_sibling_signature(self):
  self.login();self.finish_prior()
  def change(d,history=False):
   r=d['art_jobs'][self.key];old='a'*64;r.update(total=2,done=2,scenes=[{'id':'scene-001'},{'id':'scene-002'}]);r['qa_scene_receipts']['scene-001']['candidate']=old;r['qa_scene_receipts']['scene-002']={'candidate':FP,'scene':'scene-002','decision':'approve','checks':list(CHECKS),'image_sha256':'2'*64};r['qa_prior_candidate_signatures']=[old]
   if history:r['qa_rejected_history']={'scene-002':[{'review':{'candidate':old,'scene':'scene-002','decision':'reject'}}]}
   return True,None
  self.ledger.mutate(change);self.assertFalse(self.ctx()['write_eligible']);self.ledger.mutate(lambda d:change(d,True));self.assertTrue(self.ctx()['write_eligible'])
 def test_exact_scene_local_qa_receipt_accepted_after_publish_and_stale_rejected(self):
  from hosted_visual_qa import scene_fingerprint
  self.login();self.finish_prior()
  def op(d):
   r=d['art_jobs'][self.key];r['alternate_intake']={'source':'owner_alternate_generation_v1','plan_hash':'9'*64};r['candidate_plan_hash']='9'*64;r['candidate_batches']=[{'start':0,'end':1,'id':'synthetic-candidate','plan_hash':'9'*64,'source':'owner_alternate_generation_v1'}]
   r['qa_scene_receipts']['scene-001'].update(scope='exact_scene_qa_v1',candidate=scene_fingerprint(r,'scene-001'));return True,None
  self.ledger.mutate(op);self.assertTrue(self.ctx()['write_eligible'])
  self.ledger.mutate(lambda d:(d['art_jobs'][self.key]['qa_scene_receipts']['scene-001'].update(candidate='0'*64) is None,None));self.assertFalse(self.ctx()['write_eligible'])
 def test_298_opaque_error_scope_and_evidence_fail_closed(self):
  self.login();self.finish_prior();self.assertFalse(self.ctx(self.fpath298)['write_conditions']['formal_provider_exhaustion']);self.assertEqual(self.client.post(self.fpath298,json=self.body_for(self.fpath298),headers=self.headers).status_code,409)
  self.assertEqual(self.client.get(self.fpath+'-context?center=294').status_code,409);self.assertEqual(self.client.get('/api/art/299/'+V297+'/owner-plan-context?center=295').status_code,409)
  with patch('hosted_forward_owner_plan.FORWARD',{297:(V297,len(self.rows),'0'*64)}):self.assertEqual(self.client.get(self.fpath+'-context?center=295').status_code,409)
  self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.nkey])
 def prepare_partial(self):
  from hosted_cloudflare_image import MODEL,day
  today=day(time.time());ph='3'*64;claim='4'*32;runner='5'*32;stamp=time.time()
  def op(d):
   prior=d['art_jobs'][self.key]; prior.update(state='queued',phase='waiting_approved_worker',art_revision=PRIOR_REV,done=2,total=3,semantic_bound=True,scene_mode='semantic',scenes=[{'id':f'scene-{i+1:03d}'} for i in range(3)],owner_plan_import={'state':'complete','scene_review_policy':POLICY,'plan_sha256':'6'*64},alternate_intake={'source':'owner_alternate_generation_v1','plan_hash':ph},candidate_plan_hash=ph)
   receipts=[];attempts={}
   for i in range(2):
    identity=str(i+7)*64;run=str(i+8)*32;png=str(i+1)*64;scene=f'scene-{i+1:03d}'
    receipts.append({'id':f'synthetic-id-{i}','sha256':'1'*64,'request_hash':'2'*64,'original_png_sha256':png,'bytes':100,'plan_hash':ph,'source':'owner_alternate_generation_v1','start':i,'end':i+1,'origin':{'provider':'Cloudflare Workers AI','model':MODEL,'generation_id':'client-'+run}})
    attempts[identity]={'identity':identity,'chapter':296,'version':VER,'art_revision':PRIOR_REV,'scene':scene,'status':'complete','run':run,'model':MODEL,'day':today,'neurons':500,'batch_claim':claim,'batch_runner':runner,'parallel':True,'at':stamp+i,'finished_at':stamp+9+i,'provider_media':{'converted_png_sha256':png,'original_provider_dimensions':[1344,768]}}
   prior['candidate_batches']=receipts
   d['cloudflare_image_usage']={'account':'9'*64,'attempts':attempts,'days':{today:1000},'batch':{'chapter':296,'version':VER,'art_revision':PRIOR_REV,'cue_hash':prior['cue_hash'],'plan_hash':ph,'center':295,'total':3,'status':'paused','claim':claim,'runner':runner,'day':today,'budget':1450,'parallelism':3,'reason':'cf_budget_exhausted'}}
   return True,None
  self.ledger.mutate(op)
 def test_partial_quiescent_stages_only_then_preserves_296_priority(self):
  from hosted_alt_candidate import cloudflare_intake_guard
  self.login();self.prepare_partial();self.assertTrue(self.ctx()['write_eligible']);body=self.body_for()
  before=copy.deepcopy(self.ledger.read()[0]);replace=self.objects.replace
  def fenced(*a,**kw):
   doc=self.ledger.read()[0];self.assertEqual(doc['forward_plan_stage']['chapter'],297)
   with self.assertRaises(Exception):cloudflare_intake_guard(doc,296,VER,doc['art_jobs'][self.key],'scene-003',None)
   self.assertTrue(self.q.forward_priority_blocked(doc,doc['art_jobs'][self.nkey]))
   return replace(*a,**kw)
  with patch.object(self.objects,'replace',side_effect=fenced),patch('hosted_cloudflare_image.httpx.stream') as provider:
   r=self.client.post(self.fpath,json=body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);provider.assert_not_called()
  d=self.ledger.read()[0];row=d['art_jobs'][self.nkey]
  self.assertEqual(row['owner_plan_import']['prior_296_stage_proof']['mode'],'partial_quiescent_parallel');self.assertNotIn('forward_plan_stage',d);self.assertEqual(d['cloudflare_image_usage'],before['cloudflare_image_usage']);self.assertEqual(d['art_jobs'][self.key],before['art_jobs'][self.key]);self.assertEqual(d['gpu_hold'],before['gpu_hold']);self.assertTrue(self.q.forward_priority_blocked(d,row));self.assertNotIn(self.nkey,[f"{rr['chapter']}:{rr['version']}" for rr in self.q.pending()])
  self.assertIsNone(self.q.bind_semantic(row,[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0021'}]))
  self.finish_prior();d=self.ledger.read()[0];self.assertFalse(self.q.forward_priority_blocked(d,d['art_jobs'][self.nkey]))
 def test_partial_requires_quiescence_exact_receipts_overlap_and_budget(self):
  self.login()
  for case in ('running','active','wrong_png','not_parallel','out_of_budget','missing_receipt','opaque'):
   self.prepare_partial()
   def bad(d):
    u=d['cloudflare_image_usage'];row=d['art_jobs'][self.key];first=next(iter(u['attempts'].values()))
    if case=='running':u['batch']['status']='running'
    elif case=='active':u['active_runs']={'a'*32:'b'*64}
    elif case=='wrong_png':first['provider_media']['converted_png_sha256']='0'*64
    elif case=='not_parallel':first['parallel']=False
    elif case=='out_of_budget':u['batch']['budget']=999
    elif case=='missing_receipt':row['candidate_batches'].pop()
    elif case=='opaque':u['hold']={'code':'cf_response_uncertain'}
    return True,None
   self.ledger.mutate(bad);ctx=self.ctx();self.assertFalse(ctx['write_eligible'],case);self.assertFalse(ctx['write_conditions']['first_priority_296_fully_approved_or_partial_quiescent'],case);self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.nkey])
 def test_stage_reservation_fence_refuses_concurrent_stage_and_remains_after_no_finish(self):
  self.login();self.prepare_partial();row=self.ledger.read()[0]['art_jobs'][self.nkey]
  self.assertTrue(self.q.reserve_owner_plan_import(row,295,'d'*64,verified_cue_count=len(self.rows)))
  d=self.ledger.read()[0];self.assertEqual(d['forward_plan_stage']['plan_sha256'],'d'*64);self.assertFalse(self.ctx(self.fpath298)['write_conditions']['metadata_stage_fence_available']);self.assertFalse(self.q.reserve_owner_plan_import(row,295,'d'*64,verified_cue_count=len(self.rows)))
  self.assertTrue(self.q.finish_owner_plan_import(row,'d'*64,complete=False));self.assertNotIn('forward_plan_stage',self.ledger.read()[0]);self.assertEqual(self.ledger.read()[0]['art_jobs'][self.nkey]['owner_plan_import']['state'],'storage_uncertain')
 def test_298_only_after_actual_typed_exhaustion(self):
  self.login();self.finish_prior()
  def formal(d):
   row=d['art_jobs'][self.nkey298];row.update(visual_input_error='planner_provider_503',planner_protocol_revision=V2)
   return True,None
  self.ledger.mutate(formal);self.assertTrue(self.ctx(self.fpath298)['write_eligible']);body=self.body_for(self.fpath298);hold=copy.deepcopy(self.ledger.read()[0]['gpu_hold'])
  r=self.client.post(self.fpath298,json=body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertTrue(r.json()['generation_still_held']);self.assertEqual(r.json()['provider_attempt_count'],2);self.assertEqual(self.ledger.read()[0]['gpu_hold'],hold);self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.nkey])
 def test_no_opaque_or_wrong_gpu_hold_and_no_active_candidate(self):
  self.login();self.finish_prior();body=self.body_for()
  for field in ('gpu','candidate','approval'):
   def op(d):
    d['gpu_hold']=dict(self.hold);row=d['art_jobs'][self.nkey];row.pop('candidate_upload',None);prior=d['art_jobs'][self.key];prior['qa_scene_receipts']['scene-001']['decision']='approve'
    if field=='gpu':d['gpu_hold'].pop('provider_reason')
    if field=='candidate':row['candidate_upload']={'reserved':True}
    if field=='approval':prior['qa_scene_receipts']['scene-001']['decision']='reject'
    return True,None
   self.ledger.mutate(op);self.assertFalse(self.ctx()['write_eligible']);self.assertEqual(self.client.post(self.fpath,json=body,headers=self.headers).status_code,409);self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.nkey])
 def test_cas_failure_marks_uncertain_and_never_retries(self):
  self.login();self.finish_prior();body=self.body_for();before=copy.deepcopy(self.ledger.read()[0]);initial=decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key)
  with patch.object(self.objects,'replace',side_effect=RuntimeError('CAS changed')):self.assertEqual(self.client.post(self.fpath,json=body,headers=self.headers).status_code,409)
  row=self.ledger.read()[0]['art_jobs'][self.nkey];self.assertEqual(row['owner_plan_import']['state'],'storage_uncertain');self.assertEqual(row['planner_attempt_count'],before['art_jobs'][self.nkey]['planner_attempt_count']);self.assertEqual(self.ledger.read()[0]['gpu_hold'],before['gpu_hold']);self.assertEqual(decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key),initial);self.assertEqual(self.client.post(self.fpath,json=body,headers=self.headers).status_code,409)
if __name__=='__main__':unittest.main()
