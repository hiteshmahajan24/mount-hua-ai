"""One genuinely QA-rejected scene, one same-day same-account correction.
The completed image epoch remains immutable; this is not a retry of any denied
or uncertain request. All current-day receipts and official meter must settle.
"""
import copy,time,uuid,re,os,json
from hosted_visual_worker import canonical,digest
import hosted_cloudflare_image as cf
from hosted_cf_298_epoch import reference_proof,legacy_digest,scope_info,_proof,MODE as M298
from hosted_cf_forward_chain import _prior_epoch,_epoch_scope,_settled,MODE as MFORWARD
from hosted_alt_candidate import context,AlternateContextCache,cloudflare_intake_guard
from hosted_visual_qa import (_partial_snapshot_prepared,authoritative_scene_receipt,
    manual_repair_metadata,selected_candidate_receipt,scene_fingerprint,signature)

MODE='cf_exact_epoch_quality_repair_v1'
FLAG='MOUNT_HUA_CF_QUALITY_REPAIR_ENABLED'

def held(code='cf_quality_repair_held'):raise cf.Held(code)

def base_scope(reader,q,d,cfg,e,now,stage=None):
    u=d.get('cloudflare_image_usage',{});today=cf.day(now);initial=u.get('scene_epoch_298',{})
    if os.getenv(FLAG)!='1' or not cfg.valid(now) or not 0<cfg.budget<=9000 or cf.dispatch_stopped(reader,None) or d.get('forward_plan_stage')!=stage or not cf.idle(d) or reader.archive.center()!=e.get('center') or q.store.progress().get('current')!=str(e.get('center')):return False
    if e!=_prior_epoch(u) or e.get('day')!=today or e.get('budget')!=cfg.budget or e.get('hold') or e.get('reason')!='visual_qa_required' or u.get('account')!=digest(cfg.account.encode()) or initial.get('legacy_sha256')!=legacy_digest(u,today) or reference_proof(q,d,cfg,now)!=initial.get('reference_proof') or u.get('analytics_block',{}).get('day')==today or u.get('batch',{}).get('status')=='running':return False
    if e.get('mode')==MFORWARD and not _epoch_scope(u,q,cfg,now):return False
    if e.get('mode') not in (M298,MFORWARD):return False
    base=u.get('analytics_baselines',{}).get(today,{});proofs=u.get('analytics_reconciliations',{}).get(today,[])
    if base.get('account')!=u['account'] or base.get('day')!=today or base.get('count')!=0 or base.get('neurons_micro')!=0 or base.get('budget')!=cfg.budget or base.get('external_reserved_neurons',cf.MAX_DAILY_NEURONS)+cfg.budget>cf.MAX_DAILY_NEURONS or not isinstance(proofs,list) or not proofs:return False
    row=d.get('art_jobs',{}).get(f"{e['chapter']}:{e['version']}",{})
    cat=q.store.catalog()['chapters'].get(str(e['chapter']),{})
    return (q.eligible(row) and not q.already_approved(e['chapter'],e['version']) and cat.get('version')==e['version'] and cat.get('archive',{}).get('state')=='verified' and all(row.get(k)==e.get(k) for k in ('job','art_revision','cue_hash')) and row.get('candidate_plan_hash')==e.get('plan_hash') and row.get('total')==row.get('done')==e.get('total') and not row.get('qa_publish_claim') and not row.get('claim'))

def archive_equal(reader,e,cache):
    cat=reader.store.catalog()['chapters'].get(str(e['chapter']),{})
    return bool(cache.scope and cat.get('version')==e['version'] and cat.get('archive',{}).get('state')=='verified' and digest(canonical(cat['archive']))==cache.scope[-1])

def inputs_equal(w,e,info,timings):
    index=w.inputs.read('visual-inputs-v1',w.inputs.index)
    if digest(canonical(index))!=info['registry_sha256']:return False
    if e['mode']==M298:return info['registry_sha256']==e['registry_sha256']
    oid=index.get('plans',{}).get(f"{e['chapter']}:{e['version']}")
    return bool(oid and digest(canonical(index['refs']))==e['registry_sha256'] and digest(canonical(w.inputs.read('visual-plan-v1',oid)))==e['range_plan_sha256'] and digest(canonical(timings))==e['timings_sha256'])

