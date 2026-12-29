import io,json,unittest,urllib.error
from types import SimpleNamespace
from unittest.mock import patch,Mock
from fastapi.testclient import TestClient
from hosted_groq_review import diagnose_held_primary,diagnostic_models_get,primary_config_status,GroqClient,GroqIssue,MODEL,MODELS_ENDPOINT,ENDPOINT
from hosted_render_jobs import JobLedger
from hosted_reader import Config,create_app,COOKIE,hash_password
from test_hosted_art_queue import Meta
KEY='x'*32
INVALID={'error':{'message':'Invalid API Key','type':'invalid_request_error','code':'invalid_api_key'}}
class CredentialDiagnosticTests(unittest.TestCase):
 def setUp(self):
  m=Meta();self.ledger=JobLedger(m,m.key,'jobs-id');self.hold={'code':'groq_provider_denied','at':100};self.ledger.mutate(lambda d:(d.update(groq_usage={'hold':self.hold,'requests':[99]},art_jobs={'296:synthetic':{'state':'queued','groq_visual':{'status':'failed'},'planner_attempt_count':4}}) is None,None))
 def test_exact_readonly_models_http200_401_403_and_sanitization(self):
  for code,body,expected in [(401,INVALID,'groq_provider_invalid_api_key'),(401,{'error':{'message':'private-'+KEY}},'groq_provider_auth_unclassified'),(403,{'error':{'message':'private-'+KEY}},'groq_provider_permissions_denied'),(429,{},'groq_provider_429'),(503,{},'groq_provider_503')]:
   with patch('hosted_groq_review.urllib.request.build_opener') as op:
    op.return_value.open.side_effect=urllib.error.HTTPError(MODELS_ENDPOINT,code,'private',{},io.BytesIO(json.dumps(body).encode()));result=diagnostic_models_get(KEY);self.assertEqual(result,{'http_status':code,'category':expected});req=op.return_value.open.call_args.args[0];self.assertEqual(req.full_url,MODELS_ENDPOINT);self.assertEqual(req.get_method(),'GET');self.assertIsNone(req.data);self.assertNotIn(KEY,str(result))
  with patch('hosted_groq_review.urllib.request.build_opener') as op:
   response=op.return_value.open.return_value.__enter__.return_value;response.status=200;response.read.return_value=json.dumps({'object':'list','data':[{'id':MODEL}]}).encode();self.assertEqual(diagnostic_models_get(KEY),{'http_status':200,'category':'credential_authenticated_model_listed'})
 def test_actual_owner_route_csrf_confirm_and_single_receipt(self):
  conf=Config('https://private-reader.example',hash_password('synthetic-password',b'0'*16),b'x'*32);broker=SimpleNamespace(ledger=self.ledger);client=TestClient(create_app(conf,SimpleNamespace(broker=broker,store=Mock())),base_url=conf.origin);path='/api/recovery/groq-credential-status';self.assertEqual(client.post(path,json={'confirm':True}).status_code,401);token,payload=conf.issue('session',300);client.cookies.set(COOKIE,token);headers={'Origin':conf.origin,'X-CSRF-Token':payload['csrf']};self.assertEqual(client.post(path,json={'confirm':True}).status_code,403);self.assertEqual(client.post(path,json={'confirm':False},headers=headers).status_code,400)
  with patch.dict('os.environ',{'MOUNT_HUA_GROQ_REVIEW_KEY':KEY}),patch('hosted_groq_review.diagnostic_models_get',return_value={'http_status':200,'category':'credential_authenticated_model_listed'}) as req:
   r=client.post(path,json={'confirm':True},headers=headers);self.assertEqual(r.status_code,200);self.assertEqual(r.json()['status'],'complete');self.assertFalse(r.json()['generation_authorized']);self.assertTrue(r.json()['hold_preserved']);self.assertEqual(client.post(path,json={'confirm':True},headers=headers).json()['status'],'held');req.assert_called_once_with(KEY)
  doc=self.ledger.read()[0];self.assertEqual(doc['groq_usage']['hold'],self.hold);self.assertEqual(doc['groq_usage']['requests'],[99]);self.assertEqual(doc['art_jobs']['296:synthetic']['planner_attempt_count'],4);self.assertNotIn(KEY,str(doc));self.assertEqual(doc['groq_usage']['credential_diagnostic']['status'],'complete')
 def test_active_work_and_crash_hold_no_second_diagnostic(self):
  self.ledger.mutate(lambda d:(d['art_jobs']['296:synthetic']['groq_visual'].update(status='running') is None,None))
  with patch('hosted_groq_review.diagnostic_models_get') as req:self.assertEqual(diagnose_held_primary(self.ledger)['status'],'held');req.assert_not_called()
  self.ledger.mutate(lambda d:(d['art_jobs']['296:synthetic']['groq_visual'].update(status='failed') is None,None))
  with patch('hosted_groq_review.diagnostic_models_get',side_effect=KeyboardInterrupt()):
   with self.assertRaises(KeyboardInterrupt):diagnose_held_primary(self.ledger)
  with patch('hosted_groq_review.diagnostic_models_get') as req:self.assertEqual(diagnose_held_primary(self.ledger)['status'],'held');req.assert_not_called()
 def test_configuration_format_without_network_and_prospective_post_categories(self):
  with patch('hosted_groq_review.urllib.request.build_opener') as op:
   for key,category in [('', 'primary_config_missing'),(KEY+' ','primary_config_surrounding_whitespace'),('x','primary_config_invalid_format')]:self.assertEqual(diagnostic_models_get(key),{'http_status':None,'category':category})
   op.assert_not_called()
  for status,body,expected in [(401,INVALID,'groq_provider_invalid_api_key'),(401,{},'groq_provider_auth_unclassified'),(403,{},'groq_provider_permissions_denied')]:
   with patch('hosted_groq_review.urllib.request.build_opener') as op:
    op.return_value.open.side_effect=urllib.error.HTTPError(ENDPOINT,status,'private',{},io.BytesIO(json.dumps(body).encode()));client=GroqClient(KEY,free_confirmed=True,privacy_confirmed=True,text_consent=True)
    with self.assertRaisesRegex(GroqIssue,expected):client.request('synthetic','data',{'type':'OBJECT'})
    op.return_value.open.assert_called_once()
if __name__=='__main__':unittest.main()
