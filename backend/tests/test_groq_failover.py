import json,unittest,urllib.error
from unittest.mock import Mock,patch
from hosted_groq_review import GroqClient,GroqIssue,MODEL,VISUAL_PROTOCOL,request_payload,reserve_request,record_failure
from hosted_visual_planner import GroqVisualPlanner,PLANNER_PROTOCOL_REVISION
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from test_hosted_art_queue import Meta,Store
from test_visual_planner_checkpoint import candidate
VER='a'*32
class GroqTests(unittest.TestCase):
 def test_strict_schema_one_request_and_formal_errors(self):
  client=GroqClient('x'*32,free_confirmed=True,privacy_confirmed=True,text_consent=True);schema={'type':'OBJECT','properties':{'a':{'type':'STRING'}},'required':['a']};p=request_payload('synthetic','fixture',schema);self.assertEqual(p['model'],MODEL);self.assertTrue(p['response_format']['json_schema']['strict']);self.assertFalse(p['response_format']['json_schema']['schema']['additionalProperties'])
  for status,code in [(429,'groq_provider_429'),(503,'groq_provider_503'),(403,'groq_provider_permissions_denied')]:
   with patch('hosted_groq_review.urllib.request.build_opener') as op:
    op.return_value.open.side_effect=urllib.error.HTTPError('https://example.invalid',status,'private',{},None)
    with self.assertRaisesRegex(GroqIssue,code):client.request('synthetic','fixture',schema)
    op.return_value.open.assert_called_once()
 def test_shared_quota_hold(self):
  doc={};self.assertTrue(reserve_request(doc,100));self.assertFalse(reserve_request(doc,160));self.assertTrue(reserve_request(doc,161));record_failure(doc,'groq_provider_429',200);self.assertFalse(reserve_request(doc,100000))
  budget={}
  for i in range(25):self.assertTrue(reserve_request(budget,100+i*61))
  self.assertFalse(reserve_request(budget,100+25*61));self.assertTrue(reserve_request(budget,86500))
 def test_groq_plan_one_new_batch_per_wake_and_local_validators(self):
  class CP:
   def __init__(self):self.data={};self.reserved=[]
   def load(self,slot,context):return self.data.get((slot,context))
   def reserve(self,slot,context,provider_call):self.reserved.append(slot)
   def save(self,slot,context,payload,provider_verified):self.data[(slot,context)]=payload
  cp=CP();client=Mock()
  def response(p,data,schema):
   out=candidate(data['cues'])
   for item,cue in zip(out,data['cues']):item.pop('evidence');item['evidence_id']=cue['spans'][0]['id']
   return {'decisions':out}
  client.request.side_effect=response;planner=GroqVisualPlanner(client);rows=[{'text':'synthetic fixture','start':i,'end':i+.8} for i in range(13)];index={'refs':{'char_a':{'approved':True,'original':True}}}
  result=None
  for i in range(13):
   before=client.request.call_count;result=planner.plan_next(rows,index,cp);self.assertLessEqual(client.request.call_count-before,1)
   if result is not None:break
  self.assertEqual(len(result),13);self.assertEqual(result[-1]['cue'],'cue-0013');self.assertNotIn('evidence',result[0])
 def test_exact_exhausted_503_grant_no_other_retry(self):
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();store.progress=lambda:{'current':'295'};q=ArtQueue(ledger,store,clock=lambda:5000.,window=lambda:{296});row=q.enqueue(296,VER,b'[{"start":0,"end":1,"text":"synthetic"}]');key='296:'+VER
  ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempt_count=4,planner_503_continuation_count=1,planner_revision_attempt_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},planner_503_continuation_history={'previous_attempt_count':3,'previous_failure':'planner_provider_503','protocol':PLANNER_PROTOCOL_REVISION},planner_protocol_revision=PLANNER_PROTOCOL_REVISION,visual_input_error='planner_provider_429',planner_attempt_finished_at=1000,phase='waiting_approved_visual_inputs') is None,None))
  args={'free_confirmed':True,'plan_absent_verified':True};self.assertEqual(q.authorize_groq_visual(296,VER,295,**args)['state'],'held');ledger.mutate(lambda d:(d['art_jobs'][key].update(visual_input_error='planner_provider_503') is None,None));self.assertEqual(q.authorize_groq_visual(296,VER,295,**args)['state'],'groq_authorized');self.assertEqual(q.authorize_groq_visual(296,VER,295,**args)['state'],'held');self.assertEqual(ledger.read()[0]['art_jobs'][key]['planner_attempt_count'],4)
