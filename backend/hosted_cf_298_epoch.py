"""Independent 298 scene grant after a witnessed new same-account reference success.
Legacy 296 hold and receipts are immutable; only an exact new epoch can send.
"""
import copy,html,json,os,re,threading,time,uuid
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from fastapi import HTTPException,Request,BackgroundTasks
from fastapi.responses import HTMLResponse,Response
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError
from hosted_visual_worker import canonical,digest
from hosted_forward_owner_plan import FORWARD,PRIOR_VERSION,INDEPENDENT_298_MODE,POLICY,approved_chapter,independent_298_receipt,independent_gpu_evidence
from hosted_alt_candidate import context,AlternateContextCache,cloudflare_intake_guard
from hosted_cf_reference_generation import selected_reference
from services.private_archive import ArchiveError
import hosted_cloudflare_image as cf
CH=298;VERSION=FORWARD[CH][0];CENTER=295;TOTAL=42;MODE='cf_independent_298_epoch_v1';FLAG='MOUNT_HUA_CF_298_EPOCH_ENABLED';API=f'/api/art/{CH}/{VERSION}/cloudflare-new-epoch';PAGE=f'/alternate-review/{CH}/{VERSION}/cloudflare-new-epoch';MAX_BUDGET=9000

def hold(code):raise cf.Held(code)
def config_now(clock):
    if os.getenv(FLAG)!='1':hold('cf_298_epoch_disabled')
    cfg=cf.Config.from_env(clock())
    if not 0<cfg.budget<=MAX_BUDGET:hold('cf_298_epoch_budget_invalid')
    return cfg

def row_key():return f'{CH}:{VERSION}'
def registered_reference_sha(doc,ref):
    reg=doc.get('reference_registration',{});comp=reg.get('composition')
    if comp is None:return ref.get('candidate_sha256')
    from hosted_cf_reference_generation import composition_proof
    proof=composition_proof(doc);sha=reg.get('png_sha256')
    return sha if proof and isinstance(sha,str) and re.fullmatch('[0-9a-f]{64}',sha) and comp=={**proof,'png_sha256':sha} else None

def source_stage(q,doc,row,ch,v,center):
    if ch!=CH or v!=VERSION or center!=CENTER or row.get('chapter')!=CH or row.get('version')!=VERSION or row.get('state') not in ('queued','review_required') or q.store.progress().get('current')!=str(CENTER) or not q.eligible(row) or q.already_approved(ch,v):return False
    rec=row.get('owner_plan_import',{});reg=doc.get('reference_registration',{});u=doc.get('cloudflare_image_usage',{});ref=selected_reference(u.get('reference_generation',{}))
    # Before the first alternate intake the exact old opaque metadata must still match.
    historical=rec.get('historical_planner_receipt',{});opaque=independent_298_receipt(row) if not row.get('alternate_intake') else historical
    if rec.get('mode')!=INDEPENDENT_298_MODE or rec.get('state')!='complete' or rec.get('center')!=CENTER or rec.get('scene_review_policy')!=POLICY or rec.get('prior_error')!='planner_attempt_already_used' or not historical or opaque!=historical or rec.get('prior_gpu_evidence')!=independent_gpu_evidence(doc,q.clock()) or row.get('planner_attempted') is not True or row.get('planner_attempt_count',1)!=1 or row.get('visual_input_error')!='planner_attempt_already_used':return False
    if not approved_chapter(q,doc,296,PRIOR_VERSION) or not approved_chapter(q,doc,297,FORWARD[297][0]):return False
    if reg.get('state')!='complete' or reg.get('character')!='lee_song_baek' or not isinstance(reg.get('png_sha256'),str) or ref.get('state')!='candidate_ready' or reg.get('png_sha256')!=registered_reference_sha(doc,ref) or not reg.get('record_sha256'):return False
    current=q.store.catalog()['chapters'].get(str(ch),{})
    return current.get('version')==v and current.get('archive',{}).get('state')=='verified' and not row.get('repair_pending') and not row.get('qa_publish_claim') and not row.get('claim') and not any(row.get(k) for k in ('planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized'))

