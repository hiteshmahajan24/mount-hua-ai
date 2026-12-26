import unittest
from hosted_speaker_auto import DurableSpeakerReviewer
from hosted_speaker_review import make_artifact
from hosted_sources import SourceArchive
from hosted_render_jobs import JobLedger
from hosted_catalog import encode

class Meta:
    def __init__(self,key):
        self.doc=encode('jobs',{'schema':1,'jobs':{}},key);self.rev=1
    def read(self,id):return self.doc,str(self.rev)
    def replace(self,id,data,tag):
        if tag!=str(self.rev):raise ValueError('stale')
        self.doc=data;self.rev+=1

def source(mode='enforce',suffix=''):
    key=b'x'*32;a=SourceArchive(None,key,'source_id',mode=mode)
    raw='Alice and Bob argued.\\n\\n“Wait!”\\n\\nAlice remained furious.'.replace('\\n','\n')+suffix
    cue={'speaker':'Alice','text':'Wait!','spoken_text':'Wait!','voice':'am_fenrir','emotion':'angry','speed':1}
    a.cached={'schema':1,'raw':{'1':{'text':raw}},'plans':{'1':[cue]}}
    return a

class TestAutomaticSpeakerReview(unittest.TestCase):
    def setUp(self):
        self.key=b'x'*32;self.meta=Meta(self.key);self.ledger=JobLedger(self.meta,self.key,'jobs_id')
    def test_one_request_persisted_and_reused(self):
        calls=[]
        def provider(raw,legacy,plan):
            calls.append(1)
            q=next(c for c in plan if c['kind']=='dialogue')
            return make_artifact(raw,legacy,plan,{'decisions':[{'id':f"{q['source_start']}:{q['source_end']}",'speaker':'Alice','evidence':'Alice remained furious.','confidence':'high'}]})
        first=DurableSpeakerReviewer(self.ledger,provider).resolve(source(),1)
        second=DurableSpeakerReviewer(self.ledger,provider).resolve(source(),1)
        self.assertEqual(len(calls),1)
        self.assertEqual(first['plan'],second['plan'])
        self.assertEqual(first['audit']['review_status'],'verified')
    def test_failure_durable_no_retry_and_other_content_cooldown(self):
        calls=[]
        def provider(*args):
            calls.append(1);raise RuntimeError('temporary unavailable')
        reviewer=DurableSpeakerReviewer(self.ledger,provider)
        first=reviewer.resolve(source(),1)
        self.assertIsNone(first['plan'])
        second=reviewer.resolve(source(mode='shadow'),1)
        self.assertTrue(second['audit']['legacy_fallback'])
        self.assertEqual(len(calls),1)
        other=reviewer.resolve(source(suffix=' Later.'),1)
        self.assertTrue(other['deferred'])
        self.assertEqual(len(calls),1)

    def test_future_collision_repair_keeps_incumbent_and_persists_profile(self):
        from hosted_speaker_auto import future_cast
        raw='Baek Cheon said, “Wait.”\\n\\nJin Geum-Ryong said, “Go.”'.replace('\\n','\n')
        p=[{'speaker':'Baek Cheon','voice':'am_fenrir','kind':'dialogue','source_start':17,'source_end':24},{'speaker':'Jin Geum-Ryong','voice':'am_fenrir','kind':'dialogue','source_start':45,'source_end':50}]
        result,audit=future_cast(self.ledger,p,296)
        self.assertEqual(result[0]['voice'],'am_fenrir')
        self.assertEqual(result[1]['qwen_voice'],'Aiden')
        self.assertEqual(audit['cast_collisions'],0)
        self.assertEqual(self.ledger.read()[0]['speaker_cast_registry']['jin geum ryong']['voice'],'Aiden')
        nextplan=[{'speaker':'Jin Geum-Ryong','voice':'am_fenrir','kind':'dialogue','source_start':10,'source_end':20}]
        again,_=future_cast(self.ledger,nextplan,297)
        self.assertEqual(again[0]['qwen_voice'],'Aiden')
    def test_no_random_cast_when_candidate_collides(self):
        from hosted_speaker_auto import future_cast
        p=[{'speaker':'Baek Cheon','voice':'am_fenrir','kind':'dialogue','source_start':10,'source_end':20},{'speaker':'Jin Geum-Ryong','voice':'am_fenrir','kind':'dialogue','source_start':30,'source_end':40},{'speaker':'Jo Gul','voice':'am_liam','kind':'dialogue','source_start':50,'source_end':60}]
        result,audit=future_cast(self.ledger,p,296)
        self.assertGreater(audit['cast_collisions'],0)
        self.assertNotIn('qwen_voice',result[1])
        self.assertNotIn('speaker_cast_registry',self.ledger.read()[0])
if __name__=='__main__':unittest.main()