if __name__=='__main__':unittest.main()

class GroqEntryTests(unittest.TestCase):
 def test_owner_route_requires_auth_configuration_and_scope(self):
  from types import SimpleNamespace
  from hosted_reader import Config,COOKIE,hash_password,create_app
  from fastapi.testclient import TestClient
  conf=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);broker=Mock();broker.visual_worker.inputs.groq=None;reader=SimpleNamespace(broker=broker,store=Mock());client=TestClient(create_app(conf,reader),base_url=conf.origin);body={'confirm':True,'free_confirmed':True,'source_consent':True,'center':295};path='/api/art/296/'+VER+'/authorize-groq'
  self.assertEqual(client.post(path,json=body).status_code,401);t,p=conf.issue('session',300);client.cookies.set(COOKIE,t);headers={'Origin':conf.origin,'X-CSRF-Token':p['csrf']};self.assertEqual(client.post(path,json=body).status_code,403);self.assertEqual(client.post(path,json=body,headers=headers).status_code,503);broker.visual_worker.inputs.groq=object();broker.visual_worker.inputs.revision_plan_absent.return_value=True;broker.art_queue.authorize_groq_visual.return_value={'state':'groq_authorized'};self.assertEqual(client.post(path,json={**body,'source_consent':False},headers=headers).status_code,400);self.assertEqual(client.post(path,json=body,headers=headers).status_code,202);broker.art_queue.authorize_groq_visual.assert_called_once_with(296,VER,295,free_confirmed=True,plan_absent_verified=True)
 def test_groq_durable_checkpoint_never_counts_as_gemini_success(self):
  from hosted_visual_worker import GroqCheckpoint,GroqDeferred
  from test_hosted_art_vault import Store as Objects
  now=[5000.];m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();store.progress=lambda:{'current':'295'};q=ArtQueue(ledger,store,clock=lambda:now[0],window=lambda:{296});row=q.enqueue(296,VER,b'[{"start":0,"end":1,"text":"synthetic"}]');key='296:'+VER
  ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempt_count=4,visual_input_error='planner_provider_503',planner_attempt_finished_at=1000,groq_visual={'status':'authorized','center':295,'protocol':VISUAL_PROTOCOL,'model':MODEL,'gemini_attempt_count':4,'gemini_failed_at':1000}) is None,None));objects=Objects();cp=GroqCheckpoint(q,objects,objects,m.key,row);context='f'*64;cp.reserve(0,context,provider_call=True);cp.save(0,context,{'decisions':[],'evidence':[]},provider_verified=True);self.assertNotIn('gemini_verified_success',ledger.read()[0]);self.assertEqual(cp.load(0,context),{'decisions':[],'evidence':[]});self.assertIn(VISUAL_PROTOCOL+':0',ledger.read()[0]['art_jobs'][key]['planner_batches']);self.assertRaises(GroqDeferred,lambda:cp.reserve(1,context,provider_call=True));now[0]+=61;cp.reserve(1,context,provider_call=True);self.assertRaisesRegex(GroqIssue,'groq_checkpoint_uncertain',lambda:cp.reserve(1,context,provider_call=True))

