"""Owner-provided source archive, never public or scraped by hosted reader."""
import json,zlib,os,tempfile,threading
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from services.private_archive import ArchiveError,_id
from hosted_speaker_attribution import resolve_plan
from hosted_speaker_review import apply_artifact
from hosted_local_speaker_review import apply_local_receipt
from hosted_cast_review import apply_cast_receipt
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
    def __init__(self,backend,key,object_id,mode="enforce",min_chapter=1):
        if mode not in ("enforce","shadow"):raise ArchiveError("Invalid attribution gate mode")
        self.mode=mode;self.min_chapter=max(1,int(min_chapter));self.backend=backend;self.key=key;self.id=_id(object_id);self.lock=threading.Lock();self.cached=None
    def get(self):
        with self.lock:
            if self.cached is None:
                with tempfile.TemporaryDirectory(prefix='mh-source-') as t:
                    p=Path(t)/'sources.enc';self.backend.get(self.id,p);self.cached=decode_sources(p.read_bytes(),self.key)
            return self.cached
    def plan(self,ch):
        doc=self.get()
        plan=doc['plans'].get(str(ch))
        if not isinstance(plan,list) or not plan:raise ArchiveError('No analyzed source available')
        raw=doc['raw'].get(str(ch))
        text=raw.get('text') if isinstance(raw,dict) else raw
        resolved=resolve_plan(text,plan)
        reviews=doc.get('speaker_reviews',{})
        if not isinstance(reviews,dict):raise ArchiveError('Invalid speaker review index')
        review=reviews.get(str(ch))
        local_reviews=doc.get('local_speaker_reviews',{})
        cast_reviews=doc.get('cast_reviews',{})
        if not isinstance(local_reviews,dict) or not isinstance(cast_reviews,dict):raise ArchiveError('Invalid contextual review index')
        local=local_reviews.get(str(ch))
        if local is not None and review is not None:raise ArchiveError('Conflicting independent and local speaker reviews')
        if review is not None:resolved=apply_artifact(text,plan,resolved,review)
        if local is not None:resolved=apply_local_receipt(text,plan,resolved,local)
        cast=cast_reviews.get(str(ch))
        return apply_cast_receipt(text,resolved,cast) if cast is not None else resolved
    def has_review(self,ch):
        doc=self.get()
        return any(str(ch) in doc.get(name,{}) for name in ('speaker_reviews','local_speaker_reviews','cast_reviews'))
    def render_plan(self,ch):
        if ch<self.min_chapter:
            prior=self.get()['plans'].get(str(ch))
            if not isinstance(prior,list) or not prior:raise ArchiveError('No legacy analyzed source available')
            return prior
        try:plan=self.plan(ch)
        except ArchiveError:
            if self.mode=='shadow' and not self.has_review(ch):return self.get()['plans'][str(ch)]
            raise
        if any(c['attribution']['confidence']=='unresolved' for c in plan):
            if self.mode=='shadow' and not self.has_review(ch):return self.get()['plans'][str(ch)]
            raise ArchiveError('Speaker attribution needs review before GPU rendering')
        return plan
    def review_summary(self,ch):
        if ch<self.min_chapter:return {'unresolved':None,'total':None,'legacy_fallback':False,'review_status':'outside_requested_scope'}
        try:
            plan=self.plan(ch)
            unresolved=sum(c['attribution']['confidence']=='unresolved' for c in plan)
            return {'unresolved':unresolved,'total':len(plan),'legacy_fallback':bool(unresolved and self.mode=='shadow' and not self.has_review(ch))}
        except ArchiveError:
            return {'unresolved':None,'total':None,'legacy_fallback':bool(self.mode=='shadow' and not self.has_review(ch))}
    def status(self,ch):
        doc=self.get()
        if ch<self.min_chapter:return 'analyzed_ready' if str(ch) in doc['plans'] else 'source_unanalyzed' if str(ch) in doc['raw'] else 'source_missing'
        if str(ch) not in doc['raw']:return 'source_missing'
        if str(ch) not in doc['plans']:return 'source_unanalyzed'
        try:plan=self.plan(ch)
        except ArchiveError:return 'analyzed_ready' if self.mode=='shadow' and not self.has_review(ch) else 'source_attribution_invalid'
        unresolved=any(c['attribution']['confidence']=='unresolved' for c in plan)
        return 'source_attribution_review' if unresolved and not (self.mode=='shadow' and not self.has_review(ch)) else 'analyzed_ready'
