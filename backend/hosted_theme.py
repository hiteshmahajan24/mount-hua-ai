"""Private, owner-supplied background assets; never committed as media."""
import hashlib,os,tempfile,threading,re
from pathlib import Path
from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
from services.private_archive import ArchiveError,_id,sha
MAGIC=b'MHTHM1';MAX=128*1024*1024
NAMES={'background.mp4':'video/mp4','background.m4a':'audio/mp4'}
def aad(name):
    if name not in NAMES:raise ArchiveError('Invalid theme asset')
    return ('mount-hua-theme-v1:'+name).encode()
def encrypt_asset(source,out,key,name):
    if not 0<source.stat().st_size<=MAX:raise ArchiveError('Theme asset size invalid')
    nonce=os.urandom(12);ctx=Cipher(algorithms.AES(key),modes.GCM(nonce)).encryptor();ctx.authenticate_additional_data(aad(name))
    with source.open('rb') as f,out.open('xb') as g:
        g.write(MAGIC+nonce)
        for chunk in iter(lambda:f.read(1024*1024),b''):g.write(ctx.update(chunk))
        g.write(ctx.finalize());g.write(ctx.tag)
def decrypt_asset(source,out,key,name):
    try:
        size=source.stat().st_size
        if not 34<size<=MAX+34:raise ValueError()
        with source.open('rb') as f:
            header=f.read(18)
            if not header.startswith(MAGIC):raise ValueError()
            f.seek(-16,2);tag=f.read(16);f.seek(18)
            ctx=Cipher(algorithms.AES(key),modes.GCM(header[6:],tag)).decryptor();ctx.authenticate_additional_data(aad(name));remaining=size-34
            with out.open('xb') as g:
                while remaining:
                    chunk=f.read(min(remaining,1024*1024))
                    if not chunk:raise ValueError()
                    remaining-=len(chunk);g.write(ctx.update(chunk))
                g.write(ctx.finalize())
    except Exception:raise ArchiveError('Theme asset verification failed') from None
class PrivateTheme:
    def __init__(self,root,backend,key,records):
        self.root=Path(root);self.backend=backend;self.key=key;self.records=records;self.lock=threading.Lock()
        if not isinstance(records,dict) or not records or set(records)-set(NAMES):raise ArchiveError('Invalid theme configuration')
        for row in records.values():
            _id(row['id'])
            if not re.fullmatch('[0-9a-f]{64}',row['sha256']):raise ArchiveError('Invalid theme hash')
        self.root.mkdir(parents=True,exist_ok=True)
        if os.name!='nt':os.chmod(self.root,0o700)
    def resolve(self,name):
        if name not in self.records:raise ArchiveError('Theme asset unavailable')
        row=self.records[name];dest=self.root/name
        with self.lock:
            if dest.is_file():return dest
            with tempfile.TemporaryDirectory(prefix='.theme-',dir=self.root) as temp:
                enc=Path(temp)/'object.enc';plain=Path(temp)/'verified';self.backend.get(row['id'],enc);decrypt_asset(enc,plain,self.key,name)
                if sha(plain)!=row['sha256']:raise ArchiveError('Theme asset hash mismatch')
                os.replace(plain,dest)
        return dest
