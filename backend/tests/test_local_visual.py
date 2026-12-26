import io,json,tempfile,unittest,zipfile
from pathlib import Path
from PIL import Image
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger,RenderBroker
from hosted_colab_usage_hold import REASON,record_verified_usage_hold,reset_verified_usage_hold,observe_free_gpu,usage_hold
from hosted_local_visual import Cache,LocalWorker
from hosted_visual_worker import CandidateStore,verify_bundle,canonical,digest
from hosted_story_art import ArtError,parse_final_cues,propose_scene_ranges
from services.private_archive import ArchiveError
from test_hosted_art_queue import Meta,Store,Sources
from test_visual_worker import Backend,Input

def local_bundle(request):
    target=io.BytesIO();image=io.BytesIO();Image.new('RGB',(768,448),(20,40,70)).save(image,format='WEBP');data=image.getvalue();name=request['scenes'][0]['id']+'.webp'
    with zipfile.ZipFile(target,'w') as z:
        z.writestr(name,data);z.writestr('receipt.json',json.dumps({'request_sha256':digest(canonical(request)),'gpu':'RTX3050-local','images':{name:digest(data)},'prep_seconds':1,'inference_seconds':[3]}))
    return target.getvalue()
class Session:
    def __init__(self,cache,folder):self.folder=folder
    def setup(self,refs):pass
    def render(self,request):
        blob=local_bundle(request);(self.folder/'request.json').write_bytes(canonical(request));(self.folder/'candidate.zip').write_bytes(blob);return blob
class FailingBackend(Backend):
    def __init__(self):super().__init__();self.fail=True;self.reserved=[]
    def reserve(self):
        oid='fake_id_'+str(len(self.reserved));self.reserved.append(oid);return oid
    def put(self,id,p):
        super().put(id,p)
        if self.fail:self.fail=False;raise ArchiveError('synthetic interrupted upload receipt')
class TestLocalFallback(unittest.TestCase):
    def setUp(self):
        m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.store=Store();self.queue=ArtQueue(self.ledger,self.store);self.blob=json.dumps([{'start':i,'end':i+.8} for i in range(2)]).encode();self.row=self.queue.enqueue(296,'a'*32,self.blob);self.worker_id='c'*32
    def bind(self):return self.queue.bind_semantic(self.row,propose_scene_ranges(parse_final_cues(self.blob),2))
    def test_hold_local_only_and_cloud_primary(self):
        row=self.bind();self.assertIsNone(self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=True,resources_verified=True))
        record_verified_usage_hold(self.ledger,REASON);self.assertIsNone(self.queue.claim(free_confirmed=True,idle_confirmed=True));self.assertIsNone(self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=False,resources_verified=True))
        broker=RenderBroker(None,self.store,Sources(),self.ledger);broker.wake=lambda:None;self.addCleanup(broker.pool.shutdown);broker.queue(299)
        row=self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=True,resources_verified=True);self.assertEqual(row['compute'],'local_rtx3050');self.assertTrue(self.queue.local_can_continue(row));self.assertIsNone(broker._claim())
        with self.assertRaises(ArchiveError):reset_verified_usage_hold(self.ledger,owner_authorized=True,provider_reset_verified=True,free_eligible=True,idle=True)
        with self.assertRaises(ArtError):self.queue.recover_after_verified_idle(row)
        self.queue.release(row,runtime_released=True);self.assertTrue(usage_hold(self.ledger.read()[0]))
    def test_recent_unavailability_closes_on_cloud_recovery(self):
        row=self.bind();observe_free_gpu(self.ledger,False);row=self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=True,resources_verified=True);self.assertTrue(self.queue.local_can_continue(row));observe_free_gpu(self.ledger,True);self.assertFalse(self.queue.local_can_continue(row));self.queue.release(row,runtime_released=True)
    def test_local_upload_recovery_reuses_same_object_and_keeps_hold(self):
        record_verified_usage_hold(self.ledger,REASON);backend=FailingBackend();storage=CandidateStore(backend,self.ledger.key)
        with tempfile.TemporaryDirectory() as temp:
            cache=Cache(Path(temp),self.ledger.key);worker=LocalWorker(self.queue,Input(),storage,cache,{},self.worker_id,Session)
            with self.assertRaises(ArchiveError):worker.run_one()
            self.assertEqual(len(backend.reserved),1);self.assertEqual(len(list(Path(temp).glob('session-*'))),1)
            self.assertTrue(worker.run_one());row=self.ledger.read()[0]['art_jobs']['296:'+'a'*32]
            self.assertEqual(row['state'],'review_required');self.assertEqual(row['done'],2);self.assertEqual(len(backend.reserved),2);self.assertEqual(len(row['candidate_batches']),2);self.assertEqual(row['candidate_batches'][0]['measurements']['gpu'],'RTX3050-local');self.assertEqual(list(Path(temp).glob('session-*')),[]);self.assertTrue(usage_hold(self.ledger.read()[0]))
    def test_cache_refuses_unmarked_or_active(self):
        row=self.bind();record_verified_usage_hold(self.ledger,REASON);row=self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=True,resources_verified=True)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);cache=Cache(root,self.ledger.key);other=root/('session-'+'a'*32);other.mkdir();(other/'keep.txt').write_text('unrelated');cache.sweep();self.assertTrue((other/'keep.txt').exists());session=cache.create(row);cache.flag(session,active_child=True,clean=True);cache.sweep();self.assertTrue(session.exists());cache.flag(session,active_child=False);cache.cleanup(session);self.assertFalse(session.exists());self.assertTrue(other.exists())
    def test_resource_block_prevents_private_input_read_and_claim(self):
        from unittest.mock import Mock
        record_verified_usage_hold(self.ledger,REASON);inputs=Mock();backend=Backend()
        with tempfile.TemporaryDirectory() as temp:
            w=LocalWorker(self.queue,inputs,CandidateStore(backend,self.ledger.key),Cache(Path(temp),self.ledger.key),{},self.worker_id,Session,resource_check=lambda initial:False)
            self.assertFalse(w.run_one());inputs.prepare.assert_not_called();self.assertEqual(self.queue.status(296,'a'*32)['state'],'queued')
    def test_local_receipt_cannot_claim_cloud_quality(self):
        request={'model':{},'execution':'local_rtx3050','start':0,'end':1,'scenes':[{'id':'scene-001'}]};blob=local_bundle(request);self.assertEqual(verify_bundle(blob,request)['dimensions'],[768,448]);request.pop('execution')
        with self.assertRaises(ArtError):verify_bundle(blob,request)
if __name__=='__main__':unittest.main()
