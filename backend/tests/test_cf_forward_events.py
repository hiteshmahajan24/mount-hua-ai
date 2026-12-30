"""Actual private route/normal plan event integration; synthetic outcome only."""
import unittest,types
from unittest.mock import patch,Mock
from hosted_visual_worker import VisualWorker
from hosted_story_art import ArtError
import test_cf_forward_chain as fixture
import hosted_cf_forward_chain as fc

class ForwardEventTests(unittest.TestCase):
    login=fixture.ForwardContractTests.login
    def setUp(self):fixture.ForwardContractTests.setUp(self);self.headers=self.login()
    def test_actual_qa_publication_route_triggers_only_after_verified_success(self):
        broker=self.reader.broker;broker.cf_forward_wake=Mock();broker.wake=Mock();path=f'/api/art/298/{fixture.fixture.VERSION}/review/publish'
        with patch('hosted_visual_qa.publish',side_effect=ArtError('synthetic held')):
            r=self.client.post(path,json={'candidate':'x','confirm':True},headers=self.headers);self.assertEqual(r.status_code,409);broker.cf_forward_wake.assert_not_called();broker.wake.assert_not_called()
        with patch('hosted_visual_qa.publish',return_value={'state':'approved_verified','scene_count':1,'art_revision':'8'*32}):
            r=self.client.post(path,json={'candidate':'x','confirm':True},headers=self.headers);self.assertEqual(r.status_code,200);broker.cf_forward_wake.assert_called_once();broker.wake.assert_called_once()
        with patch.dict('os.environ',{fc.FLAG:'0'}),patch('hosted_visual_qa.publish',return_value={'state':'approved_verified'}):
            self.client.post(path,json={'candidate':'x','confirm':True},headers=self.headers);broker.cf_forward_wake.assert_called_once();broker.wake.assert_called_once()
    def test_private_status_no_secret_and_requires_auth(self):
        r=self.client.get(fc.API);self.assertEqual(r.status_code,200);self.assertEqual(r.json()['state'],'policy_authorized');self.assertNotIn(self.cfg.token,r.text);self.assertNotIn('credential_fingerprint',r.text);self.client.cookies.clear();self.assertEqual(self.client.get(fc.API).status_code,401)
    def test_actual_visual_worker_bound_plan_event_never_allocates_colab_when_enabled(self):
        row=self.q.ledger.read()[0]['art_jobs'][self.key299];queue=types.SimpleNamespace(pending=lambda:[row],ledger=self.q.ledger,bind_semantic=Mock(),wait_for_inputs=Mock(),claim_free_colab=Mock(return_value=None));inputs=types.SimpleNamespace(prepare=lambda r:([],{},'synthetic-plan',r['scenes']));worker=VisualWorker(queue,inputs,None,None,{'base_revision':'fixture'});worker.cf_forward_wake=Mock();self.assertFalse(worker.run_one());worker.cf_forward_wake.assert_called_once();queue.claim_free_colab.assert_not_called()
        with patch.dict('os.environ',{fc.FLAG:'0'}):self.assertFalse(worker.run_one());queue.claim_free_colab.assert_called_once();worker.cf_forward_wake.assert_called_once()
if __name__=='__main__':unittest.main()
