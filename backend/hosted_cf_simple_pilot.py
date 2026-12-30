"""Independent exact 298 low-complexity Cloudflare repair pilot.
A failed broad V2 pilot remains failed. No automatic batch and no native
substitute for the two new pilot approvals. Only immutable reviewed source
and inspected original rejects enumerated here may receive a new correction.
"""
import copy,os
from hosted_visual_worker import canonical,digest
from hosted_visual_qa import CHECKS,scene_fingerprint
from hosted_alt_candidate import request_for,verify_alternate
from hosted_cf_failed_v2_proof import failed_v2_proof,exact_review
from hosted_cf_298_epoch import VERSION,MODE as EPOCH_MODE
import hosted_cloudflare_image as cf

FLAG='MOUNT_HUA_CF_SIMPLE_PILOT_ENABLED'
MODE='cf_exact_simple_original_reject_pilot_v1'
PILOTS=('scene-005','scene-006')
REFS={'lee_song_baek':'0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25','chung_myung':'73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'}
# Each entry is source reviewed rather than inferred from cast size: 005 hand
# covering lips, 006 two-person calm dialogue. Remaining 004/008/009/011/014
# static dialogue; 012/013 solo gesture/expression. No weapon or injury or
# crowd scenes, no already-approved/repaired scenes, no complex allowlist.
TARGETS={'scene-004': {'spec_sha256': 'e72dd43f052d4c879829c26679424f388b8c7cbf0975ef23278a95153490a115', 'image_sha256': '27ae7cb0e4e499c7970c668d7a869cb3014f5a3a3375b0296345ae67f672c848', 'cast': ['lee_song_baek', 'chung_myung'], 'first_cue': 'cue-0016', 'last_cue': 'cue-0020', 'class': 'static_dialogue'}, 'scene-005': {'spec_sha256': 'b52469bc234673296cb65ba4c310be0896f93ec5d3cf5eff7b44b9a4e1236885', 'image_sha256': '2c34a3d015c2a9e410083364981ded2e7b4598b1b0180f26efe78e7bb484e6d2', 'cast': ['lee_song_baek'], 'first_cue': 'cue-0021', 'last_cue': 'cue-0022', 'class': 'solo_simple_expression_gesture'}, 'scene-006': {'spec_sha256': 'c4b42a1ce2fa45697831f08d327679defc73e20fba35bc7e974b4793dc65fd4c', 'image_sha256': 'cc04375b21cf7a5b6d16e6086eb7aba7065c5de6548dd6e7c393bed325abf118', 'cast': ['chung_myung', 'lee_song_baek'], 'first_cue': 'cue-0023', 'last_cue': 'cue-0026', 'class': 'static_dialogue'}, 'scene-008': {'spec_sha256': '43a05777079584bc3819ee5fd920ce074c372a62d06529af9e66495fe28691cf', 'image_sha256': '2e915cb722cf44f728168e21e43c6add9fd596d5d38e8a4940ffea0428e388a3', 'cast': ['lee_song_baek', 'chung_myung'], 'first_cue': 'cue-0031', 'last_cue': 'cue-0032', 'class': 'static_dialogue'}, 'scene-009': {'spec_sha256': 'a27e3cae3b6aa8d8ea761d578dbb349a65bb94ea8d5c2db5bd15d8debd8a280b', 'image_sha256': '27aa68d9956ded0a7f56961c46600ff3131578ee9e42293e883a7e3794196e19', 'cast': ['chung_myung', 'lee_song_baek'], 'first_cue': 'cue-0033', 'last_cue': 'cue-0034', 'class': 'static_dialogue'}, 'scene-011': {'spec_sha256': 'a69cf64329e34b0b72873a19d58265b80d1ba005f00ba9ae55c7818462c5cf0c', 'image_sha256': '0a02138701a9ffcf6d06306565d0787b9939d3dff8d1b81a7afcb84df2843d7f', 'cast': ['chung_myung', 'lee_song_baek'], 'first_cue': 'cue-0042', 'last_cue': 'cue-0045', 'class': 'static_dialogue', 'candidate': 'c825568d40446dd2c4a57692dd2db43f45fc9480539ee1627bb4a6da38294a96'}, 'scene-012': {'spec_sha256': 'd62a7a6bc78362fc730a5bbfc7ae0787ed923bca8bb497fb53a2f828e9b8bb47', 'image_sha256': '6024287699093f54da9d790b939d2f0266c159388d350869a92bc66b34b6a0df', 'cast': ['chung_myung'], 'first_cue': 'cue-0046', 'last_cue': 'cue-0048', 'class': 'solo_simple_expression_gesture', 'candidate': 'c6e5f57a6586b8ca4d9548d4fcb2f4ca8c99eff4a9901f28976dd1b118307ff3'}, 'scene-013': {'spec_sha256': '3d3d4a0c4a0f71c57f2ee3c28170af6560591f4d6932a5f7514949d49d968e9f', 'image_sha256': '70d97b707fae7abbd80d13c8e90fcaed0b3876e410d8a67c27c2b0f221662e02', 'cast': ['lee_song_baek'], 'first_cue': 'cue-0049', 'last_cue': 'cue-0053', 'class': 'solo_simple_expression_gesture', 'candidate': '19e1b6f8b8767f3994dbe8b8abb7a0b8433ea2e4adc59ffec16a556878de201c'}, 'scene-014': {'spec_sha256': '077f40fca26a519663df450d32ff0d851800d0f28a86f4aa7771df252500774d', 'image_sha256': '177ca2e6c89d01c3a97c3b357172c3dabccf7add0000226f4028456a7b743f1b', 'cast': ['chung_myung', 'lee_song_baek'], 'first_cue': 'cue-0054', 'last_cue': 'cue-0055', 'class': 'static_dialogue', 'candidate': '76e62353a3506011bf14f1544542cac993152a0959ea53971807be1a5b69fab3'}}
def held(code='cf_simple_pilot_held'):raise cf.Held(code)
def enabled(ch,v,scene):
    return os.getenv(FLAG)=='1' and ch==298 and v==VERSION and scene in TARGETS

