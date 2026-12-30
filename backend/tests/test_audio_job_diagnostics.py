"""Private exact audio progress metadata only, no wake or actual provider."""
import unittest
from unittest.mock import patch
from hosted_visual_worker import canonical,digest
from test_voice_proof_298 import VoiceProofTests
JOB='e'*32
URL='/api/audio-job/299/'+JOB+'/diagnostics'
class ExactAudioDiagnosticsTests(unittest.TestCase):
    login=VoiceProofTests.login
    def setUp(self):
        VoiceProofTests.setUp(self);self.h=self.login();self.reader.broker.eligible=lambda r:r.get('chapter')==299
        self.reader.broker.wake=lambda: (_ for _ in ()).throw(AssertionError('worker wake forbidden'))
        self.source.plan=lambda *a: (_ for _ in ()).throw(AssertionError('source read forbidden'))
        def op(d):
            d['jobs']['299']={'chapter':299,'job':JOB,'state':'running','phase':'Rendering verified GPU batch 2/3 (4 assets)','done':4,'total':9,'updated':123.0,'claim_id':'private-claim','attribution_audit':{'private':'private-audit'},'audio_checkpoints':{'context':{'schema':1,'plan_sha256':'a'*64,'manifest_sha256':'b'*64,'parts':['c'*64,'d'*64,'e'*64]},'receipts':{'0':{'index':0,'request_sha256':'c'*64,'slots':['qwen-0001','qwen-0002','qwen-0003','qwen-0004'],'id':'private-drive-object','state':'verified','sha256':'f'*64,'model_revision':'0c0e305'+'0'*33},'1':{'index':1,'request_sha256':'d'*64,'slots':['qwen-0005','qwen-0006','qwen-0007','qwen-0008'],'id':'private-second-object','state':'reserved'}}}};return True,None
        self.q.ledger.mutate(op);self.before=self.q.ledger.read()[0]
    def test_exact_current_job_safe_metadata_read_only(self):
        d=self.client.get(URL);self.assertEqual(d.status_code,200,d.text);v=d.json();self.assertEqual(v['phase'],'rendering_gpu_batch');self.assertEqual(v['phase_batch'],{'index':2,'total':3});self.assertEqual(v['checkpoints'],{'state':'authenticated_receipt_metadata','total_batches':3,'verified_batches':1,'verified_cues':4,'reserved_batches':1,'missing_batches':1});self.assertFalse(v['official_runtime_checked']);self.assertIsNone(v['current_runtime_count']);self.assertFalse(v['provider_called']);self.assertFalse(v['worker_woken']);self.assertFalse(v['media_downloaded']);self.assertNotIn('private-',d.text);self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_bad_job_unauthenticated_malformed_receipts_fail_closed(self):
        self.assertEqual(self.client.get('/api/audio-job/299/'+'f'*32+'/diagnostics').status_code,404);self.assertEqual(self.client.get('/api/audio-job/299/not-a-job/diagnostics').status_code,400)
        self.client.cookies.clear();self.assertEqual(self.client.get(URL).status_code,401);self.login()
        def drift(d):d['jobs']['299']['audio_checkpoints']['receipts']['0']['slots'][0]='qwen-0999';d['jobs']['299']['phase']='https://private.example/token';return True,None
        self.q.ledger.mutate(drift);before=self.q.ledger.read()[0];r=self.client.get(URL);v=r.json();self.assertEqual(v['phase'],'other');self.assertEqual(v['checkpoints']['state'],'metadata_unverified');self.assertIsNone(v['checkpoints']['verified_batches']);self.assertNotIn('private.example',r.text);self.assertEqual(self.q.ledger.read()[0],before)
if __name__=='__main__':unittest.main()
