"""Synthetic storage and source fixtures; actual deployed reader middleware and encryption methods."""
import ast,base64,copy,io,json,pathlib,sys,threading,types,unittest
from PIL import Image
from fastapi.testclient import TestClient
from hosted_reader import Config,create_app,hash_password,COOKIE
from hosted_catalog import encode,decode,MetadataPreconditionConflict
from hosted_visual_worker import ApprovedInputs,cipher,digest,canonical
from hosted_visual_qa import scene_fingerprint,CHECKS as QA_CHECKS
from hosted_forward_owner_plan import approved_chapter,FORWARD,PRIOR_VERSION,POLICY,MODE
from hosted_reference_registration import API,PAGE,CH,VERSION,CENTER,CHARACTER,OLD_IDS,CHECKS,KIND,registry_stage
from hosted_gpu_hold import safe_hold
from services.private_archive import ArchiveError
from hosted_art_queue import ArtQueue
# Actual repository imports are used in a full checkout. Sparse fixture only
# extracts the exact pure JobLedger and substitutes unrelated missing modules.
try:
    from hosted_render_jobs import JobLedger
except ImportError:
    source=pathlib.Path(__file__).resolve().parents[3]/'mh-manual-repair-src/backend/hosted_render_jobs.py'
    node=next(n for n in ast.parse(source.read_text()).body if isinstance(n,ast.ClassDef) and n.name=='JobLedger'); ns=dict(encode=encode,decode=decode,ArchiveError=ArchiveError,threading=threading);exec(compile(ast.Module(body=[node],type_ignores=[]),str(source),'exec'),ns);JobLedger=ns['JobLedger']
try:
    import hosted_batch_recovery
except ImportError:
    m=types.ModuleType('hosted_batch_recovery');m.readiness_probe_active=lambda doc,now:bool(doc.get('fixture_probe'));sys.modules['hosted_batch_recovery']=m
try:
    import hosted_visual_planner
except ImportError:
    m=types.ModuleType('hosted_visual_planner');m.PLANNER_PROTOCOL_REVISION='v2';m.EVIDENCE_PROTOCOL_REVISION='v3';sys.modules['hosted_visual_planner']=m
ORIGIN='https://fixture.invalid';KEY=b'k'*32

def png(i):
    p=io.BytesIO();Image.new('RGB',(160,160),(i,40,50)).save(p,format='PNG');return p.getvalue()
class Memory:
    def __init__(self):self.values={};self.tags={};self.puts=0;self.reserve_count=0;self.conflict=False;self.corrupt=False
    def seed(self,k,v):self.values[k]=v;self.tags[k]=1
    def read(self,k):return self.values[k],f'"{self.tags[k]}"'
    def replace(self,k,v,tag):
        if self.conflict and k=='index-id':raise MetadataPreconditionConflict('fixture conflict')
        if tag!=f'"{self.tags[k]}"':raise MetadataPreconditionConflict('stale fixture')
        self.values[k]=v;self.tags[k]+=1
    def reserve(self):self.reserve_count+=1;return f'new-object-{self.reserve_count}'
    def put(self,k,p):self.puts+=1;self.values[k]=b'wrong' if self.corrupt else p.read_bytes()
    def get(self,k,p):p.write_bytes(self.values[k])
class Store:
    def __init__(self):self.chapters={str(c):{'version':v,'archive':{'state':'verified'}} for c,v in [(296,PRIOR_VERSION),(297,FORWARD[297][0]),(298,VERSION)]}
    def catalog(self):return {'chapters':copy.deepcopy(self.chapters)}
    def progress(self):return {'current':str(CENTER)}
