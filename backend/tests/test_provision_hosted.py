"""Offline provisioner/publisher tests. Mock OAuth and Drive; no network/browser execution."""
import base64,hashlib,json,tempfile,unittest,os
from pathlib import Path
from unittest.mock import Mock,patch
import provision_hosted as ph
from hosted_catalog import encode,decode
from services.private_archive import SCOPE,ArchiveError,ArchiveMissing
from test_private_archive import FakeDrive

class API:
    def __init__(self):self.folders={};self.reserved=0;self.creates=0;self.drive=FakeDrive();self.share=False
    def reserve_folder_id(self):self.reserved+=1;return f'folder_{self.reserved}'
    def verify_folder(self,id):
        if id not in self.folders:raise ArchiveMissing('unavailable')
        if self.share:raise ArchiveError('not private')
    def ensure_folder(self,id):
        if id not in self.folders:self.folders[id]=True;self.creates+=1
        self.verify_folder(id)
    def backend(self,id):self.verify_folder(id);return self.drive

class Metadata:
    def __init__(self,backend):self.backend=backend
    def read(self,id):return self.backend.contents[id],hashlib.sha256(self.backend.contents[id]).hexdigest()
    def replace(self,id,data,etag):
        if self.read(id)[1]!=etag:raise ArchiveError('conflict')
        self.backend.contents[id]=data

