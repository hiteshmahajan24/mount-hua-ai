import base64,io,json,time,unittest,os
from unittest.mock import patch
from PIL import Image
from test_alt_candidate import AlternateTests,C,V
from hosted_cloudflare_image import Config,MODEL,Held,day,request,reference_inputs,reserve_neurons,fields,select_crops,normalize_provider_image,verify_crop_scope
class FakeResponse:
 def __init__(self,code=200,body=b'',typ='application/json'):self.status_code=code;self.body=body;self.headers={'Content-Type':typ}
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def iter_bytes(self,n):yield self.body

def png(w=1344,h=768):
 b=io.BytesIO();Image.new('RGB',(w,h),'navy').save(b,format='PNG');return b.getvalue()

class CloudflareAdapterTests(AlternateTests):
 def setUp(self):
  super().setUp()
  from hosted_visual_worker import digest
  refmeta=self.worker.inputs.read('visual-inputs-v1',self.worker.inputs.index)['refs']['char_a']
  refmeta.update(revision='1'*32,id='fixture-ref-id',sha256=digest(self.worker.inputs._reference('char_a',refmeta)))
  self.env={'MOUNT_HUA_CF_FREE_CONFIRMED':'1','MOUNT_HUA_CF_SOURCE_CONSENT':'1','MOUNT_HUA_CF_DEDICATED_USAGE_CONFIRMED':'1','MOUNT_HUA_CF_ACCOUNT_ID':'a'*32,'MOUNT_HUA_CF_TOKEN':'fixture_token_only_not_real','MOUNT_HUA_CF_NEURON_BUDGET':'4000','MOUNT_HUA_CF_BUDGET_UTC_DAY':day(time.time())}
  self.path=self.alt+'scene-001/generate-cloudflare'
 def test_exact_route_private_generation_and_durable_storage(self):
  self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True};b=png();before=self.q.ledger.read()[0]['gpu_hold']
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(body=json.dumps({'success':True,'errors':[],'result':{'image':base64.b64encode(b).decode()}}).encode())) as post:
   self.assertEqual(self.client.post(self.path,json=body).status_code,403)
   r=self.client.post(self.path,json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['done'],1);self.assertTrue(r.json()['qa_required']);self.assertFalse(r.json()['published']);args,kw=post.call_args;self.assertIn(MODEL,args[1]);self.assertFalse(kw['follow_redirects']);files=dict(kw['files']);self.assertEqual(files['width'][1],'1344');self.assertEqual(files['height'][1],'768');self.assertEqual(files['input_image_0'][2],'image/png')
   self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);post.assert_called_once()
  doc=self.q.ledger.read()[0];self.assertEqual(doc['gpu_hold'],before);rec=list(doc['cloudflare_image_usage']['attempts'].values())[0];self.assertEqual(rec['status'],'complete');self.assertNotIn('fixture_token',str(doc));self.assertIsNone(self.art.get_manifest(C,V))
 def test_denied_429_503_hold_and_no_repeat(self):
  for status,code in [(403,'cf_provider_denied'),(429,'cf_provider_rate_limited'),(503,'cf_provider_unavailable')]:
   self.setUp();self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True}
   with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(status)) as post:
    r=self.client.post(self.path,json=body,headers=self.headers);self.assertEqual(r.status_code,409);self.assertEqual(r.json()['detail'],code)
    self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);post.assert_called_once()
   usage=self.q.ledger.read()[0]['cloudflare_image_usage'];self.assertEqual(usage['hold']['code'],code);self.assertGreater(usage['days'][day(time.time())],0)
 def test_disabled_budget_and_invalid_response(self):
  self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True}
  with patch.dict(os.environ,{},clear=True),patch('hosted_cloudflare_image.httpx.stream') as post:
   self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);post.assert_not_called()
  with patch.dict(os.environ,{**self.env,'MOUNT_HUA_CF_NEURON_BUDGET':'1'}),patch('hosted_cloudflare_image.httpx.stream') as post:
   self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);post.assert_not_called()
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,png(100,100),'image/png')) as post:
   self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,409);post.assert_called_once()
  self.assertEqual(self.q.ledger.read()[0]['cloudflare_image_usage']['hold']['code'],'cf_response_uncertain')
 def test_batch_auth_all_remaining_saved_and_no_second_start(self):
  self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True,'resume':False};path=self.path+'-batch';p=png()
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,p,'image/png')) as post:
   self.assertEqual(self.client.post(path,json=body).status_code,403)
   page=self.client.get(f'/alternate-review/{C}/{V}/scene-001');self.assertIn('cf-batch',page.text)
   r=self.client.post(path,json=body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertEqual(post.call_count,2)
   st=self.client.get(self.alt+'cloudflare-batch-status').json();self.assertEqual(st['state'],'complete');self.assertEqual(st['done'],2);self.assertTrue(st['qa_required'])
   self.assertEqual(self.client.post(path,json=body,headers=self.headers).status_code,409);self.assertEqual(post.call_count,2)
  self.assertIsNone(self.art.get_manifest(C,V))
 def test_batch_denial_stops_and_explicit_resume_rejected(self):
  self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True,'resume':False}
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',side_effect=[FakeResponse(200,png(),'image/png'),FakeResponse(429)]) as post:
   self.assertEqual(self.client.post(self.path+'-batch',json=body,headers=self.headers).status_code,202);self.assertEqual(post.call_count,2)
   st=self.client.get(self.alt+'cloudflare-batch-status').json();self.assertEqual(st['state'],'paused');self.assertEqual(st['done'],1);self.assertTrue(st['provider_held'])
   self.assertEqual(self.client.post(self.alt+'scene-002/generate-cloudflare-batch',json={'context':self.get_context(2)['context'],'confirm':True,'resume':True},headers=self.headers).status_code,409);self.assertEqual(post.call_count,2)
 def test_batch_budget_pause_then_explicit_genuinely_unstarted_resume(self):
  self.login_alt();body={'context':self.get_context(1)['context'],'confirm':True,'resume':False}
  with patch.dict(os.environ,{**self.env,'MOUNT_HUA_CF_NEURON_BUDGET':'800'}),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,png(),'image/png')) as post:
   self.assertEqual(self.client.post(self.path+'-batch',json=body,headers=self.headers).status_code,202);post.assert_called_once()
   st=self.client.get(self.alt+'cloudflare-batch-status').json();self.assertEqual(st['state'],'paused');self.assertEqual(st['reason'],'cf_budget_exhausted');self.assertEqual(st['done'],1)
  # Synthetic owner independently verifies larger remaining free grant, prior
  # spend counts against it and no already-started scene is resent.
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,png(),'image/png')) as post:
   self.assertEqual(self.client.post(self.alt+'scene-002/generate-cloudflare-batch',json={'context':self.get_context(2)['context'],'confirm':True,'resume':True},headers=self.headers).status_code,202);post.assert_called_once()
   self.assertEqual(self.client.get(self.alt+'cloudflare-batch-status').json()['state'],'complete')
 def test_batch_resume_fences_old_claim_without_replaying(self):
  from hosted_cloudflare_image import start_batch,run_batch
  self.login_alt();ctx=self.get_context(1);body={'context':ctx['context'],'confirm':True,'resume':False};cfg=Config('a'*32,'fixture_token_only_not_real',4000,day(time.time()))
  old=start_batch(self.reader,C,V,'scene-001',body,config=cfg)
  new=start_batch(self.reader,C,V,'scene-001',{**body,'resume':True},config=cfg)
  self.assertNotEqual(old['claim'],new['claim'])
  with patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,png(),'image/png')) as post:
   run_batch(self.reader,old,config=cfg);post.assert_not_called()
   run_batch(self.reader,new,config=cfg);self.assertEqual(post.call_count,2)
 def test_grounded_style_and_exact_face_crop_inputs(self):
  from hosted_visual_worker import digest
  source=png(1024,512);second=png(640,960);spec={'id':'scene-001','characters':[{'id':'char_a','region':[0,.1,.4,.9]},{'id':'char_b','region':[.6,.1,1,.9]}],'prompt':'Two distinct distant sword-practitioners interact in a courtyard.','negative':'No present-day objects','seed':7}
  crops={'char_a':{'sha256':digest(source),'box':[100,30,500,450]},'char_b':{'sha256':digest(second),'box':[120,100,500,620]}}
  parts=reference_inputs(spec,{'char_a':source,'char_b':second},crops)
  self.assertEqual([p['kind'] for p in parts],['full_sheet','full_sheet','face_crop','face_crop']);self.assertEqual(parts[2]['original'],digest(source));self.assertEqual(parts[2]['crop_box'],[100,30,500,450]);self.assertLessEqual(max(parts[3]['size']),510);self.assertEqual(reserve_neurons(parts),820)
  evidence=[{'text':'PRIVATE RAW NOVEL TEXT SHOULD NEVER LEAVE THE SERVER','semantic':{'location':'old courtyard','cast':['char_a','char_b'],'action':'watch opponents','memory':'present','emotion':'focused'}}]
  prompt=fields(spec,parts,evidence)['prompt'];self.assertIn('2D Korean',prompt);self.assertIn('watch opponents',prompt);self.assertIn('Two distinct distant',prompt);self.assertIn('SAME char_a',prompt);self.assertNotIn('PRIVATE RAW NOVEL TEXT',prompt);self.assertIn('not the composition',prompt)
  with self.assertRaises(Held):reference_inputs(spec,{'char_a':source,'char_b':second},{'char_a':{'sha256':'0'*64,'box':[100,30,500,450]}})
  with self.assertRaises(Held):reference_inputs(spec,{'char_a':source,'char_b':second},{'char_a':{'sha256':digest(source),'box':[100,30,500,700]}})
  three={**spec,'characters':spec['characters']+[{'id':'char_c','region':[.4,0,.6,1]}]}
  with self.assertRaises(Held):reference_inputs(three,{'char_a':source,'char_b':second,'char_c':source},crops)
  cfg=Config('a'*32,'fixture_token_only_not_real',4000,day(time.time()),crops,{'scene-001':['char_b']})
  chosen=select_crops(three,cfg);threeparts=reference_inputs(three,{'char_a':source,'char_b':second,'char_c':source},chosen);self.assertEqual([p['id'] for p in threeparts],['char_a','char_b','char_c','char_b'])
 def test_native_jpeg_conversion_and_exact_crop_scope(self):
  from hosted_visual_worker import digest
  raw=io.BytesIO();Image.new('RGB',(1344,768),'red').save(raw,format='JPEG');b=raw.getvalue();converted,meta=normalize_provider_image(b)
  self.assertTrue(converted.startswith(b'\x89PNG'));self.assertEqual(meta['original_provider_format'],'JPEG');self.assertEqual(meta['original_provider_image_sha256'],digest(b));self.assertEqual(meta['converted_png_sha256'],digest(converted));self.assertEqual(meta['original_provider_dimensions'],[1344,768])
  with self.assertRaises(Held):normalize_provider_image(png(512,512))
  cfg=Config('a'*32,'fixture_token_only_not_real',4000,day(time.time()),{'char_a':{'sha256':'0'*64,'box':[1,1,5,5]}},{},'b'*64,'c'*32)
  with self.assertRaises(Held):verify_crop_scope(cfg,{'art_revision':'d'*32,'owner_plan_import':{'plan_sha256':'b'*64,'scene_review_policy':'all_grounded_scene_changes_v1'}})
  verify_crop_scope(cfg,{'art_revision':'c'*32,'owner_plan_import':{'plan_sha256':'b'*64,'scene_review_policy':'all_grounded_scene_changes_v1'}})
  self.login_alt();ctx=self.get_context(1)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,b,'image/jpeg')):
   self.assertEqual(self.client.post(self.path,json={'context':ctx['context'],'confirm':True},headers=self.headers).status_code,200)
  usage=self.q.ledger.read()[0]['cloudflare_image_usage'];receipt=list(usage['attempts'].values())[0];self.assertEqual(receipt['provider_media']['original_provider_image_sha256'],digest(b));self.assertIn('2D Korean',receipt['exact_visual_prompt'])
 def test_scoped_oauth_dot_token_config_and_private_ui(self):
  from hosted_cloudflare_image import valid_bearer
  self.assertTrue(valid_bearer('cfoat_'+'x'*40+'.'+'y'*46));self.assertTrue(valid_bearer('fixture_token_only_not_real'))
  for bad in ['x'*40+'.'+'y'*46,'cfoat_'+'x'*40+'\nAuthorization: Bearer y','cfoat_'+'x'*40+' ','cfoat_'+'x'*40+';','cfoat_abc']:
   self.assertFalse(valid_bearer(bad))
  self.login_alt()
  with patch.dict(os.environ,{**self.env,'MOUNT_HUA_CF_TOKEN':'cfoat_'+'x'*40+'.'+'y'*46}):
   self.assertIn('cf-batch',self.client.get(f'/alternate-review/{C}/{V}/scene-001').text)
  with patch.dict(os.environ,{**self.env,'MOUNT_HUA_CF_TOKEN':'x'*40+'.'+'y'*46}):
   self.assertNotIn('id="cf-batch"',self.client.get(f'/alternate-review/{C}/{V}/scene-001').text)
 def test_original_reference_and_conservative_bound(self):
  source=png(1024,512);parts=reference_inputs({'characters':[{'id':'char_a','region':'left'}]},{'char_a':source});self.assertEqual(parts[0]['size'],[510,255]);self.assertTrue(parts[0]['transformed']);self.assertEqual(parts[0]['original'],__import__('hashlib').sha256(source).hexdigest());self.assertEqual(reserve_neurons(parts),754);self.assertEqual(reserve_neurons([]),732);self.assertEqual(reserve_neurons(parts*3),798);self.assertGreater(24*reserve_neurons(parts),10000)
  with self.assertRaises(Held):reference_inputs({'characters':[{'id':'char_a','region':'left'}]}, {})
 # inherited manual tests covered in original suite
 test_alternate_auth_reference_binding_and_verified_qa=None
 test_out_of_order_scene_is_saved_immediately_and_duplicate_is_idempotent=None
 test_private_html_page_and_downloadable_reference_no_leakage=None
 test_alternate_upload_uncertain_reuses_exact_object=None
if __name__=='__main__':unittest.main()
