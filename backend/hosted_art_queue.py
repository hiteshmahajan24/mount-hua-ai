"""Durable, private story-art scheduling. Audio keeps priority; no model is silently enabled.
External approved workers must use this shared ledger and explicit free-only eligibility.
"""
import hashlib, os, re, time, uuid
from hosted_story_art import ArtError, parse_final_cues, validate_manifest
from services.private_archive import ArchiveError
from hosted_colab_usage_hold import usage_hold,hold_in_doc,REASON,local_fallback_allowed,observe_free_gpu

MIN_CHAPTER=296
MAX_VISUAL_SCENES=120
def _version(v):
    if not isinstance(v,str) or not re.fullmatch('[0-9a-f]{32}',v):raise ArtError('Invalid art audio version')
    return v

def _key(ch,v):
    if type(ch) is not int or not MIN_CHAPTER<=ch<=999999:raise ArtError('Art queue is for new chapters only')
    return f'{ch}:{_version(v)}'

def _jobs(doc):
    rows=doc.setdefault('art_jobs',{})
    if not isinstance(rows,dict) or len(rows)>10000:raise ArtError('Invalid art queue')
    return rows

def active_art(doc):
    return any(r.get('state')=='running' for r in _jobs(doc).values())

class ArtQueue:
    def __init__(self,ledger,store,clock=time.time):
        self.ledger=ledger;self.store=store;self.clock=clock
    def enqueue(self,ch,version,cue_blob):
        if ch<MIN_CHAPTER:return None
        key=_key(ch,version);row=self.store.catalog()['chapters'].get(str(ch))
        if not row or row['version']!=version or row['archive']['state']!='verified':raise ArtError('Audio edition is not durably verified')
        cues=parse_final_cues(cue_blob);digest=hashlib.sha256(cue_blob).hexdigest();scenes=[]
        def op(doc):
            jobs=_jobs(doc);old=jobs.get(key)
            if old:
                if old['cue_hash']!=digest:raise ArtError('Immutable cue revision conflict')
                return False,dict(old)
            row={'chapter':ch,'version':version,'cue_hash':digest,'scenes':scenes,'cue_count':len(cues),'semantic_required':True,'state':'queued','phase':'waiting_approved_visual_inputs','done':0,'total':len(scenes),'updated':self.clock(),'job':uuid.uuid4().hex,'art_revision':uuid.uuid4().hex}
            jobs[key]=row;return True,dict(row)
        return self.ledger.mutate(op)
    def status(self,ch,v):
        if ch<MIN_CHAPTER:return None
        doc,_=self.ledger.read();row=_jobs(doc).get(_key(ch,v))
        if row and row['state']=='queued' and usage_hold(doc):return {**{k:row[k] for k in ('done','total','updated')},'state':'queued','phase':'waiting_colab_usage_reset'}
        return {k:row[k] for k in ('state','phase','done','total','updated','compute') if k in row} if row else None
    def pending(self,*,local=False):
        current=self.store.catalog()["chapters"];doc=self.ledger.read()[0]
        if active_art(doc):return []
        if local:
            if not local_fallback_allowed(doc) or any(r.get("state")=="running" for r in doc["jobs"].values()):return []
        elif usage_hold(doc) or any(r.get("state") in ("queued","running") for r in doc["jobs"].values()):return []
        return sorted((dict(r) for r in _jobs(doc).values() if r["state"]=="queued" and current.get(str(r["chapter"]),{}).get("version")==r["version"]),key=lambda r:(r["updated"],r["chapter"]))
    def bind_semantic(self,row,scenes):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version']))
            if not old or old['job']!=row['job'] or old['state']!='queued' or old['done']!=0:return False,None
            if not isinstance(scenes,list) or not 1<=len(scenes)<=min(MAX_VISUAL_SCENES,old.get('cue_count',10000)):raise ArtError('Invalid semantic scenes')
            previous=0
            for i,scene in enumerate(scenes,1):
                if set(scene)!={'id','first_cue','last_cue'} or scene['id']!=f'scene-{i:03d}' or not all(re.fullmatch(r'cue-[0-9]{4,5}',scene[k]) for k in ('first_cue','last_cue')):raise ArtError('Invalid semantic cue identity')
                a,b=(int(scene[k][4:]) for k in ('first_cue','last_cue'))
                if a!=previous+1 or b<a:raise ArtError('Uncovered semantic cue')
                previous=b
            if previous!=old.get('cue_count',previous):raise ArtError('Semantic final cue mismatch')
            if old.get('semantic_bound'):
                if old['scenes']!=scenes:raise ArtError('Semantic plan already bound')
                return False,dict(old)
            old.update(scenes=scenes,total=len(scenes),semantic_bound=True,phase='waiting_free_gpu',updated=self.clock())
            return True,dict(old)
        return self.ledger.mutate(op)
    def reserve_planner(self,row):
        # One model attempt per audio revision; do not drain provider quota on every UI poll.
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version']))
            if usage_hold(doc) or not old or old['job']!=row['job'] or old['state']!='queued' or old.get('planner_attempted'):return False,False
            old.update(planner_attempted=True,phase='planning_visual_evidence',updated=self.clock())
            return True,True
        return self.ledger.mutate(op)
    def audio_pending(self):
        return any(r.get("state") in ("queued","running") for r in self.ledger.read()[0]["jobs"].values())
    def wait_for_inputs(self,row,phase="waiting_approved_visual_inputs"):
        if phase not in ("waiting_approved_visual_inputs","waiting_approved_references","waiting_free_gpu"):raise ArtError("Invalid visual wait phase")
        def op(doc):
            old=_jobs(doc).get(_key(row["chapter"],row["version"]))
            if not old or old["job"]!=row["job"] or old["state"]!="queued" or old["phase"]==phase:return False,None
            old["phase"]=phase;return True,dict(old)
        return self.ledger.mutate(op)
    def claim(self,*,free_confirmed,idle_confirmed,job=None):
        """Worker checks actual official free eligibility and empty runtime list immediately before CAS; no stale automatic takeover."""
        if free_confirmed is not True or idle_confirmed is not True:return None
        current=self.store.catalog()['chapters']
        def op(doc):
            if usage_hold(doc) or any(r.get('state') in ('queued','running') for r in doc['jobs'].values()) or active_art(doc):return False,None
            eligible=sorted((r for r in _jobs(doc).values() if r['state']=='queued' and r.get('semantic_bound') and (job is None or r['job']==job) and current.get(str(r['chapter']),{}).get('version')==r['version']),key=lambda r:(r['updated'],r['chapter']))
            if not eligible:return False,None
            row=eligible[0];row.update(state='running',phase='planning_and_rendering_candidates',compute='colab',claim=uuid.uuid4().hex,updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def claim_free_colab(self,job=None):
        """Approved worker entry point; check current official account eligibility and runtime list."""
        from hosted_colab_client import eligible_t4,call
        if usage_hold(self.ledger.read()[0]):return None
        eligible=bool(eligible_t4());observe_free_gpu(self.ledger,eligible)
        if not eligible or call('list_runtimes',{}).get('runtimes'):return None
        return self.claim(free_confirmed=True,idle_confirmed=True,job=job)
    def claim_local(self,*,job,worker_id,owner_opt_in,resources_verified):
        if owner_opt_in is not True or resources_verified is not True or not isinstance(worker_id,str) or not re.fullmatch('[0-9a-f]{32}',worker_id):return None
        current=self.store.catalog()['chapters']
        def op(doc):
            if not local_fallback_allowed(doc) or active_art(doc) or any(r.get('state')=='running' for r in doc['jobs'].values()):return False,None
            rows=[r for r in _jobs(doc).values() if r['job']==job and r['state']=='queued' and r.get('semantic_bound') and current.get(str(r['chapter']),{}).get('version')==r['version']]
            if len(rows)!=1:return False,None
            row=rows[0];row.update(state='running',phase='local_gpu_preparing',compute='local_rtx3050',worker_id=worker_id,claim=uuid.uuid4().hex,updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def local_can_continue(self,row):
        doc,_=self.ledger.read();old=_jobs(doc).get(_key(row['chapter'],row['version']))
        return bool(old and old.get('state')=='running' and old.get('claim')==row['claim'] and old.get('worker_id')==row['worker_id'] and old.get('compute')=='local_rtx3050' and local_fallback_allowed(doc) and not any(r.get('state')=='running' for r in doc['jobs'].values()))
    def recover_after_verified_idle(self,row):
        """Explicit recovery for an interrupted worker. Must verify known runtime is gone first; never terminate one."""
        if row.get('compute')=='local_rtx3050':raise ArtError('Local GPU recovery requires local process verification')
        from hosted_colab_client import call
        if call('list_runtimes',{}).get('runtimes'):raise ArtError('Runtime still active; no recovery')
        return self.release(row,runtime_released=True,failed=True)
    def _change(self,row,fn):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version']))
            if not old or old['job']!=row['job'] or old['state']!='running' or old.get('claim')!=row.get('claim'):raise ArtError('Stale art worker claim')
            return True,fn(old)
        return self.ledger.mutate(op)
    def checkpoint(self,row,done):
        def act(old):
            if type(done) is not int or not old['done']<=done<=old['total']:raise ArtError('Invalid candidate progress')
            old.update(done=done,updated=self.clock());return dict(old)
        return self._change(row,act)
    def record_batch(self,row,receipt):
        """One independently readback-verified immutable encrypted candidate batch."""
        from services.private_archive import _id
        fields={'id','sha256','bytes','start','end','plan_hash','request_hash','measurements'}
        if not isinstance(receipt,dict) or set(receipt)!=fields:raise ArtError('Invalid candidate batch receipt')
        _id(receipt['id'])
        if any(not isinstance(receipt[k],str) or not re.fullmatch('[0-9a-f]{64}',receipt[k]) for k in ('sha256','plan_hash','request_hash')):raise ArtError('Invalid candidate digest')
        if type(receipt['bytes']) is not int or not 1<=receipt['bytes']<=64*1024*1024:raise ArtError('Invalid candidate batch size')
        def act(old):
            if type(receipt['start']) is not int or type(receipt['end']) is not int or receipt['start']!=old['done'] or not old['done']<receipt['end']<=old['total']:raise ArtError('Candidate batch coverage conflict')
            if old.get('candidate_plan_hash',receipt['plan_hash'])!=receipt['plan_hash']:raise ArtError('Approved visual plan changed')
            old['candidate_plan_hash']=receipt['plan_hash'];old.setdefault('candidate_batches',[]).append(receipt);old.update(done=receipt['end'],phase='verified_candidate_batch',updated=self.clock());return dict(old)
        return self._change(row,act)
    def release(self,row,*,runtime_released,failed=False):
        # Never relinquish the shared GPU lock merely because the lease is stale.
        if runtime_released is not True:raise ArtError('GPU cleanup unconfirmed; keep art lock')
        def act(old):
            old.update(state='failed' if failed else 'queued',phase='candidate_retry_required' if failed else 'waiting_approved_worker',updated=self.clock());old.pop('claim',None);return dict(old)
        return self._change(row,act)
    def fail_usage_time(self,row,*,reason,runtime_released):
        if reason!=REASON or runtime_released is not True:raise ArtError('Quota reason or runtime cleanup unverified')
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version']))
            if not old or old['job']!=row['job'] or old['state']!='running' or old.get('claim')!=row.get('claim'):raise ArtError('Stale art worker claim')
            hold_in_doc(doc);old.update(state='queued',phase='waiting_colab_usage_reset',updated=self.clock());old.pop('claim',None);return True,dict(old)
        return self.ledger.mutate(op)
    def finish_candidates(self,row,*,runtime_released):
        if runtime_released is not True:raise ArtError('GPU cleanup unconfirmed; keep art lock')
        def act(old):
            if old['done']!=old['total']:raise ArtError('Candidate set is incomplete')
            old.update(state='review_required',phase='awaiting_visual_QA',updated=self.clock());old.pop('claim',None);return dict(old)
        return self._change(row,act)
    def retry(self,ch,v):
        def op(doc):
            row=_jobs(doc).get(_key(ch,v))
            if not row or row['state']!='failed':return False,None
            row.update(state='queued',phase='waiting_approved_worker',updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def publish_reviewed(self,row,manifest,cue_blob,image_dir,vault,*,visual_qa):
        """Only a reviewed complete set is published. Strict technical checks alone never assert visual fidelity."""
        from hosted_art_vault import publish_approved
        if visual_qa is not True:raise ArtError('Visual QA is required')
        key=_key(row['chapter'],row['version']);old=_jobs(self.ledger.read()[0]).get(key)
        if not old or old['job']!=row['job'] or old['state'] not in ('review_required','complete'):raise ArtError('Candidates have not completed')
        if self.store.catalog()['chapters'].get(str(row['chapter']),{}).get('version')!=row['version']:raise ArtError('Audio edition changed')
        if hashlib.sha256(cue_blob).hexdigest()!=old['cue_hash'] or manifest.get('art_revision')!=old['art_revision']:raise ArtError('Art revision mismatch')
        verified=validate_manifest(manifest,row['chapter'],row['version'],cue_blob)
        if [{k:s[k] for k in ('id','first_cue','last_cue')} for s in verified['scenes']]!=old['scenes']:raise ArtError('Scene plan mismatch')
        existing=vault.get_manifest(row['chapter'],row['version'])
        if existing and existing!=manifest:raise ArtError('Existing approved art stays unchanged')
        pointer=publish_approved(vault.backend,vault.metadata,vault.key,vault.index_id,manifest,cue_blob,image_dir)
        def op(doc):
            current=_jobs(doc).get(key)
            if not current or current['job']!=row['job'] or current['state'] not in ('review_required','complete'):raise ArtError('Art job changed before receipt')
            current.update(state='complete',phase='approved_in_drive',updated=self.clock());return True,pointer
        return self.ledger.mutate(op)

def configured_queue(ledger,store):
    if not os.environ.get('MOUNT_HUA_ART_CATALOG_ID') or os.environ.get('MOUNT_HUA_FUTURE_ART_QUEUE','1')!='1':return None
    return ArtQueue(ledger,store)
