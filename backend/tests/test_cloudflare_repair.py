import unittest,os,io
from unittest.mock import patch
from PIL import Image
from hosted_visual_qa import partial_snapshot,CHECKS
from hosted_visual_worker import canonical,digest
from hosted_cloudflare_image import day
from test_cloudflare_image import CloudflareAdapterTests,FakeResponse,png,C,V
def colored(color):
 b=io.BytesIO();Image.new('RGB',(1344,768),color).save(b,format='PNG');return b.getvalue()
class RepairTests(unittest.TestCase):
 def setUp(self):
  self.f=CloudflareAdapterTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.f.login_alt();self.client=self.f.client;self.headers=self.f.headers;self.env=self.f.env;self.base=self.f.alt+'scene-002/repair-cloudflare'
  ctx=self.f.get_context(1)['context']
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,png(),'image/png')):
   r=self.client.post(self.f.alt+'scene-001/generate-cloudflare-batch',json={'confirm':True,'context':ctx,'resume':False},headers=self.headers);self.assertEqual(r.status_code,202,r.text)
  for n,decision in ((1,'approve'),(2,'reject')):
   scene=f'scene-{n:03d}';_,_,row,fp,detail,_,_=partial_snapshot(self.f.reader,C,V,scene)
   body={'candidate':fp,'scene':scene,'image_sha256':detail['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Synthetic grounded action gaze needs correction' if decision=='reject' else 'Synthetic actual visual approval'}
   r=self.client.post(f'/api/art/{C}/{V}/review-scene/{scene}',json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  _,_,row,fp,detail,_,_=partial_snapshot(self.f.reader,C,V,'scene-002')
  self.body={'confirm':True,'correction_reviewed':True,'candidate':fp,'image_sha256':detail['image']['sha256'],'review_sha256':digest(canonical(row['qa_scene_receipts']['scene-002'])),'defect':'action_gaze','correction':'Turn eyes toward the grounded action, not the viewer.'}
 def test_exact_repair_preserves_original_and_sibling_and_requires_new_qa(self):
  old=self.f.q.ledger.read()[0];row=old['art_jobs'][f'{C}:{V}'];orig=row['candidate_batches'][1];original_bytes=self.f.vstore.values[orig['id']];sibling=row['qa_scene_receipts']['scene-001']
  self.assertIn('cf-repair',self.client.get(f'/review-scene/{C}/{V}/scene-002').text)
  self.assertEqual(self.client.post(self.base,json=self.body).status_code,403)
  with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(200,colored('lime'),'image/png')) as post:
   bad={**self.body,'review_sha256':'b'*64};self.assertEqual(self.client.post(self.base,json=bad,headers=self.headers).status_code,409);post.assert_not_called()
   r=self.client.post(self.base,json=self.body,headers=self.headers);self.assertEqual(r.status_code,202,r.text);self.assertTrue(r.json()['qa_required']);post.assert_called_once()
   self.assertEqual(self.client.post(self.base,json=self.body,headers=self.headers).status_code,409);post.assert_called_once()
  doc=self.f.q.ledger.read()[0];live=doc['art_jobs'][f'{C}:{V}'];self.assertEqual(live['candidate_batches'],row['candidate_batches']);self.assertEqual(self.f.vstore.values[orig['id']],original_bytes);self.assertEqual(live['qa_scene_receipts']['scene-001'],sibling);self.assertNotIn('scene-002',live['qa_scene_receipts']);self.assertEqual(live['state'],'review_required');self.assertEqual(live['candidate_repairs']['scene-002']['attempt'],1);self.assertNotEqual(live['candidate_repairs']['scene-002']['receipt']['id'],orig['id']);self.assertEqual(live['qa_rejected_history']['scene-002'][0]['review'],row['qa_scene_receipts']['scene-002']);self.assertEqual(doc['gpu_hold'],old['gpu_hold']);self.assertIsNone(self.f.art.get_manifest(C,V))
  receipts=[a for a in doc['cloudflare_image_usage']['attempts'].values() if a.get('repair_attempt')==1];self.assertEqual(len(receipts),1);self.assertEqual(receipts[0]['status'],'complete');self.assertIn('ISOLATED REVIEWED VISUAL CORRECTION',receipts[0]['exact_visual_prompt']);self.assertEqual(receipts[0]['rejected_review_sha256'],self.body['review_sha256'])
 def test_denied_uncertain_and_active_guard_preserve_plan_no_replay(self):
  for status in (403,429,503,500):
   with self.subTest(status=status):
    self.setUp();old=self.f.q.ledger.read()[0];self.f.q.ledger.mutate(lambda d:(d['cloudflare_image_usage'].update(active='fixture-active') is None,None))
    with patch.dict(os.environ,self.env),patch('hosted_cloudflare_image.httpx.stream',return_value=FakeResponse(status)) as post:
     self.assertEqual(self.client.post(self.base,json=self.body,headers=self.headers).status_code,409);post.assert_not_called()
     self.f.q.ledger.mutate(lambda d:(d['cloudflare_image_usage'].pop('active',None) is not None,None))
     self.assertEqual(self.client.post(self.base,json=self.body,headers=self.headers).status_code,202);post.assert_called_once()
     self.assertEqual(self.client.post(self.base,json=self.body,headers=self.headers).status_code,409);post.assert_called_once()
    d=self.f.q.ledger.read()[0];row=d['art_jobs'][f'{C}:{V}'];self.assertEqual(row['candidate_batches'],old['art_jobs'][f'{C}:{V}']['candidate_batches']);self.assertEqual(row['qa_scene_receipts']['scene-001'],old['art_jobs'][f'{C}:{V}']['qa_scene_receipts']['scene-001']);self.assertEqual(row['repair_pending'],{'scene-002':1});self.assertTrue(d['cloudflare_image_usage']['hold']);self.assertFalse(d['cloudflare_image_usage'].get('active'));self.assertIsNone(self.f.art.get_manifest(C,V))
 def test_approved_or_budget_rejected_before_claim(self):
  with patch.dict(os.environ,{**self.env,'MOUNT_HUA_CF_NEURON_BUDGET':'1600'}),patch('hosted_cloudflare_image.httpx.stream') as post:
   self.assertEqual(self.client.post(self.base,json=self.body,headers=self.headers).status_code,409);post.assert_not_called()
   row=self.f.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual(row['state'],'review_required');self.assertNotIn('repair_pending',row);self.assertEqual(row['qa_scene_receipts']['scene-002']['decision'],'reject')
if __name__=='__main__':unittest.main()
