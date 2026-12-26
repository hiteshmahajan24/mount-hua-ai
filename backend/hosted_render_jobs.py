"""Durable private render queue. One free runtime, conditional claims, no duplicate retries."""
import threading,time,tempfile,uuid,os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from services.private_archive import ArchiveError,PrivateArchive,atomic,validate
from hosted_catalog import MetadataDrive,encode,decode,validate_catalog
from hosted_sources import SourceArchive
from hosted_qwen_render import render
from hosted_colab_client import eligible_t4,call
import hosted_colab_connection as colab
class JobLedger:
    def __init__(self,transport,key,object_id):
        self.transport=transport;self.key=key;self.id=object_id;self.lock=threading.RLock()
    def read(self):
        blob,tag=self.transport.read(self.id);doc=decode('jobs',blob,self.key)
        if doc.get('schema')!=1 or not isinstance(doc.get('jobs'),dict) or len(doc['jobs'])>10000:raise ArchiveError("Invalid private render ledger")
        return doc,tag
    def mutate(self,fn):
        with self.lock:
            doc,tag=self.read();changed,result=fn(doc)
            if changed:
                self.transport.replace(self.id,encode('jobs',doc,self.key),tag)
                actual,_=self.read()
                if actual!=doc:raise ArchiveError("Render ledger revision not verified")
            return result
class RenderBroker:
    def __init__(self,archive,store,source,ledger):
        self.archive=archive;self.store=store;self.source=source;self.ledger=ledger
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='colab-render');self.lock=threading.RLock();self.task=None;self.last_window=None
    def queue(self,ch,retry=False):
        if str(ch) in self.store.catalog()['chapters']:return {'chapter':ch,'state':'archived_verified'}
        if self.source.status(ch)!='analyzed_ready':return {'chapter':ch,'state':self.source.status(ch)}
        def op(doc):
            old=doc['jobs'].get(str(ch))
            if old and (old['state'] in ('queued','running','complete') or not retry):return False,dict(old)
            row={'chapter':ch,'job':uuid.uuid4().hex,'state':'queued','phase':'queued','done':0,'total':0,'updated':time.time()}
            doc['jobs'][str(ch)]=row;return True,dict(row)
        row=self.ledger.mutate(op);self.wake();return row
    def window(self,ch):
        # Avoid slowing reader requests and avoid duplicate scheduling for byte ranges.
        with self.lock:
            if self.last_window==ch:return
            self.last_window=ch
        def select():
            try:
                for n in (ch+1,ch+2,ch-1,ch-2):
                    if 1<=n<=999999:self.queue(n)
            except Exception:pass
            self.wake()
        threading.Thread(target=select,daemon=True,name='mh-window-enqueue').start()
    def status(self,ch):
        source=self.source.status(ch)
        row=self.ledger.read()[0]['jobs'].get(str(ch),None)
        if row:
            return {k:row[k] for k in ('state','phase','done','total','updated') if k in row}
        return {'state': 'missing_render' if source=='analyzed_ready' else source}
    def wake(self):
        with self.lock:
            if self.task is None or self.task.done():self.task=self.pool.submit(self._drain)
    def _claim(self):
        def op(doc):
            if any(r.get('state')=='running' for r in doc['jobs'].values()):return False,None
            rows=sorted((r for r in doc['jobs'].values() if r.get('state')=='queued'),key=lambda x:x['updated'])
            if not rows:return False,None
            row=rows[0];row.update(state='running',phase='checking_source',updated=time.time());return True,dict(row)
        return self.ledger.mutate(op)
    def _mark(self,ch,jid,phase,done,total,state='running'):
        def op(doc):
            row=doc['jobs'].get(str(ch))
            if not row or row['job']!=jid:raise ArchiveError("Render job identity changed")
            row.update(state=state,phase=phase,done=done,total=total,updated=time.time());return True,None
        return self.ledger.mutate(op)
    def _drain(self):
        while True:
            # Never claim/allocate while another user-authorized GPU runtime is active.
            try:
                jobs=self.ledger.read()[0]['jobs'].values()
                if not any(r.get('state')=='queued' for r in jobs):return
                if any(r.get('state')=='running' for r in jobs):return
                if not eligible_t4() or call("list_runtimes",{}).get("runtimes"):return
                row=self._claim()
            except Exception:return
            if not row:return
            ch=row['chapter'];jid=row['job'];mark=lambda phase,done,total:self._mark(ch,jid,phase,done,total)
            try:
                # Recheck durable catalog to skip any intervening import.
                if str(ch) in self.store.catalog()['chapters']:
                    self._mark(ch,jid,'already_archived',0,0,'complete');continue
                plan=self.source.plan(ch)
                with tempfile.TemporaryDirectory(prefix='.mh-colab-',dir=self.archive.root) as temp:
                    folder,duration=render(ch,plan,jid,Path(temp),mark)
                    version=jid;dest=self.archive._folder(ch,version);dest.parent.mkdir(parents=True,exist_ok=True)
                    if not dest.exists():os.replace(folder,dest)
                    validate(dest,ch);atomic(self.archive.root/str(ch)/'current.json',{'version':version,'duration':duration,'private':True,'noncommercial':True,'source_text_authorized':False})
                    mark('archiving',len(plan),len(plan));rec=self.archive.archive(ch,version)
                    # Catalog updates use verified conditional Drive writes. No replacement of existing media.
                    doc,tag=self.store._read('catalog',self.store.catalog_id)
                    if str(ch) not in doc['chapters']:
                        doc['chapters'][str(ch)]={'title':f'Chapter {ch}','version':version,'duration':duration,'archive':{k:rec[k] for k in ('id','manifest_hash','cipher_hash','state')},'source_text_authorized':False}
                        self.store.transport.replace(self.store.catalog_id,encode('catalog',validate_catalog(doc),self.store.key),tag)
                        actual=self.store.catalog()
                        if actual!=doc:raise ArchiveError("Published edition was not verified")
                    self._mark(ch,jid,'verified_in_drive',len(plan),len(plan),'complete')
                    self.archive.prune()
            except Exception:
                try:self._mark(ch,jid,'render_or_archive_failed',0,0,'failed')
                except Exception:pass
                # No blind allocation retries; later explicit retry can request again.
                return
def configured_broker(archive,store):
    source_id=os.environ.get('MOUNT_HUA_SOURCE_ARCHIVE_ID');jobs_id=os.environ.get('MOUNT_HUA_RENDER_JOBS_ID')
    colab.configure(archive.key)
    if not source_id or not jobs_id or not colab.configured():return None
    return RenderBroker(archive,store,SourceArchive(archive.backend,archive.key,source_id),JobLedger(MetadataDrive(archive.backend),archive.key,jobs_id))
