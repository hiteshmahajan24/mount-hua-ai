"""Actual generic successor inference runner with mocked provider and encrypted storage."""
import contextlib,io,json,pathlib,tempfile,threading,time,unittest
from PIL import Image
from unittest.mock import patch
from hosted_visual_worker import CandidateStore
from hosted_alt_candidate import cloudflare_intake_guard,context,request_for,verify_alternate
import hosted_cf_forward_chain as fc
import hosted_cloudflare_image as cf
import test_cf_forward_chain as fixture

class ForwardRunnerTests(unittest.TestCase):
    login=fixture.ForwardContractTests.login;grant=fixture.ForwardContractTests.grant
    def setUp(self):
        fixture.ForwardContractTests.setUp(self);self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=pathlib.Path(self.temp.name);(root/'timestamps.json').write_bytes(self.blob299)
        @contextlib.contextmanager
        def lease(ch,v):yield root
        self.archive.lease=lease;self.reader.prepare=lambda *a:None;self.reader.broker.visual_worker.storage=CandidateStore(self.mem,self.inputs.key);self.calls=[];self.completed=[];self.fail_seed=None;self.mutex=threading.Lock()
        @contextlib.contextmanager
        def post(url,**kwargs):
            fields=dict(kwargs['files']);seed=int(fields['seed'][1]);self.assertIn('input_image_0',fields);self.assertNotIn('Synthetic source cue',fields['prompt'][1])
            with self.mutex:self.calls.append(seed)
            if seed==1:time.sleep(.07)
            if seed==self.fail_seed:
                class Reply:
                    status_code=429;headers={}
                    def iter_bytes(self,size):yield b'private held response'
                yield Reply();return
            b=io.BytesIO();Image.new('RGB',(1344,768),(seed,30,80)).save(b,'PNG')
            class Reply:
                status_code=200;headers={'Content-Type':'image/png'}
                def iter_bytes(self,size):yield b.getvalue()
            with self.mutex:self.completed.append(seed)
            yield Reply()
        self.post=post
    def test_actual_out_of_order_per_scene_encrypted_success_no_replay(self):
        g=self.grant();doc=self.q.ledger.read()[0];self.assertTrue(fc.manual_intake_blocked(doc));fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);after=self.q.ledger.read()[0];e=after['cloudflare_image_usage']['forward_chain']['epochs']['299'];row=after['art_jobs'][self.key299];self.assertEqual(e['state'],'complete',e);self.assertEqual(row['state'],'review_required');self.assertEqual(row['done'],2);self.assertEqual(len(set(self.calls)),2);self.assertEqual(len(self.calls),2);self.assertEqual(sorted(r['start'] for r in row['candidate_batches']),[0,1]);self.assertFalse(fc.manual_intake_blocked(after));self.assertFalse(cf.provider_active(after['cloudflare_image_usage']))
        for i,b in enumerate(row['candidate_batches'],1):
            _,w,_,_,specs,_,_,_=context(self.reader,299,self.v,f'scene-{i:03d}');req=request_for(specs[i-1],e['plan_hash'],i-1,b['origin'],0);self.assertTrue(verify_alternate(w.storage.read(row,b),req,b))
        previous=list(self.calls);fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);self.assertEqual(self.calls,previous);self.assertEqual(self.q.ledger.read()[0],after)
        # A generated-but-unreviewed predecessor cannot admit another chapter.
        with self.assertRaises(cf.Held):self.grant()
    def test_429_stops_new_admission_preserves_successful_sibling_and_hold(self):
        self.fail_seed=3;g=self.grant();fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);d=self.q.ledger.read()[0];u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs']['299'];row=d['art_jobs'][self.key299];self.assertEqual(e['state'],'paused',e);self.assertEqual(e['hold']['code'],'cf_provider_rate_limited');self.assertEqual(row['done'],1);self.assertEqual(len(row['candidate_batches']),1);self.assertFalse(cf.provider_active(u));prior=list(self.calls);fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);self.assertEqual(self.calls,prior)
    def test_reserved_uncertain_never_auto_retake_or_duplicate(self):
        g=self.grant();q=self.q
        def op(d):e=d['cloudflare_image_usage']['forward_chain']['epochs']['299'];e.update(state='running',runner='f'*32);return True,None
        q.ledger.mutate(op);before=q.ledger.read()[0];fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);self.assertEqual(q.ledger.read()[0],before);self.assertEqual(self.calls,[])
class BudgetResumeTests(unittest.TestCase):
    source_count=28
    login=ForwardRunnerTests.login;grant=ForwardRunnerTests.grant;setUp=ForwardRunnerTests.setUp
    def test_actual_budget_pause_exact_later_meter_resume_no_duplicate(self):
        g=self.grant();fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);d=self.q.ledger.read()[0];e=d['cloudflare_image_usage']['forward_chain']['epochs']['299'];self.assertEqual(e['state'],'paused',e);self.assertEqual(e['reason'],'cf_forward_budget_exhausted');n=d['art_jobs'][self.key299]['done'];self.assertGreater(n,0);self.assertLess(n,14);saved=list(self.calls);self.meter_count=2+len(saved);later=lambda:self.now+75
        g2=fc.resume_budget(self.reader,self.cfg,clock=later,meter_post=self.meter);self.assertEqual(g2['id'],g['id']);self.assertEqual(g2['state'],'authorized_not_started');self.assertEqual(len(g2['resume_history']),1)
        @contextlib.contextmanager
        def fresh_meter(**kwargs):
            self.meter_count=2+len(self.calls)
            with self.meter(**kwargs) as response:yield response
        fc.run(self.reader,g2,self.cfg,clock=later,post=self.post,meter_post=fresh_meter);doc=self.q.ledger.read()[0];e=doc['cloudflare_image_usage']['forward_chain']['epochs']['299'];self.assertEqual(e['state'],'complete',e);self.assertEqual(doc['art_jobs'][self.key299]['done'],14);self.assertEqual(len(self.calls),14);self.assertEqual(len(set(self.calls)),14);self.assertEqual(self.calls[:len(saved)],saved)
    def test_lagged_resume_boundary_one_read_no_inference(self):
        g=self.grant();fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);d=self.q.ledger.read()[0];e=d['cloudflare_image_usage']['forward_chain']['epochs']['299'];self.assertEqual(e['reason'],'cf_forward_budget_exhausted');saved=list(self.calls);before_meter=len(self.meter_calls);later=lambda:self.now+75
        with self.assertRaises(cf.Held):fc.resume_budget(self.reader,self.cfg,clock=later,meter_post=self.meter)
        self.assertEqual(len(self.meter_calls),before_meter+1);after=self.q.ledger.read()[0];self.assertEqual(after['cloudflare_image_usage']['forward_chain']['epochs']['299']['state'],'paused')
        with self.assertRaises(cf.Held):fc.resume_budget(self.reader,self.cfg,clock=later,meter_post=self.meter)
        self.assertEqual(self.calls,saved);self.assertEqual(len(self.meter_calls),before_meter+1);self.assertEqual(self.q.ledger.read()[0],after)
if __name__=='__main__':unittest.main()