def _approval(doc,e,row,specs,w,scene,admission,*,read_images=True):
    """Require a genuine, stored Cloudflare V2 candidate and six-check receipt."""
    from hosted_cf_quality_repair import MODE as CORRECTION
    u=doc['cloudflare_image_usage'];spec=next(s for s in specs if s['id']==scene);pos=specs.index(spec)
    a=u.get('attempts',{}).get(admission.get('identity'),{});current=row.get('candidate_repairs',{}).get(scene,{});rec=current.get('receipt',{})
    history=row.get('qa_rejected_history',{}).get(scene,[])
    qr=row.get('qa_scene_receipts',{}).get(scene,{})
    if len(history)!=1 or history[0].get('candidate')!=row['candidate_batches'][pos] or digest(canonical(history[0].get('review',{})))!=admission.get('review_sha256') or history[0].get('quality_repair',{}).get('identity')!=admission.get('identity'):held('cf_simple_pilot_qa_required')
    expected={'kind':CORRECTION,'status':'complete','epoch':e['id'],'day':e['day'],'chapter':298,'version':e['version'],'art_revision':e['art_revision'],'scene':scene,'model':cf.MODEL,'prompt_revision':cf.PROMPT_REVISION_V2,'repair_attempt':1,'simple_pilot_mode':MODE,'simple_target_sha256':digest(canonical(TARGETS[scene])),'run':admission.get('run'),'rejected_review_sha256':admission.get('review_sha256')}
    if any(a.get(k)!=val for k,val in expected.items()) or not a.get('dispatched_at') or current.get('attempt')!=1 or rec.get('repair_attempt')!=1 or rec.get('origin',{}).get('provider')!='Cloudflare Workers AI' or rec['origin'].get('model')!=cf.MODEL or rec['origin'].get('generation_id')!='client-'+a['run'] or rec.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256') or rec.get('start')!=pos or rec.get('end')!=pos+1 or rec.get('plan_hash')!=e['plan_hash']:held('cf_simple_pilot_qa_required')
    if not exact_review(row,scene,qr,scene_fingerprint(row,scene),'approve'):held('cf_simple_pilot_qa_required')
    if read_images:
        req=request_for(spec,e['plan_hash'],pos,rec['origin'],1)
        if digest(verify_alternate(w.storage.read(row,rec),req,rec))!=qr['image_sha256']:held('cf_simple_pilot_qa_required')
    return {'review_sha256':digest(canonical(qr)),'image_sha256':qr['image_sha256'],'candidate_receipt_sha256':digest(canonical(rec)),'provider_receipt_sha256':digest(canonical(a))}

