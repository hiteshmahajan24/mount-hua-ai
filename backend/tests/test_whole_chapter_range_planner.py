"""Synthetic full-chapter ranges; strict existing validators and real encrypted checkpoints."""
import copy,json,unittest,urllib.error
from unittest.mock import patch
from hosted_visual_planner import (AutomaticVisualPlanner,RANGE_ENABLED,RANGE_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,PLANNER_PROTOCOL_REVISION,range_request_payload,range_context,compile_ranges,protocol_for,range_checkpoint_ready,restore_range_plan)
from hosted_visual_diagnostics import VisualInputIssue
from hosted_visual_worker import PlannerCheckpoint
from hosted_semantic_art import semantic_scenes
import test_reference_registration as fixture

REF={'approved':True,'original':True,'id':'private-object-not-for-provider','review':{'provenance':{'original_generated':True,'source_kind':'official_webtoon_visual_traits','source_traits':'Original adult with distinct pale hair ties and indigo eyes.'},'note':'PRIVATE REVIEW NOTE'}}
INDEX={'schema':1,'refs':{'lee':REF},'plans':{}}
def rows(n):return [{'start':i,'end':i+.9,'speaker':'Lee','text':f'Synthetic source cue {i} in the training fixture.'} for i in range(n)]
def range_output(source,group=1):
    result=[]
    for i in range(0,len(source),group):
        end=min(i+group,len(source));result.append({'first_cue':f'cue-{i+1:04d}','last_cue':f'cue-{end:04d}','location':'fictional terrace','cast':['lee'],'action':f'distinct grounded pose {i}','memory':'present','emotion':'calm','prompt':f'Original wide cinematic ink illustration of a composed person at viewpoint {i}.','negative':'photograph, text','characters':[{'id':'lee','region':[.1,.1,.9,.9]}],'seed':i+1,'evidence_ids':[f'cue-{j+1:04d}:span-01' for j in range(i,end) if len(source[j]['text'])>=3]})
    return {'scene_count':len(result),'scenes':result}
class FakeCheckpoint:
    def __init__(self):self.data=None;self.reservations=[];self.saves=[];self.context=None
    def load(self,slot,context):
        if self.context is not None and self.context!=context:raise VisualInputIssue('planner_checkpoint_invalid')
        return self.data
    def reserve(self,slot,context):
        if self.reservations:raise VisualInputIssue('planner_checkpoint_reserved')
        self.reservations.append((slot,context));self.context=context
    def save(self,slot,context,payload,*,provider_verified=False):self.data=copy.deepcopy(payload);self.saves.append((slot,context,provider_verified))
