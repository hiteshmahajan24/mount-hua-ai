import json, unittest
from unittest.mock import patch
from hosted_art_queue import ArtQueue
from hosted_render_jobs import RenderBroker, JobLedger
from hosted_visual_worker import VisualWorker, CandidateStore
from test_hosted_art_queue import Meta,Store,Sources
from test_visual_worker import Input, Session,Backend
class ChapterFirstVisualIntegrationTest(unittest.TestCase):
 def setUp(self):
  m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.store=Store();self.q=ArtQueue(self.ledger,self.store);self.broker=RenderBroker(None,self.store,Sources(),self.ledger);self.broker.wake=lambda:None;self.addCleanup(self.broker.pool.shutdown)
  self.blob=json.dumps([{'start':i,'end':i+.8} for i in range(2)]).encode();self.storage=CandidateStore(Backend(),m.key)
 def worker(self):return VisualWorker(self.q,Input(),self.storage,Session,{})
 def test_pending_earlier_art_processed_before_later_audio(self):
  self.q.enqueue(296,'a'*32,self.blob);self.broker.queue(299)
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   self.assertTrue(self.worker().run_one())
  self.assertEqual(self.q.status(296,'a'*32)['state'],'review_required');self.assertEqual(self.broker._claim()['chapter'],299)
 def test_art_only_broker_drain(self):
  self.q.enqueue(296,'a'*32,self.blob);self.broker.visual_worker=self.worker()
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   self.broker._drain()
  self.assertEqual(self.q.status(296,'a'*32)['state'],'review_required')
 def test_existing_approved_art_never_allocates(self):
  self.q.enqueue(295,'a'*32,self.blob,explicit=True);self.q.approved_art=lambda:{'295':{'version':'a'*32}}
  self.assertIsNone(self.q.enqueue(295,'a'*32,self.blob,explicit=True));self.assertFalse(self.worker().run_one());self.assertEqual(self.q.status(295,'a'*32,explicit=True)['state'],'complete')
 def test_unplanned_earlier_art_does_not_block_later_audio(self):
  self.q.enqueue(296,'a'*32,self.blob);self.broker.queue(299);self.assertEqual(self.broker._claim()['chapter'],299)
