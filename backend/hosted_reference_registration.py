"""One add-only, owner-reviewed Lee Song-Baek reference. No provider, plan or media writes."""
import base64,copy,html,io,json,re,tempfile,uuid
from pathlib import Path
from urllib.parse import urlparse,parse_qsl
from fastapi import HTTPException,Request
from fastapi.responses import HTMLResponse,Response
from starlette.concurrency import run_in_threadpool
from PIL import Image
from hosted_catalog import decode,encode,MetadataPreconditionConflict
from hosted_story_art import ArtError
from hosted_visual_worker import canonical,digest,cipher,MAX_REF
from hosted_forward_owner_plan import FORWARD,PRIOR_VERSION,approved_chapter,conditions,quiescent_provider,real_quota_hold,independent_gpu_evidence
from hosted_gpu_hold import gpu_hold
from services.private_archive import ArchiveError,_id

CH=298; VERSION=FORWARD[CH][0]; CENTER=295; CHARACTER='lee_song_baek'; KIND='reference_registration_v1'
OLD_IDS=frozenset(('baek_cheon','chung_myung','jin_geum_ryong','jo_gul','yoon_jong','yu_yiseol'))
CHECKS=frozenset(('identity','face','hair','outfit','style','source_grounding'))
API=f'/api/art/{CH}/{VERSION}/reference-registration'; PAGE=f'/reference-review/{CH}/{VERSION}'
HEX=lambda x,n:isinstance(x,str) and bool(re.fullmatch('[0-9a-f]{%d}'%n,x))
class RegistrationError(ArtError):pass

def fail(msg):raise RegistrationError(msg)

def registry_stage(doc):
    stage=doc.get('forward_plan_stage',{})
    return isinstance(stage,dict) and stage.get('kind')==KIND

def bounded_text(x,lo,hi):return isinstance(x,str) and lo<=len(x.strip())<=hi and not any(ord(c)<32 for c in x)

def image_payload(body):
    required={'confirm','character','registry_sha256','index_sha256','art_revision','png_sha256','png_base64','provenance','checks','review_note'}
    if not isinstance(body,dict) or set(body)!=required or body['confirm'] is not True or body['character']!=CHARACTER or not all(HEX(body[k],n) for k,n in (('registry_sha256',64),('index_sha256',64),('art_revision',32),('png_sha256',64))):fail('invalid_identity')
    checks=body['checks']; p=body['provenance']
    if not isinstance(checks,list) or not all(isinstance(x,str) for x in checks) or len(checks)!=len(CHECKS) or set(checks)!=CHECKS or not bounded_text(body['review_note'],12,800):fail('review_required')
    if not isinstance(p,dict) or set(p)!={'source_kind','source_url','source_traits','provider','model','generation_id','original_generated','not_copied_panel'} or p['source_kind'] not in ('official_webtoon_visual_traits','authorized_novel_description') or p['original_generated'] is not True or p['not_copied_panel'] is not True:fail('original_provenance_required')
    if not all(bounded_text(p[k],lo,hi) for k,lo,hi in [('source_url',12,500),('source_traits',12,1000),('provider',2,100),('model',2,120),('generation_id',2,120)]):fail('invalid_provenance')
    u=urlparse(p['source_url']);
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.fragment:fail('invalid_source_url')
    if p['source_kind']=='official_webtoon_visual_traits':
        if u.hostname not in ('www.webtoons.com','webtoons.com') or any(k not in ('title_no','episode_no') or not v.isdecimal() for k,v in parse_qsl(u.query,keep_blank_values=True)):fail('invalid_source_url')
    elif u.query:fail('invalid_source_url')
    encoded=body['png_base64']
    if not isinstance(encoded,str) or not 1<=len(encoded)<=((MAX_REF+2)//3)*4:fail('invalid_png')
    try:
        data=base64.b64decode(encoded,validate=True)
        if not 1<=len(data)<=MAX_REF or digest(data)!=body['png_sha256']:fail('invalid_png')
        with Image.open(io.BytesIO(data)) as im:
            if im.format!='PNG' or im.mode not in ('RGB','RGBA') or not (128<=im.width<=4096 and 128<=im.height<=4096) or getattr(im,'n_frames',1)!=1:fail('invalid_png')
            im.load()
            if im.mode=='RGBA' and im.getextrema()[3]!=(255,255):fail('invalid_png')
    except (ValueError,OSError,Image.DecompressionBombError):fail('invalid_png')
    return data,{k:v.strip() if isinstance(v,str) else v for k,v in p.items()}

def _inputs(reader):
    q=reader.broker.art_queue; w=reader.broker.visual_worker
    if not q or not w or w.inputs.queue is not q:fail('unavailable')
    return q,w.inputs

def _quiescent(q,doc):
    if independent_gpu_evidence(doc,q.clock()) is None or not quiescent_provider(doc) or not approved_chapter(q,doc,296,PRIOR_VERSION) or not approved_chapter(q,doc,297,FORWARD[297][0]):return False
    for row in doc.get('art_jobs',{}).values():
        if row.get('state')=='complete' and row.get('phase')=='approved_in_drive':continue
        if row.get('state') in ('running','review_required') or row.get('phase')=='planning_visual_evidence' or any(row.get(k) for k in ('claim','candidate_upload','candidate_batches','candidate_plan_hash','repair_pending','qa_publish_claim','qa_scene_receipts','alternate_intake','planner_retry_authorized','planner_revision_authorized','planner_503_continuation_authorized','planner_evidence_revision_authorized')) or row.get('owner_plan_import',{}).get('state') in ('reserved','complete','storage_uncertain') or row.get('owner_plan_supersession',{}).get('status') in ('held','reserved','storage_uncertain') or row.get('groq_visual',{}).get('status') in ('authorized','running','storage_uncertain'):return False
    return not any(row.get('state')=='running' for row in doc.get('jobs',{}).values())

def _scope(q,reader,doc,fence=None):
    if reader.archive.center()!=CENTER or not _quiescent(q,doc):return False
    row=doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{})
    if not HEX(row.get('art_revision'),32):return False
    checks=conditions(q,CH,VERSION,CENTER,doc)
    if fence is not None:
        checks['metadata_stage_fence_available']=doc.get('forward_plan_stage')==fence and gpu_hold(doc)==fence.get('prior_gpu_hold') and independent_gpu_evidence(doc,q.clock())==fence.get('prior_gpu_evidence')
    return all(checks.values())

