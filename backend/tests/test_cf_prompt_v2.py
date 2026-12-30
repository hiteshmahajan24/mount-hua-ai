"""Versioned grounded prompt assembly, static test only plus synthetic encrypted CF correction."""
import io,copy,unittest
from unittest.mock import patch
from PIL import Image
from hosted_visual_worker import digest,canonical
from hosted_visual_qa import partial_snapshot,review_partial,reopen_partial,CHECKS
import hosted_cloudflare_image as cf
import hosted_cf_quality_repair as repair
import hosted_cf_298_epoch as ep
import test_cf_quality_repair as prior

def png(color,size=(780,560)):
    b=io.BytesIO();Image.new('RGB',size,color).save(b,'PNG');return b.getvalue()
class PromptContracts(unittest.TestCase):
    def fixture(self):
        spec={'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0002','prompt':cf.V2_EXACT_DRAFT_PREFIX+'Actor One climbs the timber steps toward Actor Two standing opposite, sword fully sheathed. Preserve the source hair ribbons.','negative':'no modern lights, extra blades, invented wounds, text','characters':[{'id':'one','region':[.04,.04,.48,.96]},{'id':'two','region':[.52,.04,.96,.96]}],'seed':318}
        refs={'one':png('red'),'two':png('blue')};crops={k:{'sha256':digest(b),'box':[50,50,340,410]} for k,b in refs.items()};parts=cf.reference_inputs(spec,refs,crops);state={'location':'period timber hall','cast':['one','two'],'action':'approach stair and waiting actor','memory':'present','emotion':'calm'};evidence=[{'semantic':state,'text':'Private exact source not sent to image model','speaker':'private'}]*2;return spec,parts,evidence
    def test_v2_exact_multi_ref_roles_and_source_preserving_prompt(self):
        spec,parts,ev=self.fixture();old=cf.fields(spec,parts,ev);new=cf.fields(spec,parts,ev,revision=cf.PROMPT_REVISION_V2)
        self.assertEqual(set(new),{'prompt','width','height','seed'});self.assertEqual(new['width'],'1344');self.assertEqual(new['height'],'768');self.assertEqual(new['seed'],'318');p=new['prompt']
        self.assertIn('Exactly 2 distinct named actors',p.splitlines()[0]);self.assertIn('Actor A = One (one), image 0 / input_image_0',p.splitlines()[1]);self.assertIn('screen-left',p.splitlines()[1]);self.assertIn('image 2 / input_image_2',p.splitlines()[1].lower());self.assertIn('SAME actor A',p.splitlines()[1]);self.assertIn('Actor B = Two (two), image 1 / input_image_1',p.splitlines()[2]);self.assertIn('screen-right',p.splitlines()[2]);self.assertIn('input_image_3',p.splitlines()[2]);self.assertIn('SAME actor B',p.splitlines()[2]);self.assertIn('Actor One climbs the timber steps toward Actor Two standing opposite, sword fully sheathed. Preserve the source hair ribbons.',p);self.assertIn(spec['negative'],p);self.assertNotIn('Private exact source',p);self.assertNotIn(cf.V2_EXACT_DRAFT_PREFIX,p)
        self.assertEqual(cf.fields(spec,parts,ev,revision=cf.PROMPT_REVISION),old)
    def test_fail_closed_missing_or_mixed_reference_or_cue_drift(self):
        spec,parts,ev=self.fixture()
        wrong=copy.deepcopy(parts);wrong[2]['original']=wrong[1]['original']
        dup=copy.deepcopy(parts);dup[1]['original']=dup[0]['original']
        malformed=copy.deepcopy(parts);malformed[0]['region']=[0.,0.,1.,1.]
        for bad in [parts[1:],wrong,dup,malformed,[*parts,parts[0]]]:
            with self.assertRaises(cf.Held):cf.fields(spec,bad,ev,revision=cf.PROMPT_REVISION_V2)
        with self.assertRaises(cf.Held):cf.fields(spec,parts,[ev[0],{'semantic':{**ev[0]['semantic'],'action':'different'}}],revision=cf.PROMPT_REVISION_V2)
    def test_zero_actor_does_not_invent_named_reference(self):
        spec,_,ev=self.fixture();spec={**spec,'characters':[],'prompt':'Anonymous figures cheering, backs visible.'};ev=[{'semantic':{**ev[0]['semantic'],'cast':[],'action':'audience cheers'}}];d=cf.fields(spec,[],ev,revision=cf.PROMPT_REVISION_V2);self.assertIn('Zero named actors',d['prompt']);self.assertNotIn('Actor A =',d['prompt'])