def intake_allowed(d,ch,v,row,scene,run):
    stage=d.get('forward_plan_stage') or {}
    if not run or stage.get('kind')!=MODE or stage.get('chapter')!=ch or stage.get('version')!=v or stage.get('scene')!=scene or stage.get('run')!=run:return False
    a=cloudflare_intake_guard(d,ch,v,row,scene,run)
    return bool(a and a.get('kind')==MODE and a.get('identity')==stage.get('identity') and a.get('epoch')==stage.get('epoch') and a.get('repair_attempt')==1 and a.get('art_revision')==row.get('art_revision'))

V2_PILOT_FLAG='MOUNT_HUA_CF_V2_REPAIR_PILOT_JSON'
V2_PILOT_MODE='grounded_distinct_cast_298_pilot_v1'

def _pilot_approval(doc,e,row,scenes):
    from hosted_visual_qa import CHECKS
    u=doc['cloudflare_image_usage'];out={}
    for name in scenes:
        review=row.get('qa_scene_receipts',{}).get(name,{})
        current=row.get('candidate_repairs',{}).get(name,{})
        rec=current.get('receipt',{})
        matches=[a for a in u.get('attempts',{}).values() if a.get('epoch')==e['id'] and a.get('scene')==name and a.get('repair_attempt')==1]
        if len(matches)!=1 or current.get('attempt')!=1:return None
        a=matches[0]
        if a.get('kind')!=MODE or a.get('status')!='complete' or a.get('prompt_revision')!=cf.PROMPT_REVISION_V2 or a.get('model')!=cf.MODEL or a.get('provider_media',{}).get('converted_png_sha256')!=rec.get('original_png_sha256') or rec.get('origin',{}).get('provider')!='Cloudflare Workers AI' or rec['origin'].get('model')!=cf.MODEL or rec['origin'].get('generation_id')!='client-'+str(a.get('run')) or review.get('scope')!='exact_scene_qa_v1' or review.get('decision')!='approve' or review.get('scene')!=name or review.get('candidate')!=scene_fingerprint(row,name) or not isinstance(review.get('image_sha256'),str) or not re.fullmatch('[0-9a-f]{64}',review['image_sha256']) or set(review.get('checks',[]))!=set(CHECKS) or not isinstance(review.get('note'),str) or len(review['note'].strip())<3:return None
        out[name]={'review_sha256':digest(canonical(review)),'candidate_receipt_sha256':digest(canonical(rec)),'provider_receipt_sha256':digest(canonical(a))}
    return out

