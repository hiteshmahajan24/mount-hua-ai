"""Owner-only encrypted, exact speech batch checkpoints. Never trust progress counts."""
import hashlib,json,os,re,tempfile
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from bundle_verify import verify_bundle
from colab_batch_driver import QWEN_MODEL,QWEN_REV
from services.private_archive import ArchiveError,ArchiveMissing
MAX_BYTES=105*1024*1024
MAGIC=b'MHAUD1'
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def digest(x):return hashlib.sha256(x).hexdigest()
def exact_bundle(path,manifest):
    if not 0<path.stat().st_size<=MAX_BYTES:raise ArchiveError('Private audio checkpoint size invalid')
    try:
        meta,items,extra=verify_bundle(path,manifest)
        if extra or meta.get('request_sha256')!=digest(canonical(manifest)) or len(items)!=len(manifest['artifacts']):raise ValueError()
        rev={x['attribution']['model_revision'] for x in items}
        if len(rev)!=1 or any(not isinstance(v,str) or not re.fullmatch(r'[0-9a-f]{40}',v) or not v.startswith(QWEN_REV) for v in rev):raise ValueError()
        # Existing batch-relative Qwen seed and expression are immutable. No re-batching.
        if any(a['engine']!=QWEN_MODEL or item['attribution'].get('seed')!=791+i for i,(a,item) in enumerate(zip(manifest['artifacts'],items))):raise ValueError()
        return next(iter(rev))
    except Exception as exc:
        if isinstance(exc,ArchiveError):raise
        raise ArchiveError('Private audio checkpoint verification failed') from None

class AudioCheckpointPaused(Exception):pass

class AudioCheckpoints:
    def __init__(self,ledger,backend,ch,jid,plan,*,claim=None,stop_event=None):
        self.ledger=ledger;self.backend=backend;self.ch=ch;self.jid=jid;self.plan_hash=digest(canonical(plan));self.key=ledger.key
        self.context=None;self.claim=claim;self.stop_event=stop_event
    def _row(self,doc):
        row=doc['jobs'].get(str(self.ch))
        if not row or row.get('job')!=self.jid or row.get('state')!='running' or self.claim is not None and row.get('claim_id')!=self.claim:raise ArchiveError('Private audio checkpoint job changed')
        return row
    def guard(self):
        self._row(self.ledger.read()[0])
        if self.stop_event is not None and self.stop_event.is_set():raise AudioCheckpointPaused()
    def init(self,manifest,parts):
        context={'schema':1,'plan_sha256':self.plan_hash,'manifest_sha256':digest(canonical(manifest)),'parts':[digest(canonical(p)) for p in parts]}
        def op(doc):
            row=self._row(doc);saved=row.get('audio_checkpoints')
            if saved is not None:
                if saved.get('context')!=context or not isinstance(saved.get('receipts'),dict):raise ArchiveError('Private audio checkpoint source changed; preserve prior edition')
                return False,None
            row['audio_checkpoints']={'context':context,'receipts':{}}
            return True,None
        self.ledger.mutate(op);self.context=context
    def _checked(self,doc):
        saved=self._row(doc).get('audio_checkpoints')
        if not saved or saved.get('context')!=self.context:raise ArchiveError('Private audio checkpoint context changed')
        return saved
    def _part(self,index,manifest):
        h=digest(canonical(manifest))
        if self.context is None or not 0<=index<len(self.context['parts']) or self.context['parts'][index]!=h:raise ArchiveError('Private audio checkpoint batch identity changed')
        return {'index':index,'request_sha256':h,'slots':[a['slot'] for a in manifest['artifacts']]}
    def _aad(self,part):
        return canonical({'kind':'mount-hua-audio-checkpoint-v1','chapter':self.ch,'job':self.jid,'context':self.context,'part':part})
    def _record(self,index,part):
        saved=self._checked(self.ledger.read()[0]);r=saved['receipts'].get(str(index))
        if r is not None and (any(r.get(k)!=v for k,v in part.items()) or r.get('state') not in ('reserved','verified')):raise ArchiveError('Private audio checkpoint receipt invalid')
        return r
    def _read(self,receipt,part,manifest,path):
        with tempfile.TemporaryDirectory(prefix='mh-audio-checkpoint-') as t:
            enc=Path(t)/'checkpoint.enc';self.backend.get(receipt['id'],enc)
            if enc.stat().st_size>MAX_BYTES+len(MAGIC)+28:raise ArchiveError('Private audio checkpoint exceeds bound')
            blob=enc.read_bytes()
        if not blob.startswith(MAGIC):raise ArchiveError('Private audio checkpoint invalid')
        try:data=AESGCM(self.key).decrypt(blob[len(MAGIC):len(MAGIC)+12],blob[len(MAGIC)+12:],self._aad(part))
        except (InvalidTag,ValueError):raise ArchiveError('Private audio checkpoint authentication failed') from None
        if not 0<len(data)<=MAX_BYTES or receipt.get('state')=='verified' and receipt.get('sha256')!=digest(data):raise ArchiveError('Private audio checkpoint checksum mismatch')
        path.write_bytes(data)
        try:
            revision=exact_bundle(path,manifest)
            if receipt.get('model_revision',revision)!=revision:raise ArchiveError('Private audio checkpoint model revision mismatch')
            return digest(data),revision
        except Exception:
            path.unlink(missing_ok=True);raise
    def _finish(self,index,part,receipt,sha,rev):
        new={**receipt,'state':'verified','sha256':sha,'model_revision':rev}
        def op(doc):
            saved=self._checked(doc);old=saved['receipts'].get(str(index))
            if old==new:return False,None
            if old!=receipt:raise ArchiveError('Private audio checkpoint receipt changed')
            if any(v.get('state')=='verified' and v.get('model_revision')!=rev for v in saved['receipts'].values()):raise ArchiveError('Private audio checkpoint mixed model revisions')
            saved['receipts'][str(index)]=new;return True,None
        self.ledger.mutate(op)
    def restore(self,index,manifest,path):
        part=self._part(index,manifest);r=self._record(index,part)
        if r is None:return False
        try:sha,rev=self._read(r,part,manifest,path)
        except ArchiveMissing:
            if r['state']=='verified':raise ArchiveError('Private audio checkpoint missing after verification') from None
            return False
        self._finish(index,part,r,sha,rev);return True
    def save(self,index,manifest,path):
        part=self._part(index,manifest);rev=exact_bundle(path,manifest);data=path.read_bytes();sha=digest(data)
        r=self._record(index,part)
        if r is None:
            reservation={**part,'id':self.backend.reserve(),'state':'reserved'}
            def op(doc):
                saved=self._checked(doc);old=saved['receipts'].get(str(index))
                if old is not None:raise ArchiveError('Private audio checkpoint reservation changed')
                saved['receipts'][str(index)]=reservation;return True,None
            self.ledger.mutate(op);r=reservation
        with tempfile.TemporaryDirectory(prefix='mh-audio-checkpoint-') as t:
            t=Path(t);out=t/'checkpoint.enc';nonce=os.urandom(12)
            out.write_bytes(MAGIC+nonce+AESGCM(self.key).encrypt(nonce,data,self._aad(part)))
            if r['state']!='verified':self.backend.put(r['id'],out)
            actual,actual_rev=self._read(r,part,manifest,t/'verified.zip')
            if (actual,actual_rev)!=(sha,rev):raise ArchiveError('Private audio checkpoint durable bytes changed')
        self._finish(index,part,r,sha,rev)
