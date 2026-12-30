"""Durable private render queue. One free runtime, conditional claims, no duplicate retries."""
import threading,time,tempfile,uuid,os,re,logging
import httpx
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from services.private_archive import archive_catalog_record,ArchiveError,PrivateArchive,atomic,validate,generation_window,work_lookahead,WORK_FORWARD
from hosted_catalog import MetadataDrive,encode,decode,validate_catalog
from hosted_sources import SourceArchive
from hosted_qwen_render import render
from hosted_audio_checkpoint import AudioCheckpointPaused
from hosted_speaker_auto import configured_reviewer,future_cast
from hosted_art_queue import MIN_AUTO_CHAPTER,active_art,configured_queue,has_ready_earlier_art,cf_epoch_incomplete,independent_cf_audio_scope
from hosted_story_art import ArtError,MAX_CUE_BYTES
from hosted_visual_worker import configured_visual_worker
from hosted_gpu_hold import allocation_retry_hold,allocation_details,gpu_hold,safe_hold
from hosted_colab_client import eligible_t4,call
import hosted_colab_connection as colab

LOG=logging.getLogger("uvicorn.error")
# Only stable allowlisted categories are persisted. Raw exceptions can contain
# private text, URLs, credentials or arbitrary remote output and are never logged.
def failure_code(exc):
    if isinstance(exc,ArchiveError):
        v=str(exc)
        if v.startswith('Private audio checkpoint'):return 'audio_checkpoint_invalid'
        if v.startswith(('Private Drive','Durable metadata','Durable private','Render ledger','Private revision','Strong private')):return 'private_storage_metadata'
        if v in ('Invalid source cue','Chapter exceeds validated remote cue limit'):return 'invalid_render_input'
        return 'private_archive_validation'
    if isinstance(exc,httpx.TimeoutException):return 'provider_timeout'
    if isinstance(exc,httpx.TransportError):return 'provider_transport'
    if isinstance(exc,httpx.HTTPStatusError):return 'provider_http_'+str(exc.response.status_code) if 400<=exc.response.status_code<=599 else 'provider_http'
    if isinstance(exc,AssertionError):return 'manifest_or_artifact_validation'
    if isinstance(exc,OSError):return 'local_io'
    if isinstance(exc,RuntimeError):
        msg=str(exc)
        match=re.fullmatch(r'Colab allocation (UNKNOWN|REQUEST_UNCERTAIN|OPERATION_PENDING|INVALID_OPERATION|HTTP_[45][0-9]{2}|RESOURCE_EXHAUSTED|FAILED_PRECONDITION|PERMISSION_DENIED|UNAVAILABLE|DEADLINE_EXCEEDED|INTERNAL|UNAUTHENTICATED)(?: [A-Z0-9_]{1,80})?',msg)
        if match:return 'colab_allocate_'+match[1].lower()
        match=re.fullmatch(r'Colab tool reported (UNKNOWN|FAILED_PRECONDITION|RESOURCE_EXHAUSTED|PERMISSION_DENIED|UNAVAILABLE|DEADLINE_EXCEEDED|NOT_FOUND) \([a-z_]{1,40}\)',msg)
        if match:return 'colab_tool_'+match[1].lower()
        if msg=='Colab runtime release not confirmed':return 'runtime_cleanup_unconfirmed'
        if msg=='Free T4 is not eligible':return 'free_gpu_unavailable'
        if msg=='Colab already has a runtime; finish it first':return 'another_runtime_active'
        if re.fullmatch(r'AudioStudio GPU batch [0-9]{1,4} failed',msg):return 'gpu_batch_failed'
        if msg.startswith('Colab file upload failed HTTP '):return 'colab_transfer_upload'
        if msg in ('Colab download failed','Colab file roundtrip failed'):return 'colab_transfer_download'
        if msg.startswith('Colab runtime connection lookup failed HTTP '):return 'colab_connection_lookup'
        if msg in ('Unexpected runtime identity','Unexpected session','Unexpected runtime endpoint','Colab runtime host not recognized'):return 'colab_runtime_identity'
    return 'unexpected_render_failure'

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
LOOKAHEAD_CHAPTERS=WORK_FORWARD
AUTO_RETRY_COOLDOWN_SECONDS=max(60,int(os.environ.get('MOUNT_HUA_AUTO_RETRY_COOLDOWN_SECONDS',str(15*60))))
MAX_AUTO_RETRIES=max(0,min(10,int(os.environ.get('MOUNT_HUA_MAX_AUTO_RETRIES','5'))))
NON_RETRYABLE_PHASES={'speaker_attribution_review_required','cast_review_required'}
NON_RETRYABLE_ERRORS={'invalid_render_input','audio_checkpoint_invalid'}

