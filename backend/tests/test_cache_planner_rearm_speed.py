import io,json,tempfile,unittest,sys,time
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image
from services.private_archive import chapter_window,PrivateArchive
from hosted_render_jobs import RenderBroker,JobLedger
from hosted_art_queue import ArtQueue,PLANNER_REARM_COOLDOWN
from hosted_visual_worker import ApprovedInputs,cipher,digest,VisualInputIssue
from hosted_visual_planner import AutomaticVisualPlanner
from hosted_catalog import encode
from hosted_speaker_auto import DurableSpeakerReviewer,SPEAKER_REARM_COOLDOWN
from hosted_colab_client import initial_uploads
from hosted_reader import Reader
from test_hosted_art_queue import Meta,Store,Sources,sample_beats
from test_private_archive import FakeDrive
from test_hosted_speaker_auto import source

class ScopeAndSpeed(unittest.TestCase):
 def test_exact_window_and_startup_no_previous_work(self):
  self.assertEqual(list(chapter_window(295)),list(range(294,303)))
  self.assertEqual(list(chapter_window(1)),list(range(1,9)))
  self.assertEqual(list(chapter_window(999999)),[999998,999999])
  with tempfile.TemporaryDirectory() as tmp:
   a=PrivateArchive(Path(tmp),FakeDrive(),b'x'*32);self.assertEqual(a.work_window(),set());a.set_window(295)
   self.assertEqual(a.window(),set(range(294,303)));self.assertEqual(a.work_window(),set(range(295,303)))
 def test_stale_audio_and_art_not_selected_or_blocking(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Store();s.rows['23']={'version':'a'*32,'archive':{'state':'verified'}}
  scope=lambda:set(range(295,303));q=ArtQueue(l,s,window=scope);blob=json.dumps([{'start':0,'end':1}]).encode()
  q.enqueue(23,'a'*32,blob,explicit=True,semantic_beats=sample_beats(1));q.enqueue(294,'a'*32,blob,semantic_beats=sample_beats(1));q.enqueue(296,'a'*32,blob,semantic_beats=sample_beats(1))
  b=RenderBroker(SimpleNamespace(work_window=scope),s,Sources(),l);self.addCleanup(b.pool.shutdown);b.art_queue=q;b.wake=lambda:None
  b.queue(283);b.queue(299);self.assertEqual([r['chapter'] for r in q.pending()],[296]);self.assertIsNone(b._claim())
  r=q.claim(free_confirmed=True,idle_confirmed=True);self.assertEqual(r['chapter'],296);q.release(r,runtime_released=True,failed=True)
  self.assertEqual(b._claim()['chapter'],299);self.assertEqual(b.status(283)['state'],'queued');self.assertEqual(q.status(23,'a'*32,explicit=True)['state'],'queued')
 def test_earlier_failed_speaker_review_blocks_later_audio_until_owner_moves_or_rearms(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');scope={299,300};b=RenderBroker(SimpleNamespace(work_window=lambda:scope),Store(),Sources(),l);self.addCleanup(b.pool.shutdown);b.wake=lambda:None
  row=b.queue(299);b._mark(299,row['job'],'speaker_attribution_review_required',0,0,'failed');b.queue(300)
  with patch('hosted_render_jobs.eligible_t4') as check:b._drain();check.assert_not_called()
  self.assertIsNone(b._claim());scope.remove(299);self.assertEqual(b._claim()['chapter'],300)
 def test_idle_art_avoids_catalog_reads(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Mock();approved=Mock();q=ArtQueue(l,s,approved_art=approved,window=lambda:{295})
  self.assertEqual(q.pending(),[]);s.catalog.assert_not_called();approved.assert_not_called()
 def test_repeated_prepare_writes_no_identical_metadata(self):
  with tempfile.TemporaryDirectory() as tmp:
   a=PrivateArchive(Path(tmp),FakeDrive(),b'x'*32);r=Reader(a,Mock());self.addCleanup(r.pool.shutdown);row={'version':'a'*32,'duration':2,'archive':{'state':'verified'}}
   from services.private_archive import atomic
   with patch('hosted_reader.atomic',wraps=atomic) as writes:r.prepare(295,row);r.prepare(295,row);r.prepare(295,row);self.assertEqual(writes.call_count,2)
 def test_lookahead_one_catalog_fetch(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');s=Mock();s.catalog.return_value={'chapters':{}};b=RenderBroker(None,s,Sources(),l);self.addCleanup(b.pool.shutdown);b.wake=Mock();b.reconcile_art=Mock();b.window(295)
  deadline=time.monotonic()+3
  while not b.wake.called and time.monotonic()<deadline:time.sleep(.01)
  # Individual enqueue wakes also occur; wait for all queued chapters.
  while len(l.read()[0]['jobs'])<7 and time.monotonic()<deadline:time.sleep(.01)
  self.assertEqual(sorted(int(k) for k in l.read()[0]['jobs']),list(range(296,303)));self.assertEqual(s.catalog.call_count,1)
 def test_chunk_upload_skips_duplicate_manifest_and_pin_resolves_once(self):
  entries=[{'engine':'Qwen/test','text':'synthetic'}]*5;manifest={'artifacts':entries}
  self.assertEqual([name for name,_ in initial_uploads(b'driver',manifest,entries)],['audiostudio_driver.py'])
  self.assertEqual(len(initial_uploads(b'driver',manifest,entries[:4])),2)
  import colab_batch_driver as d
  api=Mock();api.return_value.model_info.return_value.sha=d.QWEN_REV+'a'*(40-len(d.QWEN_REV))
  with patch.object(d,'_QWEN_RESOLVED',None),patch.dict(sys.modules,{'huggingface_hub':SimpleNamespace(HfApi=api)}):
   self.assertEqual(d.qwen_revision(),d.qwen_revision());api.return_value.model_info.assert_called_once_with(d.QWEN_MODEL,revision=d.QWEN_REV,token=False)

class RearmTests(unittest.TestCase):
 def setUp(self):
  self.now=[100.];m=Meta();self.l=JobLedger(m,m.key,'jobs-id');self.s=Store();self.q=ArtQueue(self.l,self.s,clock=lambda:self.now[0],window=lambda:{296,297});self.blob=json.dumps([{'start':0,'end':1,'text':'synthetic'}]).encode();self.row=self.q.enqueue(296,'a'*32,self.blob)
 def test_known_transient_and_legacy_rearm_once_after_owner_confirm(self):
  self.assertTrue(self.q.reserve_planner(self.row));self.q.wait_for_inputs(self.row,code='planner_provider_503')
  self.assertEqual(self.q.rearm_planner(296,'a'*32,provider_ready=True)['reason'],'cooldown')
  self.now[0]+=PLANNER_REARM_COOLDOWN+1
  self.assertEqual(self.q.rearm_planner(296,'a'*32)['reason'],'provider_not_confirmed');self.assertFalse(self.q.reserve_planner(self.row))
  self.assertEqual(self.q.rearm_planner(296,'a'*32,provider_ready=True)['state'],'rearmed');self.assertTrue(self.q.reserve_planner(self.row));self.assertFalse(self.q.reserve_planner(self.row))
  self.q.wait_for_inputs(self.row,code='planner_provider_429');self.now[0]+=PLANNER_REARM_COOLDOWN+1
  self.assertEqual(self.q.rearm_planner(296,'a'*32,provider_ready=True)['reason'],'not_rearmable')
  legacy=self.q.enqueue(297,'a'*32,self.blob);self.l.mutate(lambda d:(d['art_jobs']['297:'+'a'*32].update(planner_attempted=True,phase='waiting_approved_visual_inputs',visual_input_error='planner_attempt_already_used',updated=10) is None,None))
  self.assertEqual(self.q.rearm_planner(297,'a'*32,provider_ready=True)['state'],'rearmed')
 def test_inflight_and_nontransient_cannot_rearm(self):
  self.q.reserve_planner(self.row);self.now[0]+=PLANNER_REARM_COOLDOWN+1;self.assertEqual(self.q.rearm_planner(296,'a'*32,provider_ready=True)['reason'],'not_rearmable')
  self.q.wait_for_inputs(self.row,code='planner_provider_denied');self.now[0]+=PLANNER_REARM_COOLDOWN+1;self.assertEqual(self.q.rearm_planner(296,'a'*32,provider_ready=True)['reason'],'not_rearmable')
 def test_speaker_unavailable_rearm_once_and_hold_preserved(self):
  provider=Mock(side_effect=RuntimeError('synthetic response unavailable'));r=DurableSpeakerReviewer(self.l,provider,clock=lambda:self.now[0]);src=source();r.resolve(src,1)
  self.l.mutate(lambda d:(d.update(gpu_hold={'code':'colab_allocate_failed_precondition','at':1}) is None and d['jobs'].update({'1':{'chapter':1,'job':'test','state':'failed','phase':'speaker_attribution_review_required'}}) is None,None))
  self.assertEqual(r.rearm_unavailable(1,provider_ready=True)['reason'],'cooldown');self.now[0]+=SPEAKER_REARM_COOLDOWN+1
  self.assertEqual(r.rearm_unavailable(1,provider_ready=True)['state'],'rearmed');self.assertEqual(provider.call_count,1);self.assertEqual(self.l.read()[0]['gpu_hold']['code'],'colab_allocate_failed_precondition')
  r.resolve(src,1);self.assertEqual(provider.call_count,2);r.resolve(src,1);self.assertEqual(provider.call_count,2)
 def test_reference_corruption_does_not_consume_attempt(self):
  key=b'x'*32;meta=Mock();record={'approved':True,'original':True,'id':'refid','revision':'a'*32,'sha256':'b'*64};meta.read.return_value=(encode('visual-inputs-v1',{'schema':1,'refs':{'char_a':record},'plans':{}},key),'tag');backend=Mock();backend.get.side_effect=lambda i,p:p.write_bytes(b'bad-ref')
  with tempfile.TemporaryDirectory() as tmp:
   folder=Path(tmp);(folder/'timestamps.json').write_bytes(self.blob);archive=SimpleNamespace(_record=lambda *a:folder/'rec.json',lease=lambda *a:nullcontext(folder));planner=Mock()
   inp=ApprovedInputs(meta,backend,key,'index-id',archive,self.s,planner,self.q)
   with self.assertRaisesRegex(VisualInputIssue,'visual_reference_invalid'):inp.prepare(self.row)
   planner.plan.assert_not_called();self.assertFalse(self.q.status(296,'a'*32).get('planner_attempted',False))
 def test_valid_reference_preflight_consumes_one_attempt_only_after_validation(self):
  key=b'x'*32;meta=Mock();img=io.BytesIO();Image.new('RGB',(128,128),(2,3,4)).save(img,format='PNG');data=img.getvalue();record={'approved':True,'original':True,'id':'refid','revision':'a'*32,'sha256':digest(data)};meta.read.return_value=(encode('visual-inputs-v1',{'schema':1,'refs':{'char_a':record},'plans':{}},key),'tag');backend=Mock();backend.get.side_effect=lambda i,p:p.write_bytes(cipher(key,'visual-reference-v1:char_a:'+'a'*32,data))
  with tempfile.TemporaryDirectory() as tmp:
   folder=Path(tmp);(folder/'timestamps.json').write_bytes(self.blob);archive=SimpleNamespace(_record=lambda *a:folder/'rec.json',lease=lambda *a:nullcontext(folder));planner=AutomaticVisualPlanner('x'*30,free_confirmed=True,text_consent=True)
   inp=ApprovedInputs(meta,backend,key,'index-id',archive,self.s,planner,self.q)
   with patch.object(planner,'request',side_effect=VisualInputIssue('planner_provider_503')) as req:
    with self.assertRaisesRegex(VisualInputIssue,'planner_provider_503'):inp.prepare(self.row)
    req.assert_called_once();self.assertTrue(self.q.status(296,'a'*32)['planner_attempted'])
    # No automatic repeat of provider call on next poll.
    with self.assertRaisesRegex(VisualInputIssue,'planner_attempt_reserved'):inp.prepare(self.l.read()[0]['art_jobs']['296:'+'a'*32])
    req.assert_called_once()

class EndpointAndFocusTests(unittest.TestCase):
 def test_window_status_matches_cache_and_startup_focus_from_durable_progress(self):
  import os
  from hosted_render_jobs import configured_broker
  m=Meta();archive=Mock();archive.key=m.key;archive.window.return_value=set();archive.work_window.return_value=set(range(295,303));store=Mock();store.progress.return_value={'current':'295'};store.catalog.return_value={'chapters':{}}
  with patch.dict(os.environ,{'MOUNT_HUA_SOURCE_ARCHIVE_ID':'source-id','MOUNT_HUA_RENDER_JOBS_ID':'jobs-id'},clear=True),patch('hosted_render_jobs.colab.configure'),patch('hosted_render_jobs.colab.configured',return_value=True),patch('hosted_render_jobs.MetadataDrive',return_value=m):b=configured_broker(archive,store)
  self.addCleanup(b.pool.shutdown);archive.set_window.assert_called_once_with(295)
  reader=Reader(archive,store);self.addCleanup(reader.pool.shutdown);self.assertEqual([r['chapter'] for r in reader.window_status(295)['chapters']],list(range(294,303)))
 def test_window_reconciles_earlier_art_before_single_wake(self):
  m=Meta();l=JobLedger(m,m.key,'jobs-id');b=RenderBroker(None,Store(),Sources(),l);self.addCleanup(b.pool.shutdown);events=[];b.wake=lambda:events.append(('wake',None));b.reconcile_art=lambda ch,*,explicit=False:events.append(('art',ch))
  b.window(295);deadline=time.monotonic()+3
  while not events or events[-1][0]!='wake':
   if time.monotonic()>deadline:self.fail('window discovery did not finish')
   time.sleep(.01)
  self.assertEqual(events,[('art',ch) for ch in range(295,303)]+[('wake',None)])
 def test_rearm_routes_require_owner_csrf_and_true_confirmation(self):
  from hosted_reader import Config,create_app,hash_password,COOKIE
  from fastapi.testclient import TestClient
  cfg=Config('https://private-reader.example',hash_password('synthetic-pass',b'0'*16),b'y'*32);broker=Mock();broker.art_queue.rearm_planner.return_value={'state':'rearmed'};broker.rearm_speaker.return_value={'state':'rearmed'};reader=SimpleNamespace(broker=broker);client=TestClient(create_app(cfg,reader),base_url=cfg.origin)
  planner='/api/art/296/'+'a'*32+'/rearm-planner';speaker='/api/render/299/rearm-speaker';body={'confirm':True,'provider_ready':True}
  self.assertEqual(client.post(planner,json=body).status_code,401)
  token,payload=cfg.issue('session',300);client.cookies.set(COOKIE,token);headers={'Origin':cfg.origin,'X-CSRF-Token':payload['csrf']}
  self.assertEqual(client.post(planner,json=body).status_code,403);self.assertEqual(client.post(planner,json={'confirm':True,'provider_ready':False},headers=headers).status_code,400)
  self.assertEqual(client.post(planner,json=body,headers=headers).status_code,202);self.assertEqual(client.post(speaker,json=body,headers=headers).status_code,202)
  broker.art_queue.rearm_planner.assert_called_once_with(296,'a'*32,provider_ready=True);broker.rearm_speaker.assert_called_once_with(299,provider_ready=True);broker.wake.assert_not_called()