def _index(inputs):
    blob,tag=inputs.metadata.read(_id(inputs.index)); index=decode('visual-inputs-v1',blob,inputs.key)
    if not isinstance(index,dict) or index.get('schema')!=1 or not isinstance(index.get('refs'),dict) or not isinstance(index.get('plans'),dict):fail('registry_invalid')
    return index,tag

def context(reader):
    q,inputs=_inputs(reader);doc=q.ledger.read()[0];idx,_=_index(inputs); refs=idx['refs']; row=doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{})
    existing=refs.get(CHARACTER); saved=doc.get('reference_registration',{})
    if existing:
        if not isinstance(existing,dict) or existing.get('approved') is not True or existing.get('original') is not True or set(refs)!=OLD_IDS|{CHARACTER}:fail('registry_unexpected')
        data=inputs._reference(CHARACTER,existing)
        verified=digest(data)==existing['sha256'] and saved.get('state')=='complete' and saved.get('png_sha256')==existing['sha256'] and saved.get('record_sha256')==digest(canonical(existing)) and saved.get('registry_sha256')==digest(canonical({k:refs[k] for k in OLD_IDS}))
        return {'state':'registered_verified' if verified else 'registration_unconfirmed','character':CHARACTER,'png_sha256':existing['sha256'],'registry_sha256':digest(canonical(refs)),'approved_ids':sorted(refs),'write_eligible':False,'publication':False,'provider_called':False}
    if set(refs)!=OLD_IDS or any(not isinstance(r,dict) or r.get('approved') is not True or r.get('original') is not True for r in refs.values()):fail('registry_unexpected')
    return {'state':'available' if not saved else 'registration_unconfirmed','character':CHARACTER,'art_revision':row.get('art_revision'),'registry_sha256':digest(canonical(refs)),'index_sha256':digest(canonical(idx)),'approved_ids':sorted(refs),'write_eligible':not saved and f'{CH}:{VERSION}' not in idx['plans'] and _scope(q,reader,doc),'publication':False,'provider_called':False}