class Response:
    def __init__(self,out,finish='STOP'):self.data=json.dumps({'candidates':[{'finishReason':finish,'content':{'parts':[{'text':json.dumps(out)}]}}]}).encode()
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,*args):return self.data
class RangeTests(unittest.TestCase):
    def setUp(self):self.env=patch.dict('os.environ',{RANGE_ENABLED:'1'});self.env.start();self.addCleanup(self.env.stop);self.planner=AutomaticVisualPlanner('fixture-key-not-real-123456789',free_confirmed=True,text_consent=True)
    def test_one_actual_provider_request_full_timed_chapter_100_scenes_and_restore(self):
        source=rows(100);out=range_output(source);cp=FakeCheckpoint();requests=[]
        def request(req,timeout):requests.append(json.loads(req.data));return Response(out)
        with patch('urllib.request.build_opener') as mocked:
            mocked.return_value.open.side_effect=request;beats=self.planner.plan(source,INDEX,checkpoint=cp,protocol=RANGE_PROTOCOL_REVISION);self.assertEqual(len(requests),1);self.assertEqual(len(semantic_scenes([b['cue'] for b in beats],beats)),100);payload=requests[0];data=json.loads(payload['contents'][0]['parts'][0]['text']);self.assertEqual(len(data['cues']),100);self.assertEqual(data['cues'][-1]['start'],99);self.assertEqual(data['cues'][-1]['end'],99.9);self.assertEqual(data['approved_characters'][0]['visual_traits'],REF['review']['provenance']['source_traits']);self.assertNotIn('private-object-not-for-provider',json.dumps(payload));self.assertNotIn('PRIVATE REVIEW NOTE',json.dumps(payload));self.assertNotIn('Synthetic source cue',json.dumps(cp.data));self.assertEqual(len(cp.reservations),1);self.assertEqual(len(cp.saves),1)
            with patch.dict('os.environ',{RANGE_ENABLED:'0'}):self.assertEqual(restore_range_plan(source,INDEX,cp),beats);self.assertEqual(self.planner.plan(source,INDEX,checkpoint=cp,protocol=RANGE_PROTOCOL_REVISION),beats)
            self.assertEqual(len(requests),1)
    def test_variable42_ranges_gapless_exact_cues_and_timing(self):
        source=rows(163);out=range_output(source,4);self.assertEqual(out['scene_count'],41);beats=compile_ranges(out,source,INDEX);actual=semantic_scenes([b['cue'] for b in beats],beats);self.assertEqual(actual[-1]['last_cue'],'cue-0163');self.assertEqual(len(actual),41)
    def test_missing_overlap_and_fabricated_span_fail(self):
        source=rows(4);out=range_output(source,2)
        for change in ('gap','overlap','wrong_count','missing_evidence','unknown_ref','duplicate_state','cross_source_echo','bad_region'):
            v=copy.deepcopy(out)
            if change=='gap':v['scenes'][0]['last_cue']='cue-0001';v['scenes'][0]['evidence_ids']=v['scenes'][0]['evidence_ids'][:1]
            elif change=='overlap':v['scenes'][1]['first_cue']='cue-0002'
            elif change=='wrong_count':v['scene_count']=3
            elif change=='missing_evidence':v['scenes'][1]['evidence_ids'][0]='cue-0001:span-01'
            elif change=='unknown_ref':v['scenes'][1]['cast']=['unapproved'];v['scenes'][1]['characters'][0]['id']='unapproved'
            elif change=='duplicate_state':v['scenes'][1]['action']=v['scenes'][0]['action']
            elif change=='cross_source_echo':v['scenes'][1]['prompt']=source[0]['text']
            elif change=='bad_region':v['scenes'][1]['characters'][0]['region']=[.1,.2,.9,2]
            with self.subTest(change=change),self.assertRaises(VisualInputIssue):compile_ranges(v,source,INDEX)
    def test_micro_cue_carries_grounded_state_and_cannot_start_transition(self):
        source=rows(5);source[0]['text']='!';source[2]['text']='!';out=range_output(source,3);b=compile_ranges(out,source,INDEX);self.assertEqual(b[0]['action'],b[1]['action']);self.assertEqual(b[2]['action'],b[1]['action']);v=range_output(source,2)
        with self.assertRaises(VisualInputIssue):compile_ranges(v,source,INDEX)
    def test_resource_bound_and_action_count_no_truncation(self):
        with self.assertRaises(VisualInputIssue):compile_ranges(range_output(rows(121)),rows(121),INDEX)
        source=rows(2);source[1]['start']=0.1
        with self.assertRaises(VisualInputIssue):range_request_payload(source,INDEX)
    def test_formal_429_503_denial_and_truncation_hold_no_retry(self):
        source=rows(4);out=range_output(source)
        for status,expected in ((429,'planner_provider_429'),(503,'planner_provider_503'),(403,'planner_provider_denied')):
            with self.subTest(status=status),patch('urllib.request.build_opener') as m:
                m.return_value.open.side_effect=urllib.error.HTTPError('https://fixture.invalid',status,'held',{},None);cp=FakeCheckpoint()
                with self.assertRaises(VisualInputIssue) as e:self.planner.plan(source,INDEX,checkpoint=cp,protocol=RANGE_PROTOCOL_REVISION)
                self.assertEqual(e.exception.code,expected);self.assertEqual(m.return_value.open.call_count,1)
                with self.assertRaises(VisualInputIssue):self.planner.plan(source,INDEX,checkpoint=cp,protocol=RANGE_PROTOCOL_REVISION)
                self.assertEqual(m.return_value.open.call_count,1);self.assertEqual(cp.saves,[])
        with patch('urllib.request.build_opener') as m:
            m.return_value.open.return_value=Response(out,'MAX_TOKENS');cp=FakeCheckpoint()
            with self.assertRaises(VisualInputIssue):self.planner.plan(source,INDEX,checkpoint=cp,protocol=RANGE_PROTOCOL_REVISION)
            self.assertEqual(cp.saves,[])
    def test_fresh_flag_only_and_history_unchanged(self):
        self.assertEqual(protocol_for({}),RANGE_PROTOCOL_REVISION);self.assertEqual(protocol_for({'planner_attempted':True,'planner_attempt_count':1}),EVIDENCE_PROTOCOL_REVISION);self.assertEqual(protocol_for({'planner_protocol_revision':PLANNER_PROTOCOL_REVISION}),PLANNER_PROTOCOL_REVISION);self.assertEqual(protocol_for({'planner_evidence_revision_authorized':EVIDENCE_PROTOCOL_REVISION}),EVIDENCE_PROTOCOL_REVISION)
        with patch.dict('os.environ',{RANGE_ENABLED:'0'}):self.assertEqual(protocol_for({}),EVIDENCE_PROTOCOL_REVISION)
