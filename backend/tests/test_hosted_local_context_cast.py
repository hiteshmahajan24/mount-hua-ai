import unittest
from hosted_speaker_attribution import resolve_plan
from services.private_archive import ArchiveError
def old(speaker,text,voice='am_fenrir'):
    return dict(speaker=speaker,text=text,spoken_text=text,emotion='angry',speed=1.0,voice=voice)
class TestLocalContextAndCast(unittest.TestCase):
    def test_context_review_can_correct_disagreed_remembered_speaker(self):
        from hosted_local_speaker_review import make_local_receipt,apply_local_receipt
        raw='Alice remembered Bob’s warning.\\n\\n-You cannot pass.'.replace('\\n','\n')
        oldplan=[old('Alice','-You cannot pass.'),old('Bob','Warning.','am_liam')]
        plan=resolve_plan(raw,oldplan)
        row=next(c for c in plan if c['kind']=='remembered_dialogue')
        decision={'id':f"{row['source_start']}:{row['source_end']}",'speaker':'Bob','kind':'remembered_dialogue','evidence_start':0,'evidence_end':raw.index('\n'),'rationale':'The remembered warning is Bob’s, not the person remembering it.','voice':'am_liam'}
        receipt=make_local_receipt(raw,oldplan,plan,[decision],reviewed=True)
        revised=apply_local_receipt(raw,oldplan,plan,receipt)
        cue=next(c for c in revised if c['kind']=='remembered_dialogue')
        self.assertEqual(cue['speaker'],'Bob')
        self.assertEqual(cue['voice'],'am_liam')
        self.assertEqual(cue['attribution']['confidence'],'local_context_review')
    def test_collision_requires_approved_unused_scene_preset(self):
        from hosted_cast_review import collisions,make_cast_receipt,apply_cast_receipt
        raw='Alice said, “Wait.”\n\nBob said, “Go.”\n\n'+(' ' * 1000)+'Carol said, “Okay.”'
        oldplan=[old('Alice','Wait.'),old('Bob','Go.'),old('Carol','Okay.','am_liam')]
        plan=resolve_plan(raw,oldplan)
        cut=raw.index('Carol said')
        scenes=[(0,cut),(cut,len(raw))]
        self.assertTrue(collisions(plan,scenes))
        receipt=make_cast_receipt(raw,plan,scenes,[{'speaker':'Bob','preserve':'Alice','profile':'elite_prodigy','voice':'Aiden'}])
        revised=apply_cast_receipt(raw,plan,receipt)
        self.assertFalse(collisions(revised,scenes))
        self.assertEqual(next(c for c in revised if c['speaker']=='Alice')['voice'],'am_fenrir')
        self.assertEqual(next(c for c in revised if c['speaker']=='Bob')['qwen_voice'],'Aiden')
        with self.assertRaises(ArchiveError):make_cast_receipt(raw,plan,[(0,len(raw))],[{'speaker':'Bob','preserve':'Alice','profile':'elite_prodigy','voice':'Aiden'}])
    def test_shadow_gate_leaves_existing_catalog_untouched(self):
        from hosted_render_jobs import RenderBroker
        class Existing:
            def catalog(self):return {'chapters':{'295':{'version':'123'}}}
        class FailIfCalled:
            def status(self,ch):raise AssertionError('Published edition should never reanalyze')
        broker=RenderBroker(None,Existing(),FailIfCalled(),None)
        try:self.assertEqual(broker.queue(295)['state'],'archived_verified')
        finally:broker.pool.shutdown()
if __name__=='__main__':unittest.main()

