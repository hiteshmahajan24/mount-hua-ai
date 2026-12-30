"""Durable, private story-art scheduling. Audio keeps priority; no model is silently enabled.
External approved workers must use this shared ledger and explicit free-only eligibility.
"""
import hashlib, os, re, time, uuid
from hosted_story_art import ArtError, parse_final_cues, propose_scene_ranges, validate_manifest
from hosted_semantic_art import semantic_scenes
from hosted_visual_diagnostics import CODES, PROVIDER_CODES
from hosted_gpu_hold import gpu_hold
from services.private_archive import ArchiveError

MIN_AUTO_CHAPTER=294
MIN_CHAPTER=MIN_AUTO_CHAPTER  # Backwards-compatible alias
PLANNER_REARM_COOLDOWN=30*60
PLANNER_REARM_CODES=frozenset({"planner_provider_429","planner_provider_503","planner_attempt_already_used"})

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

INDEPENDENT_LANE_FLAG='MOUNT_HUA_INDEPENDENT_AUDIO_LANE_ENABLED'

def cf_epoch_incomplete(doc,queue=None):
    """Without an observed complete approved manifest, do not jump N+2 audio."""
    e=doc.get('cloudflare_image_usage',{}).get('scene_epoch_298',{})
    if not e:return False
    if e.get('mode')!='cf_independent_298_epoch_v1' or e.get('chapter')!=298:return True
    r=doc.get('art_jobs',{}).get(f"298:{e.get('version')}",{})
    if e.get('state')!='complete' or r.get('state')!='complete' or r.get('phase')!='approved_in_drive':return True
    if queue is None:return True
    from hosted_forward_owner_plan import approved_chapter
    return not approved_chapter(queue,doc,298,e['version'])

def independent_cf_audio_scope(doc,center):
    """Only exact N=298, N+1=299 on this reviewed grant; no generalized bypass."""
    if os.getenv(INDEPENDENT_LANE_FLAG)!='1' or center!=295 or doc.get('gpu_hold') or doc.get('forward_plan_stage') or active_art(doc):return None
    from hosted_cf_298_epoch import VERSION,MODE,legacy_digest
    from hosted_cloudflare_image import active_runs,day
    u=doc.get('cloudflare_image_usage',{});e=u.get('scene_epoch_298',{});r=doc.get('art_jobs',{}).get(f'298:{VERSION}',{})
    try:
        if e.get('mode')!=MODE or e.get('chapter')!=298 or e.get('version')!=VERSION or e.get('center')!=center or e.get('hold') or e.get('state') not in ('running','paused','complete') or (e.get('state')=='paused' and e.get('reason')!='cf_298_epoch_budget_exhausted') or not isinstance(e.get('runner'),str) or not re.fullmatch('[0-9a-f]{32}',e['runner']) or e.get('day')!=day(time.time()) or u.get('active') or e.get('legacy_sha256')!=legacy_digest(u,e['day']):return None
        if not all(isinstance(e.get(k),str) and re.fullmatch('[0-9a-f]{64}',e[k]) for k in ('plan_hash','owner_plan_hash','registry_sha256','legacy_sha256')) or not isinstance(e.get('reference_proof'),dict) or not e['reference_proof']:return None
        if any(e.get(k)!=r.get(k) for k in ('job','art_revision','cue_hash')) or r.get('owner_plan_import',{}).get('plan_sha256')!=e['owner_plan_hash'] or r.get('state') not in ('queued','review_required') or r.get('repair_pending') or r.get('qa_publish_claim'):return None
        runs=active_runs(u);attempts=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e.get('id')]
        if any(a.get('status') not in ('reserved','complete') or a.get('chapter')!=298 or a.get('version')!=VERSION or a.get('art_revision')!=e['art_revision'] for a in attempts) or sum(a.get('status')=='reserved' for a in attempts)!=len(runs):return None
        if any(u['attempts'][ident].get('epoch')!=e.get('id') for ident in runs.values()):return None
        if e.get('state')=='complete':
            # Completed generation is distinct from visual approval/publication.
            # Only a fully checkpointed, quiescent same-day batch may permit the
            # exact 299 audio lane while the owner reviews private candidates.
            from hosted_cf_forward_chain import _settled
            from hosted_cloudflare_image import MODEL
            if e.get('reason')!='visual_qa_required' or e.get('total')!=42 or r.get('state')!='review_required' or r.get('phase')!='awaiting_visual_QA' or r.get('done')!=42 or r.get('total')!=42 or r.get('candidate_upload') or runs or not _settled(u,e['day']):return None
            batches=r.get('candidate_batches',[]);scenes=r.get('scenes',[]);original=[a for a in attempts if not a.get('repair_attempt')]
            if len(batches)!=42 or len(scenes)!=42 or len(original)!=42 or any(a.get('status')!='complete' or a.get('model')!=MODEL for a in attempts):return None
            by_scene={a.get('scene'):a for a in original}
            if len(by_scene)!=42:return None
            for i,(receipt,scene_spec) in enumerate(zip(batches,scenes)):
                scene=f'scene-{i+1:03d}';a=by_scene.get(scene,{})
                if scene_spec.get('id')!=scene or receipt.get('start')!=i or receipt.get('end')!=i+1 or receipt.get('plan_hash')!=e['plan_hash'] or receipt.get('source')!='owner_alternate_generation_v1' or receipt.get('origin',{}).get('generation_id')!='client-'+str(a.get('run')) or not a.get('provider_media',{}).get('converted_png_sha256') or a['provider_media']['converted_png_sha256']!=receipt.get('original_png_sha256'):return None
        return {k:e[k] for k in ('id','day','chapter','version','center','job','art_revision','cue_hash','owner_plan_hash','plan_hash')}
    except (ValueError,KeyError,TypeError,AttributeError,ArchiveError):return None

def independent_audio_claim_valid(doc,epoch):
    """An existing exact N+1 Colab claim can coexist with N CF image requests.
    No other running jobs, no provider allocation or hold changes here.
    """
    if active_art(doc):return False
    running=[a for a in doc.get('jobs',{}).values() if a.get('state')=='running']
    if not running:return True
    if len(running)!=1:return False
    scope=independent_cf_audio_scope(doc,epoch.get('center'))
    if not scope or scope['id']!=epoch.get('id'):return False
    row=running[0];lane=row.get('independent_audio_lane',{});manual=doc.get('manual_owner_speaker_reviews',{}).get(str(row.get('chapter')),{})
    return row.get('chapter')==scope['chapter']+1 and manual.get('mode')=='owner_reviewed_299_source_v1' and manual.get('state')=='complete' and lane=={'mode':'exact_colab_next_audio_v1','epoch':scope,'chapter':row['chapter'],'job':row['job'],'claim':row.get('claim_id'),'worker_epoch':row.get('claim_epoch'),'review_sha256':manual.get('receipt_sha256')} and bool(lane.get('claim')) and bool(lane.get('worker_epoch')) and bool(lane.get('review_sha256'))

