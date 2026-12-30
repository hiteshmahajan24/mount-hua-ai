"""One exact intentionally uncertain source thought, no guessed character or general bypass."""
import copy,unittest
from unittest.mock import patch
from hosted_visual_worker import digest
from hosted_speaker_auto import content_hash,AMBIGUITY_MODE_299
from hosted_qwen_render import build_manifest
import test_owner_speaker_review_299 as prior

class IntentionalAmbiguityTests(unittest.TestCase):
    login=prior.OwnerReview299.login;submit=prior.OwnerReview299.submit
    def setUp(self):
        prior.OwnerReview299.setUp(self);self.raw299=self.raw299+'\n\nSynthetic observers could not know who spoke.\n\n‘Could this have happened?’\n\nThe uncertain memory was never explained.';self.source.cached['raw']['299']=self.raw299;plan=self.source.plan(299);cue=next(c for c in plan if c['kind']=='thought');self.assertEqual(cue['speaker'],'Unknown speaker');self.cue=cue;a,b=cue['source_start'],cue['source_end'];before=self.raw299.rfind('Synthetic observers',0,a);after=self.raw299.index('The uncertain memory',b);spans=((before,a-2),(after,len(self.raw299)));rawsha=digest(self.raw299.encode());ident=f'{a}:{b}';self.sourcepatch=patch.multiple('hosted_speaker_auto',KNOWN_299_SOURCE_SHA=rawsha,KNOWN_299_AMBIGUOUS_CUE=ident,KNOWN_299_AMBIGUOUS_SPANS=spans);self.sourcepatch.start();self.addCleanup(self.sourcepatch.stop)
        attempt=content_hash(self.raw299,self.legacy)
        def op(d):d['speaker_attempts']={attempt:{'chapter':299,'status':'unavailable','attempt_count':1,'at':1}};return True,None
        self.q.ledger.mutate(op);self.prior=self.q.ledger.read()[0];ctx=self.client.get(prior.PATH).json();self.assertEqual(ctx['state'],'review_context_verified',ctx);self.payload={'confirm':True,'context':ctx['context'],'decisions':self.decisions,'cast_scenes':[[0,len(self.raw299)]]};self.ambiguity={'confirm_source_uncertainty':True,'mode':AMBIGUITY_MODE_299,'cue':ident,'source_sha256':rawsha,'cue_sha256':digest(self.raw299[a:b].encode()),'evidence':[{'start':x,'end':y,'sha256':digest(self.raw299[x:y].encode())} for x,y in spans],'speaker':'Unknown speaker','kind':'thought','voice':'am_adam','delivery':'narrator_neutral'}
    def test_explicit_exact_unknown_neutral_preserves_wording_and_old_attempt(self):
        self.assertEqual(self.submit()['reason'],'review_remains_ambiguous');body={**self.payload,'ambiguity':self.ambiguity};d=self.submit('validate',body);self.assertEqual(d['state'],'review_complete_validated',d);self.assertTrue(d['intentional_ambiguity_preserved']);self.assertEqual(self.q.ledger.read()[0],self.prior)
        a=self.submit('admit',body);self.assertEqual(a['state'],'reviewed_receipt_admitted',a);out=self.reviewer.resolve(self.source,299);resolved=next(c for c in out['plan'] if c['source_start']==self.cue['source_start']);self.assertEqual(resolved['speaker'],'Unknown speaker');self.assertEqual(resolved['kind'],'thought');self.assertEqual(resolved['text'],self.cue['text']);self.assertEqual(resolved['spoken_text'],self.cue['spoken_text']);self.assertEqual(resolved['attribution']['confidence'],'source_intentionally_ambiguous');self.assertEqual(resolved['voice'],'am_adam');manifest=build_manifest(out['plan'],'fixture-job');rendered=next(c for c in manifest['artifacts'] if c['text']==resolved['spoken_text']);self.assertEqual(rendered['voice'],'Ryan');self.assertEqual(rendered['emotion'],'neutral');self.assertEqual(rendered['delivery'],'natural');self.assertEqual(self.q.ledger.read()[0]['speaker_attempts'],self.prior['speaker_attempts']);self.assertEqual(self.provider_calls,[])
    def test_wrong_named_actor_evidence_or_voice_held_no_queue(self):
        for key,value in [('speaker','Chung Myung'),('cue_sha256','f'*64),('voice','am_puck'),('delivery','whisper'),('confirm_source_uncertainty',False),('evidence',[])]:
            with self.subTest(key=key):d=self.submit('admit',{**self.payload,'ambiguity':{**self.ambiguity,key:value}});self.assertEqual(d['state'],'held');self.assertEqual(self.q.ledger.read()[0],self.prior)
    def test_annotation_never_reclassifies_other_unresolved_cues(self):
        b={**self.payload,'decisions':self.decisions[:1],'ambiguity':self.ambiguity};d=self.submit('admit',b);self.assertEqual(d['reason'],'review_remains_ambiguous');self.assertEqual(len(d['unresolved_ids']),1);self.assertEqual(self.q.ledger.read()[0],self.prior)
if __name__=='__main__':unittest.main()
