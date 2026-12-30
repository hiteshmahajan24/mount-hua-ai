"""Actual owner route, exact encrypted originals and deterministic pixel assembly."""
import io,unittest
from PIL import Image
from hosted_visual_worker import digest
import hosted_cf_reference_generation as ref
import hosted_cf_298_epoch as ep
from test_cf_reference_quality_revision import QualityRevisionTests
import test_cf_reference_generation as base

class CompositionTests(unittest.TestCase):
    login=QualityRevisionTests.login;generate=QualityRevisionTests.generate;correct=QualityRevisionTests.correct
    def setUp(self):
        QualityRevisionTests.setUp(self);r=self.correct();self.assertEqual(r.status_code,200,r.text);self.revised=r.json();self.before_sheet=self.q.ledger.read()[0];self.net_calls=len(self.calls)
    def test_exact_preview_pixels_and_receipt_reuse_no_provider(self):
        r=self.client.get(ref.PATH+'/composed-sheet');self.assertEqual(r.status_code,200,r.text[:100] if r.status_code!=200 else '');sha=digest(r.content);self.assertEqual(r.headers['X-Content-SHA256'],sha)
        im=Image.open(io.BytesIO(r.content));self.assertEqual(im.size,(1536,1024));self.assertEqual(im.getpixel((10,10)),(246,243,235));self.assertEqual(im.crop((40,128,980,896)).tobytes(),Image.open(io.BytesIO(self.revised_png)).crop((190,0,1130,768)).tobytes());self.assertEqual(im.crop((1040,128,1475,896)).tobytes(),Image.open(io.BytesIO(self.old_png)).crop((460,0,895,768)).tobytes());self.assertEqual(self.client.get(ref.PATH+'/composed-sheet').content,r.content)
        qa={'confirm':True,'candidate_sha256':sha,'checks':list(base.CHECKS),'review_note':'Actual complementary original views and all six checks passed.'};self.assertEqual(self.client.post(ref.PATH+'/approve-composed-sheet',json={**qa,'candidate_sha256':self.revised['candidate_sha256']},headers=self.h).status_code,409);self.assertEqual(self.client.post(ref.PATH+'/approve-composed-sheet',json={**qa,'checks':['identity']},headers=self.h).status_code,409);self.assertEqual(self.client.post(ref.PATH+'/approve-composed-sheet',json=qa).status_code,403)
        a=self.client.post(ref.PATH+'/approve-composed-sheet',json=qa,headers=self.h);self.assertEqual(a.status_code,200,a.text);self.assertEqual(a.json()['png_sha256'],sha);after=self.q.ledger.read()[0];reg=after['reference_registration'];self.assertEqual(reg['composition']['png_sha256'],sha);self.assertEqual(after['cloudflare_image_usage'],self.before_sheet['cloudflare_image_usage']);self.assertEqual(ep.registered_reference_sha(after,ref.selected_reference(after['cloudflare_image_usage']['reference_generation'])),sha);record=self.inputs.read('visual-inputs-v1','index-id')['refs']['lee_song_baek'];self.assertEqual(record['review']['composition'],reg['composition']);self.assertEqual(self.inputs._reference('lee_song_baek',record),r.content);self.assertEqual(self.client.get(ref.PATH+'/candidate').content,self.revised_png);self.assertEqual(self.client.get(ref.PATH+'/initial-candidate').content,self.old_png);self.assertEqual(self.client.post(ref.PATH+'/approve-composed-sheet',json=qa,headers=self.h).status_code,409);self.assertEqual(len(self.calls),self.net_calls)
    def test_provider_receipt_drift_fails_closed(self):
        def m(d):
            u=d['cloudflare_image_usage'];r=u['reference_generation']['quality_revision'];u['attempts'][r['identity']]['status']='failed';return True,None
        self.q.ledger.mutate(m);self.assertEqual(self.client.get(ref.PATH+'/composed-sheet').status_code,409);self.assertEqual(len(self.calls),self.net_calls)
if __name__=='__main__':unittest.main()
