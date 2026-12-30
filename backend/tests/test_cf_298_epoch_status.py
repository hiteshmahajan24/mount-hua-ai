"""Read-only strong snapshot and real provider reservation count, synthetic ledger."""
import unittest,threading
from types import SimpleNamespace
from contextlib import contextmanager
from hosted_cf_298_epoch import CH,VERSION,MODE,status,legacy_digest
import hosted_cloudflare_image as cf
from services.private_archive import ArchiveError

class StatusTests(unittest.TestCase):
    def setUp(self):
        self.day='2026-12-30';self.run='a'*32;self.ident='b'*64;self.u={'hold':{'code':'cf_provider_denied','at':1798500000},'credential_diagnostic':{'status':'complete','http_status':401,'category':'cf_credential_unauthenticated_unverified'},'attempts':{'older':{'day':'2026-12-29','status':'failed'},self.ident:{'day':self.day,'status':'reserved','run':self.run,'identity':self.ident,'epoch':'epoch-fixture','neurons':776}},'days':{self.day:776},'active_runs':{self.run:self.ident}};self.u['hold']['at']=1798500000-86400
        self.e={'mode':MODE,'id':'epoch-fixture','state':'running','chapter':CH,'version':VERSION,'art_revision':'art','job':'job','day':self.day,'parallelism':3,'budget':9000,'runner':'yes','legacy_sha256':legacy_digest(self.u,self.day)};self.u['scene_epoch_298']=self.e;self.row={'job':'job','art_revision':'art','done':0};self.d={'cloudflare_image_usage':self.u,'art_jobs':{f'{CH}:{VERSION}':self.row}};self.lock=threading.RLock();self.fail=False
        def read():
            self.assertTrue(self.lock._is_owned())
            if self.fail:raise ArchiveError('synthetic ETag change')
            return self.d,'fixture'
        self.reader=SimpleNamespace(broker=SimpleNamespace(art_queue=SimpleNamespace(ledger=SimpleNamespace(lock=self.lock,read=read))))
    def test_exact_locked_status_counts(self):
        out=status(self.reader);self.assertEqual(out['state'],'running',out);self.assertTrue(out['active_request']);self.assertEqual(out['reserved_request_count'],1);self.assertEqual(out['active_count'],1);self.assertEqual(out['effective_reserved_neurons'],776)
    def test_read_drift_unknown_never_idle(self):
        self.fail=True;out=status(self.reader);self.assertEqual(out['state'],'unverified');self.assertIsNone(out['active_request']);self.assertIsNone(out['active_count'])
    def test_inconsistent_active_map_and_unknown_storage(self):
        self.u['active_runs']={};out=status(self.reader);self.assertEqual(out['state'],'unverified');self.assertIsNone(out['active_request']);self.u['attempts'][self.ident]['status']='storage_uncertain';self.e['state']='paused';out=status(self.reader);self.assertEqual(out['state'],'paused');self.assertFalse(out['active_request']);self.assertEqual(out['uncertain_request_count'],1)
if __name__=='__main__':unittest.main()
