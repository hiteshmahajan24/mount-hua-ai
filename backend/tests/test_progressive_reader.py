"""Offline tests of exact authenticated range delivery and lazy published art."""
import hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from fastapi.testclient import TestClient
from services.private_archive import (PrivateArchive,DriveBackend,ArchiveError,
    ArchiveRangeUnsupported,ArchiveMissing,STREAM_CHUNK,STREAM_MAGIC,STREAM_OVERHEAD,
    validate_stream_index)
from hosted_reader import Reader,Config,create_app,hash_password,COOKIE
from hosted_catalog import DurableCatalog,encode,export_catalog,validate_catalog
from hosted_art_vault import ArtVault,encrypt_image
from test_private_archive import FakeDrive
from test_hosted_reader import Meta,ORIGIN,KEY,PASSWORD,VER
from test_hosted_story_art import approved_manifest,final_cues,image_for,ART
from test_hosted_art_vault import Store,KEY as ART_KEY

class RangeDrive(FakeDrive):
    def __init__(self):
        super().__init__();self.ranges=[];self.full_gets=0;self.unsupported=False;self.bytes_yielded=0
    def get(self,oid,path):
        self.full_gets+=1;return super().get(oid,path)
    def iter_range(self,oid,start,end,total):
        if self.unsupported:raise ArchiveRangeUnsupported('range unsupported')
        data=self.contents[oid];self.ranges.append((start,end,total))
        if len(data)!=total:raise ArchiveError('wrong object size')
        for i in range(start,end+1,32768):
            chunk=data[i:min(end+1,i+32768)];self.bytes_yielded+=len(chunk);yield chunk

class StreamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.config=Config(ORIGIN,hash_password(PASSWORD,b'0'*16),b'y'*32)
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.backend=RangeDrive();self.meta=Meta()
        original=PrivateArchive(self.root/'original',self.backend,KEY);folder=original._folder(1,VER);folder.mkdir(parents=True)
        self.audio=bytes(range(256))*(STREAM_CHUNK//256*3)+b'12345end'
        self.cues=final_cues(100)
        media={'audio.mp3':self.audio,'timestamps.json':self.cues,'captions.srt':b'fixture'}
        for name,data in media.items():(folder/name).write_bytes(data)
        manifest={'chapter':1,'private':True,'noncommercial':True,'source_text_authorized':False,'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in media.items()}}
        (folder/'manifest.json').write_text(json.dumps(manifest));(original.root/'1'/'current.json').write_text(json.dumps({'version':VER,'duration':210,'private':True,'noncommercial':True,'source_text_authorized':False}))
        with patch.dict(os.environ,{'MOUNT_HUA_STREAM_ARCHIVE_V2':'1'}):self.record=original.archive(1,VER)
        self.assertEqual(self.backend.puts,1);self.assertEqual(self.backend.contents[self.record['id']][:6],STREAM_MAGIC)
        self.catalog=export_catalog(original.root);self.assertEqual(self.catalog['chapters']['1']['archive'],self.record)
        for key,kind,doc in [('catalog_id','catalog',self.catalog),('progress_id','progress',{'schema':1,'positions':{},'current':None})]:
            self.meta.data[key]=encode(kind,doc,KEY);self.meta.revisions[key]=1
        self.archive=PrivateArchive(self.root/'cold',self.backend,KEY)
        self.reader=Reader(self.archive,DurableCatalog(self.meta,'catalog_id','progress_id',KEY))
        self.addCleanup(self.reader.pool.shutdown,wait=True)
        # Isolate playback transport from the independently scheduled window
        # prefetch so this proves the cold request never needs a full download.
        self.reader.select=Mock()
        self.client=TestClient(create_app(self.config,self.reader),base_url=ORIGIN)
        self.url=f'/media/1/{VER}/audio.mp3'
        self.backend.full_gets=0
    def login(self,client=None):
        token,_=self.config.issue('session',60);(client or self.client).cookies.set(COOKIE,token)
    def test_cold_auth_head_seek_and_exact_range_without_restore(self):
        self.assertEqual(self.client.get(self.url,headers={'Range':'bytes=1-2'}).status_code,401)
        self.login()
        self.assertEqual(self.client.head(self.url).headers['content-length'],str(len(self.audio)))
        self.assertEqual(self.backend.ranges,[])
        start,end=STREAM_CHUNK-3,STREAM_CHUNK+6
        r=self.client.get(self.url,headers={'Range':f'bytes={start}-{end}'})
        self.assertEqual((r.status_code,r.content),(206,self.audio[start:end+1]))
        self.assertEqual(r.headers['Content-Range'],f'bytes {start}-{end}/{len(self.audio)}')
        self.assertEqual(r.headers['Cache-Control'],'private, no-store')
        self.assertEqual(self.backend.full_gets,0)
        self.assertFalse(self.archive._folder(1,VER).exists())
        self.assertEqual(len(self.backend.ranges),1)
        self.assertLess(self.backend.ranges[0][1]-self.backend.ranges[0][0]+1,self.record['stream']['cipher_bytes'])
        self.reader.select.assert_called_once_with(1)
        r=self.client.get(self.url,headers={'Range':'bytes=-6'})
        self.assertEqual((r.status_code,r.content),(206,self.audio[-6:]))
        self.assertEqual(self.client.get(self.url,headers={'Range':'bytes=99999999-'}).status_code,416)
        self.assertEqual(self.client.get(self.url,headers={'Range':'bytes=-0'}).status_code,416)
        self.assertEqual(self.client.get(f'/media/1/{VER}/source.txt').status_code,404)
    def test_native_whole_stream_exact_bytes_and_legacy_full_readback(self):
        self.login();r=self.client.get(self.url)
        self.assertEqual((r.status_code,r.content),(200,self.audio));self.assertEqual(self.backend.full_gets,0)
        self.assertEqual(self.client.get(f'/media/1/{VER}/timestamps.json').content,self.cues)
        self.assertEqual(self.reader.playback_cues(1,VER,2*1024*1024),self.cues)
        # Standard full archive path (window prefetch, worker, exporter) still
        # authenticates overall cipher hash, every chunk, manifest and files.
        folder=self.archive.ensure(1,VER)
        self.assertEqual((folder/'audio.mp3').read_bytes(),self.audio)
        before=len(self.backend.ranges)
        warm=self.client.get(self.url,headers={'Range':'bytes=5-10'})
        self.assertEqual((warm.status_code,warm.content),(206,self.audio[5:11]))
        self.assertEqual(len(self.backend.ranges),before)
    def test_first_chunk_emits_before_rest_is_read(self):
        stream=self.archive.stream_range(1,VER,self.record,'audio.mp3',0,len(self.audio)-1)
        self.assertEqual(next(stream),self.audio[:STREAM_CHUNK])
        self.assertLess(self.backend.bytes_yielded,len(self.audio)//2)
        stream.close()
    def test_reserved_v2_resumes_same_id_even_if_publish_flag_disabled(self):
        other=PrivateArchive(self.root/'retry',self.backend,KEY);folder=other._folder(2,VER);folder.mkdir(parents=True)
        files={'audio.mp3':b'fixture','captions.srt':b'dummy','timestamps.json':b'[]'}
        for name,data in files.items():(folder/name).write_bytes(data)
        (folder/'manifest.json').write_text(json.dumps({'chapter':2,'private':True,'noncommercial':True,'files':{n:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for n,b in files.items()}}))
        self.backend.fail=True
        with patch.dict(os.environ,{'MOUNT_HUA_STREAM_ARCHIVE_V2':'1'}),self.assertRaises(ArchiveError):
            other.archive(2,VER)
        reserved=other._read_record(2,VER);self.backend.fail=False
        self.assertIn('stream',reserved);self.assertEqual(reserved['state'],'reserved')
        with patch.dict(os.environ,{'MOUNT_HUA_STREAM_ARCHIVE_V2':'0'}):actual=other.archive(2,VER)
        self.assertEqual(actual['id'],reserved['id']);self.assertEqual(actual['stream'],reserved['stream'])
        self.assertEqual(actual['state'],'verified')
    def test_invalid_cipher_chunk_never_released(self):
        self.login();oid=self.record['id'];blob=bytearray(self.backend.contents[oid]);blob[len(STREAM_MAGIC)+15]^=1;self.backend.contents[oid]=bytes(blob)
        self.assertEqual(self.client.get(self.url,headers={'Range':'bytes=0-9'}).status_code,503)
        self.reader.select.assert_not_called()
        self.assertFalse(self.archive._folder(1,VER).exists())
    def test_late_corrupt_chunk_cannot_be_emitted(self):
        oid=self.record['id'];blob=bytearray(self.backend.contents[oid]);blob[len(STREAM_MAGIC)+STREAM_CHUNK+STREAM_OVERHEAD+10]^=1;self.backend.contents[oid]=bytes(blob)
        iterator=self.archive.stream_range(1,VER,self.record,'audio.mp3',0,2*STREAM_CHUNK-1)
        self.assertEqual(next(iterator),self.audio[:STREAM_CHUNK])
        with self.assertRaises(ArchiveError):next(iterator)
    def test_provider_unsupported_range_uses_complete_authentication(self):
        self.login();self.backend.unsupported=True
        r=self.client.get(self.url,headers={'Range':'bytes=0-9'})
        self.assertEqual((r.status_code,r.content),(206,self.audio[:10]))
        self.assertEqual(self.backend.full_gets,1)
    def test_stream_index_malformed_fails_closed(self):
        invalid=json.loads(json.dumps(self.catalog));invalid['chapters']['1']['archive']['stream']['files']['audio.mp3']['offset']+=1
        with self.assertRaises(ArchiveError):validate_catalog(invalid)
    def test_published_art_only_requested_scene_bytes(self):
        manifest=approved_manifest(self.cues,count=100);store=Store();objects={}
        for scene in manifest['scenes']:
            sid=scene['id'];oid=store.reserve();objects[sid]=oid;store.values[oid]=encrypt_image(ART_KEY,1,VER,ART,sid,image_for(sid))
        mid=store.reserve();store.values[mid]=encode('art-chapter-v1',{'manifest':manifest,'objects':objects},ART_KEY);store.revs[mid]=1
        store.values['index_id']=encode('art-index-v1',{'schema':1,'chapters':{'1':{'version':VER,'revision':ART,'id':mid}}},ART_KEY)
        art=ArtVault(store,store,ART_KEY,'index_id',self.root/'art-cache')
        client=TestClient(create_app(self.config,self.reader,art=art),base_url=ORIGIN);self.login(client)
        index=client.get(f'/api/art/1/{VER}').json()
        self.assertEqual((index['state'],len(index['scenes']),store.gets),('ready',100,0))
        self.assertEqual(self.backend.full_gets,0)
        prior_ranges=len(self.backend.ranges)
        fifth=index['scenes'][4]
        self.assertEqual(client.get(fifth['url']).content,image_for(fifth['id']))
        self.assertEqual(store.gets,1)
        self.assertEqual(len(self.backend.ranges),prior_ranges) # immutable timing cached
        oid=objects['scene-099'];data=store.values[oid];store.values[oid]=data[:-1]+bytes([data[-1]^1])
        self.assertEqual(client.get(index['scenes'][98]['url']).status_code,404)
        self.assertEqual(client.get(fifth['url']).content,image_for(fifth['id']))
        self.assertEqual(store.gets,2)  # no eager downloads of other 98 images

class DriveRangeTransportTests(unittest.TestCase):
    def test_range_metadata_checks_and_exact_content_range(self):
        backend=DriveBackend(Mock(),'folder_id');backend.verify_folder=Mock();backend.verify_object=Mock(return_value={'capabilities':{'canDownload':True}})
        response=Mock(status_code=206,headers={'Content-Range':'bytes 10-14/100','Content-Encoding':'identity'});response.iter_content.return_value=iter([b'12',b'345']);response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        backend._request=Mock(return_value=response)
        self.assertEqual(b''.join(backend.iter_range('object_id',10,14,100)),b'12345')
        self.assertEqual(backend._request.call_args.kwargs['headers']['Range'],'bytes=10-14')
        response.status_code=200
        with self.assertRaises(ArchiveRangeUnsupported):list(backend.iter_range('object_id',10,14,100))
        response.status_code=206;response.headers['Content-Range']='bytes 10-15/100'
        with self.assertRaises(ArchiveError):list(backend.iter_range('object_id',10,14,100))
        backend.verify_object.return_value={'capabilities':{'canDownload':False}}
        with self.assertRaises(ArchiveError):list(backend.iter_range('object_id',10,14,100))

if __name__=='__main__':unittest.main()
