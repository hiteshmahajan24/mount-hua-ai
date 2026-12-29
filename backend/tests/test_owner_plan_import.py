import contextlib,io,json,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from fastapi.testclient import TestClient
from hosted_reader import Config,create_app,COOKIE,hash_password
from hosted_catalog import encode,decode
from services.private_archive import ArchiveError
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from hosted_visual_worker import ApprovedInputs,cipher,digest
from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
from test_hosted_art_queue import Meta,Store
from test_hosted_art_vault import Store as Objects
from test_visual_planner_checkpoint import candidate
VER='a'*32
class OwnerPlanImportTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  self.meta=Meta();self.ledger=JobLedger(self.meta,self.meta.key,'jobs-id');self.store=Store();self.store.progress=lambda:{'current':'295'};self.q=ArtQueue(self.ledger,self.store,window=lambda:{295,296,297,298});self.rows=[{'start':i,'end':i+.8,'text':'synthetic fixture words for evidence testing in a garden'} for i in range(21)];self.blob=json.dumps(self.rows).encode();(self.root/'timestamps.json').write_bytes(self.blob);self.row=self.q.enqueue(296,VER,self.blob);self.key='296:'+VER
  self.ledger.mutate(lambda d:(d['art_jobs'][self.key].update(planner_attempted=True,planner_attempt_count=4,planner_revision_attempt_count=1,planner_503_continuation_count=1,groq_visual={'status':'failed','failure_code':'groq_provider_denied'},planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},planner_503_continuation_history={'previous_attempt_count':3,'previous_failure':'planner_provider_503','protocol':PLANNER_PROTOCOL_REVISION},planner_protocol_revision=PLANNER_PROTOCOL_REVISION,planner_attempt_finished_at=time.time(),visual_input_error='planner_provider_503',phase='waiting_approved_visual_inputs') is None,None))
  self.ledger.mutate(lambda d:(d.update(groq_usage={'hold':{'code':'groq_provider_denied','at':time.time()}}) is None,None))
  self.objects=Objects();b=io.BytesIO();Image.new('RGB',(128,128)).save(b,format='PNG');ref=b.getvalue();rev='b'*32;oid=self.objects.reserve();self.objects.values[oid]=cipher(self.meta.key,'visual-reference-v1:char_a:'+rev,ref);self.objects.revs[oid]=1;self.index={'schema':1,'plans':{},'refs':{'char_a':{'approved':True,'original':True,'revision':rev,'sha256':digest(ref),'id':oid}}};self.objects.values['index_id']=encode('visual-inputs-v1',self.index,self.meta.key)
  self.archive=SimpleNamespace(_record=lambda *a:self.root/'record.json',lease=lambda *a:contextlib.nullcontext(self.root));self.inputs=ApprovedInputs(self.objects,self.objects,self.meta.key,'index_id',self.archive,self.store,queue=self.q)
  self.config=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);self.broker=SimpleNamespace(visual_worker=SimpleNamespace(inputs=self.inputs));self.client=TestClient(create_app(self.config,SimpleNamespace(broker=self.broker,store=self.store)),base_url=self.config.origin);self.path='/api/art/296/'+VER+'/owner-plan';t,p=self.config.issue('session',300);self.cookies=t;self.headers={'Origin':self.config.origin,'X-CSRF-Token':p['csrf']}
 def login(self):self.client.cookies.set(COOKIE,self.cookies)
 def body(self):
  ctx=self.inputs.owner_import_context(296,VER,295)[3];return {**{k:ctx[k] for k in ('center','cue_hash','art_revision','registry_sha256')},'confirm':True,'source_grounding_reviewed':True,'planner_revision':PLANNER_PROTOCOL_REVISION,'decisions':candidate([{'id':f'cue-{i:04d}'} for i in range(1,22)])}
 def test_route_import_exact_encrypted_draft_and_normal_worker(self):
  body=self.body();self.assertEqual(self.client.get(self.path+'-context?center=295').status_code,401);self.assertEqual(self.client.get(self.path+'-cues?center=295').status_code,401);self.assertEqual(self.client.post(self.path,json=body).status_code,401);self.login();self.assertEqual(self.client.post(self.path,json=body).status_code,403);ctx=self.client.get(self.path+'-context?center=295').json();self.assertNotIn('synthetic fixture',str(ctx));self.assertNotIn('object_',str(ctx));self.assertEqual(ctx['approved_character_ids'],['char_a']);self.assertEqual(self.client.get(ctx['verified_cue_path']).content,self.blob)
  with patch('hosted_visual_planner.AutomaticVisualPlanner.request') as req:
   r=self.client.post(self.path,json=body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertFalse(r.json()['artwork_approved']);req.assert_not_called()
   row=self.ledger.read()[0]['art_jobs'][self.key];self.assertEqual(row['planner_attempt_count'],4);self.assertEqual(row['visual_input_error'],'planner_provider_503');self.assertEqual(row['groq_visual']['failure_code'],'groq_provider_denied');self.assertEqual(self.ledger.read()[0]['groq_usage']['hold']['code'],'groq_provider_denied');self.assertEqual(row['owner_plan_import']['state'],'complete');self.assertEqual(row['state'],'queued');self.assertNotIn('gemini_verified_success',self.ledger.read()[0]);scenes,refs,pin,timings=self.inputs.prepare(row);self.assertEqual(len(scenes),1);self.assertEqual(set(refs),{'char_a'});req.assert_not_called()
  index=decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key);obj=self.objects.values[index['plans'][self.key]];plan=decode('visual-plan-v1',obj,self.meta.key);self.assertNotIn('evidence',plan['beats'][0]);self.assertNotIn(b'synthetic fixture',obj);self.assertNotIn('synthetic fixture',str(plan));self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409)
 def test_evidence_shape_ref_focus_size_confirm_and_echo_rejected_without_reservation(self):
  self.login();body=self.body();bad=[{**body,'source_grounding_reviewed':False},{**body,'art_revision':'c'*32},{**body,'center':294},{**body,'decisions':body['decisions'][:-1]}];
  for field,value in [('evidence','not in source'),('cast',['unknown']),('negative',self.rows[0]['text'])]:
   decisions=[dict(x) for x in body['decisions']];decisions[0][field]=value;bad.append({**body,'decisions':decisions})
  for b in bad:self.assertIn(self.client.post(self.path,json=b,headers=self.headers).status_code,(400,409))
  self.assertEqual(self.client.post(self.path,content=b'x'*(2*1024*1024+1),headers={**self.headers,'Content-Type':'application/json'}).status_code,413);self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.key]);self.assertEqual(self.objects.counter,1)
 def test_scope_gpu_hold_and_candidacy_block_both_export_and_import(self):
  body=self.body();self.login();self.assertEqual(self.client.get(self.path+'-cues?center=294').status_code,409)
  self.ledger.mutate(lambda d:(d.update(gpu_hold={'code':'colab_allocate_failed_precondition','at':10}) is None,None))
  r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,200);self.assertFalse(r.json()['write_eligible']);self.assertFalse(r.json()['write_conditions']['no_gpu_hold']);self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409)
  self.ledger.mutate(lambda d:(d.pop('gpu_hold',None) is not None,None));self.ledger.mutate(lambda d:(d['art_jobs'][self.key].update(candidate_batches=[{'synthetic':True}]) is None,None))
  r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,200);self.assertFalse(r.json()['write_conditions']['queued_unstarted_no_candidates']);self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);self.assertNotIn('owner_plan_import',self.ledger.read()[0]['art_jobs'][self.key])
 def test_missing_plans_map_is_exact_empty_legacy_registry_but_malformed_denied(self):
  self.login();del self.index['plans'];self.objects.values['index_id']=encode('visual-inputs-v1',self.index,self.meta.key);r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,200);ctx=r.json();self.assertFalse(ctx['registry_plans_map_present']);self.assertTrue(ctx['write_eligible']);body=self.body();self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,202);self.assertIn(self.key,decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key)['plans'])
  self.setUp();self.login();self.index['plans']=None;self.objects.values['index_id']=encode('visual-inputs-v1',self.index,self.meta.key);self.assertEqual(self.client.get(self.path+'-context?center=295').status_code,409)
 def test_precise_read_gate_and_unavailable_write_dependency_never_grants_write(self):
  self.login();self.archive.center=lambda:294;r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,409);self.assertEqual(r.json()['detail'],'owner_context_focus_mismatch')
  self.archive.center=lambda:295;body=self.body();self.q.approved_art=lambda:(_ for _ in ()).throw(ArchiveError('unavailable approved metadata'))
  r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,200);self.assertFalse(r.json()['write_eligible']);self.assertFalse(r.json()['write_conditions']['no_approved_art']);self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409)
 def test_legacy_enqueue_missing_cue_count_derives_from_exact_archive_and_only_cas_fills_on_import(self):
  # Historical 3532da3 row shape: hash/revision present, no cue_count.
  self.ledger.mutate(lambda d:(d['art_jobs'][self.key].pop('cue_count') is not None,None));self.login();r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,200,r.text);ctx=r.json();self.assertEqual(ctx['cue_count'],len(self.rows));self.assertTrue(ctx['legacy_cue_count_derived']);self.assertNotIn('cue_count',self.ledger.read()[0]['art_jobs'][self.key]);self.assertEqual(self.client.get(ctx['verified_cue_path']).content,self.blob);body=self.body();self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,202);row=self.ledger.read()[0]['art_jobs'][self.key];self.assertEqual(row['cue_count'],len(self.rows));self.assertEqual(row['planner_attempt_count'],4);self.assertEqual(row['groq_visual']['failure_code'],'groq_provider_denied')
 def test_missing_hash_or_revision_never_invented(self):
  self.login();self.ledger.mutate(lambda d:(d['art_jobs'][self.key].pop('cue_hash') is not None,None));r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,409);self.assertEqual(r.json()['detail'],'owner_context_cue_hash_missing_or_invalid')
  self.setUp();self.login();self.ledger.mutate(lambda d:(d['art_jobs'][self.key].pop('art_revision') is not None,None));r=self.client.get(self.path+'-context?center=295');self.assertEqual(r.status_code,409);self.assertEqual(r.json()['detail'],'owner_context_art_revision_missing_or_invalid')
 def test_failed_storage_is_one_shot_and_no_index_overwrite(self):
  body=self.body();self.login()
  with patch.object(self.objects,'replace',side_effect=RuntimeError('CAS conflict')):
   self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409)
  row=self.ledger.read()[0]['art_jobs'][self.key];self.assertEqual(row['owner_plan_import']['state'],'storage_uncertain');self.assertEqual(row['planner_attempt_count'],4);self.assertEqual(decode('visual-inputs-v1',self.objects.values['index_id'],self.meta.key)['plans'],{});self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409)
if __name__=='__main__':unittest.main()
