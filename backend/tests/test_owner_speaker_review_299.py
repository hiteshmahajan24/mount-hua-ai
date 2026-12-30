"""Actual owner routes and encrypted ledger with synthetic source/approved receipt."""
import copy,unittest
from unittest.mock import patch
from hosted_speaker_attribution import resolve_plan
from hosted_speaker_review import cue_id
from hosted_speaker_auto import content_hash,DurableSpeakerReviewer
from test_voice_proof_298 import VoiceProofTests

PATH='/api/recovery/voice-review-299'
class OwnerReview299(unittest.TestCase):
    login=VoiceProofTests.login
    def setUp(self):
        VoiceProofTests.setUp(self);self.headers=self.login();self.raw299=self.raw+' Another synthetic scene.';self.source.cached['raw']['299']=self.raw299;self.source.cached['plans']['299']=copy.deepcopy(self.legacy);base=resolve_plan(self.raw299,self.legacy);self.decisions=[{'id':cue_id(base[1]),'speaker':'Lee Song-Baek','kind':'dialogue','evidence_start':0,'evidence_end':41,'rationale':'Actual synthetic named source evidence nearby.','voice':'am_liam'},{'id':cue_id(base[3]),'speaker':'Unnamed tournament audience / crowd','kind':'dialogue','evidence_start':60,'evidence_end':94,'rationale':'Actual synthetic audience contextual evidence.','voice':'am_eric'}];self.attempt_id=content_hash(self.raw299,self.legacy);self.reader.broker.eligible=lambda r:bool(r) and r.get('chapter')==299
        def op(d):d.pop('gpu_hold',None);d['jobs']['299']={'state':'failed','phase':'speaker_attribution_review_required','chapter':299,'job':'exact-299-fixture','updated':1};d['speaker_attempts']={self.attempt_id:{'chapter':299,'status':'unavailable','attempt_count':1,'at':1}};d['cloudflare_image_usage']={'scene_epoch_298':{'state':'complete'},'attempts':{}};return True,None
        self.q.ledger.mutate(op);self.prior=self.q.ledger.read()[0];self.gate=patch('hosted_forward_owner_plan.approved_chapter',return_value=True);self.gate.start();self.addCleanup(self.gate.stop);c=self.client.get(PATH).json();self.assertEqual(c['state'],'review_context_verified',c);self.payload={'confirm':True,'context':c['context'],'decisions':self.decisions,'cast_scenes':[[0,len(self.raw299)]]};self.provider_calls=[];self.reviewer=DurableSpeakerReviewer(self.q.ledger,lambda *a:self.provider_calls.append(a))
    def submit(self,action='validate',body=None):return self.client.post(PATH+'/'+action,json=self.payload if body is None else body,headers=self.headers).json()
    def test_owner_page_explicit_two_step_private_json_ui(self):
        page=self.client.get('/recovery/voice-review-299');self.assertEqual(page.status_code,200);self.assertIn('Validate read-only',page.text);self.assertIn('Admit fully verified review',page.text);self.assertIn('no-store',page.headers['cache-control']);script=self.client.get('/recovery/voice-review-299/script.js');self.assertIn("data.state==='review_complete_validated'",script.text);self.assertIn('validated=body',script.text);self.assertEqual(self.q.ledger.read()[0],self.prior)
    def test_partial_and_wrong_voice_no_queue_or_writes(self):
        d=self.submit(body={**self.payload,'decisions':self.decisions[:1]});self.assertEqual(d['reason'],'review_remains_ambiguous',d);self.assertEqual(len(d['unresolved_ids']),1);self.assertEqual(self.q.ledger.read()[0],self.prior)
        wrong=copy.deepcopy(self.payload);wrong['decisions'][1]['voice']='am_puck';self.assertEqual(self.submit(body=wrong)['reason'],'local_review_validation_failed');self.assertEqual(self.q.ledger.read()[0],self.prior);self.assertEqual(self.client.post(PATH+'/admit',json=self.payload).status_code,403)
    def test_validation_complete_readonly_then_queue_no_provider_retry(self):
        d=self.submit();self.assertEqual(d['state'],'review_complete_validated',d);self.assertEqual(self.q.ledger.read()[0],self.prior)
        a=self.submit('admit');self.assertEqual(a['state'],'reviewed_receipt_admitted',a);after=self.q.ledger.read()[0];self.assertEqual(after['speaker_attempts'],self.prior['speaker_attempts']);self.assertEqual(after['jobs']['299']['state'],'queued');self.assertEqual(after['manual_owner_speaker_reviews']['299']['cast_receipt']['remaining_collisions'],[]);out=self.reviewer.resolve(self.source,299);self.assertEqual(out['audit']['review_status'],'verified_owner_source_receipt');self.assertTrue(out['audit']['manual_cast_verified']);self.assertEqual(self.provider_calls,[]);self.assertEqual(self.submit('admit')['state'],'reviewed_receipt_admitted');self.assertEqual(self.q.ledger.read()[0],after)
    def test_298_not_approved_and_gpu_held_never_queue(self):
        with patch('hosted_forward_owner_plan.approved_chapter',return_value=False):self.assertEqual(self.submit('admit')['reason'],'chapter_298_or_shared_worker_not_settled');self.assertEqual(self.q.ledger.read()[0],self.prior)
        def op(d):d['gpu_hold']={'code':'actual-quota'};return True,None
        self.q.ledger.mutate(op);before=self.q.ledger.read()[0];self.assertEqual(self.submit('admit')['reason'],'chapter_298_or_shared_worker_not_settled');self.assertEqual(self.q.ledger.read()[0],before)
    def test_drift_after_admission_never_falls_back_or_calls_provider(self):
        self.assertEqual(self.submit('admit')['state'],'reviewed_receipt_admitted');self.source.cached['raw']['299']+='Changed synthetic text.';out=self.reviewer.resolve(self.source,299);self.assertIsNone(out['plan']);self.assertFalse(out['audit']['legacy_fallback']);self.assertEqual(self.provider_calls,[])
    def test_known_source_ambiguity_cannot_disappear_through_analyzer_drift(self):
        from hosted_visual_worker import digest
        with patch('hosted_speaker_auto.KNOWN_299_SOURCE_SHA',digest(self.raw299.encode())),patch('hosted_speaker_auto.KNOWN_299_AMBIGUOUS_CUE','107:140'):
            d=self.submit('admit');self.assertEqual(d['reason'],'review_remains_ambiguous');self.assertEqual(d['unresolved_ids'],['107:140']);self.assertEqual(self.q.ledger.read()[0],self.prior)
    def test_bad_cast_scene_boundaries_never_queue(self):
        d=self.submit('admit',{**self.payload,'cast_scenes':[[0,45],[45,len(self.raw299)]]});self.assertEqual(d['state'],'held');self.assertEqual(self.q.ledger.read()[0],self.prior)
if __name__=='__main__':unittest.main()
