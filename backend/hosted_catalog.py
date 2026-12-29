"""Encrypted durable metadata for a single-owner, disposable hosted reader."""
import hashlib,json,math,os,re,threading,time
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from services.private_archive import ArchiveError,DriveBackend,DRIVE,UPLOAD,_id,_version,atomic,load,validate_stream_index,archive_catalog_record

LIMIT=2*1024*1024
MAGIC=b'MHCAT1'

def encode(kind,data,key):
    body=json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    if len(body)>LIMIT:raise ArchiveError('Private metadata exceeds size bound')
    nonce=os.urandom(12)
    return MAGIC+nonce+AESGCM(key).encrypt(nonce,body,('mount-hua-hosted:'+kind).encode())

def decode(kind,blob,key):
    try:
        if not isinstance(blob,bytes) or not len(MAGIC)+28<len(blob)<=LIMIT+64 or not blob.startswith(MAGIC):raise ValueError()
        nonce=blob[len(MAGIC):len(MAGIC)+12]
        return json.loads(AESGCM(key).decrypt(nonce,blob[len(MAGIC)+12:],('mount-hua-hosted:'+kind).encode()))
    except (ValueError,InvalidTag,UnicodeError,TypeError):raise ArchiveError('Encrypted metadata could not be authenticated') from None

def _hash(v):return isinstance(v,str) and re.fullmatch(r'[0-9a-f]{64}',v) is not None

def validate_catalog(doc):
    if not isinstance(doc,dict) or set(doc)!={'schema','chapters'} or doc['schema']!=1 or not isinstance(doc['chapters'],dict) or len(doc['chapters'])>10000:
        raise ArchiveError('Invalid chapter catalog')
    used=set()
    for ch,row in doc['chapters'].items():
        if not isinstance(ch,str) or not re.fullmatch(r'[1-9][0-9]{0,5}',ch) or not isinstance(row,dict) or set(row)!={'title','version','duration','archive','source_text_authorized'}:raise ArchiveError('Invalid catalog entry')
        _version(row['version'])
        if not isinstance(row['title'],str) or not 1<=len(row['title'])<=200 or not isinstance(row['duration'],(int,float)) or isinstance(row['duration'],bool) or not math.isfinite(row['duration']) or not 0<row['duration']<=3600 or not isinstance(row['source_text_authorized'],bool):raise ArchiveError('Invalid chapter metadata')
        rec=row['archive']
        if not isinstance(rec,dict) or set(rec) not in ({'id','manifest_hash','cipher_hash','state'},{'id','manifest_hash','cipher_hash','state','stream'}) or rec['state']!='verified' or not all(_hash(rec[k]) for k in ('manifest_hash','cipher_hash')):raise ArchiveError('Unverified chapter archive record')
        if 'stream' in rec:validate_stream_index(rec['stream'])
        object_id=_id(rec['id'])
        if object_id in used:raise ArchiveError('Duplicate chapter archive ID')
        used.add(object_id)
    return doc

def validate_progress(doc):
    if not isinstance(doc,dict) or set(doc)!={'schema','positions','current'} or doc['schema']!=1 or not isinstance(doc['positions'],dict) or len(doc['positions'])>10000:raise ArchiveError('Invalid progress metadata')
    if doc['current'] is not None and (not isinstance(doc['current'],str) or not re.fullmatch(r'[1-9][0-9]{0,5}',doc['current'])):raise ArchiveError('Invalid current chapter')
    for ch,row in doc['positions'].items():
        if not re.fullmatch(r'[1-9][0-9]{0,5}',ch) or not isinstance(row,dict) or set(row)!={'version','seconds','updated'}:raise ArchiveError('Invalid saved chapter progress')
        _version(row['version'])
        if any(not isinstance(row[k],(int,float)) or isinstance(row[k],bool) or not math.isfinite(row[k]) or row[k]<0 for k in ('seconds','updated')):raise ArchiveError('Invalid saved progress value')
    return doc

class MetadataReadChanged(ArchiveError):
    """Read-only ETag changed before any write; safe to re-read scoped metadata."""

class MetadataPreconditionConflict(ArchiveError):
    """Formal HTTP 412: conditional write rejected, no mutation occurred."""