def legacy_digest(u,today):
    h=u.get('hold',{});d=u.get('credential_diagnostic',{});old={k:a for k,a in u.get('attempts',{}).items() if a.get('day')!=today}
    if not isinstance(h,dict) or h.get('code')!='cf_provider_denied' or type(h.get('at')) not in (int,float) or cf.day(h['at'])>=today or d.get('status')!='complete' or d.get('http_status')!=401 or d.get('category')!='cf_credential_unauthenticated_unverified' or not old or any(a.get('status') not in ('failed','complete') for a in old.values()):return None
    return digest(canonical({'hold':h,'diagnostic':d,'attempts':old}))

def reference_proof(q,doc,cfg,now):
    u=doc.get('cloudflare_image_usage',{});today=cf.day(now);initial=u.get('reference_generation',{});ref=selected_reference(initial);p=u.get('runtime_preflights',{}).get(today,{})
    acct=digest(cfg.account.encode());fp=cf.credential_fingerprint(q,cfg);a=u.get('attempts',{}).get(ref.get('identity'),{})
    if u.get('account')!=acct or ref.get('state')!='candidate_ready' or ref.get('day')!=today or ref.get('credential_fingerprint')!=fp or ref.get('model')!=cf.MODEL or ref.get('provider_media',{}).get('converted_png_sha256')!=ref.get('candidate_sha256') or a.get('status')!='complete' or a.get('identity')!=ref.get('identity') or a.get('run')!=ref.get('run') or a.get('credential_fingerprint')!=fp or a.get('kind') not in ('new_character_reference','new_character_reference_quality_revision') or a.get('neurons')!=ref.get('reserved_neurons') or a.get('day')!=today:return None
    if p.get('state')!='complete' or p.get('account')!=acct or p.get('credential_fingerprint')!=fp or p.get('day')!=today or p.get('model')!=cf.MODEL or p.get('catalog_http_status')!=200 or p.get('catalog_category')!='cf_credential_model_catalog_read_ok' or p.get('analytics_http_status')!=200 or p.get('analytics_category')!='cf_analytics_exact_account_day' or p.get('recorded_count')!=0 or p.get('recorded_neurons_decimal')!='0':return None
    if not isinstance(ref.get('candidate_sha256'),str) or not re.fullmatch('[0-9a-f]{64}',ref['candidate_sha256']):return None
    initial_attempt=u.get('attempts',{}).get(initial.get('identity'),{})
    if initial.get('state')!='candidate_ready' or initial_attempt.get('status')!='complete' or initial_attempt.get('credential_fingerprint')!=fp or initial_attempt.get('kind')!='new_character_reference' or initial_attempt.get('day')!=today:return None
    identities=sorted({a['identity'],initial_attempt['identity']})
    if ref is not initial and (ref.get('initial_candidate_sha256')!=initial.get('candidate_sha256') or set(ref.get('review_rejection',{}).get('defects',[]))!={'face_readability','style_detail'}):return None
    return {'reference_identity':a['identity'],'reference_identities':identities,'reference_run':a['run'],'reference_sha256':registered_reference_sha(doc,ref),'reserved_neurons':a['neurons'],'credential_fingerprint':fp,'preflight_sha256':digest(canonical(p))}

