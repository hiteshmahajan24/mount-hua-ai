"""Owner-only encrypted art store. No artwork is provisioned by this module.
Each chapter has an immutable encrypted manifest and independent scene objects;
only a complete, verified, approved set gets a conditional catalog pointer.
"""
import hashlib,json,os,re,tempfile,threading,time
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from hosted_catalog import encode,decode
from hosted_story_art import ArtError,MAX_IMAGE_BYTES,validate_manifest
from services.private_archive import chapter_window, _id,ArchiveError
MAGIC=b'MHART1'

def identity(ch,version,revision,scene):
    if type(ch) is not int or not 1<=ch<=999999 or not all(isinstance(v,str) and re.fullmatch('[0-9a-f]{32}',v) for v in (version,revision)) or not isinstance(scene,str) or not re.fullmatch(r'scene-[0-9]{3,5}',scene):raise ArtError('Invalid private art asset identity')
    return f'mount-hua-art-image-v1:{ch}:{version}:{revision}:{scene}'.encode()

def encrypt_image(key,ch,version,revision,scene,data):
    if not isinstance(data,bytes) or not 12<=len(data)<=MAX_IMAGE_BYTES:raise ArtError('Private image exceeds bound')
    nonce=os.urandom(12);return MAGIC+nonce+AESGCM(key).encrypt(nonce,data,identity(ch,version,revision,scene))

def decrypt_image(key,ch,version,revision,scene,blob):
    try:
        if not isinstance(blob,bytes) or not 34<len(blob)<=MAX_IMAGE_BYTES+34 or not blob.startswith(MAGIC):raise ValueError()
        return AESGCM(key).decrypt(blob[6:18],blob[18:],identity(ch,version,revision,scene))
    except Exception:raise ArtError('Encrypted artwork failed authentication') from None

def digest(data):return hashlib.sha256(data).hexdigest()
def _index(doc):
    if not isinstance(doc,dict) or set(doc)!={'schema','chapters'} or doc['schema']!=1 or not isinstance(doc['chapters'],dict) or len(doc['chapters'])>10000:raise ArtError('Invalid art index')
    ids=set()
    for ch,row in doc['chapters'].items():
        if not isinstance(ch,str) or not re.fullmatch('[1-9][0-9]{0,5}',ch) or not isinstance(row,dict) or set(row)!={'version','revision','id'}:raise ArtError('Invalid art index entry')
        identity(int(ch),row['version'],row['revision'],'scene-001');oid=_id(row['id'])
        if oid in ids:raise ArtError('Duplicate art manifest reference')
        ids.add(oid)
    return doc

def _record(doc,ch,version,revision):
    if not isinstance(doc,dict) or set(doc)!={'manifest','objects'} or not isinstance(doc['manifest'],dict) or not isinstance(doc['objects'],dict):raise ArtError('Invalid art manifest record')
    m=doc['manifest']
    if m.get('chapter')!=ch or m.get('audio_version')!=version or m.get('art_revision')!=revision or m.get('approved') is not True or not isinstance(m.get('scenes'),list) or not m['scenes']:raise ArtError('Artwork revision not approved')
    ids=[];names=set()
    for s in m['scenes']:
        if not isinstance(s,dict) or not isinstance(s.get('image'),dict):raise ArtError('Invalid approved scene')
        name=s.get('id');identity(ch,version,revision,name);names.add(name)
        if name not in doc['objects']:raise ArtError('Missing art object')
        ids.append(_id(doc['objects'][name]))
    if len(names)!=len(ids) or len(set(ids))!=len(ids) or names!=set(doc['objects']):raise ArtError('Duplicate or unexpected art object')
    return doc

