import json,unittest
from hosted_art_queue import ArtQueue,active_art
from hosted_render_jobs import JobLedger,RenderBroker
from hosted_catalog import encode
from hosted_story_art import ArtError
from services.private_archive import ArchiveError
class Meta:
 def __init__(self):self.key=b'x'*32;self.doc=encode('jobs',{'schema':1,'jobs':{}},self.key);self.rev=1
 def read(self,id):return self.doc,str(self.rev)
 def replace(self,id,data,etag):
  if etag!=str(self.rev):raise ArchiveError('stale')
  self.doc=data;self.rev+=1
class Store:
 def __init__(self):self.rows={str(ch):{'version':'a'*32,'archive':{'state':'verified'}} for ch in (290,293,294,295,296,297,298)}
 def catalog(self):return {'chapters':self.rows}
class Sources:
 def status(self,ch):return 'analyzed_ready'
def sample_beats(n):
 # 2 distinct scenes across n cues: first half same scene, second half new scene.
 split=max(1,n//2)
 out=[]
 for i in range(1,n+1):
  loc='courtyard' if i<=split else 'hall'
  act='standing' if i<=split else 'speaking'
  out.append({'cue':f'cue-{i:04d}','location':loc,'cast':['char_a'],'action':act,'memory':'present','emotion':'calm','prompt':'original cinematic illustration scene','negative':'text','characters':[{'id':'char_a','region':[0.1,0.1,0.5,0.9]}],'seed':i})
 return out
class TestArtQueue(unittest.TestCase):
 def setUp(self):
  m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.store=Store();self.q=ArtQueue(self.ledger,self.store);self.blob=json.dumps([{'start':i,'end':i+.8,'text':'synthetic'} for i in range(20)]).encode()
 def test_scope_and_immutable_dedupe(self):
  self.assertIsNone(self.q.enqueue(293,'a'*32,self.blob))
  old_explicit=self.q.enqueue(290,'a'*32,self.blob,explicit=True)
  self.assertEqual(old_explicit['scene_mode'],'pending_semantic');self.assertEqual(old_explicit['total'],0);self.assertTrue(old_explicit['explicit_open'])
  self.assertIsNotNone(self.q.enqueue(294,'a'*32,self.blob))
  a=self.q.enqueue(296,'a'*32,self.blob);b=self.q.enqueue(296,'a'*32,self.blob);self.assertEqual(a,b);self.assertEqual(a['total'],0);self.assertEqual(a['scene_mode'],'pending_semantic')
  planned=self.q.set_semantic_plan(296,'a'*32,self.blob,sample_beats(20))
  self.assertEqual(planned['scene_mode'],'semantic');self.assertEqual(planned['total'],2)
  self.assertEqual(planned['scenes'][0]['first_cue'],'cue-0001');self.assertEqual(planned['scenes'][-1]['last_cue'],'cue-0020')
  with self.assertRaises(ArtError):self.q.enqueue(296,'a'*32,self.blob+b' ')
  with self.assertRaises(ArtError):self.q.enqueue(299,'a'*32,self.blob)
  self.assertNotIn('scenes',self.q.status(296,'a'*32))
 def test_free_and_audio_priority_shared_claim(self):
  self.q.enqueue(296,'a'*32,self.blob,semantic_beats=sample_beats(20));self.assertIsNone(self.q.claim(free_confirmed=False,idle_confirmed=True));self.assertIsNone(self.q.claim(free_confirmed=True,idle_confirmed=False))
  broker=RenderBroker(None,self.store,Sources(),self.ledger);broker.wake=lambda:None;self.addCleanup(broker.pool.shutdown)
  # Chapter-first binge priority: 296 has runnable art, so 299 audio waits until 296 art finishes!
  broker.queue(299)
  self.assertIsNone(broker._claim())
  art=self.q.claim(free_confirmed=True,idle_confirmed=True)
  self.assertIsNotNone(art);self.assertEqual(art['chapter'],296)
  self.assertTrue(active_art(self.ledger.read()[0]));broker.queue(300);self.assertIsNone(broker._claim());self.assertIsNone(self.q.claim(free_confirmed=True,idle_confirmed=True))
  with self.assertRaises(ArtError):self.q.release(art,runtime_released=False)
  self.q.release(art,runtime_released=True)
  # After 296 art completes, 299 audio claims next in chapter order!
  self.ledger.mutate(lambda d:(True,d['art_jobs']['296:'+'a'*32].update(state='complete')))
  claimed_audio=broker._claim();self.assertIsNotNone(claimed_audio);self.assertEqual(claimed_audio['chapter'],299)
 def test_candidate_resume_and_strict_qa(self):
  self.q.enqueue(296,'a'*32,self.blob,semantic_beats=sample_beats(20));a=self.q.claim(free_confirmed=True,idle_confirmed=True);self.q.checkpoint(a,1)
  with self.assertRaises(ArtError):self.q.finish_candidates(a,runtime_released=True)
  self.q.release(a,runtime_released=True,failed=True);self.assertIsNone(self.q.claim(free_confirmed=True,idle_confirmed=True));self.q.retry(296,'a'*32);b=self.q.claim(free_confirmed=True,idle_confirmed=True);self.assertEqual(b['done'],1);self.assertNotEqual(a['claim'],b['claim'])
  with self.assertRaises(ArtError):self.q.checkpoint(a,2)
  self.q.checkpoint(b,2);row=self.q.finish_candidates(b,runtime_released=True);self.assertEqual(row['state'],'review_required');self.assertFalse(active_art(self.ledger.read()[0]))
  with self.assertRaises(ArtError):self.q.publish_reviewed(b,{},self.blob,None,None,visual_qa=False)
 def test_publish_complete_verified_set_and_idempotency(self):
  import tempfile,hashlib
  from pathlib import Path
  from PIL import Image
  from hosted_art_vault import ArtVault
  from test_hosted_art_vault import Store as VaultStore,KEY
  self.q.enqueue(296,'a'*32,self.blob,semantic_beats=sample_beats(20));row=self.q.claim(free_confirmed=True,idle_confirmed=True);self.q.checkpoint(row,row['total']);self.q.finish_candidates(row,runtime_released=True)
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);images=root/'images';images.mkdir();store=VaultStore();vault=ArtVault(store,store,KEY,'index_id',root/'cache');scenes=[]
   for i,scene in enumerate(row['scenes']):
    file=images/(scene['id']+'.webp');Image.new('RGB',(64,64),(i*10,30,90)).save(file,format='WEBP',lossless=True);data=file.read_bytes();scenes.append({**scene,'image':{'mime':'image/webp','sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),'width':64,'height':64}})
   manifest={'schema':1,'chapter':296,'audio_version':row['version'],'art_revision':row['art_revision'],'final_cues_sha256':row['cue_hash'],'approved':True,'scenes':scenes}
   with self.assertRaises(ArtError):self.q.publish_reviewed(row,{**manifest,'scenes':scenes[:-1]},self.blob,images,vault,visual_qa=True)
   self.assertEqual(store.counter,0);pointer=self.q.publish_reviewed(row,manifest,self.blob,images,vault,visual_qa=True);self.assertEqual(self.q.status(296,'a'*32)['state'],'complete');n=store.counter
   self.assertEqual(self.q.publish_reviewed(row,manifest,self.blob,images,vault,visual_qa=True),pointer);self.assertEqual(store.counter,n)
 def test_superseded_audio_cannot_claim(self):
  self.q.enqueue(296,'a'*32,self.blob);self.store.rows['296']['version']='b'*32
  self.assertIsNone(self.q.claim(free_confirmed=True,idle_confirmed=True))
if __name__=='__main__':unittest.main()