def scope_info(prepared,cfg):
    q,w,row,center,specs,_,_,info=prepared
    if len(specs)!=TOTAL or center!=CENTER:hold('cf_298_scene_coverage_unverified')
    idx=w.inputs.read('visual-inputs-v1',w.inputs.index);rec=idx['refs'].get('lee_song_baek',{});d=q.ledger.read()[0].get('reference_registration',{})
    if rec.get('approved') is not True or rec.get('original') is not True or rec.get('sha256')!=d.get('png_sha256') or digest(canonical(rec))!=d.get('record_sha256') or not any('lee_song_baek' in [c['id'] for c in s['characters']] for s in specs):hold('cf_298_reference_unverified')
    return {'chapter':CH,'version':VERSION,'center':center,'job':row['job'],'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'owner_plan_hash':row['owner_plan_import']['plan_sha256'],'plan_hash':info['identity']['plan_hash'],'registry_sha256':info['registry_sha256'],'crop_scope':cf.forward_crop_scope(w,row,specs,cfg),'total':TOTAL}

def _unverified_status(reason):
    return {'state':'unverified','reason':reason,'done':None,'total':TOTAL,'active_request':None,'active_count':None,'reserved_request_count':None,'provider_held':None,'write_eligible':False,'qa_required':True}

def _public(e,u,row):
    if not e:return {'state':'not_started','reason':None,'day':None,'done':row.get('done',0),'total':TOTAL,'active_request':cf.provider_active(u),'active_count':int(bool(u.get('active')))+len(cf.active_runs(u)),'provider_held':False,'historical_hold_preserved':True,'reserved_neurons':0,'effective_reserved_neurons':None,'budget':None,'published':False,'qa_required':True}
    runs=cf.active_runs(u);active=int(bool(u.get('active')))+len(runs);attempts=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e.get('id')];reserved=sum(a.get('status')=='reserved' for a in attempts);unknown=sum(a.get('status')=='storage_uncertain' for a in attempts);done=row.get('done',0);batches=row.get('candidate_batches',[])
    if e.get('mode')!=MODE or e.get('state') not in ('running','paused','complete') or e.get('chapter')!=CH or e.get('version')!=VERSION or e.get('art_revision')!=row.get('art_revision') or e.get('job')!=row.get('job') or type(done) is not int or not 0<=done<=TOTAL or not isinstance(batches,list) or len(batches)!=done or reserved!=len(runs) or u.get('active') or any(a.get('status') not in ('reserved','complete','failed','storage_uncertain') for a in attempts) or e.get('legacy_sha256')!=legacy_digest(u,e['day']):return _unverified_status('cf_298_epoch_state_unverified')
    return {'state':e['state'],'reason':e.get('reason'),'day':e['day'],'done':done,'total':TOTAL,'runner_started':bool(e.get('runner')),'parallelism':e.get('parallelism'),'candidate_count':len(batches),'active_request':bool(active),'active_count':active,'reserved_request_count':reserved,'failed_request_count':sum(a.get('status')=='failed' for a in attempts),'uncertain_request_count':unknown,'provider_held':bool(e.get('hold')),'historical_hold_preserved':True,'reserved_neurons':u.get('days',{}).get(e['day'],0),'effective_reserved_neurons':cf.effective_spend(u,e['day'],e['budget']),'budget':e.get('budget'),'published':False,'qa_required':True}

def status(reader):
    q=reader.broker.art_queue
    # Strong Drive read checks before/after ETag. Serialize only the snapshot
    # with local ledger CAS, never hold across provider inference or upload.
    try:
        with q.ledger.lock:doc=q.ledger.read()[0]
    except (ArtError,ArchiveError,ValueError,TypeError,OSError,KeyError):return _unverified_status('cf_298_epoch_ledger_unverified')
    try:u=doc.get('cloudflare_image_usage',{});e=u.get('scene_epoch_298',{});row=doc.get('art_jobs',{}).get(row_key(),{});out=_public(e,u,row)
    except (ArtError,ArchiveError,ValueError,TypeError,OSError,KeyError):return _unverified_status('cf_298_epoch_state_unverified')
    if not e:
        try:
            cfg=config_now(time.time);p=context(reader,CH,VERSION,'scene-001');scope=scope_info(p,cfg);out.update(write_eligible=source_stage(q,doc,row,CH,VERSION,CENTER),context=p[-1]['context'],art_revision=scope['art_revision'],plan_hash=scope['plan_hash'],registry_sha256=scope['registry_sha256'],budget=cfg.budget,day=cfg.budget_day)
        except (ArtError,ArchiveError,ValueError,TypeError,OSError,KeyError):out['write_eligible']=False
    return out

def _scope_live(reader,q,doc,cfg,e,now,*,allow_hold=False):
    u=doc.get('cloudflare_image_usage',{});row=doc.get('art_jobs',{}).get(row_key(),{})
    return e.get('mode')==MODE and e.get('state')=='running' and (allow_hold or not e.get('hold')) and cfg.valid(now) and cfg.budget==e.get('budget') and cf.day(now)==e.get('day') and reference_proof(q,doc,cfg,now)==e.get('reference_proof') and legacy_digest(u,e['day'])==e.get('legacy_sha256') and reader.archive.center()==CENTER and not doc.get('forward_plan_stage') and source_stage(q,doc,row,CH,VERSION,CENTER) and all(row.get(k)==e.get(k) for k in ('job','art_revision','cue_hash')) and row.get('owner_plan_import',{}).get('plan_sha256')==e.get('owner_plan_hash') and not u.get('analytics_block',{}).get('day')==e['day']

