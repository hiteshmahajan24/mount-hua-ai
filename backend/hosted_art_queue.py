"""Durable, private story-art scheduling. Audio keeps priority; no model is silently enabled.
External approved workers must use this shared ledger and explicit free-only eligibility.
"""
import hashlib, os, re, time, uuid
from hosted_story_art import ArtError, parse_final_cues, propose_scene_ranges, validate_manifest
from services.private_archive import ArchiveError
from hosted_colab_usage_hold import usage_hold,hold_in_doc,REASON

MIN_CHAPTER=296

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
    def __init__(self,ledger,store,clock=time.time):self.ledger=ledger;self.store=store;self.clock=clock
    def enqueue(self,ch,version,cue_blob):
        if ch<MIN_CHAPTER:return None
        key=_key(ch,version);row=self.store.catalog()['chapters'].get(str(ch))
        if not row or row['version']!=version or row['archive']['state']!='verified':raise ArtError('Audio edition is not durably verified')
        cues=parse_final_cues(cue_blob);digest=hashlib.sha256(cue_blob).hexdigest();scenes=propose_scene_ranges(cues,min(11,len(cues)))
        def op(doc):
            jobs=_jobs(doc);old=jobs.get(key)
            if old:
                if old['cue_hash']!=digest:raise ArtError('Immutable cue revision conflict')
                return False,dict(old)
            row={'chapter':ch,'version':version,'cue_hash':digest,'scenes':scenes,'state':'queued','phase':'waiting_approved_worker','done':0,'total':len(scenes),'updated':self.clock(),'job':uuid.uuid4().hex,'art_revision':uuid.uuid4().hex}
            jobs[key]=row;return True,dict(row)
        return self.ledger.mutate(op)
    def status(self,ch,v):
        if ch<MIN_CHAPTER:return None
        doc,_=self.ledger.read();row=_jobs(doc).get(_key(ch,v))
        if row and row['state']=='queued' and usage_hold(doc):return {**{k:row[k] for k in ('done','total','updated')},'state':'queued','phase':'waiting_colab_usage_reset'}
        return {k:row[k] for k in ('state','phase','done','total','updated')} if row else None
    def claim(self,*,free_confirmed,idle_confirmed):
        """Worker checks actual official free eligibility and empty runtime list immediately before CAS; no stale automatic takeover."""
        if free_confirmed is not True or idle_confirmed is not True:return None
        current=self.store.catalog()['chapters']
        def op(doc):
            if usage_hold(doc) or any(r.get('state') in ('queued','running') for r in doc['jobs'].values()) or active_art(doc):return False,None
            eligible=sorted((r for r in _jobs(doc).values() if r['state']=='queued' and current.get(str(r['chapter']),{}).get('version')==r['version']),key=lambda r:(r['updated'],r['chapter']))
            if not eligible:return False,None
            row=eligible[0];row.update(state='running',phase='planning_and_rendering_candidates',claim=uuid.uuid4().hex,updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def claim_free_colab(self):
        """Approved worker entry point; check current official account eligibility and runtime list."""
        from hosted_colab_client import eligible_t4,call
        if usage_hold(self.ledger.read()[0]):return None
        if not eligible_t4() or call('list_runtimes',{}).get('runtimes'):return None
        return self.claim(free_confirmed=True,idle_confirmed=True)
    def recover_after_verified_idle(self,row):
        """Explicit recovery for an interrupted worker. Must verify known runtime is gone first; never terminate one."""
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
    return ArtQueue(ledger,store) if os.environ.get('MOUNT_HUA_ART_CATALOG_ID') and os.environ.get('MOUNT_HUA_FUTURE_ART_QUEUE','1')=='1' else None
