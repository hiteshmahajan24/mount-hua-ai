"""Source-only forward grant contract. Not installed or enabled in the live app.

A single explicit owner policy, one dynamic next chapter, exact verified
predecessor publication/QA, archived audio timing and V4 plan, immutable CF
account/day/token/meter and approved original crop profile. The future runner
must adopt the grant and add its own per-scene reservation/checkpoint receipts;
this module never submits inference or claims a running provider.
"""
import copy,json,os,re,time,uuid
from dataclasses import replace
from hosted_story_art import ArtError,parse_final_cues
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest,PlannerCheckpoint
from hosted_visual_planner import RANGE_PROTOCOL_REVISION,range_checkpoint_ready,restore_range_plan
from hosted_forward_owner_plan import approved_chapter
from hosted_alt_candidate import reference_metadata,plan_hash
from hosted_cf_298_epoch import legacy_digest,_proof
from services.private_archive import ArchiveError
import hosted_cloudflare_image as cf

FLAG='MOUNT_HUA_CF_FORWARD_CHAIN_ENABLED'
MODE='cf_forward_successor_grant_v1'
POLICY_MODE='cf_forward_owner_policy_v1'
MIN_CH=299;MAX_CH=302;FIRST_PREDECESSOR=298;CENTER=295;CAP=9000

def held(code):raise cf.Held(code)
def hexid(x,n):return isinstance(x,str) and re.fullmatch('[0-9a-f]{%d}'%n,x) is not None

def cfg_valid(cfg,now):return os.getenv(FLAG)=='1' and cfg.valid(now) and 0<cfg.budget<=CAP

def _settled(usage,day):
    # Historical denied requests remain intact; all CURRENT day receipts must be
    # terminal successful before a new successor. No key rotation or reset.
    if cf.provider_active(usage) or usage.get('analytics_block',{}).get('day')==day:return False
    covered=cf.covered_receipts(usage,day)
    return bool(covered) and all(a['status']=='complete' for a in covered) and sum(a['neurons'] for a in covered)==usage.get('days',{}).get(day)

def _prior_epoch(usage):
    initial=usage.get('scene_epoch_298',{});chain=usage.get('forward_chain',{});epochs=chain.get('epochs',{})
    if not isinstance(epochs,dict) or set(epochs)!={str(ch) for ch in range(MIN_CH,MIN_CH+len(epochs))} or len(epochs)>MAX_CH-MIN_CH+1:return None
    def complete(e,mode,ch):return isinstance(e,dict) and e.get('mode')==mode and e.get('chapter')==ch and e.get('state')=='complete' and not e.get('hold') and e.get('reason')=='visual_qa_required' and e.get('center')==CENTER and hexid(e.get('id'),32)
    if not complete(initial,'cf_independent_298_epoch_v1',FIRST_PREDECESSOR):return None
    previous=initial;seen={initial['id']}
    for ch in range(MIN_CH,MIN_CH+len(epochs)):
        e=epochs[str(ch)];p=e.get('predecessor',{})
        if not complete(e,MODE,ch) or e['id'] in seen or p.get('epoch_id')!=previous['id'] or p.get('chapter')!=previous['chapter'] or p.get('version')!=previous['version'] or any(e.get(k)!=initial.get(k) for k in ('day','budget','center')):return None
        seen.add(e['id']);previous=e
    return previous

def _epoch_scope(usage,q,cfg,now):
    today=cf.day(now);initial=usage.get('scene_epoch_298',{});p=initial.get('reference_proof',{});pre=usage.get('runtime_preflights',{}).get(today,{})
    acct=digest(cfg.account.encode());fp=cf.credential_fingerprint(q,cfg)
    if not cfg_valid(cfg,now) or usage.get('account')!=acct or initial.get('day')!=today or initial.get('budget')!=cfg.budget or initial.get('legacy_sha256')!=legacy_digest(usage,today) or p.get('credential_fingerprint')!=fp or pre.get('credential_fingerprint')!=fp or pre.get('state')!='complete' or pre.get('day')!=today or pre.get('account')!=acct or pre.get('model')!=cf.MODEL or pre.get('catalog_http_status')!=200 or pre.get('analytics_http_status')!=200 or pre.get('recorded_count')!=0 or pre.get('recorded_neurons_decimal')!='0' or p.get('preflight_sha256')!=digest(canonical(pre)):return None
    base=usage.get('analytics_baselines',{}).get(today,{});proofs=usage.get('analytics_reconciliations',{}).get(today,[])
    if base.get('day')!=today or base.get('account')!=acct or base.get('count')!=0 or base.get('neurons_micro')!=0 or base.get('budget')!=cfg.budget or base.get('external_reserved_neurons',cf.MAX_DAILY_NEURONS)+cfg.budget>cf.MAX_DAILY_NEURONS or not isinstance(proofs,list) or not proofs:return None
    return {'account':acct,'day':today,'budget':cfg.budget,'credential_fingerprint':fp,'legacy_sha256':initial['legacy_sha256'],'initial_epoch_id':initial['id'],'preflight_sha256':digest(canonical(pre))}

def approved_crop_profile(index,crops,read_original):
    """Only explicitly reviewed original-image SHA+crop coordinates, no face search."""
    crops=cf.validate_crop_config(crops);result={}
    for name,crop in crops.items():
        rec=index['refs'].get(name,{})
        if reference_metadata(name,rec)!=crop['sha256']:held('cf_forward_crop_scope_not_verified')
        # Existing strict PNG verifier and crop-bound check; actual bytes never persisted here.
        b=read_original(name,rec);spec={'characters':[{'id':name,'region':[0.,0.,1.,1.]}]}
        if digest(b)!=crop['sha256']:held('cf_forward_crop_scope_not_verified')
        cf.reference_inputs(spec,{name:b},{name:crop});result[name]=copy.deepcopy(crop)
    return result

def select_scene_crops(specs,profile):
    """Preserve ALL original refs. Optional approved face crop is deterministic.
    For >capacity, use only a unique visibly dominant approved cast region;
    otherwise no optional crop rather than omit a character or guess focus.
    """
    profile=cf.validate_crop_config(profile);selections={}
    for spec in specs:
        chars=spec['characters'];ids=[c['id'] for c in chars]
        if not 0<=len(ids)<=3 or len(ids)!=len(set(ids)):held('cf_forward_crop_scope_not_verified')
        options=[c for c in chars if c['id'] in profile];space=4-len(ids)
        if len(options)<=space:selected=[c['id'] for c in options]
        else:
            def area(c):a,b,x,y=c['region'];return (x-a)*(y-b)
            ordered=sorted(chars,key=area,reverse=True)
            selected=[ordered[0]['id']] if space==1 and ordered[0]['id'] in profile and area(ordered[0])>area(ordered[1])+0.05 else []
        selections[spec['id']]=selected
    return selections

