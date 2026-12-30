"""One genuinely new, independently authorized Lee reference (no old-scene retry).
Same account/day meter and conservative reserve. No automatic approval or retry.
"""
import base64,copy,html,io,json,os,re,tempfile,time,uuid
from pathlib import Path
from fastapi import HTTPException,Request
from fastapi.responses import HTMLResponse,Response
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError
from hosted_visual_worker import canonical,digest,cipher,uncipher
from hosted_forward_owner_plan import independent_gpu_evidence,independent_298_receipt
from hosted_reference_registration import CH,VERSION,CENTER,CHARACTER,OLD_IDS,CHECKS,API,PAGE,_inputs,_index,_scope,register
from services.private_archive import ArchiveError,_id
import hosted_cloudflare_image as cf

PATH=API+'/generate-new-reference'; VIEW=PAGE+'/generate-new-reference'
CAP=1000
REVISION_DAILY_CAP=2000
SOURCE_URL='https://www.webtoons.com/en/action/return-of-the-blossoming-blade/episode-24/viewer?episode_no=24&title_no=2849'
TRAITS='Youthful clean-shaven adult, fair skin, sharp dark brows, indigo eyes, neat slate-blue black swept-back parted hair with short nape; circular high topknot with pale silver-blue scalloped ornament with central lozenge, two long flat white silver-blue edged hair ribbons beside the neck, navy V collar and white ivory period robe. No red plum logo or ornate Jin crown.'
STYLE_REFS={'baek_cheon':'d14567ca80c6005bd9b3651849a60e626bd1cf556df6a14c93fc8fd6e0091530','jin_geum_ryong':'76c71fa28f46a9f6c2890d683dbfe976da5232bb832a74d87379b191b03428b9'}
DOMAIN='cloudflare-lee-reference-v1:'

def held(code):raise cf.Held(code)
def configuration(clock):
    if os.getenv('MOUNT_HUA_CF_REFERENCE_GENERATION_ENABLED')!='1':held('cf_reference_generation_disabled')
    a,t=cf.runtime_preflight_config();return cf.Config(a,t,CAP,cf.day(clock()))

def _verified_preflight(q,doc,cfg,now):
    usage=doc.get('cloudflare_image_usage',{});today=cf.day(now);p=usage.get('runtime_preflights',{}).get(today,{})
    return (cfg.valid(now) and usage.get('account')==digest(cfg.account.encode()) and p.get('state')=='complete' and p.get('account')==usage.get('account') and p.get('day')==today and p.get('model')==cf.MODEL and p.get('catalog_http_status')==200 and p.get('catalog_category')=='cf_credential_model_catalog_read_ok' and p.get('analytics_http_status')==200 and p.get('analytics_category')=='cf_analytics_exact_account_day' and p.get('recorded_count')==0 and p.get('recorded_neurons_decimal')=='0' and p.get('credential_fingerprint')==cf.credential_fingerprint(q,cfg) and type(p.get('finished_at')) in (int,float) and 0<=now-p['finished_at']<=7200)

def _old_history(usage,today):
    h=usage.get('hold',{});d=usage.get('credential_diagnostic',{});attempts=usage.get('attempts',{})
    # Historical denied work remains held. This grant is a distinct new target,
    # never a retry, and only after yesterday's terminal reservations.
    if not isinstance(h,dict) or h.get('code')!='cf_provider_denied' or type(h.get('at')) not in (int,float) or cf.day(h['at'])>=today or d.get('status')!='complete' or d.get('http_status')!=401 or d.get('category')!='cf_credential_unauthenticated_unverified' or not isinstance(attempts,dict) or any(not isinstance(a,dict) or a.get('status') not in ('complete','failed') or not isinstance(a.get('day'),str) or a['day']>=today for a in attempts.values()):return None
    return digest(canonical({'hold':h,'diagnostic':d,'attempts':attempts}))

def _identity(row,idx):
    return {'chapter':CH,'version':VERSION,'job':row.get('job'),'art_revision':row.get('art_revision'),'cue_hash':row.get('cue_hash'),'registry_sha256':digest(canonical(idx['refs'])),'index_sha256':digest(canonical(idx))}

