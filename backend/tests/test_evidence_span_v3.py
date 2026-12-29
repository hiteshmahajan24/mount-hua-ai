import json,time,unittest
from unittest.mock import patch,Mock
from hosted_visual_planner import (AutomaticVisualPlanner,EVIDENCE_PROTOCOL_REVISION as V3,PLANNER_PROTOCOL_REVISION as V2,evidence_spans,resolve_span_decisions,span_response_schema,protocol_for,validate_decisions,restore_checkpoint,checkpoint_payload)
from hosted_visual_diagnostics import VisualInputIssue
from hosted_visual_worker import PlannerCheckpoint
from hosted_art_queue import ArtQueue
from hosted_render_jobs import JobLedger
from hosted_catalog import decode
from test_hosted_art_queue import Meta,Store
from test_hosted_art_vault import Store as Objects
from test_visual_planner_checkpoint import candidate
VER='a'*32

def response(cues,allowed,previous,*,protocol):
    out=candidate(cues)
    for item,cue in zip(out,cues):item.pop('evidence');item['evidence_id']=evidence_spans(cue)[-1]['id']
    return out
class EvidenceSpanTests(unittest.TestCase):
 def setUp(self):
  self.planner=AutomaticVisualPlanner('x'*32,free_confirmed=True,text_consent=True);self.index={'refs':{'char_a':{'approved':True,'original':True}}}
 def test_lossless_host_spans_unicode_quote_whitespace_and_bounds(self):
  for text in ['  “A” — synthetic\tnewline\nfixture.  ','𐐀界？'*49+' xx','word '*399,'x'*2000,'x'*141,'abc']:
   cue={'id':'cue-0001','speaker':'Narrator','text':text};spans=evidence_spans(cue);self.assertEqual(''.join(s['text'] for s in spans),text);self.assertTrue(all(3<=len(s['text'])<=160 for s in spans));self.assertEqual(len({s['id'] for s in spans}),len(spans))
 def test_exact_offered_id_required_v2_validator_unchanged(self):
  rows=[{'text':'synthetic fixture with a quiet garden'},{'text':'synthetic footsteps in the hall'}];cues,allowed=self.planner.preflight(rows,self.index);items=response(cues,allowed,None,protocol=V3);result=resolve_span_decisions(items,cues);self.assertEqual(result[0]['evidence'],rows[0]['text']);validate_decisions(result,cues,allowed)
  for changed in ('cue-0002:span-01','arbitrary','synthetic fixture'):
   wrong=[dict(items[0],evidence_id=changed),items[1]]
   with self.assertRaisesRegex(VisualInputIssue,'planner_validation_evidence'):resolve_span_decisions(wrong,cues)
  wrong=[dict(items[0],cast=['unknown']),items[1]]
  with self.assertRaisesRegex(VisualInputIssue,'visual_references_unapproved'):validate_decisions(resolve_span_decisions(wrong,cues),cues,allowed)
  wrong=[dict(items[0],prompt=rows[0]['text']),items[1]]
  with self.assertRaisesRegex(VisualInputIssue,'planner_validation_source_echo'):validate_decisions(resolve_span_decisions(wrong,cues),cues,allowed)
 def test_v3_request_uses_only_span_ids_no_transcription(self):
  cues,_=self.planner.preflight([{'text':'synthetic text fixture'}],self.index);fake={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(response(cues,[],None,protocol=V3))}]}}]}
  with patch('hosted_visual_planner.urllib.request.build_opener') as op:
   op.return_value.open.return_value.__enter__.return_value.read.return_value=json.dumps(fake).encode();self.planner.request(cues,['char_a'],None,protocol=V3);req=op.return_value.open.call_args.args[0];payload=json.loads(req.data);data=json.loads(payload['contents'][0]['parts'][0]['text']);self.assertNotIn('text',data['cues'][0]);self.assertEqual(data['cues'][0]['spans'][0]['text'],'synthetic text fixture');self.assertNotIn('evidence',payload['generationConfig']['responseSchema']['items']['required']);self.assertIn('evidence_id',payload['generationConfig']['responseSchema']['items']['required'])
 def test_v3_micro_continuity_and_checkpoint_protocol(self):
  rows=[{'text':'synthetic original fixture','start':i,'end':i+.8} for i in range(22)];rows[0]['text']='?';rows[20]['text']='!';m=Meta();ledger=JobLedger(m,m.key,'jobs-id');q=ArtQueue(ledger,Store());row=q.enqueue(296,VER,json.dumps(rows).encode());self.assertTrue(q.reserve_planner(row,protocol=V3));objects=Objects();cp=PlannerCheckpoint(q,objects,objects,m.key,row,V3)
  with patch.object(self.planner,'request',side_effect=response) as invoke:beats=self.planner.plan(rows,self.index,checkpoint=cp,protocol=V3);self.assertEqual(invoke.call_count,2)
  self.assertEqual(len(beats),22);self.assertEqual({k:v for k,v in beats[20].items() if k!='cue'},{k:v for k,v in beats[19].items() if k!='cue'});live=ledger.read()[0]['art_jobs']['296:'+VER];self.assertEqual(live['planner_protocol_revision'],V3);self.assertEqual(set(live['planner_batches']),{V3+':0',V3+':1'});entry=live['planner_batches'][V3+':0'];payload=decode('visual-planner-batch-v1',objects.values[entry['id']],m.key)['payload'];self.assertNotIn('synthetic original fixture',json.dumps(payload));self.assertIsNone(payload['evidence'][0]['span_id']);self.assertEqual(payload['evidence'][1]['span_id'],'cue-0002:span-01')
  with patch.object(self.planner,'request') as invoke:self.assertEqual(self.planner.plan(rows,self.index,checkpoint=cp,protocol=V3),beats);invoke.assert_not_called()
  with self.assertRaisesRegex(VisualInputIssue,'planner_checkpoint_invalid'):PlannerCheckpoint(q,objects,objects,m.key,row,V2).load(0,'f'*64)
  payload['evidence'][1]['span_id']='cue-0003:span-01';cues,allowed=self.planner.preflight(rows,self.index)
  with self.assertRaisesRegex(VisualInputIssue,'planner_checkpoint_invalid'):restore_checkpoint(payload,cues[:20],allowed,None,protocol=V3)
 def test_exact_owner_grant_preserves_batch_action_and_296_exhausted(self):
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();store.progress=lambda:{'current':'295'};now=[5000.];q=ArtQueue(ledger,store,clock=lambda:now[0],window=lambda:{295,296,297,298});blob=b'[{"start":0,"end":1,"text":"synthetic"}]';row=q.enqueue(297,VER,blob);old=q.enqueue(296,VER,blob)
  policy={'actions':{'art:297':{'identity':VER,'authorized_at':900}}}
  def fixture(d):
   d['batch_recovery_policy']=policy
   d['art_jobs']['297:'+VER].update(planner_attempted=True,planner_attempt_count=2,planner_protocol_revision=V2,phase='waiting_approved_visual_inputs',visual_input_error='planner_validation_evidence',planner_attempt_finished_at=4000,planner_batches={V2+':0':{'status':'reserved'}})
   d['art_jobs']['296:'+VER].update(planner_attempted=True,planner_attempt_count=4,planner_protocol_revision=V2,phase='waiting_approved_visual_inputs',visual_input_error='planner_provider_503',planner_attempt_finished_at=1000)
   return True,None
  ledger.mutate(fixture);args=dict(provider_ready=True,plan_absent_verified=True,protocol=V3);self.assertEqual(q.rearm_evidence_revision(297,VER,295,**args)['reason'],'cooldown');now[0]=6000;self.assertEqual(q.rearm_evidence_revision(296,VER,295,**args)['reason'],'not_eligible');self.assertEqual(q.rearm_evidence_revision(297,VER,295,**args)['state'],'evidence_revision_rearmed');live=ledger.read()[0]['art_jobs']['297:'+VER];self.assertEqual(protocol_for(live),V3);self.assertFalse(q.reserve_planner(live,protocol=V2));self.assertTrue(q.reserve_planner(live,protocol=V3));doc=ledger.read()[0];live=doc['art_jobs']['297:'+VER];self.assertEqual(live['planner_attempt_count'],3);self.assertEqual(live['planner_evidence_revision_count'],1);self.assertEqual(live['planner_evidence_revision_history']['previous_protocol'],V2);self.assertEqual(doc['batch_recovery_policy'],policy);self.assertEqual(live['planner_batches'],{V2+':0':{'status':'reserved'}});self.assertFalse(q.reserve_planner(live,protocol=V3));self.assertFalse(q.reserve_planner(old,protocol=V3))
 def test_owner_route_authentication_scope_and_confirmation(self):
  from types import SimpleNamespace
  from hosted_reader import Config,COOKIE,hash_password,create_app
  from fastapi.testclient import TestClient
  conf=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);broker=Mock();broker.archive.center.return_value=295;broker.visual_worker.inputs.planner=object();broker.visual_worker.inputs.revision_plan_absent.return_value=True;broker.art_queue.rearm_evidence_revision.return_value={'state':'evidence_revision_rearmed'};client=TestClient(create_app(conf,SimpleNamespace(broker=broker,store=Mock())),base_url=conf.origin);body={'confirm':True,'provider_ready':True,'planner_revision':V3,'center':295};path='/api/art/297/'+VER+'/rearm-evidence-revision';self.assertEqual(client.post(path,json=body).status_code,401);t,p=conf.issue('session',300);client.cookies.set(COOKIE,t);headers={'Origin':conf.origin,'X-CSRF-Token':p['csrf']};self.assertEqual(client.post(path,json=body).status_code,403);self.assertEqual(client.post(path,json={**body,'center':294},headers=headers).status_code,409);self.assertEqual(client.post(path,json={**body,'provider_ready':False},headers=headers).status_code,400);self.assertEqual(client.post(path,json=body,headers=headers).status_code,202);broker.art_queue.rearm_evidence_revision.assert_called_once_with(297,VER,295,provider_ready=True,plan_absent_verified=True,protocol=V3);broker.wake.assert_not_called()