def _publication(q,doc,prior,verify_publication):
    ch=prior['chapter'];v=prior['version'];row=doc.get('art_jobs',{}).get(f'{ch}:{v}',{});usage=doc.get('cloudflare_image_usage',{})
    if ch==298:
        if not approved_chapter(q,doc,ch,v):held('cf_forward_predecessor_not_published')
    else:
        # Future new epoch must have actual immutable per-scene QA receipts;
        # never label automatic planner receipt as an owner-reviewed draft.
        from hosted_visual_qa import CHECKS,scene_fingerprint
        pointer=q.approved_art().get(str(ch),{}) if q.approved_art else {};reviews=row.get('qa_scene_receipts',{});ids=[s['id'] for s in row.get('scenes',[])]
        if row.get('state')!='complete' or row.get('phase')!='approved_in_drive' or pointer.get('version')!=v or pointer.get('revision')!=row.get('art_revision') or not pointer.get('id') or set(reviews)!=set(ids) or len(ids)!=row.get('total'):held('cf_forward_predecessor_not_published')
        if any(reviews[s].get('decision')!='approve' or reviews[s].get('scope')!='exact_scene_qa_v1' or reviews[s].get('candidate')!=scene_fingerprint(row,s) or set(reviews[s].get('checks',[]))!=set(CHECKS) for s in ids):held('cf_forward_predecessor_not_published')
    if any(prior.get(k)!=row.get(f) for k,f in (('art_revision','art_revision'),('cue_hash','cue_hash'),('plan_hash','candidate_plan_hash'),('total','total'))) or row.get('done')!=row.get('total'):held('cf_forward_prior_identity_changed')
    # Callback must be reader's verified_story_art(playback=False), which reads
    # exact final timestamps and authenticates ALL published image bytes.
    manifest=verify_publication(ch,v)
    if not isinstance(manifest,dict) or manifest.get('approved') is not True or manifest.get('chapter')!=ch or manifest.get('audio_version')!=v or manifest.get('art_revision')!=row['art_revision'] or manifest.get('final_cues_sha256')!=row['cue_hash'] or len(manifest.get('scenes',[]))!=row['total']:held('cf_forward_predecessor_manifest_unverified')
    if [{k:s[k] for k in ('id','first_cue','last_cue')} for s in manifest['scenes']]!=row['scenes'] or any(s['image']['sha256']!=row['qa_scene_receipts'][s['id']]['image_sha256'] or s['image'].get('width')!=1344 or s['image'].get('height')!=768 for s in manifest['scenes']):held('cf_forward_predecessor_manifest_unverified')
    pointer=q.approved_art().get(str(ch),{}) if q.approved_art else {}
    if pointer.get('version')!=v or pointer.get('revision')!=row['art_revision'] or not pointer.get('id'):held('cf_forward_predecessor_manifest_unverified')
    return {'chapter':ch,'version':v,'epoch_id':prior['id'],'pointer_sha256':digest(canonical(pointer)),'manifest_sha256':digest(canonical(manifest)),'qa_receipts_sha256':digest(canonical(row['qa_scene_receipts']))}

def _audio_identity(doc,current,ch,version):
    row=doc.get('jobs',{}).get(str(ch),{});cp=row.get('audio_checkpoints',{});ctx=cp.get('context',{});parts=ctx.get('parts',[]);receipts=cp.get('receipts',{})
    if current.get('version')!=version or current.get('archive',{}).get('state')!='verified' or not hexid(current['archive'].get('manifest_hash'),64) or row.get('job')!=version or row.get('state')!='complete' or row.get('phase')!='verified_in_drive' or not hexid(ctx.get('plan_sha256'),64) or not hexid(ctx.get('manifest_sha256'),64) or not parts or not isinstance(receipts,dict) or len(parts)!=len(receipts) or any(x.get('state')!='verified' for x in receipts.values()):held('cf_forward_audio_checkpoint_unverified')
    if set(receipts)!={str(i) for i in range(len(parts))} or any(not hexid(x,64) for x in parts):held('cf_forward_audio_checkpoint_unverified')
    slots=[];revisions=set()
    for i,part in enumerate(parts):
        rec=receipts[str(i)];rslots=rec.get('slots');revision=rec.get('model_revision')
        if rec.get('index')!=i or rec.get('request_sha256')!=part or not hexid(rec.get('sha256'),64) or not hexid(revision,40) or not revision.startswith('0c0e305') or not isinstance(rslots,list) or not 1<=len(rslots)<=4:held('cf_forward_audio_checkpoint_unverified')
        revisions.add(revision);slots.extend(rslots)
    if len(revisions)!=1 or slots!=[f'qwen-{i+1:04d}' for i in range(len(slots))] or row.get('done')!=len(slots) or row.get('total')!=len(slots):held('cf_forward_audio_checkpoint_unverified')
    return {'archive_manifest_sha256':current['archive']['manifest_hash'],'audio_plan_sha256':ctx['plan_sha256'],'audio_manifest_sha256':ctx['manifest_sha256'],'audio_checkpoint_sha256':digest(canonical(cp)),'audio_cue_count':len(slots)}

