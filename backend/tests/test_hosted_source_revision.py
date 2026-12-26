import json,tempfile,unittest,base64
from pathlib import Path
from unittest.mock import patch
from hosted_sources import encode_sources,decode_sources
from hosted_speaker_attribution import resolve_plan
from hosted_local_speaker_review import make_local_receipt
from hosted_cast_review import make_cast_receipt
from services.private_archive import sha
from stage_reviewed_sources import stage_revision,publish_revision
class FakeDrive:
    def __init__(self):self.files={};self.reservations=0
    def verify_folder(self):pass
    def verify_object(self,id):pass
    def reserve(self):self.reservations+=1;return 'new_source_123'
    def put(self,id,path):self.files.setdefault(id,path.read_bytes())
    def get(self,id,path):path.write_bytes(self.files[id])
class TestSourceRevision(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name);self.key=b'x'*32
        # Test-only files use synthetic data; bypass Windows production ACL helper
        # for temp fixtures; the actual staging CLI checks every owner file.
        self.acl=patch('stage_reviewed_sources.checked_file',side_effect=lambda root,n:root/n);self.acl.start();self.addCleanup(self.acl.stop)
        raw='Alice said, “Wait.”';prior=[{'speaker':'Alice','text':'Wait.','spoken_text':'Wait.','voice':'am_fenrir','emotion':'neutral','speed':1}]
        self.doc={'schema':1,'raw':{'296':{'text':raw}},'plans':{'296':prior}}
        (self.p/'archive-key.b64').write_bytes(base64.b64encode(self.key))
        source=self.p/'source-package.enc';source.write_bytes(encode_sources(self.doc,self.key))
        (self.p/'source-archive-receipt.json').write_text(json.dumps({'object_id':'old_source_123','sha256':sha(source),'raw_count':1,'analyzed_count':1,'state':'verified'}))
        plan=resolve_plan(raw,prior)
        (self.p/'speaker-local-review-296.private.json').write_text(json.dumps(make_local_receipt(raw,prior,plan,[],reviewed=True)))
        (self.p/'speaker-cast-review-296.private.json').write_text(json.dumps(make_cast_receipt(raw,plan,[(0,len(raw))],[])))
    def test_stage_preserves_original_and_reuses_identical_local_revision(self):
        before=sha(self.p/'source-package.enc')
        receipt=stage_revision(self.p,[296]);self.assertEqual(receipt['state'],'local_staged_not_uploaded')
        self.assertEqual(sha(self.p/'source-package.enc'),before)
        self.assertEqual(stage_revision(self.p,[296]),receipt)
        d=decode_sources((self.p/receipt['file']).read_bytes(),self.key)
        self.assertEqual(d['raw'],self.doc['raw']);self.assertEqual(d['plans'],self.doc['plans'])
    def test_publish_new_object_once_and_readback(self):
        receipt=stage_revision(self.p,[296]);backend=FakeDrive()
        with self.assertRaises(Exception):publish_revision(self.p,receipt,backend,confirm_owner_private=False)
        sent=publish_revision(self.p,receipt,backend,confirm_owner_private=True)
        self.assertEqual(sent['state'],'verified_new_source_object')
        self.assertEqual(backend.reservations,1)
        self.assertEqual(publish_revision(self.p,receipt,backend,confirm_owner_private=True),sent)
        self.assertEqual(backend.reservations,1)
if __name__=='__main__':unittest.main()