def candidate_epoch_allowed(doc,ch,v,row,scene,run):
    """Only internal already-reserved exact epoch run may bypass legacy intake fence.
    A sibling's later failure does not invalidate a successfully returned image.
    """
    if ch!=CH or v!=VERSION or not run:return False
    u=doc.get('cloudflare_image_usage',{});e=u.get('scene_epoch_298',{});a=cloudflare_intake_guard(doc,ch,v,row,scene,run)
    return bool(a and e.get('mode')==MODE and e.get('state')=='running' and a.get('epoch')==e.get('id') and a.get('art_revision')==e.get('art_revision') and a.get('day')==e.get('day') and e.get('legacy_sha256')==legacy_digest(u,e['day']))

def _proof(snapshot,covered,usage,cfg):
    today=cfg.budget_day;reserved=usage['days'][today];actual=snapshot['neurons_micro']
    if snapshot['day']!=today or snapshot['account']!=usage['account'] or snapshot['count']!=len(covered) or any(a['status']!='complete' for a in covered) or sum(a['neurons'] for a in covered)!=reserved or not 0<actual<=reserved*1000000:hold('cf_298_exact_meter_unverified')
    return {**snapshot,'baseline_count':0,'baseline_neurons_micro':0,'expected_count':len(covered),'ledger_reserved_neurons':reserved,'covered':covered,'actual_local_neurons_micro':actual,'reservations_released':False,'effective_spend_reconciled':True}

def start(reader,body,*,clock=time.time,meter_post=None):
    if not isinstance(body,dict) or set(body)!={'confirm','free_confirmed','source_consent','exclusive_today','utc_day','context'} or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent','exclusive_today')) or body['utc_day']!=cf.day(clock()):hold('cf_298_epoch_confirmation_required')
    cfg=config_now(clock);prepared=context(reader,CH,VERSION,'scene-001');q,w,row,_,specs,_,_,info=prepared;scope=scope_info(prepared,cfg);doc=q.ledger.read()[0];u=doc.get('cloudflare_image_usage',{});today=cf.day(clock());rp=reference_proof(q,doc,cfg,clock());legacy=legacy_digest(u,today);covered=cf.covered_receipts(u,today)
    if body['context']!=info['context'] or not source_stage(q,doc,row,CH,VERSION,CENTER) or not rp or not legacy or u.get('scene_epoch_298') or cf.provider_active(u) or u.get('batch',{}).get('status')=='running' or not cf.idle(doc) or doc.get('forward_plan_stage') or row.get('done')!=0 or row.get('candidate_batches') or row.get('alternate_intake') or sorted(a['identity'] for a in covered)!=rp['reference_identities'] or u.get('analytics_baselines',{}).get(today) or u.get('analytics_reconciliations',{}).get(today):hold('cf_298_epoch_not_eligible')
    snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg);uid=uuid.uuid4().hex
    epoch={**scope,'mode':MODE,'id':uid,'state':'running','day':today,'budget':cfg.budget,'parallelism':3,'reference_proof':rp,'legacy_sha256':legacy,'at':clock()}
    baseline={'day':today,'account':u['account'],'count':0,'neurons_micro':0,'budget':cfg.budget,'external_reserved_neurons':cf.MAX_DAILY_NEURONS-cfg.budget,'origin':'before_reference_verified_runtime_preflight','preflight_sha256':rp['preflight_sha256']}
    def op(d):
        live=d.get('cloudflare_image_usage',{});cur=d['art_jobs'][row_key()]
        if live.get('scene_epoch_298') or cf.provider_active(live) or not cf.idle(d) or d.get('forward_plan_stage') or not source_stage(q,d,cur,CH,VERSION,CENTER) or cur.get('done')!=0 or cur.get('candidate_batches') or reference_proof(q,d,cfg,clock())!=rp or legacy_digest(live,today)!=legacy or cf.covered_receipts(live,today)!=covered or live.get('days')!=u.get('days') or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=scope['registry_sha256'] or live.get('analytics_baselines',{}).get(today):return False,False
        live['scene_epoch_298']=copy.deepcopy(epoch);live.setdefault('analytics_baselines',{})[today]=baseline;live.setdefault('analytics_reconciliations',{})[today]=[proof];live['analytics_verified']={k:snap[k] for k in ('day','count','neurons_micro','checked_at')};return True,True
    if not q.ledger.mutate(op):hold('cf_298_epoch_not_eligible')
    return epoch