def owner_review_hold(row):
    """User's revised scene-coverage policy applies only to the untouched 296 owner draft.
    Do not interrupt active or already generated candidates; those must be separately reviewed.
    """
    if row.get('alternate_intake'):return True
    supersession=row.get('owner_plan_supersession',{})
    if supersession.get('status') in ('held','reserved','storage_uncertain'):return True
    receipt=row.get('owner_plan_import',{})
    return row.get('chapter')==296 and row.get('state')=='queued' and row.get('done')==0 and not row.get('candidate_batches') and not row.get('candidate_plan_hash') and receipt.get('state')=='complete' and receipt.get('prior_error')=='planner_provider_503' and receipt.get('prior_groq_error')=='groq_provider_denied' and receipt.get('scene_review_policy')!='all_grounded_scene_changes_v1'

def has_ready_earlier_art(doc, before_chapter, eligible=None):
    """True when an earlier chapter already has verified audio and a runnable queued art job.
    Prevents jumping ahead to chapter N+1 audio before chapter N's images finish.
    Only runnable jobs (with a planned scene list and total > 0) block later audio so
    an unplanned `pending_semantic` slot can never deadlock the queue.
    """
    return any(
        r.get('state')=='queued'
        and (eligible is None or eligible(r))
        and not r.get('alternate_intake')
        and (owner_review_hold(r) or (r.get('scene_mode')!='pending_semantic' and r.get('phase') not in ('waiting_approved_visual_inputs','waiting_approved_references') and int(r.get('total',0))>0))
        and int(r.get('chapter',999999))<int(before_chapter)
        for r in _jobs(doc).values()
    )