def verify_next_inputs(reader,doc,ch,version,profile):
    q=reader.broker.art_queue;w=reader.broker.visual_worker;current=q.store.catalog()['chapters'].get(str(ch),{});row=doc.get('art_jobs',{}).get(f'{ch}:{version}',{});audio=_audio_identity(doc,current,ch,version)
    if not row or not q.eligible(row) or row.get('state')!='queued' or row.get('done')!=0 or row.get('candidate_batches') or row.get('candidate_upload') or row.get('alternate_intake') or row.get('candidate_plan_hash') or row.get('claim') or row.get('repair_pending') or row.get('qa_publish_claim') or not row.get('semantic_bound') or row.get('planner_protocol_revision')!=RANGE_PROTOCOL_REVISION or not range_checkpoint_ready(row):held('cf_forward_exact_plan_not_ready')
    blob,count=w.inputs._owner_cue_blob(ch,version,row);raw=json.loads(blob);cues=parse_final_cues(blob)
    if digest(blob)!=row['cue_hash'] or count!=len(raw) or count!=audio['audio_cue_count']:held('cf_forward_exact_cues_changed')
    index=w.inputs.read('visual-inputs-v1',w.inputs.index);oid=index.get('plans',{}).get(f'{ch}:{version}')
    if index.get('schema')!=1 or not oid:held('cf_forward_exact_plan_not_ready')
    plan=w.inputs.read('visual-plan-v1',oid)
    if any(plan.get(k)!=val for k,val in {'approved':True,'chapter':ch,'version':version,'cue_hash':row['cue_hash'],'art_revision':row['art_revision'],'origin':'automatic_validated_visual_draft'}.items()):held('cf_forward_exact_plan_not_ready')
    checkpoint=PlannerCheckpoint(q,w.inputs.metadata,w.inputs.backend,w.inputs.key,row,RANGE_PROTOCOL_REVISION);beats=restore_range_plan(raw,index,checkpoint)
    if plan.get('beats')!=beats:held('cf_forward_exact_plan_changed')
    specs=semantic_scenes([c['id'] for c in cues],beats);timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
    if row.get('scenes')!=timings or row.get('total')!=len(specs):held('cf_forward_exact_plan_changed')
    refs={};hashes={}
    for item in specs:
        for c in item['characters']:
            name=c['id']
            if name not in refs:
                record=index['refs'].get(name,{});hashes[name]=reference_metadata(name,record);refs[name]=w.inputs._reference(name,record)
                if digest(refs[name])!=hashes[name]:held('cf_forward_reference_changed')
    if any(name not in index['refs'] or reference_metadata(name,index['refs'][name])!=entry['sha256'] for name,entry in profile.items()):held('cf_forward_crop_scope_not_verified')
    selection=select_scene_crops(specs,profile);ph=digest(canonical(plan));fingerprint=plan_hash(digest(canonical({'plan':plan,'references':hashes})))
    first=specs[0];parts=cf.reference_inputs(first,{c['id']:refs[c['id']] for c in first['characters']},{name:profile[name] for name in selection[first['id']]})
    scope={'chapter':ch,'version':version,'center':CENTER,'job':row['job'],'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':fingerprint,'range_plan_sha256':ph,'range_checkpoint_sha256':row['planner_batches'][RANGE_PROTOCOL_REVISION+':0']['payload_sha256'],'registry_sha256':digest(canonical(index['refs'])),'scene_selection':selection,'timings_sha256':digest(canonical(timings)),'total':len(specs),'audio':audio,'first_reserve':cf.reserve_neurons(parts)}
    return scope,index

def prepare_policy(reader,cfg,*,verified_free,source_consent,exclusive_today,reviewed_crop_profile,clock=time.time):
    if any(x is not True for x in (verified_free,source_consent,exclusive_today)):held('cf_forward_owner_confirmation_required')
    q=reader.broker.art_queue;w=reader.broker.visual_worker;now=clock();doc=q.ledger.read()[0];u=doc.get('cloudflare_image_usage',{});base=_epoch_scope(u,q,cfg,now)
    if not base or reader.archive.center()!=CENTER or q.store.progress().get('current')!=str(CENTER) or not _prior_epoch(u) or not _settled(u,base['day']) or not cf.idle(doc) or doc.get('forward_plan_stage'):held('cf_forward_policy_unavailable')
    initial=u['scene_epoch_298']
    if reviewed_crop_profile!=cfg.face_crops or cfg.crop_plan_hash!=initial.get('owner_plan_hash') or cfg.crop_art_revision!=initial.get('art_revision') or not hexid(initial.get('crop_scope'),64):held('cf_forward_crop_scope_not_verified')
    index=w.inputs.read('visual-inputs-v1',w.inputs.index);profile=approved_crop_profile(index,reviewed_crop_profile,w.inputs._reference)
    return {'mode':POLICY_MODE,**base,'center':CENTER,'max_chapter':MAX_CH,'registry_sha256':digest(canonical(index['refs'])),'crop_profile':profile,'crop_profile_sha256':digest(canonical(profile)),'owner_free_confirmed':True,'owner_source_consent':True,'owner_exclusive_today':True}

def admit_policy(reader,cfg,policy,*,clock=time.time):
    """Called ONLY after separate explicit owner confirmation; no inference.
    Not a public route until runner and UI integration are tested.
    """
    check=prepare_policy(reader,cfg,verified_free=policy.get('owner_free_confirmed'),source_consent=policy.get('owner_source_consent'),exclusive_today=policy.get('owner_exclusive_today'),reviewed_crop_profile=policy.get('crop_profile'),clock=clock)
    if check!=policy:held('cf_forward_policy_identity_changed')
    q=reader.broker.art_queue;w=reader.broker.visual_worker
    def op(d):
        u=d['cloudflare_image_usage']
        if u.get('forward_chain') or _epoch_scope(u,q,cfg,clock())!={k:policy[k] for k in ('account','day','budget','credential_fingerprint','legacy_sha256','initial_epoch_id','preflight_sha256')} or not _settled(u,policy['day']) or not cf.idle(d) or d.get('forward_plan_stage') or reader.archive.center()!=CENTER or q.store.progress().get('current')!=str(CENTER) or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)['refs']))!=policy['registry_sha256']:return False,False
        u['forward_chain']={'policy':copy.deepcopy(policy),'epochs':{}};return True,True
    if not q.ledger.mutate(op):held('cf_forward_policy_held')
    return True