def epoch_lane_idle(doc,epoch):
    from hosted_art_queue import independent_audio_claim_valid
    return independent_audio_claim_valid(doc,epoch)

def reserve(reader,cfg,epoch,scene,cache,*,clock=time.time):
    p=context(reader,CH,VERSION,scene,cache=cache);q,w,row,_,specs,_,refs,info=p;scope=scope_info(p,cfg)
    if any(scope[k]!=epoch[k] for k in scope) or info['scene_saved'] or info['upload_pending'] or info['repair_pending']:hold('cf_298_epoch_scope_changed')
    spec=specs[info['scene_index']];parts=cf.reference_inputs(spec,refs,cf.select_crops(spec,cfg));data=cf.fields(spec,parts,info['evidence']);charge=cf.reserve_neurons(parts);run=uuid.uuid4().hex;identity=digest(canonical({'epoch':epoch['id'],'context':info['context'],'prompt':digest(data['prompt'].encode()),'refs':cf.reference_receipt(parts)}));record={'identity':identity,'run':run,'epoch':epoch['id'],'status':'reserved','day':epoch['day'],'neurons':charge,'chapter':CH,'version':VERSION,'art_revision':row['art_revision'],'scene':scene,'model':cf.MODEL,'references':cf.reference_receipt(parts),'prompt_sha256':digest(data['prompt'].encode()),'seed':spec['seed'],'at':clock(),'credential_fingerprint':cf.credential_fingerprint(q,cfg)}
    def op(d):
        u=d['cloudflare_image_usage'];e=u.get('scene_epoch_298',{});cur=d['art_jobs'][row_key()]
        if e.get('id')!=epoch['id'] or not _scope_live(reader,q,d,cfg,e,clock()) or not epoch_lane_idle(d,e) or u.get('active') or len(cf.active_runs(u))>=3 or cur.get('candidate_upload') or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=epoch['registry_sha256'] or any(a.get('chapter')==CH and a.get('version')==VERSION and a.get('art_revision')==row['art_revision'] and a.get('scene')==scene for a in u['attempts'].values()):hold('cf_298_epoch_scope_changed')
        if cf.effective_spend(u,epoch['day'],cfg.budget)+charge>cfg.budget:hold('cf_298_epoch_budget_exhausted')
        u['days'][epoch['day']]+=charge;u['attempts'][identity]=record;u.setdefault('active_runs',{})[run]=identity;return True,True
    q.ledger.mutate(op)
    return {'q':q,'reader':reader,'config':cfg,'row':row,'ch':CH,'v':VERSION,'scene':scene,'run':run,'identity':identity,'info':info,'parts':parts,'data':data,'parallel':True,'context_cache':cache,'charge':charge,'epoch':epoch['id']}

def finish(res,status,code=None,media=None,*,clock=time.time):
    q=res['q']
    def op(d):
        u=d['cloudflare_image_usage'];e=u.get('scene_epoch_298',{});a=u['attempts'].get(res['identity'],{})
        if e.get('id')!=res['epoch'] or a.get('epoch')!=e['id'] or u.get('active_runs',{}).get(res['run'])!=res['identity'] or a.get('status')!='reserved':hold('cf_298_epoch_receipt_uncertain')
        a.update(status=status,finished_at=clock());u['active_runs'].pop(res['run']);
        if not u['active_runs']:u.pop('active_runs')
        if media:a['provider_media']=media
        if code:a['code']=code;e.setdefault('hold',{'code':code,'at':clock(),'failed_identity':res['identity']})
        return True,True
    q.ledger.mutate(op)

