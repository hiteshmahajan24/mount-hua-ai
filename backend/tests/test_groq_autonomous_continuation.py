import json,unittest,tempfile,contextlib,io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
from hosted_groq_review import reserve_request,reconcile_actual_tokens,request_admission,GroqClient,MODEL,VISUAL_PROTOCOL,PER_REQUEST_RESERVED_TOKENS
from hosted_visual_planner import GroqVisualPlanner,PLANNER_PROTOCOL_REVISION
from hosted_visual_worker import ApprovedInputs,GroqCheckpoint,GroqDeferred,cipher,digest
from hosted_catalog import encode
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from test_hosted_art_queue import Meta,Store
from test_hosted_art_vault import Store as Objects
from test_visual_planner_checkpoint import candidate
VER='a'*32
class FakeStop:
 def __init__(self,clock):self.clock=clock;self.waits=[];self.stopped=False;self.on_wait=lambda:None
 def is_set(self):return self.stopped
 def wait(self,seconds):self.waits.append(seconds);self.clock[0]+=seconds;self.on_wait();return self.stopped
class ContinuationTests(unittest.TestCase):
 def setUp(self):
  self.now=[5000.];m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.store=Store();self.store.progress=lambda:{'current':'295'};self.queue=ArtQueue(self.ledger,self.store,clock=lambda:self.now[0],window=lambda:{296});self.objects=Objects();self.rows=[{'start':i,'end':i+.8,'text':'synthetic fixture in quiet garden'} for i in range(13)];self.blob=json.dumps(self.rows).encode();row=self.queue.enqueue(296,VER,self.blob);self.key='296:'+VER
  self.ledger.mutate(lambda d:(d['art_jobs'][self.key].update(planner_attempted=True,planner_attempt_count=4,planner_revision_attempt_count=1,planner_503_continuation_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},planner_503_continuation_history={'previous_attempt_count':3,'previous_failure':'planner_provider_503','protocol':PLANNER_PROTOCOL_REVISION},planner_protocol_revision=PLANNER_PROTOCOL_REVISION,visual_input_error='planner_provider_503',planner_attempt_finished_at=1000,phase='waiting_approved_visual_inputs') is None,None));self.assertEqual(self.queue.authorize_groq_visual(296,VER,295,free_confirmed=True,plan_absent_verified=True)['state'],'groq_authorized');self.row=self.ledger.read()[0]['art_jobs'][self.key]
  image=io.BytesIO();Image.new('RGB',(128,128)).save(image,format='PNG');ref=image.getvalue();oid=self.objects.reserve();rev='b'*32;self.objects.values[oid]=cipher(m.key,'visual-reference-v1:char_a:'+rev,ref);self.objects.revs[oid]=1;index={'schema':1,'plans':{},'refs':{'char_a':{'approved':True,'original':True,'revision':rev,'sha256':digest(ref),'id':oid}}};self.objects.values['index_id']=encode('visual-inputs-v1',index,m.key);self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);root=Path(self.tmp.name);(root/'timestamps.json').write_bytes(self.blob);archive=SimpleNamespace(_record=lambda *a:root/'record.json',lease=lambda *a:contextlib.nullcontext(root));self.client=Mock();self.client.last_usage_tokens=1200
  def response(prompt,data,schema):
   out=candidate(data['cues'])
   for item,cue in zip(out,data['cues']):item.pop('evidence');item['evidence_id']=cue['spans'][0]['id']
   return {'decisions':out}
  self.client.request.side_effect=response;self.gemini=Mock();self.inputs=ApprovedInputs(self.objects,self.objects,m.key,'index_id',archive,self.store,self.gemini,self.queue,groq=GroqVisualPlanner(self.client));self.stop=FakeStop(self.now);self.inputs.stop_event=self.stop
 def test_one_genuine_worker_prepare_finishes_all_paced_batches(self):
  scenes,refs,_,_=self.inputs.prepare(self.row);self.assertEqual(len(scenes),1);self.assertEqual(set(refs),{'char_a'});self.assertGreater(self.client.request.call_count,1);self.assertEqual(len(self.stop.waits),self.client.request.call_count-1);self.assertTrue(all(0<x<=61 for x in self.stop.waits));doc=self.ledger.read()[0];self.assertEqual(doc['art_jobs'][self.key]['groq_visual']['status'],'complete');self.assertEqual(len(doc['groq_usage']['actual_tokens']),self.client.request.call_count);self.assertTrue(all(v==1200 for v in doc['groq_usage']['actual_tokens'].values()));self.assertNotIn('gemini_verified_success',doc);self.gemini.plan.assert_not_called()
 def test_shutdown_during_pacing_preserves_first_checkpoint_no_second_request(self):
  self.stop.on_wait=lambda:setattr(self.stop,'stopped',True)
  with self.assertRaises(GroqDeferred):self.inputs.prepare(self.row)
  self.assertEqual(self.client.request.call_count,1);self.assertEqual(len(self.ledger.read()[0]['groq_usage']['actual_tokens']),1)
 def test_gpu_hold_during_pacing_stops_new_provider_request(self):
  self.stop.on_wait=lambda:self.ledger.mutate(lambda d:(d.update(gpu_hold={'code':'colab_allocate_failed_precondition','at':5000}) is None,None))
  with self.assertRaises(GroqDeferred):self.inputs.prepare(self.row)
  self.assertEqual(self.client.request.call_count,1)
 def test_focus_or_registry_change_during_wait_yields_without_new_request(self):
  for change in ('focus','registry'):
   self.setUp()
   if change=='focus':self.stop.on_wait=lambda:setattr(self.store,'progress',lambda:{'current':'297'})
   else:self.stop.on_wait=lambda:self.objects.revs.update(index_id=self.objects.revs['index_id']+1)
   with self.assertRaises(GroqDeferred):self.inputs.prepare(self.row)
   self.assertEqual(self.client.request.call_count,1);self.assertEqual(self.ledger.read()[0]['art_jobs'][self.key]['groq_visual']['status'],'running')
 def test_official_usage_schema_requires_exact_integral_sum(self):
  client=GroqClient('x'*32,free_confirmed=True,privacy_confirmed=True,text_consent=True);schema={'type':'OBJECT','properties':{'ok':{'type':'STRING'}},'required':['ok']};reply={'model':MODEL,'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'{"ok":"yes"}'}}]}
  for usage,expected in [({'prompt_tokens':800,'completion_tokens':1000,'total_tokens':1800},1800),({'prompt_tokens':800,'completion_tokens':1000,'total_tokens':1},None),({'prompt_tokens':-1,'completion_tokens':2,'total_tokens':1},None),({'prompt_tokens':True,'completion_tokens':2,'total_tokens':3},None)]:
   with patch('hosted_groq_review.urllib.request.build_opener') as op:
    op.return_value.open.return_value.__enter__.return_value.read.return_value=json.dumps({**reply,'usage':usage}).encode();client.request('synthetic','data',schema);self.assertEqual(client.last_usage_tokens,expected)
 def test_reported_over_reservation_holds_without_more_calls(self):
  self.client.last_usage_tokens=PER_REQUEST_RESERVED_TOKENS+1
  with self.assertRaises(GroqDeferred):self.inputs.prepare(self.row)
  self.assertEqual(self.client.request.call_count,1);self.assertEqual(self.ledger.read()[0]['groq_usage']['hold']['code'],'groq_usage_exceeds_reservation');self.assertFalse(self.ledger.read()[0]['groq_usage']['actual_tokens'])
 def test_quota_reconciliation_does_not_discount_uncertain_or_invalid(self):
  doc={};self.assertTrue(reserve_request(doc,1000));self.assertFalse(reconcile_actual_tokens(doc,1000,PER_REQUEST_RESERVED_TOKENS+1));self.assertFalse(reconcile_actual_tokens(doc,999,1));self.assertTrue(reconcile_actual_tokens(doc,1000,1000));self.assertFalse(reconcile_actual_tokens(doc,1000,1));self.assertTrue(reserve_request(doc,1061));self.assertEqual(doc['groq_usage']['actual_tokens'],{'1000':1000});self.assertEqual(request_admission(doc,1062)[0],'pacing')
if __name__=='__main__':unittest.main()