def register(reader,body,*,composition=None):
    data,provenance=image_payload(body); q,inputs=_inputs(reader);idx,tag=_index(inputs);refs=idx['refs'];doc=q.ledger.read()[0];row=doc.get('art_jobs',{}).get(f'{CH}:{VERSION}',{})
    if set(refs)!=OLD_IDS or f'{CH}:{VERSION}' in idx['plans'] or doc.get('reference_registration') or not _scope(q,reader,doc) or body['art_revision']!=row.get('art_revision') or body['registry_sha256']!=digest(canonical(refs)) or body['index_sha256']!=digest(canonical(idx)):fail('registration_stale_or_held')
    def exact_composition(d):
        if composition is None:return True
        from hosted_cf_reference_generation import composition_proof
        return composition=={**(composition_proof(d) or {}),'png_sha256':body['png_sha256']}
    if not exact_composition(doc):fail('registration_stale_or_held')
    originals=inputs._preflight_references(idx)
    if set(originals)!=OLD_IDS or any(digest(b)!=refs[k].get('sha256') for k,b in originals.items()) or body['png_sha256'] in {digest(b) for b in originals.values()}:fail('registry_invalid_or_duplicate_png')
    # Reuse the durable stage fence which existing alternate, Cloudflare and forward intake already honor.
    revision=uuid.uuid4().hex; fence={'kind':KIND,'chapter':CH,'version':VERSION,'job':row['job'],'revision':revision,'png_sha256':body['png_sha256'],'index_sha256':body['index_sha256'],'prior_gpu_hold':copy.deepcopy(gpu_hold(doc)),'prior_gpu_evidence':independent_gpu_evidence(doc,q.clock())}
    receipt={'state':'reserved','character':CHARACTER,'revision':revision,'png_sha256':body['png_sha256'],'index_sha256':body['index_sha256'],'registry_sha256':body['registry_sha256']}
    if composition is not None:receipt['composition']=copy.deepcopy(composition)
    def reserve(d):
        if not exact_composition(d) or d.get('reference_registration') or gpu_hold(d)!=fence['prior_gpu_hold'] or independent_gpu_evidence(d,q.clock())!=fence['prior_gpu_evidence'] or not _scope(q,reader,d):return False,False
        r=d['art_jobs'][f'{CH}:{VERSION}'];
        if r.get('job')!=row['job'] or r.get('art_revision')!=body['art_revision']:return False,False
        d['forward_plan_stage']=copy.deepcopy(fence);d['reference_registration']=copy.deepcopy(receipt);return True,True
    if not q.ledger.mutate(reserve):fail('registration_stale_or_held')
    # Fail closed; if a network outcome is uncertain, retain exact fence and receipt, never replay.
    try:
        oid=_id(inputs.backend.reserve())
        def bind(d):
            if d.get('forward_plan_stage')!=fence or d.get('reference_registration')!=receipt:return False,False
            d['reference_registration']['object_id']=oid;return True,True
        if not q.ledger.mutate(bind):fail('registration_unconfirmed')
        with tempfile.TemporaryDirectory(prefix='mh-original-ref-') as tmp:
            p=Path(tmp)/'ref.enc';p.write_bytes(cipher(inputs.key,f'visual-reference-v1:{CHARACTER}:{revision}',data));inputs.backend.put(oid,p)
        review={'checks':sorted(CHECKS),'note':body['review_note'].strip(),'png_sha256':body['png_sha256'],'original':True,'provenance':provenance,'reviewed_at':q.clock()}
        if composition is not None:review['composition']=copy.deepcopy(composition)
        record={'id':oid,'revision':revision,'sha256':body['png_sha256'],'approved':True,'original':True,'review':review,'review_sha256':digest(canonical(review))}
        # Existing reader decrypts and verifies the actual object, not merely write success.
        if inputs._reference(CHARACTER,record)!=data:fail('registration_unconfirmed')
        fresh,fresh_tag=_index(inputs); durable=q.ledger.read()[0]
        if fresh!=idx or fresh_tag!=tag or not _scope(q,reader,durable,fence) or durable.get('reference_registration')!={**receipt,'object_id':oid}:fail('registration_unconfirmed')
        next_idx=copy.deepcopy(idx);next_idx['refs'][CHARACTER]=record
        inputs.metadata.replace(inputs.index,encode('visual-inputs-v1',next_idx,inputs.key),tag)
        actual=inputs.read('visual-inputs-v1',inputs.index)
        if actual!=next_idx or inputs._reference(CHARACTER,actual['refs'][CHARACTER])!=data:fail('registration_unconfirmed')
        def complete(d):
            if not exact_composition(d) or d.get('forward_plan_stage')!=fence or d.get('reference_registration')!={**receipt,'object_id':oid} or not _scope(q,reader,d,fence):return False,False
            d['reference_registration'].update(state='complete',record_sha256=digest(canonical(record)),new_registry_sha256=digest(canonical(actual['refs'])));d.pop('forward_plan_stage');return True,True
        if not q.ledger.mutate(complete):fail('registration_unconfirmed')
    except Exception:fail('registration_unconfirmed')
    return context(reader)