def request_one(res,*,clock=time.time,post=None):
    q=res['q']
    with q.ledger.lock:doc=q.ledger.read()[0]
    u=doc['cloudflare_image_usage'];e=u.get('scene_epoch_298',{})
    if e.get('id')!=res['epoch'] or not _scope_live(res['reader'],q,doc,res['config'],e,clock()) or not epoch_lane_idle(doc,e) or not cf.reservation_active(u,res):hold('cf_298_epoch_scope_changed')
    try:return cf.request(res['config'],res['data'],res['parts'],post=post)
    except cf.Held as exc:finish(res,'failed',exc.code,clock=clock);raise

def store_one(res,png,media,*,clock=time.time):
    # Reuse exact existing encrypted per-scene intake and verification.
    from hosted_alt_candidate import upload
    import base64
    origin={'provider':'Cloudflare Workers AI','model':cf.MODEL,'generation_id':'client-'+res['run'],'reference_conditioned':True,'notes':'Exact approved source refs & reviewed crop selection, actual independent 298 epoch. Native provider '+media['original_provider_format']+' SHA '+media['original_provider_image_sha256']+'; '+media['conversion']+'. Prompt SHA '+digest(res['data']['prompt'].encode())+'.'}
    try:
        result=upload(res['reader'],CH,VERSION,res['scene'],{'context':res['info']['context'],'png_base64':base64.b64encode(png).decode(),'png_sha256':digest(png),'provenance':origin,'confirm':True},cloudflare_run=res['run'],context_cache=res['context_cache'])
        if result.get('qa_required') is not True or result.get('published') is not False:hold('cf_298_epoch_storage_uncertain')
    except Exception:finish(res,'storage_uncertain','cf_298_epoch_storage_uncertain',media,clock=clock);raise
    finish(res,'complete',media=media,clock=clock)

def reconcile(reader,cfg,epoch,*,clock=time.time,meter_post=None):
    q=reader.broker.art_queue;d=q.ledger.read()[0];u=d['cloudflare_image_usage'];e=u.get('scene_epoch_298',{});covered=cf.covered_receipts(u,epoch['day']);old=u.get('analytics_reconciliations',{}).get(epoch['day'],[])
    if e.get('id')!=epoch['id'] or not _scope_live(reader,q,d,cfg,e,clock()) or cf.provider_active(u) or not old or old[-1]['covered']==covered:hold('cf_298_epoch_meter_held')
    snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg)
    if snap['neurons_micro']<old[-1]['neurons_micro']:hold('cf_298_epoch_meter_held')
    def op(x):
        live=x['cloudflare_image_usage'];ev=live.get('scene_epoch_298',{})
        if ev.get('id')!=epoch['id'] or not _scope_live(reader,q,x,cfg,ev,clock()) or cf.provider_active(live) or cf.covered_receipts(live,epoch['day'])!=covered or live.get('analytics_reconciliations',{}).get(epoch['day'])!=old or len(old)>=16:hold('cf_298_epoch_meter_held')
        live['analytics_reconciliations'][epoch['day']].append(proof);live['analytics_verified']={k:snap[k] for k in ('day','count','neurons_micro','checked_at')};return True,True
    q.ledger.mutate(op)

