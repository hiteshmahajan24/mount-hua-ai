"""Exact private manual scene repair route; fixture-only encrypted storage and no provider."""
import base64,copy,io,json,tempfile,unittest
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from fastapi import FastAPI,Request
from fastapi.responses import Response
from fastapi.testclient import TestClient
from hosted_catalog import encode,decode,MetadataPreconditionConflict
from hosted_render_jobs import JobLedger
from hosted_art_queue import ArtQueue
from hosted_visual_worker import ApprovedInputs,CandidateStore,canonical,digest,cipher
from hosted_semantic_art import semantic_scenes
from hosted_alt_candidate import MODE,plan_hash,request_for,make_bundle,upload
from hosted_visual_qa import install,partial_snapshot,signature,CHECKS
from services.private_archive import ArchiveMissing

CH=296;V='a'*32;REV='b'*32;KEY=b'c'*32;SCENE='scene-002';TARGET=f'/api/art/{CH}/{V}/review-scene/{SCENE}'

def png(color):
 b=io.BytesIO();Image.new('RGB',(1344,768),color).save(b,format='PNG');return b.getvalue()

class Objects:
 def __init__(self):self.values={};self.tags={};self.read_ids=[];self.get_ids=[];self.counter=0;self.cas_calls=0;self.conflict=False;self.uncertain=False
 def reserve(self):self.counter+=1;return f'object_{self.counter}'
 def place(self,oid,data):self.values[oid]=bytes(data);self.tags[oid]=self.tags.get(oid,0)+1
 def put(self,oid,path):self.place(oid,path.read_bytes())
 def get(self,oid,path):
  self.get_ids.append(oid)
  if oid not in self.values:raise ArchiveMissing('not found')
  path.write_bytes(self.values[oid])
 def read(self,oid):self.read_ids.append(oid);return self.values[oid],str(self.tags[oid])
 def replace(self,oid,data,tag):
  self.cas_calls+=1
  if self.conflict:self.conflict=False;raise MetadataPreconditionConflict('formal 412 synthetic')
  if tag!=str(self.tags[oid]):raise MetadataPreconditionConflict('stale synthetic')
  self.place(oid,data)
  if self.uncertain:self.uncertain=False;raise RuntimeError('fixture write acknowledgement lost')

class Scope:
 def __init__(self,root):self.focus=295;self.root=root
 def center(self):return self.focus
 @contextmanager
 def lease(self,ch,v):yield self.root

class ManualSceneRepairTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name)
  blob=json.dumps([{'start':i,'end':i+.8,'text':f'Synthetic approved scene {i}'} for i in range(24)]).encode();(root/'timestamps.json').write_bytes(blob);self.objects=Objects();self.scope=Scope(root);self.store=SimpleNamespace(catalog=lambda:{'chapters':{'296':{'version':V,'archive':{'state':'verified','id':'audio_fixture_object'}}}});self.ledger=JobLedger(self.objects,KEY,'ledger_fixture');self.q=ArtQueue(self.ledger,self.store,window=lambda:range(295,303))
  beats=[{'cue':f'cue-{i:04d}','location':'training room','cast':['char_a'],'action':f'synthetic visual state {i}','memory':'present','emotion':'calm','prompt':'Original synthetic illustrative prompt suitable for tests','negative':'text','characters':[{'id':'char_a','region':[.15,.1,.85,.9]}],'seed':i} for i in range(1,25)];self.specs=semantic_scenes([b['cue'] for b in beats],beats);timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in self.specs]
  self.plan={'approved':True,'chapter':CH,'version':V,'cue_hash':digest(blob),'art_revision':REV,'beats':beats,'origin':'owner_grounding_reviewed_visual_draft','scene_review_policy':'all_grounded_scene_changes_v1'}
  f=io.BytesIO();Image.new('RGB',(160,160),color='red').save(f,format='PNG');ref=f.getvalue();refrev='e'*32;self.objects.place('original_ref',cipher(KEY,'visual-reference-v1:char_a:'+refrev,ref));self.index={'schema':1,'plans':{f'{CH}:{V}':'plan_fixture'},'refs':{'char_a':{'approved':True,'original':True,'revision':refrev,'sha256':digest(ref),'id':'original_ref'}}};self.objects.place('registry_fixture',encode('visual-inputs-v1',self.index,KEY));self.objects.place('plan_fixture',encode('visual-plan-v1',self.plan,KEY));self.inputs=ApprovedInputs(self.objects,self.objects,KEY,'registry_fixture',self.scope,self.store,queue=self.q)
  ph=plan_hash(digest(canonical({'plan':self.plan,'references':{'char_a':digest(ref)}})));self.storage=CandidateStore(self.objects,KEY);self.worker=SimpleNamespace(inputs=self.inputs,storage=self.storage,model={'fixture':True});self.row={'job':'d'*32,'chapter':CH,'version':V,'art_revision':REV,'cue_hash':digest(blob),'scene_mode':'semantic','state':'review_required','phase':'awaiting_visual_QA','semantic_bound':True,'done':24,'total':24,'scenes':timings,'candidate_plan_hash':ph,'alternate_intake':{'source':MODE,'plan_hash':ph},'owner_plan_import':{'state':'complete','scene_review_policy':'all_grounded_scene_changes_v1','plan_sha256':digest(canonical(self.plan))},'candidate_batches':[]};self.images=[]
  for pos,spec in enumerate(self.specs):
   raw=png((5+pos*7,55,90));origin={'provider':'fixture native generator','model':'fixture actual synthetic model','generation_id':f'gen-{pos}','reference_conditioned':True,'notes':'Synthetic exact original reference use'};req=request_for(spec,ph,pos,origin,0);bundle=make_bundle(req,raw);receipt={'id':self.objects.reserve(),'sha256':digest(bundle),'bytes':len(bundle),'start':pos,'end':pos+1,'plan_hash':ph,'request_hash':digest(canonical(req)),'source':MODE,'origin':req['origin'],'original_png_sha256':digest(raw),'repair_attempt':0};self.storage.upload(self.row,receipt,bundle);self.row['candidate_batches'].append(receipt);self.images.append(receipt['id'])
  self.hold={'code':'cf_provider_denied','at':1};usage={'hold':self.hold,'batch':{'status':'paused'},'attempts':{'a'*64:{'status':'failed','code':'cf_provider_denied'}},'days':{'2026-01-01':500}}
  self.key=f'{CH}:{V}';self.objects.place('ledger_fixture',encode('jobs',{'schema':1,'jobs':{},'art_jobs':{self.key:self.row},'cloudflare_image_usage':usage,'gpu_hold':{'code':'colab_allocate_failed_precondition','at':1}},KEY));self.reader=SimpleNamespace(broker=SimpleNamespace(art_queue=self.q,visual_worker=self.worker),archive=self.scope,store=self.store,prepare=lambda *a:None)
  app=FastAPI()
  # Fixture owner gate only: production installs its existing real hosted_reader
  # authentication/CSRF middleware. Tests exercise actual QA/alternate routes.
  @app.middleware('http')
  async def owner(request:Request,call_next):
   if request.headers.get('X-Fixture-Owner')!='owner':return Response(status_code=401)
   if request.method=='POST' and request.headers.get('X-CSRF-Token')!='fixture':return Response(status_code=403)
   request.state.session={'csrf':'fixture'};return await call_next(request)
  install(app,self.reader,None,lambda *a:None);self.c=TestClient(app);self.h={'X-Fixture-Owner':'owner','X-CSRF-Token':'fixture'}
  for scene,decision in [('scene-002','reject'),('scene-003','approve')]:
   _,_,_,fp,detail,_,_=partial_snapshot(self.reader,CH,V,scene);body={'candidate':fp,'scene':scene,'image_sha256':detail['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Actual fixture observation' if decision=='approve' else 'Fixture rejected visible boot defect'};r=self.c.post(f'/api/art/{CH}/{V}/review-scene/{scene}',json=body,headers=self.h);self.assertEqual(r.status_code,200,r.text)
  authoritative=self.c.get(TARGET+'/receipt',headers=self.h).json();self.assertEqual(authoritative['receipt']['decision'],'reject');self.body={'confirm':True,'candidate':authoritative['candidate'],'full_candidate':authoritative['full_candidate'],'image_sha256':authoritative['image_sha256'],'review_sha256':authoritative['receipt_sha256'],'registry_sha256':authoritative['registry_sha256']};self.objects.get_ids.clear();self.objects.read_ids.clear();self.before=copy.deepcopy(self.ledger.read()[0]);self.objects.cas_calls=0
 def state(self):return self.ledger.read()[0]
 def post(self,body=None,headers=None):return self.c.post(TARGET+'/manual-repair',json=self.body if body is None else body,headers=self.h if headers is None else headers)
 def mutate(self,fn):self.ledger.mutate(lambda d:(True,fn(d)))
 def test_only_selected_readback_and_preserves_original_sibling_and_hold(self):
  with patch('hosted_visual_qa.snapshot',side_effect=AssertionError('full snapshot forbidden')),patch('hosted_cloudflare_image.httpx.stream',side_effect=AssertionError('provider forbidden')) as provider:
   r=self.post();self.assertEqual(r.status_code,200,r.text);self.assertTrue(r.json()['manual_only']);self.assertFalse(r.json()['provider_called']);provider.assert_not_called()
  self.assertEqual([x for x in self.objects.get_ids if x in self.images],[self.images[1]])
  after=self.state();old=self.before['art_jobs'][self.key];row=after['art_jobs'][self.key];self.assertEqual(row['candidate_batches'],old['candidate_batches']);self.assertEqual(row['qa_scene_receipts']['scene-003'],old['qa_scene_receipts']['scene-003']);self.assertEqual(row['qa_rejected_history'][SCENE][-1]['review'],old['qa_scene_receipts'][SCENE]);self.assertEqual(row['qa_rejected_history'][SCENE][-1]['candidate'],old['candidate_batches'][1]);self.assertIn(self.body['full_candidate'],row['qa_prior_candidate_signatures']);self.assertEqual(row['repair_pending'],{SCENE:1});self.assertEqual(after['cloudflare_image_usage'],self.before['cloudflare_image_usage']);self.assertEqual(after['gpu_hold'],self.before['gpu_hold']);self.assertEqual(row['state'],'queued');self.assertEqual(self.objects.cas_calls,1)
  # Ambiguous duplicate request may not requeue or overwrite; current state remains.
  self.assertEqual(self.post().status_code,409);self.assertEqual(self.state(),after)
 def test_actual_manual_upload_new_candidate_requires_fresh_review(self):
  self.assertEqual(self.post().status_code,200)
  from hosted_alt_candidate import context
  info=context(self.reader,CH,V,SCENE)[-1];raw=png((220,30,110));body={'confirm':True,'context':info['context'],'png_base64':base64.b64encode(raw).decode(),'png_sha256':digest(raw),'provenance':{'provider':'fixture native generator','model':'fixture synthetic correction','generation_id':'new-manual','reference_conditioned':True,'notes':'Actual fixture corrected rejected defect'}}
  result=upload(self.reader,CH,V,SCENE,body);self.assertTrue(result['qa_required']);self.assertFalse(result['published']);r=self.state()['art_jobs'][self.key];self.assertEqual(r['state'],'review_required');self.assertFalse(r.get('repair_pending'));self.assertEqual(r['candidate_batches'],self.before['art_jobs'][self.key]['candidate_batches']);self.assertEqual(r['candidate_repairs'][SCENE]['attempt'],1);self.assertNotIn(SCENE,r['qa_scene_receipts']);self.assertEqual(r['qa_scene_receipts']['scene-003'],self.before['art_jobs'][self.key]['qa_scene_receipts']['scene-003']);self.assertEqual(self.c.get(TARGET+'/receipt',headers=self.h).json()['state'],'not_recorded')
 def test_scope_and_review_attestation_drift_refused(self):
  for field in ('candidate','full_candidate','image_sha256','review_sha256','registry_sha256'):
   b={**self.body,field:'f'*64};self.assertEqual(self.post(b).status_code,409,field);self.assertEqual(self.state(),self.before)
  self.assertEqual(self.post(headers={}).status_code,401);self.assertEqual(self.post(headers={'X-Fixture-Owner':'owner'}).status_code,403)
  self.assertEqual(self.post({**self.body,'confirm':False}).status_code,409);self.assertEqual(self.state(),self.before)
 def test_incomplete_duplicate_identity_and_candidate_drift_refused(self):
  for case in ('missing','duplicate','request','unrelated','pending','publish','active','uncertain','unknown_hold','unknown_batch'):
   def setcase(d):
    d.clear();d.update(copy.deepcopy(self.before));row=d['art_jobs'][self.key];u=d['cloudflare_image_usage']
    if case=='missing':row['candidate_batches'].pop()
    elif case=='duplicate':row['candidate_batches'][1]['id']=row['candidate_batches'][0]['id']
    elif case=='request':row['candidate_batches'][5]['request_hash']='f'*64
    elif case=='unrelated':row['candidate_batches'][5]['sha256']='f'*64
    elif case=='pending':row['repair_pending']={'scene-015':1}
    elif case=='publish':row['qa_publish_claim']={'candidate':'x'}
    elif case=='active':u['active']='run'
    elif case=='uncertain':u['attempts']['a'*64]['code']='cf_receipt_uncertain'
    elif case=='unknown_hold':u['hold']={'code':'cf_response_uncertain'}
    elif case=='unknown_batch':u['batch']['status']='unknown'
   self.mutate(setcase);before=copy.deepcopy(self.state());r=self.post();self.assertEqual(r.status_code,409,case);self.assertEqual(self.state(),before,case)
 def test_registry_drift_and_exact_encrypted_target_corruption_refused(self):
  self.objects.place('registry_fixture',encode('visual-inputs-v1',{**self.index,'extra':'changed'},KEY));self.assertEqual(self.post().status_code,409);self.assertEqual(self.state(),self.before)
  self.objects.place('registry_fixture',encode('visual-inputs-v1',self.index,KEY));self.objects.place(self.images[1],b'corrupted encrypted old object');self.assertEqual(self.post().status_code,409);self.assertEqual(self.state(),self.before)
 def test_exact_archive_drift_and_full_publish_still_verify_other_scene_bytes(self):
  original=self.store.catalog
  def drift(*a):self.store.catalog=lambda:{'chapters':{'296':{'version':V,'archive':{'state':'verified','id':'changed_audio_archive'}}}}
  self.reader.prepare=drift;self.assertEqual(self.post().status_code,409);self.assertEqual(self.state(),self.before)
  self.reader.prepare=lambda *a:None;self.store.catalog=original
  # A corrupted unrelated encrypted object is not downloaded again by this
  # metadata-only repair queue, but the unchanged full snapshot/publication
  # must reject it. Nothing here falsely marks a scene or chapter approved.
  self.objects.place(self.images[7],b'corrupted unrelated encrypted object')
  from hosted_visual_qa import snapshot
  with self.assertRaises(Exception):snapshot(self.reader,CH,V)
  self.objects.get_ids.clear();r=self.post();self.assertEqual(r.status_code,200,r.text);self.assertNotIn(self.images[7],self.objects.get_ids);self.assertFalse(r.json()['publication']);self.assertEqual(self.state()['art_jobs'][self.key]['state'],'queued')
 def test_form_has_separate_native_only_control(self):
  h=self.c.get(f'/review-scene/{CH}/{V}/{SCENE}',headers=self.h);self.assertEqual(h.status_code,200);self.assertIn('Manual replacement only',h.text);self.assertIn(TARGET+'/manual-repair',h.text);self.assertIn('manual-repair-confirm',h.text)
 def test_formal_conflict_one_fresh_cas_but_uncertain_write_never_retried(self):
  self.objects.conflict=True;self.assertEqual(self.post().status_code,200);self.assertEqual(self.objects.cas_calls,2);r=self.state()['art_jobs'][self.key];self.assertEqual(len(r['qa_rejected_history'][SCENE]),1)
  self.objects.place('ledger_fixture',encode('jobs',self.before,KEY));self.objects.cas_calls=0;self.objects.uncertain=True;response=self.post();self.assertEqual(response.status_code,409);self.assertEqual(response.json()['state'],'unconfirmed');self.assertEqual(self.objects.cas_calls,1);r=self.state()['art_jobs'][self.key];self.assertEqual(r['repair_pending'],{SCENE:1});self.assertEqual(len(r['qa_rejected_history'][SCENE]),1)
