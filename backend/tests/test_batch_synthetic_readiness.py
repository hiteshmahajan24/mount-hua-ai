import io,json,threading,unittest,urllib.error
from unittest.mock import patch,Mock
from hosted_batch_recovery import reserve_readiness_probe,finish_readiness_probe,public_status,record_gemini_success
from hosted_visual_planner import AutomaticVisualPlanner,ENDPOINT
from hosted_visual_diagnostics import VisualInputIssue
from test_owner_batch_recovery import BatchRecoveryTests,VER

class SyntheticReadinessTests(BatchRecoveryTests):
 def setup503(self):
  self.policy();self.legacy(296,'planner_provider_503',4);self.legacy(297);self.legacy(298)
  self.ledger.mutate(lambda d:(d['art_jobs']['296:'+VER].update(planner_attempt_finished_at=4000) is None and d.update(visual_planner_next_allowed=5800) is None,None));self.b.visual_worker.inputs.planner.readiness_probe.return_value=True
 def test_one_synthetic_success_then_one_eligible_action_wait_real_success(self):
  self.setup503();self.assertFalse(self.apply());self.b.visual_worker.inputs.planner.readiness_probe.assert_not_called();self.now[0]=5801
  self.assertTrue(self.apply());self.b.visual_worker.inputs.planner.readiness_probe.assert_called_once();doc=self.ledger.read()[0];p=doc['batch_recovery_policy'];self.assertEqual(p['readiness_probe']['status'],'passed');self.assertTrue(p['readiness_probe']['work_action_used']);self.assertEqual(set(p['actions']),{'art:297'});self.assertEqual(doc['art_jobs']['296:'+VER]['planner_attempt_count'],4);self.assertEqual(doc['gemini_verified_success']['kind'],'synthetic_readiness')
  row=doc['art_jobs']['297:'+VER];self.q.reserve_planner(row);self.q.wait_for_inputs(row,code='planner_validation_shape');self.assertFalse(self.apply());self.b.visual_worker.inputs.planner.readiness_probe.assert_called_once();self.assertEqual(public_status(self.ledger.read()[0],295,self.now[0])['reason'],'synthetic_action_used_waiting_validated_work')
  self.now[0]+=1;self.ledger.mutate(lambda d:(record_gemini_success(d,self.now[0]) is None,None));self.assertTrue(self.apply());self.assertEqual(set(self.ledger.read()[0]['batch_recovery_policy']['actions']),{'art:297','art:298'})
 def test_probe_failure_never_repeats_or_rearms(self):
  self.setup503();self.now[0]=5801;self.b.visual_worker.inputs.planner.readiness_probe.side_effect=VisualInputIssue('planner_provider_503');self.assertFalse(self.apply());doc=self.ledger.read()[0];self.assertEqual(doc['batch_recovery_policy']['readiness_probe']['status'],'failed');self.assertEqual(doc['batch_recovery_policy']['actions'],{});self.now[0]+=3600;self.assertFalse(self.apply());self.b.visual_worker.inputs.planner.readiness_probe.assert_called_once()
 def test_latest_429_denied_or_ambiguous_denies_probe(self):
  self.setup503();self.now[0]=9000
  for code in ('planner_provider_429','planner_provider_denied','planner_transport_failure','planner_attempt_failed'):
   self.ledger.mutate(lambda d:(d['art_jobs']['296:'+VER].update(visual_input_error=code,planner_attempt_finished_at=4000) is None,None));self.assertFalse(self.apply())
  self.b.visual_worker.inputs.planner.readiness_probe.assert_not_called()
 def test_durable_probe_reservation_once_even_after_crash(self):
  self.setup503();self.now[0]=5801;barrier=threading.Barrier(2);results=[]
  def worker():barrier.wait();results.append(reserve_readiness_probe(self.ledger,policy_id=self.id,center=295,candidate=('art',297,VER),clock=lambda:self.now[0],center_check=lambda:295))
  ts=[threading.Thread(target=worker) for _ in range(2)];[t.start() for t in ts];[t.join() for t in ts];self.assertEqual(sum(results),1);self.assertFalse(self.apply());self.b.visual_worker.inputs.planner.readiness_probe.assert_not_called();self.assertEqual(self.ledger.read()[0]['batch_recovery_policy']['readiness_probe']['status'],'reserved')

class ProbeRequestTests(unittest.TestCase):
 def setUp(self):self.planner=AutomaticVisualPlanner('x'*30,free_confirmed=True,text_consent=True)
 def test_exact_nonprivate_structured_request(self):
  payload={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"status":"ok","check":314159}'}]}}]}
  with patch('hosted_visual_planner.urllib.request.build_opener') as op:
   op.return_value.open.return_value.__enter__.return_value.read.return_value=json.dumps(payload).encode();self.assertTrue(self.planner.readiness_probe());op.return_value.open.assert_called_once();req=op.return_value.open.call_args.args[0];self.assertEqual(req.full_url,ENDPOINT);body=json.loads(req.data);self.assertEqual(set(body),{'contents','generationConfig'});self.assertEqual(set(body['generationConfig']['responseSchema']['required']),{'status','check'});self.assertNotIn('cue',json.dumps(body));self.assertNotIn('chapter',json.dumps(body));self.assertNotIn('reference',json.dumps(body))
 def test_malformed_and_http_failure_not_retried(self):
  for code in (503,429,403):
   with patch('hosted_visual_planner.urllib.request.build_opener') as op:
    op.return_value.open.side_effect=urllib.error.HTTPError('https://example.invalid',code,'private-body',{},io.BytesIO(b'private raw content'))
    with self.assertRaises(VisualInputIssue) as err:self.planner.readiness_probe()
    self.assertNotIn('private',str(err.exception));op.return_value.open.assert_called_once()
  with patch('hosted_visual_planner.urllib.request.build_opener') as op:
   op.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
   with self.assertRaisesRegex(VisualInputIssue,'planner_response_invalid'):self.planner.readiness_probe()
   op.return_value.open.assert_called_once()
class ProbeGateTests(unittest.TestCase):
 def test_unresolved_probe_blocks_other_provider_reservations(self):
  from hosted_render_jobs import JobLedger
  from hosted_art_queue import ArtQueue
  from hosted_speaker_auto import DurableSpeakerReviewer
  from test_hosted_art_queue import Meta,Store
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');clock=lambda:5000.;queue=ArtQueue(ledger,Store(),clock=clock);row=queue.enqueue(296,VER,json.dumps([{'start':0,'end':1,'text':'synthetic'}]).encode());ledger.mutate(lambda d:(d.update(batch_recovery_policy={'expires_at':6000,'readiness_probe':{'status':'reserved'}}) is None,None));self.assertTrue(queue.planner_cooldown());self.assertFalse(queue.reserve_planner(row));reviewer=DurableSpeakerReviewer(ledger,Mock(),clock=clock);self.assertEqual(reviewer.reserve('a'*64,299)['status'],'cooldown')
