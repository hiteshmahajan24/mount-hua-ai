import base64,io,json,unittest
from PIL import Image
from test_hosted_visual_qa import TestVisualQA,C,V,ORIGIN
from hosted_visual_worker import canonical,digest
from hosted_gpu_hold import safe_hold
from hosted_visual_qa import CHECKS

class AlternateTests(TestVisualQA):
 def setUp(self):
  super().setUp()
  self.alt=f'/api/art/{C}/{V}/alternate/'
  plan=self.worker.inputs.read('visual-plan-v1','x')
  def reset(doc):
   r=doc['art_jobs'][f'{C}:{V}'];r.update(state='failed',phase='candidate_retry_required',done=0)
   r.pop('candidate_batches');r.pop('candidate_plan_hash')
   r['owner_plan_import']={'state':'complete','plan_sha256':digest(canonical(plan)),'scene_review_policy':'all_grounded_scene_changes_v1'}
   # Use the exact approved fixture identity, with a real durable GPU quota hold.
   doc['gpu_hold']=safe_hold('colab_allocate_resource_exhausted',1,{'provider_status':'RESOURCE_EXHAUSTED','provider_reason':'QUOTA_EXCEEDED_USAGE_TIME'})
   return True,None
  self.q.ledger.mutate(reset)
 def login_alt(self):
  token,session=self.config.issue('session',600);self.client.cookies.set('mh_session',token)
  from hosted_reader import COOKIE
  self.client.cookies.set(COOKIE,token);self.headers={'Origin':ORIGIN,'X-CSRF-Token':session['csrf']}
 def get_context(self,n):
  r=self.client.get(self.alt+f'scene-{n:03d}/context');self.assertEqual(r.status_code,200,r.text);return r.json()
 def payload(self,n,info):
  p=io.BytesIO();Image.new('RGB',(1344,768),color=(n*31,75,115)).save(p,format='PNG');b=p.getvalue()
  return {'context':info['context'],'png_base64':base64.b64encode(b).decode(),'png_sha256':digest(b),'provenance':{'provider':'authorized fixture generator','model':'fixture alternate model','generation_id':f'fixture-{n}','reference_conditioned':True,'notes':'Synthetic fixture uses authorized exact references'},'confirm':True}
 def test_alternate_auth_reference_binding_and_verified_qa(self):
  self.assertEqual(self.client.get(self.alt+'scene-001/context').status_code,401)
  self.login_alt();ctx=self.get_context(1);ctx2=self.get_context(2)
  self.assertIn('char_a',ctx['identity']['references'])
  self.assertEqual(self.client.get(self.alt+'scene-001/reference/char_a?context_sha256=bad').status_code,404)
  rr=self.client.get(self.alt+'scene-001/reference/char_a?context_sha256='+ctx['context']);self.assertEqual(rr.status_code,200);self.assertEqual(digest(rr.content),ctx['identity']['references']['char_a'])
  self.assertEqual(self.client.get(self.alt+'scene-001/reference/other?context_sha256='+ctx['context']).status_code,404)
  hold=self.q.ledger.read()[0]['gpu_hold']
  body=self.payload(1,ctx)
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=body).status_code,403)
  stale=self.payload(2,ctx2);stale['context']='bad';self.assertEqual(self.client.post(self.alt+'scene-002/candidate',json=stale,headers=self.headers).status_code,409)
  r=self.client.post(self.alt+'scene-001/candidate',json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(r.json()['done'],1);self.assertIsNone(self.art.get_manifest(C,V))
  self.assertEqual(self.q.pending(),[]);self.assertEqual(self.q.ledger.read()[0]['gpu_hold'],hold)
  r=self.client.post(self.alt+'scene-002/candidate',json=self.payload(2,self.get_context(2)),headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  i=self.client.get(self.base);self.assertEqual(i.status_code,200,i.text);i=i.json()
  self.assertEqual(i['scenes'][0]['generation_provenance']['model'],'fixture alternate model')
  self.assertEqual(self.publish_now(i).status_code,409)
  for n in range(2):self.assertEqual(self.decide(n,i).status_code,200)
  self.assertEqual(self.publish_now(i).status_code,200)
  self.assertEqual(self.q.ledger.read()[0]['gpu_hold'],hold)
 def test_out_of_order_scene_is_saved_immediately_and_duplicate_is_idempotent(self):
  self.login_alt();ctx=self.get_context(2);body=self.payload(2,ctx)
  r=self.client.post(self.alt+'scene-002/candidate',json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual(row['done'],1);self.assertEqual(row['candidate_batches'][0]['start'],1);self.assertIsNone(self.art.get_manifest(C,V))
  same=self.client.post(self.alt+'scene-002/candidate',json=body,headers=self.headers);self.assertEqual(same.status_code,200,same.text);self.assertTrue(same.json()['already_verified'])
  newer=self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers);self.assertEqual(newer.status_code,200,newer.text)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual([r['start'] for r in row['candidate_batches']],[0,1]);self.assertEqual(row['state'],'review_required')
 def test_private_html_page_and_downloadable_reference_no_leakage(self):
  from html.parser import HTMLParser
  page=f'/alternate-review/{C}/{V}/scene-001'
  self.assertEqual(self.client.get(page).status_code,401);self.assertEqual(self.client.get('/alternate-review.js').status_code,401)
  self.login_alt();r=self.client.get(page);self.assertEqual(r.status_code,200,r.text)
  self.assertEqual(r.headers['cache-control'],'private, no-store')
  class Collect(HTMLParser):
   def __init__(self):super().__init__();self.images=[];self.links=[]
   def handle_starttag(self,tag,attrs):
    d=dict(attrs)
    if tag=='img':self.images.append(d)
    if tag=='a':self.links.append(d)
  p=Collect();p.feed(r.text);ref=next(x for x in p.images if x.get('alt')=='Reference char_a')
  self.assertEqual(self.client.get(ref['src']).status_code,200)
  self.assertIn(ref['src'],[x['href'] for x in p.links if x.get('download')=='char_a.png'])
  self.assertNotIn('fixture-plan',r.text);self.assertNotIn('fixture-index',r.text)
  self.assertIn('type="file" id="png"',r.text)
  self.assertEqual(self.client.get('/alternate-review.js').status_code,200)
  self.assertEqual(self.client.get('/alternate-review.css').status_code,200)
  self.assertEqual(self.client.get('/visual-review.js').status_code,200)
  self.assertEqual(self.client.get('/visual-review.css').status_code,200)
  self.assertEqual(self.client.get(f'/alternate-review/{C}/{V}/scene-999').status_code,409)
  self.archive.focus=310;self.assertEqual(self.client.get(page).status_code,409)
 def prepare_partial_receipt_test(self):
  from hosted_visual_qa import partial_snapshot
  index=self.worker.inputs.read('visual-inputs-v1','fixture-index');ref=self.worker.inputs._reference('char_a',{})
  index['refs']['char_a'].update(revision='b'*32,id='fixture-ref',sha256=digest(ref))
  self.login_alt()
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  _,_,row,fp,d,refs,b=partial_snapshot(self.reader,C,V,'scene-001')
  api=f'/api/art/{C}/{V}/review-scene/scene-001'
  body={'candidate':fp,'scene':'scene-001','image_sha256':d['image']['sha256'],'decision':'reject','checks':list(CHECKS)[:3],'note':'Actual synthetic fixture has a specifically inspected costume defect.'}
  return api,body
 def test_three_and_four_checks_rejection_is_valid_and_diagnostic_categories_are_fixed(self):
  from hosted_visual_qa import partial_snapshot
  api,body=self.prepare_partial_receipt_test()
  stale=self.client.post(api,json={**body,'image_sha256':'b'*64},headers=self.headers);self.assertEqual(stale.status_code,409);self.assertEqual(stale.json()['category'],'invalid_review_attestation')
  short=self.client.post(api,json={**body,'note':'x'},headers=self.headers);self.assertEqual(short.status_code,409);self.assertEqual(short.json()['category'],'invalid_review_checks_or_note')
  r=self.client.post(api,json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['decision'],'reject');self.assertEqual(r.json()['image_sha256'],body['image_sha256']);self.assertRegex(r.json()['receipt_sha256'],'^[0-9a-f]{64}$')
  again=self.client.post(api,json=body,headers=self.headers);self.assertEqual(again.status_code,409);self.assertEqual(again.json()['state'],'check_receipt')
  self.assertEqual(self.client.post(self.alt+'scene-002/candidate',json=self.payload(2,self.get_context(2)),headers=self.headers).status_code,200)
  _,_,row,fp,d,refs,b=partial_snapshot(self.reader,C,V,'scene-002')
  second=f'/api/art/{C}/{V}/review-scene/scene-002'
  r=self.client.post(second,json={**body,'candidate':fp,'scene':'scene-002','image_sha256':d['image']['sha256'],'checks':list(CHECKS)[:4]},headers=self.headers)
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(self.client.get(second+'/receipt').json()['receipt']['checks'],sorted(CHECKS[:4]))
 def test_known_prewrite_read_drift_and_http412_recheck_exact_receipt(self):
  from hosted_catalog import MetadataReadChanged,MetadataPreconditionConflict,encode,decode
  from unittest.mock import patch
  api,body=self.prepare_partial_receipt_test();meta=self.q.ledger.transport
  old_read=meta.read;old_replace=meta.replace;reads=[0];writes=[0]
  def read(id):
   reads[0]+=1
   if reads[0]==1:raise MetadataReadChanged('synthetic read drift, no write')
   return old_read(id)
  def replace(id,data,tag):
   writes[0]+=1
   if writes[0]==1:
    doc=decode('jobs',meta.doc,meta.key);doc['fixture_other_scene_progress']=True;meta.doc=encode('jobs',doc,meta.key);meta.rev+=1
    raise MetadataPreconditionConflict('synthetic formal 412')
   old_replace(id,data,tag)
  with patch.object(meta,'read',side_effect=read),patch.object(meta,'replace',side_effect=replace):
   r=self.client.post(api,json=body,headers=self.headers)
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(writes[0],2)
  doc=self.q.ledger.read()[0];self.assertTrue(doc['fixture_other_scene_progress'])
  self.assertEqual(doc['art_jobs'][f'{C}:{V}']['qa_scene_receipts']['scene-001']['decision'],'reject')
 def test_ambiguous_write_never_replayed_and_authoritative_readback_resolves(self):
  from unittest.mock import patch
  api,body=self.prepare_partial_receipt_test();meta=self.q.ledger.transport;real=meta.replace;calls=[0]
  def lost(id,data,tag):
   calls[0]+=1;real(id,data,tag);raise OSError('sensitive transport detail fixture should not leak')
  with patch.object(meta,'replace',side_effect=lost):
   r=self.client.post(api,json=body,headers=self.headers)
  self.assertEqual(r.status_code,409);self.assertEqual(r.json(),{'state':'unconfirmed','category':'metadata_write_unconfirmed','publication':False});self.assertEqual(calls[0],1)
  self.assertEqual(self.client.get(api+'/receipt').json()['receipt']['decision'],'reject')
 def test_successful_exact_receipt_readback_allows_unrelated_ledger_update(self):
  from hosted_catalog import encode,decode
  from unittest.mock import patch
  api,body=self.prepare_partial_receipt_test();meta=self.q.ledger.transport;real=meta.replace
  def unrelated(id,data,tag):
   real(id,data,tag);doc=decode('jobs',meta.doc,meta.key);doc['fixture_parallel_sibling_done']=True;meta.doc=encode('jobs',doc,meta.key);meta.rev+=1
  with patch.object(meta,'replace',side_effect=unrelated):r=self.client.post(api,json=body,headers=self.headers)
  self.assertEqual(r.status_code,200,r.text);self.assertTrue(self.q.ledger.read()[0]['fixture_parallel_sibling_done'])
  self.assertEqual(self.client.get(api+'/receipt').json()['receipt']['image_sha256'],body['image_sha256'])
 def test_partial_scene_review_during_generation_persists_into_complete_publish(self):
  from html.parser import HTMLParser
  from hosted_visual_qa import partial_snapshot
  # Supply metadata hashes expected by the optimized exact selected reference cache.
  index=self.worker.inputs.read('visual-inputs-v1','fixture-index')
  ref=self.worker.inputs._reference('char_a',{})
  index['refs']['char_a'].update(revision='b'*32,id='fixture-ref',sha256=digest(ref))
  page=f'/review-scene/{C}/{V}/scene-001';api=f'/api/art/{C}/{V}/review-scene/scene-001'
  self.assertEqual(self.client.get(page).status_code,401)
  self.assertEqual(self.client.get(api+'/receipt').status_code,401)
  self.login_alt()
  self.assertEqual(self.client.get(page).status_code,409)
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  self.assertEqual(self.client.get(self.base).status_code,409)
  r=self.client.get(page);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.headers['cache-control'],'private, no-store')
  class Media(HTMLParser):
   def __init__(self):super().__init__();self.images=[]
   def handle_starttag(self,t,a):
    if t=='img':self.images.append(dict(a))
  parser=Media();parser.feed(r.text)
  self.assertEqual(len(parser.images),2)
  # Inline media are exact bytes already verified by the server; no redundant browser read.
  for img in parser.images:self.assertTrue(img['src'].startswith('data:image/'))
  decoded={x['alt']:base64.b64decode(x['src'].split(',',1)[1],validate=True) for x in parser.images}
  self.assertEqual(digest(decoded['Reference char_a']),digest(ref))
  center,q,row,fp,detail,refs,b=partial_snapshot(self.reader,C,V,'scene-001')
  self.assertEqual(decoded['Exact candidate scene-001'],b)
  self.assertEqual(digest(decoded['Exact candidate scene-001']),detail['image']['sha256'])
  body={'candidate':fp,'scene':'scene-001','image_sha256':detail['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Actual synthetic image inspected against selected reference.'}
  absent=self.client.get(api+'/receipt').json();self.assertEqual(absent['state'],'not_recorded');self.assertEqual(absent['image_sha256'],detail['image']['sha256'])
  self.assertIn('no review receipt recorded for this exact candidate',r.text)
  self.assertEqual(self.client.get(api+'/candidate?candidate=bad').status_code,404)
  self.assertEqual(self.client.get(api+'/reference/other?candidate='+fp).status_code,404)
  self.assertEqual(self.client.post(api,json=body).status_code,403)
  self.assertEqual(self.client.post(api,json={**body,'checks':[]},headers=self.headers).status_code,409)
  hold=self.q.ledger.read()[0]['gpu_hold']
  # Simulate the next distinct scene reserved while first is actually reviewed.
  def reserve(doc):
   doc['art_jobs'][f'{C}:{V}']['candidate_upload']={'scene':'scene-002'};return True,None
  self.q.ledger.mutate(reserve)
  self.assertEqual(self.client.post(api,json=body,headers=self.headers).status_code,200)
  recorded=self.client.get(api+'/receipt').json();self.assertEqual(recorded['state'],'recorded');self.assertEqual(recorded['candidate'],fp);self.assertEqual(recorded['receipt']['checks'],sorted(CHECKS));self.assertEqual(recorded['receipt']['note'],body['note'])
  current=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}']
  self.assertEqual(current['candidate_upload'],{'scene':'scene-002'});self.assertEqual(current['done'],1);self.assertEqual(current['state'],'queued')
  self.assertEqual(self.client.post(api,json=body,headers=self.headers).status_code,409)
  def clear(doc):
   doc['art_jobs'][f'{C}:{V}'].pop('candidate_upload');return True,None
  self.q.ledger.mutate(clear)
  self.assertEqual(self.client.post(self.alt+'scene-002/candidate',json=self.payload(2,self.get_context(2)),headers=self.headers).status_code,200)
  info=self.client.get(self.base).json()
  self.assertEqual(info['receipts']['scene-001']['scope'],'exact_scene_qa_v1')
  self.assertEqual(self.publish_now(info).status_code,409)
  self.assertEqual(self.decide(1,info).status_code,200)
  self.assertEqual(self.publish_now(info).status_code,200)
  self.assertEqual(self.q.ledger.read()[0]['gpu_hold'],hold)
 def test_new_verified_defect_supersedes_approval_without_erasing_receipt_or_starting_provider(self):
  from hosted_visual_qa import partial_snapshot
  index=self.worker.inputs.read('visual-inputs-v1','fixture-index');ref=self.worker.inputs._reference('char_a',{})
  index['refs']['char_a'].update(revision='b'*32,id='fixture-ref',sha256=digest(ref))
  self.login_alt()
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  api=f'/api/art/{C}/{V}/review-scene/scene-001';page=f'/review-scene/{C}/{V}/scene-001'
  _,_,row,fp,d,refs,b=partial_snapshot(self.reader,C,V,'scene-001')
  approval={'candidate':fp,'scene':'scene-001','image_sha256':d['image']['sha256'],'decision':'approve','checks':list(CHECKS),'note':'Initial genuine synthetic review.'}
  correction={'candidate':fp,'scene':'scene-001','image_sha256':d['image']['sha256'],'reason':'Verified actual costume defect discovered on independent second review.','confirm':True}
  self.assertEqual(self.client.post(api+'/reopen',json=correction,headers=self.headers).status_code,409)
  self.assertEqual(self.client.post(api,json=approval,headers=self.headers).status_code,200)
  old=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}']['qa_scene_receipts']['scene-001'];hold=self.q.ledger.read()[0]['gpu_hold']
  self.assertIn('Record correction and reject this exact scene',self.client.get(page).text)
  self.assertEqual(self.client.post(api+'/reopen',json=correction).status_code,403)
  self.assertEqual(self.client.post(api+'/reopen',json={**correction,'image_sha256':'b'*64},headers=self.headers).status_code,409)
  self.assertEqual(self.client.post(api+'/reopen',json={**correction,'confirm':False},headers=self.headers).status_code,409)
  r=self.client.post(api+'/reopen',json=correction,headers=self.headers);self.assertEqual(r.status_code,200,r.text);self.assertFalse(r.json()['repair_queued'])
  after=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}']
  self.assertEqual(after['done'],1);self.assertEqual(after['state'],'queued');self.assertNotIn('repair_pending',after)
  self.assertEqual(after['qa_review_corrections']['scene-001'][0]['prior_receipt'],old)
  self.assertEqual(after['qa_scene_receipts']['scene-001']['decision'],'reject')
  recorded=self.client.get(api+'/receipt').json();self.assertEqual(recorded['receipt']['decision'],'reject');self.assertEqual(recorded['corrections'],1);self.assertEqual(recorded['receipt']['note'],correction['reason'])
  self.assertEqual(after['qa_scene_receipts']['scene-001']['supersedes_sha256'],digest(canonical(old)))
  self.assertEqual(self.client.post(api+'/reopen',json=correction,headers=self.headers).status_code,409)
  self.assertEqual(self.client.post(self.alt+'scene-002/candidate',json=self.payload(2,self.get_context(2)),headers=self.headers).status_code,200)
  info=self.client.get(self.base).json();self.assertEqual(self.decide(1,info).status_code,200)
  self.assertEqual(self.publish_now(info).status_code,409);self.assertIsNone(self.art.get_manifest(C,V))
  self.assertEqual(self.q.ledger.read()[0]['gpu_hold'],hold)
 def test_inline_media_budget_falls_back_to_exact_private_urls(self):
  from hosted_visual_qa import partial_page,partial_snapshot
  from unittest.mock import patch
  index=self.worker.inputs.read('visual-inputs-v1','fixture-index');ref=self.worker.inputs._reference('char_a',{})
  index['refs']['char_a'].update(revision='b'*32,id='fixture-ref',sha256=digest(ref))
  self.login_alt();self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  _,_,row,fp,d,refs,b=partial_snapshot(self.reader,C,V,'scene-001')
  with patch('hosted_visual_qa.MAX_INLINE_QA_MEDIA',0):
   html=partial_page(C,V,'scene-001',fp,d,row,'fixture',refs,b)
  self.assertNotIn('data:image/',html);self.assertIn('/candidate?candidate='+fp,html);self.assertIn('/reference/char_a?candidate='+fp,html)
 def test_partial_rejection_and_drift_never_publishes(self):
  from hosted_visual_qa import partial_snapshot
  index=self.worker.inputs.read('visual-inputs-v1','fixture-index');ref=self.worker.inputs._reference('char_a',{})
  index['refs']['char_a'].update(revision='b'*32,id='fixture-ref',sha256=digest(ref))
  self.login_alt()
  self.assertEqual(self.client.post(self.alt+'scene-002/candidate',json=self.payload(2,self.get_context(2)),headers=self.headers).status_code,200)
  page=f'/review-scene/{C}/{V}/scene-002';api=f'/api/art/{C}/{V}/review-scene/scene-002'
  _,_,row,fp,d,refs,b=partial_snapshot(self.reader,C,V,'scene-002')
  body={'candidate':fp,'scene':'scene-002','image_sha256':d['image']['sha256'],'decision':'reject','checks':[],'note':'Synthetic fixture rejection, actual missing accuracy.'}
  # Exact original registry metadata changes, then actual read blocks.
  index['refs']['char_a']['sha256']='d'*64
  self.assertEqual(self.client.get(page).status_code,409)
  self.assertEqual(self.client.post(api,json=body,headers=self.headers).status_code,409)
  index['refs']['char_a']['sha256']=digest(ref)
  self.assertEqual(self.client.post(api,json={**body,'image_sha256':'f'*64},headers=self.headers).status_code,409)
  self.assertEqual(self.client.post(api,json=body,headers=self.headers).status_code,200)
  self.assertEqual(self.client.post(self.base+'/repair',json={'candidate':fp,'scene':'scene-002','confirm':True},headers=self.headers).status_code,409)
  self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=self.payload(1,self.get_context(1)),headers=self.headers).status_code,200)
  info=self.client.get(self.base).json()
  self.assertEqual(self.decide(0,info).status_code,200);self.assertEqual(self.publish_now(info).status_code,409)
  self.assertIsNone(self.art.get_manifest(C,V))
  repaired=self.client.post(self.base+'/repair',json={'candidate':info['candidate'],'scene':'scene-002','confirm':True},headers=self.headers);self.assertEqual(repaired.status_code,200,repaired.text)
  self.assertEqual(self.client.get(page).status_code,409)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertIn('scene-001',row['qa_scene_receipts']);self.assertEqual(row['repair_pending'],{'scene-002':1})
 def test_alternate_upload_uncertain_reuses_exact_object(self):
  from unittest.mock import patch
  self.login_alt();ctx=self.get_context(1);body=self.payload(1,ctx)
  real=self.vstore.put
  def lost(oid,p):real(oid,p);raise OSError('Lost fixture response')
  with patch.object(self.vstore,'put',side_effect=lost):
   self.assertEqual(self.client.post(self.alt+'scene-001/candidate',json=body,headers=self.headers).status_code,409)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];oid=row['candidate_upload']['receipt']['id'];self.assertEqual(row['done'],0)
  r=self.client.post(self.alt+'scene-001/candidate',json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  row=self.q.ledger.read()[0]['art_jobs'][f'{C}:{V}'];self.assertEqual(row['candidate_batches'][0]['id'],oid)
 # Parent fixture's regular pinned QA tests intentionally don't apply to reset alternate fixture.
 test_auth_stale_review_publish_and_cache=None
 test_rejected_candidate_cannot_be_published_even_with_other_scene_approved=None
 test_repair_rejected_scene_preserves_sibling_approval_and_requires_new_review=None
 test_focus_and_candidate_corruption=None
