"""Exact authenticated read-only allocation reconciliation. HTTP fully synthetic."""
import contextlib,json,types,sys,unittest
from unittest.mock import patch
from hosted_colab_reconciliation import inspect_named_runtime,exact_failed_job_reconciliation
from test_voice_proof_298 import VoiceProofTests

JOB='e'*32;TARGET='runtimes/audiostudio-job-'+JOB[:12]
API='https://colaboratory.googleapis.com/v1beta/'
META={'@type':'type.googleapis.com/google.cloud.colaboratory.v1beta.CreateRuntimeMetadata','runtimeName':TARGET}
MISS=(404,{'error':{'status':'NOT_FOUND','message':'private provider text'}})
OP='operations/synthetic-operation'
def op(done,**kw):return {'name':OP,'metadata':META,'done':done,**kw}
def make_client(responses,calls):
    class Fake:
        def __init__(self,**kw):
            assert kw['follow_redirects'] is False
        def __enter__(self):return self
        def __exit__(self,*a):pass
        @contextlib.contextmanager
        def stream(self,method,url,params=None):
            assert method=='GET'
            calls.append((url,params));status,data=responses.pop(0)
            class R:
                status_code=status
                def iter_bytes(self):yield json.dumps(data).encode()
            yield R()
    return Fake

class ProviderEvidenceTests(unittest.TestCase):
    def run_fixture(self,*responses):
        self.calls=[];values=list(responses);conn=types.SimpleNamespace(_access=lambda:'fixture-token-not-returned',PROJECT='fixture-project',API=API)
        with patch.dict(sys.modules,{'hosted_colab_connection':conn}):out=inspect_named_runtime(JOB,client_factory=make_client(values,self.calls))
        self.assertFalse(values);self.assertFalse(out['provider_allocation_called']);self.assertFalse(out['hold_cleared']);self.assertNotIn('fixture-token',json.dumps(out));self.assertNotIn('private provider text',json.dumps(out));return out
    def test_named_404_and_empty_operations_still_unknown(self):
        d=self.run_fixture(MISS,(200,{}));self.assertEqual(d['named_runtime_state'],'formal_not_found');self.assertTrue(d['pagination_complete']);self.assertEqual(d['correlated_operation_count'],0);self.assertEqual(d['reconciliation'],'unknown');self.assertEqual(len(self.calls),2)
    def test_exact_named_terminal_error_paginated_fresh_read(self):
        terminal=op(True,error={'code':9,'message':'private provider text','details':[{'@type':'type.googleapis.com/google.rpc.ErrorInfo','reason':'QUOTA_EXCEEDED_USAGE_TIME'}]})
        d=self.run_fixture(MISS,(200,{'operations':[{'name':'operations/other','metadata':{'@type':META['@type'],'runtimeName':'runtimes/unrelated'}}],'nextPageToken':'opaque-page-2'}),(200,{'operations':[terminal]}),(200,terminal));self.assertEqual(d['reconciliation'],'exact_named_operation_terminal_error_runtime_not_found');self.assertEqual(d['operation_error_status'],'FAILED_PRECONDITION');self.assertEqual(d['operation_error_reason'],'QUOTA_EXCEEDED_USAGE_TIME');self.assertEqual(self.calls[-1][0],API+OP);self.assertEqual(self.calls[2][1]['pageToken'],'opaque-page-2')
    def test_pending_and_unknown_unimplemented_ambiguous(self):
        pending=op(False);d=self.run_fixture(MISS,(200,{'operations':[pending]}),(200,pending));self.assertEqual(d['reconciliation'],'exact_named_operation_pending')
        d=self.run_fixture(MISS,(501,{'error':{'status':'UNIMPLEMENTED'}}));self.assertEqual(d['operations_state'],'unimplemented');self.assertEqual(d['reconciliation'],'unknown')
        duplicate={**pending,'name':'operations/other'};d=self.run_fixture(MISS,(200,{'operations':[pending,duplicate]}));self.assertEqual(d['correlated_operation_count'],2);self.assertEqual(d['operation_state'],'unknown');self.assertEqual(len(self.calls),2)
        d=self.run_fixture(MISS,(200,{'operations':[{'name':OP,'done':True,'metadata':{'comment':'mentions '+TARGET},'error':{'code':2}}]}));self.assertEqual(d['correlated_operation_count'],0);self.assertEqual(d['reconciliation'],'unknown')
    def test_assigned_runtime_secret_never_leaks_and_denial(self):
        d=self.run_fixture((200,{'name':TARGET,'connectionInfo':{'token':'private-token','url':'https://private.example'}}),(200,{}));self.assertEqual(d['reconciliation'],'named_runtime_currently_assigned');self.assertNotIn('private-token',json.dumps(d));self.assertNotIn('private.example',json.dumps(d));self.assertEqual(self.calls[0][0],API+TARGET)
        d=self.run_fixture((403,{'error':{'status':'PERMISSION_DENIED'}}));self.assertEqual(d['auth'],'provider_denied');self.assertEqual(d['reconciliation'],'unknown');self.assertEqual(len(self.calls),1)
    def test_bound_complete_and_fresh_operation_identity_required(self):
        pages=[(200,{'operations':[],'nextPageToken':f'page{i}'}) for i in range(4)]
        d=self.run_fixture(MISS,*pages);self.assertEqual(d['operations_state'],'bounded_incomplete');self.assertEqual(d['reconciliation'],'unknown');self.assertEqual(len(self.calls),5)
        terminal=op(True,error={'code':2});d=self.run_fixture(MISS,(200,{'operations':[terminal]}),(200,{'name':OP,'done':True,'metadata':{'comment':TARGET},'error':{'code':2}}));self.assertEqual(d['operation_state'],'unknown')
