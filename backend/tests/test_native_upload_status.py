"""Synthetic exact scene native attempt1 read-only status and readback-only recovery."""
import unittest
from unittest.mock import patch
from services.private_archive import ArchiveError,ArchiveMissing
import hosted_cf_298_epoch as ep
import test_native_complex_fallback as fixture
class DiagnosticTests(unittest.TestCase):
    login=fixture.ComplexNativeTests.login;generate=fixture.ComplexNativeTests.generate;correct=fixture.ComplexNativeTests.correct;start=fixture.ComplexNativeTests.start;record=fixture.ComplexNativeTests.record;mint=fixture.ComplexNativeTests.mint;meta=fixture.ComplexNativeTests.meta;replacement=fixture.ComplexNativeTests.replacement
    def setUp(self):
        fixture.ComplexNativeTests.setUp(self);self.n='scene-023';base,body=self.meta(self.n);r=self.client.post(base+'/manual-repair-complex',json=body,headers=self.h);self.assertEqual(r.status_code,200,r.text);self.body=self.replacement(self.n);self.url=f'/api/art/{ep.CH}/{ep.VERSION}/alternate/{self.n}/candidate';self.status=self.url.replace('/candidate','/native-upload-status')
    def test_actual_lost_ack_read_only_then_exact_reconcile_no_write(self):
        storage=self.reader.broker.visual_worker.storage;old=storage.upload
        def lost(*args):old(*args);raise ArchiveError('synthetic lost acknowledgement')
        self.assertEqual(self.client.get(self.status).json()['state'],'staged_no_upload_reservation')
        with patch.object(storage,'upload',side_effect=lost) as write:
            self.assertEqual(self.client.post(self.url,json=self.body,headers=self.h).status_code,409);self.assertEqual(write.call_count,1)
        before=self.q.ledger.read()[0]
        with patch.object(storage,'upload',side_effect=AssertionError('never write again')) as write:
            s=self.client.get(self.status).json();self.assertEqual(s['state'],'reserved_object_readback_verified',s);self.assertEqual(s['png_sha256'],self.body['png_sha256']);self.assertFalse(s['retry_authorized']);self.assertEqual(self.q.ledger.read()[0],before)
            result=self.client.post(self.url,json=self.body,headers=self.h);self.assertEqual(result.status_code,200,result.text);write.assert_not_called()
        s=self.client.get(self.status).json();self.assertEqual(s['state'],'candidate_readback_verified');self.assertTrue(s['qa_required'])
    def test_exact_506_note_and_control_chars_block_before_reservation_459_passes(self):
        before=self.q.ledger.read()[0];storage=self.reader.broker.visual_worker.storage
        original=self.body['provenance'];short=original['notes']+' '+('x'*(458-len(original['notes'])))
        self.assertEqual(len(short),459)
        for note in (short+'x'*47,short[:20]+'\n'+short[21:]):
            with patch.object(storage,'upload',side_effect=AssertionError('invalid provenance must not write')) as write:
                response=self.client.post(self.url,json={**self.body,'provenance':{**original,'notes':note}},headers=self.h)
                self.assertEqual(response.status_code,409,response.text);self.assertEqual(response.json()['detail'],'native_provenance_invalid');self.assertEqual(self.q.ledger.read()[0],before);write.assert_not_called()
        response=self.client.post(self.url,json={**self.body,'provenance':{**original,'notes':short}},headers=self.h)
        self.assertEqual(response.status_code,200,response.text);self.assertTrue(response.json()['qa_required'])
    def test_reserved_absent_does_not_write_or_clear_stage(self):
        storage=self.reader.broker.visual_worker.storage
        with patch.object(storage,'upload',side_effect=ArchiveError('synthetic before-write unknown')):
            self.assertEqual(self.client.post(self.url,json=self.body,headers=self.h).status_code,409)
        before=self.q.ledger.read()[0];old=storage.read;pending=before['art_jobs'][ep.row_key()]['candidate_upload']['receipt']['id']
        def read(row,rec):
            if rec['id']==pending:raise ArchiveMissing('fixture reserved object missing')
            return old(row,rec)
        with patch.object(storage,'read',side_effect=read),patch.object(storage,'upload',side_effect=AssertionError('never rewrite absent')) as write:
            s=self.client.get(self.status).json();self.assertEqual(s['state'],'reserved_object_missing_held',s);self.assertEqual(self.client.post(self.url,json=self.body,headers=self.h).status_code,409);write.assert_not_called()
        self.assertEqual(self.q.ledger.read()[0],before)
