import json,time,unittest
from hosted_cloudflare_image import Config,Held,day,account_usage_snapshot,compare_usage_snapshot
from test_cloudflare_image import FakeResponse
class UsageTests(unittest.TestCase):
 def setUp(self):self.now=time.time();self.cfg=Config('a'*32,'fixture_token_only_not_real',4000,day(self.now))
 def snapshot(self,count,total):
  d={'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[{'count':count,'sum':{'totalNeurons':total}}]}]}}}
  return account_usage_snapshot(self.cfg,post=lambda **kw:FakeResponse(200,json.dumps(d).encode()))
 def test_verified_count_actual_total_no_reserve_release(self):
  s=self.snapshot(3,333.777);doc={'cloudflare_image_usage':{'account':s['account'],'attempts':{'a':{'day':s['day'],'status':'complete','neurons':754}},'days':{s['day']:754}}}
  d=compare_usage_snapshot(doc,s,baseline_count=2,baseline_neurons_micro=220268000,baseline_reserved_neurons=1600)
  self.assertEqual(d['neurons_micro'],333777000);self.assertEqual(d['ledger_reserved_neurons'],754);self.assertFalse(d['reservations_released']);self.assertEqual(doc['cloudflare_image_usage']['days'][s['day']],754)
  for bad in [self.snapshot(2,220.268),self.snapshot(4,440.2),self.snapshot(3,100),self.snapshot(3,4000)]:
   with self.assertRaises(Held):compare_usage_snapshot(doc,bad,baseline_count=2,baseline_neurons_micro=220268000,baseline_reserved_neurons=1600)
  doc['cloudflare_image_usage']['active']='fixture'
  with self.assertRaises(Held):compare_usage_snapshot(doc,s,baseline_count=2,baseline_neurons_micro=220268000,baseline_reserved_neurons=1600)
  u=doc['cloudflare_image_usage'];u.pop('active');key='b'*64;run='c'*32
  u['attempts'][key]={'day':s['day'],'identity':key,'run':run,'status':'reserved','neurons':754};u['active_runs']={run:key};u['days'][s['day']]+=754
  with self.assertRaises(Held):compare_usage_snapshot(doc,s,baseline_count=2,baseline_neurons_micro=220268000,baseline_reserved_neurons=1600)
  self.assertEqual(u['active_runs'],{run:key});self.assertEqual(u['days'][s['day']],1508)
 def test_invalid_or_lagging_graphql_no_readiness(self):
  for payload in [{'errors':[{'message':'fake'}]}, {'data':{'viewer':{'accounts':[]}}}, {'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':None}]}}}]:
   with self.assertRaises(Held):account_usage_snapshot(self.cfg,post=lambda **kw:FakeResponse(200,json.dumps(payload).encode()))
  with self.assertRaises(Held):account_usage_snapshot(self.cfg,post=lambda **kw:FakeResponse(403))
  s=self.snapshot(0,0);self.assertEqual(s['count'],0);self.assertEqual(s['neurons_micro'],0)
if __name__=='__main__':unittest.main()

