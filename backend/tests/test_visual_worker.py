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
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job)):
   w=VisualWorker(self.q,Input(),self.storage,Session,{})
   self.assertTrue(w.run_one())
  row=self.q.ledger.read()[0]['art_jobs']['296:'+'a'*32]
  self.assertEqual(row['state'],'review_required');self.assertEqual(row['done'],2)
  self.assertEqual(len(row['candidate_batches']),1);self.assertTrue(next(iter(self.backend.objs.values())).startswith(b'MHV1'))
  self.assertIsNone(measured_capacity(row['candidate_batches'])['estimated_warm_images_per_hour'])
 def test_audio_prioritized(self):
  self.q.ledger.mutate(lambda doc:(doc['jobs'].update({'test':{'state':'queued'}}) is None,None))
  w=VisualWorker(self.q,Input(),self.storage,lambda r:self.fail('GPU allocated'),{})
  self.assertFalse(w.run_one())
 def test_exact_quota_error_persists_hold_and_blocks_planning(self):
  from hosted_colab_usage_hold import usage_hold,REASON
  class Quota(Session):
   def start(self,refs):raise RuntimeError('Colab allocation FAILED_PRECONDITION '+REASON)
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job)):
   w=VisualWorker(self.q,Input(),self.storage,Quota,{})
   self.assertTrue(w.run_one())
  self.assertEqual(usage_hold(self.q.ledger.read()[0])['reason'],REASON)
  self.assertEqual(self.q.status(296,'a'*32)['phase'],'waiting_colab_usage_reset')
  with patch.object(w.inputs,'prepare') as prepare:
   self.assertFalse(w.run_one());prepare.assert_not_called()
 def test_corrupt_bundle_rejected(self):
  with self.assertRaises(Exception):verify_bundle(b'fake',{'scenes':[]})
if __name__=='__main__':unittest.main()