def pilot_gate(doc,e,row,specs,scene,revision):
    """Exact manual V2 sample policy; no autonomous repair loop.
    The selected 2–3 actual initial rejects can each be corrected once.
    Beyond the sample, all actual sample V2 candidates must have fresh
    exact six-check approvals; a rejected/native fallback sample is not pass.
    """
    if e['chapter']!=298:return None
    u=doc['cloudflare_image_usage'];pilots=u.get('quality_prompt_pilots',{})
    if not isinstance(pilots,dict):held('cf_quality_v2_pilot_scope_held')
    pilot=pilots.get(e['id']);has_pilot=e['id'] in pilots
    if has_pilot and (not isinstance(pilot,dict) or not pilot):held('cf_quality_v2_pilot_scope_held')
    if not has_pilot and revision==cf.PROMPT_REVISION:return None
    if revision!=cf.PROMPT_REVISION_V2:held('cf_quality_v2_pilot_revision_held')
    try:scenes=json.loads(os.getenv(V2_PILOT_FLAG,'[]'))
    except (ValueError,TypeError):held('cf_quality_v2_pilot_scope_held')
    byid={s['id']:s for s in specs}
    if not isinstance(scenes,list) or not 2<=len(scenes)<=3 or any(not isinstance(n,str) or n not in byid for n in scenes) or len(set(scenes))!=len(scenes):held('cf_quality_v2_pilot_scope_held')
    counts={len(s['characters']) for s in specs if s['characters']};chosen={len(byid[n]['characters']) for n in scenes if byid[n]['characters']}
    if len(counts)>1 and not {min(counts),max(counts)}<=chosen:held('cf_quality_v2_pilot_scope_held')
    scope={'mode':V2_PILOT_MODE,'epoch':e['id'],'chapter':e['chapter'],'version':e['version'],'day':e['day'],'art_revision':e['art_revision'],'plan_hash':e['plan_hash'],'registry_sha256':e['registry_sha256'],'prompt_revision':revision,'scenes':scenes}
    if not has_pilot:
        if scene not in scenes or any(row.get('qa_scene_receipts',{}).get(n,{}).get('decision')!='reject' or row['qa_scene_receipts'][n].get('scope')!='exact_scene_qa_v1' or row.get('candidate_repairs',{}).get(n) or row.get('qa_rejected_history',{}).get(n) for n in scenes):held('cf_quality_v2_pilot_scope_held')
        return scope
    if not isinstance(pilot,dict) or any(pilot.get(k)!=v for k,v in scope.items()):held('cf_quality_v2_pilot_scope_held')
    if scene in scenes:return copy.deepcopy(pilot)
    approvals=_pilot_approval(doc,e,row,scenes)
    if not approvals or pilot.get('approval_proof') is not None and pilot['approval_proof']!=approvals:held('cf_quality_v2_pilot_qa_required')
    return {**pilot,'approval_proof':approvals}

