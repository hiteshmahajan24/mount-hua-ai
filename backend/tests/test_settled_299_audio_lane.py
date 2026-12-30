"""Actual owner review route + exact 42-candidate synthetic CF checkpoint/Colab claim.
No live API/GPU work. Existing Colab free+idle admission check is unchanged.
"""
import copy,types,unittest,time
from unittest.mock import patch
import hosted_cf_298_epoch as ep
import hosted_cloudflare_image as cf
from hosted_art_queue import independent_cf_audio_scope,cf_epoch_incomplete,INDEPENDENT_LANE_FLAG
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
from hosted_visual_worker import canonical,digest
import hosted_cf_quality_repair as repair
import test_independent_audio_lane as prior
import test_intentional_ambiguity_299 as owner

class ActualSettledClaim(unittest.TestCase):
    login=prior.IndependentLaneTests.login;generate=prior.IndependentLaneTests.generate;correct=prior.IndependentLaneTests.correct
    def setUp(self):
        prior.IndependentLaneTests.setUp(self)
        g=ep.start(self.reader,self.body);ep.run(self.reader,g)
        self.doc=self.q.ledger.read()[0];self.assertEqual(self.doc['cloudflare_image_usage']['scene_epoch_298']['state'],'complete');self.assertEqual(self.doc['art_jobs'][ep.row_key()]['done'],42)
    def test_exact_complete_before_publication_single_299_claim_qa_independent(self):
        self.assertTrue(cf_epoch_incomplete(self.doc,self.q));self.assertIsNotNone(independent_cf_audio_scope(self.doc,295))
        row=prior.claim(self.actual_broker);self.assertEqual(row['chapter'],299);self.assertTrue(row['independent_audio_lane']);self.assertIsNone(prior.claim(self.actual_broker))
        _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,'scene-001')
        review_partial(self.reader,ep.CH,ep.VERSION,'scene-001',{'candidate':fp,'scene':'scene-001','image_sha256':detail['image']['sha256'],'decision':'reject','checks':[],'note':'Actual synthetic visual defect for QA.'})
        d=self.q.ledger.read()[0];self.assertEqual(d['jobs']['299'],row);self.assertEqual(d['jobs']['300']['state'],'queued');self.assertEqual(d['art_jobs'][ep.row_key()]['qa_scene_receipts']['scene-001']['decision'],'reject');self.assertIsNone(prior.claim(self.actual_broker));self.assertEqual(len(self.sent),42)
        rejected=d['art_jobs'][ep.row_key()]['qa_scene_receipts']['scene-001'];body={'confirm':True,'correction_reviewed':True,'candidate':fp,'image_sha256':detail['image']['sha256'],'review_sha256':digest(canonical(rejected)),'defect':'period_style','correction':'Remove synthetic modern visual defect.'}
        with patch.dict('os.environ',{repair.FLAG:'1'}):
            self.assertFalse(repair.base_scope(self.reader,self.q,d,cf.Config.from_env(time.time()),d['cloudflare_image_usage']['scene_epoch_298'],time.time()))
            with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-001',body)
        self.assertEqual(self.q.ledger.read()[0],d);self.assertEqual(len(self.sent),42)
    def test_missing_unknown_or_repair_fence_never_claim(self):
        cases=[
            lambda d:d['art_jobs'][ep.row_key()]['candidate_batches'].pop(),
            lambda d:d['art_jobs'][ep.row_key()]['candidate_batches'][0].update(original_png_sha256='f'*64),
            lambda d:next(a for a in d['cloudflare_image_usage']['attempts'].values() if a.get('epoch')).update(status='storage_uncertain'),
            lambda d:d.update(forward_plan_stage={'kind':'cf_exact_epoch_quality_repair_v1'}),
            lambda d:d['art_jobs'][ep.row_key()].update(repair_pending={'scene-001':1}),
            lambda d:d['art_jobs'][ep.row_key()].update(qa_publish_claim={'candidate':'f'*64}),
            lambda d:d['cloudflare_image_usage'].update(active='f'*32),
            lambda d:d['art_jobs'][ep.row_key()].update(state='complete',phase='approved_in_drive'),
            lambda d:d['art_jobs'][ep.row_key()]['candidate_batches'].__setitem__(0,None),
        ]
        for fn in cases:
            with self.subTest(case=cases.index(fn)):
                x=copy.deepcopy(self.doc);fn(x);self.assertIsNone(independent_cf_audio_scope(x,295))
                if cases.index(fn)!=7:
                    def op(d):d.clear();d.update(x);return True,None
                    self.q.ledger.mutate(op);self.assertIsNone(prior.claim(self.actual_broker));self.assertEqual(self.q.ledger.read()[0]['jobs']['299']['state'],'queued')
        self.assertEqual(len(self.sent),42)

