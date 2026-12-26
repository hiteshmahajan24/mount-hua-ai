import hashlib,json,tempfile,unittest
from pathlib import Path
from hosted_story_art import ArtError
from hosted_art_vault import ArtVault,encrypt_image,publish_approved
from hosted_catalog import encode,decode
from test_hosted_story_art import final_cues,approved_manifest,image_for,CH,VER,ART
KEY=b'k'*32
class Store:
 def __init__(self):self.values={'index_id':encode('art-index-v1',{'schema':1,'chapters':{}},KEY)};self.counter=0;self.revs={'index_id':1};self.gets=0
 def reserve(self):self.counter+=1;return f'object_{self.counter}'
 def put(self,oid,path):self.values[oid]=path.read_bytes();self.revs[oid]=1
 def get(self,oid,path):self.gets+=1;path.write_bytes(self.values[oid])
 def read(self,oid):return self.values[oid],str(self.revs[oid])
 def replace(self,oid,data,rev):
  if str(self.revs[oid])!=rev:raise RuntimeError('stale')
  self.values[oid]=data;self.revs[oid]+=1
class TestArtVault(unittest.TestCase):
 def test_private_bundle_readback_and_no_repeated_download(self):
  blob=final_cues();manifest=approved_manifest(blob,count=12);store=Store()
  with tempfile.TemporaryDirectory() as root:
   root=Path(root);asset_ids={}
   for s in manifest['scenes']:
    oid=store.reserve();asset_ids[s['id']]=oid;store.values[oid]=encrypt_image(KEY,CH,VER,ART,s['id'],image_for(s['id']))
   mid=store.reserve();store.values[mid]=encode('art-chapter-v1',{'manifest':manifest,'objects':asset_ids},KEY);store.revs[mid]=1
   store.values['index_id']=encode('art-index-v1',{'schema':1,'chapters':{str(CH):{'version':VER,'revision':ART,'id':mid}}},KEY)
   vault=ArtVault(store,store,KEY,'index_id',root)
   self.assertEqual(vault.get_manifest(CH,VER),manifest);self.assertIsNone(vault.get_manifest(CH,'c'*32))
   first=manifest['scenes'][0]['id'];self.assertEqual(vault.read_asset(CH,VER,ART,first),image_for(first));count=store.gets
   self.assertEqual(vault.read_asset(CH,VER,ART,first),image_for(first));self.assertEqual(store.gets,count)
   self.assertIsNone(vault.get_manifest(CH+1,VER))
   second=manifest['scenes'][1]['id'];oid=asset_ids[second];store.values[oid]=store.values[oid][:-1]+bytes([store.values[oid][-1]^1]);self.assertRaises(ArtError,vault.read_asset,CH,VER,ART,second)
 def test_verified_publication_is_atomic_and_repeat_is_free(self):
  from PIL import Image
  store=Store();blob=final_cues();manifest=approved_manifest(blob,count=12)
  with tempfile.TemporaryDirectory() as root:
   root=Path(root);images=root/'images';images.mkdir()
   for i,s in enumerate(manifest['scenes']):
    file=images/(s['id']+'.webp');Image.new('RGB',(64,64),(10+i*11,30,99)).save(file,format='WEBP',lossless=True);data=file.read_bytes();s['image']={'mime':'image/webp','sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),'width':64,'height':64}
   pointer=publish_approved(store,store,KEY,'index_id',manifest,blob,images);count=store.counter
   self.assertEqual(publish_approved(store,store,KEY,'index_id',manifest,blob,images),pointer);self.assertEqual(store.counter,count)
   vault=ArtVault(store,store,KEY,'index_id',root/'cache');self.assertEqual(vault.get_manifest(CH,VER),manifest)
   for s in manifest['scenes']:self.assertEqual(vault.read_asset(CH,VER,ART,s['id']),(images/(s['id']+'.webp')).read_bytes())
 def test_publisher_refuses_unapproved_and_invalid_real_image(self):
  store=Store();blob=final_cues();manifest=approved_manifest(blob,count=12)
  with tempfile.TemporaryDirectory() as root:
   root=Path(root)
   for s in manifest['scenes']:(root/(s['id']+'.webp')).write_bytes(image_for(s['id']))
   with self.assertRaises((ArtError,ValueError)):publish_approved(store,store,KEY,'index_id',manifest,blob,root)
   self.assertEqual(decode('art-index-v1',store.values['index_id'],KEY)['chapters'],{})
if __name__=='__main__':unittest.main()