def grant_next(reader,cfg,verify_publication,*,clock=time.time,meter_post=None):
    """One genuine verified dependency wake. Durable grant only; no inference.
    Future runner must claim it once and validate per-scene exact reservations.
    """
    q=reader.broker.art_queue;w=reader.broker.visual_worker;doc=q.ledger.read()[0];u=doc.get('cloudflare_image_usage',{});chain=u.get('forward_chain',{});policy=chain.get('policy',{});prior=_prior_epoch(u);acct=_epoch_scope(u,q,cfg,clock())
    if not acct or not prior or policy.get('mode')!=POLICY_MODE or any(policy.get(k)!=v for k,v in acct.items()) or policy.get('center')!=CENTER or policy.get('max_chapter')!=MAX_CH or policy.get('owner_free_confirmed') is not True or policy.get('owner_source_consent') is not True or policy.get('owner_exclusive_today') is not True or policy.get('crop_profile_sha256')!=digest(canonical(policy.get('crop_profile'))) or reader.archive.center()!=CENTER or q.store.progress().get('current')!=str(CENTER) or not cf.idle(doc) or doc.get('forward_plan_stage') or not _settled(u,acct['day']):held('cf_forward_chain_held')
    ch=prior['chapter']+1
    if not MIN_CH<=ch<=MAX_CH or ch>CENTER+7:held('cf_forward_chain_complete_or_outside_scope')
    version=q.store.catalog()['chapters'].get(str(ch),{}).get('version')
    if not hexid(version,32) or str(ch) in chain['epochs'] or any(a.get('chapter')==ch for a in u.get('attempts',{}).values()):held('cf_forward_exact_audio_not_ready')
    predecessor=_publication(q,doc,prior,verify_publication);scope,index=verify_next_inputs(reader,doc,ch,version,policy['crop_profile'])
    if scope['registry_sha256']!=policy['registry_sha256']:held('cf_forward_crop_scope_not_verified')
    covered=cf.covered_receipts(u,acct['day']);snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg);old_proofs=u['analytics_reconciliations'][acct['day']]
    if snap['neurons_micro']<old_proofs[-1]['neurons_micro'] or snap['count']>old_proofs[-1]['count'] and snap['neurons_micro']<=old_proofs[-1]['neurons_micro'] or (snap['neurons_micro']+999999)//1000000+scope['first_reserve']>cfg.budget:held('cf_forward_budget_held')
    grant={**scope,**acct,'mode':MODE,'id':uuid.uuid4().hex,'state':'authorized_not_started','predecessor':predecessor,'crop_profile_sha256':policy['crop_profile_sha256'],'parallelism':3,'at':clock()}
    def op(d):
        live=d['cloudflare_image_usage'];c=live.get('forward_chain',{});current=d.get('art_jobs',{}).get(f'{ch}:{version}',{});previous=d.get('art_jobs',{}).get(f"{prior['chapter']}:{prior['version']}",{})
        if c!=chain or _prior_epoch(live)!=prior or _epoch_scope(live,q,cfg,clock())!=acct or not _settled(live,acct['day']) or cf.covered_receipts(live,acct['day'])!=covered or live.get('days')!=u.get('days') or live['analytics_reconciliations'][acct['day']]!=old_proofs or len(old_proofs)>=120 or not cf.idle(d) or d.get('forward_plan_stage') or reader.archive.center()!=CENTER or q.store.progress().get('current')!=str(CENTER) or any(a.get('chapter')==ch for a in live['attempts'].values()) or current!=doc['art_jobs'].get(f'{ch}:{version}') or previous!=doc['art_jobs'].get(f"{prior['chapter']}:{prior['version']}") or q.store.catalog()['chapters'].get(str(ch),{}).get('version')!=version or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)['refs']))!=policy['registry_sha256']:return False,False
        refreshed=q.store.catalog()['chapters'].get(str(ch),{});idx=w.inputs.read('visual-inputs-v1',w.inputs.index);oid=idx.get('plans',{}).get(f'{ch}:{version}');pointer=q.approved_art().get(str(prior['chapter']),{}) if q.approved_art else {}
        if _audio_identity(d,refreshed,ch,version)!=scope['audio'] or not q.eligible(current) or not oid or digest(canonical(w.inputs.read('visual-plan-v1',oid)))!=scope['range_plan_sha256'] or digest(canonical(pointer))!=predecessor['pointer_sha256']:return False,False
        live['analytics_reconciliations'][acct['day']].append(proof);live['analytics_verified']={k:snap[k] for k in ('day','count','neurons_micro','checked_at')};c['epochs'][str(ch)]=copy.deepcopy(grant);return True,True
    if not q.ledger.mutate(op):held('cf_forward_grant_held')
    return grant

# Runtime adapter: deliberately scoped to the existing daily successor policy.
# Inference uses the same verified Cloudflare image adapter and sequential
# encrypted candidate intake as the special 298 worker, not a new provider.
import base64,threading,html
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from fastapi import Request,HTTPException
from fastapi.responses import HTMLResponse,Response
from starlette.concurrency import run_in_threadpool

API='/api/recovery/cloudflare-forward-chain';PAGE='/recovery/cloudflare-forward-chain'

def active_grant(doc):
    epochs=doc.get('cloudflare_image_usage',{}).get('forward_chain',{}).get('epochs',{})
    if not isinstance(epochs,dict):return None
    active=[e for e in epochs.values() if isinstance(e,dict) and e.get('state') in ('authorized_not_started','running','paused')]
    return active[0] if len(active)==1 else None

def forward_audio_barrier(doc,q):
    """Generic successor images are sequential with Colab in this first runner.
    Do not let audio or a second visual provider start during accepted work.
    """
    chain=doc.get('cloudflare_image_usage',{}).get('forward_chain',{});epochs=chain.get('epochs',{})
    if not epochs:return False
    if not isinstance(epochs,dict) or any(not isinstance(e,dict) or e.get('state')!='complete' for e in epochs.values()):return True
    latest=epochs.get(str(max(map(int,epochs))))
    row=doc.get('art_jobs',{}).get(f"{latest.get('chapter')}:{latest.get('version')}",{})
    return row.get('state')!='complete' or row.get('phase')!='approved_in_drive' or not q.approved_art or q.approved_art().get(str(latest['chapter']),{}).get('version')!=latest.get('version') or q.approved_art().get(str(latest['chapter']),{}).get('revision')!=latest.get('art_revision')

def forward_plan_preferred(doc,row):
    if os.getenv(FLAG)!='1' or not MIN_CH<=row.get('chapter',0)<=MAX_CH:return False
    policy=doc.get('cloudflare_image_usage',{}).get('forward_chain',{}).get('policy',{})
    # Flag requests this route, including fail-closed while owner policy is not
    # confirmed; disabling it is an explicit operator choice, never auto fallback.
    return True

