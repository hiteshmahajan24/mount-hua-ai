"""Durable, private story-art scheduling. Audio keeps priority; no model is silently enabled.
External approved workers must use this shared ledger and explicit free-only eligibility.
"""
import hashlib, os, re, time, uuid
from hosted_story_art import ArtError, parse_final_cues, propose_scene_ranges, validate_manifest
from hosted_semantic_art import semantic_scenes
from services.private_archive import ArchiveError

MIN_AUTO_CHAPTER=294
MIN_CHAPTER=MIN_AUTO_CHAPTER  # Backwards-compatible alias

def _version(v):
    if not isinstance(v,str) or not re.fullmatch('[0-9a-f]{32}',v):raise ArtError('Invalid art audio version')
    return v

def _key(ch,v,*,explicit=False):
    min_ch=1 if explicit else MIN_AUTO_CHAPTER
    if type(ch) is not int or not min_ch<=ch<=999999:raise ArtError('Art queue is for eligible chapters only')
    return f'{ch}:{_version(v)}'

def _jobs(doc):
    rows=doc.setdefault('art_jobs',{})
    if not isinstance(rows,dict) or len(rows)>10000:raise ArtError('Invalid art queue')
    return rows

def active_art(doc):
    return any(r.get('state')=='running' for r in _jobs(doc).values())

def has_ready_earlier_art(doc, before_chapter):
    """True when an earlier chapter already has verified audio and a runnable queued art job.
    Prevents jumping ahead to chapter N+1 audio before chapter N's images finish.
    Only runnable jobs (with a planned scene list and total > 0) block later audio so
    an unplanned `pending_semantic` slot can never deadlock the queue.
    """
    return any(
        r.get('state')=='queued'
        and r.get('scene_mode')!='pending_semantic'
        and int(r.get('total',0))>0
        and int(r.get('chapter',999999))<int(before_chapter)
        for r in _jobs(doc).values()
    )

