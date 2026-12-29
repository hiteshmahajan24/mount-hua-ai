import json,unittest,hashlib
from hosted_semantic_art import semantic_scenes,MAX_SCENES
from hosted_story_art import parse_final_cues,validate_manifest,ArtError
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from hosted_visual_worker import MAX_BATCH
from test_hosted_art_queue import Meta,Store
VER='a'*32
class SceneCoveragePolicyTests(unittest.TestCase):
 def fixture(self,count):
  rows=[];beats=[]
  for i in range(count*2):
   rows.append({'start':i,'end':i+.8,'text':'synthetic fixture'});beats.append({'cue':f'cue-{i+1:04d}','location':'synthetic hall','cast':[],'action':f'grounded action {i//2}','memory':'present','emotion':'calm','prompt':'original cinematic illustration of synthetic action','negative':'text','characters':[],'seed':i//2})
  blob=json.dumps(rows).encode();return blob,beats
 def test_50_and_100_exact_scene_changes_never_merge_to_fixed_count(self):
  for count in (50,100):
   blob,beats=self.fixture(count);cues=parse_final_cues(blob);scenes=semantic_scenes([c['id'] for c in cues],beats);self.assertEqual(len(scenes),count);self.assertEqual(scenes[0]['first_cue'],'cue-0001');self.assertEqual(scenes[-1]['last_cue'],f'cue-{count*2:04d}');m=Meta();q=ArtQueue(JobLedger(m,m.key,'jobs-id'),Store());row=q.enqueue(296,VER,blob);timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in scenes];bound=q.bind_semantic(row,timings);self.assertEqual(bound['total'],count)
   manifest={'schema':1,'chapter':296,'audio_version':VER,'art_revision':row['art_revision'],'final_cues_sha256':hashlib.sha256(blob).hexdigest(),'approved':True,'scenes':[{**x,'image':{'mime':'image/webp','sha256':hashlib.sha256(x['id'].encode()).hexdigest(),'bytes':1024,'width':1344,'height':768}} for x in timings]};checked=validate_manifest(manifest,296,VER,blob);self.assertEqual(len(checked['scenes']),count);self.assertEqual(MAX_BATCH,1);self.assertEqual((count+MAX_BATCH-1)//MAX_BATCH,count)  # One durable checkpoint per genuine scene.
 def test_above_resource_bound_fails_closed_no_truncation(self):
  blob,beats=self.fixture(MAX_SCENES+1);cues=parse_final_cues(blob)
  with self.assertRaisesRegex(ArtError,'resource bound'):semantic_scenes([c['id'] for c in cues],beats)
if __name__=='__main__':unittest.main()
