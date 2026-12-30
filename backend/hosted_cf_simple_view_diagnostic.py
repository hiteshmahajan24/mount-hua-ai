"""Independent, exact two-scene V3 simple-view diagnostic; no bulk unlock.
Original 005 simple failure and old whole-class V2 failures are immutable
prerequisites. 006 first, then 012 only if fresh exact 006 QA approves.
"""
import copy,os
from hosted_visual_worker import canonical,digest
from hosted_visual_qa import scene_fingerprint
from hosted_alt_candidate import request_for,verify_alternate
from hosted_cf_298_epoch import VERSION,MODE as EPOCH_MODE
from hosted_cf_failed_v2_proof import failed_v2_proof,exact_review
import hosted_cf_simple_pilot as prior
import hosted_cf_simple_view as view
import hosted_cloudflare_image as cf

FLAG='MOUNT_HUA_CF_SIMPLE_VIEW_DIAGNOSTIC_ENABLED'
MODE='cf_bounded_simple_single_view_diagnostic_v3'
ORDER=('scene-006','scene-012')
FAILED='scene-005'
# Filled only if actual immutable failure receipt independently read back. Scope
# and provider/media/candidate lineage remain mandatory even with this pin.
FAILED_REVIEW_SHA256='47bdb02d987dc1027e652154f67ca595d87586bf5b179a1bb0ee35b25ddf5b58'
FAILED_CANDIDATE='e9643266bece0bf24e9098790b4c370574ea51f6006fcfa6d8799dda7523fba5'
FAILED_RUN='60c328f6a18144fcacbd3dea5b3a301d'

def held(code='cf_simple_view_diagnostic_held'):raise cf.Held(code)
def enabled(ch,v,n):return os.getenv(FLAG)=='1' and ch==298 and v==VERSION and n in ORDER

def _actual_media(row,e,spec,pos,repair_entry,a,review,w,decision,revision,*,read_images=True):
    rec=repair_entry.get('receipt',{})
    if repair_entry.get('attempt')!=1 or rec.get('repair_attempt')!=1 or rec.get('start')!=pos or rec.get('end')!=pos+1 or rec.get('plan_hash')!=e['plan_hash'] or rec.get('origin',{}).get('provider')!='Cloudflare Workers AI' or rec['origin'].get('model')!=cf.MODEL or rec['origin'].get('generation_id')!='client-'+a['run'] or rec.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256') or revision not in rec['origin'].get('notes',''):held()
    shadow=copy.deepcopy(row);shadow.setdefault('candidate_repairs',{})[spec['id']]=repair_entry
    if not exact_review(row,spec['id'],review,scene_fingerprint(shadow,spec['id']),decision):held()
    if read_images:
        req=request_for(spec,e['plan_hash'],pos,rec['origin'],1)
        if digest(verify_alternate(w.storage.read(row,rec),req,rec))!=review['image_sha256']:held()
    return {'decision':decision,'review_sha256':digest(canonical(review)),'image_sha256':review['image_sha256'],'candidate_receipt_sha256':digest(canonical(rec)),'provider_receipt_sha256':digest(canonical(a))}