class RangeLedgerTests(unittest.TestCase):
    login=fixture.RegistrationTests.login
    def setUp(self):
        fixture.RegistrationTests.setUp(self);self.env=patch.dict('os.environ',{RANGE_ENABLED:'1'});self.env.start();self.addCleanup(self.env.stop);self.key=f'{fixture.CH}:{fixture.VERSION}'
        def op(d):r=d['art_jobs'][self.key];r.pop('planner_attempt_count',None);r.pop('planner_attempted',None);r.pop('planner_attempt_finished_at',None);r.pop('visual_input_error',None);d.pop('gpu_hold',None);return True,None
        self.q.ledger.mutate(op);self.row=self.q.ledger.read()[0]['art_jobs'][self.key]
    def test_real_queue_and_encrypted_checkpoint_one_attempt_then_restore(self):
        self.assertTrue(self.q.reserve_planner(self.row,protocol=RANGE_PROTOCOL_REVISION));self.assertFalse(self.q.reserve_planner(self.row,protocol=RANGE_PROTOCOL_REVISION));cp=PlannerCheckpoint(self.q,self.mem,self.mem,self.inputs.key,self.row,RANGE_PROTOCOL_REVISION);source=rows(5);ctx=range_context(source,INDEX);cp.reserve(0,ctx)
        with self.assertRaises(VisualInputIssue):cp.reserve(0,ctx)
        # Fixture backend gives newly written metadata an initial strong tag; real Drive does.
        old_put=self.mem.put
        def put_tagged(oid,path):old_put(oid,path);self.mem.tags[oid]=1
        with patch.object(self.mem,'put',side_effect=put_tagged),patch('hosted_batch_recovery.record_gemini_success',create=True):cp.save(0,ctx,range_output(source),provider_verified=False)
        d=self.q.ledger.read()[0]['art_jobs'][self.key];self.assertTrue(range_checkpoint_ready(d));self.assertEqual(len(restore_range_plan(source,INDEX,cp)),5)
        def op(doc):doc['art_jobs'][self.key]['phase']='waiting_approved_visual_inputs';return True,None
        self.q.ledger.mutate(op);self.assertEqual(len(restore_range_plan(source,INDEX,cp)),5);changed=copy.deepcopy(source);changed[0]['text']+=' changed'
        with self.assertRaises(VisualInputIssue):restore_range_plan(changed,INDEX,cp)
        self.assertEqual(self.q.rearm_planner(fixture.CH,fixture.VERSION,provider_ready=True)['state'],'held')
if __name__=='__main__':unittest.main()
