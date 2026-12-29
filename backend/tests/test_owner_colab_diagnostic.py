import json,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from fastapi.testclient import TestClient
from hosted_reader import Config,create_app,hash_password,COOKIE,RECOVERY_JS
from hosted_colab_connection import diagnostic_subscription
from hosted_colab_client import diagnostic_status

class DiagnosticTests(unittest.TestCase):
 def test_subscription_and_exact_t4_spec_sanitized(self):
  subscription=Mock(status_code=200);subscription.json.return_value={'tier':'SUBSCRIPTION_TIER_FREE','secret':'private payload'};specs=Mock(status_code=200);specs.json.return_value={'runtimeSpecs':[{'key':{'variant':'VARIANT_GPU','accelerator':'T4','shape':'SHAPE_STANDARD','private':'secret'},'eligible':True}]}
  with patch('hosted_colab_connection.configured',return_value=True),patch('hosted_colab_connection._access',return_value='synthetic-token'),patch('hosted_colab_connection.httpx.Client') as client:
   h=client.return_value.__enter__.return_value;h.get.side_effect=[subscription,specs];d=diagnostic_subscription()
  self.assertEqual(d['subscription_http'],200);self.assertEqual(d['runtime_specs_http'],200);self.assertEqual(d['subscription_tier'],'free');self.assertIs(d['free_t4_spec_eligible'],True);self.assertNotIn('private',json.dumps(d));self.assertNotIn('synthetic-token',json.dumps(d));self.assertEqual(h.get.call_count,2);h.post.assert_not_called()
 def test_empty_missing_malformed_and_nonempty_lists(self):
  safe={'auth':'authorized','subscription_http':200,'runtime_specs_http':200,'subscription_tier':'free','runtime_specs_state':'explicit_list','free_t4_spec_eligible':True}
  for payload,state,count,idle in [({},'verified_empty_omission',0,True),({'runtimes':None},'malformed',None,False),({'runtimes':[]},'explicit_list',0,True),({'runtimes':[{'name':'private runtime URL'}]},'explicit_list',1,False)]:
   with patch('hosted_colab_client.conn.diagnostic_subscription',return_value=dict(safe)),patch('hosted_colab_client.call',return_value=payload) as call:
    d=diagnostic_status();call.assert_called_once_with('list_runtimes',{},timeout=25,normalize_list=False)
   self.assertEqual((d['list_runtimes_state'],d['runtime_count'],d['idle_verified']),(state,count,idle));self.assertEqual(d['free_t4_ready_for_existing_gate'],idle);self.assertNotIn('private runtime',json.dumps(d))
 def test_http_and_authorization_failure_not_leaked(self):
  safe={'auth':'authorized','subscription_http':200,'runtime_specs_http':200,'subscription_tier':'free','runtime_specs_state':'explicit_list','free_t4_spec_eligible':True}
  with patch('hosted_colab_client.conn.diagnostic_subscription',return_value=dict(safe)),patch('hosted_colab_client.call',side_effect=RuntimeError('Colab MCP HTTP 403')):d=diagnostic_status()
  self.assertEqual(d['list_runtimes_http'],403);self.assertEqual(d['auth'],'provider_denied');self.assertFalse(d['idle_verified'])
  with patch('hosted_colab_client.conn.diagnostic_subscription',return_value=dict(safe)),patch('hosted_colab_client.call',side_effect=RuntimeError('private token URL raw payload')):d=diagnostic_status()
  self.assertEqual(d['list_runtimes_state'],'unavailable');self.assertNotIn('private token',json.dumps(d))
 def test_owner_route_explicit_only_no_wake_or_allocation(self):
  cfg=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);broker=Mock();client=TestClient(create_app(cfg,SimpleNamespace(broker=broker)),base_url=cfg.origin);path='/api/recovery/colab-status'
  with patch('hosted_colab_client.diagnostic_status',return_value={'auth':'authorized','idle_verified':False}) as check:
   self.assertEqual(client.get(path).status_code,401);check.assert_not_called();t,_=cfg.issue('session',300);client.cookies.set(COOKIE,t);self.assertEqual(client.get('/recovery').status_code,200);check.assert_not_called();self.assertEqual(client.get(path).status_code,200);check.assert_called_once()
  broker.wake.assert_not_called();broker.resume_gpu.assert_not_called();broker.ledger.mutate.assert_not_called()