class ActualOwnerAdmission(unittest.TestCase):
    login=owner.IntentionalAmbiguityTests.login;submit=owner.IntentionalAmbiguityTests.submit
    def setUp(self):
        owner.IntentionalAmbiguityTests.setUp(self);self.env=patch.dict('os.environ',{INDEPENDENT_LANE_FLAG:'1'});self.env.start();self.addCleanup(self.env.stop);self.gate.stop();self.gate=patch('hosted_forward_owner_plan.approved_chapter',return_value=False);self.gate.start();self.addCleanup(self.gate.stop)
        now=time.time();today=cf.day(now);past=cf.day(now-86400);ph='a'*64;ownerph='b'*64;reg='c'*64;revision='d'*32;cue='e'*64;epoch='1'*32
        u={'hold':{'code':'cf_provider_denied','at':now-86400},'credential_diagnostic':{'status':'complete','http_status':401,'category':'cf_credential_unauthenticated_unverified'},'attempts':{'old':{'day':past,'status':'failed'}},'days':{today:42},'account':'f'*64}
        batches=[];scenes=[]
        for i in range(42):
            scene=f'scene-{i+1:03d}';run=f'{i+1:032x}';identity=f'{i+1:064x}';sha=f'{i+100:064x}';u['attempts'][identity]={'identity':identity,'run':run,'epoch':epoch,'status':'complete','day':today,'neurons':1,'chapter':298,'version':ep.VERSION,'art_revision':revision,'scene':scene,'model':cf.MODEL,'provider_media':{'converted_png_sha256':sha}};batches.append({'start':i,'end':i+1,'plan_hash':ph,'source':'owner_alternate_generation_v1','origin':{'generation_id':'client-'+run},'original_png_sha256':sha});scenes.append({'id':scene,'first_cue':f'cue-{i+1:04d}','last_cue':f'cue-{i+1:04d}'})
        u['scene_epoch_298']={'mode':ep.MODE,'id':epoch,'state':'complete','reason':'visual_qa_required','runner':'2'*32,'chapter':298,'version':ep.VERSION,'center':295,'day':today,'job':'exact-298','art_revision':revision,'cue_hash':cue,'plan_hash':ph,'owner_plan_hash':ownerph,'registry_sha256':reg,'legacy_sha256':ep.legacy_digest(u,today),'reference_proof':{'synthetic':True},'total':42}
        row={'chapter':298,'version':ep.VERSION,'job':'exact-298','art_revision':revision,'cue_hash':cue,'state':'review_required','phase':'awaiting_visual_QA','done':42,'total':42,'candidate_batches':batches,'scenes':scenes,'owner_plan_import':{'plan_sha256':ownerph}}
        def op(d):d['cloudflare_image_usage']=u;d['art_jobs'][ep.row_key()]=row;return True,None
        self.q.ledger.mutate(op);self.prior=self.q.ledger.read()[0]
    def test_actual_owner_route_complete_source_receipt_without_298_publication(self):
        c=self.client.get('/api/recovery/voice-review-299').json();self.assertTrue(c['write_eligible'],c);body={**self.payload,'ambiguity':self.ambiguity};self.assertEqual(self.submit('validate',body)['state'],'review_complete_validated');self.assertEqual(self.q.ledger.read()[0],self.prior)
        a=self.submit('admit',body);self.assertEqual(a['state'],'reviewed_receipt_admitted',a);d=self.q.ledger.read()[0];self.assertEqual(d['jobs']['299']['state'],'queued');self.assertEqual(d['art_jobs'],self.prior['art_jobs']);self.assertEqual(d['cloudflare_image_usage'],self.prior['cloudflare_image_usage']);out=self.reviewer.resolve(self.source,299);self.assertEqual(out['audit']['review_status'],'verified_owner_source_receipt');self.assertEqual(self.provider_calls,[])
if __name__=='__main__':unittest.main()
