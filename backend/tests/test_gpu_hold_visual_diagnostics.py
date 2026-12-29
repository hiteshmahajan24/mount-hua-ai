import io,json,time,unittest,urllib.error
from unittest.mock import patch,Mock
from hosted_render_jobs import RenderBroker,JobLedger
from hosted_gpu_hold import gpu_hold,allocation_details,allocation_retry_hold
from hosted_art_queue import ArtQueue
from hosted_visual_diagnostics import VisualInputIssue
from hosted_visual_worker import ApprovedInputs,VisualWorker
from hosted_visual_planner import AutomaticVisualPlanner
from hosted_catalog import encode
from services.private_archive import ArchiveMissing
from test_hosted_render_jobs import Meta,Store,Sources
from test_hosted_art_queue import Store as ArtStore,Meta as ArtMeta
from test_visual_worker import Input,Session,Backend

class GPUHoldTests(unittest.TestCase):
 def setUp(self):
  self.ledger=JobLedger(Meta(b'x'*32),b'x'*32,'jobs-id');self.broker=RenderBroker(None,Store(),Sources(),self.ledger);self.broker.wake=lambda:None;self.addCleanup(self.broker.pool.shutdown)
 def test_legacy_refusal_blocks_all_chapters_and_does_not_auto_retry(self):
  first=self.broker.queue(283);self.ledger.mutate(lambda d:(d['jobs']['283'].update(state='failed',failure_code='colab_allocate_failed_precondition',updated=10) is None,None));second=self.broker.queue(295)
  self.assertEqual(self.broker.auto_retry_eligible_failures(now=10**10),[])
  hold=gpu_hold(self.ledger.read()[0]);self.assertEqual(hold['provider_status'],'FAILED_PRECONDITION')
  with patch('hosted_render_jobs.eligible_t4') as check,patch('hosted_render_jobs.call') as call:
   self.broker._drain();check.assert_not_called();call.assert_not_called()
  self.assertIsNone(self.broker._claim());self.assertEqual(self.broker.status(295)['state'],'queued')
  self.assertEqual(self.broker.queue(283,retry=True)['retry_blocked'],'account_gpu_hold')
  self.assertEqual(self.broker.queue(285)['state'],'archived_verified')
 def test_explicit_resume_requires_true_free_idle_and_keeps_failed_job(self):
  row=self.broker.queue(283);self.broker._mark(283,row['job'],'Allocating free T4 GPU',0,2,'failed',error='colab_allocate_resource_exhausted',provider={'provider_status':'RESOURCE_EXHAUSTED','provider_reason':'QUOTA_EXCEEDED_USAGE_TIME'})
  self.broker.queue(295)
  with patch('hosted_render_jobs.eligible_t4',return_value=True),patch('hosted_render_jobs.call',return_value={}):self.assertEqual(self.broker.resume_gpu()['state'],'held')
  with patch('hosted_render_jobs.eligible_t4',return_value=True),patch('hosted_render_jobs.call',return_value={'runtimes':[{'name':'other'}]}):self.assertEqual(self.broker.resume_gpu()['state'],'held')
  with patch('hosted_render_jobs.eligible_t4',return_value=True),patch('hosted_render_jobs.call',return_value={'runtimes':[]}):self.assertEqual(self.broker.resume_gpu()['state'],'resumed')
  self.assertIsNone(gpu_hold(self.ledger.read()[0]));self.assertEqual(self.broker.status(283)['state'],'failed');self.assertEqual(self.broker._claim()['chapter'],295)
 def test_reason_allowlist(self):
  self.assertEqual(allocation_details(RuntimeError('Colab allocation FAILED_PRECONDITION PRIVATE_REASON')),{'provider_status':'FAILED_PRECONDITION'})
  self.assertEqual(allocation_details(RuntimeError('Colab allocation FAILED_PRECONDITION QUOTA_EXCEEDED_USAGE_TIME'))['provider_reason'],'QUOTA_EXCEEDED_USAGE_TIME')
  for code in ('colab_allocate_failed_precondition','colab_allocate_unknown','colab_allocate_request_uncertain','runtime_cleanup_unconfirmed','colab_allocate_permission_denied'):self.assertTrue(allocation_retry_hold(code))
 def test_art_claim_blocked_without_provider_probe(self):
  meta=ArtMeta();ledger=JobLedger(meta,meta.key,'jobs-id');q=ArtQueue(ledger,ArtStore());row=q.enqueue(296,'a'*32,json.dumps([{'start':0,'end':1}]).encode(),semantic_beats=None)
  timings=[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0001'}];q.bind_semantic(row,timings)
  ledger.mutate(lambda d:(d.update(gpu_hold={'code':'runtime_cleanup_unconfirmed','at':10}) is None,None))
  with patch('hosted_colab_client.eligible_t4') as check: self.assertIsNone(q.claim_free_colab());check.assert_not_called()
  self.assertIsNone(q.claim(free_confirmed=True,idle_confirmed=True))

class DiagnosticsTests(unittest.TestCase):
 def setUp(self):
  meta=ArtMeta();self.q=ArtQueue(JobLedger(meta,meta.key,'jobs-id'),ArtStore());self.row=self.q.enqueue(296,'a'*32,json.dumps([{'start':0,'end':1}]).encode());self.metadata=Mock()
 def test_index_missing_invalid_and_unavailable(self):
  def inp(index):return ApprovedInputs(self.metadata,None,b'x'*32,index,None,None)
  with self.assertRaisesRegex(VisualInputIssue,'visual_index_missing'):inp('').prepare(self.row)
  with self.assertRaisesRegex(VisualInputIssue,'visual_index_invalid'):inp('bad!').prepare(self.row)
  self.metadata.read.side_effect=ArchiveMissing('secret synthetic ID')
  with self.assertRaisesRegex(VisualInputIssue,'visual_index_missing'):inp('okay').prepare(self.row)
  self.metadata.read.side_effect=RuntimeError('private payload')
  with self.assertRaisesRegex(VisualInputIssue,'visual_index_unavailable'):inp('okay').prepare(self.row)
  self.metadata.read.side_effect=None;self.metadata.read.return_value=(b'invalid','tag')
  with self.assertRaisesRegex(VisualInputIssue,'visual_index_invalid'):inp('okay').prepare(self.row)
 def test_planner_availability_and_reference_gate_without_call(self):
  self.metadata.read.return_value=(encode('visual-inputs-v1',{'schema':1,'plans':{},'refs':{}},b'x'*32),'tag')
  with self.assertRaisesRegex(VisualInputIssue,'planner_unavailable'):ApprovedInputs(self.metadata,None,b'x'*32,'okay',None,None).prepare(self.row)
  planner=Mock()
  with self.assertRaisesRegex(VisualInputIssue,'visual_references_unapproved'):ApprovedInputs(self.metadata,None,b'x'*32,'okay',None,None,planner,self.q).prepare(self.row)
  planner.plan.assert_not_called();self.assertNotIn('planner_attempted',self.q.status(296,'a'*32))
 def test_http_429_and_503_safe_no_response_body(self):
  planner=AutomaticVisualPlanner('x'*30,free_confirmed=True,text_consent=True)
  for status in (429,503):
   with patch('hosted_visual_planner.urllib.request.build_opener') as op:
    op.return_value.open.side_effect=urllib.error.HTTPError('https://example.invalid',status,'private text',{},io.BytesIO(b'private body'))
    with self.assertRaisesRegex(VisualInputIssue,f'planner_provider_{status}'):planner.request([],[],None)
    op.return_value.open.assert_called_once()
 def test_reserved_attempt_keeps_formal_failure_and_does_not_retry(self):
  self.assertTrue(self.q.reserve_planner(self.row));self.q.wait_for_inputs(self.row,code='planner_provider_503')
  self.assertFalse(self.q.reserve_planner(self.row));self.assertIsNone(self.q.wait_for_inputs(self.row,code='planner_attempt_already_used'))
  result=self.q.status(296,'a'*32);self.assertEqual(result['visual_input_error'],'planner_provider_503');self.assertTrue(result['planner_attempted'])
  with self.assertRaises(Exception):self.q.wait_for_inputs(self.row,code='private arbitrary text')
 def test_untrusted_exception_not_logged_or_saved(self):
  worker=VisualWorker(self.q,Mock(),Backend(),Session,{})
  worker.inputs.prepare.side_effect=RuntimeError('private story or secret')
  with self.assertLogs('uvicorn.error',level='INFO') as log:self.assertFalse(worker.run_one())
  self.assertNotIn('private story',str(log.output));self.assertEqual(self.q.status(296,'a'*32)['visual_input_error'],'visual_input_invalid')
 def test_visual_allocation_refusal_sets_global_hold(self):
  # Two synthetic cues are used by the fixture Input.
  meta=ArtMeta();q=ArtQueue(JobLedger(meta,meta.key,'jobs-id'),ArtStore());q.enqueue(296,'a'*32,json.dumps([{'start':i,'end':i+.8} for i in range(2)]).encode())
  class Refused(Session):
   def start(self,refs):raise RuntimeError('Colab allocation FAILED_PRECONDITION QUOTA_EXCEEDED_USAGE_TIME')
  with patch.object(q,'claim_free_colab',side_effect=lambda job,expected_revision=None:q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   self.assertTrue(VisualWorker(q,Input(),Backend(),Refused,{}).run_one())
  hold=gpu_hold(q.ledger.read()[0]);self.assertEqual(hold['provider_reason'],'QUOTA_EXCEEDED_USAGE_TIME');self.assertEqual(q.status(296,'a'*32)['state'],'failed')
 def test_visual_cleanup_unknown_retains_running_claim(self):
  meta=ArtMeta();q=ArtQueue(JobLedger(meta,meta.key,'jobs-id'),ArtStore());q.enqueue(296,'a'*32,json.dumps([{'start':i,'end':i+.8} for i in range(2)]).encode())
  class Uncertain(Session):
   def start(self,refs):raise RuntimeError('Colab allocation REQUEST_UNCERTAIN')
   def close(self):return False
  with patch.object(q,'claim_free_colab',side_effect=lambda job,expected_revision=None:q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   self.assertTrue(VisualWorker(q,Input(),Backend(),Uncertain,{}).run_one())
  hold=gpu_hold(q.ledger.read()[0]);self.assertEqual(hold['code'],'runtime_cleanup_unconfirmed');self.assertEqual(hold['provider_status'],'REQUEST_UNCERTAIN');self.assertEqual(q.status(296,'a'*32)['state'],'running')
