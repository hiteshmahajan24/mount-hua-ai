"""Synthetic exact private owner route, actual encrypted readback, mocked provider."""
import base64,contextlib,copy,io,unittest
from unittest.mock import patch
from PIL import Image
from hosted_visual_worker import canonical,digest
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
from hosted_alt_candidate import context
import hosted_cloudflare_image as cf
import hosted_cf_quality_repair as r
import hosted_cf_simple_view as view
import hosted_cf_simple_view_diagnostic as v3
import hosted_cf_298_epoch as ep
import test_cf_simple_pilot as fixture

class ViewDiagnosticTests(unittest.TestCase):
    login=fixture.SimpleTests.login;generate=fixture.SimpleTests.generate;correct=fixture.SimpleTests.correct;start=fixture.SimpleTests.start;record=fixture.SimpleTests.record;review=fixture.SimpleTests.review;request=fixture.SimpleTests.request
    mock_request=fixture.SimpleTests.mock_request
    def setUp(self):
        fixture.SimpleTests.setUp(self)
        with self.mock_request():
            response=self.request('scene-005');self.assertEqual(response.status_code,202,response.text)
        self.review('scene-005','reject')
        failed_doc=self.q.ledger.read()[0];failed_row=failed_doc['art_jobs'][ep.row_key()];failed_review=failed_row['qa_scene_receipts']['scene-005'];failed_admission=failed_doc['cloudflare_image_usage']['simple_quality_pilots'][failed_doc['cloudflare_image_usage']['scene_epoch_298']['id']]['admitted']['scene-005']
        for k,z in [('FAILED_REVIEW_SHA256',digest(canonical(failed_review))),('FAILED_CANDIDATE',failed_review['candidate']),('FAILED_RUN',failed_admission['run'])]:
            e=patch.object(v3,k,z);e.start();self.addCleanup(e.stop)
        self.diagnostic_bodies={};targets={};crops={}
        for n in ('scene-006','scene-012'):
            if n=='scene-006':old=self.bodies[n]['attestation']
            else:old=self.record(ep.CH,ep.VERSION,n)
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n);spec=detail['scene'];refs=context(self.reader,ep.CH,ep.VERSION,n)[-2]
            self.diagnostic_bodies[n]={'confirm':True,'diagnostic_only':True,'attestation':old}
            sem=detail['evidence'][0]['semantic']
            targets[n]={'spec_sha256':digest(canonical(spec)),'original_rejected_image_sha256':old['image_sha256'],'original_candidate':fp,'original_review_sha256':old['review_sha256'],'first':int(spec['first_cue'][-4:]),'last':int(spec['last_cue'][-4:]),'cast':[x['id'] for x in spec['characters']],'semantic':{k:v for k,v in sem.items() if k!='cast'},'foreground':'One synthetic continuous timber stage, not a reference sheet.','actors':{k:'One synthetic actor performs exact grounded fixture action, no duplicate.' for k in refs}}
            for k,b in refs.items():
                if k in crops:continue
                im=Image.open(io.BytesIO(b));box=[0,0,min(350,im.width),min(650,im.height)];crop=im.crop(tuple(box)).convert('RGB');crop.thumbnail((510,510),Image.Resampling.LANCZOS);out=io.BytesIO();crop.save(out,format='PNG')
                crops[k]={'original':digest(b),'original_size':list(im.size),'box':box,'size':list(crop.size),'sha256':digest(out.getvalue())}
        for k,z in [('TARGETS',targets),('CROPS',crops)]:
            e=patch.object(view,k,z);e.start();self.addCleanup(e.stop)
        e=patch.dict('os.environ',{v3.FLAG:'1'});e.start();self.addCleanup(e.stop)
    @contextlib.contextmanager
    def mint(self,url,**kw):
        self.repair_calls+=1;self.count+=1
        if self.repair_calls>=5:
            fields=dict(kw['files']);self.assertIn('POSITIVE ENVIRONMENT AND ACTION',fields['prompt'][1]);self.assertIn('No contact sheet',fields['prompt'][1]);self.assertIn('input_image_0',fields)
        p=io.BytesIO();Image.new('RGB',(1344,768),(180+self.repair_calls,85,32)).save(p,'PNG')
        class R:
            status_code=200;headers={'Content-Type':'image/png'}
            def iter_bytes(self,size):yield p.getvalue()
        yield R()
    def diag(self,n,body=None,headers=None):
        return self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/repair-cloudflare-simple-v3',json=self.diagnostic_bodies[n] if body is None else body,headers=self.h if headers is None else headers)
    def test_exact_first_then_approved_second_no_bulk_no_retry(self):
        before=self.q.ledger.read()[0];u=before['cloudflare_image_usage'];old=copy.deepcopy(u['quality_prompt_pilots']);simple=copy.deepcopy(u['simple_quality_pilots']);bases=before['art_jobs'][ep.row_key()]['candidate_batches']
        page=self.client.get(f'/repair-cloudflare-simple-v3/{ep.CH}/{ep.VERSION}/scene-006');self.assertEqual(page.status_code,200,page.text);self.assertIn('Authorize one exact V3 diagnostic',page.text)
        self.assertEqual(self.diag('scene-006',headers={}).status_code,403);self.assertEqual(self.diag('scene-012').status_code,409);self.assertEqual(self.diag('scene-005',self.diagnostic_bodies['scene-006']).status_code,409)
        self.assertEqual(self.request('scene-006').status_code,409)
        self.assertEqual(before,self.q.ledger.read()[0])
        with self.mock_request():
            first=self.diag('scene-006');self.assertEqual(first.status_code,202,first.text);self.assertFalse(first.json()['bulk_unlocked'])
            self.assertEqual(self.diag('scene-006').status_code,409);self.assertEqual(self.diag('scene-012').status_code,409)
            self.review('scene-006')
            second=self.diag('scene-012');self.assertEqual(second.status_code,202,second.text)
            self.assertEqual(self.diag('scene-012').status_code,409)
        doc=self.q.ledger.read()[0];u=doc['cloudflare_image_usage'];row=doc['art_jobs'][ep.row_key()];scope=u['simple_view_diagnostics'][u['scene_epoch_298']['id']]
        self.assertEqual(u['quality_prompt_pilots'],old);self.assertEqual(u['simple_quality_pilots'],simple);self.assertEqual(row['candidate_batches'],bases)
        self.assertEqual(list(scope['admitted']),['scene-006','scene-012']);self.assertEqual(set(scope['approval_proof']),{'scene-006'})
        self.assertNotIn('scene-012',row['qa_scene_receipts']);self.assertEqual(self.repair_calls,6)
        for n,a in scope['admitted'].items():
            receipt=u['attempts'][a['identity']]
            self.assertEqual(receipt['prompt_revision'],view.REVISION);self.assertTrue(all(p['kind']=='single_neutral_identity_view' for p in receipt['references']))
            self.assertIn('Exact neutral-view crop SHA(s)',row['candidate_repairs'][n]['receipt']['origin']['notes'])
    def test_drift_meter_and_failed_first_stop_no_writes(self):
        before=self.q.ledger.read()[0]
        self.meter_lag=True;self.assertEqual(self.diag('scene-006').status_code,409);self.meter_lag=False
        with patch.dict('os.environ',{v3.FLAG:'0'}):self.assertEqual(self.diag('scene-006').status_code,409)
        with patch.object(v3,'FAILED_REVIEW_SHA256','f'*64):self.assertEqual(self.diag('scene-006').status_code,409)
        altered=copy.deepcopy(self.diagnostic_bodies['scene-006']);altered['attestation']['review_sha256']='e'*64;self.assertEqual(self.diag('scene-006',altered).status_code,409)
        self.assertEqual(before,self.q.ledger.read()[0]);self.assertEqual(self.repair_calls,4)
        with self.mock_request():
            first=self.diag('scene-006');self.assertEqual(first.status_code,202,first.text)
            self.review('scene-006','reject');self.assertEqual(self.diag('scene-012').status_code,409);self.assertEqual(self.repair_calls,5)
    def test_failed005_historical_after_native_and_unreviewed_sibling_hold(self):
        n='scene-005';base=f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/{n}';meta=self.client.get(base+'/receipt').json()
        body={'confirm':True,'candidate':meta['candidate'],'full_candidate':meta['full_candidate'],'image_sha256':meta['image_sha256'],'review_sha256':meta['receipt_sha256'],'registry_sha256':meta['registry_sha256']}
        ans=self.client.post(base+'/manual-repair',json=body,headers=self.h);self.assertEqual(ans.status_code,200,ans.text)
        info=context(self.reader,ep.CH,ep.VERSION,n)[-1];bio=io.BytesIO();Image.new('RGB',(1344,768),(109,121,179)).save(bio,'PNG');data=bio.getvalue()
        notes='Synthetic original refs verified. '+', '.join(f'{k}:{h}' for k,h in info['identity']['references'].items())
        candidate={'context':info['context'],'png_base64':base64.b64encode(data).decode(),'png_sha256':digest(data),'provenance':{'provider':'OpenAI ChatGPT','model':'imagegen','generation_id':'native-sha256:'+digest(data),'reference_conditioned':True,'notes':notes},'confirm':True}
        ans=self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/candidate',json=candidate,headers=self.h);self.assertEqual(ans.status_code,200,ans.text)
        before=self.q.ledger.read()[0];self.assertEqual(self.diag('scene-006').status_code,409);self.assertEqual(before,self.q.ledger.read()[0])
        self.review(n)
        with self.mock_request():
            ans=self.diag('scene-006');self.assertEqual(ans.status_code,202,ans.text)
        u=self.q.ledger.read()[0]['cloudflare_image_usage'];proof=u['simple_view_diagnostics'][u['scene_epoch_298']['id']]['failed_simple_proof'];self.assertEqual(proof['decision'],'reject');self.assertEqual(proof['review_sha256'],v3.FAILED_REVIEW_SHA256)
if __name__=='__main__':unittest.main()