def _admissible(reader,q,doc,cfg,idx,now):
    usage=doc.get('cloudflare_image_usage',{});today=cf.day(now);row=doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{})
    if not _verified_preflight(q,doc,cfg,now) or not _old_history(usage,today) or usage.get('reference_generation') or cf.provider_active(usage) or usage.get('days',{}).get(today,0)!=0 or usage.get('analytics_block',{}).get('day')==today or usage.get('batch',{}).get('status')=='running' or doc.get('forward_plan_stage') or not _scope(q,reader,doc) or not independent_298_receipt(row) or set(idx.get('refs',{}))!=OLD_IDS or f'{CH}:{VERSION}' in idx.get('plans',{}):return False
    return all(idx['refs'][name].get('approved') is True and idx['refs'][name].get('original') is True and idx['refs'][name].get('sha256')==value for name,value in STYLE_REFS.items())

def selected_reference(record):
    revision=record.get('quality_revision')
    return revision if isinstance(revision,dict) else record

def _public(record):
    selected=selected_reference(record)
    if selected is not record:return {**_public(selected),'initial_candidate_sha256':record.get('candidate_sha256'),'initial_candidate_retained':True,'quality_revision':True}
    return {k:record[k] for k in ('state','day','character','model','run','candidate_sha256','provider_media','reason','reserved_neurons','finished_at') if k in record}|{'published':False,'qa_required':True,'historical_hold_preserved':True,'scene_generation_authorized':False}

def status(reader,*,clock=time.time):
    q,inputs=_inputs(reader);doc=q.ledger.read()[0];u=doc.get('cloudflare_image_usage',{});r=u.get('reference_generation',{})
    if r:return _public(r)
    idx,_=_index(inputs);data=_identity(doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{}),idx)
    try:cfg=configuration(clock);eligible=_admissible(reader,q,doc,cfg,idx,clock())
    except (ArtError,ValueError,TypeError,KeyError,ArchiveError,OSError):eligible=False
    return {'state':'not_attempted','write_eligible':eligible,'day':cf.day(clock()),'registry_sha256':data['registry_sha256'],'index_sha256':data['index_sha256'],'art_revision':data['art_revision'],'character':CHARACTER,'model':cf.MODEL,'qa_required':True,'published':False,'scene_generation_authorized':False}

def _candidate_data(inputs,record):
    if record.get('state')!='candidate_ready' or not isinstance(record.get('run'),str) or not re.fullmatch('[0-9a-f]{32}',record['run']):held('cf_reference_candidate_unavailable')
    with tempfile.TemporaryDirectory(prefix='mh-cf-reference-read-') as td:
        p=Path(td)/'candidate.enc';inputs.backend.get(_id(record['object_id']),p)
        if p.stat().st_size>cf.MAX_PNG+32:held('cf_reference_candidate_unavailable')
        data=uncipher(inputs.key,DOMAIN+record['run'],p.read_bytes())
    if digest(data)!=record.get('candidate_sha256') or digest(data)!=record.get('provider_media',{}).get('converted_png_sha256'):held('cf_reference_candidate_unavailable')
    cf.normalize_provider_image(data)
    return data

def _prompt():
    return ('Create a single NEW original character reference of Lee Song-Baek (not either style reference character). 2D Korean martial-arts manhwa, expressive fine black ink, precise warm cel shading, editorial wuxia illustration; neutral uncluttered paper-toned background. One front three-quarter standing full-body character, face and hair sharply readable, sword sheathed only if unobtrusive, natural anatomy, no panels, labels, symbols or duplicate views. '+TRAITS+' Two supplied existing character illustrations are for PROJECT STYLE AND LINEWORK ONLY. Never copy their faces, hair, insignia, costume details or identity; create the distinct Lee described above. No photorealism, modern dress, red plum emblem, random accessories or invented text.')

