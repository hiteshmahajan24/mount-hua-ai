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
if __name__=='__main__':unittest.main()
