import io,json,zipfile,unittest,tempfile
from pathlib import Path
from PIL import Image
from hosted_visual_worker import CandidateStore,VisualWorker,verify_bundle,canonical,digest,measured_capacity
from hosted_story_art import ArtError
from hosted_render_jobs import JobLedger
from hosted_art_queue import ArtQueue
from test_hosted_art_queue import Meta,Store
from unittest.mock import patch
class Backend:
 def __init__(self):self.objs={}
 def reserve(self):return 'fake_id_'+str(len(self.objs))
 def put(self,id,p):self.objs[id]=p.read_bytes()
 def get(self,id,p):p.write_bytes(self.objs[id])
def bundle(request):
 target=io.BytesIO();receipt={}
 with zipfile.ZipFile(target,'w') as z:
  for scene in request['scenes']:
   p=io.BytesIO();Image.new('RGB',(1344,768),(25,35,80)).save(p,format='WEBP');b=p.getvalue();name=scene['id']+'.webp';z.writestr(name,b);receipt[name]=digest(b)
  z.writestr('receipt.json',json.dumps({'request_sha256':digest(canonical(request)),'gpu':'T4','images':receipt,'prep_seconds':2,'inference_seconds':[9]*len(request['scenes'])}))
 return target.getvalue()
class Input:
 def prepare(self,row):
  s=[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0001'},{'id':'scene-002','first_cue':'cue-0002','last_cue':'cue-0002'}]
  return s,{},'b'*64,s
class Session:
 def __init__(self,row):self.row=row
 def start(self,refs):pass
 def render(self,r):return bundle(r)
 def close(self):return True
class TestVisualWorker(unittest.TestCase):
 def setUp(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');self.q=ArtQueue(l,Store());self.row=self.q.enqueue(296,'a'*32,json.dumps([{'start':i,'end':i+.8} for i in range(2)]).encode());self.backend=Backend();self.storage=CandidateStore(self.backend,m.key)
 def test_durable_candidate_review_state(self):
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   w=VisualWorker(self.q,Input(),self.storage,Session,{})
   self.assertTrue(w.run_one())
  row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
  self.assertEqual(row['state'],'review_required');self.assertEqual(row['done'],2)
  self.assertEqual(len(row['candidate_batches']),2);self.assertTrue(next(iter(self.backend.objs.values())).startswith(b'MHV1'))
  self.assertIsNone(measured_capacity(row['candidate_batches'])['estimated_warm_images_per_hour'])
 def test_resume_after_lost_upload_response_reuses_verified_id(self):
  seen=[];backend=self.backend
  class Lost(Session):
   def render(self,r):seen.append(r['start']);return super().render(r)
  real=backend.put
  def uncertain(id,p):
   real(id,p)
   if len(seen)==1:raise OSError('fixture lost successful upload response')
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   w=VisualWorker(self.q,Input(),self.storage,Lost,{})
   with patch.object(backend,'put',side_effect=uncertain):self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
   self.assertEqual(row['done'],0);self.assertEqual(row['state'],'failed')
   old=row['candidate_upload']['receipt']['id'];self.assertIn(old,backend.objs)
   self.q.retry(296,'a'*32)
   self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
   self.assertEqual(seen,[0,1]);self.assertEqual(row['done'],2)
   self.assertEqual(row['candidate_batches'][0]['id'],old);self.assertNotIn('candidate_upload',row)
 def test_verified_missing_reserved_upload_rerenders_only_uncommitted_scene(self):
  from services.private_archive import ArchiveMissing
  seen=[];backend=self.backend
  class Lost(Session):
   def render(self,r):seen.append(r['start']);return super().render(r)
  real_put=backend.put;real_get=backend.get
  def interrupted(id,p):
   if seen==[0,1]:raise OSError('fixture stopped before upload')
   real_put(id,p)
  def get(id,p):
   if id not in backend.objs:raise ArchiveMissing('verified fixture missing')
   real_get(id,p)
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)),patch.object(backend,'get',side_effect=get):
   w=VisualWorker(self.q,Input(),self.storage,Lost,{})
   with patch.object(backend,'put',side_effect=interrupted):self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32];self.assertEqual(row['done'],1);first=row['candidate_batches'][0]
   self.q.retry(296,'a'*32);self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32];self.assertEqual(row['candidate_batches'][0],first);self.assertEqual(seen,[0,1,1]);self.assertEqual(row['state'],'review_required')
 def test_resume_after_failed_second_scene_preserves_first(self):
  seen=[]
  class Lost(Session):
   def render(self,r):
    seen.append(r['start'])
    if seen==[0,1]:raise OSError('fixture inference interrupted')
    return super().render(r)
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   w=VisualWorker(self.q,Input(),self.storage,Lost,{})
   self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
   self.assertEqual(row['done'],1);old=row['candidate_batches'][0]
   self.q.retry(296,'a'*32);self.assertTrue(w.run_one())
   row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
   self.assertEqual(seen,[0,1,1]);self.assertEqual(row['candidate_batches'][0],old)
   self.assertEqual(row['state'],'review_required')
 def test_audio_prioritized(self):
  self.q.ledger.mutate(lambda doc:(doc['jobs'].update({'test':{'state':'queued'}}) is None,None))
  w=VisualWorker(self.q,Input(),self.storage,lambda r:self.fail('GPU allocated'),{})
  self.assertFalse(w.run_one())
 def test_corrupt_bundle_rejected(self):
  with self.assertRaises(Exception):verify_bundle(b'fake',{'scenes':[]})
if __name__=='__main__':unittest.main()