def generate(reader,body,*,clock=time.time,post=None,meter_post=None):
    required={'confirm','free_confirmed','source_consent','exclusive_today','utc_day','registry_sha256','index_sha256','art_revision'}
    if not isinstance(body,dict) or set(body)!=required or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent','exclusive_today')) or body['utc_day']!=cf.day(clock()):held('cf_reference_confirmation_required')
    cfg=configuration(clock);q,inputs=_inputs(reader);doc=q.ledger.read()[0];idx,tag=_index(inputs);now=clock();today=cf.day(now);row=doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{});ident=_identity(row,idx)
    if not _admissible(reader,q,doc,cfg,idx,now) or any(body[k]!=ident[k] for k in ('registry_sha256','index_sha256','art_revision')):held('cf_reference_generation_held')
    refs={name:inputs._reference(name,idx['refs'][name]) for name in STYLE_REFS}
    spec={'characters':[{'id':name,'region':[0,0,1,1]} for name in STYLE_REFS]};parts=cf.reference_inputs(spec,refs);charge=cf.reserve_neurons(parts)
    if not 0<charge<=CAP:held('cf_reference_budget_held')
    # Independent current account/day meter; no inference if account readback is uncertain.
    snapshot=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post)
    if snapshot['count']!=0 or snapshot['neurons_micro']!=0 or snapshot['account']!=digest(cfg.account.encode()) or snapshot['day']!=today:held('cf_reference_budget_held')
    run=uuid.uuid4().hex;entry=digest(canonical({'kind':'new_lee_reference','identity':ident,'day':today,'model':cf.MODEL,'prompt':digest(_prompt().encode()),'refs':cf.reference_receipt(parts)}));history=_old_history(doc['cloudflare_image_usage'],today);fingerprint=cf.credential_fingerprint(q,cfg);gpu=independent_gpu_evidence(doc,q.clock())
    def reserve(d):
        u=d.get('cloudflare_image_usage',{});fresh,fresh_tag=_index(inputs)
        if fresh!=idx or fresh_tag!=tag or not _admissible(reader,q,d,cfg,idx,clock()) or _identity(d['art_jobs'][f'{CH}:{VERSION}'],idx)!=ident or _old_history(u,today)!=history or independent_gpu_evidence(d,q.clock())!=gpu or entry in u['attempts']:return False,False
        attempt={'identity':entry,'run':run,'kind':'new_character_reference','chapter':CH,'version':VERSION,'art_revision':ident['art_revision'],'scene':'reference-'+CHARACTER,'day':today,'model':cf.MODEL,'status':'reserved','neurons':charge,'at':clock(),'credential_fingerprint':fingerprint}
        u['attempts'][entry]=attempt;u.setdefault('days',{})[today]=charge;u['active']=run;u['reference_generation']={'state':'reserved','identity':entry,'run':run,'day':today,'character':CHARACTER,'model':cf.MODEL,'scope':ident,'prior_history_sha256':history,'prior_hold':copy.deepcopy(u['hold']),'credential_fingerprint':fingerprint,'gpu_evidence':gpu,'source_url':SOURCE_URL,'source_traits':TRAITS,'prompt_sha256':digest(_prompt().encode()),'references':cf.reference_receipt(parts),'reserved_neurons':charge,'at':clock()}
        return True,True
    if not q.ledger.mutate(reserve):held('cf_reference_generation_held')
    def current(d):
        u=d.get('cloudflare_image_usage',{});r=u.get('reference_generation',{});a=u.get('attempts',{}).get(entry,{})
        prior={**u,'attempts':{k:v for k,v in u.get('attempts',{}).items() if k!=entry}}
        return _old_history(prior,today)==history and r.get('state')=='reserved' and r.get('run')==run and r.get('identity')==entry and u.get('active')==run and a.get('status')=='reserved' and a.get('identity')==entry and u.get('hold')==r.get('prior_hold') and u.get('days',{}).get(today)==charge
    def finish(state,reason=None,media=None,oid=None):
        def op(d):
            if not current(d):return False,False
            u=d['cloudflare_image_usage'];r=u['reference_generation'];a=u['attempts'][entry];r.update(state=state,finished_at=clock());a.update(status='complete' if state=='candidate_ready' else 'failed' if state=='failed' else 'storage_uncertain',finished_at=clock())
            if reason:r['reason']=reason;a['code']=reason
            if media:r['provider_media']=media;r['candidate_sha256']=media['converted_png_sha256'];a['provider_media']=media
            if oid:r['object_id']=oid
            # Existing account hold stays byte-for-byte; uncertainty retains active fence.
            if state in ('candidate_ready','failed'):u.pop('active')
            return True,_public(r)
        result=q.ledger.mutate(op)
        if not result:held('cf_reference_receipt_unconfirmed')
        return result
    try:
        latest=q.ledger.read()[0];fresh,fresh_tag=_index(inputs);current_cfg=configuration(clock)
        if not current(latest) or cf.credential_fingerprint(q,current_cfg)!=fingerprint or not current_cfg.valid(clock()) or fresh!=idx or fresh_tag!=tag or _identity(latest['art_jobs'][f'{CH}:{VERSION}'],idx)!=ident or reader.archive.center()!=CENTER or latest.get('forward_plan_stage') or not _verified_preflight(q,latest,cfg,clock()):held('cf_reference_generation_held')
        png,media=cf.request(cfg,{'prompt':_prompt(),'width':str(cf.W),'height':str(cf.H),'seed':'298001'},parts,post=post)
    except cf.Held as exc:
        return finish('failed' if exc.code in ('cf_provider_invalid_token','cf_provider_unauthenticated_unverified','cf_provider_denied','cf_provider_rate_limited','cf_provider_unavailable','cf_reference_generation_held') else 'storage_uncertain',exc.code)
    try:
        oid=_id(inputs.backend.reserve())
        with tempfile.TemporaryDirectory(prefix='mh-cf-lee-reference-') as td:
            p=Path(td)/'candidate.enc';p.write_bytes(cipher(inputs.key,DOMAIN+run,png));inputs.backend.put(oid,p)
        record={'state':'candidate_ready','run':run,'object_id':oid,'candidate_sha256':digest(png),'provider_media':media}
        if _candidate_data(inputs,record)!=png:held('cf_reference_candidate_unavailable')
    except Exception:return finish('storage_uncertain','cf_reference_candidate_unverified',media)
    return finish('candidate_ready',media=media,oid=oid)