def context_allowed(doc,row,ch,v,center,*,allow_budget_pause=False):
    e=active_grant(doc)
    return bool(e and e.get('mode')==MODE and (e.get('state') in ('authorized_not_started','running') or allow_budget_pause and e.get('state')=='paused' and e.get('reason')=='cf_forward_budget_exhausted' and not e.get('hold')) and e.get('chapter')==ch and e.get('version')==v and e.get('center')==center and all(row.get(k)==e.get(k) for k in ('job','art_revision','cue_hash')) and row.get('state') in ('queued','review_required') and not row.get('qa_publish_claim'))

def intake_allowed(doc,ch,v,row,scene,run):
    if not run or not context_allowed(doc,row,ch,v,CENTER):return False
    from hosted_alt_candidate import cloudflare_intake_guard
    e=active_grant(doc);a=cloudflare_intake_guard(doc,ch,v,row,scene,run)
    return bool(e and e.get('state')=='running' and a and a.get('epoch')==e['id'] and a.get('day')==e['day'] and a.get('art_revision')==e['art_revision'] and a.get('model')==cf.MODEL)

def manual_intake_blocked(doc):
    u=doc.get('cloudflare_image_usage',{});e=active_grant(doc)
    epochs=u.get('forward_chain',{}).get('epochs',{})
    return not isinstance(epochs,dict) or any(not isinstance(x,dict) or x.get('state') in ('authorized_not_started','running') for x in epochs.values()) or u.get('scene_epoch_298',{}).get('state')=='running'

def scope_live(reader,q,doc,cfg,e,now,*,allow_budget_pause=False):
    u=doc.get('cloudflare_image_usage',{});c=u.get('forward_chain',{});policy=c.get('policy',{});row=doc.get('art_jobs',{}).get(f"{e['chapter']}:{e['version']}",{});acct=_epoch_scope(u,q,cfg,now);prev=e['predecessor'];p=doc.get('art_jobs',{}).get(f"{prev['chapter']}:{prev['version']}",{});cat=q.store.catalog()['chapters']
    if not acct or any(e.get(k)!=v for k,v in acct.items()) or any(policy.get(k)!=v for k,v in acct.items()) or policy.get('mode')!=POLICY_MODE or policy.get('crop_profile_sha256')!=e.get('crop_profile_sha256') or policy.get('crop_profile_sha256')!=digest(canonical(policy.get('crop_profile'))) or c.get('epochs',{}).get(str(e['chapter']),{}).get('id')!=e['id'] or not context_allowed(doc,row,e['chapter'],e['version'],reader.archive.center(),allow_budget_pause=allow_budget_pause) or not cf.idle(doc) or doc.get('forward_plan_stage') or u.get('analytics_block',{}).get('day')==e['day']:return False
    if q.store.progress().get('current')!=str(e['center']) or not q.eligible(row) or any(p.get(k)!=val for k,val in {'state':'complete','phase':'approved_in_drive','version':prev['version']}.items()) or digest(canonical(p.get('qa_scene_receipts',{})))!=prev['qa_receipts_sha256'] or digest(canonical(q.approved_art().get(str(prev['chapter']),{})))!=prev['pointer_sha256']:return False
    if _audio_identity(doc,cat.get(str(e['chapter']),{}),e['chapter'],e['version'])!=e['audio']:return False
    runs=cf.active_runs(u);attempts=u.get('attempts',{})
    if u.get('active') or any(attempts.get(identity,{}).get('epoch')!=e['id'] for identity in runs.values()) or any(a.get('day')==e['day'] and a.get('status')=='reserved' and a.get('identity') not in set(runs.values()) for a in attempts.values()):return False
    if any(a.get('day')==e['day'] and a.get('status') not in ('complete','reserved') for a in attempts.values()):return False
    return True

def reserve_scene(reader,cfg,e,scene,cache,*,clock=time.time):
    from hosted_alt_candidate import context
    ch,v=e['chapter'],e['version'];q,w,row,_,specs,timings,refs,info=context(reader,ch,v,scene,cache=cache)
    if info['identity']['plan_hash']!=e['plan_hash'] or digest(canonical(timings))!=e['timings_sha256'] or info['total']!=e['total'] or info['scene_saved'] or info['upload_pending'] or info['repair_pending']:held('cf_forward_scope_changed')
    with q.ledger.lock:doc=q.ledger.read()[0]
    policy=doc['cloudflare_image_usage']['forward_chain']['policy'];crop={name:policy['crop_profile'][name] for name in e['scene_selection'][scene]};spec=specs[info['scene_index']];parts=cf.reference_inputs(spec,refs,crop);data=cf.fields(spec,parts,info['evidence']);charge=cf.reserve_neurons(parts);run=uuid.uuid4().hex;identity=digest(canonical({'epoch':e['id'],'context':info['context'],'prompt_sha256':digest(data['prompt'].encode()),'references':cf.reference_receipt(parts)}));record={'identity':identity,'run':run,'epoch':e['id'],'status':'reserved','day':e['day'],'neurons':charge,'chapter':ch,'version':v,'art_revision':e['art_revision'],'scene':scene,'model':cf.MODEL,'references':cf.reference_receipt(parts),'prompt_sha256':digest(data['prompt'].encode()),'seed':spec['seed'],'at':clock(),'credential_fingerprint':cf.credential_fingerprint(q,cfg)}
    def op(d):
        u=d['cloudflare_image_usage'];live=u['forward_chain']['epochs'][str(ch)];cur=d['art_jobs'][f'{ch}:{v}'];index=w.inputs.read('visual-inputs-v1',w.inputs.index);oid=index.get('plans',{}).get(f'{ch}:{v}')
        if live.get('id')!=e['id'] or live.get('state')!='running' or live.get('hold') or not scope_live(reader,q,d,cfg,live,clock()) or u.get('active') or len(cf.active_runs(u))>=3 or cur.get('candidate_upload') or digest(canonical(index['refs']))!=e['registry_sha256'] or not oid or digest(canonical(w.inputs.read('visual-plan-v1',oid)))!=e['range_plan_sha256'] or any(a.get('chapter')==ch and a.get('version')==v and a.get('art_revision')==e['art_revision'] and a.get('scene')==scene for a in u.get('attempts',{}).values()):held('cf_forward_scope_changed')
        if cf.effective_spend(u,e['day'],cfg.budget)+charge>cfg.budget:held('cf_forward_budget_exhausted')
        u['days'][e['day']]+=charge;u['attempts'][identity]=record;u.setdefault('active_runs',{})[run]=identity;return True,True
    q.ledger.mutate(op)
    return {'reader':reader,'q':q,'config':cfg,'row':row,'ch':ch,'v':v,'scene':scene,'run':run,'identity':identity,'epoch':e['id'],'info':info,'parts':parts,'data':data,'context_cache':cache,'charge':charge}

