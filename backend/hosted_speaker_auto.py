"""Opt-in durable speaker review before any new GPU allocation.

One external request per exact source+legacy analysis+reviewer content hash.
Reservation is persisted before network access; uncertain crash is not retried.
All model evidence receipts remain in the existing encrypted job ledger.
"""
import hashlib,json,os,time
from hosted_speaker_review import MODEL,apply_artifact,review_gemini,GeminiSpeakerIssue,review_groq
from services.private_archive import ArchiveError
SPEAKER_REARM_COOLDOWN=30*60

def content_hash(raw,legacy):
    return hashlib.sha256(json.dumps({'source':raw,'legacy':legacy,'model':MODEL,'review_schema':1},sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()

MANUAL_OWNER_299='owner_reviewed_299_source_v1'
KNOWN_299_SOURCE_SHA='eb64f1db97a35236ae243c39754f228f4e11d934eeeff5398927bb16452d6f9b'
KNOWN_299_AMBIGUOUS_CUE='13435:13496'
KNOWN_299_AMBIGUOUS_SPANS=((13296,13433),(13498,13620))
AMBIGUITY_MODE_299='source_intentionally_ambiguous_narrator_neutral_v1'
HIGH_CORRECTION_MODE_299='source_explicit_high_speaker_correction_v1'
KNOWN_299_HIGH_SOURCE_SHA='eb64f1db97a35236ae243c39754f228f4e11d934eeeff5398927bb16452d6f9b'
KNOWN_299_HIGH_CUE='528:554'
KNOWN_299_HIGH_CUE_SHA='67d25a8877ba3f9d7876ab587592c8c4d6c2b8d512fc4b83af41131fb767a693'
KNOWN_299_HIGH_SPANS=((447,526,'94b2ddf453d2969894f981a4ef79f1bf3362c01159181559d69bda66fe45f06c'),(556,618,'48e3e195285d10bfff3c0d0db077b1edf22fbe473ea5f2070d5fb51590a79ef6'))

def manual_source_identity(source,ch):
    from hosted_visual_worker import canonical,digest
    archive=source.get();raw=archive['raw'][str(ch)];raw=raw.get('text') if isinstance(raw,dict) else raw;legacy=archive['plans'][str(ch)];plan=source.plan(ch)
    if not isinstance(raw,str) or not raw or not isinstance(legacy,list) or not legacy or not isinstance(plan,list) or not plan:raise ArchiveError('Manual source unavailable')
    identity={'source_sha256':digest(raw.encode('utf-8')),'legacy_plan_sha256':digest(canonical(legacy)),'base_plan_sha256':digest(canonical(plan)),'provider_attempt_identity':content_hash(raw,legacy)}
    return raw,legacy,plan,identity

def intentional_ambiguity_299(raw,base,decision):
    """One exact source-reviewed ambiguous thought; preserve speaker unknown and words.
    This does not turn ordinary unresolved cues into renderable speech.
    """
    from hosted_visual_worker import digest
    from hosted_speaker_attribution import UNKNOWN
    from copy import deepcopy
    if decision is None:return base,None
    required={'confirm_source_uncertainty','mode','cue','source_sha256','cue_sha256','evidence','speaker','kind','voice','delivery'}
    if not isinstance(decision,dict) or set(decision)!=required or decision['confirm_source_uncertainty'] is not True or decision['mode']!=AMBIGUITY_MODE_299 or decision['cue']!=KNOWN_299_AMBIGUOUS_CUE or decision['source_sha256']!=KNOWN_299_SOURCE_SHA or digest(raw.encode('utf-8'))!=KNOWN_299_SOURCE_SHA or decision['speaker']!=UNKNOWN or decision['kind']!='thought' or decision['voice']!='am_adam' or decision['delivery']!='narrator_neutral':raise ArchiveError('Exact intentionally ambiguous source decision required')
    start,end=map(int,KNOWN_299_AMBIGUOUS_CUE.split(':'));expected=[{'start':a,'end':b,'sha256':digest(raw[a:b].encode('utf-8'))} for a,b in KNOWN_299_AMBIGUOUS_SPANS]
    if not 0<=start<end<=len(raw) or decision['cue_sha256']!=digest(raw[start:end].encode('utf-8')) or decision['evidence']!=expected or len(expected)!=2 or not (expected[0]['end']<=start and end<=expected[1]['start']):raise ArchiveError('Exact ambiguity evidence changed')
    matches=[c for c in base if c.get('source_start')==start and c.get('source_end')==end]
    if len(matches)!=1:raise ArchiveError('Ambiguous source cue changed')
    cue=matches[0]
    if cue.get('kind')!='thought' or cue.get('speaker')!=UNKNOWN or cue.get('voice')!='am_adam' or cue.get('attribution',{}).get('confidence')!='unresolved' or cue.get('text')!=raw[start:end] or not isinstance(cue.get('spoken_text'),str) or not cue['spoken_text'] or cue.get('qwen_voice','Ryan')!='Ryan' or cue.get('emotion')!='neutral':raise ArchiveError('Ambiguous cue already changed or unsupported')
    revised=deepcopy(base);target=next(c for c in revised if c['source_start']==start and c['source_end']==end)
    target['attribution']={'confidence':'source_intentionally_ambiguous','method':AMBIGUITY_MODE_299,'individual_identity':'unresolved_intentional','cue_sha256':decision['cue_sha256'],'evidence':deepcopy(expected),'delivery':'narrator_neutral'}
    # Only annotation, not spoken text, kind, voice, actor or cue timing changes.
    return revised,deepcopy(decision)

def explicit_high_correction_299(raw,base,proof,decision):
    """One independently read exact source contradiction, not a generic high override."""
    from copy import deepcopy
    from hosted_visual_worker import digest
    from hosted_cast_review import qwen_voice_for
    if decision is None:return base,None
    a,b=map(int,KNOWN_299_HIGH_CUE.split(':'))
    evidence=[{'start':x,'end':y,'sha256':h} for x,y,h in KNOWN_299_HIGH_SPANS]
    expected={'confirm_source_correction':True,'mode':HIGH_CORRECTION_MODE_299,'cue':KNOWN_299_HIGH_CUE,'source_sha256':KNOWN_299_HIGH_SOURCE_SHA,'cue_sha256':KNOWN_299_HIGH_CUE_SHA,'evidence':evidence,'from_speaker':'Chung Myung','from_voice':'am_puck','speaker':'Lee Song-Baek','voice':'am_liam','kind':'dialogue'}
    if not isinstance(decision,dict) or decision.get('confirm_source_correction') is not True or decision!=expected or not 0<=a<b<=len(raw) or digest(raw.encode('utf-8'))!=KNOWN_299_HIGH_SOURCE_SHA or digest(raw[a:b].encode('utf-8'))!=KNOWN_299_HIGH_CUE_SHA or len(evidence)!=2 or not (0<=evidence[0]['start']<evidence[0]['end']<=a<b<=evidence[1]['start']<evidence[1]['end']<=len(raw)) or any(digest(raw[x['start']:x['end']].encode('utf-8'))!=x['sha256'] for x in evidence):raise ArchiveError('Exact named-source high correction required')
    lee=[r for r in proof.get('roles',[]) if r.get('speaker')=='Lee Song-Baek']
    if len(lee)!=1 or lee[0].get('state')!='verified' or lee[0].get('voice')!='am_liam' or lee[0].get('qwen_preset')!='Aiden':raise ArchiveError('Exact prior Lee voice unverified')
    cues=[c for c in base if c.get('source_start')==a and c.get('source_end')==b]
    if len(cues)!=1:raise ArchiveError('High correction cue identity changed')
    cue=cues[0]
    if cue.get('speaker')!='Chung Myung' or cue.get('voice')!='am_puck' or cue.get('kind')!='dialogue' or cue.get('attribution',{}).get('confidence')!='high' or cue.get('text')!=raw[a:b] or cue.get('spoken_text')!=raw[a+1:b-1] or qwen_voice_for(cue)!='Dylan':raise ArchiveError('Current high contradiction cue changed')
    revised=deepcopy(base);target=next(c for c in revised if c['source_start']==a and c['source_end']==b)
    target.update(speaker='Lee Song-Baek',voice='am_liam',qwen_voice='Aiden')
    target['attribution']={'confidence':'local_context_review','method':HIGH_CORRECTION_MODE_299,'prior_speaker':'Chung Myung','prior_voice':'am_puck','prior_confidence':'high','cue_sha256':KNOWN_299_HIGH_CUE_SHA,'evidence':deepcopy(evidence)}
    # Only named actor + exact approved voice and attribution change, not cue
    # text, source boundaries, kind, emotion, speed or neighboring dialogue.
    return revised,deepcopy(decision)

def validate_owner_299(source,proof,decisions,ambiguity=None,high_correction=None):
    from hosted_local_speaker_review import make_local_receipt,apply_local_receipt
    from hosted_speaker_attribution import canonical as speaker_name,key,VOICE
    from hosted_cast_review import VOICE as PRESET_MAP
    from hosted_visual_worker import canonical,digest
    if not isinstance(proof,dict) or proof.get('state')!='verified' or proof.get('chapter')!=298 or proof.get('version')!='ce9a39725690455cb71592be5f0302e8' or {r.get('speaker') for r in proof.get('roles',[])}!={'Lee Song-Baek','Unnamed tournament audience / crowd'} or any(r.get('state')!='verified' or PRESET_MAP.get(r.get('voice'))!=r.get('qwen_preset') for r in proof['roles']):raise ArchiveError('Prior owner-reviewed voices unverified')
    prior={key(r['speaker']):r['voice'] for r in proof['roles']};raw,legacy,plan,identity=manual_source_identity(source,299)
    # Use only stable named voice mappings or the two exact approved prior roles.
    if not isinstance(decisions,list) or len(decisions)>301:raise ArchiveError('Invalid owner review decisions')
    for r in decisions:
        if not isinstance(r,dict) or not isinstance(r.get('speaker'),str):raise ArchiveError('Invalid owner review decision')
        if identity['source_sha256']==KNOWN_299_HIGH_SOURCE_SHA and r.get('id')==KNOWN_299_HIGH_CUE:raise ArchiveError('Known high contradiction requires separate exact correction')
        actor=key(speaker_name(r['speaker']));expected=prior.get(actor,VOICE.get(actor))
        if expected is None or r.get('voice')!=expected:raise ArchiveError('Owner review voice mapping changed')
    receipt=make_local_receipt(raw,legacy,plan,decisions,reviewed=True);resolved=apply_local_receipt(raw,legacy,plan,receipt);resolved,ambiguity_record=intentional_ambiguity_299(raw,resolved,ambiguity);resolved,high_record=explicit_high_correction_299(raw,resolved,proof,high_correction);unresolved=[f"{c['source_start']}:{c['source_end']}" for c in resolved if c['attribution']['confidence']=='unresolved']
    # This exact source's independently flagged final thought must receive an
    # explicit source-grounded decision even if a future analyzer labels it
    # narration. Unreviewed ambiguity cannot silently become renderable.
    if identity['source_sha256']==KNOWN_299_SOURCE_SHA and KNOWN_299_AMBIGUOUS_CUE not in {r['id'] for r in receipt['decisions']} and ambiguity_record is None and KNOWN_299_AMBIGUOUS_CUE not in unresolved:unresolved.append(KNOWN_299_AMBIGUOUS_CUE)
    if identity['source_sha256']==KNOWN_299_HIGH_SOURCE_SHA and high_record is None and KNOWN_299_HIGH_CUE not in unresolved:unresolved.append(KNOWN_299_HIGH_CUE)
    return identity,receipt,resolved,unresolved,ambiguity_record,high_record

def apply_owner_299(source,doc,record):
    from hosted_visual_worker import canonical,digest
    from hosted_local_speaker_review import apply_local_receipt
    if not isinstance(record,dict) or record.get('mode')!=MANUAL_OWNER_299 or record.get('state')!='complete' or record.get('chapter')!=299:raise ArchiveError('Owner receipt unverified')
    raw,legacy,plan,identity=manual_source_identity(source,299)
    if record.get('identity')!=identity or record.get('receipt_sha256')!=digest(canonical(record.get('receipt'))) or record.get('prior_proof_sha256')!=digest(canonical(record.get('prior_proof'))):raise ArchiveError('Owner receipt identity changed')
    attempt=doc.get('speaker_attempts',{}).get(identity['provider_attempt_identity'],{})
    if attempt.get('status')!='unavailable' or attempt.get('chapter')!=299 or attempt.get('groq_attempt') or digest(canonical(attempt))!=record.get('historical_attempt_sha256'):raise ArchiveError('Historical speaker attempt changed')
    # Revalidate both actual source plans, exact prior archived source-reviewed
    # mapping snapshot, and every literal source evidence span before rendering.
    p_raw,_,p_plan,_=manual_source_identity(source,298);proof=record['prior_proof']
    if digest(p_raw.encode('utf-8'))!=proof.get('source_sha256') or digest(canonical(p_plan))!=proof.get('plan_sha256'):raise ArchiveError('Prior voice source changed')
    old=record['receipt'];decisions=[{k:v for k,v in row.items() if k not in ('evidence_sha256','individual_identity')} for row in old['decisions']];_,verified,resolved,unresolved,ambiguity_record,high_record=validate_owner_299(source,proof,decisions,record.get('ambiguity'),record.get('high_correction'))
    if verified!=old or ambiguity_record!=record.get('ambiguity') or high_record!=record.get('high_correction') or (high_record is not None and record.get('high_correction_sha256')!=digest(canonical(high_record))) or unresolved or digest(canonical(resolved))!=record.get('resolved_plan_sha256'):raise ArchiveError('Owner receipt remains incomplete')
    cast=record.get('cast_receipt')
    if cast is not None:
        from hosted_cast_review import make_cast_receipt,apply_cast_receipt
        if make_cast_receipt(raw,resolved,cast.get('scenes'),[])!=cast or cast.get('remaining_collisions'):raise ArchiveError('Owner cast receipt unverified')
        resolved=apply_cast_receipt(raw,resolved,cast)
    elif nearby_collisions(resolved):raise ArchiveError('Owner cast review incomplete')
    return resolved

class DurableSpeakerReviewer:
    def __init__(self,ledger,provider,clock=time.time,groq=None):
        self.ledger=ledger;self.provider=provider;self.clock=clock;self.groq=groq
    def reserve(self,digest,ch):
        now=self.clock()
        def op(doc):
            attempts=doc.setdefault('speaker_attempts',{})
            if not isinstance(attempts,dict):raise ArchiveError('Invalid speaker attempt ledger')
            old=attempts.get(digest)
            if old and old.get('groq_attempt',{}).get('status')=='authorized':
                from hosted_groq_review import reserve_request
                if not reserve_request(doc,now):return False,{'status':'cooldown'}
                old['groq_attempt'].update(status='reserved',started_at=now)
                return True,{'status':'groq_start'}
            if old is not None and old.get('status')!='rearmed':return False,dict(old)
            if old is None and any(a.get('chapter')==ch and (a.get('status')=='rearmed' or a.get('groq_attempt')) for a in attempts.values()):return False,{'status':'rearm_source_changed'}
            from hosted_batch_recovery import readiness_probe_active
            if readiness_probe_active(doc,now) or now<float(doc.get('speaker_review_next_allowed',0)):return False,{'status':'cooldown'}
            # Durable claim first, so concurrent or lost responses do not retry.
            count=int(old.get('attempt_count',1)) if old else 0
            if old and count!=1:return False,dict(old)
            attempts[digest]={'status':'reserved','chapter':ch,'at':now,'attempt_count':count+1}
            doc['speaker_review_next_allowed']=now+60
            return True,{'status':'start'}
        return self.ledger.mutate(op)
    def rearm_unavailable(self,ch,*,provider_ready=False,eligible=None,batch_policy_id=None,batch_center=None,batch_center_check=None):
        if provider_ready is not True:return {'state':'held','reason':'provider_not_confirmed'}
        now=self.clock()
        def op(doc):
            row=doc.get('jobs',{}).get(str(ch));attempts=doc.get('speaker_attempts',{})
            if not row or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or (eligible and not eligible(row)):return False,{'state':'held','reason':'not_rearmable'}
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or any(r.get('state')=='running' for r in doc.get('art_jobs',{}).values()):return False,{'state':'held','reason':'shared_worker_active'}
            matches=[a for a in attempts.values() if a.get('chapter')==ch and a.get('status')=='unavailable']
            if len(matches)!=1 or any(a.get('chapter')==ch and a.get('status') in ('reserved','rearmed','complete') for a in attempts.values()):return False,{'state':'held','reason':'attempt_ambiguous'}
            attempt=matches[0];count=int(attempt.get('attempt_count',1))
            if attempt.get('groq_attempt') or attempt.get('failure_code') in ('speaker_provider_429','speaker_provider_denied','speaker_provider_unavailable'):return False,{'state':'held','reason':'provider_or_groq_hold'}
            if count!=1:return False,{'state':'held','reason':'retry_limit'}
            if now<float(attempt.get('finished_at',attempt.get('at',now)))+SPEAKER_REARM_COOLDOWN or now<float(doc.get('speaker_review_next_allowed',0)):return False,{'state':'held','reason':'cooldown'}
            if batch_policy_id is not None:
                from hosted_batch_recovery import permit,consume
                if batch_center_check is None or batch_center_check()!=batch_center:return False,{'state':'held','reason':'batch_focus_changed'}
                failed_at=float(attempt.get('finished_at',attempt.get('at',now)))
                grant=permit(doc,policy_id=batch_policy_id,center=batch_center,ch=ch,kind='speaker',identity=row.get('job'),failed_at=failed_at,now=now)
                if not grant:return False,{'state':'held','reason':'batch_readiness_unconfirmed'}
                consume(grant,identity=row.get('job'),now=now)
            attempt.update(status='rearmed',attempt_count=count,owner_rearmed_at=now)
            row.update(state='queued',phase='speaker_review_rearmed',updated=now)
            return True,{'state':'rearmed','chapter':ch,'attempt_count':count}
        return self.ledger.mutate(op)
    def finish(self,digest,receipt=None,*,code=None):
        now=self.clock()
        def op(doc):
            row=doc.get('speaker_attempts',{}).get(digest)
            if not row or row.get('status')!='reserved':raise ArchiveError('Speaker attempt identity changed')
            row['status']='complete' if receipt is not None else 'unavailable'
            row['finished_at']=now
            if code in ('speaker_provider_503','speaker_provider_429','speaker_provider_denied','speaker_provider_unavailable'):row['failure_code']=code
            if receipt is not None:
                row['receipt']=receipt
                from hosted_batch_recovery import record_gemini_success
                record_gemini_success(doc,now)
            else:
                doc['speaker_review_next_allowed']=max(float(doc.get('speaker_review_next_allowed',0)),now+300)
                from hosted_batch_recovery import record_gemini_failure
                record_gemini_failure(doc,now,'speaker_unavailable')
            return True,dict(row)
        return self.ledger.mutate(op)
    def authorize_groq(self,ch,*,free_confirmed=False,eligible=None):
        from hosted_groq_review import MODEL as GROQ_MODEL,PROTOCOL
        if free_confirmed is not True or self.groq is None:return {'state':'held','reason':'groq_not_configured'}
        now=self.clock()
        def op(doc):
            row=doc.get('jobs',{}).get(str(ch));attempts=[a for a in doc.get('speaker_attempts',{}).values() if a.get('chapter')==ch]
            if not row or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or not eligible or not eligible(row) or len(attempts)!=1:return False,{'state':'held','reason':'not_eligible'}
            old=attempts[0]
            if old.get('status')!='unavailable' or old.get('failure_code')!='speaker_provider_503' or old.get('groq_attempt') or old.get('attempt_count',1)!=1:return False,{'state':'held','reason':'not_formal_503'}
            if any(r.get('state')=='running' for r in doc['jobs'].values()) or any(r.get('state')=='running' for r in doc.get('art_jobs',{}).values()) or now<max(float(old.get('finished_at',now))+SPEAKER_REARM_COOLDOWN,float(doc.get('speaker_review_next_allowed',0))) or doc.get('groq_usage',{}).get('hold'):return False,{'state':'held','reason':'cooldown_or_worker_active'}
            old['groq_attempt']={'status':'authorized','model':GROQ_MODEL,'protocol':PROTOCOL,'authorized_at':now};row.update(state='queued',phase='speaker_groq_authorized',updated=now);return True,{'state':'groq_authorized','chapter':ch}
        return self.ledger.mutate(op)
    def finish_groq(self,digest,receipt=None,code=None):
        from hosted_groq_review import record_failure
        now=self.clock()
        def op(doc):
            row=doc.get('speaker_attempts',{}).get(digest,{});grant=row.get('groq_attempt',{})
            if grant.get('status')!='reserved':raise ArchiveError('Groq speaker claim changed')
            grant.update(status='complete' if receipt is not None else 'failed',finished_at=now)
            if receipt is not None:grant['receipt']=receipt
            else:grant['failure_code']=code;record_failure(doc,code,now)
            return True,dict(row)
        return self.ledger.mutate(op)
    def resolve(self,source,ch):
        if ch==299:
            doc=self.ledger.read()[0];manual=doc.get('manual_owner_speaker_reviews',{}).get('299')
            if manual is not None:
                try:plan=apply_owner_299(source,doc,manual)
                except (ArchiveError,ValueError,TypeError,KeyError):return {'plan':None,'deferred':False,'audit':{'review_status':'owner_receipt_unverified','legacy_fallback':False,'manual_owner_receipt':True}}
                return {'plan':plan,'deferred':False,'audit':{'review_status':'verified_owner_source_receipt','unresolved':0,'total':len(plan),'legacy_fallback':False,'manual_owner_receipt':True,'manual_cast_verified':manual.get('cast_receipt') is not None}}
        if ch<getattr(source,'min_chapter',1):
            return {'plan':source.render_plan(ch),'deferred':False,'audit':{'review_status':'outside_requested_scope','legacy_fallback':False}}
        plan=source.plan(ch)
        count=sum(c['attribution']['confidence']=='unresolved' for c in plan)
        if not count:return {'plan':plan,'deferred':False,'audit':{'review_status':'verified','unresolved':0,'total':len(plan),'legacy_fallback':False}}
        doc=source.get();legacy=doc['plans'][str(ch)]
        if source.has_review(ch):return {'plan':None,'deferred':False,'audit':{'review_status':'reviewed_receipt_incomplete','unresolved':count,'total':len(plan),'legacy_fallback':False}}
        raw=doc['raw'][str(ch)];raw=raw.get('text') if isinstance(raw,dict) else raw
        digest=content_hash(raw,legacy)
        attempt=self.reserve(digest,ch)
        if attempt.get('status')=='cooldown':
            return {'plan':None,'deferred':True,'audit':{'review_status':'cooldown','unresolved':count,'total':len(plan),'legacy_fallback':False}}
        if attempt.get('status')=='start':
            try:
                receipt=self.provider(raw,legacy,plan)
                apply_artifact(raw,legacy,plan,receipt)
            except GeminiSpeakerIssue as exc:attempt=self.finish(digest,code=exc.code)
            except Exception:
                # No response/error bodies or keys enter the ledger/logs.
                attempt=self.finish(digest)
            else:attempt=self.finish(digest,receipt)
        if attempt.get('status')=='groq_start':
            from hosted_groq_review import MODEL as GROQ_MODEL,GroqIssue
            try:
                receipt=review_groq(raw,legacy,plan,self.groq);apply_artifact(raw,legacy,plan,receipt,model=GROQ_MODEL)
            except GroqIssue as exc:attempt=self.finish_groq(digest,code=exc.code)
            except Exception:attempt=self.finish_groq(digest,code='groq_validation_failed')
            else:attempt=self.finish_groq(digest,receipt)
        groq_attempt=attempt.get('groq_attempt',{})
        if groq_attempt.get('status')=='complete':
            from hosted_groq_review import MODEL as GROQ_MODEL
            plan=apply_artifact(raw,legacy,plan,groq_attempt['receipt'],model=GROQ_MODEL);count=sum(c['attribution']['confidence']=='unresolved' for c in plan)
            return {'plan':plan if not count else None,'deferred':False,'audit':{'review_status':'verified' if not count else 'partial','unresolved':count,'total':len(plan),'legacy_fallback':False}}
        if groq_attempt:return {'plan':None,'deferred':False,'audit':{'review_status':'provider_unavailable','unresolved':count,'total':len(plan),'legacy_fallback':False}}
        if attempt.get('status')=='complete':
            plan=apply_artifact(raw,legacy,plan,attempt['receipt'])
            count=sum(c['attribution']['confidence']=='unresolved' for c in plan)
            if not count:return {'plan':plan,'deferred':False,'audit':{'review_status':'verified','unresolved':0,'total':len(plan),'legacy_fallback':False}}
            status='partial'
        else:status='provider_unavailable' if attempt.get('status')=='unavailable' else 'attempt_already_reserved'
        shadow=source.mode=='shadow' and int(attempt.get('attempt_count',1))<2
        return {'plan':legacy if shadow else None,'deferred':False,
                'audit':{'review_status':status,'unresolved':count,'total':len(plan),'legacy_fallback':shadow}}

def configured_reviewer(ledger):
    """No external call nor credential copying unless all owner-confirmed flags exist."""
    key=os.environ.get('MOUNT_HUA_GEMINI_REVIEW_KEY')
    if not key or os.environ.get('MOUNT_HUA_GEMINI_REVIEW_FREE_CONFIRMED')!='1' or os.environ.get('MOUNT_HUA_GEMINI_REVIEW_TEXT_CONSENT')!='1':return None
    def provider(raw,legacy,plan):
        return review_gemini(raw,legacy,plan,key,free_confirmed=True,text_consent=True)
    from hosted_groq_review import configured_client,GroqIssue
    try:groq=configured_client('speaker')
    except GroqIssue:groq=None
    return DurableSpeakerReviewer(ledger,provider,groq=groq)


def nearby_collisions(plan):
    """Conservative proxy for a dialogue scene; report, never guess a new actor."""
    from hosted_cast_review import qwen_voice_for
    from hosted_speaker_attribution import key,UNKNOWN
    pairs=set()
    for i,a in enumerate(plan):
        if a.get('kind') not in ('dialogue','thought','remembered_dialogue') or key(a['speaker'])==key(UNKNOWN):continue
        for b in plan[i+1:]:
            if b['source_start']-a['source_end']>1000:break
            if b.get('kind') not in ('dialogue','thought','remembered_dialogue') or key(b['speaker'])==key(UNKNOWN) or key(a['speaker'])==key(b['speaker']):continue
            if qwen_voice_for(a)==qwen_voice_for(b):pairs.add(tuple(sorted((key(a['speaker']),key(b['speaker'])))))
    return pairs

def future_cast(ledger,plan,ch):
    """Preserve incumbent voices; reserve one profile-backed rival preset only
    when every nearby speaking scene can use it without a new collision."""
    from copy import deepcopy
    from hosted_speaker_attribution import key
    actor='jin geum ryong';incumbent='baek cheon'
    revised=deepcopy(plan)
    registry=ledger.read()[0].get('speaker_cast_registry',{})
    if not isinstance(registry,dict):raise ArchiveError('Invalid private cast registry')
    existing=registry.get(actor)
    if existing:
        if existing.get('voice')!='Aiden' or existing.get('profile')!='elite_prodigy':raise ArchiveError('Unverified persisted voice profile')
        for c in revised:
            if key(c['speaker'])==actor:c['qwen_voice']='Aiden'
    pairs=nearby_collisions(revised)
    if tuple(sorted((actor,incumbent))) in pairs and not existing:
        candidate=deepcopy(revised)
        for c in candidate:
            if key(c['speaker'])==actor:c['qwen_voice']='Aiden'
        newpairs=nearby_collisions(candidate)
        if not any(actor in x for x in newpairs):
            def op(doc):
                casts=doc.setdefault('speaker_cast_registry',{})
                old=casts.get(actor)
                entry={'voice':'Aiden','profile':'elite_prodigy','from_chapter':ch}
                if old:
                    if old.get('voice')!='Aiden' or old.get('profile')!='elite_prodigy':raise ArchiveError('Persisted cast changed')
                    return False,None
                casts[actor]=entry;return True,None
            ledger.mutate(op);revised=candidate;pairs=newpairs
    return revised,{'cast_collisions':len(pairs),'cast_review_required':bool(pairs)}