def _revision_prompt():
    return ('Create a NEW original Lee Song-Baek reference portrait in richly detailed refined Korean 2D martial-arts manhwa style. Single THREE-QUARTER UPPER-BODY BUST from chest upward; face large and sharply legible, two distinct indigo eyes with precise iris detail, clear brows, clean-shaven youthful features, sculpted ink hair planes, visible delicate scalloped silver-blue topknot ornament and both long white-blue ribbon ties, exact folded navy V collar and white ivory robe. Strong rich layered cel shading, finely detailed expressive ink, subtle painterly hair sheen, complex yet clear face planes. Neutral paper background. '+TRAITS+' Existing project reference images supply sophisticated detailed linework and shading ONLY; do not copy their faces or identities. One person only, no panel collage, no text, no crown, no plum emblem, no flat cartoon, no photo or CGI.')

def quality_revision(reader,body,*,clock=time.time,post=None,meter_post=None):
    required={'confirm','candidate_sha256','defects','review_note','free_confirmed','source_consent','exclusive_today','utc_day'}
    if not isinstance(body,dict) or set(body)!=required or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent','exclusive_today')) or body['utc_day']!=cf.day(clock()) or not isinstance(body['defects'],list) or len(body['defects'])!=2 or set(body['defects'])!={'face_readability','style_detail'} or not isinstance(body['review_note'],str) or not 20<=len(body['review_note'].strip())<=500:held('cf_reference_quality_revision_confirmation_required')
    cfg=configuration(clock);q,inputs=_inputs(reader);doc=q.ledger.read()[0];idx,tag=_index(inputs);now=clock();today=cf.day(now);u=doc.get('cloudflare_image_usage',{});initial=u.get('reference_generation',{});ref=initial.get('identity');attempt=u.get('attempts',{}).get(ref,{})
    def eligible(d):
        usage=d.get('cloudflare_image_usage',{});r=usage.get('reference_generation',{});a=usage.get('attempts',{}).get(ref,{})
        today_attempts={k:v for k,v in usage.get('attempts',{}).items() if v.get('day')==today};historical={**usage,'attempts':{k:v for k,v in usage.get('attempts',{}).items() if v.get('day')!=today}}
        return (_verified_preflight(q,d,cfg,clock()) and r==initial and initial.get('state')=='candidate_ready' and not r.get('quality_revision') and a==attempt and a.get('status')=='complete' and a.get('credential_fingerprint')==cf.credential_fingerprint(q,cfg) and r.get('candidate_sha256')==body['candidate_sha256'] and r.get('day')==today and _old_history(historical,today)==r.get('prior_history_sha256') and usage.get('hold')==r.get('prior_hold') and set(today_attempts)=={ref} and usage.get('days',{}).get(today)==a.get('neurons') and not cf.provider_active(usage) and not usage.get('scene_epoch_298') and not d.get('reference_registration') and not d.get('forward_plan_stage') and _scope(q,reader,d) and r.get('scope',{}).get('index_sha256')==digest(canonical(idx)))
    if not eligible(doc):held('cf_reference_quality_revision_held')
    _candidate_data(inputs,initial)
    refs={name:inputs._reference(name,idx['refs'][name]) for name in STYLE_REFS};parts=cf.reference_inputs({'characters':[{'id':name,'region':[0,0,1,1]} for name in STYLE_REFS]},refs);charge=cf.reserve_neurons(parts)
    if not 0<charge<=CAP or not 0<attempt.get('neurons',0)+charge<=REVISION_DAILY_CAP:held('cf_reference_budget_held')
    snapshot=cf.account_usage_snapshot(cfg,clock=clock,post=meter_post)
    if snapshot['count']!=1 or not 0<snapshot['neurons_micro']<=attempt['neurons']*1000000 or snapshot['day']!=today:held('cf_reference_quality_meter_unverified')
    run=uuid.uuid4().hex;identity=digest(canonical({'kind':'one_quality_revision','prior':ref,'candidate':body['candidate_sha256'],'prompt':digest(_revision_prompt().encode()),'day':today}));fp=cf.credential_fingerprint(q,cfg);base={'state':'reserved','run':run,'identity':identity,'day':today,'character':CHARACTER,'model':cf.MODEL,'scope':initial['scope'],'credential_fingerprint':fp,'reserved_neurons':charge,'initial_candidate_sha256':initial['candidate_sha256'],'review_rejection':{'defects':sorted(body['defects']),'note':body['review_note'].strip(),'at':clock()},'source_url':SOURCE_URL,'source_traits':TRAITS,'prompt_sha256':digest(_revision_prompt().encode()),'references':cf.reference_receipt(parts),'meter_before':snapshot,'at':clock()}
    def reserve(d):
        usage=d['cloudflare_image_usage'];fresh,ft=_index(inputs)
        if fresh!=idx or ft!=tag or not eligible(d) or identity in usage['attempts']:return False,False
        usage['reference_generation']['quality_revision']=copy.deepcopy(base);usage['attempts'][identity]={'identity':identity,'run':run,'kind':'new_character_reference_quality_revision','chapter':CH,'version':VERSION,'art_revision':initial['scope']['art_revision'],'scene':'reference-'+CHARACTER+'-quality-revision','day':today,'model':cf.MODEL,'status':'reserved','neurons':charge,'at':clock(),'credential_fingerprint':fp};usage['days'][today]+=charge;usage['active']=run;return True,True
    if not q.ledger.mutate(reserve):held('cf_reference_quality_revision_held')
    def exact(d):
        usage=d['cloudflare_image_usage'];original=usage.get('reference_generation',{});rev=original.get('quality_revision',{});old={k:v for k,v in original.items() if k!='quality_revision'};a=usage['attempts'].get(identity,{})
        return old==initial and rev==base and usage['attempts'].get(ref)==attempt and usage.get('hold')==initial['prior_hold'] and usage.get('active')==run and a.get('status')=='reserved' and a.get('run')==run and usage['days'][today]==attempt['neurons']+charge
    def finish(state,reason=None,media=None,oid=None):
        def op(d):
            if not exact(d):return False,False
            usage=d['cloudflare_image_usage'];r=usage['reference_generation']['quality_revision'];a=usage['attempts'][identity];r.update(state=state,finished_at=clock());a.update(status='complete' if state=='candidate_ready' else 'failed' if state=='failed' else 'storage_uncertain',finished_at=clock())
            if reason:r['reason']=reason;a['code']=reason
            if media:r['provider_media']=media;r['candidate_sha256']=media['converted_png_sha256'];a['provider_media']=media
            if oid:r['object_id']=oid
            if state!='storage_uncertain':usage.pop('active')
            return True,_public(usage['reference_generation'])
        r=q.ledger.mutate(op)
        if not r:held('cf_reference_quality_revision_unconfirmed')
        return r
    try:
        latest=q.ledger.read()[0];fresh,ft=_index(inputs)
        if not exact(latest) or fresh!=idx or ft!=tag or reader.archive.center()!=CENTER or not _verified_preflight(q,latest,cfg,clock()) or cf.credential_fingerprint(q,configuration(clock))!=fp:held('cf_reference_quality_revision_held')
        png,media=cf.request(cfg,{'prompt':_revision_prompt(),'width':str(cf.W),'height':str(cf.H),'seed':'298002'},parts,post=post)
    except cf.Held as exc:return finish('failed' if exc.code in ('cf_provider_invalid_token','cf_provider_unauthenticated_unverified','cf_provider_denied','cf_provider_rate_limited','cf_provider_unavailable','cf_reference_quality_revision_held') else 'storage_uncertain',exc.code)
    if digest(png)==initial['candidate_sha256']:return finish('failed','cf_reference_quality_duplicate',media)
    try:
        oid=_id(inputs.backend.reserve())
        with tempfile.TemporaryDirectory(prefix='mh-cf-lee-revision-') as td:
            p=Path(td)/'candidate.enc';p.write_bytes(cipher(inputs.key,DOMAIN+run,png));inputs.backend.put(oid,p)
        if _candidate_data(inputs,{'state':'candidate_ready','run':run,'object_id':oid,'candidate_sha256':digest(png),'provider_media':media})!=png:held('cf_reference_candidate_unavailable')
    except Exception:return finish('storage_uncertain','cf_reference_candidate_unverified',media)
    return finish('candidate_ready',media=media,oid=oid)

