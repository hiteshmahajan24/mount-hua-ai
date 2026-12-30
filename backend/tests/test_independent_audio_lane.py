"""Synthetic CF N image batch and actual existing Colab N+1 claim CAS.
No actual provider allocation or user media; existing 42-scene offline fixture.
"""
import ast,pathlib,types,copy,unittest,threading,time,uuid
from unittest.mock import patch
import hosted_cf_298_epoch as ep
import hosted_cloudflare_image as cf
from hosted_art_queue import (active_art,has_ready_earlier_art,cf_epoch_incomplete,independent_cf_audio_scope,independent_audio_claim_valid,INDEPENDENT_LANE_FLAG)
from hosted_gpu_hold import gpu_hold
import test_cf_298_epoch as fixture

# Full checkout uses the true class. Sparse fixture extracts only exact _claim method.
try:from hosted_render_jobs import RenderBroker;claim=RenderBroker._claim;prepare=RenderBroker.prepare_independent_next_source
except ImportError:
    p=pathlib.Path(__file__).with_name('hosted_render_jobs.py');tree=ast.parse(p.read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='RenderBroker');methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in ('_claim','prepare_independent_next_source')];from services.private_archive import ArchiveError;ns=dict(active_art=active_art,has_ready_earlier_art=has_ready_earlier_art,cf_epoch_incomplete=cf_epoch_incomplete,independent_cf_audio_scope=independent_cf_audio_scope,gpu_hold=gpu_hold,time=time,uuid=uuid,ArchiveError=ArchiveError);exec(compile(ast.Module(body=methods,type_ignores=[]),str(p),'exec'),ns);claim=ns['_claim'];prepare=ns['prepare_independent_next_source']
class IndependentLaneTests(unittest.TestCase):
    login=fixture.EpochTests.login;generate=fixture.EpochTests.generate;correct=fixture.EpochTests.correct
    def setUp(self):
        fixture.EpochTests.setUp(self);self.env3=patch.dict('os.environ',{INDEPENDENT_LANE_FLAG:'1'});self.env3.start();self.addCleanup(self.env3.stop);self.actual_broker=types.SimpleNamespace(ledger=self.q.ledger,archive=self.reader.archive,art_queue=self.q,worker_epoch='a'*32,eligible=lambda r:r['chapter'] in (299,300,301,302),earlier_review_hold=lambda d,ch:False)
        def bind(d):d['manual_owner_speaker_reviews']={'299':{'state':'complete','mode':'owner_reviewed_299_source_v1','receipt_sha256':'c'*64}};d['jobs']['299']={'chapter':299,'state':'queued','job':'299-audio-fixture','updated':1};d['jobs']['300']={'chapter':300,'state':'queued','job':'300-audio-fixture','updated':1};return True,None
        self.q.ledger.mutate(bind)
    def test_actual42_images_continue_during_single_299_claim_no_duplicates(self):
        epoch=ep.start(self.reader,self.body);old=ep.reserve;calls=[]
        def reserve(reader,cfg,e,scene,cache,**kw):
            if not calls:
                first=claim(self.actual_broker);self.assertEqual(first['chapter'],299);self.assertIsNotNone(first.get('independent_audio_lane'));self.assertIsNone(claim(self.actual_broker));calls.append(first['claim_id'])
                from services.private_archive import ArchiveError
                with patch.object(self.q.ledger,'read',side_effect=ArchiveError('synthetic ETag read drift')):self.assertIsNone(ep.status(self.reader)['active_request'])
            return old(reader,cfg,e,scene,cache,**kw)
        with patch.object(ep,'reserve',side_effect=reserve):ep.run(self.reader,epoch)
        doc=self.q.ledger.read()[0];e=doc['cloudflare_image_usage']['scene_epoch_298'];self.assertEqual(e['state'],'complete',e);self.assertEqual(doc['art_jobs'][ep.row_key()]['done'],42);self.assertEqual(len(self.sent),42);self.assertEqual(len(set(self.sent)),42);self.assertEqual(doc['jobs']['299']['state'],'running');self.assertEqual(doc['jobs']['300']['state'],'queued');self.assertEqual(doc['jobs']['299']['claim_id'],calls[0]);self.assertIsNone(claim(self.actual_broker));self.assertEqual(len(self.sent),42);ep.run(self.reader,epoch);self.assertEqual(len(self.sent),42)
    def test_provider_429_holds_new_scene_calls_preserves_audio_claim_and_candidate(self):
        self.deny=2;epoch=ep.start(self.reader,self.body);old=ep.reserve;called=False
        def reserve(reader,cfg,e,scene,cache,**kw):
            nonlocal called
            if not called:called=True;self.assertEqual(claim(self.actual_broker)['chapter'],299)
            return old(reader,cfg,e,scene,cache,**kw)
        with patch.object(ep,'reserve',side_effect=reserve):ep.run(self.reader,epoch)
        d=self.q.ledger.read()[0];e=d['cloudflare_image_usage']['scene_epoch_298'];self.assertEqual(e['state'],'paused');self.assertEqual(e['hold']['code'],'cf_provider_rate_limited');self.assertEqual(d['jobs']['299']['state'],'running');self.assertIsNone(claim(self.actual_broker));self.assertLessEqual(len(self.sent),3);saved=list(self.sent);ep.run(self.reader,epoch);self.assertEqual(self.sent,saved)
    def test_cpu_only_n_plus_two_source_prep_exact_once_no_provider(self):
        from hosted_speaker_attribution import resolve_plan
        from hosted_visual_worker import digest
        epoch=ep.start(self.reader,self.body)
        def begun(d):d['cloudflare_image_usage']['scene_epoch_298']['runner']='a'*32;return True,None
        self.q.ledger.mutate(begun);scope=independent_cf_audio_scope(self.q.ledger.read()[0],295);self.assertIsNotNone(scope)
        raw='Synthetic source narration only.';legacy=[{'text':raw,'speaker':'narrator','voice':'am_adam','emotion':'neutral','speed':1.0}];source=types.SimpleNamespace(get=lambda:{'raw':{'300':raw},'plans':{'300':legacy}},plan=lambda ch:resolve_plan(raw,legacy));self.actual_broker.source=source
        self.assertTrue(prepare(self.actual_broker,scope));d=self.q.ledger.read()[0];record=d['independent_source_preparation']['300'];self.assertEqual(record['source_sha256'],digest(raw.encode()));self.assertEqual(record['state'],'source_plan_validated_not_rendered');self.assertEqual(record['unresolved_count'],0);self.assertEqual(d['jobs']['300']['state'],'queued');self.assertTrue(prepare(self.actual_broker,scope));self.assertEqual(self.q.ledger.read()[0],d);self.assertEqual(self.sent,[])
    def test_no_claim_when_flag_off_or_unknown_epoch(self):
        epoch=ep.start(self.reader,self.body)
        def begun(d):d['cloudflare_image_usage']['scene_epoch_298']['runner']='a'*32;return True,None
        self.q.ledger.mutate(begun)
        with patch.dict('os.environ',{INDEPENDENT_LANE_FLAG:'0'}):self.assertIsNone(claim(self.actual_broker))
        def drift(d):d['cloudflare_image_usage']['scene_epoch_298']['hold']={'code':'uncertain'};return True,None
        self.q.ledger.mutate(drift);self.assertIsNone(claim(self.actual_broker));self.assertEqual(self.q.ledger.read()[0]['jobs']['299']['state'],'queued')
if __name__=='__main__':unittest.main()