def resume(reader,body,*,clock=time.time,meter_post=None):
    """Only verified budget-pause continuation of the same immutable grant.
    Never a provider denial, uncertain result, failed or reserved attempt replay.
    """
    if not isinstance(body,dict) or set(body)!={'confirm','utc_day'} or body['confirm'] is not True or body['utc_day']!=cf.day(clock()):hold('cf_298_epoch_confirmation_required')
    cfg=config_now(clock);q=reader.broker.art_queue;doc=q.ledger.read()[0];u=doc['cloudflare_image_usage'];e=u.get('scene_epoch_298',{});covered=cf.covered_receipts(u,cfg.budget_day);old=u.get('analytics_reconciliations',{}).get(cfg.budget_day,[])
    if e.get('state')!='paused' or e.get('reason')!='cf_298_epoch_budget_exhausted' or e.get('hold') or cf.provider_active(u) or not epoch_lane_idle(doc,e) or not _scope_live(reader,q,doc,cfg,{**e,'state':'running'},clock()) or not old or len(e.get('resume_history',[]))>=4 or any(a['status']!='complete' for a in covered):hold('cf_298_epoch_resume_held')
    snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg)
    if snap['neurons_micro']<old[-1]['neurons_micro'] or (snap['neurons_micro']+999999)//1000000>=cfg.budget:hold('cf_298_epoch_resume_held')
    def op(x):
        live=x['cloudflare_image_usage'];ev=live.get('scene_epoch_298',{})
        if ev!=e or cf.provider_active(live) or not epoch_lane_idle(x,ev) or not _scope_live(reader,q,x,cfg,{**ev,'state':'running'},clock()) or cf.covered_receipts(live,cfg.budget_day)!=covered or live.get('analytics_reconciliations',{}).get(cfg.budget_day)!=old or len(old)>=16:hold('cf_298_epoch_resume_held')
        if old[-1]['covered']!=covered or old[-1]['neurons_micro']!=proof['neurons_micro']:live['analytics_reconciliations'][cfg.budget_day].append(proof)
        ev.setdefault('resume_history',[]).append({'runner':ev.get('runner'),'reason':ev['reason'],'finished_at':ev.get('finished_at'),'at':clock()});ev.pop('runner',None);ev.pop('reason',None);ev.pop('finished_at',None);ev['state']='running';return True,copy.deepcopy(ev)
    return q.ledger.mutate(op)

def run(reader,epoch,*,clock=time.time,post=None,meter_post=None):
    q=reader.broker.art_queue;runner=uuid.uuid4().hex
    def begin(d):
        e=d['cloudflare_image_usage'].get('scene_epoch_298',{})
        if e.get('id')!=epoch['id'] or e.get('state')!='running' or e.get('runner'):return False,False
        e['runner']=runner;return True,True
    if not q.ledger.mutate(begin):return
    # Genuine authorized batch start, not periodic pings. The optional worker
    # may prepare next source and claim only the exact independent audio lease.
    from hosted_art_queue import independent_cf_audio_scope
    try:
        with q.ledger.lock:current=q.ledger.read()[0]
        if independent_cf_audio_scope(current,reader.archive.center()) and callable(getattr(reader.broker,'wake',None)):reader.broker.wake()
    except (ArchiveError,ValueError,TypeError,KeyError,OSError):pass
    reason=None;cache=AlternateContextCache();pending={};next_scene=1;boundaries=set()
    try:
        cfg=config_now(clock)
        with ThreadPoolExecutor(max_workers=3) as pool:
            while next_scene<=TOTAL or pending:
                if pending and (len(pending)>=3 or reason or next_scene>TOTAL):
                    for future in wait(tuple(pending),return_when=FIRST_COMPLETED).done:
                        r=pending.pop(future)
                        try:png,media=future.result();store_one(r,png,media,clock=clock)
                        except Exception as exc:
                            reason=reason or getattr(exc,'code','cf_298_epoch_uncertain')
                            # A pre-request rejection has no provider result; leave reservation held.
                    continue
                if reason=='cf_298_epoch_budget_exhausted' and not pending:
                    d=q.ledger.read()[0];u=d['cloudflare_image_usage'];key=digest(canonical(cf.covered_receipts(u,epoch['day'])))
                    if key in boundaries:break
                    boundaries.add(key)
                    try:reconcile(reader,cfg,epoch,clock=clock,meter_post=meter_post);reason=None
                    except Exception:break
                if reason:break
                try:
                    current=q.ledger.read()[0]['art_jobs'][row_key()];saved=[x for x in current.get('candidate_batches',[]) if x.get('start')==next_scene-1]
                    if saved:
                        if len(saved)!=1 or saved[0].get('end')!=next_scene or saved[0].get('plan_hash')!=epoch['plan_hash'] or saved[0].get('source')!='owner_alternate_generation_v1':hold('cf_298_epoch_scope_changed')
                        next_scene+=1;continue
                    r=reserve(reader,cfg,epoch,f'scene-{next_scene:03d}',cache,clock=clock);next_scene+=1;pending[pool.submit(request_one,r,clock=clock,post=post)]=r
                except cf.Held as exc:reason=exc.code
                except Exception:reason='cf_298_epoch_uncertain'
    except Exception as exc:reason=reason or getattr(exc,'code','cf_298_epoch_uncertain')
    def end(d):
        u=d['cloudflare_image_usage'];e=u.get('scene_epoch_298',{});row=d['art_jobs'][row_key()]
        if e.get('id')!=epoch['id'] or e.get('runner')!=runner or e.get('state')!='running':return False,False
        done=row.get('done')==TOTAL and row.get('state')=='review_required' and not cf.provider_active(u) and not e.get('hold') and reason is None
        e.update(state='complete' if done else 'paused',reason='visual_qa_required' if done else reason or 'cf_298_epoch_uncertain',finished_at=clock());return True,True
    q.ledger.mutate(end)

