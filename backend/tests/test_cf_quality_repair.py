import contextlib,io,unittest
from unittest.mock import patch
from PIL import Image
from hosted_visual_worker import digest,canonical
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
import hosted_cf_quality_repair as repair
import hosted_cf_298_epoch as ep
import hosted_cloudflare_image as cf
import test_cf_298_epoch as fixture
import test_cf_forward_runner as fwd
class Common:
    def record(self,ch,v,scene='scene-001'):
        _,_,row,fp,detail,*_=partial_snapshot(self.reader,ch,v,scene)
        review_partial(self.reader,ch,v,scene,{'candidate':fp,'scene':scene,'image_sha256':detail['image']['sha256'],'decision':'reject','checks':[],'note':'Actual test image has an ungrounded modern object.'})
        row=self.q.ledger.read()[0]['art_jobs'][f'{ch}:{v}'];r=row['qa_scene_receipts'][scene]
        return {'confirm':True,'correction_reviewed':True,'candidate':fp,'image_sha256':detail['image']['sha256'],'review_sha256':digest(canonical(r)),'defect':'period_style','correction':'Remove modern objects; preserve historical timber hall.'}
    def patched_post(self,url,**kwargs):
        fields=dict(kwargs['files']);self.assertIn('ISOLATED REVIEWED VISUAL CORRECTION',fields['prompt'][1]);self.repair_calls+=1
        @contextlib.contextmanager
        def reply():
            b=io.BytesIO();Image.new('RGB',(1344,768),(199,90,30)).save(b,'PNG')
            class R:
                status_code=200;headers={'Content-Type':'image/png'}
                def iter_bytes(self,size):yield b.getvalue()
            yield R()
        return reply()
    def check_success(self,ch,v,body,meter=None):
        k=f'{ch}:{v}';before=self.q.ledger.read()[0];old=before['art_jobs'][k];res=repair.reserve(self.reader,ch,v,'scene-001',body,meter_post=meter)
        self.assertEqual(self.q.ledger.read()[0]['forward_plan_stage']['kind'],repair.MODE)
        self.assertEqual(repair.execute(res,post=self.patched_post)['state'],'private_candidate_verified')
        doc=self.q.ledger.read()[0];row=doc['art_jobs'][k];self.assertEqual(row['state'],'review_required');self.assertNotIn('forward_plan_stage',doc);self.assertEqual(row['candidate_batches'],old['candidate_batches']);self.assertEqual(row['qa_rejected_history']['scene-001'][0]['review'],old['qa_scene_receipts']['scene-001']);self.assertEqual(row['qa_rejected_history']['scene-001'][0]['candidate'],old['candidate_batches'][0]);self.assertNotIn('scene-001',row['qa_scene_receipts']);self.assertEqual(row['candidate_repairs']['scene-001']['attempt'],1);self.assertEqual(doc['cloudflare_image_usage']['scene_epoch_298'],before['cloudflare_image_usage']['scene_epoch_298']);self.assertEqual(doc['cloudflare_image_usage']['hold'],before['cloudflare_image_usage']['hold']);self.assertEqual(self.repair_calls,1);repair.execute(res,post=self.patched_post);self.assertEqual(self.repair_calls,1)
        with self.assertRaises(cf.Held):repair.reserve(self.reader,ch,v,'scene-001',body,meter_post=meter)