def reserve(reader,ch,v,scene,body,*,clock=time.time,meter_post=None,_simple=False,_simple_view=False):
    keys={'confirm','correction_reviewed','candidate','image_sha256','review_sha256','defect','correction'}
    if not isinstance(body,dict) or set(body)!=keys or body['confirm'] is not True or body['correction_reviewed'] is not True or not isinstance(body['defect'],str) or body['defect'] not in cf.REPAIR_DEFECTS or not isinstance(body['correction'],str) or not 12<=len(body['correction'].strip())<=400 or any(ord(c)<32 for c in body['correction']) or any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{64}',body[k]) for k in ('candidate','image_sha256','review_sha256')):held('cf_quality_repair_confirmation_required')
    cfg=cf.Config.from_env(clock());cache=AlternateContextCache();prepared=context(reader,ch,v,scene,cache=cache);q,w,row,center,specs,timings,refs,info=prepared
    _,_,_,fp,detail,_,_=_partial_snapshot_prepared(ch,v,scene,prepared);r=authoritative_scene_receipt(row,fp,detail);old=r.get('receipt')
    if not old or old.get('decision')!='reject' or len(old['note'].strip())<12 or r['receipt_sha256']!=body['review_sha256'] or fp!=body['candidate'] or detail['image']['sha256']!=body['image_sha256']:held('cf_quality_repair_identity_invalid')
    full=manual_repair_metadata(row,specs);pos,prior,attempt=selected_candidate_receipt(row,scene)
    if attempt!=0 or row.get('qa_rejected_history',{}).get(scene):held('cf_quality_repair_limit')
    with q.ledger.lock:d=q.ledger.read()[0]
    u=d['cloudflare_image_usage'];e=_prior_epoch(u);today=cf.day(clock())
    if not e or (e['chapter'],e['version'])!=(ch,v) or not base_scope(reader,q,d,cfg,e,clock()) or not _settled(u,today) or d['art_jobs'][f'{ch}:{v}']!=row or not inputs_equal(w,e,info,timings) or not archive_equal(reader,e,cache):held()
    if e['mode']==M298:
        scope=scope_info(prepared,cfg)
        if any(e.get(k)!=val for k,val in scope.items()):held()
        crop=cf.select_crops(specs[pos],cfg)
    else:
        profile=u['forward_chain']['policy']['crop_profile'];crop={name:profile[name] for name in e['scene_selection'][scene]}
    original_parts=cf.reference_inputs(specs[pos],refs,crop);parts=original_parts;revision=cf.selected_prompt_revision();simple=None;simple_view=None
    if _simple and _simple_view:held()
    if _simple_view:
        from hosted_cf_simple_view_diagnostic import gate
        from hosted_cf_simple_view import REVISION,single_views,fields
        if revision!=cf.PROMPT_REVISION_V2:held('cf_simple_view_diagnostic_held')
        simple_view=gate(d,e,row,specs,w,scene,body);pilot=None;revision=REVISION
        parts=single_views(specs[pos],refs);data=fields(specs[pos],parts,info['evidence'])
    elif _simple:
        from hosted_cf_simple_pilot import simple_gate
        if revision!=cf.PROMPT_REVISION_V2:held('cf_simple_pilot_held')
        simple=simple_gate(d,e,row,specs,w,scene,body);pilot=None
        data=cf.fields(specs[pos],parts,info['evidence'],revision=revision)
    else:
        pilot=pilot_gate(d,e,row,specs,scene,revision)
        data=cf.fields(specs[pos],parts,info['evidence'],revision=revision)
    charge=cf.reserve_neurons(parts)
    matching=[a for a in u['attempts'].values() if a.get('epoch')==e['id'] and a.get('scene')==scene]
    if len(matching)!=1 or matching[0].get('status')!='complete' or matching[0].get('model')!=cf.MODEL or matching[0].get('references')!=cf.reference_receipt(original_parts) or matching[0].get('provider_media',{}).get('converted_png_sha256')!=prior.get('original_png_sha256') or prior.get('origin',{}).get('generation_id')!='client-'+matching[0]['run']:held('cf_quality_repair_identity_invalid')
    correction=body['correction'].strip();directive=f"ISOLATED REVIEWED VISUAL CORRECTION ({body['defect']}): {correction}\nActual review finding: {old['note']}. Preserve exact source-grounded events, cast, setting, time, costume and style. Correct only the defect; no new story event, duplicate character or changed source identity."
    # V2 leads with the reviewed correction rather than burying it after a
    # long generic prompt. V1 stays byte-identical for prior/disabled policy.
    data['prompt']=directive+'\n'+data['prompt'] if revision==cf.PROMPT_REVISION_V2 or simple_view is not None else data['prompt']+'\n'+directive
    if len(data['prompt'])>8000:held()
    covered=cf.covered_receipts(u,today);proofs=u['analytics_reconciliations'][today];snap=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post);proof=_proof(snap,covered,u,cfg)
    if snap['neurons_micro']<proofs[-1]['neurons_micro'] or snap['count']>proofs[-1]['count'] and snap['neurons_micro']<=proofs[-1]['neurons_micro'] or (snap['neurons_micro']+999999)//1000000+charge>cfg.budget:held('cf_quality_repair_meter_held')
    run=uuid.uuid4().hex;ph=digest(data['prompt'].encode());identity=digest(canonical({'epoch':e['id'],'context':info['context'],'rejected_review_sha256':body['review_sha256'],'prior_receipt_sha256':digest(canonical(prior)),'prompt_sha256':ph,'references':cf.reference_receipt(parts)}))
    stage={'kind':MODE,'chapter':ch,'version':v,'scene':scene,'run':run,'identity':identity,'epoch':e['id']}
    rec={**stage,'status':'reserved','day':today,'neurons':charge,'art_revision':row['art_revision'],'model':cf.MODEL,'references':cf.reference_receipt(parts),'prompt_sha256':ph,'prompt_revision':revision,'seed':specs[pos]['seed'],'at':clock(),'credential_fingerprint':cf.credential_fingerprint(q,cfg),'repair_attempt':1,'rejected_image_sha256':body['image_sha256'],'rejected_review_sha256':body['review_sha256'],'prior_receipt_sha256':digest(canonical(prior)),'defect':body['defect'],'correction_sha256':digest(correction.encode())}
    if simple is not None:rec.update(simple_pilot_mode=simple['mode'],simple_target_sha256=digest(canonical(simple['targets'][scene])))
    if simple_view is not None:rec.update(simple_view_mode=simple_view['mode'],simple_view_target_sha256=digest(canonical(simple_view['targets'][scene])),original_conditioning_sha256=digest(canonical(cf.reference_receipt(original_parts))))
    def op(x):
        live=x['cloudflare_image_usage'];current=x['art_jobs'][f'{ch}:{v}']
        if not base_scope(reader,q,x,cfg,e,clock()) or not _settled(live,today) or current!=row or not inputs_equal(w,e,info,timings) or not archive_equal(reader,e,cache) or cf.covered_receipts(live,today)!=covered or live['analytics_reconciliations'][today]!=proofs or identity in live['attempts'] or len(proofs)>=120:held()
        if simple_view is not None:
            if gate(x,e,current,specs,w,scene,body,read_images=False)!=simple_view:held('cf_simple_view_diagnostic_held')
            exact=copy.deepcopy(simple_view);exact['admitted'][scene]={'identity':identity,'run':run,'review_sha256':body['review_sha256'],'references':copy.deepcopy(rec['references'])}
            live.setdefault('simple_view_diagnostics',{})[e['id']]=exact
        elif simple is not None:
            if simple_gate(x,e,current,specs,w,scene,body,read_images=False)!=simple:held('cf_simple_pilot_held')
            exact=copy.deepcopy(simple);exact['admitted'][scene]={'identity':identity,'run':run,'review_sha256':body['review_sha256']}
            live.setdefault('simple_quality_pilots',{})[e['id']]=exact
        else:
            if pilot_gate(x,e,current,specs,scene,revision)!=pilot:held('cf_quality_v2_pilot_scope_held')
            if pilot is not None:live.setdefault('quality_prompt_pilots',{})[e['id']]=copy.deepcopy(pilot)
        if proofs[-1]['covered']!=covered or proofs[-1]['neurons_micro']!=proof['neurons_micro']:live['analytics_reconciliations'][today].append(proof)
        live['analytics_verified']={k:snap[k] for k in ('day','count','neurons_micro','checked_at')}
        if cf.effective_spend(live,today,cfg.budget)+charge>cfg.budget:held('cf_quality_repair_meter_held')
        current.setdefault('qa_rejected_history',{}).setdefault(scene,[]).append({'review':copy.deepcopy(old),'candidate':copy.deepcopy(prior),'quality_repair':copy.deepcopy(rec)})
        if full not in current.setdefault('qa_prior_candidate_signatures',[]):current['qa_prior_candidate_signatures'].append(full)
        current['qa_scene_receipts'].pop(scene);current['repair_pending']={scene:1};current.update(state='queued',phase='waiting_approved_worker',updated=clock())
        x['forward_plan_stage']=copy.deepcopy(stage);live['days'][today]+=charge;live['attempts'][identity]=copy.deepcopy(rec);live['active']=run
        return True,True
    if not q.ledger.mutate(op):held()
    return {'reader':reader,'q':q,'w':w,'config':cfg,'epoch':e,'stage':stage,'ch':ch,'v':v,'scene':scene,'run':run,'identity':identity,'repair_attempt':1,'info':info,'timings':timings,'context_cache':cache,'parts':parts,'data':data,'prompt_revision':revision,'charge':charge,'parallel':False,'simple':simple,'simple_specs':specs,'simple_view':simple_view}