def install(app,reader):
    @app.get(API)
    def read_status():
        try:return status(reader)
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_298_epoch_status_unverified') from None
    @app.post(API,status_code=202)
    @app.post(API+'/resume',status_code=202)
    async def submit(request:Request,background_tasks:BackgroundTasks):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:e=await run_in_threadpool(resume if request.url.path.endswith('/resume') else start,reader,body)
        except cf.Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_298_epoch_unconfirmed') from None
        background_tasks.add_task(run,reader,e);return {'state':'authorized','day':e['day'],'total':e['total'],'parallelism':e['parallelism'],'budget':e['budget'],'qa_required':True}
    @app.get(PAGE)
    def page(request:Request):
        csrf=html.escape(request.state.session['csrf'],quote=True)
        return HTMLResponse(f'''<!doctype html><meta charset="utf-8"><title>Independent 298 Cloudflare epoch</title><link rel="stylesheet" href="/alternate-review.css"><main><h1>Chapter 298 independent Cloudflare batch</h1><p>One exact owner-approved new chapter grant, no historical denial retry, free-only, durable per-scene candidates and independent QA.</p><form id="epoch" data-csrf="{csrf}" data-api="{API}"><label><input id="free" type="checkbox"> Confirm current free account</label><label><input id="source" type="checkbox"> Confirm exact grounded plan and approved style references</label><label><input id="exclusive" type="checkbox"> Confirm exclusive account usage today</label><button disabled id="go">Start one new chapter 298 batch</button><button disabled id="resume" type="button">Resume this same budget-paused grant after verified meter</button></form><pre id="status" role="status">Reading exact state…</pre></main><script src="{PAGE}/script.js" defer></script>''')
    @app.get(PAGE+'/script.js')
    def script():return Response(JS,media_type='application/javascript')

JS="""(()=>{'use strict';const f=document.getElementById('epoch'),go=document.getElementById('go'),resume=document.getElementById('resume'),s=document.getElementById('status'),free=document.getElementById('free'),source=document.getElementById('source'),exclusive=document.getElementById('exclusive');let d=null,busy=false;function controls(){go.disabled=busy||!d||!d.write_eligible||!free.checked||!source.checked||!exclusive.checked;resume.disabled=busy||!d||d.state!=='paused'||d.reason!=='cf_298_epoch_budget_exhausted'||d.active_request||d.provider_held||!free.checked||!source.checked||!exclusive.checked}for(const i of [free,source,exclusive])i.addEventListener('change',controls);fetch(f.dataset.api,{credentials:'same-origin',cache:'no-store'}).then(r=>r.json()).then(x=>{d=x;s.textContent=JSON.stringify(d,null,2);controls()}).catch(()=>s.textContent='Read only status unavailable.');resume.addEventListener('click',async()=>{if(resume.disabled)return;busy=true;controls();try{const r=await fetch(f.dataset.api+'/resume',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify({confirm:true,utc_day:d.day})});s.textContent=JSON.stringify(await r.json(),null,2)}catch{s.textContent='Unconfirmed. Reload read-only status, never resubmit.'}});f.addEventListener('submit',async e=>{e.preventDefault();if(go.disabled)return;busy=true;controls();try{const r=await fetch(f.dataset.api,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify({confirm:true,free_confirmed:true,source_consent:true,exclusive_today:true,utc_day:d.day,context:d.context})});s.textContent=JSON.stringify(await r.json(),null,2)}catch{s.textContent='Unconfirmed. Reload read-only status, never resubmit.'}})})();"""
