import os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from services.private_archive import chapter_window,generation_window,status_window,work_lookahead,PrivateArchive
from hosted_reader import Reader
from hosted_art_vault import ArtVault,encrypt_image
from hosted_catalog import encode
from hosted_queue_diagnostics import _readiness
from test_hosted_art_vault import Store,KEY
from test_hosted_story_art import final_cues,approved_manifest,image_for,CH,VER,ART
from test_private_archive import FakeDrive

class SplitCacheTests(unittest.TestCase):
 def test_cache_three_and_forward_seven_or_twelve_only(self):
  for value,count in [('7',7),('12',12),('9',7),('invalid',7)]:
   with patch.dict(os.environ,{'MOUNT_HUA_LOOKAHEAD_CHAPTERS':value}):
    self.assertEqual(work_lookahead(),count)
    self.assertEqual(list(chapter_window(295)),list(range(294,299)))
    self.assertEqual(list(generation_window(295)),list(range(295,296+count)))
    self.assertEqual(list(status_window(295)),list(range(294,296+count)))
    with tempfile.TemporaryDirectory() as tmp:
     archive=PrivateArchive(Path(tmp),FakeDrive(),b'x'*32);archive.set_window(295);self.assertEqual(archive.window(),set(range(294,299)));self.assertEqual(archive.work_window(),set(range(295,296+count)))
 def test_broker_twelve_config_queues_twelve_only(self):
  import time
  from hosted_render_jobs import RenderBroker,JobLedger
  from test_hosted_art_queue import Meta,Sources
  m=Meta();ledger=JobLedger(m,m.key,'jobs-id');store=Mock();store.catalog.return_value={'chapters':{}}
  with patch.dict(os.environ,{'MOUNT_HUA_LOOKAHEAD_CHAPTERS':'12'}):
   broker=RenderBroker(None,store,Sources(),ledger);self.addCleanup(broker.pool.shutdown);broker.wake=Mock();broker.reconcile_art=Mock();broker.window(295)
   deadline=time.monotonic()+3
   while not broker.wake.called and time.monotonic()<deadline:time.sleep(.01)
   self.assertEqual(broker.lookahead,12);self.assertEqual(sorted(map(int,ledger.read()[0]['jobs'])),list(range(296,308)));self.assertEqual(list(chapter_window(295)),list(range(294,299)))
 def test_status_reports_far_verified_drive_only(self):
  store=Mock();archive=Mock();rows={str(i):{'version':'a'*32,'archive':{'state':'verified','manifest_hash':'b'*64}} for i in range(294,303)};store.catalog.return_value={'chapters':rows};reader=Reader(archive,store);self.addCleanup(reader.pool.shutdown)
  with patch.dict(os.environ,{'MOUNT_HUA_LOOKAHEAD_CHAPTERS':'7'}),patch('hosted_reader.validate',return_value='b'*64) as verify:
   result=reader.window_status(295)
  self.assertEqual([r['chapter'] for r in result['chapters']],list(range(294,303)))
  self.assertEqual([r['chapter'] for r in result['chapters'] if r['state']=='cached_verified'],list(range(294,299)))
  self.assertEqual([r['chapter'] for r in result['chapters'] if r['state']=='archived_verified'],list(range(299,303)))
  self.assertEqual(verify.call_count,5)
 def test_art_cache_prunes_outside_focus_without_drive_deletion(self):
  manifest=approved_manifest(final_cues(),count=12);store=Store();asset_ids={}
  for s in manifest['scenes']:
   oid=store.reserve();asset_ids[s['id']]=oid;store.values[oid]=encrypt_image(KEY,CH,VER,ART,s['id'],image_for(s['id']))
  mid=store.reserve();store.values[mid]=encode('art-chapter-v1',{'manifest':manifest,'objects':asset_ids},KEY);store.revs[mid]=1
  store.values['index_id']=encode('art-index-v1',{'schema':1,'chapters':{str(CH):{'version':VER,'revision':ART,'id':mid}}},KEY);before=dict(store.values);focus=[CH]
  with tempfile.TemporaryDirectory() as root:
   vault=ArtVault(store,store,KEY,'index_id',root,focus=lambda:focus[0]);scene=manifest['scenes'][0]['id'];target=Path(root)/str(CH)/VER/ART/(scene+'.webp')
   self.assertEqual(vault.read_asset(CH,VER,ART,scene),image_for(scene));self.assertTrue(target.exists());count=store.gets
   focus[0]=CH+2;vault.prune_focus(focus[0]);self.assertFalse(target.exists());self.assertEqual(vault.read_asset(CH,VER,ART,scene),image_for(scene));self.assertFalse(target.exists());self.assertEqual(store.gets,count+1)
   self.assertEqual(before,store.values)
 def test_metadata_readiness_never_promotes_candidate_or_unverified_audio(self):
  key=b'x'*32;ver='a'*32;revision='b'*32
  good={'version':ver,'archive':{'state':'verified','manifest_hash':'c'*64,'cipher_hash':'d'*64}}
  store=Mock();store.catalog.return_value={'chapters':{'295':good,'296':good,'297':good,'299':{'version':ver,'archive':{'state':'reserved'}}}}
  manifest={'schema':1,'final_cues_sha256':'f'*64,'chapter':296,'audio_version':ver,'art_revision':revision,'approved':True,'scenes':[{'id':'scene-001','first_cue':'cue-0001','last_cue':'cue-0002','image':{'mime':'image/webp','sha256':'e'*64,'width':1344,'height':768,'bytes':100}}]}
  transport=Mock();transport.read.return_value=(encode('art-chapter-v1',{'manifest':manifest,'objects':{'scene-001':'scene-id'}},key),'tag')
  broker=SimpleNamespace(archive=SimpleNamespace(center=lambda:295),store=store,ledger=SimpleNamespace(transport=transport,key=key),art_queue=SimpleNamespace(approved_art=lambda:{'296':{'version':ver,'revision':revision,'id':'manifest-id'}}),wake=Mock())
  doc={'jobs':{'298':{'state':'queued'}},'art_jobs':{'297:'+ver:{'state':'review_required'}}}
  with patch.dict(os.environ,{'MOUNT_HUA_LOOKAHEAD_CHAPTERS':'7'}):res=_readiness(broker,doc)
  self.assertEqual((res['audio_forward_ready'],res['art_forward_approved_ready'],res['both_forward_ready']),(2,1,1))
  self.assertEqual(res['outstanding_forward_chapters'],[297,298,299,300,301,302]);rows={r['chapter']:r for r in res['chapters']}
  self.assertEqual(rows[297]['art'],'awaiting_visual_QA');self.assertFalse(rows[297]['both_ready']);self.assertEqual(rows[298]['audio'],'queued');self.assertEqual(rows[299]['audio'],'missing_or_unverified')
  self.assertEqual(res['local_cache_targets'],list(range(294,299)));self.assertEqual(res['generation_targets'],list(range(295,303)))
  transport.read.assert_called_once_with('manifest-id');broker.wake.assert_not_called()
