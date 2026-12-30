"""Synthetic actual owner route and encrypted readback; no live requests."""
import base64,copy,io,unittest,contextlib,json
from PIL import Image
from unittest.mock import patch
import hosted_native_complex_fallback as complex
import hosted_cf_298_epoch as ep
from hosted_visual_worker import digest,canonical
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
from hosted_alt_candidate import context
import test_cf_quality_repair as fixture
import test_cf_298_epoch as epoch_fixture
import hosted_cloudflare_image as cf
import hosted_cf_quality_repair as repair
from hosted_catalog import encode

class ComplexNativeTests(unittest.TestCase):
    login=fixture.Actual298.login;generate=fixture.Actual298.generate;correct=fixture.Actual298.correct;start=fixture.Actual298.start;record=fixture.Actual298.record
    @contextlib.contextmanager
    def mint(self,url,**kw):
        self.repair_calls+=1;self.count+=1
        b=io.BytesIO();Image.new('RGB',(1344,768),(190+self.repair_calls,90,30)).save(b,'PNG')
        class R:
            status_code=200;headers={'Content-Type':'image/png'}
            def iter_bytes(self,size):yield b.getvalue()
        yield R()
    def setUp(self):
        epoch_fixture.EpochTests.setUp(self)
        index=self.inputs.read('visual-inputs-v1',self.inputs.index);oid=index['plans'][ep.row_key()];plan=self.inputs.read('visual-plan-v1',oid)
        for b in plan['beats']:
            if b['seed'] in {20,23,41,42}:
                b['cast']=['lee_song_baek','chung_myung'];b['characters']=[{'id':'lee_song_baek','region':[.035,.04,.48,.96]},{'id':'chung_myung','region':[.52,.04,.965,.96]}]
        ph=digest(canonical(plan));self.mem.seed(oid,encode('visual-plan-v1',plan,self.inputs.key))
        def bind(d):d['art_jobs'][ep.row_key()]['owner_plan_import']['plan_sha256']=ph;return True,None
        self.q.ledger.mutate(bind)
        e=patch.dict('os.environ',{repair.FLAG:'1',cf.PROMPT_V2_FLAG:'1',repair.V2_PILOT_FLAG:'["scene-007","scene-020","scene-042"]','MOUNT_HUA_CF_NEURON_BUDGET':'9000','MOUNT_HUA_CF_CROP_PLAN_HASH':ph});e.start();self.addCleanup(e.stop)
        st=self.client.get(ep.API).json();self.assertTrue(st['write_eligible'],st);self.body['context']=st['context'];self.assertEqual(self.start().status_code,202)
        self.repair_calls=0;old_bodies={n:self.record(ep.CH,ep.VERSION,n) for n in ('scene-007','scene-020','scene-042')}
        for n,body in old_bodies.items():
            res=repair.reserve(self.reader,ep.CH,ep.VERSION,n,body);self.assertEqual(repair.execute(res,post=self.mint)['state'],'private_candidate_verified')
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n);decision='approve' if n=='scene-007' else 'reject'
            review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Actual synthetic pilot independent image observation.'})
        for n in ('scene-023','scene-041'):self.record(ep.CH,ep.VERSION,n)
        targets={}
        for n in ('scene-023','scene-041'):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n);targets[n]={'candidate':fp,'image_sha256':detail['image']['sha256'],'spec_sha256':digest(canonical(detail['scene']))}
        e=patch.object(complex,'TARGETS',targets);e.start();self.addCleanup(e.stop)
        e=patch.object(complex,'REFS',detail['reference_hashes']);e.start();self.addCleanup(e.stop)
        e=patch.dict('os.environ',{complex.FLAG:'1'});e.start();self.addCleanup(e.stop)
    def meta(self,n):
        base=f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/{n}';meta=self.client.get(base+'/receipt').json();return base,{'confirm':True,'candidate':meta['candidate'],'full_candidate':meta['full_candidate'],'image_sha256':meta['image_sha256'],'review_sha256':meta['receipt_sha256'],'registry_sha256':meta['registry_sha256']}
    def replacement(self,n):
        info=context(self.reader,ep.CH,ep.VERSION,n)[-1];b=io.BytesIO();Image.new('RGB',(1344,768),(80,100,170)).save(b,'PNG');data=b.getvalue();refs=info['identity']['references'];notes='Exact synthetic independently reviewed original refs. '+', '.join(f'{k}:{h}' for k,h in refs.items())
        return {'context':info['context'],'png_base64':base64.b64encode(data).decode(),'png_sha256':digest(data),'provenance':{'provider':'OpenAI ChatGPT','model':'imagegen','generation_id':'native-sha256:'+digest(data),'reference_conditioned':True,'notes':notes},'confirm':True}
    def test_exact_original_native_attempt1_no_provider_and_preserves_pilot(self):
        n='scene-023';base,body=self.meta(n);before=self.q.ledger.read()[0];old=before['art_jobs'][ep.row_key()]
        self.assertEqual(self.client.post(base+'/manual-repair',json=body,headers=self.h).status_code,409) # legacy strict corrective-first preserved
        self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body).status_code,403)
        self.assertEqual(self.client.post(base+'/manual-repair-complex',json={**body,'review_sha256':'e'*64},headers=self.h).status_code,409)
        page=self.client.get(f'/review-scene/{ep.CH}/{ep.VERSION}/{n}');self.assertIn('/manual-repair-complex',page.text)
        self.assertEqual(self.q.ledger.read()[0],before)
        result=self.client.post(base+'/manual-repair-complex',json=body,headers=self.h);self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['attempt'],1);self.assertFalse(result.json()['provider_called'])
        queued=self.q.ledger.read()[0];self.assertEqual(queued['forward_plan_stage']['kind'],complex.MODE);self.assertEqual(queued['art_jobs'][ep.row_key()]['repair_pending'],{n:1});self.assertEqual(queued['cloudflare_image_usage'],before['cloudflare_image_usage'])
        candidate=self.replacement(n);url=f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/candidate'
        bad={**candidate,'provenance':{**candidate['provenance'],'model':'wrong'}}
        self.assertEqual(self.client.post(url,json=bad,headers=self.h).status_code,409)
        r=self.client.post(url,json=candidate,headers=self.h);self.assertEqual(r.status_code,200,r.text);self.assertTrue(r.json()['qa_required']);self.assertFalse(r.json()['published'])
        d=self.q.ledger.read()[0];row=d['art_jobs'][ep.row_key()];self.assertEqual(row['candidate_repairs'][n]['attempt'],1);self.assertEqual(row['candidate_batches'],old['candidate_batches']);self.assertEqual(row['qa_rejected_history'][n][0]['review'],old['qa_scene_receipts'][n]);self.assertEqual(d['cloudflare_image_usage'],before['cloudflare_image_usage']);self.assertNotIn(n,row['qa_scene_receipts']);self.assertNotIn('forward_plan_stage',d);self.assertEqual(self.repair_calls,3);self.assertEqual(len(self.sent),42)
        self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,409)
        self.assertEqual(self.q.ledger.read()[0],d)
        # The next distinct exact target needs a fresh one-at-a-time grant.
        base2,body2=self.meta('scene-041');self.assertEqual(self.client.post(base2+'/manual-repair-complex',json=body2,headers=self.h).status_code,409)
        _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
        review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic native candidate individually inspected.'})
        base2,body2=self.meta('scene-041');self.assertEqual(self.client.post(base2+'/manual-repair-complex',json=body2,headers=self.h).status_code,200)
    def test_both_failed_v2_receipts_survive_native_approval_before_class_admission(self):
        for n in ('scene-020','scene-042'):
            base,body=self.meta(n);result=self.client.post(base+'/manual-repair',json=body,headers=self.h);self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['attempt'],2)
            # Distinct native bytes per sample; each is a true synthetic test.
            candidate=self.replacement(n)
            b=io.BytesIO();Image.new('RGB',(1344,768),(120 if n=='scene-020' else 180,100,170)).save(b,'PNG');data=b.getvalue();candidate['png_base64']=base64.b64encode(data).decode();candidate['png_sha256']=digest(data);candidate['provenance']['generation_id']='native-sha256:'+digest(data)
            result=self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/candidate',json=candidate,headers=self.h);self.assertEqual(result.status_code,200,result.text)
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
            review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic native candidate individually inspected.'})
        base,body=self.meta('scene-023');result=self.client.post(base+'/manual-repair-complex',json=body,headers=self.h);self.assertEqual(result.status_code,200,result.text);stage=self.q.ledger.read()[0]['forward_plan_stage'];self.assertEqual(stage['cf_proof']['failed_v2_proof']['scene-020']['decision'],'reject');self.assertEqual(stage['cf_proof']['failed_v2_proof']['scene-042']['decision'],'reject')
    def test_simple_or_changed_pilot_never_queue(self):
        simple='scene-005';self.record(ep.CH,ep.VERSION,simple);base,body=self.meta(simple);before=self.q.ledger.read()[0]
        self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],before)
        def change(d):d['art_jobs'][ep.row_key()]['qa_scene_receipts']['scene-020']['decision']='approve';return True,None
        self.q.ledger.mutate(change);base,body=self.meta('scene-023');drift=self.q.ledger.read()[0];self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],drift)
