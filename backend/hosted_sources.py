"""Owner-provided source archive, never public or scraped by hosted reader."""
import json,zlib,os,tempfile,threading
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from services.private_archive import ArchiveError,_id
MAGIC=b'MHSRC1'; AAD=b'mount-hua-private-source-v1'; LIMIT=64*1024*1024
def encode_sources(doc,key):
    if not isinstance(doc,dict) or doc.get('schema')!=1 or not isinstance(doc.get('raw'),dict) or not isinstance(doc.get('plans'),dict):raise ArchiveError('Invalid owner source package')
    raw=json.dumps(doc,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>LIMIT:raise ArchiveError('Source package exceeds bound')
    nonce=os.urandom(12);return MAGIC+nonce+AESGCM(key).encrypt(nonce,zlib.compress(raw,6),AAD)
def decode_sources(blob,key):
    try:
        if len(blob)>LIMIT or not blob.startswith(MAGIC):raise ValueError()
        raw=AESGCM(key).decrypt(blob[6:18],blob[18:],AAD)
        decoder=zlib.decompressobj();out=decoder.decompress(raw,LIMIT+1)
        if len(out)>LIMIT or decoder.unconsumed_tail or not decoder.eof:raise ValueError()
        doc=json.loads(out)
        if doc['schema']!=1 or not isinstance(doc['raw'],dict) or not isinstance(doc['plans'],dict):raise ValueError()
        return doc
    except Exception:raise ArchiveError('Encrypted source archive could not be verified') from None
class SourceArchive:
    def __init__(self,backend,key,object_id):
        self.backend=backend;self.key=key;self.id=_id(object_id);self.lock=threading.Lock();self.cached=None
    def get(self):
        with self.lock:
            if self.cached is None:
                with tempfile.TemporaryDirectory(prefix='mh-source-') as t:
                    p=Path(t)/'sources.enc';self.backend.get(self.id,p);self.cached=decode_sources(p.read_bytes(),self.key)
            return self.cached
    def plan(self,ch):
        plan=self.get()['plans'].get(str(ch))
        if not isinstance(plan,list) or not plan:raise ArchiveError('No analyzed source available')
        return plan
    def status(self,ch):
        doc=self.get()
        return 'analyzed_ready' if str(ch) in doc['plans'] else 'source_unanalyzed' if str(ch) in doc['raw'] else 'source_missing'
