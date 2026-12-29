"""Offline synthetic fixtures; no Google access, credentials, real chapter or TTS."""
import hashlib,json,tempfile,unittest
from pathlib import Path
from services.private_archive import PrivateArchive, ArchiveError, ArchiveMissing, DriveBackend

class FakeDrive:
    def __init__(self): self.contents={};self.ids=0;self.puts=0;self.fail=False
    def reserve(self): self.ids+=1;return f'opaque_id_{self.ids}'
    def put(self,object_id,path):
        if self.fail: raise ArchiveError('unavailable')
        if object_id not in self.contents: self.contents[object_id]=path.read_bytes();self.puts+=1
    def get(self,object_id,path):
        if self.fail: raise ArchiveError('unavailable')
        if object_id not in self.contents: raise ArchiveMissing('not found')
        path.write_bytes(self.contents[object_id])

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.drive=FakeDrive();self.a=PrivateArchive(self.root,self.drive,b'k'*32)
    def fixture(self,ch,ver):
        p=self.root/str(ch)/'versions'/ver;p.mkdir(parents=True)
        files={'audio.mp3':b'synthetic fixture', 'timestamps.json':b'[]', 'captions.srt':b'fixture'}
        for name,data in files.items():(p/name).write_bytes(data)
        (p/'manifest.json').write_text(json.dumps({'chapter':ch,'private':True,'noncommercial':True,'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in files.items()}}))
        (self.root/str(ch)/'current.json').write_text(json.dumps({'version':ver}))
        return p
    def test_encrypted_verified_idempotent_archive(self):
        v='a'*32;p=self.fixture(3,v); x=self.a.archive(3,v); y=self.a.archive(3,v)
        self.assertEqual(x['id'],y['id']);self.assertEqual(self.drive.puts,1)
        self.assertNotIn(b'synthetic fixture',self.drive.contents[x['id']]);self.assertTrue(p.exists())
    def test_hot_window_and_rehydrate(self):
        v='a'*32
        for ch in range(1,15):self.fixture(ch,v);self.a.archive(ch,v)
        self.a.set_window(4);self.a.prune()
        self.assertEqual([c for c in range(1,15) if (self.root/str(c)/'versions'/v).exists()],list(range(3,12)))
        self.a.set_window(7);self.a.prefetch();self.a.prune()
        self.assertEqual([c for c in range(1,15) if (self.root/str(c)/'versions'/v).exists()],list(range(6,15)))
        self.assertEqual((self.root/'8'/'versions'/v/'audio.mp3').read_bytes(),b'synthetic fixture')
    def test_failed_archive_does_not_evict_and_reuses_id(self):
        v='a'*32;p=self.fixture(1,v);self.drive.fail=True
        with self.assertRaises(ArchiveError):self.a.archive(1,v)
        self.a.set_window(9);self.a.prune();self.assertTrue(p.exists())
        self.drive.fail=False;self.a.archive(1,v);self.assertEqual(self.drive.ids,1);self.a.prune();self.assertFalse(p.exists())
    def test_tampered_remote_archive_never_publishes(self):
        v='a'*32;p=self.fixture(1,v);rec=self.a.archive(1,v);self.a.set_window(9);self.a.prune()
        self.drive.contents[rec['id']]=self.drive.contents[rec['id']][:-1]+b'x'
        with self.assertRaises(ArchiveError):self.a.ensure(1,v)
        self.assertFalse(p.exists())
    def test_stream_lease_protects_from_eviction(self):
        v='a'*32;p=self.fixture(1,v);self.a.archive(1,v);self.a.set_window(9)
        with self.a.lease(1,v):self.a.prune();self.assertTrue(p.exists())
        self.a.prune();self.assertFalse(p.exists())
    def test_bad_hash_cannot_archive(self):
        v='a'*32;p=self.fixture(1,v);(p/'audio.mp3').write_bytes(b'changed')
        with self.assertRaises(ArchiveError):self.a.archive(1,v)
        self.assertEqual(self.drive.puts,0)
    def test_offline_cold_restore_keeps_existing_hot(self):
        v='a'*32;self.fixture(1,v);self.fixture(8,v);self.a.archive(1,v);self.a.archive(8,v)
        self.a.set_window(8);self.a.prune();self.drive.fail=True
        with self.assertRaises(ArchiveError):self.a.ensure(1,v)
        self.assertTrue(self.a.ensure(8,v).exists())

    def test_restart_reuses_reserved_id_and_keeps_window(self):
        v='b'*32;self.fixture(1,v);self.a.set_window(9);self.drive.fail=True
        with self.assertRaises(ArchiveError):self.a.archive(1,v)
        self.drive.fail=False;other=PrivateArchive(self.root,self.drive,b'k'*32)
        self.assertEqual(other.window(),set(range(8,17)));other.archive(1,v)
        self.assertEqual(self.drive.ids,1);self.assertEqual(self.drive.puts,1)
    def test_concurrent_archive_requests_create_one_object(self):
        from concurrent.futures import ThreadPoolExecutor
        v='c'*32;self.fixture(2,v)
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda _:self.a.archive(2,v),range(4)))
        self.assertEqual(len({x['id'] for x in results}),1);self.assertEqual(self.drive.puts,1)
    def test_prefetch_distinguishes_valid_corrupt_missing(self):
        v='d'*32;self.fixture(1,v);p=self.fixture(2,v);(p/'audio.mp3').write_bytes(b'corrupt');self.a.set_window(2)
        status=self.a.prefetch();self.assertEqual(status[1],'verified_cached');self.assertEqual(status[2],'corrupt_render');self.assertEqual(status[3],'missing_render');self.assertEqual(self.drive.puts,0)

    def test_optional_authorized_source_is_archived_and_restored(self):
        v='e'*32;p=self.fixture(1,v);data=b'Original authorized test sentence.';(p/'source.txt').write_bytes(data)
        manifest=json.loads((p/'manifest.json').read_text());manifest['source_text_authorized']=True
        manifest['files']['source.txt']={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()};(p/'manifest.json').write_text(json.dumps(manifest))
        self.a.archive(1,v);self.a.set_window(9);self.a.prune();self.assertFalse(p.exists());self.a.ensure(1,v)
        self.assertEqual((p/'source.txt').read_bytes(),data)
    def test_unlisted_or_unconsented_source_is_not_uploaded(self):
        v='f'*32;p=self.fixture(1,v);(p/'source.txt').write_bytes(b'unconsented')
        with self.assertRaises(ArchiveError):self.a.archive(1,v)
        self.assertEqual(self.drive.puts,0)
    def test_drive_folder_and_object_checks_fail_closed(self):
        from unittest.mock import Mock
        backend=DriveBackend(Mock(),'folder_1234')
        owner={'type':'user','role':'owner'}
        folder={'id':'folder_1234','mimeType':'application/vnd.google-apps.folder','ownedByMe':True,'trashed':False,'permissions':[owner]}
        backend._metadata=Mock(return_value=folder);backend.verify_folder()
        backend._metadata.return_value={**folder,'permissions':[owner,{'type':'anyone','role':'reader'}]}
        with self.assertRaises(ArchiveError):backend.verify_folder()
        backend._metadata.return_value={'id':'object_1234','mimeType':'application/octet-stream','ownedByMe':True,'trashed':False,'permissions':[owner],'parents':['other_folder']}
        with self.assertRaises(ArchiveError):backend.verify_object('object_1234')
        backend._metadata.return_value['parents']=['folder_1234'];backend.verify_object('object_1234')

class HostedSecretPathTests(unittest.TestCase):
    def test_flat_docker_layout_allows_only_external_secrets(self):
        import os,base64
        import services.private_archive as pa
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);app=root/'app'; external=root/'external';cache=root/'cache'
            app.mkdir(); external.mkdir(); cache.mkdir()
            key=external/'key';cred=external/'oauth.json';key.write_bytes(base64.b64encode(b'x'*32));cred.write_text('{}');key.chmod(0o600);cred.chmod(0o600)
            env={'MOUNT_HUA_ENABLE_DRIVE_ARCHIVE':'1','MOUNT_HUA_DRIVE_OAUTH_FILE':str(cred),'MOUNT_HUA_ARCHIVE_KEY_FILE':str(key),'MOUNT_HUA_DRIVE_FOLDER_ID':'fixture_folder'}
            with patch.object(pa,'__file__',str(app/'services'/'private_archive.py')),patch.dict(os.environ,env),patch.object(DriveBackend,'configured',return_value=FakeDrive()):
                self.assertIsInstance(PrivateArchive.from_env(cache),PrivateArchive)
                unsafe=app/'key';unsafe.write_bytes(key.read_bytes());unsafe.chmod(0o600)
                with patch.dict(os.environ,{'MOUNT_HUA_ARCHIVE_KEY_FILE':str(unsafe)}):
                    with self.assertRaises(ArchiveError):PrivateArchive.from_env(cache)
                unsafe=cache/'key';unsafe.write_bytes(key.read_bytes());unsafe.chmod(0o600)
                with patch.dict(os.environ,{'MOUNT_HUA_ARCHIVE_KEY_FILE':str(unsafe)}):
                    with self.assertRaises(ArchiveError):PrivateArchive.from_env(cache)

if __name__=='__main__':unittest.main()