def _scope(doc,e,row,specs,w,*,read_images):
    if not os.getenv(FLAG)=='1' or e.get('chapter')!=298 or e.get('version')!=VERSION or e.get('mode')!=EPOCH_MODE:held()
    proof=failed_v2_proof(doc,e,row,specs,w,read_images=read_images)
    # A repaired sibling with no exact terminal QA review remains a fence
    # even after its upload has completed. Do not overlap unknown QA writes.
    for n in row.get('candidate_repairs',{}):
        review=row.get('qa_scene_receipts',{}).get(n,{})
        decision=review.get('decision')
        if decision not in ('approve','reject') or not exact_review(row,n,review,scene_fingerprint(row,n),decision):held('cf_simple_prior_scene_qa_required')
    return {'mode':MODE,'epoch':e['id'],'chapter':298,'version':e['version'],'day':e['day'],'job':e['job'],'art_revision':e['art_revision'],'cue_hash':e['cue_hash'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'prompt_revision':cf.PROMPT_REVISION_V2,'targets':copy.deepcopy(TARGETS),'samples':list(PILOTS),'failed_v2_proof':proof}

def simple_gate(doc,e,row,specs,w,scene,body,*,read_images=True):
    if not enabled(e.get('chapter'),e.get('version'),scene):held()
    scope=_scope(doc,e,row,specs,w,read_images=read_images);u=doc['cloudflare_image_usage'];prior=u.get('simple_quality_pilots',{}).get(e['id'])
    admitted={} if prior is None else prior.get('admitted')
    if not isinstance(admitted,dict) or (prior is not None and any(prior.get(k)!=v for k,v in scope.items())) or any(n not in TARGETS for n in admitted):held()
    if scene in admitted:held('cf_simple_already_admitted')
    # Existing prior simple attempts must be all approved before any other
    # simple dispatch. In particular a failed pilot permanently holds the class.
    proof={n:_approval(doc,e,row,specs,w,n,a,read_images=read_images) for n,a in admitted.items()}
    if scene not in PILOTS and not set(PILOTS)<=set(proof):held('cf_simple_pilot_qa_required')
    if prior is not None and prior.get('approval_proof') is not None:
        known=prior['approval_proof']
        if any(proof.get(k)!=v for k,v in known.items()):held('cf_simple_pilot_qa_required')
    # Require both original unrepaired pilot targets to be exactly the actual
    # individually reviewed scenes before the first pilot. For later follow-ups
    # the owner's submitted fresh current review identity is checked again.
    to_check=set(PILOTS)-set(admitted) if scene in PILOTS else {scene}
    by={s['id']:s for s in specs}
    for n in to_check:
        target=TARGETS[n];spec=by.get(n,{})
        ids=[x['id'] for x in spec.get('characters',[])]
        if digest(canonical(spec))!=target['spec_sha256'] or ids!=target['cast'] or not set(ids)<=set(REFS) or spec.get('first_cue')!=target['first_cue'] or spec.get('last_cue')!=target['last_cue']:held('cf_simple_source_held')
        pos=specs.index(spec);original=row['candidate_batches'][pos]
        review=row.get('qa_scene_receipts',{}).get(n,{})
        if row.get('candidate_repairs',{}).get(n) or row.get('qa_rejected_history',{}).get(n) or original.get('repair_attempt')!=0 or not exact_review(row,n,review,scene_fingerprint(row,n),'reject') or review.get('image_sha256')!=target['image_sha256']:held('cf_simple_source_held')
        if target.get('candidate') and review.get('candidate')!=target['candidate']:held('cf_simple_source_held')
        matches=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e['id'] and a.get('scene')==n]
        if len(matches)!=1:held('cf_simple_source_held')
        a=matches[0]
        if a.get('status')!='complete' or a.get('model')!=cf.MODEL or a.get('repair_attempt',0)!=0 or a.get('day')!=e['day'] or a.get('version')!=e['version'] or a.get('art_revision')!=e['art_revision'] or original.get('origin',{}).get('provider')!='Cloudflare Workers AI' or original['origin'].get('model')!=cf.MODEL or original['origin'].get('generation_id')!='client-'+a['run'] or original.get('original_png_sha256')!=a.get('provider_media',{}).get('converted_png_sha256') or {p['id']:p['original'] for p in a.get('references',[])}!={k:REFS[k] for k in ids} or any(p.get('original')!=REFS.get(p.get('id')) for p in a.get('references',[])):held('cf_simple_source_held')
        if read_images:
            req=request_for(spec,e['plan_hash'],pos,original['origin'],0)
            if digest(verify_alternate(w.storage.read(row,original),req,original))!=review['image_sha256']:held('cf_simple_source_held')
        if n==scene and (body.get('image_sha256')!=review['image_sha256'] or body.get('candidate')!=review['candidate'] or body.get('review_sha256')!=digest(canonical(review))):held('cf_simple_source_held')
    return {**scope,'admitted':copy.deepcopy(admitted),'approval_proof':proof}

def current(doc,e,row,specs,w,scope,scene,identity,run,*,read_images=False):
    """Post-reservation dispatch fence. Recheck failed V2 and prior simple QA."""
    try:
        if any(scope.get(k)!=v for k,v in _scope(doc,e,row,specs,w,read_images=read_images).items()):return False
        latest=doc['cloudflare_image_usage']['simple_quality_pilots'][e['id']]
        if any(latest.get(k)!=v for k,v in scope.items() if k!='admitted'):return False
        added=latest.get('admitted',{}).get(scene,{})
        if set(latest['admitted'])!=set(scope['admitted'])|{scene} or any(latest['admitted'].get(n)!=a for n,a in scope['admitted'].items()) or added.get('identity')!=identity or added.get('run')!=run:return False
        return all(_approval(doc,e,row,specs,w,n,a,read_images=read_images)==scope['approval_proof'][n] for n,a in scope['admitted'].items())
    except Exception:return False
