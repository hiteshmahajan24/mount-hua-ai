"""Synthetic final-cue and private art API tests. No model, GPU, account or novel."""
import hashlib,json,re,tempfile,unittest
from pathlib import Path
from contextlib import nullcontext
from fastapi import HTTPException
from fastapi.testclient import TestClient
from hosted_reader import Config,create_app,hash_password
from hosted_story_art import (parse_final_cues, propose_scene_ranges, validate_manifest,
    public_manifest, asset_bytes, ArtError)

ORIGIN='https://private-reader.onrender.com'; CH=1; VER='a'*32; ART='b'*32

def final_cues(n=23):
    return json.dumps([{'start':i*2.1,'end':i*2.1+1.75,'text':'synthetic'} for i in range(n)]).encode()

# Test-only byte fixture; manifest integrity is the contract. A real publisher must
# separately verify image decode and human visual QA before setting approved=True.
def image_for(scene_id):
    # Unique payload per synthetic scene; this never reaches a real browser.
    payload=scene_id.encode(); body=b'WEBPVP8 '+len(payload).to_bytes(4,'little')+payload
    return b'RIFF'+len(body).to_bytes(4,'little')+body

def approved_manifest(blob,count=11):
    cues=parse_final_cues(blob); ranges=propose_scene_ranges(cues,count=count)
    return {'schema':1,'chapter':CH,'audio_version':VER,'art_revision':ART,
            'final_cues_sha256':hashlib.sha256(blob).hexdigest(),'approved':True,
            'scenes':[{'id':r['id'],'first_cue':r['first_cue'],'last_cue':r['last_cue'],
                       'image':{'mime':'image/webp','sha256':hashlib.sha256(image_for(r['id'])).hexdigest(),
                                'bytes':len(image_for(r['id'])),'width':1344,'height':768}} for r in ranges]}

class Provider:
    def __init__(self,manifest):self.manifest=manifest;self.images={r['id']:image_for(r['id']) for r in manifest['scenes']}
    def get_manifest(self,chapter,version):return self.manifest
    def read_asset(self,chapter,version,revision,scene_id):return self.images.get(scene_id)

class Reader:
    def __init__(self,path):self.path=path
    def entry(self,chapter,version):
        if chapter!=CH or version!=VER:raise HTTPException(404)
        return {'version':VER}
    def lease(self,chapter,version,name):
        self.entry(chapter,version)
        if name!='timestamps.json':raise AssertionError('art may only request timing')
        return self.path,nullcontext()

class StoryArtTests(unittest.TestCase):
    def test_default_count_exact_final_cue_boundaries_and_no_gaps(self):
        blob=final_cues();cues=parse_final_cues(blob);ranges=propose_scene_ranges(cues)
        self.assertEqual(len(ranges),11)
        result=validate_manifest(approved_manifest(blob),CH,VER,blob)
        self.assertEqual(result['scenes'][0]['start'],cues[0]['start'])
        self.assertEqual(result['scenes'][-1]['end'],cues[-1]['end'])
        self.assertTrue(all(a['end']==b['start'] for a,b in zip(result['scenes'],result['scenes'][1:])))
        self.assertTrue(all(r['start'] in {c['start'] for c in cues} for r in result['scenes']))
        self.assertEqual(len(propose_scene_ranges(cues,count=10)),10)
        self.assertEqual(len(propose_scene_ranges(cues,count=12)),12)
        self.assertEqual(len(propose_scene_ranges(cues,count=15)),15)
        with self.assertRaises(ArtError):propose_scene_ranges(parse_final_cues(final_cues(5)))
    def test_validation_rejects_stale_wrong_partial_or_fabricated_cues(self):
        blob=final_cues()
        for field,value in [('audio_version','c'*32),('final_cues_sha256','f'*64),('approved',False)]:
            bad=approved_manifest(blob);bad[field]=value
            with self.assertRaises(ArtError):validate_manifest(bad,CH,VER,blob)
        bad=approved_manifest(blob);bad['scenes'][1]['first_cue']='cue-9999'
        with self.assertRaises(ArtError):validate_manifest(bad,CH,VER,blob)
        bad=approved_manifest(blob);bad['scenes'].pop()
        with self.assertRaises(ArtError):validate_manifest(bad,CH,VER,blob)
        bad=approved_manifest(blob);bad['scenes'][1]['image']=bad['scenes'][0]['image']
        with self.assertRaises(ArtError):validate_manifest(bad,CH,VER,blob)
        bad=approved_manifest(blob);bad['scenes'][0]['start']=9
        with self.assertRaises(ArtError):validate_manifest(bad,CH,VER,blob)
        with self.assertRaises(ArtError):parse_final_cues(b'[{"start":0,"end":2},{"start":1,"end":3}]')
        with self.assertRaises(ArtError):parse_final_cues(b'[{"start":true,"end":2}]')
    def test_integrity_and_api_private_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            blob=final_cues();path=Path(temp)/'timestamps.json';path.write_bytes(blob)
            conf=Config(ORIGIN,hash_password('synthetic-only-password',b'0'*16),b'x'*32)
            reader=Reader(path);art=Provider(approved_manifest(blob));
            api=TestClient(create_app(conf,reader,art=art),base_url=ORIGIN)
            manifest_path=f'/api/art/{CH}/{VER}';image_path=f'/art/{CH}/{VER}/{ART}/scene-001.webp'
            self.assertEqual(api.get(manifest_path).status_code,401)
            self.assertEqual(api.get(image_path).status_code,401)
            token,_=conf.issue('session',60);api.cookies.set('__Host-mh_session',token)
            r=api.get(manifest_path);self.assertEqual(r.status_code,200)
            public=r.json();self.assertEqual(public['state'],'ready');self.assertEqual(len(public['scenes']),11)
            self.assertEqual(public['scenes'][0]['url'],image_path)
            self.assertNotIn('sha256',r.text);self.assertEqual(r.headers['cache-control'],'private, no-store')
            r=api.get(image_path);self.assertEqual(r.content,image_for('scene-001'));self.assertEqual(r.headers['content-type'],'image/webp')
            self.assertEqual(api.get(f'/art/{CH}/{VER}/{ART}/scene-999.webp').status_code,404)
            self.assertEqual(api.get(f'/api/art/{CH}/'+('d'*32)).status_code,404)
            art.images.pop('scene-001');self.assertEqual(api.get(manifest_path).json()['state'],'not_ready')
            self.assertEqual(api.get(image_path).status_code,404)
            empty=TestClient(create_app(conf,reader),base_url=ORIGIN);empty.cookies.set('__Host-mh_session',token)
            self.assertEqual(empty.get(manifest_path).json()['scenes'],[])
            self.assertEqual(empty.get(image_path).status_code,404)
            art.images['scene-001']=image_for('scene-001')+b'corrupt';self.assertEqual(api.get(manifest_path).json()['state'],'not_ready')
            self.assertEqual(api.get(image_path).status_code,404)

if __name__=='__main__':unittest.main()
