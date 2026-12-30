"""Narrow independent grounded-plan intake for the two witnessed forward audio editions.
No new provider request, retry grant, GPU recovery or art approval is performed.
"""
import hashlib,json,re
from hosted_gpu_hold import gpu_hold
from hosted_story_art import ArtError

FORWARD={297:('bdca315eec8d42f0a72dd49ea6692340',164,'df146e2374901e06edcb5dd3d6554f36e34ff0be04407f1fd78cb7820542440f'),298:('ce9a39725690455cb71592be5f0302e8',163,'eafcd2d65e7d56bf28e38bce07dd0bcc1fcb9967a4177a10590519cb3db984ab')}
PRIOR_VERSION='5ff2f5ba43254c0d9b91dcab56b2eef7'
MODE='forward_metadata_only_v1'
INDEPENDENT_298_MODE='forward_owner_independent_legacy_hold_v1'
POLICY='all_grounded_scene_changes_v1'

def valid_scope(ch,version,center):
    return type(center) is int and center==295 and type(ch) is int and ch in FORWARD and FORWARD[ch][0]==version and center<ch<=center+7

def verify_text_array(ch,version,center,blob,count):
    if not valid_scope(ch,version,center):raise ArtError('Forward exact audio scope mismatch')
    _,n,expected=FORWARD[ch]
    rows=json.loads(blob)
    if count!=n or not isinstance(rows,list) or len(rows)!=n or any(not isinstance(r,dict) or not isinstance(r.get('text'),str) for r in rows):raise ArtError('Forward cue count mismatch')
    actual=hashlib.sha256(json.dumps([r['text'] for r in rows],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    if actual!=expected:raise ArtError('Forward exact cue array mismatch')
    return actual

def real_quota_hold(doc):
    hold=gpu_hold(doc)
    return isinstance(hold,dict) and hold.get('code')=='colab_allocate_failed_precondition' and hold.get('provider_status')=='FAILED_PRECONDITION' and hold.get('provider_reason')=='QUOTA_EXCEEDED_USAGE_TIME' and type(hold.get('at')) in (int,float) and hold['at']>0

def independent_gpu_evidence(doc,now):
    """Metadata-only stage after exact quota refusal OR actual official owner resume.
    A resume is the durable receipt from successful eligible+empty runtime check;
    it is not fabricated capacity or authorization to allocate a new GPU.
    """
    if real_quota_hold(doc):return {'kind':'quota_hold','hold':gpu_hold(doc)}
    stamp=doc.get('gpu_resumed_at')
    if gpu_hold(doc) is None and type(stamp) in (int,float) and type(now) in (int,float) and 0<=now-stamp<=86400 and int(stamp//86400)==int(now//86400):return {'kind':'official_idle_resume','at':stamp}
    return None

def approved_chapter(q,doc,ch,version):
    """Exact earlier approved artwork + immutable individual review/production receipts.
    An indexed draft or queue completion alone is insufficient.
    """
    from hosted_visual_qa import CHECKS,scene_fingerprint
    row=doc.get('art_jobs',{}).get(f'{ch}:{version}',{})
    current=q.store.catalog()['chapters'].get(str(ch),{})
    if current.get('version')!=version or current.get('archive',{}).get('state')!='verified' or row.get('state')!='complete' or row.get('phase')!='approved_in_drive' or row.get('done')!=row.get('total') or not row.get('total') or row.get('owner_plan_import',{}).get('scene_review_policy')!=POLICY:return False
    if ch in FORWARD:
        rec=row.get('owner_plan_import',{})
        if version!=FORWARD[ch][0] or rec.get('state')!='complete':return False
        if ch==298 and rec.get('mode')==INDEPENDENT_298_MODE:
            epoch=doc.get('cloudflare_image_usage',{}).get('scene_epoch_298',{})
            if epoch.get('mode')!='cf_independent_298_epoch_v1' or epoch.get('state')!='complete' or epoch.get('chapter')!=298 or epoch.get('version')!=version or epoch.get('art_revision')!=row.get('art_revision') or epoch.get('plan_hash')!=row.get('candidate_plan_hash') or epoch.get('total')!=row.get('total') or rec.get('historical_planner_receipt',{}).get('outcome')!='historical_opaque_not_reclassified':return False
        elif rec.get('mode')!=MODE or not formal_exhausted(row):return False
    pointer=q.approved_art().get(str(ch),{}) if q.approved_art else {}
    if pointer.get('version')!=version or pointer.get('revision')!=row.get('art_revision') or not isinstance(pointer.get('id'),str) or not pointer['id']:return False
    ids=[s['id'] for s in row.get('scenes',[])];reviews=row.get('qa_scene_receipts',{});fp=row.get('qa_publish_claim',{}).get('candidate')
    if len(ids)!=row['total'] or len(set(ids))!=len(ids) or not isinstance(fp,str) or not re.fullmatch('[0-9a-f]{64}',fp) or set(reviews)!=set(ids):return False
    # A repaired scene changes the aggregate candidate signature. Other scenes
    # retain valid approvals; accept only signatures explicitly tied to a
    # rejected-scene repair history that the publisher itself already checked.
    prior=row.get('qa_prior_candidate_signatures',[]);history=row.get('qa_rejected_history',{})
    if not isinstance(prior,list) or not isinstance(history,dict) or any(not isinstance(x,str) or not re.fullmatch('[0-9a-f]{64}',x) for x in prior):return False
    recorded={v.get('review',{}).get('candidate') for sid,entries in history.items() if sid in ids and isinstance(entries,list) for v in entries if isinstance(v,dict) and isinstance(v.get('review'),dict) and v['review'].get('decision')=='reject' and v['review'].get('scene')==sid}
    allowed={fp}|(set(prior)&recorded)
    # Partial private QA is tied to the exact individual encrypted candidate,
    # not the chapter aggregate signature. Match the same fingerprint verified
    # by the publisher; keep the prior aggregate-history guard for legacy rows.
    def valid_review(sid,r):
        try:
            valid_candidate=r.get('candidate')==scene_fingerprint(row,sid) if r.get('scope')=='exact_scene_qa_v1' else r.get('candidate') in allowed
            return r.get('decision')=='approve' and valid_candidate and r.get('scene')==sid and isinstance(r.get('image_sha256'),str) and re.fullmatch('[0-9a-f]{64}',r['image_sha256']) and set(r.get('checks',[]))==set(CHECKS)
        except (ArtError,KeyError,TypeError,ValueError):return False
    return all(valid_review(sid,r) for sid,r in reviews.items())

def prior_completed(q,doc):return approved_chapter(q,doc,296,PRIOR_VERSION)

def forward_approved_stage(q,doc,row,ch,v,center):
    # Forward metadata carries no new planning attempt or image grant. It must
    # have been imported with exact source hash and terminal typed evidence.
    rec=row.get('owner_plan_import',{});alt=row.get('alternate_intake',{})
    if not valid_scope(ch,v,center) or q.store.progress().get('current')!=str(center) or not q.eligible(row) or not prior_completed(q,doc) or (ch==298 and not approved_chapter(q,doc,297,FORWARD[297][0])):return False
    if row.get('chapter')!=ch or row.get('version')!=v or rec.get('mode')!=MODE or rec.get('state')!='complete' or rec.get('scene_review_policy')!=POLICY or rec.get('center')!=center or rec.get('prior_provider_attempt_count')!=row.get('planner_attempt_count') or rec.get('prior_gpu_hold')!=gpu_hold(doc) or not real_quota_hold(doc) or not formal_exhausted(row):return False
    if any(not isinstance(row.get(k),str) or not re.fullmatch(regex,row[k]) for k,regex in (('cue_hash','[0-9a-f]{64}'),('art_revision','[0-9a-f]{32}'))) or not isinstance(rec.get('plan_sha256'),str) or not re.fullmatch('[0-9a-f]{64}',rec['plan_sha256']):return False
    if any(row.get(k) for k in ('candidate_upload','repair_pending','qa_publish_claim','claim','planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized','owner_plan_supersession')) or row.get('state')!='queued' or q.already_approved(ch,v):return False
    current=q.store.catalog()['chapters'].get(str(ch),{})
    if current.get('version')!=v or current.get('archive',{}).get('state')!='verified':return False
    if alt:return alt.get('source')=='owner_alternate_generation_v1' and alt.get('plan_hash')==row.get('candidate_plan_hash') and row.get('semantic_bound') is True
    return row.get('done')==0 and not row.get('candidate_batches') and not row.get('candidate_plan_hash') and not row.get('semantic_bound') and row.get('scene_mode')=='pending_semantic' and row.get('phase')=='waiting_approved_visual_inputs'

def quiescent_provider(doc):
    """Never mutate registry metadata while a Cloudflare grant can still send a request."""
    usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
    return isinstance(usage,dict) and isinstance(batch,dict) and isinstance(usage.get('attempts',{}),dict) and isinstance(usage.get('active_runs',{}),dict) and not usage.get('active') and not usage.get('active_runs') and batch.get('status')!='running' and not any(not isinstance(a,dict) or a.get('status')=='reserved' for a in usage.get('attempts',{}).values())

def partial_checkpoint(q,doc):
    """Positive settled actual parallel evidence, no provider charge or new admission."""
    from hosted_cloudflare_image import MAX_DAILY_NEURONS,MODEL,effective_spend,day
    row=doc.get('art_jobs',{}).get(f'296:{PRIOR_VERSION}',{});usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{});current=q.store.catalog()['chapters'].get('296',{});rec=row.get('owner_plan_import',{});alt=row.get('alternate_intake',{})
    if not quiescent_provider(doc) or usage.get('hold') or current.get('version')!=PRIOR_VERSION or current.get('archive',{}).get('state')!='verified' or rec.get('state')!='complete' or rec.get('scene_review_policy')!=POLICY or alt.get('source')!='owner_alternate_generation_v1' or row.get('state') not in ('queued','review_required') or not row.get('semantic_bound') or row.get('candidate_upload') or row.get('claim') or row.get('repair_pending') or row.get('qa_publish_claim'):return None
    total=row.get('total');done=row.get('done');ph=row.get('candidate_plan_hash');revision=row.get('art_revision');cues=row.get('cue_hash')
    h64=lambda x:isinstance(x,str) and bool(re.fullmatch('[0-9a-f]{64}',x))
    if type(total) is not int or type(done) is not int or not 2<=done<=total<=120 or not h64(ph) or not h64(cues) or not h64(rec.get('plan_sha256')) or alt.get('plan_hash')!=ph or not isinstance(revision,str) or not re.fullmatch('[0-9a-f]{32}',revision):return None
    if batch.get('status') not in ('paused','complete') or batch.get('chapter')!=296 or batch.get('version')!=PRIOR_VERSION or batch.get('art_revision')!=revision or batch.get('cue_hash')!=cues or batch.get('plan_hash')!=ph or batch.get('center')!=295 or batch.get('total')!=total or batch.get('day')!=day(q.clock()) or type(batch.get('parallelism')) is not int or not 2<=batch['parallelism']<=3 or not all(isinstance(batch.get(k),str) and re.fullmatch('[0-9a-f]{32}',batch[k]) for k in ('claim','runner')):return None
    budget=batch.get('budget');today=batch['day'];spent=usage.get('days',{}).get(today)
    if type(budget) is not int or not 0<budget<=MAX_DAILY_NEURONS or type(spent) is not int or spent<=0 or usage.get('analytics_block',{}).get('day')==today or effective_spend(usage,today,budget)>budget:return None
    attempts=usage.get('attempts',{});all_today=[a for a in attempts.values() if a.get('day')==today]
    if any(a.get('status')!='complete' or type(a.get('neurons')) is not int or a['neurons']<=0 for a in all_today) or sum(a['neurons'] for a in all_today)!=spent:return None
    receipts=row.get('candidate_batches',[]);scenes=row.get('scenes',[])
    if not isinstance(receipts,list) or len(receipts)!=done or not isinstance(scenes,list) or len(scenes)!=total:return None
    if any(not isinstance(s,dict) or s.get('id')!=f'scene-{i+1:03d}' for i,s in enumerate(scenes)):return None
    prior_providers={};runs=set();seen=set();current_batch=[];fingerprint_receipts=[]
    for k,a in attempts.items():
        if (a.get('chapter'),a.get('version'),a.get('art_revision'))!=(296,PRIOR_VERSION,revision):continue
        if a.get('status')!='complete' or a.get('identity')!=k or not h64(k) or a.get('scene') in prior_providers or a.get('run') in runs or a.get('model')!=MODEL or not isinstance(a.get('run'),str) or not re.fullmatch('[0-9a-f]{32}',a['run']):return None
        prior_providers[a['scene']]=a;runs.add(a['run'])
    for r in receipts:
        pos=r.get('start');origin=r.get('origin',{})
        if type(pos) is not int or not 0<=pos<total or r.get('end')!=pos+1 or pos in seen or r.get('source')!='owner_alternate_generation_v1' or r.get('plan_hash')!=ph or not h64(r.get('sha256')) or not h64(r.get('original_png_sha256')) or not h64(r.get('request_hash')) or not isinstance(r.get('id'),str) or not r['id'] or type(r.get('bytes')) is not int or r['bytes']<=0:return None
        seen.add(pos);sid=scenes[pos]['id'];a=prior_providers.pop(sid,None)
        if origin.get('provider')=='Cloudflare Workers AI':
            if not a or origin.get('model')!=a['model'] or origin.get('generation_id')!='client-'+a['run'] or a.get('provider_media',{}).get('converted_png_sha256')!=r['original_png_sha256'] or a.get('provider_media',{}).get('original_provider_dimensions')!=[1344,768]:return None
            if a.get('parallel') is True and a.get('batch_claim')==batch['claim'] and a.get('batch_runner')==batch['runner'] and type(a.get('at')) in (int,float) and type(a.get('finished_at')) in (int,float) and a['at']<a['finished_at']:current_batch.append(a)
        elif a is not None:return None
        fingerprint_receipts.append([sid,r['id'],r['sha256'],r['request_hash']])
    if prior_providers:return None
    # At least two independently completed reservations overlapped and have
    # exact one-scene encrypted readback receipts, not merely a configured count.
    if len(current_batch)<2 or not any(max(a['at'],b['at'])<min(a['finished_at'],b['finished_at']) for i,a in enumerate(current_batch) for b in current_batch[i+1:]):return None
    payload={'mode':'partial_quiescent_parallel','chapter':296,'version':PRIOR_VERSION,'revision':revision,'cue_hash':cues,'plan_hash':ph,'owner_plan_sha256':rec['plan_sha256'],'done':done,'total':total,'batch_claim':batch['claim'],'batch_runner':batch['runner'],'batch_day':today,'budget':budget,'reserved':spent,'receipts':sorted(fingerprint_receipts),'actual_parallel_runs':sorted(a['run'] for a in current_batch)}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def prior_stage_proof(q,doc):
    if not quiescent_provider(doc):return None
    if prior_completed(q,doc):return {'mode':'complete_approved','version':PRIOR_VERSION}
    partial=partial_checkpoint(q,doc)
    return {'mode':'partial_quiescent_parallel','fingerprint':partial} if partial else None

def forward_stage_busy(doc):return bool(doc.get('forward_plan_stage'))

def fence_matches(doc,row,plan_hash):
    f=doc.get('forward_plan_stage',{})
    return isinstance(f,dict) and f.get('chapter')==row.get('chapter') and f.get('version')==row.get('version') and f.get('job')==row.get('job') and f.get('plan_sha256')==plan_hash

def forward_priority_blocked(q,doc,row):
    # Staging at a safe partial checkpoint does not grant generation time.
    if forward_stage_busy(doc):return True
    mode=row.get('owner_plan_import',{}).get('mode')
    # Independently imported metadata does not authorize a GPU or image provider.
    if mode==INDEPENDENT_298_MODE:return True
    if mode!=MODE:return False
    try:return not prior_completed(q,doc) or (row.get('chapter')==298 and not approved_chapter(q,doc,297,FORWARD[297][0]))
    except Exception:return True


def formal_exhausted(row):
    """Only durable formal exhausted 503 evidence; never reinterpret opaque old attempts."""
    from hosted_visual_planner import PLANNER_PROTOCOL_REVISION as V2,EVIDENCE_PROTOCOL_REVISION as V3
    count=row.get('planner_attempt_count');stamp=row.get('planner_attempt_finished_at');proto=row.get('planner_protocol_revision')
    if row.get('visual_input_error')!='planner_provider_503' or row.get('planner_attempted') is not True or type(count) is not int or type(stamp) not in (int,float) or stamp<=0:return False
    h=row.get('planner_evidence_revision_history',{});r=row.get('planner_revision_history',{});c=row.get('planner_503_continuation_history',{})
    if proto==V3:
        return count==3 and row.get('planner_evidence_revision_count')==1 and h.get('previous_attempt_count')==2 and h.get('previous_protocol')==V2 and h.get('new_protocol')==V3 and h.get('previous_failure')=='planner_validation_evidence' and h.get('center')==295
    if proto==V2 and count==4:
        return row.get('planner_revision_attempt_count')==1 and row.get('planner_503_continuation_count')==1 and r.get('legacy_attempt_count')==2 and r.get('new_protocol')==V2 and c.get('previous_attempt_count')==3 and c.get('previous_failure')=='planner_provider_503' and c.get('protocol')==V2
    # A terminal initial+bounded rearm with an explicit 503, not a legacy opaque error,
    # has no new provider authorization. Any active revision history must instead pass above.
    return count==2 and proto in (None,V2) and not any((h,r,c,row.get('planner_revision_attempt_count'),row.get('planner_503_continuation_count'),row.get('planner_evidence_revision_count')))

def independent_298_receipt(row):
    """Witness an opaque, historical planner record without calling it terminal.
    Only metadata intake is eligible; no attempt is rearmed or counted anew.
    Missing historical fields remain absent, not fabricated.
    """
    if row.get('chapter')!=298 or row.get('version')!=FORWARD[298][0] or row.get('state')!='queued' or row.get('phase')!='waiting_approved_visual_inputs' or row.get('planner_attempted') is not True or row.get('visual_input_error')!='planner_attempt_already_used' or type(row.get('planner_attempt_count',1)) is not int or row.get('planner_attempt_count',1)!=1 or row.get('planner_protocol_revision') is not None or row.get('groq_visual'):return None
    if any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized','planner_revision_history','planner_503_continuation_history','planner_evidence_revision_history','planner_revision_attempt_count','planner_503_continuation_count','planner_evidence_revision_count','planner_rearm_reason')):return None
    names=('planner_attempted','planner_attempt_count','planner_protocol_revision','planner_attempt_started_at','planner_attempt_finished_at','visual_input_error')
    # Strict JSON preserves missing-vs-present and protects from malformed metadata.
    for name in ('planner_attempt_started_at','planner_attempt_finished_at'):
        if name in row and (type(row[name]) not in (int,float) or not 0<row[name]<10**12):return None
    snapshot={name:row[name] for name in names if name in row}
    return {'outcome':'historical_opaque_not_reclassified','observed_attempt_count':1,'metadata_sha256':hashlib.sha256(json.dumps(snapshot,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()}

def independent_298_prior(q,doc):
    """Both prior chapters approved, and no active/unknown provider activity."""
    if not quiescent_provider(doc) or not approved_chapter(q,doc,296,PRIOR_VERSION) or not approved_chapter(q,doc,297,FORWARD[297][0]):return None
    usage=doc.get('cloudflare_image_usage',{})
    if any(a.get('status') not in ('complete','failed') for a in usage.get('attempts',{}).values()):return None
    return {'mode':'both_previous_approved','chapters':[296,297],'versions':[PRIOR_VERSION,FORWARD[297][0]]}

def admission_mode(q,ch,version,center,doc,row):
    if formal_exhausted(row):return MODE
    if valid_scope(ch,version,center) and ch==298 and independent_298_receipt(row) and independent_298_prior(q,doc):return INDEPENDENT_298_MODE
    return None

def conditions(q,ch,version,center,doc,*,reserved=False):
    from hosted_art_queue import active_art
    from hosted_batch_recovery import readiness_probe_active
    row=doc.get('art_jobs',{}).get(f'{ch}:{version}',{});rec=row.get('owner_plan_import',{})
    def checked(fn):
        try:return bool(fn())
        except Exception:return False
    current_ok=checked(lambda:bool(row) and q.eligible(row) and (cur:=q.store.catalog()['chapters'].get(str(ch),{})).get('version')==version and cur.get('archive',{}).get('state')=='verified')
    mode=admission_mode(q,ch,version,center,doc,row)
    independent=mode==INDEPENDENT_298_MODE
    previous=independent_298_prior(q,doc) if independent else prior_stage_proof(q,doc)
    allowed_reservation= rec.get('state')=='reserved' and rec.get('mode')==mode and rec.get('center')==center if reserved else not rec
    return {'fixed_forward_scope':checked(lambda:valid_scope(ch,version,center) and q.store.progress().get('current')==str(center)),
            'current_verified_rendition':current_ok,
            ('both_prior_chapters_approved' if independent else 'first_priority_296_fully_approved_or_partial_quiescent'):checked(lambda:previous is not None and (not reserved or rec.get('prior_296_stage_proof')==previous)),
            'metadata_stage_fence_available':checked(lambda:fence_matches(doc,row,rec.get('plan_sha256')) if reserved else not forward_stage_busy(doc)),
            'queued_unstarted_no_candidates':bool(row) and row.get('state')=='queued' and row.get('phase')=='waiting_approved_visual_inputs' and row.get('done')==0 and row.get('scene_mode')=='pending_semantic' and not row.get('semantic_bound') and allowed_reservation and not any(row.get(k) for k in ('candidate_batches','candidate_upload','candidate_plan_hash','claim','qa_scene_receipts','qa_publish_claim','alternate_intake','owner_plan_supersession')),
            ('independent_298_historical_opaque_receipt_preserved' if independent else 'formal_provider_exhaustion'):checked(lambda:mode is not None and (not independent or not reserved or rec.get('historical_planner_receipt')==independent_298_receipt(row))),
            'shared_worker_idle':checked(lambda:not any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized')) and row.get('groq_visual',{}).get('status') not in ('authorized','running','storage_uncertain') and not any(r.get('state')=='running' for r in doc['jobs'].values()) and not active_art(doc) and not any(r.get('phase')=='planning_visual_evidence' or independent and (any(r.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized')) or r.get('groq_visual',{}).get('status') in ('authorized','running','storage_uncertain')) for r in doc.get('art_jobs',{}).values()) and not readiness_probe_active(doc,q.clock())),
            ('independent_gpu_evidence_preserved' if independent else 'real_quota_hold_preserved'):checked(lambda:independent_gpu_evidence(doc,q.clock()) is not None and (not reserved or rec.get('prior_gpu_evidence')==independent_gpu_evidence(doc,q.clock())) if independent else real_quota_hold(doc) and (not reserved or rec.get('prior_gpu_hold')==gpu_hold(doc))),
            'no_approved_art':checked(lambda:not q.already_approved(ch,version))}
