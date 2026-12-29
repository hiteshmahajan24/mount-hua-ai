"""Owner-supplied generated art, private exact per-scene intake. No provider calls."""
import base64,io,json,re,tempfile,time,zipfile
from pathlib import Path
from fastapi import HTTPException,Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError,MAX_CUE_BYTES,parse_final_cues
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest,verify_bundle,scene_request
from hosted_gpu_hold import gpu_hold
from hosted_art_queue import owner_review_hold
from services.private_archive import ArchiveError,ArchiveMissing

MODE='owner_alternate_generation_v1'
MAX_PNG=12*1024*1024
def plan_hash(ih):return digest(canonical({'inputs':ih,'source':MODE}))
def context(reader,ch,v,scene):
    if type(ch) is not int or not re.fullmatch('[0-9a-f]{32}',v) or not re.fullmatch('scene-[0-9]{3}',scene):raise ArtError('Invalid intake target')
    q=reader.broker.art_queue;w=reader.broker.visual_worker;center=reader.archive.center()
    if type(center) is not int or not center<=ch<=center+7 or not q or not w:raise ArtError('Outside current reading scope')
    current=reader.store.catalog()['chapters'].get(str(ch),{})
    doc=q.ledger.read()[0];row=doc.get('art_jobs',{}).get(f'{ch}:{v}')
    if not row or not q.eligible(row) or current.get('version')!=v or current.get('archive',{}).get('state')!='verified' or q.already_approved(ch,v):raise ArtError('Current verified audio/art revision unavailable')
    # No new fallback while actual Colab is available, but already accepted alternate mode can finish.
    alt=row.get('alternate_intake',{})
    if not alt and not gpu_hold(doc):raise ArtError('No confirmed GPU hold')
    if not alt and row.get('state')=='failed' and (row.get('phase')!='candidate_retry_required' or row.get('claim')):raise ArtError('Unresolved failed worker identity')
    if not alt and (row.get('state') not in ('queued','failed') or row.get('done')!=0 or row.get('candidate_batches') or row.get('candidate_upload') or row.get('candidate_plan_hash') or owner_review_hold(row)):raise ArtError('Existing candidates or unresolved plan hold')
    if alt and (row.get('state') not in ('queued','review_required') or row.get('qa_publish_claim')):raise ArtError('Alternate candidate state unavailable')
    inputs=w.inputs;index=inputs.read('visual-inputs-v1',inputs.index);oid=index.get('plans',{}).get(f'{ch}:{v}')
    if index.get('schema')!=1 or not oid:raise ArtError('Approved plan missing')
    plan=inputs.read('visual-plan-v1',oid)
    if any(plan.get(k)!=val for k,val in {'approved':True,'chapter':ch,'version':v,'cue_hash':row['cue_hash'],'art_revision':row['art_revision']}.items()):raise ArtError('Plan revision changed')
    if ch==296 and row.get('owner_plan_import',{}).get('scene_review_policy')!='all_grounded_scene_changes_v1':raise ArtError('296 revised grounded coverage not confirmed')
    if row.get('owner_plan_import',{}).get('state')=='complete' and digest(canonical(plan))!=row['owner_plan_import'].get('plan_sha256'):raise ArtError('Owner plan receipt mismatch')
    reader.prepare(ch,current)
    with reader.archive.lease(ch,v) as folder:
        with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
    if digest(blob)!=row['cue_hash']:raise ArtError('Cue revision changed')
    cues=parse_final_cues(blob);raw=json.loads(blob);specs=semantic_scenes([c['id'] for c in cues],plan['beats'])
    timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
    if row.get('semantic_bound') and row['scenes']!=timings:raise ArtError('Bound scene revision changed')
    refs={}
    for spec in specs:
        for char in spec['characters']:
            name=char['id']
            if name not in refs:refs[name]=inputs._reference(name,index['refs'].get(name,{}))
    ih=digest(canonical({'plan':plan,'references':{k:digest(b) for k,b in refs.items()}}));ph=plan_hash(ih)
    if alt and (alt.get('plan_hash')!=ph or row.get('candidate_plan_hash')!=ph):raise ArtError('Alternate candidate plan changed')
    pos=next((i for i,s in enumerate(specs) if s['id']==scene),None)
    if pos is None:raise ArtError('Unknown exact scene')
    spec=specs[pos];selected={c['id']:refs[c['id']] for c in spec['characters']}
    positions={c['id']:i for i,c in enumerate(cues)};lo,hi=positions[spec['first_cue']],positions[spec['last_cue']]
    identity={'chapter':ch,'version':v,'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':ph,'scene':spec,'references':{k:digest(b) for k,b in selected.items()}}
    fp=digest(canonical(identity))
    evidence=[{'cue':cues[i],'text':raw[i].get('text',''),'speaker':raw[i].get('speaker',''),'semantic':{k:plan['beats'][i][k] for k in ('location','cast','action','memory','emotion')}} for i in range(lo,hi+1)]
    saved={r['start'] for r in row.get('candidate_batches',[])}
    missing=next((s['id'] for i,s in enumerate(specs) if i not in saved),None)
    public={'context':fp,'identity':identity,'evidence':evidence,'scene_index':pos,'total':len(specs),'done':row.get('done',0),'qa_only':True,'repair_pending':row.get('repair_pending',{}).get(scene,0),'next_upload_scene':missing}
    return q,w,row,center,specs,timings,selected,public

