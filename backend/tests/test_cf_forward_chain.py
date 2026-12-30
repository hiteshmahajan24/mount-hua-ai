"""Synthetic durable forward successor contract; no inference or live data."""
import copy,datetime,io,json,time,unittest
from contextlib import contextmanager
from unittest.mock import patch
from PIL import Image
from hosted_visual_worker import canonical,digest,PlannerCheckpoint
from hosted_catalog import encode
from hosted_visual_planner import RANGE_PROTOCOL_REVISION,compile_ranges,range_context
from hosted_semantic_art import semantic_scenes
from hosted_visual_qa import scene_fingerprint,CHECKS
from hosted_story_art import validate_manifest,asset_bytes
from hosted_forward_owner_plan import INDEPENDENT_298_MODE,POLICY,approved_chapter
from hosted_cf_298_epoch import legacy_digest,_proof
import hosted_cf_forward_chain as fc
import hosted_cloudflare_image as cf
import test_reference_registration as fixture
from test_whole_chapter_range_planner import rows,range_output

class ForwardContractTests(unittest.TestCase):
    login=fixture.RegistrationTests.login
    def setUp(self):
        fixture.RegistrationTests.setUp(self);self.now=time.time();self.today=cf.day(self.now);self.yesterday=cf.day(self.now-86400);self.cfg=cf.Config('a'*32,'fixture-synthetic-new-scoped-token',6000,self.today);self.env=patch.dict('os.environ',{fc.FLAG:'1'});self.env.start();self.addCleanup(self.env.stop);fp=cf.credential_fingerprint(self.q,self.cfg);acct=digest(self.cfg.account.encode());self.v='9'*32;self.key299=f'299:{self.v}';self.key298=f'298:{fixture.VERSION}';self.scenes=[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0001'}]
        raw=rows(1);blob=json.dumps(raw).encode();b=io.BytesIO();Image.new('RGB',(1344,768),(20,30,40)).save(b,'WEBP');self.img=b.getvalue();sha=digest(self.img);r298={'chapter':298,'version':fixture.VERSION,'job':'prior-job','art_revision':'8'*32,'cue_hash':digest(blob),'state':'complete','phase':'approved_in_drive','semantic_bound':True,'scene_mode':'semantic','done':1,'total':1,'scenes':self.scenes,'candidate_plan_hash':'b'*64,'alternate_intake':{'source':'owner_alternate_generation_v1'},'candidate_batches':[{'start':0,'end':1,'plan_hash':'b'*64}],'qa_publish_claim':{'candidate':'c'*64},'owner_plan_import':{'mode':INDEPENDENT_298_MODE,'state':'complete','scene_review_policy':POLICY,'historical_planner_receipt':{'outcome':'historical_opaque_not_reclassified'}}};r298['qa_scene_receipts']={'scene-001':{'scope':'exact_scene_qa_v1','scene':'scene-001','candidate':scene_fingerprint(r298,'scene-001'),'decision':'approve','image_sha256':sha,'checks':list(CHECKS)}};self.pointers['298']={'id':'art-298','version':fixture.VERSION,'revision':r298['art_revision']};m={'schema':1,'chapter':298,'audio_version':fixture.VERSION,'art_revision':r298['art_revision'],'final_cues_sha256':r298['cue_hash'],'approved':True,'scenes':[{**self.scenes[0],'image':{'mime':'image/webp','sha256':sha,'bytes':len(self.img),'width':1344,'height':768}}]};self.manifest=validate_manifest(m,298,fixture.VERSION,blob);self.verify_calls=0
        class Art:
            def read_asset(_,ch,v,rev,sid):return self.img
        self.art=Art()
        def publication(ch,v):self.verify_calls+=1;self.assertEqual(ch,298);self.assertEqual(v,fixture.VERSION);asset_bytes(self.art,self.manifest,'scene-001');return copy.deepcopy(self.manifest)
        self.verify=publication;self.source=rows(getattr(self,'source_count',4));self.blob299=json.dumps(self.source).encode();self.cuehash=digest(self.blob299);self.store.chapters['299']={'version':self.v,'archive':{'state':'verified','manifest_hash':'d'*64}};self.inputs._owner_cue_blob=lambda ch,v,r:(self.blob299,len(self.source));self.r299={'chapter':299,'version':self.v,'job':'new-art-job','art_revision':'9'*32,'cue_hash':self.cuehash,'cue_count':len(self.source),'state':'queued','phase':'planning_visual_evidence','done':0,'total':0,'scenes':[],'scene_mode':'pending_semantic','planner_attempted':True,'planner_attempt_count':1,'planner_protocol_revision':RANGE_PROTOCOL_REVISION}
        u={'account':acct,'hold':{'code':'cf_provider_denied','at':self.now-86400},'credential_diagnostic':{'status':'complete','http_status':401,'category':'cf_credential_unauthenticated_unverified'},'attempts':{'old':{'day':self.yesterday,'status':'failed'},'ref':{'day':self.today,'status':'complete','run':'1'*32,'neurons':776},'image':{'day':self.today,'status':'complete','run':'2'*32,'neurons':776}},'days':{self.today:1552},'runtime_preflights':{self.today:{'credential_fingerprint':fp,'state':'complete','day':self.today,'account':acct,'model':cf.MODEL,'catalog_http_status':200,'analytics_http_status':200,'recorded_count':0,'recorded_neurons_decimal':'0'}},'analytics_baselines':{self.today:{'day':self.today,'account':acct,'count':0,'neurons_micro':0,'budget':6000,'external_reserved_neurons':4000}},'analytics_reconciliations':{self.today:[]}};e={'mode':'cf_independent_298_epoch_v1','state':'complete','reason':'visual_qa_required','id':'e'*32,'chapter':298,'version':fixture.VERSION,'center':295,'day':self.today,'budget':6000,'art_revision':r298['art_revision'],'cue_hash':r298['cue_hash'],'plan_hash':r298['candidate_plan_hash'],'owner_plan_hash':'f'*64,'crop_scope':'d'*64,'total':1,'legacy_sha256':legacy_digest(u,self.today),'reference_proof':{'credential_fingerprint':fp,'preflight_sha256':digest(canonical(u['runtime_preflights'][self.today]))}};u['scene_epoch_298']=e;snap={'day':self.today,'account':acct,'count':2,'neurons_micro':222600000,'checked_at':self.now};u['analytics_reconciliations'][self.today]=[_proof(snap,cf.covered_receipts(u,self.today),u,self.cfg)]
        audio={'chapter':299,'job':self.v,'state':'complete','phase':'verified_in_drive','done':len(self.source),'total':len(self.source),'audio_checkpoints':{'context':{'plan_sha256':'a'*64,'manifest_sha256':'b'*64,'parts':[f'{i+1:064x}' for i in range((len(self.source)+3)//4)]},'receipts':{str(i):{'index':i,'request_sha256':f'{i+1:064x}','state':'verified','slots':[f'qwen-{j+1:04d}' for j in range(i*4,min(i*4+4,len(self.source)))],'sha256':f'{i+2:064x}','model_revision':'0c0e305'+'0'*33} for i in range((len(self.source)+3)//4)}}}
        def bind(d):d['cloudflare_image_usage']=u;d['art_jobs'][self.key298]=r298;d['art_jobs'][self.key299]=copy.deepcopy(self.r299);d['jobs']['299']=audio;d.pop('gpu_hold',None);return True,None
        self.q.ledger.mutate(bind);self.assertTrue(approved_chapter(self.q,self.q.ledger.read()[0],298,fixture.VERSION));idx=self.inputs.read('visual-inputs-v1','index-id');out=range_output(self.source,2)
        for s in out['scenes']:s['cast']=['baek_cheon'];s['characters'][0]['id']='baek_cheon'
        beats=compile_ranges(out,self.source,idx);cp=PlannerCheckpoint(self.q,self.mem,self.mem,self.inputs.key,self.r299,RANGE_PROTOCOL_REVISION);ctx=range_context(self.source,idx);cp.reserve(0,ctx);old_put=self.mem.put
        def put_tagged(oid,path):old_put(oid,path);self.mem.tags[oid]=1
        with patch.object(self.mem,'put',side_effect=put_tagged),patch('hosted_batch_recovery.record_gemini_success',create=True):cp.save(0,ctx,out,provider_verified=False)
        plan={'approved':True,'chapter':299,'version':self.v,'cue_hash':self.cuehash,'art_revision':self.r299['art_revision'],'origin':'automatic_validated_visual_draft','beats':beats};self.mem.seed('plan-299-fixture',encode('visual-plan-v1',plan,self.inputs.key));idx['plans'][self.key299]='plan-299-fixture';self.mem.seed('index-id',encode('visual-inputs-v1',idx,self.inputs.key));specs=semantic_scenes([b['cue'] for b in beats],beats);timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
        def bound(d):d['art_jobs'][self.key299].update(semantic_bound=True,scene_mode='semantic',total=len(specs),scenes=timings,phase='waiting_free_gpu');return True,None
        self.q.ledger.mutate(bound);self.crop={'baek_cheon':{'sha256':idx['refs']['baek_cheon']['sha256'],'box':[10,10,80,80]}};from dataclasses import replace;self.cfg=replace(self.cfg,face_crops=self.crop,crop_plan_hash='f'*64,crop_art_revision=r298['art_revision']);self.policy=fc.prepare_policy(self.reader,self.cfg,verified_free=True,source_consent=True,exclusive_today=True,reviewed_crop_profile=self.crop);self.assertTrue(fc.admit_policy(self.reader,self.cfg,self.policy));self.before=self.q.ledger.read()[0];self.meter_calls=[];self.meter_count=2
        @contextmanager
        def meter(**kwargs):
            self.meter_calls.append(kwargs);raw=json.dumps({'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[{'count':self.meter_count,'sum':{'totalNeurons':self.meter_count*111.3}}]}]}},'errors':None}).encode()
            class Reply:
                status_code=200
                def iter_bytes(_,size):yield raw
            yield Reply()
        self.meter=meter
    def grant(self):return fc.grant_next(self.reader,self.cfg,self.verify,meter_post=self.meter)
    def test_actual_dynamic_next_verified_manifest_and_exact_v4_checkpoint(self):
        g=self.grant();self.assertEqual(g['chapter'],299);self.assertEqual(g['version'],self.v);self.assertEqual(g['total'],2);self.assertEqual(g['state'],'authorized_not_started');self.assertEqual(g['audio']['audio_cue_count'],4);self.assertEqual(g['scene_selection'],{'scene-001':['baek_cheon'],'scene-002':['baek_cheon']});self.assertEqual(len(self.meter_calls),1);self.assertEqual(self.verify_calls,1);after=self.q.ledger.read()[0];self.assertEqual(after['cloudflare_image_usage']['scene_epoch_298'],self.before['cloudflare_image_usage']['scene_epoch_298']);self.assertEqual(after['art_jobs'],self.before['art_jobs']);self.assertEqual(after['cloudflare_image_usage']['attempts'],self.before['cloudflare_image_usage']['attempts']);self.assertEqual(after['cloudflare_image_usage']['days'],self.before['cloudflare_image_usage']['days']);self.assertEqual(after['cloudflare_image_usage']['forward_chain']['epochs']['299'],g)
        with self.assertRaises(cf.Held):self.grant()
        self.assertEqual(len(self.meter_calls),1);self.assertEqual(self.q.ledger.read()[0],after)
    def test_prior_qa_unverified_no_meter_or_grant(self):
        def op(d):d['art_jobs'][self.key298]['qa_scene_receipts']['scene-001']['decision']='reject';return True,None
        self.q.ledger.mutate(op);before=self.q.ledger.read()[0]
        with self.assertRaises(cf.Held):self.grant()
        self.assertEqual(self.meter_calls,[]);self.assertEqual(self.q.ledger.read()[0],before)
    def test_audio_checkpoint_and_uncertain_provider_hold(self):
        def op(d):d['jobs']['299']['audio_checkpoints']['receipts']['0']['slots'][0]='qwen-0004';return True,None
        self.q.ledger.mutate(op);before=self.q.ledger.read()[0]
        with self.assertRaises(cf.Held):self.grant()
        self.assertEqual(self.meter_calls,[]);self.assertEqual(self.q.ledger.read()[0],before)
        def uncertain(d):d['cloudflare_image_usage']['attempts']['image']['status']='storage_uncertain';return True,None
        self.q.ledger.mutate(uncertain)
        with self.assertRaises(cf.Held):self.grant()
        self.assertEqual(self.meter_calls,[])
    def test_meter_count_mismatch_no_grant(self):
        self.meter_count=1
        with self.assertRaises(cf.Held):self.grant()
        self.assertEqual(self.q.ledger.read()[0],self.before);self.assertEqual(len(self.meter_calls),1)
    def test_unknown_reference_crop_and_duplicate_scene(self):
        p={'baek_cheon':{'sha256':'1'*64,'box':[1,1,2,2]}}
        with self.assertRaises(cf.Held):fc.approved_crop_profile(self.inputs.read('visual-inputs-v1','index-id'),p,self.inputs._reference)
        chars=[{'id':str(i),'region':[0,0,1-i*.2,1]} for i in range(3)];profile={str(i):{'sha256':'a'*64,'box':[0,0,10,10]} for i in range(3)};self.assertEqual(fc.select_scene_crops([{'id':'scene-001','characters':chars}],profile),{'scene-001':['0']})
if __name__=='__main__':unittest.main()
