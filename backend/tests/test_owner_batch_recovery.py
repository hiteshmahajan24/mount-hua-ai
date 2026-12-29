import json,time,threading,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from hosted_batch_recovery import create_policy,record_gemini_success,public_status,ready_after
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger,RenderBroker
from hosted_speaker_auto import DurableSpeakerReviewer
from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
from test_hosted_art_queue import Meta,Store,Sources
VER='a'*32
class BatchRecoveryTests(unittest.TestCase):
 def setUp(self):
  self.now=[5000.];self.center=[295];m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.store=Store();self.scope=lambda:set(range(self.center[0],self.center[0]+8));self.q=ArtQueue(self.ledger,self.store,clock=lambda:self.now[0],window=self.scope);self.blob=json.dumps([{'start':0,'end':1,'text':'synthetic original'}]).encode();self.archive=SimpleNamespace(center=lambda:self.center[0],work_window=self.scope);self.b=RenderBroker(self.archive,self.store,Sources(),self.ledger);self.addCleanup(self.b.pool.shutdown);self.b.wake=Mock();self.b.art_queue=self.q;self.b.visual_worker=Mock();self.b.visual_worker.inputs.revision_plan_absent.return_value=True
  self.id=None
 def policy(self):
  r=create_policy(self.ledger,self.center[0],quota_confirmed=True,clock=lambda:self.now[0],center_check=lambda:self.center[0]);self.assertEqual(r['state'],'authorized');self.id=self.ledger.read()[0]['batch_recovery_policy']['id'];return r
 def legacy(self,ch,code='planner_attempt_already_used',count=1,**extra):
  row=self.q.enqueue(ch,VER,self.blob);self.ledger.mutate(lambda d:(d['art_jobs'][f'{ch}:{VER}'].update(planner_attempted=True,planner_attempt_count=count,phase='waiting_approved_visual_inputs',visual_input_error=code,planner_attempt_finished_at=10,updated=10,**extra) is None,None));return row
 def marker(self,stamp=None):self.ledger.mutate(lambda d:(record_gemini_success(d,self.now[0]-1 if stamp is None else stamp) is None,None))
 def apply(self):
  with patch('hosted_render_jobs.time.time',side_effect=lambda:self.now[0]):return self.b.apply_batch_recovery(self.ledger.read()[0])
 def test_scope_grant_once_and_focus_change_stops(self):
  r=self.policy();self.assertEqual(r['targets'],list(range(296,303)));self.assertEqual(create_policy(self.ledger,295,quota_confirmed=True,clock=lambda:self.now[0])['state'],'already_authorized');self.legacy(297);self.marker();self.center[0]=296;self.assertFalse(self.apply());self.assertEqual(public_status(self.ledger.read()[0],296,self.now[0])['reason'],'focus_changed');self.assertEqual(len(self.ledger.read()[0]['batch_recovery_policy']['actions']),0)
 def test_no_overlap_296_and_only_eligible_297_298(self):
  self.policy();self.legacy(296,'planner_provider_503',3,planner_503_continuation_authorized=PLANNER_PROTOCOL_REVISION);self.legacy(297);self.legacy(298);self.marker();self.assertFalse(self.apply())
  self.ledger.mutate(lambda d:(d['art_jobs']['296:'+VER].pop('planner_503_continuation_authorized') is not None,None));self.assertTrue(self.apply());doc=self.ledger.read()[0];self.assertFalse(doc['art_jobs']['296:'+VER].get('planner_retry_authorized',False));self.assertTrue(doc['art_jobs']['297:'+VER]['planner_retry_authorized']);self.assertEqual(set(doc['batch_recovery_policy']['actions']),{'art:297'});self.assertFalse(self.apply())
  self.assertTrue(self.q.reserve_planner(doc['art_jobs']['297:'+VER]));self.q.wait_for_inputs(doc['art_jobs']['297:'+VER],code='planner_validation_shape');self.assertTrue(self.apply());self.assertEqual(set(self.ledger.read()[0]['batch_recovery_policy']['actions']),{'art:297','art:298'})
 def test_unknown_quota_stale_success_cooldown_denied_and_429_hold(self):
  self.policy();self.legacy(297,'planner_provider_429');self.legacy(298);self.assertFalse(self.apply());self.marker(stamp=1);self.assertFalse(self.apply());self.marker();self.ledger.mutate(lambda d:(d.update(visual_planner_next_allowed=self.now[0]+60) is None,None));self.assertFalse(self.apply());self.now[0]+=61;self.assertTrue(self.apply());doc=self.ledger.read()[0];self.assertFalse(doc['art_jobs']['297:'+VER].get('planner_retry_authorized',False));self.assertEqual(set(doc['batch_recovery_policy']['actions']),{'art:298'})
 def test_speaker_unavailable_rearmed_once_without_provider_call(self):
  self.policy();self.marker();provider=Mock();self.b.reviewer=DurableSpeakerReviewer(self.ledger,provider,clock=lambda:self.now[0]);self.ledger.mutate(lambda d:(d['jobs'].update({'299':{'chapter':299,'job':'job299','state':'failed','phase':'speaker_attribution_review_required'}}) is None and d.update(speaker_attempts={'hash':{'chapter':299,'status':'unavailable','attempt_count':1,'finished_at':10}}) is None,None));self.assertTrue(self.apply());doc=self.ledger.read()[0];self.assertEqual(doc['jobs']['299']['state'],'queued');self.assertEqual(doc['speaker_attempts']['hash']['status'],'rearmed');self.assertEqual(set(doc['batch_recovery_policy']['actions']),{'speaker:299'});provider.assert_not_called();self.assertFalse(self.apply())
 def test_atomic_policy_action_under_concurrent_rearm(self):
  self.policy();self.legacy(297);self.marker();barrier=threading.Barrier(2);results=[]
  def worker():barrier.wait();results.append(self.q.rearm_planner(297,VER,provider_ready=True,batch_policy_id=self.id,batch_center=295))
  workers=[threading.Thread(target=worker) for _ in range(2)];[t.start() for t in workers];[t.join() for t in workers];self.assertEqual(sum(r['state']=='rearmed' for r in results),1);self.assertEqual(len(self.ledger.read()[0]['batch_recovery_policy']['actions']),1)
 def test_success_marker_same_model_and_after_failure_only(self):
  self.policy();self.marker(4999);doc=self.ledger.read()[0];self.assertFalse(ready_after(doc,4999,5000));self.assertTrue(ready_after(doc,4998,5000));doc['gemini_verified_success']['model']='other';self.assertFalse(ready_after(doc,4998,5000));doc['gemini_verified_success']['model']=__import__('hosted_speaker_review').MODEL;doc['gemini_last_failure_at']=5000;self.assertFalse(ready_after(doc,4998,5000))
 def test_checkpoint_migration_requires_exact_current_attempt_and_encrypted_readback(self):
  from hosted_visual_worker import ApprovedInputs,PlannerCheckpoint
  from hosted_visual_planner import AutomaticVisualPlanner
  from test_hosted_art_vault import Store as Objects
  from test_visual_planner_checkpoint import candidate
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');queue=ArtQueue(ledger,self.store,clock=lambda:self.now[0]);rows=[{'start':0,'end':1,'text':'synthetic original'}];row=queue.enqueue(296,VER,json.dumps(rows).encode());queue.reserve_planner(row);objects=Objects();planner=AutomaticVisualPlanner('x'*30,free_confirmed=True,text_consent=True)
  with patch.object(planner,'request',side_effect=lambda cues,allowed,previous:candidate(cues)):planner.plan(rows,{'refs':{'char_a':{'approved':True,'original':True}}},checkpoint=PlannerCheckpoint(queue,objects,objects,m.key,row))
  live=ledger.read()[0]['art_jobs']['296:'+VER];inputs=ApprovedInputs(objects,objects,m.key,'index-id',None,None,planner);self.assertEqual(inputs.verified_first_batch_lower_bound(live,self.now[0]+1),self.now[0]);self.assertIsNone(inputs.verified_first_batch_lower_bound(dict(live,planner_attempt_count=2),self.now[0]+1));self.assertIsNone(inputs.verified_first_batch_lower_bound(live,self.now[0]+1801))
  receipt=live['planner_batches'][PLANNER_PROTOCOL_REVISION+':0'];objects.values[receipt['id']]=b'corrupt';self.assertIsNone(inputs.verified_first_batch_lower_bound(live,self.now[0]+1))
 def test_broker_authorize_rechecks_exact_center_without_queue_or_provider_action(self):
  self.assertEqual(self.b.authorize_batch_recovery(296,quota_confirmed=True)['reason'],'reading_focus_changed');self.assertEqual(self.b.authorize_batch_recovery(295,quota_confirmed=False)['reason'],'quota_or_focus_unconfirmed');self.assertEqual(self.b.authorize_batch_recovery(295,quota_confirmed=True)['state'],'authorized');self.b.wake.assert_not_called()
 def test_normal_broker_drain_applies_policy_without_gpu_or_manual_per_chapter(self):
  self.policy();self.legacy(297);self.marker();self.b.visual_worker.run_one.return_value=False
  with patch('hosted_render_jobs.time.time',side_effect=lambda:self.now[0]),patch('hosted_render_jobs.eligible_t4',return_value=False),patch('hosted_render_jobs.render') as render:
   self.b._drain();render.assert_not_called()
  self.assertTrue(self.ledger.read()[0]['art_jobs']['297:'+VER]['planner_retry_authorized']);self.b.visual_worker.run_one.assert_called_once()
