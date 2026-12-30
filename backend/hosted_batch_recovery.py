"""One scoped owner grant for bounded eligible recovery; no provider invocation here."""
import time,uuid,math
from hosted_speaker_review import MODEL
POLICY_SECONDS=24*3600
SUCCESS_SECONDS=30*60
MAX_ACTIONS=14

def create_policy(ledger,center,*,quota_confirmed=False,clock=time.time,center_check=None):
    if quota_confirmed is not True or type(center) is not int or not 1<=center<=999999:return {'state':'held','reason':'quota_or_focus_unconfirmed'}
    now=clock();targets=list(range(center+1,min(999999,center+7)+1))
    if not targets:return {'state':'held','reason':'no_forward_chapters'}
    def op(doc):
        if doc.get('forward_plan_stage'):return False,{'state':'held','reason':'forward_metadata_stage_active'}
        if center_check is not None and center_check()!=center:return False,{'state':'held','reason':'reading_focus_changed'}
        old=doc.get('batch_recovery_policy')
        if old and old.get('center')==center:return False,{'state':'already_authorized' if now<float(old['expires_at']) else 'expired','center':center,'expires_at':old['expires_at']}
        if old:
            history=doc.setdefault('batch_recovery_history',[])
            if len(history)>=16:return False,{'state':'held','reason':'policy_history_limit'}
            history.append(old)
        policy={'id':uuid.uuid4().hex,'center':center,'targets':targets,'created_at':now,'expires_at':now+POLICY_SECONDS,'quota_confirmed':True,'max_actions':min(MAX_ACTIONS,len(targets)*2),'actions':{}}
        doc['batch_recovery_policy']=policy;return True,{'state':'authorized','center':center,'targets':targets,'expires_at':policy['expires_at']}
    return ledger.mutate(op)

def record_gemini_success(doc,now):
    # Only call after actual provider output validation + durable receipt, never on cache reuse.
    prior=doc.get('gemini_verified_success',{})
    if prior.get('model')!=MODEL or float(prior.get('at',0))<now or (float(prior.get('at',0))==now and prior.get('kind')=='synthetic_readiness'):doc['gemini_verified_success']={'model':MODEL,'at':now,'kind':'validated_work'}

def active_policy(doc,center,now):
    p=doc.get('batch_recovery_policy')
    if not isinstance(p,dict) or p.get('center')!=center or p.get('quota_confirmed') is not True or now>=float(p.get('expires_at',0)):return None
    return p

def last_provider_failure(doc):
    # Include historical pre-policy provider failures when a formal timestamp exists.
    stamps=[doc.get('gemini_last_failure_at',0)]
    for row in doc.get('art_jobs',{}).values():
        if row.get('visual_input_error') in ('planner_provider_429','planner_provider_503','planner_provider_denied','planner_provider_unavailable','planner_transport_failure','planner_response_invalid','planner_attempt_failed'):
            stamps.append(row.get('planner_attempt_finished_at',0))
    for row in doc.get('speaker_attempts',{}).values():
        if row.get('status')=='unavailable':stamps.append(row.get('finished_at',0))
    return max((float(v) for v in stamps if type(v) in (int,float) and math.isfinite(v)),default=0.)

def latest_failure(doc):
    rows=[]
    stamp=doc.get('gemini_last_failure_at',0)
    if type(stamp) in (int,float) and stamp>0 and doc.get('gemini_last_failure_code'):rows.append((float(stamp),doc['gemini_last_failure_code']))
    for row in doc.get('art_jobs',{}).values():
        code=row.get('visual_input_error');at=row.get('planner_attempt_finished_at')
        if code in ('planner_provider_429','planner_provider_503','planner_provider_denied','planner_provider_unavailable','planner_transport_failure','planner_response_invalid','planner_attempt_failed') and type(at) in (int,float) and at>0:rows.append((float(at),code))
    for row in doc.get('speaker_attempts',{}).values():
        at=row.get('finished_at')
        if row.get('status')=='unavailable' and type(at) in (int,float) and at>0:rows.append((float(at),'speaker_unavailable'))
    if not rows:return float(stamp) if type(stamp) in (int,float) else 0.,'unknown'
    latest=max(t for t,c in rows)
    if type(stamp) in (int,float) and stamp>latest:return float(stamp),'unknown'
    codes={c for t,c in rows if t==latest}
    return latest,next(iter(codes)) if len(codes)==1 else 'unknown'