class GroqV3WorkerEntryTests(unittest.TestCase):
 def test_real_prepare_uses_exact_v3_ids_and_distinct_groq_namespace(self):
  import tempfile,contextlib,io
  from pathlib import Path
  from types import SimpleNamespace
  from PIL import Image
  from hosted_visual_worker import ApprovedInputs,cipher,digest,GroqDeferred
  from hosted_catalog import encode,decode
  from hosted_visual_planner import EVIDENCE_PROTOCOL_REVISION
  from test_hosted_art_vault import Store as Objects
  now=[5000.];m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();store.progress=lambda:{'current':'295'};queue=ArtQueue(ledger,store,clock=lambda:now[0],window=lambda:{296});objects=Objects();rows=[{'start':i,'end':i+.8,'text':'synthetic fixture in quiet garden'} for i in range(13)];blob=json.dumps(rows).encode();row=queue.enqueue(296,VER,blob);key='296:'+VER
  ledger.mutate(lambda d:(d['art_jobs'][key].update(planner_attempted=True,planner_attempt_count=4,planner_revision_attempt_count=1,planner_503_continuation_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},planner_503_continuation_history={'previous_attempt_count':3,'previous_failure':'planner_provider_503','protocol':PLANNER_PROTOCOL_REVISION},planner_protocol_revision=PLANNER_PROTOCOL_REVISION,visual_input_error='planner_provider_503',planner_attempt_finished_at=1000,phase='waiting_approved_visual_inputs',planner_batches={PLANNER_PROTOCOL_REVISION+':0':{'status':'reserved'}}) is None,None))
  self.assertEqual(queue.authorize_groq_visual(296,VER,295,free_confirmed=True,plan_absent_verified=True)['state'],'groq_authorized');row=ledger.read()[0]['art_jobs'][key]
  image=io.BytesIO();Image.new('RGB',(128,128)).save(image,format='PNG');ref=image.getvalue();oid=objects.reserve();rev='b'*32;objects.values[oid]=cipher(m.key,'visual-reference-v1:char_a:'+rev,ref);objects.revs[oid]=1;index={'schema':1,'plans':{},'refs':{'char_a':{'approved':True,'original':True,'revision':rev,'sha256':digest(ref),'id':oid}}};objects.values['index_id']=encode('visual-inputs-v1',index,m.key)
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'timestamps.json').write_bytes(blob);archive=SimpleNamespace(_record=lambda *a:root/'record.json',lease=lambda *a:contextlib.nullcontext(root));client=Mock();gemini=Mock()
   def response(prompt,data,schema):
    self.assertIn('evidence_id',schema['properties']['decisions']['items']['required']);self.assertNotIn('evidence',schema['properties']['decisions']['items']['required']);out=candidate(data['cues'])
    for item,cue in zip(out,data['cues']):item.pop('evidence');item['evidence_id']=cue['spans'][0]['id']
    return {'decisions':out}
   client.request.side_effect=response;inputs=ApprovedInputs(objects,objects,m.key,'index_id',archive,store,gemini,queue,groq=GroqVisualPlanner(client));result=None
   for _ in range(15):
    before=client.request.call_count;row=ledger.read()[0]['art_jobs'][key]
    try:result=inputs.prepare(row)
    except GroqDeferred:pass
    self.assertLessEqual(client.request.call_count-before,1);now[0]+=61
    if result is not None:break
   self.assertIsNotNone(result);self.assertEqual(len(result[0]),1);gemini.plan.assert_not_called();gemini.request.assert_not_called()
  doc=ledger.read()[0];self.assertNotIn('gemini_verified_success',doc);live=doc['art_jobs'][key];self.assertEqual(live['planner_attempt_count'],4);self.assertEqual(live['planner_protocol_revision'],PLANNER_PROTOCOL_REVISION);self.assertEqual(live['visual_input_error'],'planner_provider_503');self.assertEqual(live['groq_visual']['status'],'complete');self.assertEqual(live['planner_batches'][PLANNER_PROTOCOL_REVISION+':0'],{'status':'reserved'});receipt=live['planner_batches'][VISUAL_PROTOCOL+':0'];data=decode('visual-planner-batch-v1',objects.values[receipt['id']],m.key)['payload'];self.assertEqual(data['evidence'][0]['span_id'],'cue-0001:span-01');self.assertNotIn('synthetic fixture',json.dumps(data));self.assertFalse(any(k.startswith(EVIDENCE_PROTOCOL_REVISION+':') for k in live['planner_batches']))