class Actual298(Common,unittest.TestCase):
    login=fixture.EpochTests.login;generate=fixture.EpochTests.generate;correct=fixture.EpochTests.correct;start=fixture.EpochTests.start
    def setUp(self):
        fixture.EpochTests.setUp(self);e=patch.dict('os.environ',{repair.FLAG:'1'});e.start();self.addCleanup(e.stop);self.repair_calls=0
        self.assertEqual(self.start().status_code,202)
    def test_actual_298_quality_repair(self):
        body=self.record(ep.CH,ep.VERSION);before=self.q.ledger.read()[0];url=f'/api/art/{ep.CH}/{ep.VERSION}/alternate/scene-001/repair-cloudflare'
        with patch.object(cf,'request',side_effect=lambda cfg,data,parts,post=None: repair.cf.normalize_provider_image(self.corrected_png())):
            r=self.client.post(url,json=body,headers=self.h)
        self.assertEqual(r.status_code,202,r.text);self.assertEqual(r.json()['qa_required'],True);doc=self.q.ledger.read()[0];row=doc['art_jobs'][ep.row_key()];self.assertEqual(row['state'],'review_required');self.assertEqual(row['candidate_batches'],before['art_jobs'][ep.row_key()]['candidate_batches']);self.assertEqual(row['candidate_repairs']['scene-001']['attempt'],1);self.assertNotIn('scene-001',row['qa_scene_receipts']);self.assertNotIn('forward_plan_stage',doc);self.assertEqual(self.client.post(url,json=body,headers=self.h).status_code,409)
    def corrected_png(self):
        b=io.BytesIO();Image.new('RGB',(1344,768),(199,90,30)).save(b,'PNG');self.repair_calls+=1;return b.getvalue()
class Generic(Common,unittest.TestCase):
    login=fwd.ForwardRunnerTests.login;grant=fwd.ForwardRunnerTests.grant
    def setUp(self):
        fwd.ForwardRunnerTests.setUp(self);e=patch.dict('os.environ',{repair.FLAG:'1'});e.start();self.addCleanup(e.stop);self.repair_calls=0
        g=self.grant();fwd.fc.run(self.reader,g,self.cfg,post=self.post,meter_post=self.meter);self.meter_count=2+len(self.calls)
        # Forward fixture uses synthetic abbreviated prior-reference receipt;
        # exact new-day reference verification is exercised by actual 298 test.
        e=patch.object(repair,'reference_proof',side_effect=lambda q,d,cfg,now:d['cloudflare_image_usage']['scene_epoch_298']['reference_proof']);e.start();self.addCleanup(e.stop)
        e=patch.object(cf.Config,'from_env',return_value=self.cfg);e.start();self.addCleanup(e.stop)
    def test_actual_generic_quality_repair(self):
        self.check_success(299,self.v,self.record(299,self.v),self.meter)
    def test_stale_meter_no_reserve(self):
        body=self.record(299,self.v);before=self.q.ledger.read()[0];self.meter_count-=1
        with self.assertRaises(cf.Held):repair.reserve(self.reader,299,self.v,'scene-001',body,meter_post=self.meter)
        self.assertEqual(self.q.ledger.read()[0],before);self.assertEqual(self.repair_calls,0)
    def test_archive_drift_after_reservation_no_dispatch(self):
        body=self.record(299,self.v);res=repair.reserve(self.reader,299,self.v,'scene-001',body,meter_post=self.meter);self.store.chapters['299']['archive']['manifest_hash']='f'*64
        self.assertEqual(repair.execute(res,post=self.patched_post)['state'],'repair_held');self.assertEqual(self.repair_calls,0);d=self.q.ledger.read()[0];self.assertEqual(d['cloudflare_image_usage']['attempts'][res['identity']]['status'],'reserved');self.assertEqual(d['forward_plan_stage']['identity'],res['identity'])
    def test_provider_429_no_replay_preserves_original(self):
        body=self.record(299,self.v);before=self.q.ledger.read()[0];res=repair.reserve(self.reader,299,self.v,'scene-001',body,meter_post=self.meter)
        @contextlib.contextmanager
        def denied(url,**kwargs):
            self.repair_calls+=1
            class R:
                status_code=429;headers={}
                def iter_bytes(self,size):yield b'private limit'
            yield R()
        self.assertEqual(repair.execute(res,post=denied)['state'],'repair_held');d=self.q.ledger.read()[0];self.assertEqual(d['forward_plan_stage']['repair_hold'],'cf_provider_rate_limited');self.assertEqual(d['art_jobs'][self.key299]['candidate_batches'],before['art_jobs'][self.key299]['candidate_batches']);repair.execute(res,post=denied);self.assertEqual(self.repair_calls,1)
if __name__=='__main__':unittest.main()
