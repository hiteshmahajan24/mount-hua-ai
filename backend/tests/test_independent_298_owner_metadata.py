import copy,sys,types,unittest
from unittest.mock import patch
from hosted_art_queue import ArtQueue
import hosted_forward_owner_plan as f
class Ledger:
    def __init__(self,d):self.d=d
    def read(self):return copy.deepcopy(self.d),None
    def mutate(self,op):
        trial=copy.deepcopy(self.d);changed,result=op(trial)
        if changed:self.d=trial
        return result
class Store:
    def catalog(self):return {'chapters':{'298':{'version':f.FORWARD[298][0],'archive':{'state':'verified'}}}}
    def progress(self):return {'current':'295'}
class Test(unittest.TestCase):
    def setUp(self):
        # The isolated partial-source harness can omit these unrelated modules.
        # Prefer actual checked-out modules and keep fallback stubs test-scoped.
        try:import hosted_visual_planner as planner
        except ImportError:
            planner=types.ModuleType('hosted_visual_planner');planner.PLANNER_PROTOCOL_REVISION='semantic-v2';planner.EVIDENCE_PROTOCOL_REVISION='evidence-span-checkpoint-v3'
            m=patch.dict(sys.modules,{'hosted_visual_planner':planner});m.start();self.addCleanup(m.stop)
        try:import hosted_batch_recovery as br
        except ImportError:
            br=types.ModuleType('hosted_batch_recovery');br.readiness_probe_active=lambda doc,now: False
            m=patch.dict(sys.modules,{'hosted_batch_recovery':br});m.start();self.addCleanup(m.stop)
        m=patch.object(br,'readiness_probe_active',side_effect=lambda doc,now:bool(doc.get('test_probe_active')));m.start();self.addCleanup(m.stop)
        self.v=f.FORWARD[298][0];self.k=f'298:{self.v}'
        self.row={'chapter':298,'version':self.v,'job':'b'*32,'art_revision':'a'*32,'cue_hash':'c'*64,'state':'queued','phase':'waiting_approved_visual_inputs','done':0,'scene_mode':'pending_semantic','planner_attempted':True,'visual_input_error':'planner_attempt_already_used'}
        hold={'code':'colab_allocate_failed_precondition','provider_status':'FAILED_PRECONDITION','provider_reason':'QUOTA_EXCEEDED_USAGE_TIME','at':1}
        self.d={'art_jobs':{self.k:copy.deepcopy(self.row)},'jobs':{},'gpu_hold':hold,'cloudflare_image_usage':{'attempts':{'old':{'status':'failed','code':'cf_provider_denied'}},'batch':{'status':'paused'},'hold':{'code':'cf_provider_denied'}}}
        self.q=ArtQueue(Ledger(self.d),Store(),clock=lambda:2000)
        self.approved=patch.object(f,'approved_chapter',side_effect=lambda q,d,ch,v:ch in (296,297) and not d.get('missing_prior'));self.approved.start();self.addCleanup(self.approved.stop)
    def conditions(self,d=None,reserved=False):return f.conditions(self.q,298,self.v,295,d or self.q.ledger.d,reserved=reserved)
    def reserve(self):return self.q.reserve_owner_plan_import({**self.row,'cue_count':163},295,'d'*64,verified_cue_count=163)
    def test_admission_preserves_history_and_hold_fences_and_no_worker(self):
        self.assertFalse(f.formal_exhausted(self.row));self.assertTrue(all(self.conditions().values()),self.conditions());self.assertTrue(self.reserve());d=self.q.ledger.d;r=d['art_jobs'][self.k];rec=r['owner_plan_import'];self.assertEqual(rec['mode'],f.INDEPENDENT_298_MODE);self.assertEqual(rec['historical_planner_receipt']['outcome'],'historical_opaque_not_reclassified');self.assertNotIn('planner_attempt_count',r);self.assertNotIn('planner_attempt_finished_at',r);self.assertEqual(r['visual_input_error'],'planner_attempt_already_used');self.assertEqual(d['cloudflare_image_usage'],self.d['cloudflare_image_usage']);self.assertEqual(d['gpu_hold'],self.d['gpu_hold']);self.assertTrue(self.conditions(reserved=True)['metadata_stage_fence_available']);self.assertTrue(f.forward_priority_blocked(self.q,d,r));self.assertFalse(self.q.reserve_planner(r));self.assertEqual(self.q.rearm_planner(298,self.v,provider_ready=True)['state'],'held');self.assertTrue(self.q.finish_owner_plan_import(self.row,'d'*64,complete=True));self.assertNotIn('forward_plan_stage',self.q.ledger.d);self.assertEqual(self.q.ledger.d['art_jobs'][self.k]['owner_plan_import']['state'],'complete');self.assertTrue(f.forward_priority_blocked(self.q,self.q.ledger.d,self.q.ledger.d['art_jobs'][self.k]));self.assertFalse(f.forward_approved_stage(self.q,self.q.ledger.d,self.q.ledger.d['art_jobs'][self.k],298,self.v,295));self.assertFalse(self.reserve())
    def test_wrong_scope_or_prior_rejects(self):
        self.assertIsNone(f.admission_mode(self.q,298,self.v,296,self.d,self.row));self.q.ledger.d['missing_prior']=True;self.assertFalse(self.reserve())
    def test_other_grant_or_active_rejects(self):
        self.q.ledger.d['art_jobs']['other']={'state':'queued','phase':'waiting_approved_visual_inputs','planner_retry_authorized':True};self.assertFalse(self.reserve());self.q.ledger.d['art_jobs'].pop('other');self.q.ledger.d['cloudflare_image_usage']['active']='run';self.assertFalse(self.reserve())
    def test_unknown_provider_state_rejects(self):
        self.q.ledger.d['cloudflare_image_usage']['attempts']['old']['status']='unknown';self.assertFalse(self.reserve())
    def test_drift_after_reservation_refuses_completion(self):
        self.assertTrue(self.reserve());self.q.ledger.d['art_jobs'][self.k]['planner_attempt_finished_at']=42;self.assertFalse(self.q.finish_owner_plan_import(self.row,'d'*64,complete=True));self.assertIn('forward_plan_stage',self.q.ledger.d);self.assertEqual(self.q.ledger.d['art_jobs'][self.k]['owner_plan_import']['state'],'reserved')
    def test_drift_before_reservation_refuses(self):
        self.q.ledger.d['art_jobs'][self.k]['planner_attempt_finished_at']=42;self.assertFalse(self.reserve())
    def test_opaque_scope_strict(self):
        for change in ({'planner_attempt_count':2},{'planner_protocol_revision':'semantic-v2'},{'phase':'planning_visual_evidence'},{'visual_input_error':'planner_provider_429'},{'visual_input_error':'planner_provider_denied'},{'chapter':297},{'planner_attempt_finished_at':False}):
            self.assertIsNone(f.independent_298_receipt({**self.row,**change}),change)
    def test_legacy_formal_flow_unchanged(self):
        r={**self.row,'visual_input_error':'planner_provider_503','planner_attempt_count':2,'planner_attempt_finished_at':12};self.assertTrue(f.formal_exhausted(r));self.assertEqual(f.admission_mode(self.q,298,self.v,295,self.d,r),f.MODE)
if __name__=='__main__':unittest.main(verbosity=2)
