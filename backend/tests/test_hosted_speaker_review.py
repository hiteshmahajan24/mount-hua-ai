import unittest
from hosted_speaker_attribution import resolve_plan
from services.private_archive import ArchiveError

def old(speaker,text,voice='am_fenrir'):
    return dict(speaker=speaker,text=text,spoken_text=text,emotion='angry',speed=1.0,voice=voice)

class TestIndependentSpeakerReview(unittest.TestCase):
    RAW='Alice and Bob debated for a while.\\n\\n“Wait!”\\n\\nAlice remained furious.'
    def setUp(self):
        self.raw=self.RAW.replace('\\n','\n')
        self.legacy=[old('Alice','Wait!')]
        self.plan=resolve_plan(self.raw,self.legacy)
        self.index=next(i for i,c in enumerate(self.plan) if c['kind']=='dialogue')
    def decision(self,speaker='Alice',evidence='Alice remained furious.'):
        row=self.plan[self.index]
        return {'id':f"{row['source_start']}:{row['source_end']}",'speaker':speaker,'evidence':evidence,'confidence':'high'}
    def test_unresolved_only_and_no_legacy_proposal_in_payload(self):
        from hosted_speaker_review import build_request
        request=build_request(self.raw,self.legacy,self.plan)
        self.assertEqual(len(request['items']),1)
        self.assertNotIn('legacy',str(request).lower())
        self.assertEqual(request['items'][0]['id'],self.decision()['id'])
    def test_grounded_independent_agreement_preserves_words(self):
        from hosted_speaker_review import make_artifact,apply_artifact
        art=make_artifact(self.raw,self.legacy,self.plan,{'decisions':[self.decision()]})
        revised=apply_artifact(self.raw,self.legacy,self.plan,art)
        self.assertEqual(revised[self.index]['speaker'],'Alice')
        self.assertEqual(revised[self.index]['attribution']['confidence'],'model_corroborated')
        self.assertEqual([x['text'] for x in revised],[x['text'] for x in self.plan])
    def test_forged_evidence_or_disagreement_does_not_assign(self):
        from hosted_speaker_review import make_artifact,apply_artifact
        for dec in (self.decision(evidence='Alice said to wait.'),self.decision(speaker='Bob',evidence='Alice and Bob debated for a while.'),self.decision(evidence='“Wait!”')):
            art=make_artifact(self.raw,self.legacy,self.plan,{'decisions':[dec]})
            self.assertEqual(art['decisions'],[])
            self.assertEqual(apply_artifact(self.raw,self.legacy,self.plan,art)[self.index]['speaker'],'Unknown speaker')
    def test_stale_source_hash_and_duplicate_ids_rejected(self):
        from hosted_speaker_review import make_artifact,apply_artifact
        with self.assertRaises(ArchiveError):make_artifact(self.raw,self.legacy,self.plan,{'decisions':[self.decision(),self.decision()]})
        art=make_artifact(self.raw,self.legacy,self.plan,{'decisions':[self.decision()]})
        with self.assertRaises(ArchiveError):apply_artifact(self.raw+' Change.',self.legacy,self.plan,art)
    def test_explicit_contradiction_cannot_be_overridden(self):
        from hosted_speaker_review import make_artifact
        raw='Alice said, “Wait,” said Bob.'
        p=resolve_plan(raw,self.legacy); row=next(c for c in p if c['kind']=='dialogue')
        response={'decisions':[{'id':f"{row['source_start']}:{row['source_end']}",'speaker':'Alice','evidence':'Alice said,','confidence':'high'}]}
        with self.assertRaises(ArchiveError):make_artifact(raw,self.legacy,p,response)
    def test_free_and_consent_flags_gate_provider_calls(self):
        from hosted_speaker_review import review_gemini
        from unittest.mock import patch
        with patch('hosted_speaker_review.urllib.request.build_opener') as opener:
            with self.assertRaises(ArchiveError):
                review_gemini(self.raw,self.legacy,self.plan,'x'*40,free_confirmed=True,text_consent=False)
            opener.assert_not_called()
    def test_provider_503_one_attempt_no_fallback(self):
        from hosted_speaker_review import review_gemini
        from unittest.mock import patch
        import urllib.error
        with patch('hosted_speaker_review.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=urllib.error.HTTPError('https://generativelanguage.googleapis.com',503,'unavailable',{},None)
            with self.assertRaisesRegex(ArchiveError,'HTTP 503'):
                review_gemini(self.raw,self.legacy,self.plan,'x'*40,free_confirmed=True,text_consent=True)
            opener.return_value.open.assert_called_once()
if __name__=='__main__':unittest.main()

