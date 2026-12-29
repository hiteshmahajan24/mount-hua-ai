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

