"""Synthetic encrypted already-generated wave; zero provider generation."""
import base64,io,unittest,copy
from hosted_visual_worker import canonical
from hosted_catalog import encode
import hosted_cloudflare_image as cf
import hosted_cf_quality_repair as repair
import test_cf_298_epoch as epoch_fixture
from unittest.mock import patch
from PIL import Image
from services.private_archive import ArchiveError
from hosted_visual_worker import digest
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
import hosted_native_intake_batch as batch
import hosted_native_complex_fallback as complex
import hosted_cf_298_epoch as ep
import test_native_complex_fallback as fixture

class IntakeBatchTests(unittest.TestCase):
    login=fixture.ComplexNativeTests.login;generate=fixture.ComplexNativeTests.generate;correct=fixture.ComplexNativeTests.correct;start=fixture.ComplexNativeTests.start;record=fixture.ComplexNativeTests.record;mint=fixture.ComplexNativeTests.mint;meta=fixture.ComplexNativeTests.meta;replacement=fixture.ComplexNativeTests.replacement
    def setUp(self):
        epoch_fixture.EpochTests.setUp(self)
        index=self.inputs.read('visual-inputs-v1',self.inputs.index);oid=index['plans'][ep.row_key()];plan=self.inputs.read('visual-plan-v1',oid)
        for b in plan['beats']:
            if b['seed'] in {15,16,20,23,41,42}:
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
        for n in ('scene-015','scene-016','scene-023','scene-041'):self.record(ep.CH,ep.VERSION,n)
        targets={}
        for n in ('scene-015','scene-016','scene-023','scene-041'):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n);targets[n]={'candidate':fp,'image_sha256':detail['image']['sha256'],'spec_sha256':digest(canonical(detail['scene']))}
        e=patch.object(complex,'TARGETS',targets);e.start();self.addCleanup(e.stop)
        e=patch.object(complex,'REFS',detail['reference_hashes']);e.start();self.addCleanup(e.stop)
        e=patch.dict('os.environ',{complex.FLAG:'1'});e.start();self.addCleanup(e.stop)
        e=patch.object(batch,'REFS',complex.REFS);e.start();self.addCleanup(e.stop)
        e=patch.dict('os.environ',{batch.FLAG:'1'});e.start();self.addCleanup(e.stop)
        self.url=f'/api/art/{ep.CH}/{ep.VERSION}/alternate/native-intake-batch'
        self.entries=[]
        for i,n in enumerate(('scene-041','scene-023')):
            _,a=self.meta(n);candidate=self.replacement(n);b=io.BytesIO();Image.new('RGB',(1344,768),(80+i,100,170)).save(b,'PNG');data=b.getvalue();candidate['png_base64']=base64.b64encode(data).decode();candidate['png_sha256']=digest(data);candidate['provenance']['generation_id']='native-sha256:'+digest(data);self.entries.append({'scene':n,'attestation':a,'upload':candidate})
        self.wave={'confirm':True,'candidates':self.entries}
    def test_three_files_and_unreviewed_siblings_block_next_class(self):
        n='scene-015';_,att=self.meta(n);candidate=self.replacement(n);b=io.BytesIO();Image.new('RGB',(1344,768),(95,100,170)).save(b,'PNG');data=b.getvalue();candidate['png_base64']=base64.b64encode(data).decode();candidate['png_sha256']=digest(data);candidate['provenance']['generation_id']='native-sha256:'+digest(data)
        wave={'confirm':True,'candidates':self.entries+[{'scene':n,'attestation':att,'upload':candidate}]}
        result=self.client.post(self.url,json=wave,headers=self.h);self.assertEqual(result.status_code,202,result.text)
        st=self.client.get(self.url).json();self.assertEqual(st['state'],'complete',st);self.assertEqual(len(st['completed']),3)
        base,body=self.meta('scene-016');self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,409)
        for n in ('scene-041','scene-023','scene-015'):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
            review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic stored native candidate individually reviewed.'})
        base,body=self.meta('scene-016');self.assertEqual(self.client.post(base+'/manual-repair-complex',json=body,headers=self.h).status_code,200)
    def test_actual_owner_route_two_serial_native_images_and_individual_qa(self):
        before=self.q.ledger.read()[0]
        self.assertEqual(self.client.post(self.url,json=self.wave).status_code,403)
        page=self.client.get(f'/native-intake-batch/{ep.CH}/{ep.VERSION}');self.assertEqual(page.status_code,200,page.text);self.assertIn('Authorize one bounded intake wave',page.text)
        st=self.client.get(self.url).json();self.assertEqual(st['state'],'no_batch')
        response=self.client.post(self.url,json=self.wave,headers=self.h);self.assertEqual(response.status_code,202,response.text);self.assertFalse(response.json()['provider_called'])
        st=self.client.get(self.url).json();self.assertEqual(st['state'],'complete',st);self.assertEqual(set(st['completed']),{'scene-023','scene-041'})
        d=self.q.ledger.read()[0];row=d['art_jobs'][ep.row_key()];self.assertNotIn('forward_plan_stage',d);self.assertEqual(row['candidate_batches'],before['art_jobs'][ep.row_key()]['candidate_batches']);self.assertEqual(d['cloudflare_image_usage'],before['cloudflare_image_usage']);self.assertEqual(self.repair_calls,3)
        for n in ('scene-023','scene-041'):
            self.assertEqual(row['candidate_repairs'][n]['attempt'],1);self.assertNotIn(n,row['qa_scene_receipts']);self.assertEqual(row['qa_rejected_history'][n][-1]['review'],before['art_jobs'][ep.row_key()]['qa_scene_receipts'][n])
        self.assertEqual(self.client.post(self.url,json=self.wave,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],d)
        # No class wave/direct grant until both actual current QA receipts.
        for n in ('scene-023','scene-041'):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,n)
            review_partial(self.reader,ep.CH,ep.VERSION,n,{'candidate':fp,'scene':n,'image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic stored native candidate independently reviewed.'})
        self.assertTrue(all(self.q.ledger.read()[0]['art_jobs'][ep.row_key()]['qa_scene_receipts'][n]['decision']=='approve' for n in ('scene-023','scene-041')))
    def test_invalid_member_never_reserves_and_ambiguous_second_preserves_first(self):
        before=self.q.ledger.read()[0];bad={'confirm':True,'candidates':[self.entries[0],{**self.entries[1],'upload':{**self.entries[1]['upload'],'png_sha256':'f'*64}}]}
        self.assertEqual(self.client.post(self.url,json=bad,headers=self.h).status_code,409);self.assertEqual(self.q.ledger.read()[0],before)
        storage=self.reader.broker.visual_worker.storage;orig=storage.upload;calls=[]
        def fail_second(*args):
            calls.append(1);orig(*args)
            if len(calls)==2:raise ArchiveError('synthetic second write acknowledgement lost')
        with patch.object(storage,'upload',side_effect=fail_second):
            result=self.client.post(self.url,json=self.wave,headers=self.h);self.assertEqual(result.status_code,202,result.text)
        st=self.client.get(self.url).json();self.assertEqual(st['state'],'held',st);self.assertEqual(set(st['completed']),{'scene-041'});self.assertEqual(st['held_scene'],'scene-023')
        d=self.q.ledger.read()[0];row=d['art_jobs'][ep.row_key()];self.assertEqual(row['candidate_repairs']['scene-041']['attempt'],1);self.assertEqual(row['candidate_upload']['scene'],'scene-023');self.assertEqual(d['forward_plan_stage']['scene'],'scene-023');self.assertEqual(d['cloudflare_image_usage'],before['cloudflare_image_usage'])
        with patch.object(storage,'upload',side_effect=AssertionError('never replay unknown storage')):
            self.assertEqual(self.client.post(self.url,json=self.wave,headers=self.h).status_code,409)
            self.assertEqual(self.client.post(f'/api/art/{ep.CH}/{ep.VERSION}/alternate/scene-023/candidate',json=self.entries[1]['upload'],headers=self.h).status_code,409)
        self.assertEqual(self.q.ledger.read()[0],d);self.assertEqual(len(calls),2)
