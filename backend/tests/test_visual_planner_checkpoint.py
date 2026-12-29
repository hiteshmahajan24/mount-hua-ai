import json,unittest
from unittest.mock import Mock,patch
from hosted_visual_planner import AutomaticVisualPlanner,validate_decisions,response_schema,PLANNER_PROTOCOL_REVISION
from hosted_visual_diagnostics import VisualInputIssue
from hosted_visual_worker import PlannerCheckpoint
from hosted_art_queue import ArtQueue,PLANNER_REARM_COOLDOWN
from hosted_render_jobs import JobLedger
from test_hosted_art_queue import Meta,Store
from test_hosted_art_vault import Store as Objects
VER='a'*32

def candidate(cues):return [{'cue':c['id'],'location':'garden','cast':['char_a'],'action':'standing','memory':'present','emotion':'calm','prompt':'Original cinematic illustration in a quiet garden','negative':'text','characters':[{'id':'char_a','region':[0.1,.1,.6,.9]}],'seed':i+1,'evidence':'synthetic'} for i,c in enumerate(cues)]
class StructuredPlannerTests(unittest.TestCase):
 def setUp(self):
  self.planner=AutomaticVisualPlanner('x'*30,free_confirmed=True,text_consent=True);self.rows=[{'text':'synthetic original fixture', 'start':i,'end':i+.8} for i in range(21)];self.index={'refs':{'char_a':{'approved':True,'original':True}}}
 def test_global_cue_ids_later_batch_valid_and_schema_complete(self):
  calls=[]
  def request(cues,allowed,previous):calls.append(([c['id'] for c in cues],previous));return candidate(cues)
  with patch.object(self.planner,'request',side_effect=request):beats=self.planner.plan(self.rows,self.index)
  self.assertEqual(len(beats),21);self.assertEqual(calls[1][0],['cue-0021']);self.assertIsNotNone(calls[1][1]);self.assertEqual(beats[-1]['cue'],'cue-0021');schema=response_schema();self.assertEqual(set(schema['items']['required']),set(candidate([{'id':'cue-0021'}])[0]))
 def test_strict_failure_taxonomy_no_raw(self):
  cues,allowed=self.planner.preflight(self.rows[:1],self.index);base=candidate(cues)[0]
  for values,code in [([], 'planner_validation_shape'),([{**base,'evidence':'not present private'}],'planner_validation_evidence'),([{**base,'location':''}],'planner_validation_semantic'),([{**base,'characters':[{'id':'char_a','region':[.8,.1,.2,.9]}]}],'planner_validation_reference_region'),([{**base,'seed':-1}],'planner_validation_prompt'),([{**base,'cast':['unknown']}],'visual_references_unapproved')]:
   with self.assertRaisesRegex(VisualInputIssue,code) as failure:validate_decisions(values,cues,allowed)
   self.assertNotIn('private',str(failure.exception))
  with self.assertRaisesRegex(VisualInputIssue,'planner_validation_evidence'):self.planner.preflight([{'text':'I?'}],self.index)
 def test_checkpoint_interruption_resume_exact_batch_no_replay(self):
  now=[100.];meta=Meta();ledger=JobLedger(meta,meta.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:now[0]);blob=json.dumps(self.rows).encode();row=queue.enqueue(296,VER,blob);self.assertTrue(queue.reserve_planner(row));objects=Objects();check=PlannerCheckpoint(queue,objects,objects,meta.key,row)
  calls=[]
  def interrupted(cues,allowed,previous):
   calls.append(cues[0]['id'])
   if len(calls)==2:raise VisualInputIssue('planner_provider_503')
   return candidate(cues)
  with patch.object(self.planner,'request',side_effect=interrupted):
   with self.assertRaisesRegex(VisualInputIssue,'planner_provider_503'):self.planner.plan(self.rows,self.index,checkpoint=check)
  live=ledger.read()[0]['art_jobs']['296:'+VER];from hosted_catalog import decode
  first=live['planner_batches'][PLANNER_PROTOCOL_REVISION+':0'];payload=decode('visual-planner-batch-v1',objects.values[first['id']],meta.key)['payload'];self.assertNotIn('synthetic original fixture',json.dumps(payload));self.assertNotIn('evidence',payload['decisions'][0]);self.assertEqual(live['planner_batches'][PLANNER_PROTOCOL_REVISION+':0']['status'],'complete');self.assertEqual(live['planner_batches'][PLANNER_PROTOCOL_REVISION+':1']['status'],'reserved');queue.wait_for_inputs(row,code='planner_provider_503');now[0]+=PLANNER_REARM_COOLDOWN+1
  self.assertEqual(queue.rearm_planner(296,VER,provider_ready=True)['state'],'rearmed');self.assertTrue(queue.reserve_planner(row));restarted=PlannerCheckpoint(queue,objects,objects,meta.key,row)
  with patch.object(self.planner,'request',side_effect=lambda cues,allowed,previous:candidate(cues)) as req:beats=self.planner.plan(self.rows,self.index,checkpoint=restarted);req.assert_called_once();self.assertEqual(req.call_args.args[0][0]['id'],'cue-0021')
  self.assertEqual(len(beats),21);self.assertNotIn('evidence',beats[0]);self.assertEqual(ledger.read()[0]['art_jobs']['296:'+VER]['planner_attempt_count'],2)
  queue.wait_for_inputs(row,code='planner_validation_shape');now[0]+=PLANNER_REARM_COOLDOWN+1;self.assertEqual(queue.rearm_planner(296,VER,provider_ready=True)['reason'],'not_rearmable')
 def test_corrupt_checkpoint_fails_closed_without_provider_request(self):
  now=[100.];meta=Meta();ledger=JobLedger(meta,meta.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:now[0]);row=queue.enqueue(296,VER,json.dumps(self.rows[:1]).encode());queue.reserve_planner(row);objects=Objects();check=PlannerCheckpoint(queue,objects,objects,meta.key,row)
  with patch.object(self.planner,'request',side_effect=lambda cues,allowed,previous:candidate(cues)):self.planner.plan(self.rows[:1],self.index,checkpoint=check)
  receipt=ledger.read()[0]['art_jobs']['296:'+VER]['planner_batches'][PLANNER_PROTOCOL_REVISION+':0'];objects.values[receipt['id']]=b'corrupt'
  with patch.object(self.planner,'request') as req:
   with self.assertRaisesRegex(VisualInputIssue,'planner_checkpoint_invalid'):self.planner.plan(self.rows[:1],self.index,checkpoint=check)
   req.assert_not_called()
 def test_micro_cues_carry_exact_grounded_state_across_batch_boundaries(self):
  rows=[dict(r) for r in self.rows];rows[0]['text']='?';rows[19]['text']='I?';rows[20]['text']='!';calls=[]
  def request(cues,allowed,previous):calls.append([c['id'] for c in cues]);return candidate(cues)
  with patch.object(self.planner,'request',side_effect=request):beats=self.planner.plan(rows,self.index)
  self.assertEqual(len(beats),21);self.assertEqual(len(calls),1);self.assertNotIn('cue-0001',calls[0]);self.assertNotIn('cue-0020',calls[0]);self.assertEqual({k:v for k,v in beats[0].items() if k!='cue'},{k:v for k,v in beats[1].items() if k!='cue'});self.assertEqual({k:v for k,v in beats[19].items() if k!='cue'},{k:v for k,v in beats[20].items() if k!='cue'})
  cues,allowed=self.planner.preflight([{'text':'synthetic original fixture'},{'text':'!'}],self.index);normal=candidate(cues[:1])[0];micro={**normal,'cue':'cue-0002','evidence':'!','location':'fabricated change'}
  with self.assertRaisesRegex(VisualInputIssue,'planner_validation_semantic'):validate_decisions([normal,micro],cues,allowed)
  with self.assertRaisesRegex(VisualInputIssue,'planner_validation_evidence'):validate_decisions([normal,{**normal,'cue':'cue-0002','evidence':'?'}],cues,allowed)
 def test_owner_revision_gate_preserves_legacy_and_has_no_fourth_attempt(self):
  now=[5000.];meta=Meta();ledger=JobLedger(meta,meta.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:now[0],window=lambda:{296});row=queue.enqueue(296,VER,json.dumps(self.rows).encode());key='296:'+VER
  ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempted=True,planner_attempt_count=2,phase='waiting_approved_visual_inputs',visual_input_error='planner_attempt_failed',planner_attempt_finished_at=10) is None,None))
  self.assertFalse(queue.reserve_planner(row));self.assertEqual(queue.rearm_planner_revision(296,VER,provider_ready=True,plan_absent_verified=False,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'revision_not_confirmed')
  self.assertEqual(queue.rearm_planner_revision(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['state'],'revision_rearmed');self.assertEqual(ledger.read()[0]['art_jobs'][key]['planner_attempt_count'],2);self.assertTrue(queue.reserve_planner(row));live=ledger.read()[0]['art_jobs'][key];self.assertEqual((live['planner_attempt_count'],live['planner_revision_attempt_count']),(3,1));self.assertEqual(live['planner_revision_history']['legacy_attempt_count'],2);self.assertEqual(live['planner_revision_history']['legacy_failure'],'planner_attempt_failed');self.assertFalse(queue.reserve_planner(row));queue.wait_for_inputs(row,code='planner_validation_shape');now[0]+=PLANNER_REARM_COOLDOWN+1;self.assertEqual(queue.rearm_planner_revision(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'not_rearmable')
 def test_same_protocol_exhaustion_not_rearmable(self):
  meta=Meta();ledger=JobLedger(meta,meta.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:5000.);row=queue.enqueue(296,VER,json.dumps(self.rows).encode());ledger.mutate(lambda d:(d['art_jobs']['296:'+VER].update(planner_attempted=True,planner_attempt_count=2,planner_protocol_revision=PLANNER_PROTOCOL_REVISION,phase='waiting_approved_visual_inputs',visual_input_error='planner_validation_shape',planner_attempt_finished_at=10) is None,None));self.assertEqual(queue.rearm_planner_revision(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'not_rearmable')
 def test_revision_requires_exact_current_focus_and_absent_plan(self):
  from hosted_visual_worker import ApprovedInputs
  from hosted_catalog import encode
  metadata=Mock();key=b'x'*32;inp=ApprovedInputs(metadata,None,key,'index-id',None,None,planner=Mock())
  def set_index(plans):metadata.read.return_value=(encode('visual-inputs-v1',{'schema':1,'refs':{'char_a':{'approved':True,'original':True}},'plans':plans},key),'tag')
  set_index({});self.assertTrue(inp.revision_plan_absent(296,VER));set_index({'296:'+VER:'plan-id'});self.assertFalse(inp.revision_plan_absent(296,VER));set_index({'296:'+'b'*32:'other-plan'});self.assertTrue(inp.revision_plan_absent(296,VER))
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();queue=ArtQueue(ledger,store,clock=lambda:5000.,window=lambda:{296});row=queue.enqueue(297,VER,json.dumps(self.rows).encode());ledger.mutate(lambda d:(d['art_jobs']['297:'+VER].update(planner_attempted=True,planner_attempt_count=2,phase='waiting_approved_visual_inputs',visual_input_error='planner_attempt_failed',planner_attempt_finished_at=10) is None,None));self.assertEqual(queue.rearm_planner_revision(297,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'not_rearmable');self.assertEqual(queue.rearm_planner_revision(297,'b'*32,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'audio_version_changed')
 def test_one_503_continuation_after_global_and_local_cooldown_reuses_checkpoint(self):
  now=[5000.];meta=Meta();ledger=JobLedger(meta,meta.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:now[0],window=lambda:{296});row=queue.enqueue(296,VER,json.dumps(self.rows).encode());key='296:'+VER
  ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempted=True,planner_attempt_count=3,planner_protocol_revision=PLANNER_PROTOCOL_REVISION,planner_revision_attempt_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},phase='planning_visual_evidence',visual_input_error='planner_attempt_reserved') is None,None))
  objects=Objects();checkpoint=PlannerCheckpoint(queue,objects,objects,meta.key,row);calls=[]
  def interrupted(cues,allowed,previous):
   calls.append(cues[0]['id'])
   if len(calls)==2:raise VisualInputIssue('planner_provider_503')
   return candidate(cues)
  with patch.object(self.planner,'request',side_effect=interrupted):
   with self.assertRaisesRegex(VisualInputIssue,'planner_provider_503'):self.planner.plan(self.rows,self.index,checkpoint=checkpoint)
  queue.wait_for_inputs(row,code='planner_provider_503');self.assertEqual(ledger.read()[0]['art_jobs'][key]['planner_attempt_finished_at'],5000)
  args=dict(provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)
  self.assertEqual(queue.rearm_planner_503_continuation(296,VER,**args)['reason'],'cooldown');self.assertFalse(queue.reserve_planner(row))
  now[0]+=PLANNER_REARM_COOLDOWN+1;ledger.mutate(lambda d:(d.update(visual_planner_next_allowed=now[0]+60) is None,None));self.assertEqual(queue.rearm_planner_503_continuation(296,VER,**args)['reason'],'cooldown');now[0]+=61
  self.assertEqual(queue.rearm_planner_503_continuation(296,VER,**args)['state'],'continuation_rearmed');self.assertEqual(ledger.read()[0]['art_jobs'][key]['planner_attempt_count'],3);self.assertEqual(queue.rearm_planner_503_continuation(296,VER,**args)['reason'],'not_rearmable');self.assertTrue(queue.reserve_planner(row));live=ledger.read()[0]['art_jobs'][key];self.assertEqual((live['planner_attempt_count'],live['planner_revision_attempt_count'],live['planner_503_continuation_count']),(4,1,1));self.assertEqual(live['planner_revision_history']['legacy_attempt_count'],2);self.assertEqual(live['planner_503_continuation_history']['previous_failure'],'planner_provider_503')
  with patch.object(self.planner,'request',side_effect=lambda cues,allowed,previous:candidate(cues)) as request:
   self.assertEqual(len(self.planner.plan(self.rows,self.index,checkpoint=PlannerCheckpoint(queue,objects,objects,meta.key,row))),21);request.assert_called_once();self.assertEqual(request.call_args.args[0][0]['id'],'cue-0021')
  queue.wait_for_inputs(row,code='planner_provider_503');now[0]+=PLANNER_REARM_COOLDOWN+1;self.assertEqual(queue.rearm_planner_503_continuation(296,VER,**args)['reason'],'not_rearmable');self.assertFalse(queue.reserve_planner(row))
 def test_continuation_rejects_429_denial_ambiguous_validation_and_wrong_revision(self):
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');queue=ArtQueue(ledger,Store(),clock=lambda:5000.,window=lambda:{296});row=queue.enqueue(296,VER,json.dumps(self.rows).encode());key='296:'+VER
  for code in ('planner_provider_429','planner_provider_denied','planner_transport_failure','planner_attempt_failed','planner_validation_shape','planner_attempt_reserved'):
   ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempted=True,planner_attempt_count=3,planner_protocol_revision=PLANNER_PROTOCOL_REVISION,planner_revision_attempt_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},phase='waiting_approved_visual_inputs',visual_input_error=code,planner_attempt_finished_at=10) is None,None));self.assertEqual(queue.rearm_planner_503_continuation(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION)['reason'],'not_rearmable')
  self.assertEqual(queue.rearm_planner_503_continuation(296,VER,provider_ready=True,plan_absent_verified=True,protocol='wrong')['reason'],'continuation_not_confirmed')