class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.api=API()
        # Windows DACL operations are separately documented; synthetic temp tests mock OS ACL verification.
        self.check=patch.object(ph,'checked_file',side_effect=lambda root,name:root/name);self.check.start();self.addCleanup(self.check.stop)
        self.prompt=Mock(side_effect=['a-strong-synthetic-password-123','a-strong-synthetic-password-123'])
    def provision(self,folder=None):return ph.provision(self.root,self.api,folder,self.prompt)
    def test_initial_and_idempotent_reuse_preserve_nonempty_progress(self):
        a=self.provision('connector_invisible');key=base64.b64decode((self.root/ph.ARCHIVE_KEY).read_bytes());session=(self.root/ph.SESSION_KEY).read_bytes();self.assertNotEqual(key,base64.b64decode(session));self.assertEqual(self.api.creates,1);self.assertEqual(self.api.drive.puts,2)
        self.assertEqual(decode('catalog',self.api.drive.contents[a['catalog_id']],key),{'schema':1,'chapters':{}})
        saved={'schema':1,'positions':{'1':{'version':'a'*32,'seconds':3,'updated':1}},'current':'1'};self.api.drive.contents[a['progress_id']]=encode('progress',saved,key)
        b=self.provision();self.assertEqual(a,b);self.assertEqual(self.api.drive.puts,2);self.assertEqual(self.api.creates,1);self.assertEqual(self.prompt.call_count,2);self.assertEqual((self.root/ph.SESSION_KEY).read_bytes(),session);self.assertEqual(decode('progress',self.api.drive.contents[b['progress_id']],key),saved)
    def test_owner_only_existing_folder_reused_and_shared_rejected(self):
        self.api.folders['selected_folder']=True;self.api.share=True
        with self.assertRaises(ArchiveError):self.provision('selected_folder')
        self.assertEqual(self.api.creates,0);self.api.share=False;a=self.provision('selected_folder');self.assertEqual(a['folder_id'],'selected_folder');self.assertEqual(self.api.creates,0)
    def test_reserved_id_recovers_after_upload_interrupt(self):
        original=self.api.drive.get
        def get(id,path):
            if id in self.api.drive.contents and self.api.drive.puts==1 and not getattr(self,'failed',False):self.failed=True;raise ArchiveError('interrupted')
            return original(id,path)
        self.api.drive.get=get
        with self.assertRaises(ArchiveError):self.provision()
        state=ph.read_state(self.root);self.assertIn('catalog_id',state);first=state['catalog_id'];self.api.drive.get=original
        final=self.provision();self.assertEqual(final['catalog_id'],first);self.assertEqual(self.api.drive.puts,2);self.assertEqual(self.api.creates,1)
    def test_missing_key_does_not_create_replacement(self):
        self.provision();(self.root/ph.ARCHIVE_KEY).unlink()
        with self.assertRaises(ph.ProvisionError):self.provision()
        self.assertFalse((self.root/ph.ARCHIVE_KEY).exists())
    def test_loopback_oauth_exact_scope_mock(self):
        client=self.root/'client.json';client.write_text(json.dumps({'installed':{'auth_uri':'https://accounts.google.com/o/oauth2/auth','token_uri':ph.TOKEN_URI,'client_id':'fixture.apps.googleusercontent.com','client_secret':'synthetic'}}))
        fake=Mock();credential=Mock();credential.granted_scopes=[SCOPE];credential.to_json.return_value=json.dumps({'refresh_token':'synthetic-not-real','client_id':'fixture.apps.googleusercontent.com','client_secret':'synthetic','token_uri':ph.TOKEN_URI})
        fake.run_local_server.return_value=credential;factory=Mock(return_value=fake)
        stored=ph.credentials(self.root,client,factory);factory.assert_called_once();self.assertEqual(factory.call_args.kwargs['scopes'],[SCOPE]);self.assertEqual(fake.run_local_server.call_args.kwargs['host'],'127.0.0.1');self.assertEqual(fake.run_local_server.call_args.kwargs['port'],0);self.assertEqual(json.loads(stored.read_text())['scopes'],[SCOPE]);ph.credentials(self.root,None,factory);self.assertEqual(factory.call_count,1)
    def test_broader_oauth_grant_is_not_saved(self):
        client=self.root/'client.json';client.write_text(json.dumps({'installed':{'auth_uri':'https://accounts.google.com/o/oauth2/auth','token_uri':ph.TOKEN_URI,'client_id':'fixture.apps.googleusercontent.com','client_secret':'synthetic'}}));f=Mock();c=Mock();c.granted_scopes=[SCOPE,'https://www.googleapis.com/auth/drive'];f.run_local_server.return_value=c
        with self.assertRaises(ph.ProvisionError):ph.credentials(self.root,client,Mock(return_value=f))
        self.assertFalse((self.root/ph.CREDENTIAL).exists())
    def fixture(self,root,ch,ver):
        folder=root/str(ch)/'versions'/ver;folder.mkdir(parents=True);media={'audio.mp3':b'fixture','captions.srt':b'fixture','timestamps.json':b'[]'}
        for name,data in media.items():(folder/name).write_bytes(data)
        (folder/'manifest.json').write_text(json.dumps({'chapter':ch,'private':True,'noncommercial':True,'duration':1,'source_chunks':[{'quality_report':{'status':'PASS_TECHNICAL','issues':[]}}],'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in media.items()}}))
        (folder.parent.parent/'current.json').write_text(json.dumps({'version':ver,'private':True,'noncommercial':True,'duration':1}))
    def test_publish_selected_only_and_immutable_rerun(self):
        state=self.provision();cache=self.root/'audiostudio-private';self.fixture(cache,1,'a'*32);self.fixture(cache,2,'b'*32)
        with self.assertRaises(ph.ProvisionError):ph.publish_selected(self.root,self.api,cache,[1],False,True,Metadata)
        self.assertEqual(self.api.drive.puts,2)
        self.assertEqual(ph.publish_selected(self.root,self.api,cache,[1],True,True,Metadata),1)
        key=base64.b64decode((self.root/ph.ARCHIVE_KEY).read_bytes());doc=decode('catalog',self.api.drive.contents[state['catalog_id']],key)
        self.assertEqual(set(doc['chapters']),{'1'});self.assertEqual(self.api.drive.puts,3)
        before=self.api.drive.contents[state['progress_id']];ph.publish_selected(self.root,self.api,cache,[1],True,True,Metadata);self.assertEqual(self.api.drive.puts,3);self.assertEqual(self.api.drive.contents[state['progress_id']],before)
    def test_reject_legacy_archive_path(self):
        self.provision()
        with self.assertRaises(ph.ProvisionError):ph.publish_selected(self.root,self.api,self.root/'legacy',[1],True,True,Metadata)
    def test_policy_gate_stops_before_local_or_network_work(self):
        with patch('sys.argv',['provision_hosted','provision']),patch.object(ph,'secure_root') as secure:
            with self.assertRaises(SystemExit):ph.main()
            secure.assert_not_called()

class WindowsSetupTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows ACL regression')
    def test_secure_root_can_reuse_protected_directory(self):
        # Use normal user-local appdata, not the managed terminal's redirected TEMP profile.
        parent=Path.home()/'AppData'/'Local'
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            root=Path(tmp)/'owner-only'
            self.assertEqual(ph.secure_root(root),root.resolve())
            self.assertEqual(ph.secure_root(root),root.resolve())
    @unittest.skipUnless(__import__('sys').version_info >= (3,14),'masked getpass supported')
    def test_password_mask_feedback(self):
        with patch('sys.stdin.isatty',return_value=True),patch('sys.stderr.isatty',return_value=True),patch.object(ph.getpass,'getpass',return_value='synthetic-fixture') as prompt:
            self.assertEqual(ph.secure_password_prompt('Password: '),'synthetic-fixture')
            prompt.assert_called_once_with('Password: ',echo_char='*')

if __name__=='__main__':unittest.main()