def candidate(reader):
    q,inputs=_inputs(reader);record=q.ledger.read()[0].get('cloudflare_image_usage',{}).get('reference_generation',{})
    return _candidate_data(inputs,selected_reference(record))

COMPOSITION_LAYOUT={'version':'two_original_views_v1','canvas':[1536,1024],'background':[246,243,235],'views':[{'role':'canonical_face_style','crop':[190,0,1130,768],'paste':[40,128]},{'role':'supplemental_ribbons_outfit','crop':[460,0,895,768],'paste':[1040,128]}],'resampling':False}

def composition_proof(doc):
    u=doc.get('cloudflare_image_usage',{});initial=u.get('reference_generation',{});rev=initial.get('quality_revision',{});attempts=u.get('attempts',{})
    if not initial or not rev or initial.get('state')!='candidate_ready' or rev.get('state')!='candidate_ready' or initial.get('scope')!=rev.get('scope') or initial.get('day')!=rev.get('day') or initial.get('credential_fingerprint')!=rev.get('credential_fingerprint') or initial.get('candidate_sha256')!=rev.get('initial_candidate_sha256') or set(rev.get('review_rejection',{}).get('defects',[]))!={'face_readability','style_detail'} or initial.get('candidate_sha256')==rev.get('candidate_sha256'):return None
    sources=[]
    for r,kind,view in ((rev,'new_character_reference_quality_revision',COMPOSITION_LAYOUT['views'][0]),(initial,'new_character_reference',COMPOSITION_LAYOUT['views'][1])):
        a=attempts.get(r.get('identity'),{});sha=r.get('candidate_sha256')
        if not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha) or a.get('status')!='complete' or a.get('kind')!=kind or any(a.get(k)!=r.get(k) for k in ('identity','run','day','credential_fingerprint')) or a.get('provider_media')!=r.get('provider_media') or r.get('provider_media',{}).get('converted_png_sha256')!=sha or r.get('model')!=cf.MODEL:return None
        sources.append({**view,'identity':r['identity'],'run':r['run'],'png_sha256':sha,'provider_media':copy.deepcopy(r['provider_media'])})
    return {'layout':copy.deepcopy(COMPOSITION_LAYOUT),'sources':sources,'original_rejection':copy.deepcopy(rev['review_rejection']),'day':initial['day'],'model':cf.MODEL}