def record_gemini_failure(doc,now,code='unknown'):
    if now>=last_provider_failure(doc):doc.update(gemini_last_failure_at=now,gemini_last_failure_code=code)


def ready_after(doc,failed_at,now):
    marker=doc.get('gemini_verified_success',{});stamp=marker.get('at')
    return marker.get('model')==MODEL and type(stamp) in (int,float) and math.isfinite(stamp) and type(failed_at) in (int,float) and math.isfinite(failed_at) and max(failed_at,last_provider_failure(doc))<stamp<=now and now-stamp<=SUCCESS_SECONDS and now>=max(float(doc.get('visual_planner_next_allowed',0)),float(doc.get('speaker_review_next_allowed',0)))

def permit(doc,*,policy_id,center,ch,kind,identity,failed_at,now):
    if doc.get('forward_plan_stage'):return None
    p=active_policy(doc,center,now)
    if not p or p.get('id')!=policy_id or ch not in p.get('targets',[]) or kind not in ('art','speaker') or not ready_after(doc,failed_at,now):return None
    marker=doc.get('gemini_verified_success',{});synthetic=marker.get('kind')=='synthetic_readiness'
    if synthetic and (marker.get('policy_id')!=policy_id or p.get('readiness_probe',{}).get('status')!='passed' or p['readiness_probe'].get('work_action_used')):return None
    actions=p.get('actions',{});key=f'{kind}:{ch}' # one action per stage/chapter, not per changing revision
    if key in actions or len(actions)>=int(p.get('max_actions',0)):return None
    return p,key,synthetic

def consume(permit_result,*,identity,now):
    p,key,synthetic=permit_result;p['actions'][key]={'identity':identity,'authorized_at':now}
    if synthetic:p['readiness_probe']['work_action_used']=True

def readiness_probe_active(doc,now):
    p=doc.get('batch_recovery_policy',{});return p.get('readiness_probe',{}).get('status')=='reserved' and now<float(p.get('expires_at',0))

def reserve_readiness_probe(ledger,*,policy_id,center,candidate,clock=time.time,center_check=None):
    """One synthetic request per owner grant, only after latest formal 503 cooldown."""
    now=clock();kind,ch,identity=candidate
    def op(doc):
        if doc.get('forward_plan_stage'):return False,False
        p=active_policy(doc,center,now);failure,code=latest_failure(doc)
        if not p or p.get('id')!=policy_id or p.get('readiness_probe') or (center_check and center_check()!=center) or ch not in p['targets'] or f'{kind}:{ch}' in p['actions'] or len(p['actions'])>=p['max_actions']:return False,False
        if code!='planner_provider_503' or failure<=0 or now<max(failure+1800,float(doc.get('visual_planner_next_allowed',0)),float(doc.get('speaker_review_next_allowed',0))):return False,False
        marker=doc.get('gemini_verified_success',{});stamp=marker.get('at')
        if marker.get('model')==MODEL and type(stamp) in (int,float) and failure<stamp<=now and now-stamp<=SUCCESS_SECONDS:return False,False
        if any(r.get('state')=='running' for r in doc['jobs'].values()) or any(r.get('state')=='running' or (r.get('chapter') in p['targets'] and r.get('state')=='queued' and (r.get('phase')=='planning_visual_evidence' or r.get('planner_retry_authorized') or r.get('planner_revision_authorized') or r.get('planner_503_continuation_authorized') or r.get('planner_evidence_revision_authorized') or r.get('groq_visual',{}).get('status') in ('authorized','running'))) for r in doc.get('art_jobs',{}).values()):return False,False
        if kind=='art':
            row=doc.get('art_jobs',{}).get(f'{ch}:{identity}',{})
            if row.get('state')!='queued' or int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0))!=1 or row.get('visual_input_error') not in ('planner_attempt_already_used','planner_provider_503') or (row.get('visual_input_error')=='planner_attempt_already_used' and row.get('planner_protocol_revision') in ('structured-checkpoint-v2','evidence-span-checkpoint-v3')) or row.get('done')!=0:return False,False
        elif kind=='speaker':
            row=doc['jobs'].get(str(ch),{});attempts=[a for a in doc.get('speaker_attempts',{}).values() if a.get('chapter')==ch and a.get('status')=='unavailable']
            if row.get('job')!=identity or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or len(attempts)!=1 or int(attempts[0].get('attempt_count',1))!=1:return False,False
        else:return False,False
        p['readiness_probe']={'status':'reserved','reserved_at':now,'model':MODEL,'work_action_used':False};return True,True
    return ledger.mutate(op)

