"""Exact actual encrypted candidate fallback after one CF correction QA rejection.
All generation and provider calls are synthetic fixtures; no production state.
"""
import base64,copy,io,time,unittest
from services.private_archive import ArchiveError
from PIL import Image
from unittest.mock import patch
from hosted_visual_qa import partial_snapshot,review_partial,authoritative_scene_receipt
from hosted_alt_candidate import context
from hosted_visual_worker import digest,canonical
from hosted_native_fallback import MODE
import hosted_cf_298_epoch as ep
import hosted_cf_quality_repair as repair
import test_cf_quality_repair as fixture

SCENE='scene-001'
def png(color):
    b=io.BytesIO();Image.new('RGB',(1344,768),color).save(b,'PNG');return b.getvalue()

class NativeFallbackTests(unittest.TestCase):
    login=fixture.Actual298.login;generate=fixture.Actual298.generate;correct=fixture.Actual298.correct;start=fixture.Actual298.start;record=fixture.Actual298.record;patched_post=fixture.Actual298.patched_post
    def setUp(self):
        fixture.Actual298.setUp(self);body=self.record(ep.CH,ep.VERSION);r=repair.reserve(self.reader,ep.CH,ep.VERSION,SCENE,body);self.assertEqual(repair.execute(r,post=self.patched_post)['state'],'private_candidate_verified')
        self.assertEqual(self.repair_calls,1);self.record(ep.CH,ep.VERSION)
        stamp=time.time()
        def hold(d):d['gpu_hold']={'code':'colab_allocate_unknown','provider_status':'UNKNOWN','at':stamp};d['jobs']['299']={'chapter':299,'job':'e'*32,'state':'failed','phase':'Allocating free T4 GPU','failure_code':'colab_allocate_unknown','provider_status':'UNKNOWN','updated':stamp};return True,None
        self.q.ledger.mutate(hold);self.url=f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/{SCENE}/manual-repair';self.upload_url=f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{SCENE}/candidate';self.key=ep.row_key()
        meta=self.client.get(self.url.replace('/manual-repair','/receipt')).json();self.assertEqual(meta['receipt']['decision'],'reject');self.body_native={'confirm':True,'candidate':meta['candidate'],'full_candidate':meta['full_candidate'],'image_sha256':meta['image_sha256'],'review_sha256':meta['receipt_sha256'],'registry_sha256':meta['registry_sha256']};self.before=self.q.ledger.read()[0]
    def queue(self,body=None):return self.client.post(self.url,json=self.body_native if body is None else body,headers=self.h)
    def exact_sibling(self):
        _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,'scene-002')
        return {'candidate':fp,'scene':'scene-002','image_sha256':detail['image']['sha256'],'decision':'reject','checks':[],'note':'Actual synthetic sibling observation'}
    def candidate(self):
        info=context(self.reader,ep.CH,ep.VERSION,SCENE)[-1];data=png((80,100,170));refs=info['identity']['references'];notes='Exact synthetic fixture native reference use. '+', '.join(f'{k}:{h}' for k,h in refs.items())
        return {'context':info['context'],'png_base64':base64.b64encode(data).decode(),'png_sha256':digest(data),'provenance':{'provider':'OpenAI ChatGPT','model':'imagegen','generation_id':'native-sha256:'+digest(data),'reference_conditioned':True,'notes':notes},'confirm':True}
    def test_actual_route_one_native_attempt2_preserves_all_prior_and_requires_qa(self):
        d=self.queue();self.assertEqual(d.status_code,200,d.text);self.assertEqual(d.json()['attempt'],2);self.assertTrue(d.json()['manual_only']);q=self.q.ledger.read()[0];row=q['art_jobs'][self.key];self.assertEqual(row['repair_pending'],{SCENE:2});self.assertEqual(q['forward_plan_stage']['kind'],MODE);self.assertEqual(row['candidate_batches'],self.before['art_jobs'][self.key]['candidate_batches']);self.assertEqual(row['qa_rejected_history'][SCENE][-1]['candidate'],self.before['art_jobs'][self.key]['candidate_repairs'][SCENE]);self.assertEqual(row['qa_rejected_history'][SCENE][-1]['review'],self.before['art_jobs'][self.key]['qa_scene_receipts'][SCENE]);self.assertEqual(q['cloudflare_image_usage'],self.before['cloudflare_image_usage'])
        sibling=self.exact_sibling()
        self.assertEqual(self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/review-scene/scene-002',json=sibling,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],q)
        body=self.candidate();bad={**body,'provenance':{**body['provenance'],'provider':'Cloudflare Workers AI'}};self.assertEqual(self.client.post(self.upload_url,json=bad,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],q);bad={**body,'provenance':{**body['provenance'],'notes':'Missing exact approved reference hash'}};self.assertEqual(self.client.post(self.upload_url,json=bad,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],q)
        r=self.client.post(self.upload_url,json=body,headers=self.h);self.assertEqual(r.status_code,200,r.text);out=r.json();self.assertTrue(out['qa_required']);self.assertFalse(out['published']);d=self.q.ledger.read()[0];row=d['art_jobs'][self.key];self.assertNotIn('forward_plan_stage',d);self.assertEqual(row['state'],'review_required');self.assertEqual(row['candidate_repairs'][SCENE]['attempt'],2);self.assertEqual(row['candidate_batches'],self.before['art_jobs'][self.key]['candidate_batches']);self.assertNotIn(SCENE,row['qa_scene_receipts']);self.assertEqual(row['qa_rejected_history'][SCENE][-1]['candidate'],self.before['art_jobs'][self.key]['candidate_repairs'][SCENE]);self.assertEqual(d['cloudflare_image_usage'],self.before['cloudflare_image_usage']);self.assertEqual(d['gpu_hold'],self.before['gpu_hold']);self.assertEqual(d['jobs'],self.before['jobs']);self.assertEqual(self.repair_calls,1);self.assertEqual(len(self.sent),42);self.assertEqual(self.queue().status_code,409);self.assertEqual(self.client.post(self.upload_url,json=body,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],d)
    def test_uncertain_upload_exact_readback_only_never_rewrite(self):
        self.assertEqual(self.queue().status_code,200);b=self.candidate();storage=self.reader.broker.visual_worker.storage;orig=storage.upload
        def lost_ack(*args):orig(*args);raise ArchiveError('synthetic write acknowledgement lost')
        with patch.object(storage,'upload',side_effect=lost_ack) as write:
            self.assertEqual(self.client.post(self.upload_url,json=b,headers=self.h).status_code,409);self.assertEqual(write.call_count,1)
        pending=self.q.ledger.read()[0];self.assertEqual(pending['forward_plan_stage']['kind'],MODE);self.assertEqual(pending['art_jobs'][self.key]['candidate_upload']['repair'],2)
        with patch.object(storage,'upload',side_effect=AssertionError('repeat encrypted write forbidden')) as write:
            result=self.client.post(self.upload_url,json=b,headers=self.h);self.assertEqual(result.status_code,200,result.text);write.assert_not_called()
        d=self.q.ledger.read()[0];self.assertNotIn('forward_plan_stage',d);self.assertEqual(d['art_jobs'][self.key]['candidate_repairs'][SCENE]['attempt'],2);self.assertEqual(d['gpu_hold'],self.before['gpu_hold'])
    def test_stale_unknown_or_unreviewed_never_queue(self):
        for k in ('candidate','full_candidate','image_sha256','review_sha256','registry_sha256'):
            b={**self.body_native,k:'f'*64};self.assertEqual(self.queue(b).status_code,409);self.assertEqual(self.q.ledger.read()[0],self.before)
        def drift(d):
            a=next(x for x in d['cloudflare_image_usage']['attempts'].values() if x.get('kind')=='cf_exact_epoch_quality_repair_v1');a['status']='storage_uncertain';return True,None
        self.q.ledger.mutate(drift);before=self.q.ledger.read()[0];self.assertEqual(self.queue().status_code,409);self.assertEqual(self.q.ledger.read()[0],before)
if __name__=='__main__':unittest.main()