class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.mem=Memory();self.store=Store();self.oldrefs={};self.oldplans={};self.pointers={};jobs={};self.olddata={}
        for i,c in enumerate(sorted(OLD_IDS),1):
            b=png(i);oid=f'old-ref-{i}';rev=f'{i:032x}';self.mem.seed(oid,cipher(KEY,f'visual-reference-v1:{c}:{rev}',b));self.olddata[c]=b;self.oldrefs[c]={'id':oid,'revision':rev,'sha256':digest(b),'approved':True,'original':True}
        for c,v in [(296,PRIOR_VERSION),(297,FORWARD[297][0])]:
            rev=f'{c:032x}';self.oldplans[f'{c}:{v}']=f'plan-{c}';self.pointers[str(c)]={'id':f'art-{c}','version':v,'revision':rev};r={'chapter':c,'version':v,'job':f'job-{c}','art_revision':rev,'cue_hash':'a'*64,'candidate_plan_hash':'b'*64,'alternate_intake':{'source':'owner_alternate_generation_v1'},'state':'complete','phase':'approved_in_drive','done':1,'total':1,'scenes':[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0001'}],'candidate_batches':[{'start':0,'end':1,'plan_hash':'b'*64}],'owner_plan_import':{'mode':MODE,'state':'complete','scene_review_policy':POLICY},'qa_publish_claim':{'candidate':'c'*64},'planner_attempt_count':2,'planner_attempt_finished_at':1,'planner_attempted':True,'visual_input_error':'planner_provider_503'};r['qa_scene_receipts']={'scene-001':{'scope':'exact_scene_qa_v1','scene':'scene-001','candidate':scene_fingerprint(r,'scene-001'),'decision':'approve','image_sha256':'d'*64,'checks':list(QA_CHECKS)}};jobs[f'{c}:{v}']=r
        jobs[f'{CH}:{VERSION}']={'chapter':CH,'version':VERSION,'job':'job-298','art_revision':'8'*32,'cue_hash':'f'*64,'state':'queued','phase':'waiting_approved_visual_inputs','done':0,'scene_mode':'pending_semantic','planner_attempt_count':2,'planner_attempt_finished_at':1,'planner_attempted':True,'visual_input_error':'planner_provider_503'}
        self.oldindex={'schema':1,'refs':copy.deepcopy(self.oldrefs),'plans':copy.deepcopy(self.oldplans)}; self.mem.seed('index-id',encode('visual-inputs-v1',self.oldindex,KEY));self.doc={'schema':1,'jobs':{},'art_jobs':jobs,'gpu_hold':safe_hold('colab_allocate_failed_precondition',1,{'provider_status':'FAILED_PRECONDITION','provider_reason':'QUOTA_EXCEEDED_USAGE_TIME'})};self.mem.seed('jobs-id',encode('jobs',self.doc,KEY));self.q=ArtQueue(JobLedger(self.mem,KEY,'jobs-id'),self.store,clock=lambda:2,approved_art=lambda:self.pointers,window=lambda:range(295,303));self.archive=types.SimpleNamespace(center=lambda:CENTER);self.inputs=ApprovedInputs(self.mem,self.mem,KEY,'index-id',self.archive,self.store,queue=self.q);self.reader=types.SimpleNamespace(broker=types.SimpleNamespace(art_queue=self.q,visual_worker=types.SimpleNamespace(inputs=self.inputs)),archive=self.archive,store=self.store);self.config=Config(ORIGIN,hash_password('fixture-private-password',b'0'*16),b'y'*32);self.client=TestClient(create_app(self.config,self.reader),base_url=ORIGIN)
        self.assertTrue(approved_chapter(self.q,self.doc,296,PRIOR_VERSION));self.assertTrue(approved_chapter(self.q,self.doc,297,FORWARD[297][0]))
    def login(self):
        token,session=self.config.issue('session',600);self.client.cookies.set(COOKIE,token);return {'Origin':ORIGIN,'X-CSRF-Token':session['csrf']}
    def payload(self):
        ctx=self.client.get(API);self.assertEqual(ctx.status_code,200,ctx.text);d=ctx.json();self.assertTrue(d['write_eligible'],d);b=png(200);return {'confirm':True,'character':CHARACTER,'registry_sha256':d['registry_sha256'],'index_sha256':d['index_sha256'],'art_revision':d['art_revision'],'png_sha256':digest(b),'png_base64':base64.b64encode(b).decode(),'checks':sorted(CHECKS),'review_note':'Synthetic actual fixture visually checked for all six criteria.','provenance':{'source_kind':'official_webtoon_visual_traits','source_url':'https://www.webtoons.com/example/viewer?title_no=1&episode_no=2','source_traits':'Synthetic test fixture with no external requests.','provider':'synthetic fixture','model':'fixture original model','generation_id':'fixture-test-id','original_generated':True,'not_copied_panel':True}}
    def test_actual_owner_route_auth_and_add_only(self):
        self.assertEqual(self.client.get(PAGE).status_code,401);self.assertEqual(self.client.get(API).status_code,401);headers=self.login();p=self.payload();self.assertEqual(self.client.post(API,json=p).status_code,403);self.assertEqual(self.mem.puts,0);page=self.client.get(PAGE);self.assertEqual(page.status_code,200);self.assertIn('Original PNG',page.text);self.assertIn('no-store',page.headers['cache-control']);r=self.client.post(API,json=p,headers=headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['state'],'registered_verified');self.assertFalse(r.json()['provider_called']);self.assertFalse(r.json()['publication']);idx=self.inputs.read('visual-inputs-v1','index-id');self.assertEqual(idx['plans'],self.oldplans);self.assertEqual({c:idx['refs'][c] for c in OLD_IDS},self.oldrefs);self.assertEqual(self.inputs._reference(CHARACTER,idx['refs'][CHARACTER]),base64.b64decode(p['png_base64']));self.assertEqual(self.mem.puts,1);d=self.q.ledger.read()[0];self.assertEqual(d['art_jobs'],self.doc['art_jobs']);self.assertEqual(d['gpu_hold'],self.doc['gpu_hold']);self.assertTrue(approved_chapter(self.q,d,296,PRIOR_VERSION));self.assertTrue(approved_chapter(self.q,d,297,FORWARD[297][0]));self.assertFalse(registry_stage(d));self.assertEqual(self.client.post(API,json=p,headers=headers).status_code,409);self.assertEqual(self.mem.puts,1);self.assertEqual(self.client.get(API).json()['state'],'registered_verified')
    def test_bad_review_hash_duplicate_and_active(self):
        h=self.login();p=self.payload();
        for k,v in [('checks',['identity']),('png_sha256','0'*64),('registry_sha256','0'*64),('character','baek_cheon')]:self.assertEqual(self.client.post(API,json={**p,k:v},headers=h).status_code,409)
        b=next(iter(self.olddata.values()));self.assertEqual(self.client.post(API,json={**p,'png_sha256':digest(b),'png_base64':base64.b64encode(b).decode()},headers=h).status_code,409)
        def active(d):d['art_jobs'][f'{CH}:{VERSION}']['claim']='active';return True,None
        self.q.ledger.mutate(active);self.assertEqual(self.client.post(API,json=p,headers=h).status_code,409);self.assertEqual(self.mem.puts,0)
    def test_cas_conflict_preserves_old_and_fences(self):
        h=self.login();p=self.payload();self.mem.conflict=True;r=self.client.post(API,json=p,headers=h);self.assertEqual(r.status_code,409);self.assertEqual(self.inputs.read('visual-inputs-v1','index-id'),self.oldindex);d=self.q.ledger.read()[0];self.assertTrue(registry_stage(d));self.assertEqual(d['reference_registration']['state'],'reserved');self.assertEqual(self.client.get(API).json()['state'],'registration_unconfirmed');self.assertEqual(self.client.post(API,json=p,headers=h).status_code,409);self.assertEqual(self.mem.puts,1)
    def test_bad_encrypted_readback_preserves_old_and_fences(self):
        h=self.login();p=self.payload();self.mem.corrupt=True;r=self.client.post(API,json=p,headers=h);self.assertEqual(r.status_code,409);self.assertEqual(self.inputs.read('visual-inputs-v1','index-id'),self.oldindex);self.assertTrue(registry_stage(self.q.ledger.read()[0]));self.assertEqual(self.mem.puts,1)
    def test_existing_plan_and_prior_review_incomplete_block(self):
        h=self.login();p=self.payload();idx=copy.deepcopy(self.oldindex);idx['plans'][f'{CH}:{VERSION}']='existing';self.mem.seed('index-id',encode('visual-inputs-v1',idx,KEY));self.assertFalse(self.client.get(API).json()['write_eligible']);self.assertEqual(self.client.post(API,json=p,headers=h).status_code,409);self.mem.seed('index-id',encode('visual-inputs-v1',self.oldindex,KEY));
        def breakreview(d):d['art_jobs'][f'297:{FORWARD[297][0]}']['qa_scene_receipts']['scene-001']['decision']='reject';return True,None
        self.q.ledger.mutate(breakreview);self.assertEqual(self.client.post(API,json=p,headers=h).status_code,409);self.assertEqual(self.mem.puts,0)
    def test_opaque_298_reference_then_plan_gate_preserves_history(self):
        from unittest.mock import patch
        from hosted_story_art import ArtError
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        def opaque(d):
            r=d['art_jobs'][f'{CH}:{VERSION}'];r['planner_attempt_count']=1;r['visual_input_error']='planner_attempt_already_used';r.pop('planner_attempt_finished_at');return True,None
        self.q.ledger.mutate(opaque);historical=copy.deepcopy(self.q.ledger.read()[0]['art_jobs'][f'{CH}:{VERSION}']);h=self.login()
        with patch.object(self.inputs,'_owner_cue_blob',return_value=(b'[]',163)),patch('hosted_forward_owner_plan.verify_text_array',return_value='synthetic exact cue hash'):
            context=self.inputs.owner_import_context(CH,VERSION,CENTER,write_required=False)[-1];self.assertFalse(context['write_eligible']);self.assertFalse(context['write_conditions']['approved_lee_original_present'])
            self.assertEqual(self.client.post(API,json=self.payload(),headers=h).status_code,200)
            context=self.inputs.owner_import_context(CH,VERSION,CENTER,write_required=False)[-1];self.assertTrue(context['write_eligible'],context['write_conditions']);self.assertEqual(self.q.ledger.read()[0]['art_jobs'][f'{CH}:{VERSION}'],historical)
            body={k:context[k] for k in ('cue_hash','art_revision','registry_sha256','center')};body.update(planner_revision=PLANNER_PROTOCOL_REVISION,decisions=[])
            with patch('hosted_visual_planner.validate_import_decisions',return_value=[{'cast':['baek_cheon']}],create=True):
                with self.assertRaises(ArtError):self.inputs.import_owner_plan(CH,VERSION,body)
            self.assertEqual(self.inputs.read('visual-inputs-v1','index-id')['plans'],self.oldplans)
if __name__=='__main__':unittest.main()