def finish_readiness_probe(ledger,*,policy_id,code,clock=time.time):
    now=clock();allowed={'passed','planner_provider_503','planner_provider_429','planner_provider_denied','planner_provider_unavailable','planner_transport_failure','planner_response_invalid'}
    code=code if code in allowed else 'planner_response_invalid'
    def op(doc):
        p=doc.get('batch_recovery_policy',{});probe=p.get('readiness_probe',{})
        if p.get('id')!=policy_id or probe.get('status')!='reserved':return False,False
        probe.update(status='passed' if code=='passed' else 'failed',finished_at=now,result=code)
        if code=='passed':
            prior=doc.get('gemini_verified_success',{})
            if not (prior.get('model')==MODEL and prior.get('kind')=='validated_work' and float(prior.get('at',0))>=float(probe['reserved_at'])):doc['gemini_verified_success']={'model':MODEL,'at':now,'kind':'synthetic_readiness','policy_id':policy_id}
        else:
            record_gemini_failure(doc,now,code)
            if code in ('planner_provider_503','planner_provider_429'):doc['visual_planner_next_allowed']=max(float(doc.get('visual_planner_next_allowed',0)),now+1800)
        return True,True
    return ledger.mutate(op)

def public_status(doc,center,now):
    p=doc.get('batch_recovery_policy')
    if not p:return {'state':'not_authorized'}
    active=active_policy(doc,center,now);marker=doc.get('gemini_verified_success',{});stamp=marker.get('at');fresh=marker.get('model')==MODEL and type(stamp) in (int,float) and 0<=now-stamp<=SUCCESS_SECONDS
    cooldown=max(float(doc.get('visual_planner_next_allowed',0)),float(doc.get('speaker_review_next_allowed',0)))
    reason='focus_changed' if p.get('center')!=center else 'expired' if now>=float(p.get('expires_at',0)) else 'action_limit' if len(p.get('actions',{}))>=int(p.get('max_actions',0)) else 'provider_cooldown' if now<cooldown else 'no_recent_verified_gemini_success' if not fresh else 'later_provider_failure' if stamp<=last_provider_failure(doc) else 'eligible_checks_required'
    probe=p.get('readiness_probe',{})
    if fresh and marker.get('kind')=='synthetic_readiness' and probe.get('work_action_used'):reason='synthetic_action_used_waiting_validated_work'
    elif probe.get('status')=='failed' and not fresh:reason='synthetic_probe_failed_no_retry'
    elif probe.get('status')=='reserved':reason='synthetic_probe_reserved_no_retry'
    return {'state':'active' if active else 'expired_or_focus_changed','readiness_kind':marker.get('kind','validated_work') if fresh else None,'synthetic_probe_state':probe.get('status','not_attempted'),'synthetic_probe_result':probe.get('result'),'synthetic_action_used':bool(probe.get('work_action_used')),'reason':reason,'cooldown_until':cooldown if now<cooldown else None,'center':p.get('center'),'targets':p.get('targets',[]),'expires_at':p.get('expires_at'),'actions_used':len(p.get('actions',{})),'max_actions':p.get('max_actions'),'recent_verified_gemini_success':bool(fresh),'gemini_success_at':stamp if fresh else None,'automatic_gpu_resume':False}