def failed_simple_proof(doc,e,row,specs,w,old,*,read_images=True):
    from hosted_cf_quality_repair import MODE as CORRECTION
    u=doc['cloudflare_image_usage'];p=u.get('simple_quality_pilots',{}).get(e['id'],{})
    expected={'mode':prior.MODE,'epoch':e['id'],'chapter':298,'version':e['version'],'day':e['day'],'job':e['job'],'art_revision':e['art_revision'],'cue_hash':e['cue_hash'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'prompt_revision':cf.PROMPT_REVISION_V2,'targets':prior.TARGETS,'samples':list(prior.PILOTS),'failed_v2_proof':old,'approval_proof':{}}
    if any(p.get(k)!=v for k,v in expected.items()) or set(p.get('admitted',{}))!={FAILED}:held('cf_simple_view_prior_failure_unverified')
    admission=p['admitted'][FAILED];pos=next(i for i,s in enumerate(specs) if s['id']==FAILED);spec=specs[pos]
    target=prior.TARGETS[FAILED];original=row['candidate_batches'][pos];history=row.get('qa_rejected_history',{}).get(FAILED,[]);current=row.get('candidate_repairs',{}).get(FAILED,{})
    if digest(canonical(spec))!=target['spec_sha256'] or not history or history[0].get('candidate')!=original or digest(canonical(history[0].get('review',{})))!=admission.get('review_sha256') or history[0].get('review',{}).get('image_sha256')!=target['image_sha256'] or history[0].get('review',{}).get('decision')!='reject':held('cf_simple_view_prior_failure_unverified')
    record=history[0].get('quality_repair',{});a=u.get('attempts',{}).get(admission.get('identity'),{})
    expected_attempt={'kind':CORRECTION,'status':'complete','epoch':e['id'],'day':e['day'],'chapter':298,'version':e['version'],'art_revision':e['art_revision'],'scene':FAILED,'model':cf.MODEL,'prompt_revision':cf.PROMPT_REVISION_V2,'repair_attempt':1,'simple_pilot_mode':prior.MODE,'simple_target_sha256':digest(canonical(target)),'run':admission.get('run'),'rejected_review_sha256':admission.get('review_sha256'),'prior_receipt_sha256':digest(canonical(original))}
    if any(a.get(k)!=v for k,v in expected_attempt.items()) or not a.get('dispatched_at') or a.get('identity')!=admission.get('identity') or any(record.get(k)!=a.get(k) for k in ('kind','run','identity','prompt_revision','prompt_sha256','references','repair_attempt','rejected_review_sha256','prior_receipt_sha256','simple_pilot_mode','simple_target_sha256')) or len([x for x in u['attempts'].values() if x.get('epoch')==e['id'] and x.get('scene')==FAILED and x.get('repair_attempt')==1])!=1:held('cf_simple_view_prior_failure_unverified')
    if current.get('attempt')==1 and len(history)==1:
        corrected=current;review=row.get('qa_scene_receipts',{}).get(FAILED,{})
    elif current.get('attempt')==2 and len(history)==2:
        second=history[1];corrected=second.get('candidate',{});review=second.get('review',{});manual=second.get('manual_queue',{})
        if manual.get('mode')!='cf_rejected_quality_native_fallback_v1' or manual.get('review_sha256')!=digest(canonical(review)):held('cf_simple_view_prior_failure_unverified')
    else:held('cf_simple_view_prior_failure_unverified')
    proof=_actual_media(row,e,spec,pos,corrected,a,review,w,'reject',cf.PROMPT_REVISION_V2,read_images=read_images)
    if not {'composition','action','source_alignment'}-set(review['checks']) or proof['review_sha256']!=FAILED_REVIEW_SHA256 or review.get('candidate')!=FAILED_CANDIDATE or a.get('run')!=FAILED_RUN:held('cf_simple_view_prior_failure_unverified')
    return proof

def _scope(doc,e,row,specs,w,*,read_images=True):
    if os.getenv(FLAG)!='1' or e.get('chapter')!=298 or e.get('version')!=VERSION or e.get('mode')!=EPOCH_MODE:held()
    old=failed_v2_proof(doc,e,row,specs,w,read_images=read_images)
    failed=failed_simple_proof(doc,e,row,specs,w,old,read_images=read_images)
    for n in row.get('candidate_repairs',{}):
        qr=row.get('qa_scene_receipts',{}).get(n,{});decision=qr.get('decision')
        if decision not in ('approve','reject') or not exact_review(row,n,qr,scene_fingerprint(row,n),decision):held('cf_simple_view_prior_scene_qa_required')
    return {'mode':MODE,'revision':view.REVISION,'epoch':e['id'],'chapter':298,'version':e['version'],'day':e['day'],'job':e['job'],'art_revision':e['art_revision'],'cue_hash':e['cue_hash'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'targets':copy.deepcopy(view.TARGETS),'crops':copy.deepcopy(view.CROPS),'order':list(ORDER),'failed_v2_proof':old,'failed_simple_proof':failed}

def _approval(doc,e,row,specs,w,n,admission,*,read_images):
    from hosted_cf_quality_repair import MODE as CORRECTION
    pos=next(i for i,s in enumerate(specs) if s['id']==n);spec=specs[pos];target=view.target(spec)
    u=doc['cloudflare_image_usage'];a=u.get('attempts',{}).get(admission.get('identity'),{})
    history=row.get('qa_rejected_history',{}).get(n,[]);current=row.get('candidate_repairs',{}).get(n,{});review=row.get('qa_scene_receipts',{}).get(n,{})
    if len(history)!=1 or history[0].get('candidate')!=row['candidate_batches'][pos] or history[0].get('review',{}).get('image_sha256')!=target['original_rejected_image_sha256'] or digest(canonical(history[0].get('review',{})))!=admission.get('review_sha256') or history[0].get('quality_repair',{}).get('identity')!=admission.get('identity'):held('cf_simple_view_second_qa_required')
    expected={'kind':CORRECTION,'status':'complete','epoch':e['id'],'day':e['day'],'chapter':298,'version':e['version'],'art_revision':e['art_revision'],'scene':n,'model':cf.MODEL,'prompt_revision':view.REVISION,'repair_attempt':1,'simple_view_mode':MODE,'run':admission.get('run'),'rejected_review_sha256':admission.get('review_sha256'),'simple_view_target_sha256':digest(canonical(target))}
    if any(a.get(k)!=v for k,v in expected.items()) or not a.get('dispatched_at') or a.get('identity')!=admission.get('identity') or a.get('references')!=admission.get('references'):held('cf_simple_view_second_qa_required')
    if a.get('references')!=[{'id':k,'original':view.CROPS[k]['original'],'sha256':view.CROPS[k]['sha256'],'transformed':True,'kind':'single_neutral_identity_view','crop_box':view.CROPS[k]['box'],'size':view.CROPS[k]['size']} for k in target['cast']]:held('cf_simple_view_second_qa_required')
    return _actual_media(row,e,spec,pos,current,a,review,w,'approve',view.REVISION,read_images=read_images)

def gate(doc,e,row,specs,w,n,body,*,read_images=True):
    if not enabled(e.get('chapter'),e.get('version'),n):held()
    scope=_scope(doc,e,row,specs,w,read_images=read_images);u=doc['cloudflare_image_usage'];prior_scope=u.get('simple_view_diagnostics',{}).get(e['id'])
    admitted={} if prior_scope is None else prior_scope.get('admitted')
    if not isinstance(admitted,dict) or prior_scope is not None and any(prior_scope.get(k)!=v for k,v in scope.items()) or list(admitted)!=list(ORDER[:len(admitted)]) or len(admitted)>=len(ORDER) or n!=ORDER[len(admitted)]:held('cf_simple_view_target_or_order_held')
    approvals={k:_approval(doc,e,row,specs,w,k,a,read_images=read_images) for k,a in admitted.items()}
    if prior_scope is not None and any(approvals.get(k)!=v for k,v in prior_scope.get('approval_proof',{}).items()):held('cf_simple_view_second_qa_required')
    by={s['id']:s for s in specs}
    # Both are genuinely untouched exact original QA rejects before first
    # admission; revalidate remaining target on each later request.
    for k in ORDER[len(admitted):]:
        spec=by[k];t=view.target(spec);pos=specs.index(spec);original=row['candidate_batches'][pos];review=row.get('qa_scene_receipts',{}).get(k,{})
        if row.get('candidate_repairs',{}).get(k) or row.get('qa_rejected_history',{}).get(k) or original.get('repair_attempt')!=0 or not exact_review(row,k,review,scene_fingerprint(row,k),'reject') or review['image_sha256']!=t['original_rejected_image_sha256'] or t.get('original_candidate') and review.get('candidate')!=t['original_candidate'] or t.get('original_review_sha256') and digest(canonical(review))!=t['original_review_sha256']:held('cf_simple_view_target_held')
        matches=[a for a in u['attempts'].values() if a.get('epoch')==e['id'] and a.get('scene')==k]
        if len(matches)!=1:held('cf_simple_view_target_held')
        a=matches[0]
        if a.get('status')!='complete' or a.get('model')!=cf.MODEL or a.get('repair_attempt',0)!=0 or a.get('day')!=e['day'] or a.get('version')!=e['version'] or a.get('art_revision')!=e['art_revision'] or original.get('origin',{}).get('provider')!='Cloudflare Workers AI' or original['origin'].get('model')!=cf.MODEL or original['origin'].get('generation_id')!='client-'+a['run'] or original.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256') or {p['id']:p['original'] for p in a.get('references',[])}!={i:view.CROPS[i]['original'] for i in t['cast']} or any(p.get('original')!=view.CROPS.get(p.get('id'),{}).get('original') for p in a.get('references',[])):held('cf_simple_view_target_held')
        if read_images:
            req=request_for(spec,e['plan_hash'],pos,original['origin'],0)
            if digest(verify_alternate(w.storage.read(row,original),req,original))!=review['image_sha256']:held('cf_simple_view_target_held')
        if k==n and (body.get('image_sha256')!=review['image_sha256'] or body.get('candidate')!=review['candidate'] or body.get('review_sha256')!=digest(canonical(review))):held('cf_simple_view_target_held')
    return {**scope,'admitted':copy.deepcopy(admitted),'approval_proof':approvals}

def current(doc,e,row,specs,w,scope,n,identity,run,*,read_images=False):
    try:
        if any(scope.get(k)!=v for k,v in _scope(doc,e,row,specs,w,read_images=read_images).items()):return False
        latest=doc['cloudflare_image_usage']['simple_view_diagnostics'][e['id']]
        if any(latest.get(k)!=v for k,v in scope.items() if k!='admitted'):return False
        new=latest['admitted'].get(n,{})
        if list(latest['admitted'])!=list(scope['admitted'])+[n] or any(latest['admitted'].get(k)!=v for k,v in scope['admitted'].items()) or new.get('identity')!=identity or new.get('run')!=run:return False
        return all(_approval(doc,e,row,specs,w,k,a,read_images=read_images)==scope['approval_proof'][k] for k,a in scope['admitted'].items())
    except Exception:return False
