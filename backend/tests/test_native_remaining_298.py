"""Synthetic owner route, mixed exact per-scene refs; no live inference."""
import copy,base64,io,unittest
from unittest.mock import patch
from PIL import Image
import hosted_native_complex_fallback as c
import hosted_cf_298_epoch as ep
from hosted_visual_worker import digest,canonical
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
from test_native_intake_batch import IntakeBatchTests

class RemainingTests(IntakeBatchTests):
    def test_expanded_exact_mixed_reference_wave(self):
        self.record(ep.CH,ep.VERSION,'scene-005')
        entries=[];targets={}
        for i,n in enumerate(('scene-005','scene-041')):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
            targets[n]={'candidate':fp,'image_sha256':detail['image']['sha256'],'spec_sha256':digest(canonical(detail['scene'])),'references':detail['reference_hashes']}
            _,att=self.meta(n);candidate=self.replacement(n)
            b=io.BytesIO();Image.new('RGB',(1344,768),(125+i,81,146)).save(b,'PNG');data=b.getvalue();candidate['png_base64']=base64.b64encode(data).decode();candidate['png_sha256']=digest(data);candidate['provenance']['generation_id']='native-sha256:'+digest(data)
            entries.append({'scene':n,'attestation':att,'upload':candidate})
        self.assertNotEqual(targets['scene-005']['references'],targets['scene-041']['references'])
        body={'confirm':True,'candidates':entries};before=self.q.ledger.read()[0]
        with patch.object(c,'TARGETS',{}),patch.object(c,'REMAINING_TARGETS',targets),patch.dict('os.environ',{c.REMAINING_FLAG:'0'}):
            self.assertEqual(self.client.post(self.url,json=body,headers=self.h).status_code,409)
            self.assertEqual(self.q.ledger.read()[0],before)
            with patch.dict('os.environ',{c.REMAINING_FLAG:'1'}):
                wrong=copy.deepcopy(body);wrong['candidates'][0]['upload']['provenance']['notes']='Incorrect reference provenance'
                self.assertEqual(self.client.post(self.url,json=wrong,headers=self.h).status_code,409)
                self.assertEqual(self.q.ledger.read()[0],before)
                result=self.client.post(self.url,json=body,headers=self.h);self.assertEqual(result.status_code,202,result.text)
                st=self.client.get(self.url).json();self.assertEqual(st['state'],'complete',st);self.assertEqual(len(st['completed']),2)
                after=self.q.ledger.read()[0];self.assertEqual(after['cloudflare_image_usage'],before['cloudflare_image_usage'])
                row=after['art_jobs'][ep.row_key()]
                for n in targets:
                    self.assertEqual(row['candidate_repairs'][n]['attempt'],1);self.assertNotIn(n,row['qa_scene_receipts'])
                    self.assertEqual(row['qa_rejected_history'][n][0]['review'],before['art_jobs'][ep.row_key()]['qa_scene_receipts'][n])
                self.assertEqual(self.client.post(self.url,json=body,headers=self.h).status_code,409)
                self.assertEqual(self.q.ledger.read()[0],after)

from test_cf_simple_view_diagnostic import ViewDiagnosticTests
from hosted_alt_candidate import context

class V3NativeTests(ViewDiagnosticTests):
    def test_actual_v3_reject_existing_native_attempt2(self):
        with self.mock_request():
            a=self.diag('scene-006');self.assertEqual(a.status_code,202,a.text)
        self.review('scene-006','reject')
        n='scene-006';base=f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/{n}';meta=self.client.get(base+'/receipt').json()
        body={'confirm':True,'candidate':meta['candidate'],'full_candidate':meta['full_candidate'],'image_sha256':meta['image_sha256'],'review_sha256':meta['receipt_sha256'],'registry_sha256':meta['registry_sha256']}
        before=self.q.ledger.read()[0]
        self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,409)
        a=self.client.post(base+'/manual-repair',json=body,headers=self.h);self.assertEqual(a.status_code,200,a.text);self.assertEqual(a.json()['attempt'],2)
        info=context(self.reader,ep.CH,ep.VERSION,n)[-1];bio=io.BytesIO();Image.new('RGB',(1344,768),(108,133,179)).save(bio,'PNG');data=bio.getvalue()
        notes='Synthetic exact original references. '+', '.join(f'{k}:{h}' for k,h in info['identity']['references'].items())
        candidate={'context':info['context'],'png_base64':base64.b64encode(data).decode(),'png_sha256':digest(data),'provenance':{'provider':'OpenAI ChatGPT','model':'imagegen','generation_id':'native-sha256:'+digest(data),'reference_conditioned':True,'notes':notes},'confirm':True}
        a=self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{n}/candidate',json=candidate,headers=self.h);self.assertEqual(a.status_code,200,a.text)
        after=self.q.ledger.read()[0];row=after['art_jobs'][ep.row_key()]
        self.assertEqual(after['cloudflare_image_usage'],before['cloudflare_image_usage']);self.assertEqual(row['candidate_repairs'][n]['attempt'],2);self.assertNotIn(n,row['qa_scene_receipts'])
        self.assertEqual(row['qa_rejected_history'][n][-1]['review'],before['art_jobs'][ep.row_key()]['qa_scene_receipts'][n])
        self.assertEqual(self.diag('scene-012').status_code,409)
