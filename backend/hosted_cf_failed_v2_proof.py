"""Read-only exact V2 pilot evidence for separately reviewed fallback.
Preserves actual CF sample outcomes after a later native replacement."""
import copy,re
from hosted_visual_worker import canonical,digest
from hosted_visual_qa import CHECKS,scene_fingerprint
from hosted_alt_candidate import request_for,verify_alternate
import hosted_cloudflare_image as cf
OLD_SAMPLES={'scene-007':'approve','scene-020':'reject','scene-042':'reject'}
def held(code='cf_v3_diagnostic_held'):raise cf.Held(code)
def hex64(s):return isinstance(s,str) and bool(re.fullmatch('[0-9a-f]{64}',s))
def exact_review(row,name,review,fp,decision):
    return bool(isinstance(review,dict) and review.get('scope')=='exact_scene_qa_v1' and review.get('scene')==name and review.get('candidate')==fp and review.get('decision')==decision and hex64(review.get('image_sha256')) and isinstance(review.get('checks'),list) and len(set(review['checks']))==len(review['checks']) and set(review['checks'])<=set(CHECKS) and (set(review['checks'])==set(CHECKS) if decision=='approve' else set(review['checks'])!=set(CHECKS)) and isinstance(review.get('note'),str) and len(review['note'].strip())>=12)

def failed_v2_proof(doc,e,row,specs,w,*,read_images=True):
    """Preserve actual V2 receipts even when rejected samples have native successors."""
    from hosted_cf_quality_repair import V2_PILOT_MODE,MODE as CORRECTION_MODE
    u=doc['cloudflare_image_usage'];pilot=u.get('quality_prompt_pilots',{}).get(e['id'],{})
    if any(pilot.get(k)!=v for k,v in {'mode':V2_PILOT_MODE,'epoch':e['id'],'chapter':298,'version':e['version'],'day':e['day'],'art_revision':e['art_revision'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'prompt_revision':cf.PROMPT_REVISION_V2}.items()) or set(pilot.get('scenes',[]))!=set(OLD_SAMPLES) or len(pilot.get('scenes',[]))!=3 or pilot.get('approval_proof') is not None:held()
    by={s['id']:i for i,s in enumerate(specs)};proof={}
    for n,decision in OLD_SAMPLES.items():
        pos=by[n];history=row.get('qa_rejected_history',{}).get(n,[]);current=row.get('candidate_repairs',{}).get(n,{});original=row['candidate_batches'][pos]
        if not history or history[0].get('candidate')!=original or history[0].get('review',{}).get('decision')!='reject':held()
        first=history[0];record=first.get('quality_repair',{});a=u.get('attempts',{}).get(record.get('identity'),{})
        if (record.get('kind')!=CORRECTION_MODE or record.get('prompt_revision')!=cf.PROMPT_REVISION_V2 or record.get('repair_attempt')!=1 or record.get('rejected_review_sha256')!=digest(canonical(first['review'])) or record.get('prior_receipt_sha256')!=digest(canonical(original)) or a.get('status')!='complete' or a.get('epoch')!=e['id'] or a.get('day')!=e['day'] or a.get('chapter')!=298 or a.get('version')!=e['version'] or a.get('art_revision')!=e['art_revision'] or a.get('scene')!=n or a.get('model')!=cf.MODEL or not a.get('dispatched_at') or any(a.get(k)!=record.get(k) for k in ('kind','identity','run','prompt_revision','prompt_sha256','references','repair_attempt','rejected_review_sha256','prior_receipt_sha256')) or sum(x.get('epoch')==e['id'] and x.get('scene')==n and x.get('repair_attempt')==1 and x.get('kind')==CORRECTION_MODE for x in u.get('attempts',{}).values())!=1):held()
        if current.get('attempt')==1 and len(history)==1:
            prior=current;review=row.get('qa_scene_receipts',{}).get(n,{})
        elif decision=='reject' and current.get('attempt')==2 and len(history)==2:
            second=history[1];prior=second.get('candidate',{});review=second.get('review',{})
            if second.get('manual_queue',{}).get('mode')!='cf_rejected_quality_native_fallback_v1' or second.get('manual_queue',{}).get('review_sha256')!=digest(canonical(review)):held()
        else:held()
        rec=prior.get('receipt',{})
        if prior.get('attempt')!=1 or rec.get('repair_attempt')!=1 or rec.get('start')!=pos or rec.get('end')!=pos+1 or rec.get('plan_hash')!=e['plan_hash'] or rec.get('origin',{}).get('provider')!='Cloudflare Workers AI' or rec['origin'].get('model')!=cf.MODEL or rec['origin'].get('generation_id')!='client-'+a['run'] or rec.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256'):held()
        shadow=copy.deepcopy(row);shadow.setdefault('candidate_repairs',{})[n]=prior
        fp=scene_fingerprint(shadow,n)
        if not exact_review(row,n,review,fp,decision):held()
        # Exact pilot actual defect family, not a fake six-check failure.
        if n=='scene-020' and not ({'action','anatomy'}-set(review['checks'])):held()
        if n=='scene-042' and not ({'continuity','source_alignment'}-set(review['checks'])):held()
        if read_images:
            req=request_for(specs[pos],e['plan_hash'],pos,rec['origin'],1)
            if digest(verify_alternate(w.storage.read(row,rec),req,rec))!=review['image_sha256']:held()
        proof[n]={'decision':decision,'review_sha256':digest(canonical(review)),'image_sha256':review['image_sha256'],'candidate_receipt_sha256':digest(canonical(rec)),'provider_receipt_sha256':digest(canonical(a))}
    return proof