def finish_scene(res,state,code=None,media=None,*,clock=time.time):
    q=res['q']
    def op(d):
        u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs'][str(res['ch'])];a=u['attempts'].get(res['identity'],{})
        if e.get('id')!=res['epoch'] or a.get('epoch')!=e['id'] or u.get('active_runs',{}).get(res['run'])!=res['identity'] or a.get('status')!='reserved':held('cf_forward_receipt_uncertain')
        a.update(status=state,finished_at=clock());u['active_runs'].pop(res['run'])
        if not u['active_runs']:u.pop('active_runs')
        if media:a['provider_media']=media
        if code:a['code']=code;e.setdefault('hold',{'code':code,'at':clock(),'failed_identity':res['identity']})
        return True,True
    q.ledger.mutate(op)

def request_scene(res,*,clock=time.time,post=None):
    q=res['q']
    with q.ledger.lock:d=q.ledger.read()[0]
    u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs'][str(res['ch'])]
    if e.get('id')!=res['epoch'] or e.get('hold') or e.get('state')!='running' or not scope_live(res['reader'],q,d,res['config'],e,clock()) or not cf.reservation_active(u,{**res,'parallel':True}):held('cf_forward_scope_changed')
    try:return cf.request(res['config'],res['data'],res['parts'],post=post)
    except cf.Held as exc:finish_scene(res,'failed',exc.code,clock=clock);raise

def store_scene(res,png,media,*,clock=time.time):
    from hosted_alt_candidate import upload
    origin={'provider':'Cloudflare Workers AI','model':cf.MODEL,'generation_id':'client-'+res['run'],'reference_conditioned':True,'notes':'Exact validated chapter range and approved original references. Native provider '+media['original_provider_format']+' SHA '+media['original_provider_image_sha256']+'; '+media['conversion']+'. Prompt SHA '+digest(res['data']['prompt'].encode())+'.'}
    try:
        result=upload(res['reader'],res['ch'],res['v'],res['scene'],{'context':res['info']['context'],'png_base64':base64.b64encode(png).decode(),'png_sha256':digest(png),'provenance':origin,'confirm':True},cloudflare_run=res['run'],context_cache=res['context_cache'])
        if result.get('qa_required') is not True or result.get('published') is not False:held('cf_forward_storage_uncertain')
    except Exception:finish_scene(res,'storage_uncertain','cf_forward_storage_uncertain',media,clock=clock);raise
    finish_scene(res,'complete',media=media,clock=clock)

def reconcile_boundary(reader,cfg,grant,*,clock=time.time,meter_post=None):
    q=reader.broker.art_queue;d=q.ledger.read()[0];u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs'][str(grant['chapter'])];covered=cf.covered_receipts(u,grant['day']);old=u['analytics_reconciliations'][grant['day']]
    if e['id']!=grant['id'] or e.get('hold') or not scope_live(reader,q,d,cfg,e,clock()) or not _settled(u,grant['day']) or old[-1]['covered']==covered:held('cf_forward_meter_held')
    snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg)
    if snap['neurons_micro']<old[-1]['neurons_micro'] or snap['count']>old[-1]['count'] and snap['neurons_micro']<=old[-1]['neurons_micro']:held('cf_forward_meter_held')
    def op(x):
        live=x['cloudflare_image_usage'];ev=live['forward_chain']['epochs'][str(grant['chapter'])]
        if ev['id']!=grant['id'] or ev.get('hold') or not scope_live(reader,q,x,cfg,ev,clock()) or not _settled(live,grant['day']) or cf.covered_receipts(live,grant['day'])!=covered or live['analytics_reconciliations'][grant['day']]!=old or len(old)>=120:held('cf_forward_meter_held')
        live['analytics_reconciliations'][grant['day']].append(proof);live['analytics_verified']={k:snap[k] for k in ('day','count','neurons_micro','checked_at')};return True,True
    q.ledger.mutate(op)

def verify_saved_scene(reader,grant,row,index,receipt,cache):
    from hosted_alt_candidate import context,request_for,verify_alternate
    ch,v=grant['chapter'],grant['version'];scene=f'scene-{index:03d}';q,w,current,_,specs,_,_,info=context(reader,ch,v,scene,cache=cache)
    if receipt.get('start')!=index-1 or receipt.get('end')!=index or receipt.get('source')!='owner_alternate_generation_v1' or receipt.get('plan_hash')!=grant['plan_hash'] or not info.get('scene_saved') or current.get('art_revision')!=grant['art_revision']:held('cf_forward_saved_scene_unverified')
    with q.ledger.lock:usage=q.ledger.read()[0]['cloudflare_image_usage']
    matching=[a for a in usage.get('attempts',{}).values() if a.get('epoch')==grant['id'] and a.get('scene')==scene]
    if len(matching)!=1:held('cf_forward_saved_scene_unverified')
    a=matching[0]
    if a.get('status')!='complete' or a.get('model')!=cf.MODEL or a.get('provider_media',{}).get('converted_png_sha256')!=receipt.get('original_png_sha256') or receipt.get('origin',{}).get('generation_id')!='client-'+a['run']:held('cf_forward_saved_scene_unverified')
    request=request_for(specs[index-1],grant['plan_hash'],index-1,receipt['origin'],0);verify_alternate(w.storage.read(current,receipt),request,receipt)

