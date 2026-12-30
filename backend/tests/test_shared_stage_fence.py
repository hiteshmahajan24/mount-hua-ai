"""Real shared-stage admission methods exercised with an isolated ledger."""
import ast,copy,pathlib,sys,time,types,unittest
from unittest.mock import patch
from hosted_art_queue import ArtQueue,active_art,has_ready_earlier_art
from hosted_forward_owner_plan import forward_priority_blocked
from hosted_gpu_hold import gpu_hold
from test_independent_298_owner_metadata import Ledger,Store

class FenceTest(unittest.TestCase):
    def setUp(self):
        self.v='a'*32;self.row={'job':'b'*32,'version':self.v,'chapter':298,'state':'queued','phase':'waiting_approved_visual_inputs','done':0,'cue_hash':'c'*64,'art_revision':'d'*32};self.doc={'jobs':{},'art_jobs':{'298:'+self.v:copy.deepcopy(self.row)},'forward_plan_stage':{'kind':'reference_registration_v1'}};self.ledger=Ledger(self.doc);self.q=ArtQueue(self.ledger,Store(),clock=lambda:10)
    def test_visual_pending_claim_bind_and_reserve_fenced(self):
        self.assertEqual(self.q.pending(),[]);self.assertIsNone(self.q.claim(free_confirmed=True,idle_confirmed=True));self.assertIsNone(self.q.bind_semantic(self.row,[]));self.assertFalse(self.q.reserve_planner(self.row));self.assertTrue(forward_priority_blocked(self.q,self.doc,self.row));self.assertEqual(self.ledger.d,self.doc)
    def test_render_resume_and_claim_before_any_provider(self):
        import hosted_art_queue
        p=pathlib.Path(hosted_art_queue.__file__).parent/'hosted_render_jobs.py';cls=next(n for n in ast.parse(p.read_text()).body if isinstance(n,ast.ClassDef) and n.name=='RenderBroker');names={'_claim','resume_gpu'};node=ast.ClassDef(name='Broker',bases=[],keywords=[],body=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in names],decorator_list=[]);ns={'gpu_hold':gpu_hold,'active_art':active_art,'time':time,'has_ready_earlier_art':has_ready_earlier_art,'eligible_t4':lambda:self.fail('provider called during stage'),'call':lambda *a:self.fail('provider called during stage')};exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),str(p),'exec'),ns);b=ns['Broker']();b.ledger=self.ledger
        self.assertIsNone(b._claim());self.assertEqual(b.resume_gpu()['reason'],'forward_metadata_stage_active');self.assertEqual(self.ledger.d,self.doc)
    def test_recovery_policy_and_probe_fenced(self):
        try:
            import hosted_batch_recovery as br
            if not hasattr(br,"create_policy"):raise ImportError("sparse fixture stub")
        except ImportError:
            p=pathlib.Path(sys.modules['hosted_art_queue'].__file__).parent/'hosted_batch_recovery.py';m=types.ModuleType('hosted_batch_recovery');speaker=types.ModuleType('hosted_speaker_review');speaker.MODEL='fixture';s=patch.dict(sys.modules,{'hosted_speaker_review':speaker});s.start();self.addCleanup(s.stop);exec(compile(p.read_text(),str(p),'exec'),m.__dict__);br=m
        self.assertEqual(br.create_policy(self.ledger,295,quota_confirmed=True)['reason'],'forward_metadata_stage_active');self.assertFalse(br.reserve_readiness_probe(self.ledger,policy_id='id',center=295,candidate=('art',298,self.v)));self.assertIsNone(br.permit(self.doc,policy_id='id',center=295,ch=298,kind='art',identity=self.v,failed_at=1,now=10));self.assertEqual(self.ledger.d,self.doc)
if __name__=='__main__':unittest.main(verbosity=2)
