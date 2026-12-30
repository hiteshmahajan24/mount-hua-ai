"""Synthetic actual private owner review and render-manifest validation.
No general override of high confidence speaker attribution.
"""
import copy,unittest
from unittest.mock import patch
from hosted_visual_worker import canonical,digest
from hosted_qwen_render import build_manifest
from hosted_speaker_auto import HIGH_CORRECTION_MODE_299
import test_intentional_ambiguity_299 as prior

class ExactCorrectionTests(unittest.TestCase):
    login=prior.IntentionalAmbiguityTests.login;submit=prior.IntentionalAmbiguityTests.submit
    def setUp(self):
        prior.IntentionalAmbiguityTests.setUp(self)
        original=self.source.plan;target=next(c for c in original(299) if c['kind']=='dialogue');a,b=target['source_start'],target['source_end'];self.correction_cue=f'{a}:{b}';self.target=copy.deepcopy(target);first=(0,a-2);second=(b+2,self.raw299.index('\n\n',b+2));spans=[(x,y,digest(self.raw299[x:y].encode())) for x,y in (first,second)]
        self.highpatch=patch.multiple('hosted_speaker_auto',KNOWN_299_HIGH_SOURCE_SHA=digest(self.raw299.encode()),KNOWN_299_HIGH_CUE=self.correction_cue,KNOWN_299_HIGH_CUE_SHA=digest(self.raw299[a:b].encode()),KNOWN_299_HIGH_SPANS=tuple(spans));self.highpatch.start();self.addCleanup(self.highpatch.stop)
        def corrected_base(ch):
            plan=original(ch)
            if ch==299:
                c=next(c for c in plan if c['source_start']==a and c['source_end']==b)
                c.update(speaker='Chung Myung',voice='am_puck',attribution={'confidence':'high','method':'fixture_incorrect_attribution'})
            return plan
        self.source.plan=corrected_base
        ctx=self.client.get('/api/recovery/voice-review-299').json();self.assertEqual(ctx['state'],'review_context_verified',ctx)
        self.payload.update(context=ctx['context'],decisions=[r for r in self.decisions if r['id']!=self.correction_cue],ambiguity=self.ambiguity)
        self.correction={'confirm_source_correction':True,'mode':HIGH_CORRECTION_MODE_299,'cue':self.correction_cue,'source_sha256':digest(self.raw299.encode()),'cue_sha256':digest(self.raw299[a:b].encode()),'evidence':[{'start':x,'end':y,'sha256':h} for x,y,h in spans],'from_speaker':'Chung Myung','from_voice':'am_puck','speaker':'Lee Song-Baek','voice':'am_liam','kind':'dialogue'}
        self.before=self.q.ledger.read()[0]
    def test_exact_high_correction_owner_review_and_qwen_manifest(self):
        self.assertIn(self.correction_cue,self.submit()['unresolved_ids'])
        self.assertEqual(self.q.ledger.read()[0],self.before)
        body={**self.payload,'high_correction':self.correction};v=self.submit('validate',body);self.assertEqual(v['state'],'review_complete_validated',v);self.assertTrue(v['explicit_high_correction_verified']);self.assertEqual(self.q.ledger.read()[0],self.before)
        a=self.submit('admit',body);self.assertEqual(a['state'],'reviewed_receipt_admitted',a);d=self.q.ledger.read()[0];r=d['manual_owner_speaker_reviews']['299'];self.assertEqual(r['high_correction'],self.correction);self.assertEqual(r['high_correction_sha256'],digest(canonical(self.correction)));self.assertEqual(d['speaker_attempts'],self.before['speaker_attempts']);out=self.reviewer.resolve(self.source,299);self.assertEqual(out['audit']['review_status'],'verified_owner_source_receipt',out['audit'])
        c=next(c for c in out['plan'] if f"{c['source_start']}:{c['source_end']}"==self.correction_cue);self.assertEqual(c['speaker'],'Lee Song-Baek');self.assertEqual(c['voice'],'am_liam');self.assertEqual(c['qwen_voice'],'Aiden');self.assertEqual(c['text'],self.target['text']);self.assertEqual(c['spoken_text'],self.target['spoken_text']);self.assertEqual(c['kind'],'dialogue');self.assertEqual(c['attribution']['method'],HIGH_CORRECTION_MODE_299);self.assertEqual(next(x for x in build_manifest(out['plan'],'fixture')['artifacts'] if x['text']==c['spoken_text'])['voice'],'Aiden');self.assertEqual(self.provider_calls,[])
    def test_missing_wrong_or_ordinary_high_override_held(self):
        for bad in [{**self.correction,'cue_sha256':'0'*64},{**self.correction,'voice':'am_puck'},{**self.correction,'speaker':'Chung Myung'},{**self.correction,'evidence':[]},{**self.correction,'confirm_source_correction':False},{**self.correction,'cue':self.ambiguity['cue']}]:
            self.assertEqual(self.submit('admit',{**self.payload,'high_correction':bad})['state'],'held')
        self.assertEqual(self.submit('admit',{**self.payload,'decisions':self.decisions})['state'],'held');self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_wrong_current_base_and_prior_voice_proof_held(self):
        plan=self.source.plan
        def changed(ch):
            rows=plan(ch)
            if ch==299:next(c for c in rows if f"{c['source_start']}:{c['source_end']}"==self.correction_cue)['attribution']['confidence']='corroborated'
            return rows
        self.source.plan=changed
        c=self.client.get('/api/recovery/voice-review-299').json();body={**self.payload,'context':c['context'],'high_correction':self.correction};self.assertEqual(self.submit('admit',body)['state'],'held');self.assertEqual(self.q.ledger.read()[0],self.before)
    def test_tampered_durable_high_receipt_blocks_render(self):
        self.assertEqual(self.submit('admit',{**self.payload,'high_correction':self.correction})['state'],'reviewed_receipt_admitted')
        def op(d):d['manual_owner_speaker_reviews']['299']['high_correction_sha256']='f'*64;return True,None
        self.q.ledger.mutate(op);out=self.reviewer.resolve(self.source,299);self.assertIsNone(out['plan']);self.assertEqual(self.provider_calls,[])
if __name__=='__main__':unittest.main()