class ArtQueue:
    def __init__(self,ledger,store,clock=time.time,approved_art=None,window=None):
        self.ledger=ledger;self.store=store;self.clock=clock;self.approved_art=approved_art;self.window=window
    def eligible(self,row):
        if self.window is None:return True # offline fixtures/explicit external worker
        scope=self.window()
        return int(row["chapter"]) in scope
    def already_approved(self,ch,version):
        return bool(self.approved_art and self.approved_art().get(str(ch),{}).get('version')==version)
    def reconcile_approved(self):
        if not self.approved_art:return
        approved=self.approved_art()
        def op(doc):
            changed=False
            for row in _jobs(doc).values():
                if row['state']=='queued' and approved.get(str(row['chapter']),{}).get('version')==row['version']:
                    row.update(state='complete',phase='approved_in_drive',updated=self.clock());changed=True
            return changed,None
        self.ledger.mutate(op)
    def enqueue(self,ch,version,cue_blob,*,explicit=False,semantic_beats=None):
        """Queue missing story art for a verified audio edition.
        Chapters < MIN_AUTO_CHAPTER are only queued when explicit=True (user opened/played that chapter).
        Scene count is derived from semantic scene changes when semantic_beats are provided; otherwise
        it waits in pending_semantic mode instead of forcing a fixed image cadence.
        """
        if not explicit and ch<MIN_AUTO_CHAPTER:return None
        if self.already_approved(ch,version):return None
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
            entry={'chapter':ch,'version':version,'cue_hash':digest,'cue_count':len(cues),'scenes':scenes,'scene_mode':scene_mode,'state':'queued','phase':phase,'done':0,'total':len(scenes),'updated':self.clock(),'job':uuid.uuid4().hex,'art_revision':uuid.uuid4().hex}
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
            if old['state']!='queued':return False,dict(old)
            if old.get('semantic_bound') and old['scenes']!=scenes:raise ArtError('Semantic plan already bound')
            old.update(scenes=scenes,scene_mode='semantic',total=len(scenes),phase='waiting_approved_worker',updated=self.clock())
            return True,dict(old)
        return self.ledger.mutate(op)
    def status(self,ch,v,*,explicit=False):
        if not explicit and ch<MIN_AUTO_CHAPTER:return None
        row=_jobs(self.ledger.read()[0]).get(_key(ch,v,explicit=explicit))
        if not row:return None
        result={k:row[k] for k in ('state','phase','done','total','updated','scene_mode') if k in row}
        if row.get('visual_input_error') in CODES:result['visual_input_error']=row['visual_input_error']
        if row.get('planner_attempted') is True:result['planner_attempted']=True
        result['planner_attempt_count']=int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0))
        if row.get('planner_retry_authorized') is True:result['planner_retry_authorized']=True
        if row.get('planner_revision_authorized'):result['planner_revision_authorized']=True
        if row.get('planner_revision_attempt_count'):result['planner_revision_attempt_count']=int(row['planner_revision_attempt_count'])
        if row.get('planner_503_continuation_authorized'):result['planner_503_continuation_authorized']=True
        if row.get('planner_503_continuation_count'):result['planner_503_continuation_count']=int(row['planner_503_continuation_count'])
        if row.get('planner_evidence_revision_authorized'):result['planner_evidence_revision_authorized']=True
        if row.get('planner_evidence_revision_count'):result['planner_evidence_revision_count']=int(row['planner_evidence_revision_count'])
        return result
    def forward_priority_blocked(self,doc,row):
        from hosted_forward_owner_plan import forward_priority_blocked
        return forward_priority_blocked(self,doc,row)
    def pending(self):
        doc=self.ledger.read()[0]
        if doc.get('forward_plan_stage') or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return []
        if not any(r.get('state')=='queued' and not owner_review_hold(r) and not self.forward_priority_blocked(doc,r) and self.eligible(r) for r in _jobs(doc).values()):return []
        self.reconcile_approved()
        current=self.store.catalog()["chapters"];doc=self.ledger.read()[0]
        if doc.get('forward_plan_stage') or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return []
        queued=[int(r.get('chapter',0)) for r in doc['jobs'].values() if r.get('state')=='queued' and self.eligible(r)]
        earliest=min(queued) if queued else None
        held=[int(r['chapter']) for r in _jobs(doc).values() if owner_review_hold(r) and not r.get('alternate_intake') and self.eligible(r)]
        if held:earliest=min([min(held)]+([earliest] if earliest is not None else []))
        return sorted((dict(r) for r in _jobs(doc).values() if r["state"]=="queued" and not owner_review_hold(r) and not self.forward_priority_blocked(doc,r) and self.eligible(r) and (earliest is None or r["chapter"]<earliest) and current.get(str(r["chapter"]),{}).get("version")==r["version"]),key=lambda r:(r["chapter"],r["updated"]))
    def bind_semantic(self,row,scenes):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True))
            if not old or old['job']!=row['job'] or old['state']!='queued' or old['done']!=0 or owner_review_hold(old) or self.forward_priority_blocked(doc,old) or any(old.get(k)!=row.get(k) for k in ('art_revision','cue_hash')):return False,None
            if not isinstance(scenes,list) or not 1<=len(scenes)<=min(120,old.get('cue_count',10000)):raise ArtError('Invalid semantic scenes')
            previous=0
            for i,scene in enumerate(scenes,1):
                if set(scene)!={'id','first_cue','last_cue'} or scene['id']!=f'scene-{i:03d}' or not all(re.fullmatch(r'cue-[0-9]{4,5}',scene[k]) for k in ('first_cue','last_cue')):raise ArtError('Invalid semantic cue identity')
                a,b=(int(scene[k][4:]) for k in ('first_cue','last_cue'))
                if a!=previous+1 or b<a:raise ArtError('Uncovered semantic cue')
                previous=b
            if previous!=old.get('cue_count',previous):raise ArtError('Semantic final cue mismatch')
            if old.get('semantic_bound') or old.get('scene_mode')=='semantic':
                if old['scenes']!=scenes:raise ArtError('Semantic plan already bound')
                if old.get('semantic_bound'):return False,dict(old)
            old.update(scenes=scenes,total=len(scenes),semantic_bound=True,scene_mode='semantic',phase='waiting_free_gpu',updated=self.clock())
            return True,dict(old)
        return self.ledger.mutate(op)
    def rearm_planner(self,ch,version,*,provider_ready=False,batch_policy_id=None,batch_center=None):
        """Only owner-confirmed, bounded rearm; never a request or a GPU action itself."""
        if provider_ready is not True:return {'state':'held','reason':'provider_not_confirmed'}
        if self.already_approved(ch,version):return {'state':'held','reason':'already_approved'}
        current=self.store.catalog()['chapters'].get(str(ch),{})
        if current.get('version')!=version:return {'state':'held','reason':'audio_version_changed'}
        def op(doc):
            row=_jobs(doc).get(_key(ch,version,explicit=True))
            if doc.get('forward_plan_stage') or not row or row.get('owner_plan_import') or row.get('state')!='queued' or row.get('done')!=0 or not row.get('planner_attempted') or row.get('planner_retry_authorized') or row.get('phase')=='planning_visual_evidence':return False,{'state':'held','reason':'not_rearmable'}
            count=int(row.get('planner_attempt_count',1))
            if count!=1 or row.get('planner_protocol_revision')=='whole-chapter-scene-range-v4' or row.get('visual_input_error') not in PLANNER_REARM_CODES:return False,{'state':'held','reason':'not_rearmable'}
            if not self.eligible(row):return False,{'state':'held','reason':'outside_active_window'}
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False,{'state':'held','reason':'shared_worker_active'}
            stamp=float(row.get('planner_attempt_finished_at',row.get('updated',0)))
            if self.clock()<stamp+PLANNER_REARM_COOLDOWN:return False,{'state':'held','reason':'cooldown'}
            if batch_policy_id is not None:
                from hosted_batch_recovery import permit,consume
                scope=self.window() if self.window is not None else set()
                if not scope or min(scope)!=batch_center:return False,{'state':'held','reason':'batch_focus_changed'}
                from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
                if row.get('visual_input_error') not in ('planner_provider_503','planner_attempt_already_used') or (row.get('visual_input_error')=='planner_attempt_already_used' and row.get('planner_protocol_revision') in (PLANNER_PROTOCOL_REVISION,'evidence-span-checkpoint-v3','whole-chapter-scene-range-v4')):return False,{'state':'held','reason':'batch_failure_not_eligible'}
                grant=permit(doc,policy_id=batch_policy_id,center=batch_center,ch=ch,kind='art',identity=version,failed_at=stamp,now=self.clock())
                if not grant:return False,{'state':'held','reason':'batch_readiness_unconfirmed'}
                consume(grant,identity=version,now=self.clock())
            row.update(planner_retry_authorized=True,planner_rearm_reason=row['visual_input_error'],planner_attempt_count=count,phase='waiting_approved_visual_inputs',updated=self.clock())
            return True,{'state':'rearmed','chapter':ch,'attempt_count':count}
        return self.ledger.mutate(op)
    def rearm_planner_revision(self,ch,version,*,provider_ready=False,plan_absent_verified=False,protocol=None):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        if provider_ready is not True or plan_absent_verified is not True or protocol!=PLANNER_PROTOCOL_REVISION:return {'state':'held','reason':'revision_not_confirmed'}
        if self.already_approved(ch,version):return {'state':'held','reason':'already_approved'}
        current=self.store.catalog()['chapters'].get(str(ch),{})
        if current.get('version')!=version:return {'state':'held','reason':'audio_version_changed'}
        def op(doc):
            if doc.get("forward_plan_stage"):return False,{"state":"held","reason":"forward_metadata_stage_active"}
            row=_jobs(doc).get(_key(ch,version,explicit=True))
            if not row or row.get('state')!='queued' or row.get('done')!=0 or not self.eligible(row) or row.get('phase')=='planning_visual_evidence' or row.get('planner_retry_authorized') or row.get('planner_revision_authorized') or row.get('planner_revision_attempt_count',0) or row.get('planner_revision_history') or row.get('planner_protocol_revision') in (PLANNER_PROTOCOL_REVISION,'evidence-span-checkpoint-v3','whole-chapter-scene-range-v4'):return False,{'state':'held','reason':'not_rearmable'}
            code=row.get('visual_input_error');count=int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0))
            if count!=2 or not isinstance(code,str) or (code!='planner_attempt_failed' and not code.startswith('planner_validation_')) or code not in CODES:return False,{'state':'held','reason':'not_rearmable'}
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False,{'state':'held','reason':'shared_worker_active'}
            stamp=float(row.get('planner_attempt_finished_at',row.get('updated',0)))
            if self.clock()<stamp+PLANNER_REARM_COOLDOWN:return False,{'state':'held','reason':'cooldown'}
            row['planner_revision_history']={'legacy_attempt_count':count,'legacy_failure':code,'legacy_finished_at':stamp,'new_protocol':protocol,'authorized_at':self.clock()}
            row.update(planner_revision_authorized=protocol,planner_revision_attempt_count=0,updated=self.clock());return True,{'state':'revision_rearmed','chapter':ch,'attempt_count':count}
        return self.ledger.mutate(op)
    def rearm_planner_503_continuation(self,ch,version,*,provider_ready=False,plan_absent_verified=False,protocol=None):
        """One explicit continuation after a formal 503 on consumed v2; never a blind retry."""
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        if provider_ready is not True or plan_absent_verified is not True or protocol!=PLANNER_PROTOCOL_REVISION:return {'state':'held','reason':'continuation_not_confirmed'}
        if self.already_approved(ch,version):return {'state':'held','reason':'already_approved'}
        current=self.store.catalog()['chapters'].get(str(ch),{})
        if current.get('version')!=version:return {'state':'held','reason':'audio_version_changed'}
        def op(doc):
            if doc.get("forward_plan_stage"):return False,{"state":"held","reason":"forward_metadata_stage_active"}
            row=_jobs(doc).get(_key(ch,version,explicit=True))
            if not row or row.get('state')!='queued' or row.get('done')!=0 or not self.eligible(row) or row.get('phase')=='planning_visual_evidence' or row.get('planner_retry_authorized') or row.get('planner_revision_authorized') or row.get('planner_503_continuation_authorized') or row.get('planner_503_continuation_count',0) or row.get('planner_503_continuation_history'):return False,{'state':'held','reason':'not_rearmable'}
            history=row.get('planner_revision_history',{});count=int(row.get('planner_attempt_count',0));stamp=row.get('planner_attempt_finished_at')
            if count!=3 or row.get('planner_revision_attempt_count')!=1 or row.get('planner_protocol_revision')!=protocol or history.get('legacy_attempt_count')!=2 or history.get('new_protocol')!=protocol or row.get('visual_input_error')!='planner_provider_503' or type(stamp) not in (int,float) or stamp<=0:return False,{'state':'held','reason':'not_rearmable'}
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False,{'state':'held','reason':'shared_worker_active'}
            earliest=max(float(stamp)+PLANNER_REARM_COOLDOWN,float(doc.get('visual_planner_next_allowed',0)))
            if self.clock()<earliest:return False,{'state':'held','reason':'cooldown','cooldown_until':earliest}
            row['planner_503_continuation_history']={'previous_attempt_count':count,'previous_failure':'planner_provider_503','previous_finished_at':stamp,'protocol':protocol,'authorized_at':self.clock()}
            row.update(planner_503_continuation_authorized=protocol,planner_503_continuation_count=0,updated=self.clock())
            return True,{'state':'continuation_rearmed','chapter':ch,'attempt_count':count}
        return self.ledger.mutate(op)
    def rearm_evidence_revision(self,ch,version,center,*,provider_ready=False,plan_absent_verified=False,protocol=None):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION
        from hosted_batch_recovery import readiness_probe_active
        if provider_ready is not True or plan_absent_verified is not True or protocol!=EVIDENCE_PROTOCOL_REVISION or type(center) is not int or not center<ch<=center+7:return {'state':'held','reason':'evidence_revision_not_confirmed'}
        def op(doc):
            if doc.get("forward_plan_stage"):return False,{"state":"held","reason":"forward_metadata_stage_active"}
            row=_jobs(doc).get(_key(ch,version,explicit=True));now=self.clock()
            if not row or self.store.progress().get('current')!=str(center) or not self.eligible(row) or self.already_approved(ch,version) or self.store.catalog()['chapters'].get(str(ch),{}).get('version')!=version:return False,{'state':'held','reason':'focus_or_version_changed'}
            if row.get('state')!='queued' or row.get('done')!=0 or row.get('phase')=='planning_visual_evidence' or row.get('semantic_bound') or row.get('planner_attempt_count')!=2 or row.get('planner_protocol_revision')!=PLANNER_PROTOCOL_REVISION or row.get('visual_input_error')!='planner_validation_evidence' or row.get('planner_evidence_revision_history') or row.get('planner_evidence_revision_authorized') or row.get('planner_revision_attempt_count') or row.get('planner_revision_history') or row.get('planner_503_continuation_count') or row.get('planner_503_continuation_history'):return False,{'state':'held','reason':'not_eligible'}
            if any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized')) or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc) or any(r.get('phase')=='planning_visual_evidence' for r in _jobs(doc).values()) or readiness_probe_active(doc,now):return False,{'state':'held','reason':'shared_worker_active'}
            stamp=row.get('planner_attempt_finished_at')
            if type(stamp) not in (int,float) or stamp<=0:return False,{'state':'held','reason':'prior_failure_unconfirmed'}
            earliest=max(stamp+PLANNER_REARM_COOLDOWN,float(doc.get('visual_planner_next_allowed',0)),float(doc.get('speaker_review_next_allowed',0)))
            if now<earliest:return False,{'state':'held','reason':'cooldown','cooldown_until':earliest}
            row['planner_evidence_revision_history']={'previous_attempt_count':2,'previous_protocol':PLANNER_PROTOCOL_REVISION,'previous_failure':'planner_validation_evidence','previous_finished_at':stamp,'new_protocol':protocol,'center':center,'authorized_at':now}
            row.update(planner_evidence_revision_authorized=protocol,planner_evidence_revision_count=0,updated=now)
            return True,{'state':'evidence_revision_rearmed','chapter':ch,'attempt_count':2}
        return self.ledger.mutate(op)
    def authorize_groq_visual(self,ch,version,center,*,free_confirmed=False,plan_absent_verified=False):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        from hosted_groq_review import MODEL,VISUAL_PROTOCOL
        from hosted_batch_recovery import readiness_probe_active,latest_failure
        if free_confirmed is not True or plan_absent_verified is not True or type(center) is not int or not center<ch<=center+7:return {'state':'held','reason':'scope_unconfirmed'}
        def op(doc):
            if doc.get("forward_plan_stage"):return False,{"state":"held","reason":"forward_metadata_stage_active"}
            row=_jobs(doc).get(_key(ch,version,explicit=True));now=self.clock()
            if not row or self.store.progress().get('current')!=str(center) or not self.eligible(row) or self.already_approved(ch,version) or self.store.catalog()['chapters'].get(str(ch),{}).get('version')!=version:return False,{'state':'held','reason':'focus_or_version_changed'}
            if row.get('state')!='queued' or row.get('done')!=0 or row.get('scene_mode')!='pending_semantic' or row.get('phase')=='planning_visual_evidence' or row.get('groq_visual') or row.get('planner_attempt_count')!=4 or row.get('planner_503_continuation_count')!=1 or row.get('planner_revision_attempt_count')!=1 or row.get('planner_protocol_revision')!=PLANNER_PROTOCOL_REVISION or row.get('visual_input_error')!='planner_provider_503':return False,{'state':'held','reason':'not_eligible'}
            revised=row.get('planner_revision_history',{});continued=row.get('planner_503_continuation_history',{})
            if revised.get('legacy_attempt_count')!=2 or revised.get('new_protocol')!=PLANNER_PROTOCOL_REVISION or continued.get('previous_attempt_count')!=3 or continued.get('previous_failure')!='planner_provider_503' or continued.get('protocol')!=PLANNER_PROTOCOL_REVISION:return False,{'state':'held','reason':'legacy_history_unconfirmed'}
            if row.get('planner_retry_authorized') or row.get('planner_revision_authorized') or row.get('planner_503_continuation_authorized') or row.get('planner_evidence_revision_authorized') or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc) or any(r.get('phase')=='planning_visual_evidence' or r.get('planner_evidence_revision_authorized') or r.get('planner_revision_authorized') or r.get('planner_503_continuation_authorized') or r.get('planner_retry_authorized') for r in _jobs(doc).values()) or readiness_probe_active(doc,now):return False,{'state':'held','reason':'shared_worker_active'}
            if type(row.get('planner_attempt_finished_at')) not in (int,float) or row['planner_attempt_finished_at']<=0:return False,{'state':'held','reason':'prior_failure_unconfirmed'}
            latest,latest_code=latest_failure(doc)
            if latest>=row['planner_attempt_finished_at'] and latest_code!='planner_provider_503':return False,{'state':'held','reason':'later_provider_failure_unconfirmed'}
            if now<max(float(row['planner_attempt_finished_at'])+PLANNER_REARM_COOLDOWN,float(doc.get('visual_planner_next_allowed',0)),float(doc.get('speaker_review_next_allowed',0))) or doc.get('groq_usage',{}).get('hold'):return False,{'state':'held','reason':'cooldown_or_groq_hold'}
            row['groq_visual']={'status':'authorized','center':center,'model':MODEL,'protocol':VISUAL_PROTOCOL,'authorized_at':now,'gemini_failed_at':row['planner_attempt_finished_at'],'gemini_attempt_count':4}
            return True,{'state':'groq_authorized','chapter':ch,'gemini_attempt_count':4}
        return self.ledger.mutate(op)
    def finish_groq_visual(self,row,status,code=None):
        from hosted_groq_review import record_failure
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True));grant=old.get('groq_visual',{}) if old else {}
            if not old or old['job']!=row['job'] or grant.get('status') not in ('authorized','running'):return False,None
            grant.update(status=status,finished_at=self.clock())
            if code:grant['failure_code']=code;record_failure(doc,code,self.clock())
            return True,None
        return self.ledger.mutate(op)
    def owner_import_conditions(self,ch,version,center,doc):
        from hosted_forward_owner_plan import FORWARD,conditions
        if ch in FORWARD:return conditions(self,ch,version,center,doc)
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        from hosted_batch_recovery import readiness_probe_active
        row=_jobs(doc).get(_key(ch,version,explicit=True)) or {}
        groq=row.get('groq_visual',{});hold=doc.get('groq_usage',{}).get('hold',{});revised=row.get('planner_revision_history',{});continued=row.get('planner_503_continuation_history',{})
        def checked(fn):
            try:return bool(fn())
            except (ArchiveError,ArtError,ValueError,TypeError,KeyError,OSError):return False
        return {
            'focus_matches_persisted_progress':checked(lambda:ch==296 and type(center) is int and center<ch<=center+7 and self.store.progress().get('current')==str(center)),
            'current_verified_rendition':checked(lambda:bool(row) and self.eligible(row) and (current:=self.store.catalog()['chapters'].get(str(ch),{})).get('version')==version and current.get('archive',{}).get('state')=='verified'),
            'queued_unstarted_no_candidates':bool(row) and row.get('state')=='queued' and row.get('done')==0 and not row.get('semantic_bound') and row.get('scene_mode')=='pending_semantic' and not row.get('owner_plan_import') and not row.get('candidate_batches') and not row.get('candidate_plan_hash'),
            'gemini_exhausted_503':row.get('phase')!='planning_visual_evidence' and row.get('planner_attempt_count')==4 and row.get('planner_503_continuation_count')==1 and row.get('planner_revision_attempt_count')==1 and row.get('planner_protocol_revision')==PLANNER_PROTOCOL_REVISION and row.get('visual_input_error')=='planner_provider_503' and bool(row.get('planner_attempt_finished_at')),
            'groq_failed_denial':groq.get('status')=='failed' and groq.get('failure_code')=='groq_provider_denied' and hold.get('code')=='groq_provider_denied',
            'gemini_revision_history_verified':revised.get('legacy_attempt_count')==2 and revised.get('new_protocol')==PLANNER_PROTOCOL_REVISION and continued.get('previous_attempt_count')==3 and continued.get('previous_failure')=='planner_provider_503' and continued.get('protocol')==PLANNER_PROTOCOL_REVISION,
            'shared_worker_idle':not any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized')) and not any(r.get('state')=='running' for r in doc['jobs'].values()) and not active_art(doc) and not any(r.get('phase')=='planning_visual_evidence' for r in _jobs(doc).values()) and not readiness_probe_active(doc,self.clock()),
            'no_gpu_hold':not bool(gpu_hold(doc)),
            'no_approved_art':checked(lambda:not self.already_approved(ch,version)),
        }
    def owner_import_row(self,ch,version,center,doc):
        if not all(self.owner_import_conditions(ch,version,center,doc).values()):return None
        return _jobs(doc).get(_key(ch,version,explicit=True))
    def reserve_owner_plan_import(self,row,center,plan_hash,*,verified_cue_count):
        def op(doc):
            old=self.owner_import_row(row['chapter'],row['version'],center,doc)
            if not old or any(old[k]!=row[k] for k in ('job','art_revision','cue_hash')) or type(verified_cue_count) is not int or not 1<=verified_cue_count<=301 or row.get('cue_count')!=verified_cue_count or ('cue_count' in old and (type(old['cue_count']) is not int or old['cue_count']!=verified_cue_count)):return False,False
            # Only the verified import path may fill the missing legacy metadata field.
            old.setdefault('cue_count',verified_cue_count)
            from hosted_forward_owner_plan import FORWARD,MODE,INDEPENDENT_298_MODE,POLICY,admission_mode,independent_298_receipt,independent_298_prior,independent_gpu_evidence,prior_stage_proof
            if row['chapter'] in FORWARD:
                if verified_cue_count!=FORWARD[row['chapter']][1]:return False,False
                mode=admission_mode(self,row['chapter'],row['version'],center,doc,old)
                if mode not in (MODE,INDEPENDENT_298_MODE):return False,False
                independent=mode==INDEPENDENT_298_MODE
                proof=independent_298_prior(self,doc) if independent else prior_stage_proof(self,doc)
                receipt=independent_298_receipt(old) if independent else None
                if proof is None or independent and (receipt is None or receipt!=independent_298_receipt(row)):return False,False
                old['owner_plan_import']={'state':'reserved','mode':mode,'scene_review_policy':POLICY,'center':center,'plan_sha256':plan_hash,'prior_error':old['visual_input_error'],'prior_groq_error':old.get('groq_visual',{}).get('failure_code'),'prior_gpu_hold':gpu_hold(doc),'prior_provider_attempt_count':old.get('planner_attempt_count',1 if independent else None),'prior_296_stage_proof':proof,'at':self.clock()}
                if independent:old['owner_plan_import'].update(historical_planner_receipt=receipt,prior_gpu_evidence=independent_gpu_evidence(doc,self.clock()))
                doc['forward_plan_stage']={'chapter':row['chapter'],'version':row['version'],'job':row['job'],'plan_sha256':plan_hash,'at':self.clock()}
            else:old['owner_plan_import']={'state':'reserved','center':center,'plan_sha256':plan_hash,'prior_error':'planner_provider_503','prior_groq_error':'groq_provider_denied','at':self.clock()}
            return True,True
        return self.ledger.mutate(op)
    def finish_owner_plan_import(self,row,plan_hash,*,complete):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True));record=old.get('owner_plan_import',{}) if old else {}
            if not old or old['job']!=row['job'] or record.get('state')!='reserved' or record.get('plan_sha256')!=plan_hash:return False,False
            from hosted_forward_owner_plan import MODE,INDEPENDENT_298_MODE,conditions,fence_matches
            if record.get('mode') in (MODE,INDEPENDENT_298_MODE):
                if not fence_matches(doc,row,plan_hash):return False,False
                if complete and (not all(conditions(self,row['chapter'],row['version'],record['center'],doc,reserved=True).values()) or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash')) or old.get('planner_attempt_count',1 if record.get('mode')==INDEPENDENT_298_MODE else None)!=record.get('prior_provider_attempt_count')):return False,False
                # Synchronous stage completion/failure is fenced. A crashed
                # reservation remains durable and cannot auto-expire/retry.
                doc.pop('forward_plan_stage')
            record['state']='complete' if complete else 'storage_uncertain';record['finished_at']=self.clock()
            return True,True
        return self.ledger.mutate(op)
    def _supersession_mode(self,doc,row):
        # Repair only metadata after the exact formal account quota refusal.
        # This is not a retry grant; failed state and the durable GPU hold remain.
        hold=gpu_hold(doc)
        if row.get('state')=='queued' and not hold:return 'queued_unstarted'
        saved=doc.get('gpu_hold')
        if (row.get('state')=='failed' and row.get('phase')=='candidate_retry_required' and not row.get('claim')
            and row.get('planner_attempt_count')==4 and row.get('planner_revision_attempt_count')==1
            and row.get('planner_503_continuation_count')==1
            and not any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized'))
            and row.get('groq_visual',{}).get('status')=='failed'
            and row.get('groq_visual',{}).get('failure_code')=='groq_provider_denied'
            and row.get('visual_input_error') in (None,'planner_provider_503')
            and row.get('planner_503_continuation_history',{}).get('previous_failure')=='planner_provider_503'
            and isinstance(saved,dict) and hold==saved and hold.get('code')=='colab_allocate_failed_precondition'
            and hold.get('provider_status')=='FAILED_PRECONDITION' and hold.get('provider_reason')=='QUOTA_EXCEEDED_USAGE_TIME'
            and float(hold.get('at',0))<=float(row.get('updated',0))):
            return 'failed_quota_metadata_only'
        return None
    def _supersede_row(self,doc,ch,version,center,old_hash,old_revision):
        row=_jobs(doc).get(_key(ch,version,explicit=True));current=self.store.catalog()['chapters'].get(str(ch),{})
        if ch!=296 or type(center) is not int or not center<ch<=center+7 or self.store.progress().get('current')!=str(center) or not row or not self.eligible(row) or current.get('version')!=version or current.get('archive',{}).get('state')!='verified':return None
        receipt=row.get('owner_plan_import',{})
        if receipt.get('state')!='complete' or receipt.get('prior_error')!='planner_provider_503' or receipt.get('prior_groq_error')!='groq_provider_denied' or receipt.get('plan_sha256')!=old_hash or receipt.get('scene_review_policy')=='all_grounded_scene_changes_v1' or row.get('art_revision')!=old_revision or row.get('done')!=0 or row.get('candidate_batches') or row.get('candidate_plan_hash') or self.already_approved(ch,version):return None
        mode=self._supersession_mode(doc,row)
        if not mode or active_art(doc) or any(r.get('state')=='running' for r in doc['jobs'].values()) or any(r.get('phase')=='planning_visual_evidence' for r in _jobs(doc).values()):return None
        from hosted_batch_recovery import readiness_probe_active
        if readiness_probe_active(doc,self.clock()):return None
        record=row.get('owner_plan_supersession',{})
        if record and (record.get('mode')!=mode or record.get('gpu_hold')!=gpu_hold(doc)):return None
        return row
    def hold_owner_plan(self,ch,version,center,old_hash,old_revision):
        def op(doc):
            row=self._supersede_row(doc,ch,version,center,old_hash,old_revision)
            if not row or row.get('owner_plan_supersession'):return False,{'state':'held','reason':'not_eligible_or_already_held'}
            row['owner_plan_supersession']={'status':'held','center':center,'old_hash':old_hash,'old_revision':old_revision,'mode':self._supersession_mode(doc,row),'gpu_hold':gpu_hold(doc),'at':self.clock()}
            return True,{'state':'old_draft_held','chapter':ch}
        return self.ledger.mutate(op)
    def reserve_owner_supersession(self,row,center,old_hash,old_oid,new_hash,new_revision,old_scene_count,new_scene_count):
        def op(doc):
            old=self._supersede_row(doc,row['chapter'],row['version'],center,old_hash,row['art_revision'])
            hold=old.get('owner_plan_supersession',{}) if old else {}
            if not old or old['job']!=row['job'] or old['cue_hash']!=row['cue_hash'] or hold.get('status')!='held' or hold.get('old_hash')!=old_hash or hold.get('center')!=center or not 1<=old_scene_count<new_scene_count<=120:return False,False
            hold.update(status='reserved',old_plan_id=old_oid,new_hash=new_hash,new_revision=new_revision,old_scene_count=old_scene_count,new_scene_count=new_scene_count,reserved_at=self.clock())
            return True,True
        return self.ledger.mutate(op)
    def finish_owner_supersession(self,row,center,old_hash,new_hash,new_revision,*,complete):
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True));hold=old.get('owner_plan_supersession',{}) if old else {}
            if not old or old['job']!=row['job'] or hold.get('status')!='reserved' or hold.get('old_hash')!=old_hash or hold.get('new_hash')!=new_hash or hold.get('new_revision')!=new_revision:return False,False
            if not complete:
                hold.update(status='storage_uncertain',finished_at=self.clock());return True,True
            if self._supersede_row(doc,row['chapter'],row['version'],center,old_hash,row['art_revision']) is None:return False,False
            # Preserve the original encrypted plan object and exact prior receipt forever; only update the index pointer/revision.
            old['owner_plan_import_history']=[{'receipt':dict(old['owner_plan_import']),'art_revision':old['art_revision'],'plan_id':hold['old_plan_id'],'scene_count':hold['old_scene_count'],'prior_state':old['state'],'prior_phase':old['phase'],'prior_scenes':old.get('scenes',[]),'prior_total':old.get('total',0),'prior_semantic_bound':old.get('semantic_bound',False)}]
            receipt=dict(old['owner_plan_import']);receipt.update(plan_sha256=new_hash,scene_review_policy='all_grounded_scene_changes_v1',finished_at=self.clock())
            old.update(owner_plan_import=receipt,art_revision=new_revision,scenes=[],total=0,done=0,scene_mode='pending_semantic',semantic_bound=False,phase=old['phase'] if hold['mode']=='failed_quota_metadata_only' else 'waiting_approved_visual_inputs',updated=self.clock())
            hold.update(status='complete',finished_at=self.clock())
            return True,True
        return self.ledger.mutate(op)
    def planner_cooldown(self):
        from hosted_batch_recovery import readiness_probe_active
        doc=self.ledger.read()[0];return readiness_probe_active(doc,self.clock()) or self.clock()<float(doc.get("visual_planner_next_allowed",0))
    def reserve_planner(self,row,*,protocol=None):
        # CAS one initial attempt plus at most one owner-approved rearm. No elapsed-only retries.
        def op(doc):
            old=_jobs(doc).get(_key(row['chapter'],row['version'],explicit=True))
            if doc.get('forward_plan_stage') or not old or old.get('owner_plan_import') or old['job']!=row['job'] or old['state']!='queued' or not self.eligible(old):return False,False
            count=int(old.get('planner_attempt_count',1 if old.get('planner_attempted') else 0))
            from hosted_visual_planner import PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,RANGE_PROTOCOL_REVISION,range_enabled
            selected=protocol or PLANNER_PROTOCOL_REVISION
            if selected not in (PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,RANGE_PROTOCOL_REVISION):return False,False
            if selected==RANGE_PROTOCOL_REVISION and (count!=0 or old.get('planner_attempted') or old.get('planner_protocol_revision') not in (None,RANGE_PROTOCOL_REVISION) or not range_enabled()):return False,False
            if old.get('planner_protocol_revision')==RANGE_PROTOCOL_REVISION and count:return False,False
            evidence=old.get('planner_evidence_revision_history',{})
            evidence_grant=count==2 and old.get('planner_evidence_revision_authorized')==EVIDENCE_PROTOCOL_REVISION and selected==EVIDENCE_PROTOCOL_REVISION and old.get('planner_evidence_revision_count',0)==0 and evidence.get('previous_attempt_count')==2 and evidence.get('previous_protocol')==PLANNER_PROTOCOL_REVISION and evidence.get('previous_failure')=='planner_validation_evidence' and evidence.get('new_protocol')==EVIDENCE_PROTOCOL_REVISION and self.store.progress().get('current')==str(evidence.get('center'))
            revision_grant=count==2 and old.get('planner_revision_authorized')==PLANNER_PROTOCOL_REVISION and old.get('planner_revision_attempt_count',0)==0
            continuation=old.get('planner_503_continuation_history',{})
            continuation_grant=count==3 and old.get('planner_503_continuation_authorized')==PLANNER_PROTOCOL_REVISION and old.get('planner_503_continuation_count',0)==0 and old.get('planner_revision_attempt_count')==1 and old.get('planner_protocol_revision')==PLANNER_PROTOCOL_REVISION and continuation.get('previous_attempt_count')==3 and continuation.get('previous_failure')=='planner_provider_503' and continuation.get('protocol')==PLANNER_PROTOCOL_REVISION
            if not revision_grant and not continuation_grant and not evidence_grant and (count>=2 or (count and not (old.get('planner_retry_authorized') is True and old.get('planner_rearm_reason') in PLANNER_REARM_CODES))):return False,False
            from hosted_batch_recovery import readiness_probe_active
            if readiness_probe_active(doc,self.clock()) or self.clock()<float(doc.get('visual_planner_next_allowed',0)):return False,False
            if continuation_grant and self.clock()<float(continuation.get('previous_finished_at',self.clock()))+PLANNER_REARM_COOLDOWN:return False,False
            if (revision_grant or continuation_grant) and selected!=PLANNER_PROTOCOL_REVISION:return False,False
            if evidence_grant and self.clock()<max(float(evidence.get('previous_finished_at',self.clock()))+PLANNER_REARM_COOLDOWN,float(doc.get('speaker_review_next_allowed',0))):return False,False
            if count==1 and old.get('planner_protocol_revision') in (PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION) and selected!=old['planner_protocol_revision']:return False,False
            old.update(planner_attempted=True,planner_attempt_count=count+1,planner_protocol_revision=selected,planner_attempt_started_at=self.clock(),phase='planning_visual_evidence',visual_input_error='planner_attempt_reserved',updated=self.clock())
            if revision_grant:
                old['planner_revision_attempt_count']=1;old['planner_protocol_revision']=PLANNER_PROTOCOL_REVISION;old.pop('planner_revision_authorized',None)
            if evidence_grant:
                old['planner_evidence_revision_count']=1;old.pop('planner_evidence_revision_authorized',None)
            if continuation_grant:
                old['planner_503_continuation_count']=1;old.pop('planner_503_continuation_authorized',None)
            old.pop('planner_retry_authorized',None);old.pop('planner_rearm_reason',None);old.pop('planner_attempt_finished_at',None)
            return True,True
        return self.ledger.mutate(op)
    def audio_pending(self,chapter=None):
        return any(r.get('state')=='running' or (r.get('state')=='queued' and self.eligible(r) and (chapter is None or int(r.get('chapter',0))<=chapter)) for r in self.ledger.read()[0]['jobs'].values())
    def wait_for_inputs(self,row,phase="waiting_approved_visual_inputs",*,code=None):
        if phase not in ("waiting_approved_visual_inputs","waiting_approved_references","waiting_free_gpu"):raise ArtError("Invalid visual wait phase")
        if code is not None and code not in CODES:raise ArtError('Invalid visual diagnostic')
        def op(doc):
            old=_jobs(doc).get(_key(row["chapter"],row["version"],explicit=True))
            if not old or old["job"]!=row["job"] or old["state"]!="queued" or owner_review_hold(old) or old.get("art_revision")!=row.get("art_revision"):return False,None
            prior=old.get('visual_input_error')
            # Preserve the last known provider failure on repeated polls, and never infer a retry.
            selected=prior if code in ('planner_attempt_reserved','planner_attempt_already_used') and prior in PROVIDER_CODES|{'visual_references_unapproved','visual_plan_storage_failure','visual_plan_invalid'} else code
            if old["phase"]==phase and prior==selected:return False,None
            old["phase"]=phase
            if selected:old['visual_input_error']=selected
            else:old.pop('visual_input_error',None)
            old['updated']=self.clock()
            if old.get('planner_attempted') and code not in (None,'planner_attempt_reserved','planner_attempt_already_used','planner_cooldown') and 'planner_attempt_finished_at' not in old:
                old['planner_attempt_finished_at']=self.clock()
                if code in ('planner_provider_429','planner_provider_503','planner_provider_denied','planner_provider_unavailable','planner_transport_failure','planner_response_invalid','planner_attempt_failed'):
                    from hosted_batch_recovery import record_gemini_failure
                    record_gemini_failure(doc,self.clock(),code)
                if code in ('planner_provider_429','planner_provider_503'):doc['visual_planner_next_allowed']=max(float(doc.get('visual_planner_next_allowed',0)),self.clock()+PLANNER_REARM_COOLDOWN)
            return True,dict(old)
        return self.ledger.mutate(op)
    def claim(self,*,free_confirmed,idle_confirmed,job=None,expected_revision=None):
        """Worker checks actual official free eligibility and empty runtime list immediately before CAS; no stale automatic takeover."""
        if free_confirmed is not True or idle_confirmed is not True:return None
        current=self.store.catalog()['chapters']
        def op(doc):
            if doc.get('forward_plan_stage') or gpu_hold(doc) or any(r.get('state')=='running' for r in doc['jobs'].values()) or active_art(doc):return False,None
            queued_audio=[int(r['chapter']) for r in doc['jobs'].values() if r.get('state')=='queued' and self.eligible(r)]
            earliest_audio=min(queued_audio) if queued_audio else None
            held=[int(r['chapter']) for r in _jobs(doc).values() if owner_review_hold(r) and not r.get('alternate_intake') and self.eligible(r)]
            if held:earliest_audio=min([min(held)]+([earliest_audio] if earliest_audio is not None else []))
            eligible=sorted(
                (
                    r for r in _jobs(doc).values()
                    if r['state']=='queued'
                    and not owner_review_hold(r)
                    and not self.forward_priority_blocked(doc,r)
                    and self.eligible(r)
                    and r.get('scene_mode')!='pending_semantic'
                    and r.get('phase') not in ('waiting_approved_visual_inputs','waiting_approved_references')
                    and (job is None or job==r['job'])
                    and (expected_revision is None or expected_revision==r.get('art_revision'))
                    and int(r.get('total',0))>0
                    and current.get(str(r['chapter']),{}).get('version')==r['version']
                    and (earliest_audio is None or int(r['chapter'])<earliest_audio)
                ),
                key=lambda r:(r['chapter'],r['updated']),
            )
            if not eligible:return False,None
            row=eligible[0];row.update(state='running',phase='planning_and_rendering_candidates',claim=uuid.uuid4().hex,updated=self.clock());return True,dict(row)
        return self.ledger.mutate(op)
    def claim_free_colab(self,job=None,expected_revision=None):
        """Approved worker entry point; check current official account eligibility and runtime list."""
        from hosted_colab_client import eligible_t4,call
        if gpu_hold(self.ledger.read()[0]):return None
        if not eligible_t4() or call('list_runtimes',{}).get('runtimes')!=[]:return None
        return self.claim(free_confirmed=True,idle_confirmed=True,job=job,expected_revision=expected_revision)
    def recover_after_verified_idle(self,row):
        """Explicit recovery for an interrupted worker. Must verify known runtime is gone first; never terminate one."""
        from hosted_colab_client import call
        if call('list_runtimes',{}).get('runtimes')!=[]:raise ArtError('Runtime still active or idle unconfirmed; no recovery')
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
    def reserve_candidate_upload(self,row,pending):
        """Durable exact upload ID precedes every single-scene private upload."""
        r=pending['receipt']
        from services.private_archive import _id
        _id(r['id'])
        if r['end']!=r['start']+1 or any(not re.fullmatch('[0-9a-f]{64}',r[k]) for k in ('sha256','plan_hash','request_hash')) or not 1<=r['bytes']<=64*1024*1024:raise ArtError('Invalid single-scene reservation')
        def act(old):
            if old.get('candidate_upload'):raise ArtError('Candidate upload already reserved')
            if old.get('candidate_plan_hash',r['plan_hash'])!=r['plan_hash']:raise ArtError('Candidate plan changed')
            i=r['start'];name=pending['scene'];repair=pending['repair']
            if type(i) is not int or not 0<=i<old['total'] or old['scenes'][i]['id']!=name:raise ArtError('Wrong reserved scene')
            if repair:
                if old.get('repair_pending',{}).get(name)!=repair:raise ArtError('Wrong repair revision')
            elif i!=old['done']:raise ArtError('Wrong checkpoint coverage')
            old['candidate_upload']=pending;old['candidate_plan_hash']=r['plan_hash'];return dict(old)
        return self._change(row,act)
    def clear_missing_candidate_upload(self,row,pending):
        """Only caller's verified ArchiveMissing allows re-rendering an uncommitted scene."""
        def act(old):
            if old.get('candidate_upload')!=pending:raise ArtError('Candidate reservation changed')
            old.pop('candidate_upload');return dict(old)
        return self._change(row,act)
    def commit_candidate_upload(self,row,pending):
        """Caller has read back and verified the exact reserved object."""
        def act(old):
            if old.get('candidate_upload')!=pending:raise ArtError('Candidate reservation changed')
            r=pending['receipt'];name=pending['scene'];repair=pending['repair']
            if repair:
                if old.get('repair_pending',{}).get(name)!=repair:raise ArtError('Wrong repair revision')
                old.setdefault('candidate_repairs',{})[name]={'attempt':repair,'receipt':r}
                old['repair_pending'].pop(name)
            else:
                if r['start']!=old['done']:raise ArtError('Candidate checkpoint coverage changed')
                old.setdefault('candidate_batches',[]).append(r);old['done']=r['end']
            old.pop('candidate_upload');old.update(phase='verified_candidate_batch',updated=self.clock());return dict(old)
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
            if old['done']!=old['total'] or old.get('repair_pending') or old.get('candidate_upload'):raise ArtError('Candidate set is incomplete')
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

def configured_queue(ledger,store,window=None):
    index_id=os.environ.get('MOUNT_HUA_ART_CATALOG_ID')
    if not index_id or os.environ.get('MOUNT_HUA_FUTURE_ART_QUEUE','1')!='1':return None
    def approved():
        from hosted_art_vault import _index
        from hosted_catalog import decode
        blob,_=ledger.transport.read(index_id)
        return _index(decode('art-index-v1',blob,ledger.key))['chapters']
    return ArtQueue(ledger,store,approved_art=approved,window=window)