class OwnerRouteTests(unittest.TestCase):
    login=VoiceProofTests.login
    def setUp(self):
        VoiceProofTests.setUp(self);self.h=self.login();self.reader.broker.eligible=lambda r:r.get('chapter')==299
        self.reader.broker.wake=lambda: (_ for _ in ()).throw(AssertionError('worker wake forbidden'))
        def seed(d):
            d['jobs']['299']={'chapter':299,'job':JOB,'state':'failed','phase':'Allocating free T4 GPU','failure_code':'colab_allocate_unknown','provider_status':'UNKNOWN','updated':100.0};d['gpu_hold']={'code':'colab_allocate_unknown','provider_status':'UNKNOWN','at':100.1};return True,None
        self.q.ledger.mutate(seed);self.before=self.q.ledger.read()[0];self.url=f'/api/audio-job/299/{JOB}/allocation-reconciliation'
    def test_owner_route_exact_no_mutation_or_wake(self):
        with patch('hosted_colab_reconciliation.inspect_named_runtime',return_value={'reconciliation':'unknown'}) as provider:
            r=self.client.get(self.url);self.assertEqual(r.status_code,200,r.text);d=r.json();self.assertFalse(d['worker_woken']);self.assertFalse(d['hold_cleared']);self.assertFalse(d['retry_authorized']);self.assertEqual(d['evidence']['reconciliation'],'unknown');provider.assert_called_once_with(JOB)
        self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_unauthenticated_wrong_job_or_active_job_never_provider(self):
        with patch('hosted_colab_reconciliation.inspect_named_runtime') as provider:
            self.assertEqual(self.client.get('/api/audio-job/299/'+'f'*32+'/allocation-reconciliation').status_code,409);self.client.cookies.clear();self.assertEqual(self.client.get(self.url).status_code,401);self.login()
            def op(d):d['jobs']['299']['state']='running';return True,None
            self.q.ledger.mutate(op);self.assertEqual(self.client.get(self.url).status_code,409);provider.assert_not_called()
    def test_exact_readonly_held_job_survives_focus_advance(self):
        with patch('hosted_colab_reconciliation.inspect_named_runtime',return_value={'reconciliation':'unknown'}) as provider:
            for center in (295,296,297,298,299):
                with self.subTest(center=center):
                    self.reader.archive.center=lambda:center
                    r=self.client.get(self.url);self.assertEqual(r.status_code,200,r.text)
                    d=r.json();self.assertEqual(d['state'],'read_only_evidence');self.assertEqual(d['job'],JOB)
                    self.assertFalse(any(d[k] for k in ('worker_woken','allocation_called','hold_cleared','retry_authorized')))
                    self.assertEqual(self.q.ledger.read()[0],self.before)
            self.assertEqual(provider.call_count,5)
    def test_outside_current_read_window_never_queries_provider(self):
        with patch('hosted_colab_reconciliation.inspect_named_runtime') as provider:
            for center in (291,300,False,296.0):
                with self.subTest(center=center):
                    self.reader.archive.center=lambda:center
                    self.assertEqual(self.client.get(self.url).status_code,409)
            provider.assert_not_called()
        self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_in_window_focus_changes_during_query_return_unknown(self):
        self.reader.archive.center=lambda:296
        def read(job):
            self.assertEqual(job,JOB);self.reader.archive.center=lambda:297
            return {'reconciliation':'exact_named_operation_terminal_error_runtime_not_found'}
        before=self.q.ledger.read()[0]
        with patch('hosted_colab_reconciliation.inspect_named_runtime',side_effect=read):
            d=self.client.get(self.url).json();self.assertEqual(d['state'],'metadata_changed');self.assertEqual(d['reconciliation'],'unknown')
            self.assertFalse(any(d[k] for k in ('worker_woken','allocation_called','hold_cleared')))
        self.assertEqual(self.q.ledger.read()[0],before)
    def test_changed_hold_or_lane_fences_still_prevent_official_reads(self):
        self.reader.archive.center=lambda:296
        cases=[
          lambda d:d['jobs']['299'].update(phase='source_plan_verified'),
          lambda d:d['jobs']['299'].update(failure_code='provider_transport'),
          lambda d:d['jobs']['299'].update(updated=90),
          lambda d:d['gpu_hold'].update(provider_status='UNAVAILABLE'),
          lambda d:d.update(forward_plan_stage={'kind':'other'}),
          lambda d:d['jobs'].update({'300':{'chapter':300,'state':'running'}}),
          lambda d:d['art_jobs'].update({'300:fixture':{'chapter':300,'state':'running'}}),
        ]
        import copy
        with patch('hosted_colab_reconciliation.inspect_named_runtime') as provider:
            for case in cases:
                def seed(d):
                    d.clear();d.update(copy.deepcopy(self.before));case(d);return True,None
                self.q.ledger.mutate(seed);held=self.q.ledger.read()[0]
                self.assertEqual(self.client.get(self.url).status_code,409)
                self.assertEqual(self.q.ledger.read()[0],held)
            provider.assert_not_called()

if __name__=='__main__':unittest.main()
