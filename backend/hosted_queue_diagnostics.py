"""Owner-only read-only work metadata, never opens source/media or wakes a worker."""
import re
from collections import Counter
from hosted_catalog import decode
from hosted_gpu_hold import gpu_hold
from hosted_visual_diagnostics import CODES
from services.private_archive import _id,ArchiveMissing

_STATES={'queued','running','failed','complete','review_required'}
_ATTEMPTS={'reserved','complete','unavailable','rearmed'}
_AUDIO_PHASES={'queued','auto_retry_queued','checking_source','speaker_review','speaker_review_cooldown','speaker_review_rearmed','speaker_attribution_review_required','cast_review_required','speaker_review_shadow_fallback','speaker_review_verified','cast_review_shadow_fallback','source_plan_verified','verified_in_drive','already_archived','recovered_after_idle_runtime'}
_ART_PHASES={'awaiting_semantic_scene_plan','planning_visual_evidence','waiting_approved_visual_inputs','waiting_approved_references','waiting_free_gpu','waiting_approved_worker','planning_and_rendering_candidates','verified_candidate_batch','candidate_retry_required','awaiting_visual_QA','approved_in_drive'}

def _count(rows,key,allowed):
    return dict(sorted(Counter(r.get(key) if isinstance(r,dict) and isinstance(r.get(key),str) and r.get(key) in allowed else 'unknown' for r in rows).items()))

def _chapter(row):
    val=row.get('chapter')
    return val if type(val) is int and 1<=val<=999999 else None

def _valid_ref(record):
    try:_id(record.get('id'))
    except Exception:return False
    return (isinstance(record.get('revision'),str) and bool(re.fullmatch('[0-9a-f]{32}',record['revision'])) and isinstance(record.get('sha256'),str) and bool(re.fullmatch('[0-9a-f]{64}',record['sha256'])))

def _visual_metadata(inputs,art_rows):
    """Return counts only. Never read associated plan/reference objects or cue text."""
    if inputs is None:return {'state':'worker_unconfigured'},{}
    summary={'planner_configured':inputs.planner is not None,'model_revisions_valid':inputs.model_valid is True}
    if not inputs.index:return {**summary,'state':'index_missing'},{}
    try:_id(inputs.index)
    except Exception:return {**summary,'state':'index_invalid'},{}
    try:blob,_=inputs.metadata.read(inputs.index)
    except ArchiveMissing:return {**summary,'state':'index_missing'},{}
    except Exception:return {**summary,'state':'index_unavailable'},{}
    try:
        idx=decode('visual-inputs-v1',blob,inputs.key)
        if not isinstance(idx,dict) or idx.get('schema')!=1 or not isinstance(idx.get('refs'),dict) or not isinstance(idx.get('plans',{}),dict) or any(not isinstance(r,dict) for r in idx['refs'].values()):raise ValueError()
    except Exception:return {**summary,'state':'index_invalid'},{}
    refs=idx['refs'];plans=idx.get('plans',{});approved=[r for r in refs.values() if r.get('approved') is True and r.get('original') is True]
    # Presence is not approval or integrity verification of a plan object. Never return IDs.
    presence={}
    for row in art_rows:
        chapter=_chapter(row);version=row.get('version')
        if chapter is not None and isinstance(version,str) and re.fullmatch('[0-9a-f]{32}',version):presence[(chapter,version)]=bool(plans.get(f'{chapter}:{version}'))
    return {**summary,'state':'index_available','reference_records':len(refs),'approved_original_reference_records':len(approved),'well_formed_approved_reference_records':sum(_valid_ref(r) for r in approved),'indexed_plans':len(plans),'plan_presence_only':True},presence

def summarize(broker):
    doc=broker.ledger.read()[0]
    audio=list(doc['jobs'].values());art=list(doc.get('art_jobs',{}).values());attempts=list(doc.get('speaker_attempts',{}).values())
    visual=getattr(getattr(broker,'visual_worker',None),'inputs',None)
    summary,presence=_visual_metadata(visual,art)
    art_public=[];audio_public=[];speaker_public=[]
    for row in art:
        chapter=_chapter(row)
        if chapter is None:continue
        state=row.get('state');phase=row.get('phase');entry={'chapter':chapter,'state':state if state in _STATES else 'unknown','phase':phase if phase in _ART_PHASES else 'other','planner_attempted':row.get('planner_attempted') is True,'planner_attempt_count':int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0)),'planner_retry_authorized':row.get('planner_retry_authorized') is True,'candidate_batches':len(row.get('candidate_batches',[])) if isinstance(row.get('candidate_batches',[]),list) else 0}
        if row.get('visual_input_error') in CODES:entry['visual_input_error']=row['visual_input_error']
        if (chapter,row.get('version')) in presence:entry['indexed_plan_present']=presence[(chapter,row['version'])]
        art_public.append(entry)
    for row in audio:
        chapter=_chapter(row)
        if chapter is None:continue
        state=row.get('state');phase=row.get('phase');audio_public.append({'chapter':chapter,'state':state if state in _STATES else 'unknown','phase':phase if phase in _AUDIO_PHASES else 'other'})
    for row in attempts:
        chapter=_chapter(row);status=row.get('status')
        if chapter is not None and status in _ATTEMPTS:speaker_public.append({'chapter':chapter,'status':status})
    return {'gpu_hold':gpu_hold(doc),'audio_counts':_count(audio,'state',_STATES),'art_counts':_count(art,'state',_STATES),'speaker_attempt_counts':_count(attempts,'status',_ATTEMPTS),'speaker_reviewer_configured':getattr(broker,'reviewer',None) is not None,'visual_registry':summary,'audio_jobs':sorted(audio_public,key=lambda r:r['chapter']),'art_jobs':sorted(art_public,key=lambda r:r['chapter']),'speaker_attempts':sorted(speaker_public,key=lambda r:r['chapter'])}