class ArtQueue:
    def __init__(self,ledger,store,clock=time.time):self.ledger=ledger;self.store=store;self.clock=clock
    def enqueue(self,ch,version,cue_blob,*,explicit=False,semantic_beats=None):
        """Queue missing story art for a verified audio edition.
        Chapters < MIN_AUTO_CHAPTER are only queued when explicit=True (user opened/played that chapter).
        Scene count is derived from semantic scene changes when semantic_beats are provided; otherwise
        it waits in pending_semantic mode instead of forcing a fixed image cadence.
        """
        if not explicit and ch<MIN_AUTO_CHAPTER:return None
        key=_key(ch,version,explicit=explicit);row=self.store.catalog()['chapters'].get(str(ch))
        if not row or row['version']!=version or row['archive']['state']!='verified':raise ArtError('Audio edition is not durably verified')
        cues=parse_final_cues(cue_blob);digest=hashlib.sha256(cue_blob).hexdigest()
        if semantic_beats is not None:
            raw_scenes=semantic_scenes([c['id'] for c in cues],semantic_beats)
            scenes=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in raw_scenes]
            scene_mode='semantic'
            phase='waiting_approved_worker'
        else:
            scenes=[]
            scene_mode='pending_semantic'
            phase='awaiting_semantic_scene_plan'
        def op(doc):
            jobs=_jobs(doc);old=jobs.get(key)
            if old:
                if old['cue_hash']!=digest:raise ArtError('Immutable cue revision conflict')
                return False,dict(old)
            entry={'chapter':ch,'version':version,'cue_hash':digest,'scenes':scenes,'scene_mode':scene_mode,'state':'queued','phase':phase,'done':0,'total':len(scenes),'updated':self.clock(),'job':uuid.uuid4().hex,'art_revision':uuid.uuid4().hex}
            if explicit and ch<MIN_AUTO_CHAPTER:entry['explicit_open']=True
            jobs[key]=entry;return True,dict(entry)
        return self.ledger.mutate(op)
    def set_semantic_plan(self,ch,version,cue_blob,semantic_beats,*,explicit=True):
        """Attach a verified semantic scene plan (variable count based on scene changes) before rendering."""
        key=_key(ch,version,explicit=explicit)
        cues=parse_final_cues(cue_blob);digest=hashlib.sha256(cue_blob).hexdigest()
        raw_scenes=semantic_scenes([c['id'] for c in cues],semantic_beats)
        scenes=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in raw_scenes]
        def op(doc):
            old=_jobs(doc).get(key)
            if not old or old['cue_hash']!=digest:raise ArtError('Art job or cue revision mismatch')
            if old['state'] in ('complete','review_required'):return False,dict(old)
            old.update(scenes=scenes,scene_mode='semantic',total=len(scenes),phase='waiting_approved_worker',updated=self.clock())
            return True,dict(old)
        return self.ledger.mutate(op)
    def status(self,ch,v,*,explicit=False):
        if not explicit and ch<MIN_AUTO_CHAPTER:return None
        row=_jobs(self.ledger.read()[0]).get(_key(ch,v,explicit=explicit))
        return {k:row[k] for k in ('state','phase','done','total','updated','scene_mode') if k in row} if row else None
    def claim(self,*,free_confirmed,idle_confirmed):
        """Worker checks actual official free eligibility and empty runtime list immediately before CAS; no stale automatic takeover."""
        if free_confirmed is not True or idle_confirmed is not True:return None
        current=self.store.catalog()['chapters']
        def op(doc):
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False,None
            queued_audio=[int(r['chapter']) for r in doc['jobs'].values() if r.get('state')=='queued']
            earliest_audio=min(queued_audio) if queued_audio else None
            eligible=sorted(
                (
                    r for r in _jobs(doc).values()
                    if r['state']=='queued'
                    and r.get('scene_mode')!='pending_semantic'
                    and int(r.get('total',0))>0
                    and current.get(str(r['chapter']),{}).get('version')==r['version']
                    and (earliest_audio is None or int(r['chapter'])<earliest_audio)
                ),
                key=lambda r:(r['chapter'],r['updated']),
            )
            if not eligible:return False,None
            row=eligible[0];row.update(state='running',phase='planning_and_rendering_candidates',claim=uuid.uuid4().hex,updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def claim_free_colab(self):
        """Approved worker entry point; check current official account eligibility and runtime list."""
        from hosted_colab_client import eligible_t4,call
        if not eligible_t4() or call('list_runtimes',{}).get('runtimes'):return None
        return self.claim(free_confirmed=True,idle_confirmed=True)
    def recover_after_verified_idle(self,row):
        """Explicit recovery for an interrupted worker. Must verify known runtime is gone first; never terminate one."""
        from hosted_colab_client import call
        if call('list_runtimes',{}).get('runtimes'):raise ArtError('Runtime still active; no recovery')
        return self.release(row,runtime_released=True,failed=True)
    def _change(self,row,fn):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True))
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
    def finish_candidates(self,row,*,runtime_released):
        if runtime_released is not True:raise ArtError('GPU cleanup unconfirmed; keep art lock')
        def act(old):
            if old['done']!=old['total']:raise ArtError('Candidate set is incomplete')
            old.update(state='review_required',phase='awaiting_visual_QA',updated=self.clock());old.pop('claim',None);return dict(old)
        return self._change(row,act)
    def retry(self,ch,v,*,explicit=True):
        def op(doc):
            row=_jobs(doc).get(_key(ch,v,explicit=explicit))
            if not row or row['state']!='failed':return False,None
            row.update(state='queued',phase='waiting_approved_worker',updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def publish_reviewed(self,row,manifest,cue_blob,image_dir,vault,*,visual_qa):
        """Only a reviewed complete set is published. Strict technical checks alone never assert visual fidelity."""
        from hosted_art_vault import publish_approved
        if visual_qa is not True:raise ArtError('Visual QA is required')
        key=_key(row['chapter'],row['version'],explicit=True);old=_jobs(self.ledger.read()[0]).get(key)
        if not old or old['job']!=row['job'] or old['state'] not in ('review_required','complete'):raise ArtError('Candidates have not completed')
        if self.store.catalog()['chapters'].get(str(row['chapter']),{}).get('version')!=row['version']:raise ArtError('Audio edition changed')
        if hashlib.sha256(cue_blob).hexdigest()!=old['cue_hash'] or manifest.get('art_revision')!=old['art_revision']:raise ArtError('Art revision mismatch')
        verified=validate_manifest(manifest,row['chapter'],row['version'],cue_blob)
        if old.get('scenes') and [{k:s[k] for k in ('id','first_cue','last_cue')} for s in verified['scenes']]!=old['scenes']:raise ArtError('Scene plan mismatch')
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