def resume_budget(reader,cfg,*,clock=time.time,meter_post=None):
    """One additional exact read-only meter check per settled boundary, only on
    a genuine later event. Never resume denial, unknown, active or failed calls.
    No timer, implicit new day, credential change or reserved-scene replay.
    """
    from hosted_alt_candidate import context,AlternateContextCache
    q=reader.broker.art_queue
    with q.ledger.lock:d=q.ledger.read()[0]
    u=d['cloudflare_image_usage'];e=active_grant(d)
    if not e or e.get('state')!='paused' or e.get('reason')!='cf_forward_budget_exhausted' or e.get('hold') or not type(e.get('finished_at')) in (int,float) or clock()-e['finished_at']<60 or not scope_live(reader,q,d,cfg,e,clock(),allow_budget_pause=True) or not _settled(u,e['day']):held('cf_forward_budget_resume_held')
    covered=cf.covered_receipts(u,e['day']);boundary=digest(canonical(covered));old=u['analytics_reconciliations'][e['day']];ch,v=e['chapter'],e['version'];row=d['art_jobs'][f'{ch}:{v}'];batches=row.get('candidate_batches',[]);attempts=[a for a in u['attempts'].values() if a.get('epoch')==e['id']]
    if len(attempts)!=len(batches) or row.get('done')!=len(batches) or any(a.get('status')!='complete' for a in attempts) or len(e.get('resume_history',[]))>=4 or boundary in e.get('resume_checks',{}):held('cf_forward_budget_resume_held')
    cache=AlternateContextCache();saved={r['start'] for r in batches};next_scene=next((i for i in range(1,e['total']+1) if i-1 not in saved),None)
    if next_scene is None:held('cf_forward_budget_resume_held')
    # Verify every existing encrypted original before any new request can be sent.
    for receipt in batches:verify_saved_scene(reader,e,row,receipt['start']+1,receipt,cache)
    _,_,_,_,specs,_,refs,info=context(reader,ch,v,f'scene-{next_scene:03d}',cache=cache);profile=u['forward_chain']['policy']['crop_profile'];names=e['scene_selection'][f'scene-{next_scene:03d}'];charge=cf.reserve_neurons(cf.reference_inputs(specs[info['scene_index']],refs,{n:profile[n] for n in names}))
    def check_claim(x):
        live=x['cloudflare_image_usage'];current=live['forward_chain']['epochs'][str(ch)]
        if current!=e or not scope_live(reader,q,x,cfg,current,clock(),allow_budget_pause=True) or not _settled(live,e['day']) or cf.covered_receipts(live,e['day'])!=covered or boundary in current.get('resume_checks',{}):return False,False
        current.setdefault('resume_checks',{})[boundary]={'state':'reserved','at':clock()};return True,True
    if not q.ledger.mutate(check_claim):held('cf_forward_budget_resume_held')
    try:snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg);ok=snap['neurons_micro']>=old[-1]['neurons_micro'] and (snap['count']==old[-1]['count'] or snap['neurons_micro']>old[-1]['neurons_micro']) and (snap['neurons_micro']+999999)//1000000+charge<=cfg.budget
    except Exception:ok=False;proof=None
    def complete(x):
        live=x['cloudflare_image_usage'];current=live['forward_chain']['epochs'][str(ch)];check=current.get('resume_checks',{}).get(boundary,{})
        if current.get('id')!=e['id'] or current.get('state')!='paused' or check.get('state')!='reserved' or not scope_live(reader,q,x,cfg,current,clock(),allow_budget_pause=True) or not _settled(live,e['day']) or cf.covered_receipts(live,e['day'])!=covered or live['analytics_reconciliations'][e['day']]!=old:return False,None
        check.update(state='verified' if ok else 'held',finished_at=clock())
        if not ok:return True,None
        if len(old)>=120:return True,None
        if old[-1]['covered']!=covered or old[-1]['neurons_micro']!=proof['neurons_micro']:live['analytics_reconciliations'][e['day']].append(proof)
        live['analytics_verified']={k:proof[k] for k in ('day','count','neurons_micro','checked_at')};current.setdefault('resume_history',[]).append({'runner':current.get('runner'),'reason':current['reason'],'finished_at':current['finished_at'],'at':clock(),'boundary':boundary});current.pop('runner',None);current.pop('reason',None);current.pop('finished_at',None);current['state']='authorized_not_started';return True,copy.deepcopy(current)
    grant=q.ledger.mutate(complete)
    if not grant:held('cf_forward_budget_resume_held')
    return grant

def run(reader,grant,cfg,*,clock=time.time,post=None,meter_post=None):
    from hosted_alt_candidate import AlternateContextCache
    q=reader.broker.art_queue;ch=grant['chapter'];runner=uuid.uuid4().hex
    def begin(d):
        u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs'][str(ch)]
        if e!=grant or e.get('state')!='authorized_not_started' or e.get('runner') or cf.provider_active(u) or not scope_live(reader,q,d,cfg,e,clock()):return False,False
        e['runner']=runner;e['state']='running';return True,True
    if not q.ledger.mutate(begin):return
    reason=None;pending={};i=1;boundaries=set();cache=AlternateContextCache()
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            while i<=grant['total'] or pending:
                if pending and (len(pending)>=3 or reason or i>grant['total']):
                    for future in wait(tuple(pending),return_when=FIRST_COMPLETED).done:
                        res=pending.pop(future)
                        try:png,media=future.result();store_scene(res,png,media,clock=clock)
                        except Exception as exc:reason=reason or getattr(exc,'code','cf_forward_uncertain')
                    continue
                if reason=='cf_forward_budget_exhausted' and not pending:
                    with q.ledger.lock:u=q.ledger.read()[0]['cloudflare_image_usage']
                    boundary=digest(canonical(cf.covered_receipts(u,grant['day'])))
                    if boundary in boundaries:break
                    boundaries.add(boundary)
                    try:reconcile_boundary(reader,cfg,grant,clock=clock,meter_post=meter_post);reason=None
                    except Exception:break
                if reason:break
                try:
                    # No restart replay: a newly authorized successor has zero
                    # candidates, but within this sole runner out-of-order siblings
                    # are checkpointed and skipped only by exact saved receipt.
                    with q.ledger.lock:row=q.ledger.read()[0]['art_jobs'][f"{ch}:{grant['version']}"]
                    saved=[x for x in row.get('candidate_batches',[]) if x.get('start')==i-1]
                    if saved:
                        if len(saved)!=1:held('cf_forward_scope_changed')
                        verify_saved_scene(reader,grant,row,i,saved[0],cache)
                        i+=1;continue
                    res=reserve_scene(reader,cfg,grant,f'scene-{i:03d}',cache,clock=clock);i+=1;pending[pool.submit(request_scene,res,clock=clock,post=post)]=res
                except cf.Held as exc:reason=exc.code
                except Exception:reason='cf_forward_uncertain'
    except Exception as exc:reason=reason or getattr(exc,'code','cf_forward_uncertain')
    def end(d):
        u=d['cloudflare_image_usage'];e=u['forward_chain']['epochs'][str(ch)];row=d['art_jobs'][f"{ch}:{grant['version']}"]
        if e.get('id')!=grant['id'] or e.get('runner')!=runner or e.get('state')!='running':return False,False
        done=row.get('done')==grant['total'] and row.get('state')=='review_required' and not cf.provider_active(u) and not e.get('hold') and reason is None
        e.update(state='complete' if done else 'paused',reason='visual_qa_required' if done else reason or 'cf_forward_uncertain',finished_at=clock());return True,True
    q.ledger.mutate(end)