if __name__=='__main__':unittest.main()

class V3WorkerEntryTests(unittest.TestCase):
 def test_prepare_initial_uses_v3_and_only_validated_result_marks_success(self):
  import tempfile,contextlib,io
  from pathlib import Path
  from types import SimpleNamespace
  from PIL import Image
  from hosted_visual_worker import ApprovedInputs,cipher,digest
  from hosted_catalog import encode
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Store();queue=ArtQueue(ledger,store);objects=Objects();rows=[{'start':i,'end':i+.8,'text':'synthetic fixture in quiet garden'} for i in range(3)];blob=json.dumps(rows).encode();row=queue.enqueue(296,VER,blob);key='296:'+VER
  image=io.BytesIO();Image.new('RGB',(128,128)).save(image,format='PNG');ref=image.getvalue();oid=objects.reserve();rev='b'*32;objects.values[oid]=cipher(m.key,'visual-reference-v1:char_a:'+rev,ref);objects.revs[oid]=1;index={'schema':1,'plans':{},'refs':{'char_a':{'approved':True,'original':True,'revision':rev,'sha256':digest(ref),'id':oid}}};objects.values['index_id']=encode('visual-inputs-v1',index,m.key)
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'timestamps.json').write_bytes(blob);archive=SimpleNamespace(_record=lambda *a:root/'record.json',lease=lambda *a:contextlib.nullcontext(root));planner=AutomaticVisualPlanner('x'*32,free_confirmed=True,text_consent=True);inputs=ApprovedInputs(objects,objects,m.key,'index_id',archive,store,planner,queue)
   with patch.object(planner,'request',side_effect=response) as invoke:
    scenes,refs,hash_,timings=inputs.prepare(row);self.assertEqual(invoke.call_args.kwargs['protocol'],V3);self.assertEqual(len(scenes),1);self.assertEqual(set(refs),{'char_a'})
   doc=ledger.read()[0];self.assertEqual(doc['art_jobs'][key]['planner_protocol_revision'],V3);self.assertEqual(doc['gemini_verified_success']['kind'],'validated_work');self.assertIn(V3+':0',doc['art_jobs'][key]['planner_batches']);self.assertTrue(decode('visual-inputs-v1',objects.values['index_id'],m.key)['plans'][key])
