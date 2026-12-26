import tempfile,unittest
from pathlib import Path
from hosted_sources import SourceArchive,encode_sources
from services.private_archive import ArchiveError

def old(speaker,text,voice='am_fenrir'):
    return dict(speaker=speaker,text=text,spoken_text=text,emotion='neutral',speed=1.0,voice=voice)

class Backend:
    def __init__(self,doc):self.data=encode_sources(doc,b'x'*32)
    def get(self,object_id,path):path.write_bytes(self.data)

def archive(raw,legacy):
    return SourceArchive(Backend({'schema':1,'raw':{'1':{'text':raw}},'plans':{'1':legacy}}),b'x'*32,'source_id')

class TestSpeakerAttribution(unittest.TestCase):
    def test_hosted_entrypoint_restores_attribution_and_narrator(self):
        raw='Alice rested. “Stay here,” said Alice. Bob listened.'
        plan=archive(raw,[old('Bob','Alice rested.'),old('Bob','Stay here,'),old('Bob','Bob listened.')]).plan(1)
        self.assertEqual([x['speaker'] for x in plan],['narrator','Alice','narrator'])
        self.assertEqual(plan[1]['spoken_text'],'Stay here,')
        self.assertIn('said Alice.',plan[2]['text'])
        self.assertEqual(plan[0]['voice'],'am_adam')
        self.assertEqual(plan[1]['attribution']['confidence'],'high')
    def test_unknown_is_neutral_not_fabricated(self):
        plan=archive('“Bob, wait.”',[old('Bob','Bob, wait.')]).plan(1)
        self.assertEqual(plan[0]['speaker'],'Unknown speaker')
        self.assertEqual(plan[0]['voice'],'am_adam')
        self.assertEqual(plan[0]['attribution']['confidence'],'unresolved')
    def test_thought_and_speech_distinct(self):
        raw='Alice thought, ‘I will stay.’ “Go,” said Bob.'
        plan=archive(raw,[old('Alice','I will stay.'),old('Bob','Go,')]).plan(1)
        thought=next(x for x in plan if x['kind']=='thought')
        self.assertEqual(thought['speaker'],'Alice')
        self.assertEqual(next(x for x in plan if x['kind']=='dialogue')['speaker'],'Bob')
        self.assertTrue(all(x['speaker']=='narrator' for x in plan if x['kind']=='narration'))
    def test_alias_and_verbatim_spans(self):
        raw='Cheongmyeong said, “I’m not leaving!”\n\nLater, he waited.'
        plan=archive(raw,[old('Chung Myung','I’m not leaving!','am_puck')]).plan(1)
        quote=next(x for x in plan if x['kind']=='dialogue')
        self.assertEqual(quote['speaker'],'Chung Myung')
        self.assertEqual(quote['voice'],'am_puck')
        for x in plan:self.assertEqual(raw[x['source_start']:x['source_end']],x['text'])
        self.assertEqual(''.join(raw[x['source_start']:x['source_end']] for x in plan).replace(' ', '').replace('\n',''),raw.replace(' ','').replace('\n',''))
    def test_conflicting_attribution_is_not_guessed(self):
        plan=archive('Alice said, “Stay,” said Bob.',[old('Alice','Stay,')]).plan(1)
        quote=next(x for x in plan if x['kind']=='dialogue')
        self.assertEqual(quote['speaker'],'Unknown speaker')
    def test_unbalanced_dialogue_rejected_before_gpu(self):
        with self.assertRaises(ArchiveError):archive('Alice said, “Stay.',[old('Alice','Stay.')]).plan(1)
    def test_missing_raw_source_rejected(self):
        a=SourceArchive(Backend({'schema':1,'raw':{},'plans':{'1':[old('Bob','Stay.')]}}),b'x'*32,'source_id')
        with self.assertRaises(ArchiveError):a.plan(1)
    def test_delayed_attribution_with_relative_clause(self):
        raw='Alice, who saw it, slowly said, “Wait.”'
        plan=archive(raw,[old('Bob','Wait.')]).plan(1)
        quote=next(x for x in plan if x['kind']=='dialogue')
        self.assertEqual(quote['speaker'],'Alice')
        self.assertEqual(quote['attribution']['confidence'],'high')
    def test_action_subject_supports_existing_model_proposal(self):
        raw='Alice frowned at Bob.\n\n“Stay here.”'
        plan=archive(raw,[old('Alice','Stay here.')]).plan(1)
        quote=next(x for x in plan if x['kind']=='dialogue')
        self.assertEqual(quote['speaker'],'Alice')
        self.assertEqual(quote['attribution']['confidence'],'corroborated')
    def test_action_object_is_not_verification(self):
        raw='Alice frowned at Bob.\n\n“Stay here.”'
        plan=archive(raw,[old('Bob','Stay here.')]).plan(1)
        self.assertEqual(next(x for x in plan if x['kind']=='dialogue')['speaker'],'Unknown speaker')
    def test_unresolved_dialogue_is_held_before_gpu(self):
        a=archive('“Wait.”',[old('Alice','Wait.')])
        self.assertEqual(a.status(1),'source_attribution_review')
        with self.assertRaises(ArchiveError):a.render_plan(1)
    def test_verified_dialogue_is_ready(self):
        a=archive('“Wait,” said Alice.',[old('Alice','Wait,')])
        self.assertEqual(a.status(1),'analyzed_ready')
        self.assertTrue(a.render_plan(1))
    def test_bad_source_has_diagnostic_state(self):
        a=archive('Alice said, “Wait.',[old('Alice','Wait.')])
        self.assertEqual(a.status(1),'source_attribution_invalid')
    def test_flashback_dash_is_not_plain_narration(self):
        raw='Alice remembered the warning.\n\n-You cannot pass.'
        a=archive(raw,[old('Bob','-You cannot pass.')])
        quote=next(x for x in a.plan(1) if x['kind']=='remembered_dialogue')
        self.assertEqual(quote['speaker'],'Unknown speaker')
        self.assertEqual(a.status(1),'source_attribution_review')
    def test_forward_action_corroborates_but_not_object(self):
        raw='“Wake up!” Alice jumped out of her chair. Bob listened.'
        plan=archive(raw,[old('Alice','Wake up!')]).plan(1)
        self.assertEqual(next(x for x in plan if x['kind']=='dialogue')['speaker'],'Alice')
        self.assertEqual(archive(raw,[old('Bob','Wake up!')]).status(1),'source_attribution_review')
    def test_shadow_mode_reports_uncertainty_without_replacing_legacy(self):
        a=archive('“Wait.”',[old('Alice','Wait.')]);a.mode='shadow'
        self.assertEqual(a.status(1),'analyzed_ready')
        self.assertEqual(a.render_plan(1),[old('Alice','Wait.')])
        self.assertTrue(a.review_summary(1)['legacy_fallback'])
        self.assertEqual(a.review_summary(1)['unresolved'],1)

    def test_known_site_footer_is_not_narrated(self):
        raw='Alice said, “Wait.”\\n\\nReturn of the Mount Hua Sect\\n\\nSupported formats: .png, .jpg, .jpeg, .webp, .gifAllowed hosts: postimg.cc, imgur.com\\n\\nHelp us keep the community safe\\n\\nThis action cannot be undone\\n\\nAre you sure you want to delete this comment? This will permanently remove the comment and all its replies if any.'.replace('\\n','\n')
        plan=archive(raw,[old('Alice','Wait.')]).plan(1)
        self.assertFalse(any('Supported formats' in x['text'] for x in plan))
        self.assertFalse(any('Return of the Mount Hua Sect' in x['text'] for x in plan))

    def test_subordinate_reporting_clause_does_not_become_speaker_name(self):
        raw='When Alice shouted, shocked, Bob nodded and said, “Wait.”'
        plan=archive(raw,[old('Alice','Wait.'),old('Bob','Other words.')]).plan(1)
        self.assertEqual(next(x for x in plan if x['kind']=='dialogue')['speaker'],'Bob')

    def test_inline_title_is_narration_not_inner_thought(self):
        raw='Alice wanted to be the ‘Best in the World’ champion. “I will try,” said Alice.'
        plan=archive(raw,[old('Alice','I will try,')]).plan(1)
        self.assertEqual([x['kind'] for x in plan],['narration','dialogue','narration'])
        self.assertIn('‘Best in the World’',plan[0]['text'])
if __name__=='__main__':unittest.main()