def provenance(x):
    if not isinstance(x,dict) or set(x)!={'provider','model','generation_id','reference_conditioned','notes'} or x['reference_conditioned'] is not True:raise ArtError('Actual reference-conditioned generation provenance required')
    for k,n in [('provider',80),('model',120),('generation_id',120),('notes',500)]:
        if not isinstance(x[k],str) or not 1<=len(x[k].strip())<=n or any(ord(c)<32 for c in x[k]):raise ArtError('Invalid generation provenance')
    if not x['notes'].strip() or x['model'].strip().lower() in ('unknown','t4','pinned'):raise ArtError('Actual alternate model identifier required')
    return {k:v.strip() if isinstance(v,str) else v for k,v in x.items()}

def request_for(spec,ph,pos,origin,attempt):
    return {'source':MODE,'plan_hash':ph,'start':pos,'end':pos+1,'scene':spec,'origin':provenance(origin),'repair_attempt':attempt}

def png_to_webp(data):
    from PIL import Image
    if not 1<=len(data)<=MAX_PNG or not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ArtError('Bounded original PNG required')
    with Image.open(io.BytesIO(data)) as im:
        if im.format!='PNG' or im.size!=(1344,768) or im.mode not in ('RGB','RGBA') or getattr(im,'n_frames',1)!=1:raise ArtError('Image must be static 1344x768 RGB/RGBA PNG')
        im.load()
        if im.mode=='RGBA' and im.getextrema()[3]!=(255,255):raise ArtError('Transparent artwork is not accepted')
        out=io.BytesIO();im.convert('RGB').save(out,format='WEBP',lossless=True);return out.getvalue()

def make_bundle(req,data):
    image=png_to_webp(data);name=req['scene']['id']+'.webp';out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED) as z:
        z.writestr(zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0)),image)
        z.writestr(zipfile.ZipInfo('receipt.json',date_time=(1980,1,1,0,0,0)),canonical({'source':MODE,'request_sha256':digest(canonical(req)),'image_sha256':digest(image),'original_png_sha256':digest(data),'origin':req['origin']}))
    return out.getvalue()

def verify_alternate(blob,req,receipt):
    from PIL import Image
    if not 1<=len(blob)<=16*1024*1024 or req['source']!=MODE:raise ArtError('Invalid alternate bundle')
    name=req['scene']['id']+'.webp'
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if sorted(z.namelist())!=sorted([name,'receipt.json']) or sum(x.file_size for x in z.infolist())>16*1024*1024:raise ArtError('Alternate bundle coverage mismatch')
        meta=json.loads(z.read('receipt.json'));b=z.read(name)
        if set(meta)!={'source','request_sha256','image_sha256','original_png_sha256','origin'} or meta['source']!=MODE or meta['request_sha256']!=digest(canonical(req)) or meta['image_sha256']!=digest(b) or meta['origin']!=req['origin'] or meta['original_png_sha256']!=receipt['original_png_sha256'] or not re.fullmatch('[0-9a-f]{64}',meta['original_png_sha256']):raise ArtError('Alternate image provenance/receipt mismatch')
        with Image.open(io.BytesIO(b)) as im:
            if im.format!='WEBP' or im.size!=(1344,768) or getattr(im,'n_frames',1)!=1:raise ArtError('Alternate image dimensions mismatch')
            im.load()
        return b

