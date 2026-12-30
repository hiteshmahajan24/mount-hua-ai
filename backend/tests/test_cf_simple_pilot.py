"""Offline synthetic exact owner route, ledger, encrypted candidate and QA."""
import contextlib,copy,io,unittest
from unittest.mock import patch
from PIL import Image
from hosted_visual_worker import canonical,digest
from hosted_catalog import encode
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
import hosted_cloudflare_image as cf
import hosted_cf_quality_repair as r
import hosted_cf_simple_pilot as simple
import hosted_cf_298_epoch as ep
import test_cf_quality_repair as fixture
import test_cf_298_epoch as epoch_fixture

class SimpleTests(unittest.TestCase):
    login=fixture.Actual298.login;generate=fixture.Actual298.generate;correct=fixture.Actual298.correct;start=fixture.Actual298.start;record=fixture.Actual298.record
    def setUp(self):
        epoch_fixture.EpochTests.setUp(self)
        index=self.inputs.read('visual-inputs-v1',self.inputs.index);oid=index['plans'][ep.row_key()];plan=self.inputs.read('visual-plan-v1',oid)
        for b in plan['beats']:
            if b['seed'] in {6,8,20,42}:
                b['cast']=['lee_song_baek','chung_myung'];b['characters']=[{'id':'lee_song_baek','region':[.035,.04,.48,.96]},{'id':'chung_myung','region':[.52,.04,.965,.96]}]
        ph=digest(canonical(plan));self.mem.seed(oid,encode('visual-plan-v1',plan,self.inputs.key))
        def bind(d):d['art_jobs'][ep.row_key()]['owner_plan_import']['plan_sha256']=ph;return True,None
        self.q.ledger.mutate(bind)
        e=patch.dict('os.environ',{r.FLAG:'1',cf.PROMPT_V2_FLAG:'1',r.V2_PILOT_FLAG:'["scene-007","scene-020","scene-042"]',simple.FLAG:'1','MOUNT_HUA_CF_NEURON_BUDGET':'9000','MOUNT_HUA_CF_CROP_PLAN_HASH':ph});e.start();self.addCleanup(e.stop)
        st=self.client.get(ep.API).json();self.assertTrue(st['write_eligible'],st);self.body['context']=st['context'];self.assertEqual(self.start().status_code,202)
        self.repair_calls=0
        old_bodies={n:self.record(ep.CH,ep.VERSION,n) for n in ('scene-007','scene-020','scene-042')}
        for n,body in old_bodies.items():
            res=r.reserve(self.reader,ep.CH,ep.VERSION,n,body);self.assertEqual(r.execute(res,post=self.mint)['state'],'private_candidate_verified')
            self.review(n,'approve' if n=='scene-007' else 'reject')
        self.bodies={};targets={};refhash={}
        for n in ('scene-005','scene-006','scene-008'):
            old=self.record(ep.CH,ep.VERSION,n);_,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n);s=detail['scene']
            self.bodies[n]={'confirm':True,'simple_only':True,'attestation':old}
            targets[n]={'spec_sha256':digest(canonical(s)),'first_cue':s['first_cue'],'last_cue':s['last_cue'],'candidate':fp,'image_sha256':old['image_sha256'],'class':'static_dialogue' if len(s['characters'])==2 else 'solo_simple_expression_gesture','cast':[x['id'] for x in s['characters']]}
            refhash.update(detail['reference_hashes'])
        for k,v in [('TARGETS',targets),('REFS',refhash)]:
            e=patch.object(simple,k,v);e.start();self.addCleanup(e.stop)
    @contextlib.contextmanager
    def mint(self,url,**kw):
        self.repair_calls+=1;self.count+=1
        b=io.BytesIO();Image.new('RGB',(1344,768),(192+self.repair_calls,91,31)).save(b,'PNG')
        class R:
            status_code=200;headers={'Content-Type':'image/png'}
            def iter_bytes(self,size):yield b.getvalue()
        yield R()
    def review(self,n,decision='approve'):
        _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
        review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Actual synthetic corrected candidate independently visually reviewed.'})
    def request(self,n,body=None,headers=None):
        return self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/repair-cloudflare-simple',json=self.bodies[n] if body is None else body,headers=self.h if headers is None else headers)
    def mock_request(self):
        original=cf.request
        return patch.object(cf,'request',side_effect=lambda cfg,data,parts,post=None:original(cfg,data,parts,post=self.mint))
    def test_separate_pilots_exact_one_each_only_then_closed_followup(self):
        before=self.q.ledger.read()[0];old=copy.deepcopy(before['cloudflare_image_usage']['quality_prompt_pilots']);base=before['art_jobs'][ep.row_key()]['candidate_batches']
        self.assertEqual(self.request('scene-005',headers={}).status_code,403)
        p=self.client.get(f'/repair-cloudflare-simple/{ep.CH}/{ep.VERSION}/scene-005');self.assertEqual(p.status_code,200,p.text);self.assertIn('Authorize one exact simple correction',p.text)
        self.assertEqual(self.request('scene-008').status_code,409)
        self.assertEqual(self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/scene-005/repair-cloudflare',json=self.bodies['scene-005']['attestation'],headers=self.h).status_code,409)
        self.assertEqual(self.q.ledger.read()[0],before)
        with self.mock_request():
            first=self.request('scene-005');self.assertEqual(first.status_code,202,first.text);self.assertFalse(first.json()['bulk_unlocked'])
            self.assertEqual(self.request('scene-005').status_code,409)
            self.assertEqual(self.request('scene-006').status_code,409)
            self.review('scene-005');self.assertEqual(self.request('scene-008').status_code,409)
            second=self.request('scene-006');self.assertEqual(second.status_code,202,second.text)
            self.assertEqual(self.request('scene-008').status_code,409)
            self.review('scene-006')
            third=self.request('scene-008');self.assertEqual(third.status_code,202,third.text);self.assertFalse(third.json()['bulk_unlocked'])
        d=self.q.ledger.read()[0];row=d['art_jobs'][ep.row_key()];u=d['cloudflare_image_usage'];e=u['scene_epoch_298']
        self.assertEqual(old,u['quality_prompt_pilots']);self.assertEqual(base,row['candidate_batches']);self.assertEqual(set(u['simple_quality_pilots'][e['id']]['admitted']),{'scene-005','scene-006','scene-008'});self.assertEqual(set(u['simple_quality_pilots'][e['id']]['approval_proof']),{'scene-005','scene-006'})
        self.assertNotIn('scene-008',row['qa_scene_receipts']);self.assertEqual(self.repair_calls,6)
        self.assertEqual(self.request('scene-020',self.bodies['scene-005']).status_code,409)
    def test_meter_flag_review_or_source_drift_no_provider_and_no_write(self):
        before=self.q.ledger.read()[0];self.meter_lag=True;self.assertEqual(self.request('scene-005').status_code,409);self.meter_lag=False
        with patch.dict('os.environ',{simple.FLAG:'0'}):self.assertEqual(self.request('scene-005').status_code,409)
        bad=copy.deepcopy(self.bodies['scene-005']);bad['attestation']['review_sha256']='f'*64;self.assertEqual(self.request('scene-005',bad).status_code,409)
        bad_targets=copy.deepcopy(simple.TARGETS);bad_targets['scene-005']['spec_sha256']='e'*64
        with patch.object(simple,'TARGETS',bad_targets):self.assertEqual(self.request('scene-005').status_code,409)
        self.assertEqual(self.q.ledger.read()[0],before);self.assertEqual(self.repair_calls,3)
        with self.mock_request():
            first=self.request('scene-005');self.assertEqual(first.status_code,202,first.text);self.review('scene-005','reject')
            self.assertEqual(self.request('scene-006').status_code,409);self.assertEqual(self.request('scene-008').status_code,409);self.assertEqual(self.repair_calls,4)
    def test_historical_failed_v2_survives_native_approval_before_simple_admission(self):
        import base64
        from hosted_alt_candidate import context
        for i,n in enumerate(('scene-020','scene-042')):
            base=f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/{n}';meta=self.client.get(base+'/receipt').json()
            body={'confirm':True,'candidate':meta['candidate'],'full_candidate':meta['full_candidate'],'image_sha256':meta['image_sha256'],'review_sha256':meta['receipt_sha256'],'registry_sha256':meta['registry_sha256']}
            ans=self.client.post(base+'/manual-repair',json=body,headers=self.h);self.assertEqual(ans.status_code,200,ans.text)
            info=context(self.reader,ep.CH,ep.VERSION,n)[-1];bio=io.BytesIO();Image.new('RGB',(1344,768),(100+i,120,170)).save(bio,'PNG');data=bio.getvalue()
            notes='Synthetic independent original refs verified. '+', '.join(f'{k}:{h}' for k,h in info['identity']['references'].items())
            candidate={'context':info['context'],'png_base64':base64.b64encode(data).decode(),'png_sha256':digest(data),'provenance':{'provider':'OpenAI ChatGPT','model':'imagegen','generation_id':'native-sha256:'+digest(data),'reference_conditioned':True,'notes':notes},'confirm':True}
            ans=self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/candidate',json=candidate,headers=self.h);self.assertEqual(ans.status_code,200,ans.text)
            state=self.q.ledger.read()[0]; self.assertEqual(self.request('scene-005').status_code,409); self.assertEqual(state,self.q.ledger.read()[0])
            self.review(n)
        before=self.q.ledger.read()[0];old=copy.deepcopy(before['cloudflare_image_usage']['quality_prompt_pilots'])
        with self.mock_request():
            out=self.request('scene-005');self.assertEqual(out.status_code,202,out.text)
        u=self.q.ledger.read()[0]['cloudflare_image_usage'];scope=u['simple_quality_pilots'][u['scene_epoch_298']['id']]
        self.assertEqual(old,u['quality_prompt_pilots']);self.assertEqual(scope['failed_v2_proof']['scene-020']['decision'],'reject');self.assertEqual(scope['failed_v2_proof']['scene-042']['decision'],'reject')
        self.assertEqual(self.repair_calls,4)
if __name__=='__main__':unittest.main()
