"""Hosted auth/range/durable restore tests with synthetic bytes, never cloud calls."""
import hashlib,json,re,tempfile,unittest
from pathlib import Path
from fastapi.testclient import TestClient
from hosted_reader import Config,Reader,create_app,hash_password,COOKIE
from hosted_catalog import DurableCatalog,encode,decode,export_catalog
from services.private_archive import PrivateArchive,ArchiveError
from test_private_archive import FakeDrive

ORIGIN='https://private-reader.onrender.com';KEY=b'x'*32;PASSWORD='synthetic-only-password';VER='a'*32
class Meta:
    def __init__(self):self.data={};self.revisions={};self.fail=False
    def read(self,object_id):
        if self.fail:raise ArchiveError('offline')
        return self.data[object_id],str(self.revisions[object_id])
    def replace(self,object_id,data,tag):
        if str(self.revisions[object_id])!=tag:raise ArchiveError('collision')
        self.data[object_id]=data;self.revisions[object_id]+=1

class HostedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.config=Config(ORIGIN,hash_password(PASSWORD,b'0'*16),b'y'*32)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.backend=FakeDrive();self.meta=Meta()
        archive=PrivateArchive(self.root/'original',self.backend,KEY);folder=archive.root/'1'/'versions'/VER;folder.mkdir(parents=True)
        media={'audio.mp3':b'0123456789','timestamps.json':b'[]','captions.srt':b'fixture','source.txt':b'Original authorized fixture.'}
        for name,data in media.items():(folder/name).write_bytes(data)
        manifest={'chapter':1,'private':True,'noncommercial':True,'source_text_authorized':True,'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in media.items()}}
        (folder/'manifest.json').write_text(json.dumps(manifest));(archive.root/'1'/'current.json').write_text(json.dumps({'version':VER,'duration':10,'private':True,'noncommercial':True,'source_text_authorized':True}))
        archive.archive(1,VER);catalog=export_catalog(archive.root)
        for key,kind,doc in [('catalog_id','catalog',catalog),('progress_id','progress',{'schema':1,'positions':{},'current':None})]:self.meta.data[key]=encode(kind,doc,KEY);self.meta.revisions[key]=1
        self.client,self.reader=self.start('ephemeral1')
    def start(self,name):
        reader=Reader(PrivateArchive(self.root/name,self.backend,KEY),DurableCatalog(self.meta,'catalog_id','progress_id',KEY));self.addCleanup(reader.pool.shutdown,wait=True)
        return TestClient(create_app(self.config,reader),base_url=ORIGIN),reader
    def login(self,client=None):
        client=client or self.client;r=client.get('/login');csrf=re.search(r'name="csrf" value="([^"]+)"',r.text)[1]
        r=client.post('/login',data={'password':PASSWORD,'csrf':csrf},headers={'Origin':ORIGIN},follow_redirects=False)
        self.assertEqual(r.status_code,303);self.assertIn('Secure',r.headers['set-cookie']);self.assertIn('HttpOnly',r.headers['set-cookie'])
        return client.get('/api/catalog').json()['csrf']
    def test_fail_closed_default(self):
        c=TestClient(create_app(),base_url=ORIGIN)
        for path in ('/','/login','/api/catalog','/assets/reader.js','/media/1/'+VER+'/audio.mp3'):self.assertEqual(c.get(path).status_code,503)
    def test_anonymous_direct_origin_denied_everywhere(self):
        for path in ('/api/catalog','/assets/reader.js','/assets/style.css','/media/1/'+VER+'/audio.mp3','/media/1/'+VER+'/manifest.json','/media/1/'+VER+'/source.txt','/docs','/openapi.json','/unknown'):
            self.assertEqual(self.client.get(path).status_code,401,path)
        self.assertEqual(self.client.get('/',follow_redirects=False).status_code,303)
        self.assertEqual(self.client.head('/media/1/'+VER+'/audio.mp3').status_code,401)
        self.assertEqual(self.client.get('/login',headers={'Host':'evil.invalid'}).status_code,403)
        self.assertNotIn('Original authorized fixture',self.client.get('/login').text)
    def test_responsive_login_assets_and_no_index(self):
        r=self.client.get('/login')
        self.assertEqual(r.status_code,200)
        self.assertIn('noindex',r.headers.get('x-robots-tag',''))
        self.assertIn('href="/login.css"',r.text)
        css=self.client.get('/login.css')
        self.assertEqual(css.status_code,200)
        self.assertIn('text/css',css.headers['content-type'])
        self.assertIn('min-height:48px',css.text)
        self.assertEqual(self.client.get('/assets/style.css').status_code,401)
        self.assertEqual(self.client.get('/api/catalog').status_code,401)
    def test_cinematic_frontend_is_private_and_only_serves_built_assets(self):
        front=self.root/'frontend-dist'; (front/'assets').mkdir(parents=True)
        (front/'index.html').write_text('<html><title>Mount Hua cinematic frontend</title></html>')
        (front/'assets'/'app-deadbeef.js').write_text('/* safe built fixture */')
        (front/'private.txt').write_text('must not be served')
        client=TestClient(create_app(self.config,self.reader,frontend=front),base_url=ORIGIN)
        self.assertEqual(client.get('/player',follow_redirects=False).status_code,303)
        self.assertEqual(client.get('/assets/app-deadbeef.js').status_code,401)
        self.login(client)
        self.assertIn('Mount Hua cinematic frontend',client.get('/').text)
        self.assertIn('Mount Hua cinematic frontend',client.get('/player?chapter=1').text)
        self.assertEqual(client.get('/assets/app-deadbeef.js').status_code,200)
        self.assertEqual(client.get('/private.txt').status_code,404)
        self.assertEqual(client.get('/assets/../private.txt').status_code,404)
        self.assertEqual(client.get('/api/catalog').json()['chapters'][0]['chapter'],1)
    def test_private_theme_authenticated_range_and_tamper(self):
        from hosted_theme import PrivateTheme,encrypt_asset
        source=self.root/'synthetic.mp4';source.write_bytes(b'0123456789')
        encrypted=self.root/'theme.enc';encrypt_asset(source,encrypted,KEY,'background.mp4')
        oid=self.backend.reserve();self.backend.put(oid,encrypted)
        theme=PrivateTheme(self.root/'theme-cache',self.backend,KEY,{'background.mp4':{'id':oid,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}})
        client=TestClient(create_app(self.config,self.reader,theme=theme),base_url=ORIGIN)
        self.assertEqual(client.get('/theme/background.mp4').status_code,401)
        self.login(client);r=client.get('/theme/background.mp4',headers={'Range':'bytes=2-5'})
        self.assertEqual((r.status_code,r.content),(206,b'2345'));self.assertEqual(r.headers['cache-control'],'private, no-store')
        self.assertEqual(client.get('/theme/other.mp4').status_code,404)
        self.backend.contents[oid]=self.backend.contents[oid][:-1]+bytes([self.backend.contents[oid][-1]^1])
        fresh=PrivateTheme(self.root/'theme-fresh',self.backend,KEY,theme.records)
        with self.assertRaises(ArchiveError):fresh.resolve('background.mp4')
        self.assertFalse((self.root/'theme-fresh'/'background.mp4').exists())
    def test_browser_form_keeps_same_origin_without_external_referrer(self):
        r=self.client.get('/login')
        self.assertEqual(r.headers.get('referrer-policy'),'same-origin')
        csrf=re.search(r'name="csrf" value="([^"]+)"',r.text)[1]
        self.assertEqual(self.client.post('/login',data={'password':PASSWORD,'csrf':csrf},headers={'Origin':'null'}).status_code,403)
        self.assertEqual(self.client.post('/login',data={'password':PASSWORD,'csrf':csrf},headers={'Origin':ORIGIN},follow_redirects=False).status_code,303)
    def test_login_csrf_and_invalid_password_rejected(self):
        r=self.client.get('/login');csrf=re.search(r'name="csrf" value="([^"]+)"',r.text)[1]
        self.assertEqual(self.client.post('/login',data={'password':PASSWORD,'csrf':csrf},headers={'Origin':'https://evil.invalid'}).status_code,403)
        self.assertEqual(self.client.post('/login',data={'password':'a wrong password','csrf':csrf},headers={'Origin':ORIGIN}).status_code,401)
        self.assertEqual(self.client.get('/api/catalog').status_code,401)
    def test_authenticated_video_range_and_source_restore(self):
        self.login();catalog=self.client.get('/api/catalog').json();self.assertNotIn('archive',catalog['chapters'][0]);self.assertFalse((self.reader.archive.root/'1'/'versions'/VER).exists())
        r=self.client.get('/media/1/'+VER+'/audio.mp3',headers={'Range':'bytes=2-5'});self.assertEqual(r.status_code,206);self.assertEqual(r.content,b'2345');self.assertEqual(r.headers['cache-control'],'private, no-store')
        self.assertEqual(self.client.get('/media/1/'+VER+'/source.txt').content,b'Original authorized fixture.')
        self.assertEqual(self.client.get('/media/999/'+VER+'/audio.mp3').status_code,404)
    def test_window_status_never_labels_unrendered_chapters_as_running(self):
        self.assertEqual(self.client.get('/api/window/1').status_code,401)
        self.login();r=self.client.get('/api/window/1')
        self.assertEqual(r.status_code,200)
        data=r.json();self.assertFalse(data['worker_connected'])
        self.assertEqual([x['chapter'] for x in data['chapters']],[1,2,3,4,5,6,7,8])
        self.assertEqual(data['chapters'][0]['state'],'archived_verified')
        self.assertEqual(data['chapters'][1]['state'],'missing_render')
        self.client.get('/media/1/'+VER+'/audio.mp3',headers={'Range':'bytes=0-1'})
        if self.reader.task:self.reader.task.result(timeout=5)
        data=self.client.get('/api/window/1').json()
        self.assertEqual(data['chapters'][0]['state'],'cached_verified')
        self.assertEqual(data['chapters'][2]['state'],'missing_render')
    def test_progress_durable_after_fresh_instance_and_csrf(self):
        csrf=self.login();body={'chapter':1,'version':VER,'seconds':3.5}
        self.assertEqual(self.client.post('/api/progress',json=body,headers={'Origin':ORIGIN}).status_code,403)
        self.assertEqual(self.client.post('/api/progress',json=body,headers={'Origin':'https://evil.invalid','X-CSRF-Token':csrf}).status_code,403)
        r=self.client.post('/api/progress',json=body,headers={'Origin':ORIGIN,'X-CSRF-Token':csrf});self.assertEqual(r.status_code,200)
        other,_=self.start('ephemeral2');self.login(other);self.assertEqual(other.get('/api/catalog').json()['progress']['positions']['1']['seconds'],3.5)
        self.assertEqual(other.get('/media/1/'+VER+'/audio.mp3',headers={'Range':'bytes=0-1'}).content,b'01')
    def test_offline_progress_and_tampered_session_fail_closed(self):
        csrf=self.login();self.meta.fail=True
        r=self.client.post('/api/progress',json={'chapter':1,'version':VER,'seconds':1},headers={'Origin':ORIGIN,'X-CSRF-Token':csrf});self.assertEqual(r.status_code,503)
        token=self.client.cookies.get(COOKIE);tampered=token[:-1]+('A' if token[-1]!='A' else 'B')
        stranger=TestClient(create_app(self.config,self.reader),base_url=ORIGIN)
        self.assertEqual(stranger.get('/api/catalog',headers={'Cookie':COOKIE+'='+tampered}).status_code,401)
    def test_logout_requires_csrf(self):
        csrf=self.login();self.assertEqual(self.client.post('/logout',headers={'Origin':ORIGIN}).status_code,403)
        self.assertEqual(self.client.post('/logout',headers={'Origin':ORIGIN,'X-CSRF-Token':csrf}).status_code,200)
        self.assertEqual(self.client.get('/api/catalog').status_code,401)
    def test_metadata_type_binding_and_tamper(self):
        blob=self.meta.data['catalog_id']
        with self.assertRaises(ArchiveError):decode('progress',blob,KEY)
        with self.assertRaises(ArchiveError):decode('catalog',blob[:-1]+bytes([blob[-1]^1]),KEY)

if __name__=='__main__':unittest.main()