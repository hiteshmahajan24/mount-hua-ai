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
 def test_sliding_seven_chapter_lookahead_and_art_policy(self):
  import time
  self.broker.source.status=lambda ch:'analyzed_ready'
  art_calls=[]
  self.broker.reconcile_art=lambda ch,*,explicit=False:art_calls.append((ch,explicit))
  self.broker.window(290)
  deadline=time.time()+3
  while len(art_calls)<1 and time.time()<deadline:time.sleep(0.02)
  time.sleep(0.1)
  # Next 7 chapters (291..297) queued sequentially in order
  jobs=self.ledger.read()[0]['jobs']
  self.assertEqual(sorted(int(k) for k in jobs),[291,292,293,294,295,296,297])
  self.assertEqual(self.broker._claim()['chapter'],291)
  # Current chapter 290 art queued explicitly; background lookahead art only >= 294
  self.assertIn((290,True),art_calls)
  self.assertNotIn((291,False),art_calls)
  self.assertNotIn((293,False),art_calls)
  for ch in (294,295,296,297):self.assertIn((ch,False),art_calls)
  # Moving to 291 automatically queues the 8th chapter (298)
  self.broker.window(291)
  deadline=time.time()+3
  while '298' not in self.ledger.read()[0]['jobs'] and time.time()<deadline:time.sleep(0.02)
  self.assertIn('298',self.ledger.read()[0]['jobs'])
 def test_recover_stale_requires_idle_runtime(self):
  from unittest.mock import patch
  row=self.broker.queue(295)
  claimed=self.broker._claim()
  self.assertEqual(claimed['state'],'running')
  with patch('hosted_render_jobs.call',return_value={'runtimes':[{'id':'active'}]}):
   with self.assertRaises(RuntimeError):self.broker.recover_stale(295)
  self.assertEqual(self.broker.status(295)['state'],'running')
  with patch('hosted_render_jobs.call',return_value={'runtimes':[]}):
   rec=self.broker.recover_stale(295)
  self.assertEqual(rec['state'],'queued')
  self.assertEqual(rec['phase'],'recovered_after_idle_runtime')
  self.assertEqual(rec['job'],row['job'])
 def test_checkpoint_crash_auto_recovery_fences_old_claim_and_requires_idle(self):
  from unittest.mock import patch
  import time
  row=self.broker.queue(295);r=self.broker._claim();now=time.time()
  cp={'context':{'parts':['digest']},'receipts':{'0':{'state':'verified'}}}
  self.ledger.mutate(lambda d:(True,d['jobs']['295'].update(audio_checkpoints=cp,updated=now-901)))
  snapshot=self.ledger.read()[0]
  # A still-live owner process cannot claim its own stale row.
  with patch('hosted_render_jobs.call') as provider:
   self.assertFalse(self.broker.recover_checkpointed_stale_claim(snapshot,now=now));provider.assert_not_called()
  self.broker.worker_epoch='new-process'
  with patch('hosted_render_jobs.call',return_value={'runtimes':[{'name':'active'}]}):
   self.assertFalse(self.broker.recover_checkpointed_stale_claim(snapshot,now=now))
  with patch('hosted_render_jobs.call',return_value={'runtimes':[]}):
   self.assertTrue(self.broker.recover_checkpointed_stale_claim(snapshot,now=now))
  again=self.broker._claim();self.assertEqual(again['job'],row['job']);self.assertNotEqual(again['claim_id'],r['claim_id']);self.assertEqual(again['audio_checkpoints'],cp)
  with self.assertRaises(ArchiveError):self.broker._mark(295,row['job'],'old worker',4,8,claim=r['claim_id'])
  self.broker._mark(295,row['job'],'resumed worker',4,8,claim=again['claim_id'])
 def test_crash_recovery_never_clears_gpu_hold_or_retries_fresh_claim(self):
  from unittest.mock import patch
  from hosted_gpu_hold import safe_hold
  import time
  r=self.broker.queue(295);self.broker._claim();now=time.time()
  self.ledger.mutate(lambda d:(True,d['jobs']['295'].update(audio_checkpoints={'context':{},'receipts':{}},updated=now-60)))
  self.broker.worker_epoch='new-process'
  with patch('hosted_render_jobs.call') as provider:
   self.assertFalse(self.broker.recover_checkpointed_stale_claim(self.ledger.read()[0],now=now));provider.assert_not_called()
  def hold(d):
   d['jobs']['295']['updated']=now-901;d['gpu_hold']=safe_hold('runtime_cleanup_unconfirmed',now)
   return True,None
  self.ledger.mutate(hold)
  with patch('hosted_render_jobs.call') as provider:
   self.assertFalse(self.broker.recover_checkpointed_stale_claim(self.ledger.read()[0],now=now));provider.assert_not_called()
 def test_auto_retry_backoff_and_skips_review_gates(self):
  import time
  now=time.time()
  r1=self.broker.queue(295);self.broker._mark(295,r1['job'],'gpu_batch_failed',4,8,'failed',error='gpu_batch_failed')
  # Too soon -> no retry
  self.assertEqual(self.broker.auto_retry_eligible_failures(now=now+60),[])
  # After 15m cooldown -> auto-queued with auto_retries=1
  self.assertEqual(self.broker.auto_retry_eligible_failures(now=now+16*60),[295])
  st=self.broker.status(295)
  self.assertEqual(st['state'],'queued');self.assertEqual(st['phase'],'auto_retry_queued')
  # Review gate must NOT auto-retry even after cooldown
  r2=self.broker.queue(296) if False else self.ledger.mutate(lambda d:(True,d['jobs'].setdefault('296',{'chapter':296,'job':'j2','state':'failed','phase':'speaker_attribution_review_required','done':0,'total':0,'updated':now-99999})))
  self.assertEqual(self.broker.auto_retry_eligible_failures(now=now+99999),[])
 def test_render_drain_does_not_call_public_origin(self):
  from unittest.mock import patch
  from tempfile import TemporaryDirectory
  from pathlib import Path
  from types import SimpleNamespace
  self.broker.source.render_plan=lambda ch:[{'text':'synthetic'}]*2
  self.broker.queue(295)
  with TemporaryDirectory() as folder:
   self.broker.archive=SimpleNamespace(root=Path(folder))
   with patch.dict('os.environ',{'MOUNT_HUA_HOSTED_ORIGIN':'https://example.invalid','MOUNT_HUA_KEEPALIVE_INTERVAL_SECONDS':'60'}),patch('hosted_render_jobs.httpx.Client') as network,patch('hosted_render_jobs.eligible_t4',return_value=True),patch('hosted_render_jobs.call',return_value={'runtimes':[]}),patch('hosted_render_jobs.render',side_effect=RuntimeError('AudioStudio GPU batch 1 failed')) as invoke:
    self.broker._drain();invoke.assert_called_once();network.assert_not_called()
  self.assertEqual(self.broker.status(295)['failure_code'],'gpu_batch_failed')
if __name__=='__main__':unittest.main()