class UsageRouteTests(unittest.TestCase):
 def setUp(self):
  import test_cloudflare_image as tc
  from unittest.mock import patch
  self.tc=tc;self.fixture=tc.CloudflareAdapterTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups);self.fixture.login_alt();self.client=self.fixture.client;self.headers=self.fixture.headers;self.env={**self.fixture.env,'MOUNT_HUA_CF_NEURON_BUDGET':'900'};self.path=self.fixture.alt+'scene-001';self.ctx=self.fixture.get_context(1)['context']
 def snapshot_response(self,count,total):
  return FakeResponse(200,('{"data":{"viewer":{"accounts":[{"aiInferenceAdaptiveGroups":[{"count":'+str(count)+',"sum":{"totalNeurons":'+str(total)+'}}]}]}}}').encode())
 def test_actual_private_routes_safe_reserve_reconciliation_then_resume(self):
  import os
  from unittest.mock import patch
  from hosted_cloudflare_image import effective_spend
  self.assertEqual(self.client.post(self.path+'/cloudflare-usage-baseline',json={'confirm':True,'context':self.ctx,'expected_external_count':4}).status_code,403)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(4,'444.60029563903805')) as provider:
   r=self.client.post(self.path+'/cloudflare-usage-baseline',json={'confirm':True,'context':self.ctx,'expected_external_count':4},headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['count'],4);provider.assert_called_once()
   self.assertIn('/graphql',provider.call_args.args[1])
  def lagging_provider(method,url,**kw):
   return self.snapshot_response(4,'444.60029563903805') if '/graphql' in url else FakeResponse(200,self.tc.png(),'image/png')
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',side_effect=lagging_provider) as provider:
   r=self.client.post(self.path+'/generate-cloudflare-batch',json={'confirm':True,'context':self.ctx,'resume':False},headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertEqual(provider.call_count,2)
   status=self.client.get(self.fixture.alt+'cloudflare-batch-status').json();self.assertEqual(status['state'],'paused');self.assertEqual(status['reason'],'cf_analytics_count_mismatch')
  doc=self.fixture.q.ledger.read()[0];u=doc['cloudflare_image_usage'];today=day(time.time());self.assertEqual(u['days'][today],754);self.assertEqual(effective_spend(u,today,900),754)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(4,'444.60029563903805')):
   r=self.client.post(self.path+'/cloudflare-usage-reconcile',json={'confirm':True,'context':self.ctx},headers=self.headers);self.assertEqual(r.status_code,409)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(5,'556.7123456789')):
   r=self.client.post(self.path+'/cloudflare-usage-reconcile',json={'confirm':True,'context':self.ctx},headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['effective_reserved_neurons'],113);self.assertEqual(r.json()['conservative_reserved_neurons'],754);self.assertFalse(r.json()['resume_authorized'])
  ctx=self.fixture.get_context(2)['context']
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,self.tc.png(),'image/png')) as provider:
   r=self.client.post(self.fixture.alt+'scene-002/generate-cloudflare-batch',json={'confirm':True,'context':ctx,'resume':True},headers=self.headers);self.assertEqual(r.status_code,202,r.text);provider.assert_called_once()
  doc=self.fixture.q.ledger.read()[0];u=doc['cloudflare_image_usage'];self.assertEqual(u['days'][today],1508);self.assertEqual(effective_spend(u,today,900),867);self.assertEqual(len(u['attempts']),2)
 def test_explicit_paused_legacy_upgrade_only_no_active_or_running(self):
  import os
  from unittest.mock import patch
  from hosted_cloudflare_image import Config,start_batch,Held
  cfg=Config('a'*32,'fixture_token_only_not_real',900,day(time.time()))
  grant=start_batch(self.fixture.reader,self.tc.C,self.tc.V,'scene-001',{'confirm':True,'context':self.ctx,'resume':False},config=cfg)
  # Fixture models the existing deployed legacy serial grant.
  def legacy(d):
   b=d['cloudflare_image_usage']['batch'];b.pop('parallelism',None);return True,None
  self.fixture.q.ledger.mutate(legacy)
  body={'confirm':True,'context':self.ctx,'resume':True,'parallel_upgrade':True}
  with self.assertRaises(Held):start_batch(self.fixture.reader,self.tc.C,self.tc.V,'scene-001',body,config=cfg)
  self.fixture.q.ledger.mutate(lambda d:(d['cloudflare_image_usage']['batch'].update(status='paused') is None,None))
  upgraded=start_batch(self.fixture.reader,self.tc.C,self.tc.V,'scene-001',body,config=cfg)
  self.assertEqual(upgraded['parallelism'],3);self.assertNotEqual(upgraded['claim'],grant['claim'])
  history=self.fixture.q.ledger.read()[0]['cloudflare_image_usage']['batch_history'];self.assertEqual(history[-1]['claim'],grant['claim']);self.assertEqual(history[-1]['status'],'paused')
 def test_auto_boundary_exact_count_only_once_and_no_provider_retry(self):
  import os
  from unittest.mock import patch
  from hosted_cloudflare_image import effective_spend
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(4,'444.60029563903805')):
   self.assertEqual(self.client.post(self.path+'/cloudflare-usage-baseline',json={'confirm':True,'context':self.ctx,'expected_external_count':4},headers=self.headers).status_code,200)
  def provider(method,url,**kw):
   return self.snapshot_response(5,'556.7123456789') if '/graphql' in url else FakeResponse(200,self.tc.png(),'image/png')
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',side_effect=provider) as mock:
   r=self.client.post(self.path+'/generate-cloudflare-batch',json={'confirm':True,'context':self.ctx,'resume':False},headers=self.headers);self.assertEqual(r.status_code,202,r.text)
   self.assertEqual(mock.call_count,3);self.assertEqual(sum('/graphql' in c.args[1] for c in mock.call_args_list),1)
  status=self.client.get(self.fixture.alt+'cloudflare-batch-status').json();self.assertEqual(status['state'],'complete');self.assertEqual(status['done'],2);self.assertEqual(status['effective_reserved_neurons'],867);self.assertEqual(status['reserved_neurons'],1508)
 def test_import_genuine_pre_call_observation_not_retroactive_guess(self):
  import os,datetime
  from unittest.mock import patch
  observed=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=5)).isoformat()
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,self.tc.png(),'image/png')):
   self.assertEqual(self.client.post(self.path+'/generate-cloudflare',json={'confirm':True,'context':self.ctx},headers=self.headers).status_code,200)
  body={'confirm':True,'context':self.ctx,'pre_call_readback_confirmed':True,'observed_at':observed,'expected_external_count':4,'external_neurons_decimal':'444.60029563903805'}
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(5,'556.7123456789')) as provider:
   bad={**body,'observed_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
   self.assertEqual(self.client.post(self.path+'/cloudflare-usage-import-baseline',json=bad,headers=self.headers).status_code,409);provider.assert_not_called()
   r=self.client.post(self.path+'/cloudflare-usage-import-baseline',json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['state'],'baseline_imported_and_usage_reconciled');self.assertEqual(r.json()['effective_reserved_neurons'],113);provider.assert_called_once()
  usage=self.fixture.q.ledger.read()[0]['cloudflare_image_usage'];base=usage['analytics_baselines'][day(time.time())];self.assertEqual(base['neurons_decimal'],'444.60029563903805');self.assertEqual(base['neurons_micro'],444600295);self.assertEqual(base['origin'],'owner_confirmed_exact_pre_call_provider_readback');self.assertEqual(usage['days'][day(time.time())],754)
 def test_unexpected_concurrent_account_use_held_without_release(self):
  import os
  from unittest.mock import patch
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(4,'444.60029563903805')):
   self.assertEqual(self.client.post(self.path+'/cloudflare-usage-baseline',json={'confirm':True,'context':self.ctx,'expected_external_count':4},headers=self.headers).status_code,200)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,self.tc.png(),'image/png')):
   self.assertEqual(self.client.post(self.path+'/generate-cloudflare',json={'confirm':True,'context':self.ctx},headers=self.headers).status_code,200)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=self.snapshot_response(6,'650')) as provider:
   r=self.client.post(self.path+'/cloudflare-usage-reconcile',json={'confirm':True,'context':self.ctx},headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['state'],'held')
   ctx=self.fixture.get_context(2)['context'];self.assertEqual(self.client.post(self.fixture.alt+'scene-002/generate-cloudflare',json={'confirm':True,'context':ctx},headers=self.headers).status_code,409);provider.assert_called_once()
