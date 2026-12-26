import unittest
from hosted_sources import encode_sources,decode_sources
from hosted_render_jobs import JobLedger,RenderBroker
from hosted_catalog import encode,decode
from services.private_archive import ArchiveError
class Meta:
 def __init__(self,key):self.key=key;self.doc=encode('jobs',{'schema':1,'jobs':{}},key);self.rev=1
 def read(self,id):return self.doc,str(self.rev)
 def replace(self,id,data,etag):
  if etag!=str(self.rev):raise ArchiveError("stale")
  self.doc=data;self.rev+=1
class Store:
 def catalog(self):return {'chapters':{'285':{'version':'a'*32}}}
class Sources:
 def status(self,ch):return 'analyzed_ready' if ch in (283,284,285,295) else 'source_unanalyzed'
class TestJobs(unittest.TestCase):
 def setUp(self):
  self.key=b'x'*32;self.meta=Meta(self.key);self.ledger=JobLedger(self.meta,self.key,'jobs_id')
  self.broker=RenderBroker(None,Store(),Sources(),self.ledger);self.broker.wake=lambda:None;self.addCleanup(self.broker.pool.shutdown)
 def test_no_duplicate_or_existing_generation(self):
  self.assertEqual(self.broker.queue(285)['state'],'archived_verified')
  self.assertEqual(self.broker.queue(296)['state'],'source_unanalyzed')
  first=self.broker.queue(295);again=self.broker.queue(295)
  self.assertEqual(first['job'],again['job'])
  taken=self.broker._claim();self.assertEqual(first['job'],taken['job']);self.assertIsNone(self.broker._claim())
  self.assertEqual(self.broker.queue(295,retry=True)['job'],first['job'])
 def test_idle_drain_does_not_contact_gpu(self):
  from unittest.mock import patch
  with patch('hosted_render_jobs.eligible_t4') as eligible, patch('hosted_render_jobs.call') as call:
   self.broker._drain()
   eligible.assert_not_called();call.assert_not_called()
 def test_source_archive_tampering_fails(self):
  doc={'schema':1,'raw':{'2':{'text':'synthetic test'}},'plans':{}}
  cipher=encode_sources(doc,self.key);self.assertNotIn(b'synthetic test',cipher);self.assertEqual(decode_sources(cipher,self.key),doc)
  with self.assertRaises(ArchiveError):decode_sources(cipher[:-1]+bytes([cipher[-1]^1]),self.key)
 def test_shadow_vs_enforce_on_real_source_archive(self):
  from hosted_sources import SourceArchive
  raw='“Wait.”'
  prior=[{'speaker':'Alice','text':'Wait.','spoken_text':'Wait.','voice':'am_fenrir','emotion':'neutral','speed':1.0}]
  doc={'schema':1,'raw':{'295':{'text':raw}},'plans':{'295':prior}}
  source=SourceArchive(None,self.key,'source_id',mode='enforce');source.cached=doc
  self.broker.source=source
  blocked=self.broker.queue(295)
  self.assertEqual(blocked['state'],'source_attribution_review')
  self.assertEqual(blocked['unresolved'],1)
  self.assertIsNone(self.broker._claim())
  source.mode='shadow'
  row=self.broker.queue(295)
  self.assertEqual(row['state'],'queued')
  self.assertTrue(self.broker.status(295)['attribution_audit']['legacy_fallback'])
  self.assertEqual(source.render_plan(295),prior)
 def test_failure_retains_stage_and_verified_progress_without_retry(self):
  from unittest.mock import patch
  from tempfile import TemporaryDirectory
  from pathlib import Path
  from types import SimpleNamespace
  from hosted_render_jobs import failure_code
  self.assertEqual(failure_code(RuntimeError('Colab allocation RESOURCE_EXHAUSTED PRIVATE_REASON')),'colab_allocate_resource_exhausted')
  self.assertEqual(failure_code(RuntimeError('secret-like raw text https://example.invalid')),'unexpected_render_failure')
  self.broker.source.render_plan=lambda ch:[{'text':'synthetic'}]*8
  self.broker.queue(295)
  with TemporaryDirectory() as folder:
   self.broker.archive=SimpleNamespace(root=Path(folder))
   def render(ch,plan,jid,temp,mark):
    mark('Rendering verified GPU batch 2/2 (4 assets)',4,8);raise RuntimeError('AudioStudio GPU batch 2 failed')
   with patch('hosted_render_jobs.eligible_t4',return_value=True),patch('hosted_render_jobs.call',return_value={'runtimes':[]}),patch('hosted_render_jobs.render',side_effect=render) as invoke:
    self.broker._drain();invoke.assert_called_once()
  result=self.broker.status(295)
  self.assertEqual(result['phase'],'Rendering verified GPU batch 2/2 (4 assets)');self.assertEqual(result['done'],4);self.assertEqual(result['total'],8);self.assertEqual(result['state'],'failed');self.assertEqual(result['failure_code'],'gpu_batch_failed')
 def test_bounded_status_retry_only(self):
  from unittest.mock import patch
  row=self.broker.queue(295);real=self.ledger.mutate;calls=[]
  def transient(fn):
   calls.append(1)
   if len(calls)==1:raise ArchiveError('Private Drive connection unavailable')
   return real(fn)
  with patch.object(self.ledger,'mutate',side_effect=transient),patch('hosted_render_jobs.time.sleep'):
   self.broker._mark(295,row['job'],'source_plan_verified',0,8)
  self.assertEqual(len(calls),2);self.assertEqual(self.broker.status(295)['total'],8)
 def test_usage_quota_hold_is_durable_and_blocks_new_gpu_requests(self):
  from unittest.mock import patch
  from hosted_colab_usage_hold import CODE,REASON,usage_hold,record_verified_usage_hold,reset_verified_usage_hold
  from hosted_render_jobs import failure_code
  self.assertEqual(failure_code(RuntimeError('Colab allocation FAILED_PRECONDITION QUOTA_EXCEEDED_USAGE_TIME')),CODE)
  row=self.broker.queue(295);self.broker._claim();self.broker._mark(295,row['job'],'Allocating free T4 GPU',0,152,'failed',error=CODE)
  hold=usage_hold(self.ledger.read()[0]);self.assertEqual(hold['reason'],REASON);self.assertEqual(self.broker.status(295)['state'],'provider_usage_hold');self.broker.queue(283)
  with patch('hosted_render_jobs.eligible_t4') as eligible,patch('hosted_render_jobs.call') as call:
   self.broker._drain();eligible.assert_not_called();call.assert_not_called()
  self.assertIsNone(self.broker._claim());self.assertEqual(record_verified_usage_hold(self.ledger,REASON),hold)
  with self.assertRaises(ArchiveError):reset_verified_usage_hold(self.ledger,owner_authorized=True,provider_reset_verified=False,free_eligible=True,idle=True)
  self.assertTrue(reset_verified_usage_hold(self.ledger,owner_authorized=True,provider_reset_verified=True,free_eligible=True,idle=True));self.assertIsNotNone(self.broker._claim())
if __name__=='__main__':unittest.main()
