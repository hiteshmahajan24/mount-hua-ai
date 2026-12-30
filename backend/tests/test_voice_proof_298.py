"""Owner-only exact prior voice proof; synthetic source and stored receipts."""
import unittest,copy
from types import SimpleNamespace
from hosted_reader import VOICE_PROOF_298_VERSION,prior_voice_proof_298
from hosted_speaker_attribution import resolve_plan
from hosted_speaker_review import cue_id
from hosted_local_speaker_review import make_local_receipt
from hosted_sources import SourceArchive
from hosted_visual_worker import canonical,digest
from hosted_qwen_render import build_manifest
import test_reference_registration as fixture

PATH='/api/recovery/voice-proof-298'
class VoiceProofTests(unittest.TestCase):
    login=fixture.RegistrationTests.login
    def setUp(self):
        fixture.RegistrationTests.setUp(self);self.raw='Lee Song-Baek looked toward the audience.\n\n"We should go."\n\nThe audience watched the platform.\n\n"Agreed."\n\nLee Song-Baek waited in the hall.';self.legacy=[{'text':'We should go.','speaker':'Lee Song-Baek','voice':'am_liam','emotion':'neutral','speed':1.0},{'text':'Agreed.','speaker':'Unnamed tournament audience / crowd','voice':'am_eric','emotion':'neutral','speed':1.0}];plan=resolve_plan(self.raw,self.legacy);dec=[{'id':cue_id(plan[1]),'speaker':'Lee Song-Baek','kind':'dialogue','evidence_start':0,'evidence_end':41,'rationale':'Synthetic explicit context supports named speaker.','voice':'am_liam'},{'id':cue_id(plan[3]),'speaker':'Unnamed tournament audience / crowd','kind':'dialogue','evidence_start':60,'evidence_end':94,'rationale':'Synthetic explicit audience context.','voice':'am_eric'}];receipt=make_local_receipt(self.raw,self.legacy,plan,dec,reviewed=True);self.source=SourceArchive(self.mem,self.inputs.key,'synthetic-source',mode='enforce');self.source.cached={'schema':1,'raw':{'298':self.raw},'plans':{'298':self.legacy},'local_speaker_reviews':{'298':receipt}};self.reader.broker.source=self.source;self.reader.broker.ledger=self.q.ledger
    def checkpoint(self,*,bad=False):
        plan=self.source.plan(298);ph=digest(canonical(plan));mh=digest(canonical(build_manifest(plan,VOICE_PROOF_298_VERSION)))
        def op(d):d['jobs']['298']={'job':VOICE_PROOF_298_VERSION,'state':'complete','audio_checkpoints':{'context':{'plan_sha256':ph,'manifest_sha256':'f'*64 if bad else mh}}};return True,None
        self.q.ledger.mutate(op)
    def test_readonly_real_owner_route_prior_local_receipt_not_claim_rendered(self):
        self.assertEqual(self.client.get(PATH).status_code,401);self.login();before=self.q.ledger.read()[0];r=self.client.get(PATH);self.assertEqual(r.status_code,200,r.text);d=r.json();self.assertEqual(d['state'],'verified');self.assertFalse(d['checkpoint_plan_manifest_verified']);self.assertIsNone(d['manifest_sha256']);self.assertEqual([x['qwen_preset'] for x in d['roles']],['Aiden','Eric']);self.assertTrue(all(x['proof']=='validated_prior_source_review_not_rendered_proof' for x in d['roles']));self.assertNotIn('We should go',r.text);self.assertNotIn('Agreed',r.text);self.assertEqual(self.q.ledger.read()[0],before);self.assertEqual(self.client.post(PATH,json={},headers=self.login()).status_code,405)
    def test_checkpoint_both_hashes_match_exact_manifest(self):
        self.login();self.checkpoint();before=self.q.ledger.read()[0];d=self.client.get(PATH).json();self.assertTrue(d['checkpoint_plan_manifest_verified'],d);self.assertTrue(all(x['proof']=='archive_checkpoint_plan_and_manifest' for x in d['roles']));self.assertEqual(self.q.ledger.read()[0],before)
    def test_bad_checkpoint_never_falls_back(self):
        self.login();self.checkpoint(bad=True);d=self.client.get(PATH).json();self.assertEqual(d['state'],'held');self.assertEqual(d['reason'],'prior_checkpoint_identity_changed');self.assertEqual(d['roles'],[])
    def test_missing_review_held_and_stale_catalog_held(self):
        self.login();self.source.cached.pop('local_speaker_reviews');d=self.client.get(PATH).json();self.assertEqual(d['state'],'held');self.assertEqual(d['roles'],[]);self.store.chapters['298']['archive']['state']='pending';d=self.client.get(PATH).json();self.assertEqual(d['reason'],'prior_archive_unverified')
    def test_conflicting_mapping_never_selected(self):
        self.login();actual=self.source.plan(298);extra=copy.deepcopy(actual[1]);extra['voice']='am_puck';actual.append(extra);self.source.plan=lambda ch:actual;d=self.client.get(PATH).json();self.assertEqual(d['state'],'partial');self.assertEqual(d['roles'][0]['state'],'held');self.assertEqual(d['roles'][1]['state'],'verified')
if __name__=='__main__':unittest.main()