class ActualCorrectionV2(unittest.TestCase):
    login=prior.Actual298.login;generate=prior.Actual298.generate;correct=prior.Actual298.correct;start=prior.Actual298.start;record=prior.Actual298.record;patched_post=prior.Actual298.patched_post
    def setUp(self):prior.Actual298.setUp(self)
    def test_v2_correction_exact_pilot_qa_gate_preserves_old_receipt(self):
        bodies={n:self.record(ep.CH,ep.VERSION,n) for n in ('scene-001','scene-002','scene-003')};before=self.q.ledger.read()[0]
        import contextlib
        def image_post(url,**kwargs):
            self.repair_calls+=1;self.count+=1
            @contextlib.contextmanager
            def response():
                b=io.BytesIO();Image.new('RGB',(1344,768),(190+self.repair_calls,90,30)).save(b,'PNG')
                class R:
                    status_code=200;headers={'Content-Type':'image/png'}
                    def iter_bytes(self,size):yield b.getvalue()
                yield R()
            return response()
        def approve(scene):
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,scene)
            review_partial(self.reader,ep.CH,ep.VERSION,scene,{'candidate':fp,'scene':scene,'image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic corrected scene independently visually inspected.'})
        with patch.dict('os.environ',{cf.PROMPT_V2_FLAG:'1',repair.V2_PILOT_FLAG:'["scene-001","scene-002"]'}):
            with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-003',bodies['scene-003'])
            self.assertEqual(self.q.ledger.read()[0],before)
            res=repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-001',bodies['scene-001'])
            data=res['data'];self.assertTrue(data['prompt'].startswith('ISOLATED REVIEWED VISUAL CORRECTION'));self.assertIn('Exactly 1 distinct named actors',data['prompt']);self.assertEqual(set(data),{'prompt','width','height','seed'});d=self.q.ledger.read()[0];a=d['cloudflare_image_usage']['attempts'][res['identity']];self.assertEqual(a['prompt_revision'],cf.PROMPT_REVISION_V2);self.assertEqual(a['prompt_sha256'],digest(data['prompt'].encode()));self.assertEqual(a['references'],cf.reference_receipt(res['parts']));pilot=d['cloudflare_image_usage']['quality_prompt_pilots'][res['epoch']['id']];self.assertEqual(pilot['scenes'],['scene-001','scene-002']);self.assertNotIn('approval_proof',pilot)
            result=repair.execute(res,post=image_post);self.assertEqual(result['state'],'private_candidate_verified');after=self.q.ledger.read()[0];row=after['art_jobs'][ep.row_key()];self.assertEqual(row['candidate_batches'],before['art_jobs'][ep.row_key()]['candidate_batches']);self.assertNotIn('scene-001',row['qa_scene_receipts']);self.assertIn(cf.PROMPT_REVISION_V2,row['candidate_repairs']['scene-001']['receipt']['origin']['notes']);self.assertEqual(after['cloudflare_image_usage']['scene_epoch_298'],before['cloudflare_image_usage']['scene_epoch_298'])
            with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-003',bodies['scene-003'])
            with patch.dict('os.environ',{cf.PROMPT_V2_FLAG:'0'}):
                with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-002',bodies['scene-002'])
            approve('scene-001');res2=repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-002',bodies['scene-002']);self.assertEqual(repair.execute(res2,post=image_post)['state'],'private_candidate_verified')
            with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-003',bodies['scene-003'])
            approve('scene-002');approved=self.q.ledger.read()[0]
            _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,'scene-002')
            reopen_partial(self.reader,ep.CH,ep.VERSION,'scene-002',{'candidate':fp,'scene':'scene-002','image_sha256':detail['image']['sha256'],'reason':'Actual synthetic later visible identity problem.','confirm':True})
            with self.assertRaises(cf.Held):repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-003',bodies['scene-003'])
            # Separate synthetic success branch from the earlier exact approved
            # fixture snapshot; production never undoes a real rejection.
            def restore_fixture(d):d.clear();d.update(copy.deepcopy(approved));return True,None
            self.q.ledger.mutate(restore_fixture)
            res3=repair.reserve(self.reader,ep.CH,ep.VERSION,'scene-003',bodies['scene-003']);final=self.q.ledger.read()[0];proof=final['cloudflare_image_usage']['quality_prompt_pilots'][res3['epoch']['id']]['approval_proof'];self.assertEqual(set(proof),{'scene-001','scene-002'});self.assertEqual(self.repair_calls,2);self.assertEqual(len(self.sent),42);self.assertEqual(final['art_jobs'][ep.row_key()]['candidate_batches'],before['art_jobs'][ep.row_key()]['candidate_batches'])
if __name__=='__main__':unittest.main()