class Coordinator:
    """One worker on genuine audio-plan/publication or owner-policy event.
    No periodic timers, self-pings, automatic takeover or retry on unknown state.
    """
    def __init__(self,reader,verify_publication):self.reader=reader;self.verify=verify_publication;self.lock=threading.Lock();self.running=False;self.pending=False
    def wake(self):
        if os.getenv(FLAG)!='1':return False
        with self.lock:
            if self.running:self.pending=True;return False
            self.running=True
        threading.Thread(target=self._run,daemon=True,name='mh-cf-forward-event').start();return True
    def _run(self):
        try:
            while True:
                try:
                    cfg=cf.Config.from_env(time.time());q=self.reader.broker.art_queue
                    with q.ledger.lock:d=q.ledger.read()[0]
                    chain=d.get('cloudflare_image_usage',{}).get('forward_chain',{});e=active_grant(d)
                    if chain.get('policy') and (e is None or e.get('state')=='authorized_not_started'):
                        grant=e or grant_next(self.reader,cfg,self.verify);run(self.reader,grant,cfg)
                    elif chain.get('policy') and e and e.get('state')=='paused' and e.get('reason')=='cf_forward_budget_exhausted':
                        grant=resume_budget(self.reader,cfg);run(self.reader,grant,cfg)
                except Exception:pass
                with self.lock:
                    if not self.pending:self.running=False;return
                    self.pending=False
        except BaseException:
            with self.lock:self.running=False
            raise

def install(app,reader,verify_publication):
    coordinator=Coordinator(reader,verify_publication)
    broker=getattr(reader,'broker',None)
    if broker is not None:
        broker.cf_forward_wake=coordinator.wake
        worker=getattr(broker,'visual_worker',None)
        if worker is not None:worker.cf_forward_wake=coordinator.wake
    @app.get(API)
    def read_status():
        if broker is None:return {'state':'unconfigured'}
        try:
            q=broker.art_queue
            with q.ledger.lock:d=q.ledger.read()[0]
            u=d.get('cloudflare_image_usage',{});chain=u.get('forward_chain',{});epochs=chain.get('epochs',{});out=[]
            for c,e in sorted(epochs.items()):
                row=d['art_jobs'].get(f"{c}:{e['version']}",{});attempts=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e.get('id')];out.append({'chapter':int(c),'state':e['state'],'reason':e.get('reason'),'done':row.get('done',0),'total':e['total'],'provider_held':bool(e.get('hold')),'reserved_count':sum(a.get('status')=='reserved' for a in attempts),'uncertain_count':sum(a.get('status')=='storage_uncertain' for a in attempts),'failed_count':sum(a.get('status')=='failed' for a in attempts)})
            return {'state':'policy_authorized' if chain.get('policy') else 'not_authorized','enabled':os.getenv(FLAG)=='1','chapters':out,'active_request':cf.provider_active(u),'active_count':int(bool(u.get('active')))+len(cf.active_runs(u)),'qa_required':True}
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):return {'state':'unverified','active_request':None,'active_count':None}
    @app.post(API)
    async def authorize(request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict) or set(body)!={'confirm','free_confirmed','source_consent','exclusive_today','utc_day'} or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent','exclusive_today')) or body['utc_day']!=cf.day(time.time()):raise HTTPException(409,'cf_forward_owner_confirmation_required')
        def work():
            cfg=cf.Config.from_env(time.time());policy=prepare_policy(reader,cfg,verified_free=True,source_consent=True,exclusive_today=True,reviewed_crop_profile=cfg.face_crops);admit_policy(reader,cfg,policy);return True
        try:await run_in_threadpool(work)
        except cf.Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_forward_policy_unverified') from None
        if broker is not None and callable(getattr(broker,'wake',None)):broker.wake()
        coordinator.wake();return {'state':'policy_authorized','max_chapter':MAX_CH,'qa_required':True}
    @app.get(PAGE)
    def page(request:Request):
        csrf=html.escape(request.state.session['csrf'],quote=True);return HTMLResponse(f"<html><meta charset='utf-8'><title>Automatic forward CF chain</title><link rel='stylesheet' href='/alternate-review.css'><main><h1>Automatic chapters 299–302</h1><p>One same-day free policy. Prior complete reviewed publication, actual next audio and V4 scene plan must verify. No automatic retry after provider failure; visual QA remains required.</p><form id='forward-chain' data-csrf='{csrf}'><label><input id='free' type='checkbox'> Confirm current free account and cap.</label><label><input id='source' type='checkbox'> Confirm approved source processing and existing original crop profile.</label><label><input id='exclusive' type='checkbox'> Confirm exclusive same-account current-day usage.</label><button id='grant' disabled>Authorize automatic next eligible chapters</button></form><pre id='status'>Reading state…</pre></main><script src='{PAGE}/script.js' defer></script></html>")
    @app.get(PAGE+'/script.js')
    def js():return Response("""(()=>{'use strict';const $=x=>document.getElementById(x),f=$('forward-chain'),go=$('grant'),out=$('status'),api='/api/recovery/cloudflare-forward-chain';let state=null;function controls(){go.disabled=!state||!state.enabled||state.state!=='not_authorized'||!$('free').checked||!$('source').checked||!$('exclusive').checked}for(const x of ['free','source','exclusive'])$(x).onchange=controls;fetch(api,{credentials:'same-origin',cache:'no-store'}).then(r=>r.json()).then(d=>{state=d;out.textContent=JSON.stringify(d,null,2);controls()}).catch(()=>{out.textContent='Unverified status'});f.onsubmit=async e=>{e.preventDefault();if(go.disabled)return;go.disabled=true;try{const r=await fetch(api,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify({confirm:true,free_confirmed:true,source_consent:true,exclusive_today:true,utc_day:new Date().toISOString().slice(0,10)})});out.textContent=JSON.stringify(await r.json(),null,2)}catch{out.textContent='Outcome unconfirmed; read status before repeating.'}}})();""",media_type='application/javascript')
