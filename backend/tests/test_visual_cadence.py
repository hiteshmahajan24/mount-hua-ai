import unittest,json
from hosted_art_queue import choose_scene_count,ArtQueue
from hosted_story_art import parse_final_cues,ArtError
from test_hosted_art_queue import Meta,Store
from hosted_render_jobs import JobLedger
class VisualCadenceTests(unittest.TestCase):
 def test_cadence_requires_measured_opt_in_and_respects_final_cues(self):
  cues=parse_final_cues(json.dumps([{'start':i*5,'end':i*5+4} for i in range(180)]).encode())
  self.assertEqual(choose_scene_count(cues,96,9,False),11)
  self.assertEqual(choose_scene_count(cues,11,9,True),100)
  self.assertEqual(choose_scene_count(cues,11,5,True),120)
  self.assertEqual(choose_scene_count(cues[:5],11,9,True),3)
  self.assertEqual(choose_scene_count(cues[:5],60,None,True),5)
  with self.assertRaises(ArtError):choose_scene_count(cues,121,9,True)
 def test_existing_queued_edition_immutable_on_new_config(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Store();blob=json.dumps([{'start':i,'end':i+.8} for i in range(100)]).encode()
  a=ArtQueue(l,s).enqueue(296,'a'*32,blob)
  b=ArtQueue(l,s,scene_count=60,benchmark_confirmed=True).enqueue(296,'a'*32,blob)
  self.assertEqual(a,b);self.assertEqual(b['total'],0)
if __name__=='__main__':unittest.main()