def composed_sheet(reader):
    from PIL import Image
    q,inputs=_inputs(reader);doc=q.ledger.read()[0];proof=composition_proof(doc)
    if not proof:held('cf_reference_composition_unavailable')
    initial=doc['cloudflare_image_usage']['reference_generation'];rev=initial['quality_revision'];canvas=Image.new('RGB',tuple(COMPOSITION_LAYOUT['canvas']),tuple(COMPOSITION_LAYOUT['background']))
    for record,view in zip((rev,initial),COMPOSITION_LAYOUT['views']):
        data=_candidate_data(inputs,record)
        with Image.open(io.BytesIO(data)) as source:
            if source.size!=(1344,768) or source.mode!='RGB':held('cf_reference_composition_unavailable')
            canvas.paste(source.crop(tuple(view['crop'])),tuple(view['paste']))
    out=io.BytesIO();canvas.save(out,format='PNG');data=out.getvalue()
    if len(data)>cf.MAX_PNG:held('cf_reference_composition_unavailable')
    return data,{**proof,'png_sha256':digest(data)}

def approve_composition(reader,body):
    required={'confirm','candidate_sha256','checks','review_note'}
    if not isinstance(body,dict) or set(body)!=required or body['confirm'] is not True or not isinstance(body['checks'],list) or set(body['checks'])!=CHECKS:held('cf_reference_quality_review_required')
    q,inputs=_inputs(reader);data,composition=composed_sheet(reader);doc=q.ledger.read()[0];record=selected_reference(doc['cloudflare_image_usage']['reference_generation']);idx,_=_index(inputs)
    if body['candidate_sha256']!=digest(data) or record['scope']['index_sha256']!=digest(canonical(idx)):held('cf_reference_candidate_unavailable')
    scope=record['scope']; payload={'confirm':True,'character':CHARACTER,'registry_sha256':scope['registry_sha256'],'index_sha256':scope['index_sha256'],'art_revision':scope['art_revision'],'png_sha256':digest(data),'png_base64':base64.b64encode(data).decode(),'provenance':{'source_kind':'official_webtoon_visual_traits','source_url':SOURCE_URL,'source_traits':TRAITS,'provider':'Cloudflare Workers AI (two original views assembled without resampling)','model':cf.MODEL,'generation_id':'client-'+composition['sources'][0]['run']+'+'+composition['sources'][1]['run'],'original_generated':True,'not_copied_panel':True},'checks':body['checks'],'review_note':body['review_note']}
    return register(reader,payload,composition=composition)

