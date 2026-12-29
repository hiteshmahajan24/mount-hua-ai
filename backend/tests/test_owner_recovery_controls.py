import time,unittest
from types import SimpleNamespace
from unittest.mock import Mock
from fastapi.testclient import TestClient
from hosted_reader import Config,create_app,hash_password,COOKIE,RECOVERY_JS
VER='a'*32
class RecoveryTests(unittest.TestCase):
 def setUp(self):
  self.config=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);self.broker=Mock();self.broker.art_queue.eligible.side_effect=lambda row:row['chapter']>=295;self.broker.visual_worker.inputs.planner=object();self.store=Mock();self.store.catalog.return_value={'chapters':{'296':{'version':VER},'297':{'version':VER},'23':{'version':VER}}};self.doc={'jobs':{},'art_jobs':{}}
  for ch in (23,296,297):self.doc['art_jobs'][str(ch)]={'chapter':ch,'version':VER,'state':'queued','phase':'waiting_approved_visual_inputs','planner_attempted':True,'planner_attempt_count':1,'visual_input_error':'planner_attempt_already_used','done':0,'updated':time.time()-5000}
  self.doc['art_jobs']['297']['version']='b'*32;self.doc['gpu_hold']={'code':'colab_allocate_failed_precondition','at':10};self.broker.ledger.read.return_value=(self.doc,'tag');self.broker.art_queue.rearm_planner.return_value={'state':'rearmed'};self.broker.resume_gpu.return_value={'state':'resumed'};self.client=TestClient(create_app(self.config,SimpleNamespace(broker=self.broker,store=self.store)),base_url=self.config.origin)
 def login(self):
  t,p=self.config.issue('session',300);self.client.cookies.set(COOKIE,t);return {'Origin':self.config.origin,'X-CSRF-Token':p['csrf']}
 def test_owner_only_page_script_status_and_csp(self):
  for path in ('/recovery','/assets/recovery.js','/assets/recovery.css','/api/recovery/status'):self.assertEqual(self.client.get(path).status_code,401)
  self.login();r=self.client.get('/recovery');self.assertEqual(r.status_code,200);self.assertIn('/assets/recovery.js',r.text);self.assertIn('Resume free GPU queue',r.text);self.assertIn("script-src 'self'",r.headers['content-security-policy']);self.assertEqual(r.headers['cache-control'],'private, no-store');self.assertEqual(self.client.get('/assets/recovery.js').status_code,200)
  d=self.client.get('/api/recovery/status').json();self.assertEqual([x['chapter'] for x in d['art_jobs']],[296]);self.assertTrue(d['art_jobs'][0]['rearm_eligible']);self.assertEqual(d['gpu_hold']['code'],'colab_allocate_failed_precondition');self.broker.wake.assert_not_called();self.broker.art_queue.rearm_planner.assert_not_called();self.broker.resume_gpu.assert_not_called()
 def test_existing_actions_require_csrf_and_explicit_confirmation(self):
  h=self.login();p='/api/art/296/'+VER+'/rearm-planner';body={'confirm':True,'provider_ready':True}
  self.assertEqual(self.client.post(p,json=body).status_code,403);self.assertEqual(self.client.post(p,json={'confirm':True,'provider_ready':False},headers=h).status_code,400);self.assertEqual(self.client.post(p,json=body,headers=h).status_code,202);self.broker.art_queue.rearm_planner.assert_called_once_with(296,VER,provider_ready=True)
  self.assertEqual(self.client.post('/api/gpu/resume',json={'confirm':False},headers=h).status_code,400);self.assertEqual(self.client.post('/api/gpu/resume',json={'confirm':True},headers=h).status_code,202);self.broker.resume_gpu.assert_called_once()
 def test_status_disables_already_armed_or_active(self):
  self.login();self.doc['art_jobs']['296']['planner_retry_authorized']=True;self.assertFalse(self.client.get('/api/recovery/status').json()['art_jobs'][0]['rearm_eligible']);self.doc['art_jobs']['296']['planner_retry_authorized']=False;self.doc['jobs']['299']={'state':'running'};self.assertFalse(self.client.get('/api/recovery/status').json()['art_jobs'][0]['rearm_eligible'])
 def test_new_revision_route_explicit_and_no_provider_wake(self):
  from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
  h=self.login();row=self.doc['art_jobs']['296'];row.update(planner_attempt_count=2,visual_input_error='planner_attempt_failed');self.broker.visual_worker.inputs.revision_plan_absent.return_value=True;self.broker.art_queue.rearm_planner_revision.return_value={'state':'revision_rearmed'}
  self.assertTrue(self.client.get('/api/recovery/status').json()['art_jobs'][0]['revision_eligible']);p='/api/art/296/'+VER+'/rearm-planner-revision';body={'confirm':True,'provider_ready':True,'planner_revision':PLANNER_PROTOCOL_REVISION}
  self.assertEqual(self.client.post(p,json=body).status_code,403);self.assertEqual(self.client.post(p,json={**body,'planner_revision':'wrong'},headers=h).status_code,400);self.assertEqual(self.client.post(p,json=body,headers=h).status_code,202);self.broker.art_queue.rearm_planner_revision.assert_called_once_with(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION);self.broker.wake.assert_not_called()
 def test_revision_cooldown_and_plan_absence_are_visible_and_enforced(self):
  self.login();row=self.doc['art_jobs']['296'];row.update(planner_attempt_count=2,visual_input_error='planner_attempt_failed',planner_attempt_finished_at=time.time()-30);self.broker.visual_worker.inputs.revision_plan_absent.return_value=True
  info=self.client.get('/api/recovery/status').json()['art_jobs'][0];self.assertFalse(info['revision_eligible']);self.assertGreater(info['cooldown_remaining_seconds'],1700);self.assertGreater(info['cooldown_until'],time.time())
  row['planner_attempt_finished_at']=time.time()-5000;self.broker.visual_worker.inputs.revision_plan_absent.return_value=False;self.assertFalse(self.client.get('/api/recovery/status').json()['art_jobs'][0]['revision_eligible'])
 def test_503_continuation_owner_control_global_cooldown_and_checkpoint_count(self):
  from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
  h=self.login();row=self.doc['art_jobs']['296'];row.update(planner_attempt_count=3,planner_protocol_revision=PLANNER_PROTOCOL_REVISION,planner_revision_attempt_count=1,planner_revision_history={'legacy_attempt_count':2,'new_protocol':PLANNER_PROTOCOL_REVISION},visual_input_error='planner_provider_503',planner_attempt_finished_at=time.time()-5000,planner_batches={PLANNER_PROTOCOL_REVISION+':0':{'status':'complete','id':'secret-reference'},PLANNER_PROTOCOL_REVISION+':1':{'status':'reserved'}});self.doc['visual_planner_next_allowed']=time.time()+60;self.broker.visual_worker.inputs.revision_plan_absent.return_value=True
  d=self.client.get('/api/recovery/status').json()['art_jobs'][0];self.assertFalse(d['continuation_eligible']);self.assertEqual(d['planner_checkpoint_count'],1);self.assertGreater(d['cooldown_remaining_seconds'],50);self.assertNotIn('secret-reference',str(d))
  self.doc['visual_planner_next_allowed']=time.time()-1;self.assertTrue(self.client.get('/api/recovery/status').json()['art_jobs'][0]['continuation_eligible']);p='/api/art/296/'+VER+'/rearm-planner-503-continuation';body={'confirm':True,'provider_ready':True,'planner_revision':PLANNER_PROTOCOL_REVISION};self.broker.art_queue.rearm_planner_503_continuation.return_value={'state':'continuation_rearmed'}
  self.assertEqual(self.client.post(p,json=body).status_code,403);self.assertEqual(self.client.post(p,json={**body,'provider_ready':False},headers=h).status_code,400);self.assertEqual(self.client.post(p,json=body,headers=h).status_code,202);self.broker.art_queue.rearm_planner_503_continuation.assert_called_once_with(296,VER,provider_ready=True,plan_absent_verified=True,protocol=PLANNER_PROTOCOL_REVISION);self.broker.wake.assert_not_called()
