import json,unittest
from types import SimpleNamespace
from unittest.mock import Mock
from fastapi.testclient import TestClient
from hosted_catalog import encode
from hosted_queue_diagnostics import summarize
from hosted_reader import Config,create_app,hash_password,COOKIE
from services.private_archive import ArchiveMissing

class QueueDiagnostics(unittest.TestCase):
 def fixture(self):
  key=b'x'*32;meta=Mock();meta.read.return_value=(encode('visual-inputs-v1',{'schema':1,'refs':{'private-character-id':{'approved':True,'original':True,'revision':'a'*32,'id':'private-reference-id','sha256':'b'*64},'unapproved':{'approved':False}},'plans':{'296:'+'a'*32:'private-plan-id'}},key),'tag')
  ledger=Mock();ledger.read.return_value=({'schema':1,'jobs':{'299':{'chapter':299,'state':'queued','phase':'queued'}},'art_jobs':{'x':{'chapter':296,'version':'a'*32,'state':'queued','phase':'waiting_approved_visual_inputs','planner_attempted':True,'visual_input_error':'planner_attempt_already_used','candidate_batches':[{'id':'private-candidate-id'}]}},'speaker_attempts':{'private-hash':{'chapter':299,'status':'complete','receipt':{'content':'private source mock'}}}},'tag')
  inputs=SimpleNamespace(metadata=meta,index='private-index-id',key=key,planner=Mock(),model_valid=True)
  broker=SimpleNamespace(ledger=ledger,visual_worker=SimpleNamespace(inputs=inputs),reviewer=Mock(),wake=Mock(),source=Mock(),archive=Mock(),store=Mock())
  return broker,meta
 def test_presence_counts_and_no_raw_content_or_write(self):
  broker,meta=self.fixture();result=summarize(broker);raw=json.dumps(result)
  self.assertEqual(result['visual_registry']['approved_original_reference_records'],1)
  self.assertEqual(result['visual_registry']['well_formed_approved_reference_records'],1)
  self.assertTrue(result['art_jobs'][0]['indexed_plan_present']);self.assertTrue(result['art_jobs'][0]['planner_attempted'])
  self.assertEqual(result['speaker_attempt_counts'],{'complete':1});self.assertNotIn('private-',raw);self.assertNotIn('private source',raw)
  broker.wake.assert_not_called();broker.source.get.assert_not_called();broker.archive.lease.assert_not_called();broker.ledger.mutate.assert_not_called();meta.replace.assert_not_called();meta.read.assert_called_once_with('private-index-id')
  broker.visual_worker.inputs.planner.plan.assert_not_called()
 def test_missing_invalid_unavailable_index_do_not_infer_no_approval(self):
  broker,meta=self.fixture();meta.read.side_effect=ArchiveMissing('private synthetic ID')
  self.assertEqual(summarize(broker)['visual_registry']['state'],'index_missing')
  meta.read.side_effect=RuntimeError('private error')
  self.assertEqual(summarize(broker)['visual_registry']['state'],'index_unavailable')
  meta.read.side_effect=None;meta.read.return_value=(b'bad','tag')
  self.assertEqual(summarize(broker)['visual_registry']['state'],'index_invalid')
 def test_authenticated_endpoint_no_cache_and_no_wake(self):
  broker,_=self.fixture();config=Config('https://private-reader.example',hash_password('synthetic-pass',b'0'*16),b'y'*32)
  reader=SimpleNamespace(broker=broker);client=TestClient(create_app(config,reader),base_url=config.origin)
  path='/api/work-queue/diagnostics';self.assertEqual(client.get(path).status_code,401)
  token,_=config.issue('session',300);client.cookies.set(COOKIE,token)
  response=client.get(path);self.assertEqual(response.status_code,200);self.assertEqual(response.headers['cache-control'],'private, no-store');self.assertEqual(response.json()['audio_counts'],{'queued':1});broker.wake.assert_not_called();broker.ledger.mutate.assert_not_called()