class MetadataDrive:
    """Read and conditionally update only preconfigured private metadata objects."""
    def __init__(self,backend):self.backend=backend
    def _revision(self,object_id):
        # v3 binary downloads omit ETags. v2 metadata returns a strong revision and
        # v2 conditional media PUT is verified to reject a stale tag with 412.
        with self.backend._request('GET','https://www.googleapis.com/drive/v2/files/'+_id(object_id),params={'fields':'etag'}) as r:
            if r.status_code!=200:raise ArchiveError('Private revision unavailable')
            tag=r.headers.get('ETag') or r.json().get('etag')
            if not isinstance(tag,str) or not tag.startswith('"') or not tag.endswith('"') or len(tag)>512:raise ArchiveError('Strong private revision unavailable')
            return tag
    def read(self,object_id):
        object_id=_id(object_id);self.backend.verify_folder();self.backend.verify_object(object_id)
        tag=self._revision(object_id)
        with self.backend._request('GET',DRIVE+'/'+object_id,params={'alt':'media'},stream=True) as r:
            if r.status_code!=200:raise ArchiveError('Durable private metadata unavailable')
            data=bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>LIMIT+64:raise ArchiveError('Durable metadata too large')
        if self._revision(object_id)!=tag:raise MetadataReadChanged('Private metadata changed during download; retry')
        return bytes(data),tag
    def replace(self,object_id,data,etag):
        if not isinstance(etag,str) or not etag.startswith('"') or not etag.endswith('"') or len(etag)>512:raise ArchiveError('Conditional metadata revision unavailable; no overwrite')
        object_id=_id(object_id);self.backend.verify_folder();self.backend.verify_object(object_id)
        with self.backend._request('PUT','https://www.googleapis.com/upload/drive/v2/files/'+object_id,params={'uploadType':'media'},data=data,headers={'Content-Type':'application/octet-stream','If-Match':etag}) as r:
            if r.status_code==412:raise MetadataPreconditionConflict('Conditional metadata revision conflict; no write applied')
            if r.status_code not in {200,201}:raise ArchiveError('Durable metadata revision was not saved')

class DurableCatalog:
    def __init__(self,transport,catalog_id,progress_id,key):
        self.transport=transport;self.catalog_id=_id(catalog_id);self.progress_id=_id(progress_id);self.key=key;self.lock=threading.RLock()
        if self.catalog_id==self.progress_id:raise ArchiveError('Catalog and progress object IDs must differ')
    def _read(self,kind,object_id):
        try:blob,etag=self.transport.read(object_id);doc=decode(kind,blob,self.key)
        except ArchiveError:raise
        except Exception:raise ArchiveError('Durable metadata unavailable') from None
        return (validate_catalog(doc) if kind=='catalog' else validate_progress(doc)),etag
    def catalog(self):
        doc,_=self._read('catalog',self.catalog_id)
        if any(row['archive']['id'] in (self.catalog_id,self.progress_id) for row in doc['chapters'].values()):raise ArchiveError('Metadata IDs cannot be chapter archive IDs')
        return doc
    def progress(self):return self._read('progress',self.progress_id)[0]
    def save(self,ch,version,seconds):
        with self.lock:
            row=self.catalog()['chapters'].get(str(ch))
            if row is None or row['version']!=version or not isinstance(seconds,(int,float)) or isinstance(seconds,bool) or not math.isfinite(seconds) or not 0<=seconds<=row['duration']+0.5:raise ArchiveError('Progress does not match authorized chapter rendition')
            doc,etag=self._read('progress',self.progress_id);doc['positions'][str(ch)]={'version':version,'seconds':min(seconds,row['duration']),'updated':time.time()};doc['current']=str(ch)
            data=encode('progress',validate_progress(doc),self.key)
            try:self.transport.replace(self.progress_id,data,etag)
            except ArchiveError:raise
            except Exception:raise ArchiveError('Durable progress update unavailable') from None
            actual,_=self._read('progress',self.progress_id)
            if actual!=doc:raise ArchiveError('Progress update could not be verified')
            return actual

def export_catalog(archive_root):
    """Offline operator export from already verified private archive index; no content upload."""
    root=Path(archive_root).resolve();chapters={}
    for ptr in root.glob('*/current.json'):
        ch=ptr.parent.name
        if not re.fullmatch(r'[1-9][0-9]{0,5}',ch):continue
        data=load(ptr);version=_version(data.get('version'));index=root/'_archive_index'/(ch+'-'+version+'.json')
        if not index.is_file():continue
        rec=load(index)
        if data.get('private') is not True or data.get('noncommercial') is not True or rec.get('state')!='verified':continue
        chapters[ch]={'title':'Chapter '+ch,'version':version,'duration':data['duration'],'archive':archive_catalog_record(rec),'source_text_authorized':data.get('source_text_authorized') is True}
    return validate_catalog({'schema':1,'chapters':chapters})

if __name__=='__main__':
    import argparse,base64
    p=argparse.ArgumentParser(description='Offline encrypt verified chapter catalog. Never contacts Drive.')
    p.add_argument('--archive-root',required=True);p.add_argument('--key-file',required=True);p.add_argument('--output',required=True);p.add_argument('--empty-progress',action='store_true')
    args=p.parse_args();key=base64.b64decode(Path(args.key_file).read_bytes().strip(),validate=True)
    doc={'schema':1,'positions':{},'current':None} if args.empty_progress else export_catalog(args.archive_root)
    # A new file only; never silently overwrite an existing backup.
    with Path(args.output).open('xb') as out:out.write(encode('progress' if args.empty_progress else 'catalog',doc,key))