def upload(reader,ch,v,scene,body):
    if set(body)!={'context','png_base64','png_sha256','provenance','confirm'} or body['confirm'] is not True:raise ArtError('Exact owner alternate candidate upload required')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene)
    if info['context']!=body['context']:raise ArtError('Stale scene context')
    data=base64.b64decode(body['png_base64'],validate=True)
    if digest(data)!=body['png_sha256']:raise ArtError('Original PNG hash mismatch')
    pos=info['scene_index'];attempt=info['repair_pending'];ph=info['identity']['plan_hash']
    req=request_for(specs[pos],ph,pos,body['provenance'],attempt)
    blob=make_bundle(req,data)
    r={'sha256':digest(blob),'bytes':len(blob),'start':pos,'end':pos+1,'plan_hash':ph,'request_hash':digest(canonical(req)),'source':MODE,'origin':req['origin'],'original_png_sha256':digest(data),'repair_attempt':attempt}
    image=verify_alternate(blob,req,r);h=digest(image)
    if h in {x['review']['image_sha256'] for x in row.get('qa_rejected_history',{}).get(scene,[])}:raise ArtError('Previously rejected image may not be resubmitted')
    existing=next((r0 for r0 in row.get('candidate_batches',[]) if r0['start']==pos),None)
    if existing and not attempt:
        if existing.get('source')!=MODE or existing['request_hash']!=r['request_hash'] or existing['original_png_sha256']!=r['original_png_sha256']:raise ArtError('Exact scene already saved; rejected revisions alone can be replaced')
        verify_alternate(w.storage.read(row,existing),req,existing)
        return {'state':'private_candidate_verified','scene':scene,'done':row['done'],'total':row['total'],'image_sha256':h,'qa_required':True,'published':False,'already_verified':True}
    # Resume a reserved upload only when its exact input and original bytes match. Never overwrite its ID.
    prior=row.get('candidate_upload');uploaded=False
    if prior:
        previous=prior['receipt']
        if prior.get('scene')!=scene or previous.get('original_png_sha256')!=r['original_png_sha256'] or previous.get('request_hash')!=r['request_hash']:raise ArtError('Different upload already reserved; reconcile first')
        try:
            verify_alternate(w.storage.read(row,previous),req,previous);uploaded=True
        except ArchiveMissing:
            if hasattr(w.storage.backend,'verify_folder'):w.storage.backend.verify_folder()
            # ZIP timestamps may differ on regeneration; use the reserved deterministic archive below.
            if previous['sha256']!=r['sha256']:raise ArtError('Reserved upload bytes changed')
        r=previous
    else:r['id']=w.storage.backend.reserve()
    pending={'receipt':r,'scene':scene,'repair':attempt}
    def reserve(doc):
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if reader.archive.center()!=center or reader.store.catalog()['chapters'].get(str(ch),{}).get('version')!=v or not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_plan_hash','candidate_upload','repair_pending')):raise ArtError('Intake revision changed')
        if old.get('qa_publish_claim') or old.get('state') not in ('queued','failed') or not old.get('alternate_intake') and (not gpu_hold(doc) or owner_review_hold(old) or old.get('candidate_batches')):raise ArtError('Alternate intake no longer eligible')
        if not old.get('alternate_intake'):
            old.update(alternate_intake={'source':MODE,'plan_hash':ph,'started_at':time.time(),'prior_worker_state':old['state'],'prior_worker_phase':old['phase'],'preserved_gpu_hold':gpu_hold(doc)},semantic_bound=True,scenes=timings,scene_mode='semantic',total=len(specs),candidate_plan_hash=ph,state='queued',phase='waiting_approved_worker')
        old['candidate_upload']=pending;old['updated']=time.time()
        return True,dict(old)
    row=q.ledger.mutate(reserve)
    # Exact encrypted object readback before advancing; no provider call or production art pointer.
    if not uploaded:w.storage.upload(row,r,blob)
    verify_alternate(w.storage.read(row,r),req,r)
    def complete(doc):
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not old or old.get('candidate_upload')!=pending or reader.archive.center()!=center or old.get('art_revision')!=row['art_revision']:raise ArtError('Reserved upload changed')
        if attempt:
            if old.get('repair_pending',{}).get(scene)!=attempt:raise ArtError('Repair revision changed')
            old.setdefault('candidate_repairs',{})[scene]={'attempt':attempt,'receipt':r};old['repair_pending'].pop(scene)
        else:
            entries=old.setdefault('candidate_batches',[])
            if any(e['start']==pos for e in entries):raise ArtError('Scene coverage changed')
            entries.append(r);entries.sort(key=lambda e:e['start']);old['done']=len(entries)
        old.pop('candidate_upload');old['updated']=time.time()
        if old['done']==old['total'] and not old.get('repair_pending'):old.update(state='review_required',phase='awaiting_visual_QA')
        return True,{'state':'private_candidate_verified','scene':scene,'done':old['done'],'total':old['total'],'image_sha256':h,'qa_required':True,'published':False}
    return q.ledger.mutate(complete)

def install(app,reader):
    def guarded(fn,*args):
        try:return fn(*args)
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError) as exc:raise HTTPException(409,'Alternate candidate held; no upload or approval assumed confirmed.') from None
    @app.get('/api/art/{chapter}/{version}/alternate/{scene}/context')
    def selected(chapter:int,version:str,scene:str,request:Request):
        info=guarded(context,reader,chapter,version,scene)[-1]
        return {**info,'csrf':request.state.session['csrf']}
    @app.get('/api/art/{chapter}/{version}/alternate/{scene}/reference/{name}')
    def reference(chapter:int,version:str,scene:str,name:str,context_sha256:str):
        result=guarded(context,reader,chapter,version,scene);refs,info=result[-2:]
        if context_sha256!=info['context'] or name not in refs:raise HTTPException(404,'Exact selected reference unavailable')
        return Response(refs[name],media_type='image/png')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/candidate')
    async def candidate(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>17*1024*1024:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        return await run_in_threadpool(guarded,upload,reader,chapter,version,scene,body)
