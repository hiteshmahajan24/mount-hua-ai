"""Actual authenticated route; synthetic image/usage only."""
import io,json,unittest
from contextlib import contextmanager
from unittest.mock import patch
from PIL import Image
import test_cf_reference_generation as base
from hosted_visual_worker import digest
import hosted_cloudflare_image as cf
import hosted_cf_reference_generation as ref

class QualityRevisionTests(unittest.TestCase):
    login=base.GenerationTest.login
    generate=base.GenerationTest.generate
    def setUp(self):
        base.GenerationTest.setUp(self);first=self.generate();self.assertEqual(first.status_code,200,first.text);self.assertEqual(first.json()['state'],'candidate_ready');self.first=first.json();self.old_png=self.png;self.before=self.q.ledger.read()[0];self.network.stop();raw=io.BytesIO();Image.new('RGB',(1344,768),(90,36,77)).save(raw,'PNG');self.revised_png=raw.getvalue();self.calls=[];self.reply=base.Reply(200,self.revised_png,'image/png');self.meter=base.Reply(200,json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[{'count':1,'sum':{'totalNeurons':111.304}}]}]}},'errors':None}).encode())
        @contextmanager
        def stream(method,url,**kw):
            self.calls.append((method,url))
            if url.endswith('/graphql'):yield self.meter
            elif '/ai/run/' in url:
                prompt=dict(kw['files'])['prompt'][1];self.assertIn('BUST',prompt);self.assertIn('indigo eyes',prompt);yield self.reply
            else:self.fail('unexpected request')
        m=patch.object(cf.httpx,'stream',side_effect=stream);m.start();self.addCleanup(m.stop)
        self.body={'confirm':True,'candidate_sha256':self.first['candidate_sha256'],'defects':['face_readability','style_detail'],'review_note':'Actual source reference has a tiny unreadable face and materially flat linework.','free_confirmed':True,'source_consent':True,'exclusive_today':True,'utc_day':self.today}
    def correct(self):return self.client.post(ref.PATH+'/quality-revision',json=self.body,headers=self.h)
    def test_exact_rejection_revision_preserves_first_candidate_and_requires_fresh_qa(self):
        self.assertEqual(self.client.post(ref.PATH+'/quality-revision',json={**self.body,'candidate_sha256':'f'*64},headers=self.h).status_code,409);self.assertEqual(self.calls,[])
        r=self.correct();self.assertEqual(r.status_code,200,r.text);d=r.json();self.assertEqual(d['state'],'candidate_ready');self.assertTrue(d['quality_revision']);self.assertEqual(d['initial_candidate_sha256'],self.first['candidate_sha256']);self.assertEqual(self.client.get(ref.PATH+'/candidate').content,self.revised_png);self.assertEqual(self.client.get(ref.PATH+'/initial-candidate').content,self.old_png);self.assertEqual(len(self.calls),2);self.assertEqual(self.correct().status_code,409);self.assertEqual(len(self.calls),2)
        old=self.before['cloudflare_image_usage'];now=self.q.ledger.read()[0]['cloudflare_image_usage'];self.assertEqual(now['hold'],old['hold']);self.assertEqual({k:v for k,v in now['reference_generation'].items() if k!='quality_revision'},old['reference_generation']);self.assertEqual(now['days'][self.today],old['days'][self.today]+d['reserved_neurons']);self.assertEqual(self.inputs.read('visual-inputs-v1','index-id'),self.oldindex)
        qa={'confirm':True,'candidate_sha256':self.first['candidate_sha256'],'checks':list(base.CHECKS),'review_note':'Actual old rejected image cannot be approved.'};self.assertEqual(self.client.post(ref.PATH+'/approve',json=qa,headers=self.h).status_code,409);qa['candidate_sha256']=d['candidate_sha256'];qa['review_note']='Actual synthetic corrected reference personally reviewed.';self.assertEqual(self.client.post(ref.PATH+'/approve',json=qa,headers=self.h).status_code,200)
    def test_duplicate_pixels_never_approved_or_retried(self):
        self.reply=base.Reply(200,self.old_png,'image/png');r=self.correct();self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['reason'],'cf_reference_quality_duplicate');self.assertEqual(self.client.get(ref.PATH+'/candidate').status_code,409);self.assertEqual(self.client.get(ref.PATH+'/initial-candidate').content,self.old_png);self.assertEqual(self.correct().status_code,409);self.assertEqual(len(self.calls),2)
    def test_meter_mismatch_no_new_request(self):
        self.meter=base.Reply(200,json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[]}]}},'errors':None}).encode());self.assertEqual(self.correct().status_code,409);self.assertEqual(len(self.calls),1);self.assertEqual(self.q.ledger.read()[0],self.before)
if __name__=='__main__':unittest.main()