def finish(res,state,code=None,media=None,*,clock=time.time):
    def op(d):
        u=d['cloudflare_image_usage'];a=u['attempts'][res['identity']]
        if d.get('forward_plan_stage')!=res['stage'] or not cf.reservation_active(u,res):held('cf_quality_repair_receipt_uncertain')
        a.update(status=state,finished_at=clock());u.pop('active')
        if media:a['provider_media']=media
        if code:a['code']=code
        if state=='complete':d.pop('forward_plan_stage')
        # Failed/uncertain remains permanently fenced for explicit investigation;
        # never clears old global/epoch hold or permits another request.
        else:d['forward_plan_stage']['repair_hold']=code or 'cf_quality_repair_receipt_uncertain'
        return True,True
    res['q'].ledger.mutate(op)

def execute(res,*,clock=time.time,post=None):
    import base64
    from hosted_alt_candidate import upload
    q=res['q'];media=None;dispatched=False
    def simple_current(doc,row):
        if res.get('simple_view') is not None:
            from hosted_cf_simple_view_diagnostic import current
            return current(doc,res['epoch'],row,res['simple_specs'],res['w'],res['simple_view'],res['scene'],res['identity'],res['run'])
        if res.get('simple') is None:return True
        from hosted_cf_simple_pilot import current
        return current(doc,res['epoch'],row,res['simple_specs'],res['w'],res['simple'],res['scene'],res['identity'],res['run'])
    try:
        with q.ledger.lock:d=q.ledger.read()[0]
        u=d['cloudflare_image_usage'];row=d['art_jobs'][f"{res['ch']}:{res['v']}"]
        if not simple_current(d,row) or not base_scope(res['reader'],q,d,res['config'],res['epoch'],clock(),stage=res['stage']) or not cf.reservation_active(u,res) or not intake_allowed(d,res['ch'],res['v'],row,res['scene'],res['run']) or not inputs_equal(res['w'],res['epoch'],res['info'],res['timings']) or not archive_equal(res['reader'],res['epoch'],res['context_cache']):held()
        def dispatch(x):
            live=x['cloudflare_image_usage'];a=live['attempts'][res['identity']]
            if not simple_current(x,x['art_jobs'][f"{res['ch']}:{res['v']}"]) or x.get('forward_plan_stage')!=res['stage'] or not cf.reservation_active(live,res) or a.get('dispatched_at') is not None or not base_scope(res['reader'],q,x,res['config'],res['epoch'],clock(),stage=res['stage']) or not archive_equal(res['reader'],res['epoch'],res['context_cache']) or not inputs_equal(res['w'],res['epoch'],res['info'],res['timings']):return False,False
            a['dispatched_at']=clock();return True,True
        # Never resend a reserved attempt after an uncertain dispatch.
        if not q.ledger.mutate(dispatch):return {'state':'repair_held','qa_required':True,'published':False}
        dispatched=True
        png,media=cf.request(res['config'],res['data'],res['parts'],post=post)
        origin={'provider':'Cloudflare Workers AI','model':cf.MODEL,'generation_id':'client-'+res['run'],'reference_conditioned':True,'notes':'One exact QA correction; prompt revision '+res['prompt_revision']+'. Provider original SHA '+media['original_provider_image_sha256']+'; prompt SHA '+digest(res['data']['prompt'].encode())+'.'}
        if res.get('simple_view') is not None:
            origin['notes']+=' Exact neutral-view crop SHA(s): '+', '.join(p['id']+':'+p['sha256'] for p in res['parts'])+'.'
        result=upload(res['reader'],res['ch'],res['v'],res['scene'],{'context':res['info']['context'],'png_base64':base64.b64encode(png).decode(),'png_sha256':digest(png),'provenance':origin,'confirm':True},cloudflare_run=res['run'],context_cache=res['context_cache'])
        if result.get('qa_required') is not True or result.get('published') is not False:held('cf_quality_repair_storage_uncertain')
    except Exception as exc:
        # A stale/duplicate executor must not settle someone else's reservation.
        if not dispatched:return {'state':'repair_held','qa_required':True,'published':False}
        finish(res,'storage_uncertain' if media else 'failed',exc.code if isinstance(exc,cf.Held) else 'cf_quality_repair_response_uncertain',media,clock=clock)
        return {'state':'repair_held','qa_required':True,'published':False}
    finish(res,'complete',media=media,clock=clock)
    return result
