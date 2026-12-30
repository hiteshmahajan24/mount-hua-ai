"""One exact owner-native replacement after a genuinely QA-rejected CF repair.
Not an alternate provider retry, quota or GPU hold clearance.
"""
import re
from hosted_visual_worker import canonical,digest
from hosted_story_art import ArtError
from hosted_gpu_hold import gpu_hold
from hosted_cf_298_epoch import VERSION,MODE as EPOCH_MODE,legacy_digest
from hosted_cf_forward_chain import _prior_epoch,_settled
import hosted_cloudflare_image as cf

MODE='cf_rejected_quality_native_fallback_v1'
CF_REPAIR_MODE='cf_exact_epoch_quality_repair_v1'

def proof(doc,ch,v,row,scene,*,queued=False):
    """Exact successful CF correction and first rejected original preserved."""
    if ch!=298 or v!=VERSION or not isinstance(row,dict) or row.get('chapter')!=ch or row.get('version')!=v:return None
    try:
        u=doc['cloudflare_image_usage'];e=_prior_epoch(u)
        if not e or e.get('mode')!=EPOCH_MODE or e.get('chapter')!=ch or e.get('version')!=v or e.get('state')!='complete' or e.get('hold') or e.get('legacy_sha256')!=legacy_digest(u,e['day']) or not _settled(u,e['day']) or not cf.idle(doc) or any(row.get(k)!=e.get(k) for k in ('job','art_revision','cue_hash')) or row.get('candidate_plan_hash')!=e.get('plan_hash') or row.get('done')!=row.get('total') or row.get('total')!=e.get('total') or row.get('qa_publish_claim') or row.get('claim'):return None
        pos=next(i for i,x in enumerate(row['scenes']) if x['id']==scene);original=row['candidate_batches'][pos];previous=row['candidate_repairs'][scene];current=previous['receipt'];history=row['qa_rejected_history'][scene]
        if previous.get('attempt')!=1 or current.get('repair_attempt')!=1 or current.get('start')!=pos or current.get('end')!=pos+1 or len(history)!=(2 if queued else 1):return None
        first=history[0];record=first.get('quality_repair',{});identity=record.get('identity');a=u['attempts'].get(identity,{})
        if first.get('candidate')!=original or first.get('review',{}).get('decision')!='reject' or record.get('kind')!=CF_REPAIR_MODE or record.get('repair_attempt')!=1 or record.get('rejected_review_sha256')!=digest(canonical(first['review'])) or record.get('prior_receipt_sha256')!=digest(canonical(original)):return None
        if a.get('status')!='complete' or a.get('day')!=e['day'] or a.get('epoch')!=e['id'] or a.get('kind')!=CF_REPAIR_MODE or a.get('chapter')!=ch or a.get('version')!=v or a.get('scene')!=scene or a.get('art_revision')!=e['art_revision'] or a.get('model')!=cf.MODEL or a.get('repair_attempt')!=1 or any(a.get(k)!=record.get(k) for k in ('identity','run','prompt_sha256','references','rejected_review_sha256','prior_receipt_sha256')) or not a.get('dispatched_at') or current.get('origin',{}).get('provider')!='Cloudflare Workers AI' or current['origin'].get('model')!=cf.MODEL or current['origin'].get('generation_id')!='client-'+a['run'] or current.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256'):return None
        if sum(x.get('epoch')==e['id'] and x.get('scene')==scene and x.get('repair_attempt')==1 for x in u.get('attempts',{}).values())!=1:return None
        return {'epoch':e['id'],'job':row['job'],'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'cf_correction_receipt_sha256':digest(canonical(a)),'cf_candidate_receipt_sha256':digest(canonical(current)),'initial_rejection_sha256':digest(canonical(first))}
    except (ArtError,KeyError,ValueError,TypeError,AttributeError,StopIteration,IndexError):return None

def allowed(doc,ch,v,row,scene,run=None):
    """Only exact native staged attempt2. No arbitrary manual upload exemption."""
    if run is not None or ch!=298 or v!=VERSION:return False
    from hosted_native_complex_fallback import MODE as COMPLEX_MODE,allowed as complex_allowed
    stage=doc.get('forward_plan_stage') or {}
    if stage.get('kind')==COMPLEX_MODE:return complex_allowed(doc,ch,v,row,scene,run)
    from hosted_native_intake_batch import MODE as BATCH_MODE,allowed as batch_allowed
    if stage.get('kind')==BATCH_MODE:return batch_allowed(doc,ch,v,row,scene,run)
    if stage.get('kind')!=MODE or stage.get('chapter')!=ch or stage.get('version')!=v or stage.get('scene')!=scene or stage.get('attempt')!=2 or row.get('state')!='queued' or row.get('phase')!='waiting_approved_worker' or row.get('repair_pending')!={scene:2}:return False
    try:
        if gpu_hold(doc)!=stage.get('preserved_gpu_hold'):return False
        for r in doc.get('art_jobs',{}).values():
            if r.get('job')==row.get('job'):continue
            if r.get('state')=='running' or r.get('candidate_upload') or r.get('repair_pending') or r.get('qa_publish_claim') and r.get('state')!='complete':return False
        history=row['qa_rejected_history'][scene];last=history[-1];queue=last.get('manual_queue',{});old=last.get('review',{});prior=row['candidate_repairs'][scene]
        return bool(proof(doc,ch,v,row,scene,queued=True)==stage.get('cf_proof') and queue.get('mode')==MODE and queue.get('scene')==scene and queue.get('attempt')==2 and digest(canonical(queue))==stage.get('queue_sha256') and stage.get('reference_hashes')==queue.get('reference_hashes') and queue.get('review_sha256')==digest(canonical(old)) and old.get('decision')=='reject' and old.get('image_sha256')==queue.get('image_sha256') and last.get('candidate')==prior and not row.get('qa_scene_receipts',{}).get(scene) and (not row.get('candidate_upload') or row['candidate_upload'].get('scene')==scene and row['candidate_upload'].get('repair')==2))
    except (ArtError,KeyError,ValueError,TypeError,AttributeError,IndexError):return False

def validate_native_provenance(origin,info,stage):
    """Strict owner-vouched native generator and original ref identity.
    We cannot infer that refs were used from pixels; explicit provenance and
    actual independent QA remain necessary.
    """
    if not isinstance(origin,dict) or origin.get('provider')!='OpenAI ChatGPT' or origin.get('model')!='imagegen' or origin.get('reference_conditioned') is not True or not isinstance(origin.get('generation_id'),str) or not re.fullmatch(r'(?:native-sha256:[0-9a-f]{64}|exec-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',origin['generation_id']):raise ArtError('Exact native fallback provenance required')
    refs=info['identity']['references'];notes=origin.get('notes')
    if info['registry_sha256']!=stage.get('cf_proof',{}).get('registry_sha256') or refs!=stage.get('reference_hashes') or not isinstance(notes,str) or any(f'{name}:{sha}' not in notes for name,sha in refs.items()):raise ArtError('Exact native reference provenance changed')