def approve(reader,body):
    required={'confirm','candidate_sha256','checks','review_note'}
    if not isinstance(body,dict) or set(body)!=required or body['confirm'] is not True or not isinstance(body['checks'],list) or set(body['checks'])!=CHECKS:held('cf_reference_quality_review_required')
    q,inputs=_inputs(reader);record=selected_reference(q.ledger.read()[0].get('cloudflare_image_usage',{}).get('reference_generation',{}));data=_candidate_data(inputs,record);idx,_=_index(inputs)
    if body['candidate_sha256']!=digest(data) or record.get('scope',{}).get('index_sha256')!=digest(canonical(idx)):held('cf_reference_candidate_unavailable')
    scope=record['scope'];payload={'confirm':True,'character':CHARACTER,'registry_sha256':scope['registry_sha256'],'index_sha256':scope['index_sha256'],'art_revision':scope['art_revision'],'png_sha256':digest(data),'png_base64':base64.b64encode(data).decode(),'provenance':{'source_kind':'official_webtoon_visual_traits','source_url':SOURCE_URL,'source_traits':TRAITS,'provider':'Cloudflare Workers AI','model':cf.MODEL,'generation_id':'client-'+record['run'],'original_generated':True,'not_copied_panel':True},'checks':body['checks'],'review_note':body['review_note']}
    return register(reader,payload)

def install(app,reader):
    @app.get(PATH)
    def current_status():
        try:return status(reader)
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_reference_status_unverified') from None
    @app.get(PATH+'/candidate')
    def exact_candidate():
        try:return Response(candidate(reader),media_type='image/png')
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_reference_candidate_unavailable') from None
    @app.get(PATH+'/composed-sheet')
    def exact_composed_sheet():
        try:
            data,proof=composed_sheet(reader);return Response(data,media_type='image/png',headers={'X-Content-SHA256':proof['png_sha256']})
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_reference_composition_unavailable') from None
    @app.get(PATH+'/initial-candidate')
    def initial_candidate():
        try:
            q,inputs=_inputs(reader);record=q.ledger.read()[0].get('cloudflare_image_usage',{}).get('reference_generation',{});return Response(_candidate_data(inputs,record),media_type='image/png')
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError):raise HTTPException(409,'cf_reference_candidate_unavailable') from None
    @app.post(PATH)
    @app.post(PATH+'/approve-composed-sheet')
    @app.post(PATH+'/approve')
    @app.post(PATH+'/quality-revision')
    async def submit(request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:return await run_in_threadpool(approve_composition if request.url.path.endswith('/approve-composed-sheet') else approve if request.url.path.endswith('/approve') else quality_revision if request.url.path.endswith('/quality-revision') else generate,reader,body)
        except cf.Held as e:raise HTTPException(409,e.code) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,OSError,RuntimeError):raise HTTPException(409,'cf_reference_action_unconfirmed') from None
    @app.get(VIEW)
    def page(request:Request):
        csrf=html.escape(request.state.session['csrf'],quote=True)
        checks=''.join(f'<label><input type="checkbox" name="qa" value="{x}"> Reviewed exact {x}</label>' for x in sorted(CHECKS))
        return HTMLResponse(f'''<!doctype html><html><meta charset="utf-8"><title>New Lee reference generation</title><link rel="stylesheet" href="/alternate-review.css"><main><h1>New Lee Song-Baek reference only</h1><p>One distinct free-only Cloudflare reference; no old scene retry. Historical hold stays. Source: verified official named portrait traits; existing originals guide project linework only.</p><form id="new" data-csrf="{csrf}" data-api="{PATH}"><label><input id="free" type="checkbox"> Confirm current Workers Free, no paid usage.</label><label><input id="source" type="checkbox"> Authorize original interpretation from named visual traits and approved style references.</label><label><input id="exclusive" type="checkbox"> Confirm no other current-day Cloudflare inference work.</label><button id="go" disabled>Generate one new reference candidate</button></form><pre id="status" role="status">Reading status…</pre><img id="candidate" hidden alt="Actual encrypted candidate readback" width="850"><form id="revision" hidden><p>Use only if actual initial candidate fails face readability and detailed style.</p><label><input id="reject" type="checkbox"> Actual initial image rejected for face readability and flat style</label><label>Actual observed defects<textarea id="defects" required minlength="20" maxlength="500"></textarea></label><button id="retry">Record rejection and generate ONE quality correction</button></form><button id="compose" hidden>Preview both original views as one reference sheet</button><form id="review" hidden>{checks}<label>Actual visual review notes <textarea id="note" required minlength="12" maxlength="800"></textarea></label><label><input type="checkbox" id="grounded"> I inspected the actual candidate, original style references and official named visual traits.</label><button id="approve">Approve this exact original reference only</button></form></main><script src="{VIEW}/script.js" defer></script></html>''')
    @app.get(VIEW+'/script.js')
    def js():return Response(JS,media_type='application/javascript')