class ArtVault:
    def __init__(self,backend,metadata,key,index_id,root,*,focus=None):
        self.backend=backend;self.metadata=metadata;self.key=key;self.index_id=_id(index_id);self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        if os.name!='nt':os.chmod(self.root,0o700)
        self.lock=threading.RLock();self.index=None;self.index_at=0;self.records={};self.focus=focus
    def _entry(self,ch,version):
        with self.lock:
            if self.index is None or time.monotonic()-self.index_at>15:
                blob,_=self.metadata.read(self.index_id);self.index=_index(decode('art-index-v1',blob,self.key));self.index_at=time.monotonic()
            entry=self.index['chapters'].get(str(ch))
            if not entry or entry['version']!=version:return None
            k=(ch,version,entry['revision'],entry['id'])
            if k not in self.records:
                blob,_=self.metadata.read(entry['id']);self.records[k]=_record(decode('art-chapter-v1',blob,self.key),ch,version,entry['revision'])
            record=self.records[k]
            self.prune_focus(ch if self.focus is None else self.focus())
            return record
    def prune_focus(self,center):
        with self.lock:
            keep=set(chapter_window(center)) if center is not None else set()
            self.records={key:value for key,value in self.records.items() if key[0] in keep}
            for d in self.root.iterdir():
                if not d.name.isdecimal() or d.is_symlink() or int(d.name) in keep:continue
                # Only disposable verified artwork cache paths; never touch Drive.
                for path in d.glob('*/*/*.webp'):
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(self.root):path.unlink()
    def get_manifest(self,ch,version):
        row=self._entry(ch,version);return row['manifest'] if row else None
    def get_published_manifest_for_playback(self,ch,version):
        """The authenticated index is written only after complete visual QA and
        encrypted readback of every image. Recheck each requested scene on
        delivery; do not restore the entire artwork set for every seek."""
        return self.get_manifest(ch,version)
    def read_asset(self,ch,version,revision,scene):
        identity(ch,version,revision,scene)
        with self.lock:
            row=self._entry(ch,version)
            if not row or row['manifest']['art_revision']!=revision:raise ArtError('Missing approved art revision')
            rec=next((s['image'] for s in row['manifest']['scenes'] if s['id']==scene),None)
            if not rec:raise ArtError('Missing approved scene')
            folder=self.root/str(ch)/version/revision;target=folder/(scene+'.webp')
            if target.is_file() and not target.is_symlink():
                data=target.read_bytes()
                if len(data)==rec['bytes'] and digest(data)==rec['sha256']:return data
            with tempfile.TemporaryDirectory(prefix='.art-read-',dir=self.root) as temporary:
                encrypted=Path(temporary)/'image.enc';self.backend.get(row['objects'][scene],encrypted)
                data=decrypt_image(self.key,ch,version,revision,scene,encrypted.read_bytes())
                if len(data)!=rec['bytes'] or digest(data)!=rec['sha256']:raise ArtError('Artwork digest mismatch')
                center=ch if self.focus is None else self.focus()
                if center is not None and ch in chapter_window(center):
                    folder.mkdir(parents=True,exist_ok=True)
                    pending=Path(temporary)/'image.webp';pending.write_bytes(data);os.replace(pending,target)
            return data

def publish_approved(backend,metadata,key,index_id,manifest,cue_blob,image_dir):
    """Local publisher only. Caller must visually QA each selected original image
    first. Decode all images, enforce complete cue coverage, encrypted readback
    every object, then CAS catalog. Never expose partial sets to hosted reader.
    """
    from PIL import Image
    ch,version,revision=manifest['chapter'],manifest['audio_version'],manifest['art_revision'];verified=validate_manifest(manifest,ch,version,cue_blob)
    image_dir=Path(image_dir).resolve();files={}
    for s in verified['scenes']:
        p=(image_dir/(s['id']+'.webp')).resolve();rec=s['image']
        if not p.is_relative_to(image_dir) or not p.is_file() or p.is_symlink() or p.stat().st_size!=rec['bytes'] or p.stat().st_size>MAX_IMAGE_BYTES:raise ArtError('Approved image file unavailable')
        data=p.read_bytes()
        if digest(data)!=rec['sha256']:raise ArtError('Approved image hash mismatch')
        try:
            with Image.open(p) as image:
                if image.format!='WEBP' or image.size!=(rec['width'],rec['height']):raise ValueError()
                image.load()
        except Exception:raise ArtError('Approved image decode failed') from None
        files[s['id']]=data
    blob,tag=metadata.read(index_id);doc=_index(decode('art-index-v1',blob,key));old=doc['chapters'].get(str(ch))
    if old and old['version']==version and old['revision']==revision:
        existing,_=metadata.read(old['id']);record=_record(decode('art-chapter-v1',existing,key),ch,version,revision)
        if record['manifest']!=manifest:raise ArtError('Revision identity conflict; no overwrite')
        return old
    with tempfile.TemporaryDirectory(prefix='mh-art-publish-') as t:
        t=Path(t);objects={}
        for scene,data in files.items():
            oid=backend.reserve();cipher=t/(scene+'.enc');cipher.write_bytes(encrypt_image(key,ch,version,revision,scene,data));backend.put(oid,cipher);back=t/(scene+'.back');backend.get(oid,back)
            if decrypt_image(key,ch,version,revision,scene,back.read_bytes())!=data:raise ArtError('Private artwork readback failed')
            objects[scene]=oid
        record={'manifest':manifest,'objects':objects};mid=backend.reserve();mp=t/'manifest.enc';mp.write_bytes(encode('art-chapter-v1',record,key));backend.put(mid,mp);back=t/'manifest.back';backend.get(mid,back)
        if decode('art-chapter-v1',back.read_bytes(),key)!=record:raise ArtError('Art manifest readback failed')
        pointer={'id':mid,'version':version,'revision':revision};doc['chapters'][str(ch)]=pointer;metadata.replace(index_id,encode('art-index-v1',_index(doc),key),tag)
        after,_=metadata.read(index_id)
        if decode('art-index-v1',after,key)!=doc:raise ArtError('Art catalog revision not verified')
        return pointer
