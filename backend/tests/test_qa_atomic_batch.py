"""Actual authorized owner batch QA route, synthetic encrypted candidate data.
No provider requests other than existing mocked initial generation.
"""
import copy,unittest
from unittest.mock import patch
from hosted_visual_qa import partial_snapshot,review_partial,CHECKS
from hosted_catalog import MetadataPreconditionConflict
from hosted_visual_worker import digest,canonical
import test_cf_298_epoch as fixture
import hosted_cf_298_epoch as ep

class AtomicBatchTests(unittest.TestCase):
    login=fixture.EpochTests.login;generate=fixture.EpochTests.generate;correct=fixture.EpochTests.correct;start=fixture.EpochTests.start
    def setUp(self):
        fixture.EpochTests.setUp(self);self.assertEqual(self.start().status_code,202);self.url=f'/api/art/{ep.CH}/{ep.VERSION}/review/batch';self.page=f'/review-batch/{ep.CH}/{ep.VERSION}';self.key=ep.row_key()
    def exact(self,name,decision):
        _,_,_,fp,detail,*_=partial_snapshot(self.reader,ep.CH,ep.VERSION,name)
        return {'candidate':fp,'scene':name,'image_sha256':detail['image']['sha256'],'decision':decision,'checks':list(CHECKS) if decision=='approve' else [],'note':'Actual synthetic fixture visual inspection, distinct scene and source.' if decision=='approve' else 'Actual synthetic visible modern object must be removed.'}
    def batch_body(self,*decisions):
        meta=self.client.get(self.url).json();self.assertEqual(meta['state'],'metadata_only',meta);return {'confirm':True,'full_candidate':meta['full_candidate'],'registry_sha256':meta['registry_sha256'],'decisions':list(decisions)}
    def post(self,body,headers=None):return self.client.post(self.url,json=body,headers=self.h if headers is None else headers)
    def test_mixed_atomic_batch_exact_selected_decrypt_preserves_others(self):
        review_partial(self.reader,ep.CH,ep.VERSION,'scene-001',self.exact('scene-001','approve'));b=self.batch_body(self.exact('scene-002','reject'),self.exact('scene-003','approve'))
        before=self.q.ledger.read()[0];storage=self.reader.broker.visual_worker.storage
        self.assertEqual(self.post(b,headers={}).status_code,403)
        page=self.client.get(self.page);self.assertEqual(page.status_code,200);self.assertIn('already genuinely inspected',page.text);self.assertIn('no partial writes',page.text.lower())
        with patch.object(storage,'read',wraps=storage.read) as read:
            r=self.post(b);self.assertEqual(r.status_code,200,r.text);self.assertEqual(read.call_count,2)
        out=r.json();self.assertEqual(out['recorded_count'],2);self.assertFalse(out['publication']);self.assertFalse(out['provider_called']);self.assertEqual({x['scene']:x['decision'] for x in out['receipts']},{'scene-002':'reject','scene-003':'approve'})
        d=self.q.ledger.read()[0];row=d['art_jobs'][self.key];old=before['art_jobs'][self.key];self.assertEqual(row['qa_scene_receipts']['scene-001'],old['qa_scene_receipts']['scene-001']);self.assertEqual(row['candidate_batches'],old['candidate_batches']);self.assertEqual(row['state'],'review_required');self.assertEqual(d['cloudflare_image_usage'],before['cloudflare_image_usage']);self.assertEqual(len(self.sent),42)
        for entry in out['receipts']:self.assertEqual(entry['receipt_sha256'],digest(canonical(row['qa_scene_receipts'][entry['scene']])))
        self.assertEqual(self.post(b).status_code,409);self.assertEqual(self.q.ledger.read()[0],d)
    def test_invalid_unknown_duplicate_and_existing_receipt_abort_entire_batch(self):
        review_partial(self.reader,ep.CH,ep.VERSION,'scene-001',self.exact('scene-001','approve'));one=self.exact('scene-002','reject');two=self.exact('scene-003','approve');b=self.batch_body(one,two);before=self.q.ledger.read()[0]
        cases=[{**b,'confirm':False},{**b,'full_candidate':'f'*64},{**b,'registry_sha256':'f'*64},{**b,'decisions':[one,{**two,'image_sha256':'f'*64}]},{**b,'decisions':[one,{**two,'candidate':'f'*64}]},{**b,'decisions':[one,{**two,'checks':[]}]},{**b,'decisions':[one,one]},{**b,'decisions':[one,self.exact('scene-001','approve')]},{**b,'decisions':[one,{**two,'scene':'scene-999'}]}]
        for v in cases:
            self.assertEqual(self.post(v).status_code,409);self.assertEqual(self.q.ledger.read()[0],before)
        self.assertEqual(len(self.sent),42)
    def test_formal_cas_conflict_once_ambiguous_write_not_retried(self):
        b=self.batch_body(self.exact('scene-002','approve'),self.exact('scene-003','reject'));ledger=self.q.ledger;transport=ledger.transport;orig=transport.replace;calls=[]
        def k(oid,data,tag):
            if oid==ledger.id:
                calls.append(oid)
                if len(calls)==1:raise MetadataPreconditionConflict('synthetic formal 412 no write')
            return orig(oid,data,tag)
        with patch.object(transport,'replace',side_effect=k):
            r=self.post(b);self.assertEqual(r.status_code,200,r.text);self.assertEqual(len(calls),2)
        b2=self.batch_body(self.exact('scene-004','reject'),self.exact('scene-005','approve'));calls=[]
        def uncertain(oid,data,tag):
            z=orig(oid,data,tag)
            if oid==ledger.id:calls.append(oid);raise RuntimeError('synthetic lost acknowledgement')
            return z
        with patch.object(transport,'replace',side_effect=uncertain):
            r=self.post(b2);self.assertEqual(r.status_code,409,r.text);self.assertEqual(r.json()['state'],'unconfirmed');self.assertEqual(len(calls),1)
        d=self.q.ledger.read()[0];rr=d['art_jobs'][self.key]['qa_scene_receipts'];self.assertEqual(rr['scene-004']['decision'],'reject');self.assertEqual(rr['scene-005']['decision'],'approve');self.assertEqual(self.post(b2).status_code,409);self.assertEqual(self.q.ledger.read()[0],d);self.assertEqual(len(self.sent),42)
if __name__=='__main__':unittest.main()
