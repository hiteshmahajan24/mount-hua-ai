import unittest,json
from hosted_art_queue import ArtQueue
from hosted_story_art import ArtError
from test_hosted_art_queue import Meta,Store
from hosted_render_jobs import JobLedger
class VisualCadenceTests(unittest.TestCase):
 def test_pending_revision_immutable_and_no_fixed_cadence(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Store();blob=json.dumps([{'start':i,'end':i+.8} for i in range(180)]).encode()
  a=ArtQueue(l,s).enqueue(296,'a'*32,blob);b=ArtQueue(l,s).enqueue(296,'a'*32,blob)
  self.assertEqual(a,b);self.assertEqual(b['total'],0);self.assertEqual(b['cue_count'],180)
  self.assertIsNone(ArtQueue(l,s).claim(free_confirmed=True,idle_confirmed=True))
 def test_semantic_bound_coverage_and_max(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Store();blob=json.dumps([{'start':i,'end':i+.8} for i in range(150)]).encode();q=ArtQueue(l,s);r=q.enqueue(296,'a'*32,blob)
  with self.assertRaises(ArtError):q.bind_semantic(r,[{'id':f'scene-{i:03d}','first_cue':f'cue-{i:04d}','last_cue':f'cue-{i:04d}'} for i in range(1,151)])
  with self.assertRaises(ArtError):q.bind_semantic(r,[{'id':'scene-001','first_cue':'cue-0002','last_cue':'cue-0150'}])
  self.assertEqual(q.bind_semantic(r,[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0150'}])['total'],1)
if __name__=='__main__':unittest.main()