class RenderBroker:
    def __init__(self,archive,store,source,ledger,reviewer=None,lookahead=None):
        self.archive=archive;self.store=store;self.source=source;self.ledger=ledger;self.reviewer=reviewer;self.art_queue=configured_queue(ledger,store,window=getattr(archive,"work_window",None));self.visual_worker=configured_visual_worker(self.art_queue,archive,ledger)
        self.lookahead=work_lookahead()
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='colab-render');self.lock=threading.RLock();self.task=None;self.last_window=None;self.window_preparing=None
        self.stop_event=threading.Event();self.worker_epoch=uuid.uuid4().hex
        if self.visual_worker and hasattr(self.visual_worker,'inputs'):
            self.visual_worker.inputs.stop_event=self.stop_event;self.visual_worker.inputs.event_allowed=lambda:self.window_preparing is None and not self.stop_event.is_set()
    def stop_worker(self):self.stop_event.set()
    def eligible(self,row):
        scope=getattr(self.archive,"work_window",None)
        return scope is None or int(row["chapter"]) in scope()
    def queue(self,ch,retry=False,*,priority_ts=None,catalog_chapters=None,wake_worker=True):
        chapters=self.store.catalog()['chapters'] if catalog_chapters is None else catalog_chapters
        if str(ch) in chapters:return {'chapter':ch,'state':'archived_verified'}
        # An explicit account resume plus per-job retry is required after an allocation failure.
        # Free eligibility is not a capacity guarantee; never claim while runtime state is unknown.
        existing=self.ledger.read()[0]['jobs'].get(str(ch)) if retry else None
        if existing and existing.get('state')=='failed' and allocation_retry_hold(existing.get('failure_code')):
            if gpu_hold(self.ledger.read()[0]):return {**existing,'retry_blocked':'account_gpu_hold'}
            try:ready=eligible_t4() and call('list_runtimes',{}).get('runtimes')==[]
            except Exception:ready=False
            if not ready:return {**existing,'retry_blocked':'free_gpu_or_idle_unconfirmed'}
        state=self.source.status(ch)
        if state!='analyzed_ready' and not (state=='source_attribution_review' and self.reviewer and not self.source.has_review(ch)):
            result={'chapter':ch,'state':state}
            if state=='source_attribution_review':result.update(self.source.review_summary(ch))
            return result
        def op(doc):
            old=doc['jobs'].get(str(ch))
            if old and (old['state'] in ('queued','running','complete') or not retry):return False,dict(old)
            if old and old.get('state')=='failed' and allocation_retry_hold(old.get('failure_code')) and (not existing or existing!=old):return False,dict(old)
            stamp=time.time() if priority_ts is None else priority_ts
            if old and old.get('audio_checkpoints'):
                # Preserve stable chapter/source identity; checkpoint validation rejects changed source.
                old.update(state='queued',phase='checkpoint_retry_queued',updated=stamp)
                return True,dict(old)
            row={'chapter':ch,'job':uuid.uuid4().hex,'state':'queued','phase':'queued','done':0,'total':0,'updated':stamp}
            doc['jobs'][str(ch)]=row;return True,dict(row)
        row=self.ledger.mutate(op)
        if wake_worker:self.wake()
        return row
    def recover_stale(self,ch):
        """Safely release a stuck `running` audio lock only after verifying no Colab runtime is active."""
        if call("list_runtimes",{}).get("runtimes")!=[]:
            raise RuntimeError("Colab already has a runtime; finish it first")
        def op(doc):
            row=doc['jobs'].get(str(ch))
            if not row or row.get('state')!='running':return False,dict(row) if row else None
            row.update(state='queued',phase='recovered_after_idle_runtime',updated=time.time());row.pop('claim_id',None);row.pop('claim_epoch',None)
            return True,dict(row)
        row=self.ledger.mutate(op)
        if row and row.get('state')=='queued':self.wake()
        return row or {'chapter':ch,'state':'not_found'}
    def recover_checkpointed_stale_claim(self,doc,*,now=None):
        # No claim stealing on ordinary transient latency: only an older fenced process,
        # current scope, no ledger hold or active visual work, and provider-confirmed idle.
        # This is a crash lease safety threshold, not a delay on successful audio.
        stamp=time.time() if now is None else now
        rows=[r for r in doc['jobs'].values() if r.get('state')=='running']
        if gpu_hold(doc) or active_art(doc) or len(rows)!=1:return False
        row=rows[0]
        if not row.get('claim_id') or not row.get('claim_epoch') or row['claim_epoch']==self.worker_epoch or not row.get('audio_checkpoints') or not self.eligible(row) or stamp-float(row.get('updated',0))<900:return False
        if call('list_runtimes',{}).get('runtimes')!=[]:return False
        def op(current):
            old=current['jobs'].get(str(row['chapter']))
            if old!=row or gpu_hold(current) or active_art(current) or any(r.get('state')=='running' and r.get('job')!=row['job'] for r in current['jobs'].values()):return False,False
            old.update(state='queued',phase='checkpoint_crash_recovered',updated=stamp);old.pop('claim_id',None);old.pop('claim_epoch',None)
            return True,True
        return self.ledger.mutate(op)
    def _claim_guard(self,ch,jid,claim):
        row=self.ledger.read()[0]['jobs'].get(str(ch),{})
        if row.get('job')!=jid or row.get('state')!='running' or row.get('claim_id')!=claim:raise ArchiveError('Private audio checkpoint claim changed')
    def window(self,ch):
        # Sliding lookahead: while listening to ch, queue ch+1..ch+lookahead (default 7)
        # sequentially one by one. Moving to ch+1 automatically queues the next 8th chapter.
        # Avoid slowing reader requests and avoid duplicate scheduling for byte ranges.
        with self.lock:
            if self.last_window==ch:return
            self.last_window=ch;self.window_preparing=ch
        def select():
            try:
                base=time.time()
                upcoming=[n for n in generation_window(ch) if n>ch]
                # Reuse one verified catalog snapshot for lookahead discovery. Claim/publish still recheck latest catalog.
                chapters=self.store.catalog()['chapters']
                for idx,n in enumerate(upcoming):
                    if self.last_window!=ch:return
                    self.queue(n,priority_ts=base+idx*0.001,catalog_chapters=chapters,wake_worker=False)
                # Always enqueue missing art when the user explicitly opens/plays ch.
                if self.last_window!=ch:return
                self.reconcile_art(ch,explicit=True)
                # Background lookahead auto-queues missing art only for chapters >= MIN_AUTO_CHAPTER (294).
                for n in upcoming:
                    if self.last_window!=ch:return
                    if n>=MIN_AUTO_CHAPTER:self.reconcile_art(n,explicit=False)
            except Exception:pass
            finally:
                with self.lock:
                    latest=self.window_preparing==ch
                    if latest:self.window_preparing=None
                if latest:self.wake()
        threading.Thread(target=select,daemon=True,name='mh-window-enqueue').start()
    def reconcile_art(self,ch,*,explicit=False):
        if not self.art_queue or (not explicit and ch<MIN_AUTO_CHAPTER):return
        try:
            row=self.store.catalog()['chapters'].get(str(ch))
            if not row or self.art_queue.status(ch,row['version'],explicit=explicit) or self.art_queue.already_approved(ch,row['version']):return
            version=row['version'];atomic(self.archive._record(ch,version),row['archive'])
            with self.archive.lease(ch,version) as folder:
                with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
                self.art_queue.enqueue(ch,version,blob,explicit=explicit)
        except (ArchiveError,ArtError,OSError):pass  # Art failure must not interrupt audio.
    def status(self,ch,*,ledger_doc=None):
        source=self.source.status(ch)
        doc=self.ledger.read()[0] if ledger_doc is None else ledger_doc
        row=doc['jobs'].get(str(ch),None)
        if source in ('source_attribution_review','source_attribution_invalid') and (not row or row.get('state')!='running') and not (row and row.get('attribution_audit')) and not (self.reviewer and row and row.get('state')=='queued'):
            result={'state':source}
            if source=='source_attribution_review':result.update(self.source.review_summary(ch))
            return result
        if row:
            result={k:row[k] for k in ('state','phase','done','total','updated','attribution_audit','failure_code') if k in row}
        else:result={'state': 'missing_render' if source=='analyzed_ready' else source}
        if source=='analyzed_ready' and getattr(self.source,'mode',None)=='shadow' and 'attribution_audit' not in result:
            audit=self.source.review_summary(ch)
            if audit.get('legacy_fallback'):result['attribution_audit']=audit
        return result
    def wake(self):
        with self.lock:
            if not self.stop_event.is_set() and (self.task is None or self.task.done()):self.task=self.pool.submit(self._drain)
    def auto_retry_eligible_failures(self,*,now=None):
        """Re-queue transient failed jobs after cooldown backoff, bounded by MAX_AUTO_RETRIES.
        Never retries permanent review gates or invalid inputs.
        """
        if MAX_AUTO_RETRIES<=0:return []
        ts=time.time() if now is None else now
        def op(doc):
            requeued=[]
            for k,row in doc['jobs'].items():
                if row.get('state')!='failed' or not self.eligible(row):continue
                if row.get('phase') in NON_RETRYABLE_PHASES:continue
                if row.get('failure_code') in NON_RETRYABLE_ERRORS or allocation_retry_hold(row.get('failure_code')):continue
                attempts=int(row.get('auto_retries',0))
                if attempts>=MAX_AUTO_RETRIES:continue
                cooldown=AUTO_RETRY_COOLDOWN_SECONDS*(attempts+1)
                if ts-float(row.get('updated',0))<cooldown:continue
                row.update(state='queued',phase='auto_retry_queued',auto_retries=attempts+1,updated=ts)
                requeued.append(int(row.get('chapter',k)))
            return bool(requeued),sorted(requeued)
        return self.ledger.mutate(op)
    def rearm_speaker(self,ch,*,provider_ready=False):
        if not self.reviewer:return {"state":"held","reason":"reviewer_unconfigured"}
        if str(ch) in self.store.catalog()["chapters"]:return {"state":"held","reason":"archived_verified"}
        return self.reviewer.rearm_unavailable(ch,provider_ready=provider_ready,eligible=self.eligible)
    def resume_gpu(self):
        # This is an explicit owner action only. Eligibility is a prerequisite, never a promise.
        doc,_=self.ledger.read();hold=gpu_hold(doc)
        if doc.get('forward_plan_stage'):return {'state':'held','reason':'forward_metadata_stage_active','gpu_hold':hold}
        if hold is None:return {'state':'not_held'}
        if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return {'state':'held','reason':'shared_worker_active','gpu_hold':hold}
        try:ready=eligible_t4() and call('list_runtimes',{}).get('runtimes')==[]
        except Exception:ready=False
        if not ready:return {'state':'held','reason':'free_gpu_or_idle_unconfirmed','gpu_hold':hold}
        def op(current):
            if current.get('forward_plan_stage') or gpu_hold(current)!=hold or any(r.get('state')=='running' for r in current['jobs'].values()) or active_art(current):return False,{'state':'held','reason':'ledger_changed'}
            current.pop('gpu_hold',None);current['gpu_resumed_at']=max(time.time(),hold['at'])
            return True,{'state':'resumed'}
        result=self.ledger.mutate(op)
        if result['state']=='resumed':self.wake()
        return result
    def earlier_review_hold(self,doc,before_chapter):
        return any(r.get('state')=='failed' and r.get('phase') in NON_RETRYABLE_PHASES and self.eligible(r) and int(r['chapter'])<before_chapter for r in doc['jobs'].values())
    def _claim(self):
        def op(doc):
            from hosted_cf_forward_chain import forward_audio_barrier
            if doc.get('forward_plan_stage') or gpu_hold(doc) or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc) or forward_audio_barrier(doc,self.art_queue):return False,None
            rows=sorted((r for r in doc['jobs'].values() if r.get('state')=='queued' and self.eligible(r)),key=lambda x:(x['chapter'],x['updated']))
            if not rows:return False,None
            row=rows[0]
            if self.earlier_review_hold(doc,row['chapter']):return False,None
            # Chapter-first binge priority: finish runnable images for an earlier chapter
            # before starting audio for a later chapter.
            scope=None
            if cf_epoch_incomplete(doc,self.art_queue):
                scope=independent_cf_audio_scope(doc,self.archive.center())
                manual=doc.get('manual_owner_speaker_reviews',{}).get(str(row['chapter']),{})
                if not scope or row['chapter']!=scope['chapter']+1 or manual.get('mode')!='owner_reviewed_299_source_v1' or manual.get('state')!='complete' or not manual.get('receipt_sha256'):return False,None
            eligible=getattr(self.art_queue,'eligible',None)
            if has_ready_earlier_art(doc,row['chapter'],lambda r:(eligible is None or eligible(r)) and (scope is None or r.get('chapter')!=scope['chapter'])):return False,None
            row.update(state='running',phase='checking_source',updated=time.time(),claim_id=uuid.uuid4().hex,claim_epoch=self.worker_epoch)
            if scope:row['independent_audio_lane']={'mode':'exact_colab_next_audio_v1','epoch':scope,'chapter':row['chapter'],'job':row['job'],'claim':row['claim_id'],'worker_epoch':row['claim_epoch'],'review_sha256':manual['receipt_sha256']}
            else:row.pop('independent_audio_lane',None)
            return True,dict(row)
        return self.ledger.mutate(op)
    def _mark(self,ch,jid,phase,done,total,state='running',audit=None,error=None,provider=None,*,claim=None):
        def op(doc):
            row=doc['jobs'].get(str(ch))
            if not row or row['job']!=jid or claim is not None and (row.get('claim_id')!=claim or row.get('state')!='running'):raise ArchiveError("Render job identity changed")
            row.update(state=state,phase=phase,done=done,total=total,updated=time.time())
            if audit is not None:row['attribution_audit']=audit
            if error is not None:row['failure_code']=error
            if state=='failed' and allocation_retry_hold(error):
                doc['gpu_hold']=safe_hold(error,time.time(),provider)
                row.update({k:v for k,v in doc['gpu_hold'].items() if k in ('provider_status','provider_reason')})
            return True,None
        # Retrying a state-only idempotent CAS is safe; never resubmit a GPU action.
        for attempt in range(3):
            try:return self.ledger.mutate(op)
            except ArchiveError:
                if attempt==2:raise
                time.sleep(.25*(attempt+1))
    def authorize_batch_recovery(self,center,*,quota_confirmed=False):
        from hosted_batch_recovery import create_policy
        if not self.archive or not hasattr(self.archive,'center') or self.archive.center()!=center:return {'state':'held','reason':'reading_focus_changed'}
        return create_policy(self.ledger,center,quota_confirmed=quota_confirmed,center_check=self.archive.center)
    def apply_batch_recovery(self,doc):
        # Called only on ordinary worker wake. No keepalive or GPU allocation here. One synthetic probe may be reserved.
        if doc.get('forward_plan_stage'):return False
        from hosted_batch_recovery import active_policy,ready_after,record_gemini_success,reserve_readiness_probe,finish_readiness_probe,readiness_probe_active,SUCCESS_SECONDS
        if not self.archive or not hasattr(self.archive,'center'):return False
        center=self.archive.center();now=time.time();policy=active_policy(doc,center,now)
        if not policy or readiness_probe_active(doc,now):return False
        if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False
        # Never overlap an explicitly armed/in-flight planner, including the user's 296 continuation.
        targets=set(policy['targets']);art_rows=[r for r in doc.get('art_jobs',{}).values() if r.get('chapter') in targets and r.get('state')=='queued']
        if any(r.get('phase')=='planning_visual_evidence' or r.get('planner_retry_authorized') or r.get('planner_revision_authorized') or r.get('planner_503_continuation_authorized') or r.get('planner_evidence_revision_authorized') or r.get('groq_visual',{}).get('status') in ('authorized','running') for r in art_rows):return False
        marker=doc.get('gemini_verified_success',{});stamp=marker.get('at')
        if self.visual_worker and (type(stamp) not in (int,float) or not 0<=now-stamp<=SUCCESS_SECONDS):
            candidates=sorted((r for r in doc.get('art_jobs',{}).values() if r.get('chapter') in targets and type(r.get('planner_attempt_started_at')) in (int,float)),key=lambda r:r['planner_attempt_started_at'],reverse=True)
            for row in candidates[:1]:
                proven=self.visual_worker.inputs.verified_first_batch_lower_bound(row,now)
                if type(proven) in (int,float):
                    def op(current):
                        prior=current.get('art_jobs',{}).get(f"{row['chapter']}:{row['version']}",{})
                        if prior.get('job')!=row.get('job') or prior.get('planner_batches')!=row.get('planner_batches') or prior.get('planner_attempt_count')!=row.get('planner_attempt_count'):return False,None
                        record_gemini_success(current,proven);return True,None
                    self.ledger.mutate(op);doc=self.ledger.read()[0]
        # If every eligible stage is held solely by missing fresh provider success, one
        # synthetic same-model readiness diagnostic can break the deadlock after formal 503 cooldown.
        if self.visual_worker and not policy.get('readiness_probe'):
            candidate=None
            catalog=self.store.catalog()['chapters']
            for row in sorted(art_rows,key=lambda r:r['chapter']):
                ch=row['chapter'];stamp=float(row.get('planner_attempt_finished_at',row.get('updated',0)));count=int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0))
                if count!=1 or row.get('visual_input_error') not in ('planner_attempt_already_used','planner_provider_503') or (row.get('visual_input_error')=='planner_attempt_already_used' and row.get('planner_protocol_revision') in ('structured-checkpoint-v2','evidence-span-checkpoint-v3')) or ready_after(doc,stamp,now) or f'art:{ch}' in policy.get('actions',{}) or now<stamp+1800:continue
                if self.art_queue and catalog.get(str(ch),{}).get('version')==row['version'] and not self.art_queue.already_approved(ch,row['version']) and self.visual_worker.inputs.revision_plan_absent(ch,row['version']):candidate=('art',ch,row['version']);break
            if candidate is None and self.reviewer:
                for row in sorted(doc['jobs'].values(),key=lambda r:r['chapter']):
                    ch=row['chapter'];attempts=[a for a in doc.get('speaker_attempts',{}).values() if a.get('chapter')==ch and a.get('status')=='unavailable']
                    if ch not in targets or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or f'speaker:{ch}' in policy.get('actions',{}) or len(attempts)!=1 or int(attempts[0].get('attempt_count',1))!=1:continue
                    stamp=float(attempts[0].get('finished_at',attempts[0].get('at',now)))
                    if ready_after(doc,stamp,now) or now<stamp+1800 or str(ch) in catalog:continue
                    candidate=('speaker',ch,row['job']);break
            planner=getattr(self.visual_worker.inputs,'planner',None)
            if candidate is not None and planner is not None and reserve_readiness_probe(self.ledger,policy_id=policy['id'],center=center,candidate=candidate,clock=time.time,center_check=self.archive.center):
                # CAS reservation consumed even if focus changes or process exits. Never retry probe.
                if not active_policy(self.ledger.read()[0],self.archive.center(),time.time()):return False
                from hosted_visual_diagnostics import VisualInputIssue
                try:code='passed' if planner.readiness_probe() is True else 'planner_response_invalid'
                except VisualInputIssue as exc:code=exc.code
                except Exception:code='planner_response_invalid'
                finish_readiness_probe(self.ledger,policy_id=policy['id'],code=code,clock=time.time)
                if code!='passed':return False
                doc=self.ledger.read()[0];now=time.time();policy=active_policy(doc,center,now)
                if not policy:return False
        for row in sorted(art_rows,key=lambda r:r['chapter']):
            ch=row['chapter'];count=int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0));stamp=float(row.get('planner_attempt_finished_at',row.get('updated',0)))
            if count!=1 or row.get('visual_input_error') not in ('planner_attempt_already_used','planner_provider_503') or not ready_after(doc,stamp,now) or f'art:{ch}' in policy.get('actions',{}):continue
            if not self.art_queue or not self.visual_worker or not self.visual_worker.inputs.revision_plan_absent(ch,row['version']):continue
            result=self.art_queue.rearm_planner(ch,row['version'],provider_ready=True,batch_policy_id=policy['id'],batch_center=center)
            if result.get('state')=='rearmed':return True
        if self.reviewer:
            for row in sorted(doc['jobs'].values(),key=lambda r:r['chapter']):
                ch=row['chapter']
                if ch not in targets or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or f'speaker:{ch}' in policy.get('actions',{}):continue
                attempts=[a for a in doc.get('speaker_attempts',{}).values() if a.get('chapter')==ch and a.get('status')=='unavailable']
                if len(attempts)!=1 or not ready_after(doc,float(attempts[0].get('finished_at',attempts[0].get('at',now))),now):continue
                if str(ch) in self.store.catalog()['chapters']:continue
                result=self.reviewer.rearm_unavailable(ch,provider_ready=True,eligible=self.eligible,batch_policy_id=policy['id'],batch_center=center,batch_center_check=self.archive.center)
                if result.get('state')=='rearmed':return True
        return False
    def prepare_independent_next_source(self,scope):
        """N+2 CPU-only exact source plan preparation on genuine work wake.
        This metadata is not attribution approval or an audio/render claim.
        """
        from hosted_speaker_auto import manual_source_identity
        ch=scope['chapter']+2
        try:
            _,_,plan,identity=manual_source_identity(self.source,ch)
            unresolved=sum(c['attribution']['confidence']=='unresolved' for c in plan)
            record={'chapter':ch,'epoch':scope['id'],'source_sha256':identity['source_sha256'],'legacy_plan_sha256':identity['legacy_plan_sha256'],'base_plan_sha256':identity['base_plan_sha256'],'cue_count':len(plan),'unresolved_count':unresolved,'state':'source_review_required' if unresolved else 'source_plan_validated_not_rendered'}
        except (ArchiveError,ValueError,TypeError,KeyError,AttributeError):record={'chapter':ch,'epoch':scope['id'],'state':'source_plan_unavailable'}
        def op(d):
            if independent_cf_audio_scope(d,self.archive.center())!=scope:return False,False
            old=d.setdefault('independent_source_preparation',{}).get(str(ch))
            if old==record:return False,True
            d['independent_source_preparation'][str(ch)]=record;return True,True
        return self.ledger.mutate(op)
    def _drain(self):
        while True:
            if self.stop_event.is_set() or self.window_preparing is not None:return
            # Never claim/allocate while another user-authorized GPU runtime is active.
            try:
                self.auto_retry_eligible_failures()
                doc=self.ledger.read()[0];jobs=doc['jobs'].values()
                if any(r.get('state')=='running' for r in jobs):
                    if not self.recover_checkpointed_stale_claim(doc):return
                    doc=self.ledger.read()[0];jobs=doc['jobs'].values()
                from hosted_cf_forward_chain import forward_audio_barrier
                if forward_audio_barrier(doc,self.art_queue):return
                cf_inflight=cf_epoch_incomplete(doc,self.art_queue)
                if cf_inflight:
                    # CF inference has its own exact lease; no other art/provider
                    # recovery starts during its independent audio window.
                    scope=independent_cf_audio_scope(doc,self.archive.center())
                    if not scope:return
                    self.prepare_independent_next_source(scope)
                    if not any(r.get('state')=='queued' and r.get('chapter')==299 and self.eligible(r) and doc.get('manual_owner_speaker_reviews',{}).get('299',{}).get('state')=='complete' for r in jobs):return
                else:
                    if self.apply_batch_recovery(doc):doc=self.ledger.read()[0];jobs=doc['jobs'].values()
                    if self.visual_worker and self.visual_worker.run_one():continue
                if gpu_hold(self.ledger.read()[0]):return
                ready=[r for r in jobs if r.get('state')=='queued' and self.eligible(r)]
                if not ready or self.earlier_review_hold(doc,min(r['chapter'] for r in ready)):return
                earliest=min(ready,key=lambda r:(r['chapter'],r['updated']))
                cp=earliest.get('audio_checkpoints',{})
                parts=cp.get('context',{}).get('parts',[])
                receipts=cp.get('receipts',{})
                # A complete checkpoint set can be assembled without GPU capacity.
                # Unverified sets never bypass the normal idle/free gate.
                all_saved=bool(parts) and len(receipts)==len(parts) and all(x.get('state')=='verified' for x in receipts.values())
                if not all_saved and (not eligible_t4() or call("list_runtimes",{}).get("runtimes")!=[]):return
                row=self._claim()
            except Exception:return
            if not row:return
            ch=row['chapter'];jid=row['job'];claim=row['claim_id'];last=['checking_source',0,0]
            def mark(phase,done,total):
                last[:]=[phase,done,total]
                self._mark(ch,jid,phase,done,total,claim=claim)
            try:
                # Recheck durable catalog to skip any intervening import.
                if str(ch) in self.store.catalog()['chapters']:
                    self._mark(ch,jid,'already_archived',0,0,'complete',claim=claim);continue
                try:
                    manual_owner_receipt=False;manual_cast_verified=False
                    if self.reviewer and ch>=getattr(self.source,'min_chapter',1):
                        self._mark(ch,jid,'speaker_review',0,0,claim=claim)
                        outcome=self.reviewer.resolve(self.source,ch);audit=outcome['audit'];manual_owner_receipt=audit.get('manual_owner_receipt') is True;manual_cast_verified=audit.get('manual_cast_verified') is True
                        if outcome['deferred']:
                            self._mark(ch,jid,'speaker_review_cooldown',0,0,'queued',audit,claim=claim);return
                        plan=outcome['plan']
                        if plan is None:
                            self._mark(ch,jid,'speaker_attribution_review_required',0,0,'failed',audit,claim=claim);continue
                        self._mark(ch,jid,'speaker_review_shadow_fallback' if audit.get('legacy_fallback') else 'speaker_review_verified',0,len(plan),'running',audit,claim=claim)
                    else:plan=self.source.render_plan(ch)
                    # Only future, verified plans go through new automatic casting.
                    # Reviewed explicit scene receipts already validate their own cast.
                    if ch>=getattr(self.source,'min_chapter',1) and plan and all('kind' in cue for cue in plan) and str(ch) not in self.source.get().get('cast_reviews',{}) and not manual_cast_verified:
                        plan,cast_audit=future_cast(self.ledger,plan,ch)
                        if cast_audit['cast_review_required']:
                            audit={'review_status':'cast_review_required','unresolved':0,'total':len(plan),**cast_audit,'legacy_fallback':False}
                            if self.source.mode=='shadow' and not self.source.has_review(ch) and not manual_owner_receipt:
                                audit['legacy_fallback']=True
                                plan=self.source.get()['plans'][str(ch)]
                                self._mark(ch,jid,'cast_review_shadow_fallback',0,len(plan),'running',audit,claim=claim)
                            else:
                                self._mark(ch,jid,'cast_review_required',0,0,'failed',audit,claim=claim);continue
                except ArchiveError:
                    self._mark(ch,jid,'speaker_attribution_review_required',0,0,'failed',claim=claim);continue
                mark('source_plan_verified',0,len(plan))
                with tempfile.TemporaryDirectory(prefix='.mh-colab-',dir=self.archive.root) as temp:
                    if hasattr(self.archive,'backend'):
                        from hosted_audio_checkpoint import AudioCheckpoints
                        checkpoints=AudioCheckpoints(self.ledger,self.archive.backend,ch,jid,plan,claim=claim,stop_event=self.stop_event)
                        folder,duration=render(ch,plan,jid,Path(temp),mark,checkpoints=checkpoints)
                    else:folder,duration=render(ch,plan,jid,Path(temp),mark)
                    mark('validating_final_audio',len(plan),len(plan))
                    version=jid;dest=self.archive._folder(ch,version);dest.parent.mkdir(parents=True,exist_ok=True)
                    if not dest.exists():os.replace(folder,dest)
                    validate(dest,ch);atomic(self.archive.root/str(ch)/'current.json',{'version':version,'duration':duration,'private':True,'noncommercial':True,'source_text_authorized':False})
                    mark('archiving',len(plan),len(plan));rec=self.archive.archive(ch,version)
                    # A recovered stale process may not publish after another claim fences it.
                    self._claim_guard(ch,jid,claim)
                    # Catalog updates use verified conditional Drive writes. No replacement of existing media.
                    mark('publishing_catalog',len(plan),len(plan))
                    doc,tag=self.store._read('catalog',self.store.catalog_id)
                    if str(ch) not in doc['chapters']:
                        doc['chapters'][str(ch)]={'title':f'Chapter {ch}','version':version,'duration':duration,'archive':archive_catalog_record(rec),'source_text_authorized':False}
                        self.store.transport.replace(self.store.catalog_id,encode('catalog',validate_catalog(doc),self.store.key),tag)
                        actual=self.store.catalog()
                        if actual!=doc:raise ArchiveError("Published edition was not verified")
                    self._mark(ch,jid,'verified_in_drive',len(plan),len(plan),'complete',claim=claim)
                    if self.art_queue and ch>=MIN_AUTO_CHAPTER:
                        try:
                            with (dest/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
                            self.art_queue.enqueue(ch,version,blob)
                        except (ArchiveError,ArtError,OSError):pass
                    self.archive.prune()
            except AudioCheckpointPaused:
                self._mark(ch,jid,'checkpoint_paused_cleanly',last[1],last[2],'queued',claim=claim);return
            except Exception as exc:
                code=failure_code(exc);provider=allocation_details(exc)
                if provider:code='colab_allocate_'+provider['provider_status'].lower()
                elif last[0]=='Allocating free T4 GPU' and not allocation_retry_hold(code):code='colab_allocation_uncertain'
                LOG.warning('Mount Hua chapter %d failed at %s (%s; %d/%d)',ch,last[0],code,last[1],last[2])
                try:self._mark(ch,jid,last[0],last[1],last[2],'failed',error=code,provider=provider,claim=claim)
                except Exception:LOG.warning('Mount Hua chapter %d failure state not saved',ch)
                # No blind allocation retries; later explicit retry can request again.
                return
def configured_broker(archive,store):
    source_id=os.environ.get('MOUNT_HUA_SOURCE_ARCHIVE_ID');jobs_id=os.environ.get('MOUNT_HUA_RENDER_JOBS_ID')
    colab.configure(archive.key)
    if not source_id or not jobs_id or not colab.configured():return None
    ledger=JobLedger(MetadataDrive(archive.backend),archive.key,jobs_id)
    scope=max(296,int(os.environ.get('MOUNT_HUA_ATTRIBUTION_FROM_CHAPTER','296')))
    source=SourceArchive(archive.backend,archive.key,source_id,mode=os.environ.get('MOUNT_HUA_ATTRIBUTION_MODE','shadow'),min_chapter=scope)
    # Restore only the owner's persisted reading focus; never pick arbitrary stale jobs at boot.
    if not archive.window():
        try:
            center=store.progress().get('current')
            if isinstance(center,str) and center.isdecimal() and 1<=int(center)<=999999:archive.set_window(int(center))
        except (ArchiveError,ValueError,OSError):pass
    return RenderBroker(archive,store,source,ledger,reviewer=configured_reviewer(ledger))
