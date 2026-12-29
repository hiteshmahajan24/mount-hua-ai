import io,json,tempfile,unittest,zipfile
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from PIL import Image
from fastapi.testclient import TestClient
from hosted_reader import Config,Reader,create_app,hash_password,COOKIE
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from hosted_visual_worker import CandidateStore,canonical,digest
from hosted_semantic_art import semantic_scenes
from hosted_art_vault import ArtVault
from hosted_visual_qa import CHECKS
from test_hosted_art_queue import Meta,Store,sample_beats
from test_hosted_art_vault import Store as VaultStore,KEY

ORIGIN='https://fixture.invalid';V='a'*32;C=296
class Scope:
 def __init__(self,root):self.root=root;self.focus=295
 def center(self):return self.focus
 @contextmanager
 def lease(self,ch,v):yield self.root
class FixtureReader(Reader):
 def prepare(self,ch,row):pass
 def lease(self,ch,v,name):
  self.entry(ch,v)
  ctx=self.archive.lease(ch,v);p=ctx.__enter__()
  return p/name,ctx
class TestVisualQA(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  root=Path(self.temp.name);self.blob=json.dumps([{'start':i,'end':i+.8,'text':f'Original synthetic cue {i}'} for i in range(4)]).encode()
  (root/'timestamps.json').write_bytes(self.blob)
  self.store=Store();self.archive=Scope(root);meta=Meta();self.q=ArtQueue(JobLedger(meta,meta.key,'jobs-id'),self.store,window=lambda:range(295,303))
  row=self.q.enqueue(C,V,self.blob);beats=sample_beats(4);specs=semantic_scenes([f'cue-{i:04d}' for i in range(1,5)],beats)
  timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs];row=self.q.bind_semantic(row,timings)
  plan={'approved':True,'chapter':C,'version':V,'cue_hash':row['cue_hash'],'art_revision':row['art_revision'],'beats':beats}
  f=io.BytesIO();Image.new('RGB',(160,160),color='red').save(f,format='PNG');ref=f.getvalue()
  index={'schema':1,'plans':{f'{C}:{V}':'fixture-plan'},'refs':{'char_a':{'approved':True,'original':True}}}
  inputs=SimpleNamespace(index='fixture-index',read=lambda kind,id:index if kind=='visual-inputs-v1' else plan,_reference=lambda n,r:ref)
  self.vstore=VaultStore();storage=CandidateStore(self.vstore,KEY);model={'fixture':True}
  self.worker=SimpleNamespace(inputs=inputs,storage=storage,model=model)
  ih=digest(canonical({'plan':plan,'references':{'char_a':digest(ref)}}));ph=digest(canonical({'inputs':ih,'model':model}))
  request={'model':model,'start':0,'end':len(specs),'scenes':specs}
  out=io.BytesIO();hashes={}
  with zipfile.ZipFile(out,'w') as z:
   for i,s in enumerate(specs):
    f=io.BytesIO();Image.new('RGB',(1344,768),color=(23+i*20,12,80)).save(f,format='WEBP');d=f.getvalue();n=s['id']+'.webp';hashes[n]=digest(d);z.writestr(n,d)
   z.writestr('receipt.json',json.dumps({'request_sha256':digest(canonical(request)),'gpu':'T4','images':hashes,'prep_seconds':0,'inference_seconds':[1]*len(specs)}))
  row=self.q.claim(free_confirmed=True,idle_confirmed=True);rec=storage.save(row,request,out.getvalue(),ph);row=self.q.record_batch(row,rec);self.q.finish_candidates(row,runtime_released=True)
  self.reader=FixtureReader(self.archive,self.store,SimpleNamespace(art_queue=self.q,visual_worker=self.worker));self.addCleanup(self.reader.pool.shutdown)
  self.art=ArtVault(self.vstore,self.vstore,KEY,'index_id',root/'cache',focus=self.archive.center)
  self.config=Config(ORIGIN,hash_password('fixture-unique-long',b'0'*16),b'y'*32)
  self.client=TestClient(create_app(self.config,self.reader,art=self.art),base_url=ORIGIN)
  self.base=f'/api/art/{C}/{V}/review';self.publish=self.base+'/publish'
 def login(self):
  token,session=self.config.issue('session',600);self.client.cookies.set(COOKIE,token);self.headers={'Origin':ORIGIN,'X-CSRF-Token':session['csrf']}
  response=self.client.get(self.base);self.assertEqual(response.status_code,200,response.text);return response.json()
 def decide(self,i,info,decision='approve',**kwargs):
  s=info['scenes'][i];body={'candidate':info['candidate'],'scene':s['id'],'image_sha256':s['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Actual synthetic fixture scene inspection',**kwargs}
  return self.client.post(self.base+'/scene',json=body,headers=self.headers)
 def publish_now(self,info):
  return self.client.post(self.publish,json={'candidate':info['candidate'],'confirm':True},headers=self.headers)
 def test_auth_stale_review_publish_and_cache(self):
  self.assertEqual(self.client.get(self.base).status_code,401)
  self.assertEqual(self.client.get(f'/review/{C}/{V}').status_code,401)
  i=self.login()
  self.assertEqual(self.client.post(self.publish,json={'candidate':i['candidate'],'confirm':True}).status_code,403)
  self.assertEqual(self.client.get(self.base+'/candidate/scene-001?candidate='+i['candidate']).status_code,200)
  self.assertEqual(self.client.get(self.base+'/reference/char_a?candidate='+i['candidate']).status_code,200)
  self.assertEqual(self.client.get(self.base+'/candidate/scene-001?candidate=bad').status_code,404)
  self.assertEqual(self.decide(0,i,image_sha256='b'*64).status_code,409)
  self.assertEqual(self.decide(0,i,checks=[]).status_code,409)
  self.assertEqual(self.publish_now(i).status_code,409)
  self.assertEqual(self.decide(0,i).status_code,200)
  self.assertEqual(self.decide(0,i).status_code,409)
  self.assertEqual(self.publish_now(i).status_code,409)
  self.assertEqual(self.decide(1,i).status_code,200)
  self.assertEqual(self.art.get_manifest(C,V),None)
  r=self.publish_now(i);self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(r.json()['state'],'approved_verified')
  self.assertEqual(len(list(self.art.root.rglob('*.webp'))),2)
  self.assertEqual(self.q.status(C,V)['state'],'complete')
  self.assertEqual(self.publish_now(i).status_code,409)
 def test_rejected_candidate_cannot_be_published_even_with_other_scene_approved(self):
  i=self.login();self.assertEqual(self.decide(0,i,'reject').status_code,200);self.assertEqual(self.decide(1,i).status_code,200)
  self.assertEqual(self.publish_now(i).status_code,409)
  self.assertEqual(self.art.get_manifest(C,V),None)
  self.assertEqual(self.q.status(C,V)['state'],'review_required')
 def test_repair_rejected_scene_preserves_sibling_approval_and_requires_new_review(self):
  from hosted_visual_worker import scene_request,VisualWorker
  from test_visual_worker import Session,bundle
  from unittest.mock import patch
  i=self.login();self.assertEqual(self.decide(0,i,'reject').status_code,200);self.assertEqual(self.decide(1,i).status_code,200)
  old=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];old_batch=old['candidate_batches'][0];approved=old['qa_scene_receipts']['scene-002']
  r=self.client.post(self.base+'/repair',json={'candidate':i['candidate'],'scene':'scene-002','confirm':True},headers=self.headers);self.assertEqual(r.status_code,409)
  r=self.client.post(self.base+'/repair',json={'candidate':i['candidate'],'scene':'scene-001','confirm':True},headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual(row['repair_pending'],{'scene-001':1});self.assertEqual(row['qa_scene_receipts']['scene-002'],approved)
  worker=self.worker;plan=worker.inputs.read('visual-plan-v1','x')
  specs=semantic_scenes([f'cue-{x:04d}' for x in range(1,5)],plan['beats'])
  ref=worker.inputs._reference('char_a',{});ih=digest(canonical({'plan':plan,'references':{'char_a':digest(ref)}}))
  timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
  worker.inputs.prepare=lambda row:(specs,{'char_a':ref},ih,timings)
  seen=[]
  class Repair(Session):
   def render(self,r):seen.append((r['start'],r['end'],r['scenes'][0]['seed']));return bundle(r)
  with patch.object(self.q,'claim_free_colab',side_effect=lambda job,expected_revision=None:self.q.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)):
   self.assertTrue(VisualWorker(self.q,worker.inputs,worker.storage,Repair,worker.model).run_one())
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual(seen,[(0,1,scene_request(worker.model,specs,0,1,1)['scenes'][0]['seed'])])
  self.assertEqual(row['candidate_batches'][0],old_batch);self.assertEqual(row['qa_scene_receipts']['scene-002'],approved);self.assertEqual(len(row['qa_rejected_history']['scene-001']),1)
  latest=self.client.get(self.base);self.assertEqual(latest.status_code,200,latest.text);j=latest.json()
  self.assertNotEqual(j['candidate'],i['candidate']);self.assertNotEqual(j['scenes'][0]['image']['sha256'],i['scenes'][0]['image']['sha256'])
  self.assertEqual(self.publish_now(j).status_code,409);self.assertEqual(self.decide(0,i).status_code,409)
  self.assertEqual(self.decide(0,j).status_code,200)
  self.assertEqual(self.publish_now(j).status_code,200)
 def test_focus_and_candidate_corruption(self):
  i=self.login();self.archive.focus=310;self.assertEqual(self.decide(0,i).status_code,409)
  self.archive.focus=295
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];oid=row['candidate_batches'][0]['id']
  self.vstore.values[oid]=b'broken'
  self.assertEqual(self.client.get(self.base).status_code,409)
if __name__=='__main__':unittest.main()