def install(app,reader):
    from hosted_cf_reference_generation import install as install_generation
    install_generation(app,reader)
    @app.get(API)
    def reference_context():
        try:return context(reader)
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'reference_context_unavailable') from None
    @app.get(PAGE)
    def reference_page(request:Request):
        try:d=context(reader)
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'reference_context_unavailable') from None
        if not d['write_eligible']:return HTMLResponse('<!doctype html><title>Private reference review</title><h1>Reference registration status</h1><pre>'+html.escape(json.dumps(d,indent=2))+'</pre>')
        esc=lambda x:html.escape(str(x),quote=True)
        return HTMLResponse(f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>Private Lee Song-Baek original reference</title><link rel="stylesheet" href="/login.css"><main><h1>Register one reviewed original Lee Song-Baek reference</h1><p>Only this new canonical ID; existing six references and earlier published media are immutable. No generation or plan import.</p><form id="reg" data-csrf="{esc(request.state.session['csrf'])}" data-api="{API}" data-reg="{d['registry_sha256']}" data-index="{d['index_sha256']}" data-art="{d['art_revision']}"><label>Original PNG <input type="file" id="png" accept="image/png" required></label><img id="preview" hidden alt="Original reference preview" width="500"><label>Official source kind <select id="kind"><option value="official_webtoon_visual_traits">Official WEBTOON visual traits</option><option value="authorized_novel_description">Authorized novel description</option></select></label><label>Source HTTPS URL <input id="url" type="url" required></label><label>Exact source traits <textarea id="traits" required maxlength="1000"></textarea></label><label>Provider <input id="provider" required maxlength="100"></label><label>Actual model <input id="model" required maxlength="120"></label><label>Actual generation ID <input id="gen" required maxlength="120"></label><label>Review note <textarea id="note" required maxlength="800"></textarea></label>{''.join(f'<label><input type="checkbox" name="check" value="{x}" required> Reviewed exact {x}</label>' for x in sorted(CHECKS))}<label><input id="confirm" type="checkbox" required> I reviewed the actual original generated image, authorized source traits and exact identity; this is not a copied panel.</label><button type="submit">Register exact original once</button></form><p id="status" role="status">No submission.</p><p><a href="{API}">Authoritative read-only status</a></p></main><script src="{PAGE}/script.js" defer></script></html>''')
    @app.get(PAGE+'/script.js')
    def reference_script():return Response(JS,media_type='application/javascript')
    @app.post(API)
    async def reference_post(request:Request):
        if request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json':raise HTTPException(415,'JSON required')
        buf=bytearray()
        async for chunk in request.stream():
            if len(buf)+len(chunk)>((MAX_REF+2)//3)*4+8192:raise HTTPException(413,'Request too large')
            buf.extend(chunk)
        def unique(pairs):
            d={}
            for k,v in pairs:
                if k in d:raise ValueError()
                d[k]=v
            return d
        def invalid(_):raise ValueError()
        try:body=json.loads(buf,object_pairs_hook=unique,parse_constant=invalid)
        except (ValueError,RecursionError):raise HTTPException(400,'Invalid JSON') from None
        try:return await run_in_threadpool(register,reader,body)
        except RegistrationError as exc:raise HTTPException(409,str(exc)) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'registration_unconfirmed') from None

JS="""(()=>{'use strict';const $=x=>document.getElementById(x),f=$('reg');let busy=false;const file=$('png'),img=$('preview');file.onchange=()=>{img.hidden=true;const b=file.files[0];if(!b||b.type!=='image/png'||b.size>8388608)return;const r=new FileReader();r.onload=()=>{img.src=r.result;img.hidden=false};r.readAsDataURL(b)};f.onsubmit=async e=>{e.preventDefault();if(busy||!f.reportValidity()||!$('confirm').checked)return;const b=file.files[0];if(!b||b.type!=='image/png'||b.size>8388608)return;busy=true;f.querySelector('button').disabled=true;$('status').textContent='Verifying original and private registry…';try{const bytes=await b.arrayBuffer(),h=[...new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))].map(v=>v.toString(16).padStart(2,'0')).join('');const data=await new Promise((ok,no)=>{const r=new FileReader();r.onload=()=>ok(r.result.split(',')[1]);r.onerror=no;r.readAsDataURL(b)});const body={confirm:true,character:'lee_song_baek',registry_sha256:f.dataset.reg,index_sha256:f.dataset.index,art_revision:f.dataset.art,png_sha256:h,png_base64:data,checks:[...f.querySelectorAll('[name=check]:checked')].map(x=>x.value),review_note:$('note').value,provenance:{source_kind:$('kind').value,source_url:$('url').value,source_traits:$('traits').value,provider:$('provider').value,model:$('model').value,generation_id:$('gen').value,original_generated:true,not_copied_panel:true}};const r=await fetch(f.dataset.api,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify(body)}),d=await r.json();if(!r.ok||d.state!=='registered_verified'||d.png_sha256!==h||d.provider_called!==false||d.publication!==false)throw Error();$('status').textContent='Exact original reference registered and encrypted readback verified. No art or provider work started.';f.replaceChildren()}catch{$('status').textContent='Held or outcome unconfirmed. Read authoritative status before any action; do not repeat.'}}})();"""