JS="""(()=>{'use strict';const f=document.getElementById('new'),api=f.dataset.api,csrf=f.dataset.csrf,s=document.getElementById('status'),go=document.getElementById('go'),free=document.getElementById('free'),source=document.getElementById('source'),exclusive=document.getElementById('exclusive'),im=document.getElementById('candidate'),review=document.getElementById('review'),revision=document.getElementById('revision');let state=null,busy=false,composed=null;const compose=document.getElementById('compose');compose.addEventListener('click',async()=>{try{const r=await fetch(api+'/composed-sheet',{credentials:'same-origin',cache:'no-store'}),blob=await r.blob();if(!r.ok||blob.type!=='image/png')throw Error();composed=r.headers.get('X-Content-SHA256');if(!/^[0-9a-f]{64}$/.test(composed))throw Error();im.src=await new Promise((ok,no)=>{const file=new FileReader();file.onload=()=>ok(file.result);file.onerror=no;file.readAsDataURL(blob)});for(const x of review.querySelectorAll('input'))x.checked=false;document.getElementById('note').value='';s.textContent='Exact two-view sheet preview. Fresh six-check review required. SHA '+composed;document.getElementById('approve').textContent='Approve this exact composed sheet only';}catch{s.textContent='Composition preview held';}});function controls(){go.disabled=busy||!state||!state.write_eligible||!free.checked||!source.checked||!exclusive.checked}function show(d){state=d;s.textContent=JSON.stringify(d,null,2);controls();if(d.state==='registered_verified'){review.hidden=true;im.hidden=true}if(d.state==='candidate_ready'){im.src=api+'/candidate';im.hidden=false;review.hidden=false;revision.hidden=!!d.quality_revision;compose.hidden=!d.quality_revision;composed=null;document.getElementById('approve').disabled=false}}async function read(){try{const r=await fetch(api,{credentials:'same-origin',cache:'no-store'});if(!r.ok)throw Error();show(await r.json())}catch{s.textContent='Readback unverified. No generation submitted.'}}async function send(url,body){busy=true;controls();try{const r=await fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)});const d=await r.json();if(!r.ok){s.textContent=JSON.stringify(d);return}show(d)}catch{s.textContent='Action unconfirmed. Reopen read-only status; do not repeat.'}}for(const x of [free,source,exclusive])x.addEventListener('change',controls);f.addEventListener('submit',e=>{e.preventDefault();if(go.disabled)return;send(api,{confirm:true,free_confirmed:true,source_consent:true,exclusive_today:true,utc_day:state.day,registry_sha256:state.registry_sha256,index_sha256:state.index_sha256,art_revision:state.art_revision})});revision.addEventListener('submit',e=>{e.preventDefault();if(!state||state.state!=='candidate_ready'||state.quality_revision||!document.getElementById('reject').checked||!free.checked||!source.checked||!exclusive.checked||!im.complete||!im.naturalWidth||document.getElementById('defects').value.trim().length<20)return;document.getElementById('retry').disabled=true;document.getElementById('approve').disabled=true;send(api+'/quality-revision',{confirm:true,candidate_sha256:state.candidate_sha256,defects:['face_readability','style_detail'],review_note:document.getElementById('defects').value.trim(),free_confirmed:true,source_consent:true,exclusive_today:true,utc_day:state.day})});review.addEventListener('submit',e=>{e.preventDefault();const checks=[...review.querySelectorAll('[name=qa]:checked')].map(x=>x.value);if(!state||state.state!=='candidate_ready'||checks.length!==6||!document.getElementById('grounded').checked||!im.complete||!im.naturalWidth||document.getElementById('note').value.trim().length<12)return;document.getElementById('approve').disabled=true;send(api+(composed?'/approve-composed-sheet':'/approve'),{confirm:true,candidate_sha256:composed||state.candidate_sha256,checks,review_note:document.getElementById('note').value.trim()})});read()})();"""
