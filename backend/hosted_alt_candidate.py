"""Owner-supplied generated art, private exact per-scene intake. No provider calls."""
import base64,io,json,re,tempfile,time,zipfile,html,threading
from pathlib import Path
from fastapi import HTTPException,Request,BackgroundTasks
from fastapi.responses import Response,HTMLResponse
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError,MAX_CUE_BYTES,parse_final_cues
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest,verify_bundle,scene_request
from hosted_gpu_hold import gpu_hold
from hosted_art_queue import owner_review_hold
from services.private_archive import ArchiveError,ArchiveMissing,_id

MODE='owner_alternate_generation_v1'
MAX_PNG=12*1024*1024
def plan_hash(ih):return digest(canonical({'inputs':ih,'source':MODE}))
class AlternateContextCache:
    """One actual authorized batch; no persistent or cross-rendition reuse.
    Every context still verifies fresh registry, plan, ledger and catalog.
    """
    def __init__(self,max_reference_bytes=32*1024*1024):
        if type(max_reference_bytes) is not int or not 0<=max_reference_bytes<=32*1024*1024:raise ArtError('Invalid batch reference cache limit')
        self.limit=max_reference_bytes;self.size=0;self.scope=None;self.cue_blob=None;self.refs={};self.lock=threading.RLock()
    def bind(self,scope):
        with self.lock:
            if self.scope is None:self.scope=scope
            elif self.scope!=scope:raise ArtError('Verified batch context changed')
    def cues(self,reader,ch,v,current,expected):
        with self.lock:
            if self.cue_blob is None:
                reader.prepare(ch,current)
                with reader.archive.lease(ch,v) as folder:
                    with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
                if not 1<=len(blob)<=MAX_CUE_BYTES or digest(blob)!=expected:raise ArtError('Cue revision changed')
                self.cue_blob=blob
            if digest(self.cue_blob)!=expected:raise ArtError('Cached cue identity changed')
            return self.cue_blob
    def reference(self,inputs,name,record):
        expected=reference_metadata(name,record);key=(name,record['revision'],record['id'],expected)
        with self.lock:
            if key in self.refs:data=self.refs[key]
            else:
                data=inputs._reference(name,record)
                if not isinstance(data,bytes) or digest(data)!=expected:raise ArtError('Verified reference changed')
                if self.size+len(data)<=self.limit:self.refs[key]=data;self.size+=len(data)
            if digest(data)!=expected:raise ArtError('Cached reference identity changed')
            return data

def reference_metadata(name,record):
    if not isinstance(record,dict) or record.get('approved') is not True or record.get('original') is not True or not isinstance(name,str) or not re.fullmatch('[a-z0-9_-]{1,48}',name):raise ArtError('Approved reference metadata unavailable')
    if not isinstance(record.get('revision'),str) or not re.fullmatch('[0-9a-f]{32}',record['revision']) or not isinstance(record.get('sha256'),str) or not re.fullmatch('[0-9a-f]{64}',record['sha256']):raise ArtError('Approved reference identity invalid')
    _id(record.get('id'));return record['sha256']

def verify_forward_readback(ch,v,center,blob,count,row,doc,index,plan):
    # The import receipt records historic focus. Keep strict admission for all
    # unstarted/new plans; allow only the existing fully checkpointed 298 epoch
    # to be reviewed/repaired after the owner advances within its read window.
    from hosted_forward_owner_plan import MODE as FORWARD_MODE,INDEPENDENT_298_MODE,POLICY,verify_text_array
    rec=row.get('owner_plan_import',{})
    if rec.get('mode') not in (FORWARD_MODE,INDEPENDENT_298_MODE):return
    if center==295:return verify_text_array(ch,v,center,blob,count)
    epoch=doc.get('cloudflare_image_usage',{}).get('scene_epoch_298',{})
    historical=rec.get('center')
    if (type(center) is not int or not 296<=center<=298 or ch!=298 or not center<=ch<=center+7
        or type(historical) is not int or historical!=295 or rec.get('state')!='complete'
        or rec.get('mode')!=INDEPENDENT_298_MODE or rec.get('scene_review_policy')!=POLICY
        or rec.get('historical_planner_receipt',{}).get('outcome')!='historical_opaque_not_reclassified'
        or row.get('chapter')!=ch or row.get('version')!=v or row.get('semantic_bound') is not True
        or row.get('done')!=42 or row.get('total')!=42 or len(row.get('candidate_batches',[]))!=42
        or row.get('state') not in ('queued','review_required')
        or row.get('alternate_intake',{}).get('source')!=MODE
        or row.get('alternate_intake',{}).get('plan_hash')!=row.get('candidate_plan_hash')
        or rec.get('plan_sha256')!=digest(canonical(plan))
        or digest(blob)!=row.get('cue_hash')
        or epoch.get('mode')!='cf_independent_298_epoch_v1' or epoch.get('state')!='complete' or epoch.get('hold')
        or epoch.get('chapter')!=ch or epoch.get('version')!=v or epoch.get('total')!=42
        or any(epoch.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash'))
        or epoch.get('plan_hash')!=row.get('candidate_plan_hash')
        or epoch.get('registry_sha256')!=digest(canonical(index))):
        raise ArtError('Forward existing exact audio scope mismatch')
    # Validate exact original source edition against the authenticated historic
    # import receipt; current focus remains untouched and is checked above.
    return verify_text_array(ch,v,historical,blob,count)

def context(reader,ch,v,scene,*,cache=None):
    if type(ch) is not int or not re.fullmatch('[0-9a-f]{32}',v) or not re.fullmatch('scene-[0-9]{3}',scene):raise ArtError('Invalid intake target')
    q=reader.broker.art_queue;w=reader.broker.visual_worker;center=reader.archive.center()
    if type(center) is not int or not center<=ch<=center+7 or not q or not w:raise ArtError('Outside current reading scope')
    current=reader.store.catalog()['chapters'].get(str(ch),{})
    # Serialize the exact strong-ETag snapshot against local parallel lane CAS.
    with q.ledger.lock:doc=q.ledger.read()[0]
    row=doc.get('art_jobs',{}).get(f'{ch}:{v}')
    if not row or not q.eligible(row) or current.get('version')!=v or current.get('archive',{}).get('state')!='verified' or q.already_approved(ch,v):raise ArtError('Current verified audio/art revision unavailable')
    # No new fallback while actual Colab is available, but already accepted alternate mode can finish.
    alt=row.get('alternate_intake',{})
    if not alt and not gpu_hold(doc):
        from hosted_cf_298_epoch import source_stage
        from hosted_cf_forward_chain import context_allowed
        if not source_stage(q,doc,row,ch,v,center) and not context_allowed(doc,row,ch,v,center):raise ArtError('No confirmed GPU hold or independent reviewed exact image grant')
    if not alt and row.get('state')=='failed' and (row.get('phase')!='candidate_retry_required' or row.get('claim')):raise ArtError('Unresolved failed worker identity')
    if not alt and (row.get('state') not in ('queued','failed') or row.get('done')!=0 or row.get('candidate_batches') or row.get('candidate_upload') or row.get('candidate_plan_hash') or owner_review_hold(row)):raise ArtError('Existing candidates or unresolved plan hold')
    if alt and (row.get('state') not in ('queued','review_required') or row.get('qa_publish_claim')):raise ArtError('Alternate candidate state unavailable')
    inputs=w.inputs;index=inputs.read('visual-inputs-v1',inputs.index);oid=index.get('plans',{}).get(f'{ch}:{v}')
    if index.get('schema')!=1 or not oid:raise ArtError('Approved plan missing')
    plan=inputs.read('visual-plan-v1',oid)
    if any(plan.get(k)!=val for k,val in {'approved':True,'chapter':ch,'version':v,'cue_hash':row['cue_hash'],'art_revision':row['art_revision']}.items()):raise ArtError('Plan revision changed')
    if ch==296 and row.get('owner_plan_import',{}).get('scene_review_policy')!='all_grounded_scene_changes_v1':raise ArtError('296 revised grounded coverage not confirmed')
    if row.get('owner_plan_import',{}).get('state')=='complete' and digest(canonical(plan))!=row['owner_plan_import'].get('plan_sha256'):raise ArtError('Owner plan receipt mismatch')
    if cache is not None:
        if not isinstance(cache,AlternateContextCache):raise ArtError('Invalid batch cache')
        # Fresh encrypted index and plan identities bind cache to exact original
        # approved metadata and immutable archive record, not merely chapter ID.
        cache.bind((center,ch,v,row['art_revision'],row['cue_hash'],digest(canonical(index)),digest(canonical(plan)),digest(canonical(current['archive']))))
        blob=cache.cues(reader,ch,v,current,row['cue_hash'])
    else:
        reader.prepare(ch,current)
        with reader.archive.lease(ch,v) as folder:
            with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
    if digest(blob)!=row['cue_hash']:raise ArtError('Cue revision changed')
    cues=parse_final_cues(blob);raw=json.loads(blob)
    verify_forward_readback(ch,v,center,blob,len(raw),row,doc,index,plan)
    specs=semantic_scenes([c['id'] for c in cues],plan['beats'])
    timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
    if row.get('semantic_bound') and row['scenes']!=timings:raise ArtError('Bound scene revision changed')
    pos=next((i for i,s in enumerate(specs) if s['id']==scene),None)
    if pos is None:raise ArtError('Unknown exact scene')
    spec=specs[pos];refs={};reference_hashes={}
    # In a verified batch the encrypted registry's original hashes identify
    # every reference for the plan hash; download/decrypt only selected bytes.
    # Manual contexts still verify all reference bytes as before.
    for item in specs:
        for char in item['characters']:
            name=char['id']
            if name not in reference_hashes:
                record=index['refs'].get(name,{})
                if cache is None:
                    refs[name]=inputs._reference(name,record);reference_hashes[name]=digest(refs[name])
                else:reference_hashes[name]=reference_metadata(name,record)
    ih=digest(canonical({'plan':plan,'references':reference_hashes}));ph=plan_hash(ih)
    if alt and (alt.get('plan_hash')!=ph or row.get('candidate_plan_hash')!=ph):raise ArtError('Alternate candidate plan changed')
    if cache is None:selected={c['id']:refs[c['id']] for c in spec['characters']}
    else:selected={c['id']:cache.reference(inputs,c['id'],index['refs'][c['id']]) for c in spec['characters']}
    positions={c['id']:i for i,c in enumerate(cues)};lo,hi=positions[spec['first_cue']],positions[spec['last_cue']]
    identity={'chapter':ch,'version':v,'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':ph,'scene':spec,'references':{k:digest(b) for k,b in selected.items()}}
    fp=digest(canonical(identity))
    evidence=[{'cue':cues[i],'text':raw[i].get('text',''),'speaker':raw[i].get('speaker',''),'semantic':{k:plan['beats'][i][k] for k in ('location','cast','action','memory','emotion')}} for i in range(lo,hi+1)]
    saved={r['start'] for r in row.get('candidate_batches',[])}
    missing=next((s['id'] for i,s in enumerate(specs) if i not in saved),None)
    public={'context':fp,'identity':identity,'registry_sha256':digest(canonical(index)),'evidence':evidence,'scene_index':pos,'total':len(specs),'done':row.get('done',0),'qa_only':True,'repair_pending':row.get('repair_pending',{}).get(scene,0),'next_upload_scene':missing,'scene_saved':pos in saved and not row.get('repair_pending',{}).get(scene),'upload_pending':row.get('candidate_upload',{}).get('scene')==scene}
    return q,w,row,center,specs,timings,selected,public

def provenance(x):
    if not isinstance(x,dict) or set(x)!={'provider','model','generation_id','reference_conditioned','notes'} or x['reference_conditioned'] is not True:raise ArtError('Actual reference-conditioned generation provenance required')
    for k,n in [('provider',80),('model',120),('generation_id',120),('notes',500)]:
        if not isinstance(x[k],str) or not 1<=len(x[k].strip())<=n or any(ord(c)<32 for c in x[k]):raise ArtError('Invalid generation provenance')
    if not x['notes'].strip() or x['model'].strip().lower() in ('unknown','t4','pinned'):raise ArtError('Actual alternate model identifier required')
    return {k:v.strip() if isinstance(v,str) else v for k,v in x.items()}

class NativeProvenanceInvalid(ArtError):
    """Fixed pre-reservation validation category; never echo provenance."""

def native_preflight_origin(origin):
    try:
        actual=provenance(origin)
        if actual['provider']!='OpenAI ChatGPT' or actual['model']!='imagegen' or not re.fullmatch(r'(?:native-sha256:[0-9a-f]{64}|exec-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',actual['generation_id']):raise ArtError('Invalid native provenance')
    except (ArtError,KeyError,TypeError,ValueError):raise NativeProvenanceInvalid('native_provenance_invalid') from None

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

def cloudflare_intake_guard(doc,ch,v,row,scene,run):
    """Block manual candidate races against a granted/active CF batch.

    Only the internal provider adapter may supply a matching reserved run.
    A different scene's provider hold does not invalidate a legitimate already
    returned image; exact revision/scene/run and existing upload CAS still do.
    """
    usage=doc.get('cloudflare_image_usage',{});runs=usage.get('active_runs',{});attempts=usage.get('attempts',{});single=usage.get('active')
    if not isinstance(runs,dict) or not isinstance(attempts,dict) or single and runs:raise ArtError('Cloudflare candidate state unavailable')
    if run is None:
        from hosted_forward_owner_plan import forward_stage_busy
        from hosted_native_fallback import allowed as native_allowed
        if forward_stage_busy(doc) and not native_allowed(doc,ch,v,row,scene):raise ArtError('Forward metadata stage holds candidate intake briefly')
        from hosted_cf_forward_chain import manual_intake_blocked
        if single or runs or usage.get('batch',{}).get('status')=='running' or manual_intake_blocked(doc):raise ArtError('Cloudflare batch owns candidate intake')
        return None
    identity=runs.get(run)
    if single==run:
        identities=[key for key,value in attempts.items() if isinstance(value,dict) and value.get('run')==run]
        if len(identities)!=1:raise ArtError('Cloudflare exact candidate reservation unavailable')
        identity=identities[0]
    attempt=attempts.get(identity,{})
    if (not identity or not isinstance(attempt,dict) or attempt.get('identity')!=identity or attempt.get('run')!=run
        or attempt.get('status')!='reserved' or attempt.get('chapter')!=ch or attempt.get('version')!=v
        or attempt.get('art_revision')!=row.get('art_revision') or attempt.get('scene')!=scene or attempt.get('repair_attempt',0)!=row.get('repair_pending',{}).get(scene,0)):raise ArtError('Cloudflare exact candidate reservation unavailable')
    return attempt

def upload(reader,ch,v,scene,body,*,cloudflare_run=None,context_cache=None,native_batch=None):
    if set(body)!={'context','png_base64','png_sha256','provenance','confirm'} or body['confirm'] is not True:raise ArtError('Exact owner alternate candidate upload required')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene,cache=context_cache)
    if info['context']!=body['context']:raise ArtError('Stale scene context')
    with q.ledger.lock:durable=q.ledger.read()[0]
    from hosted_cf_298_epoch import candidate_epoch_allowed
    from hosted_cf_forward_chain import intake_allowed
    from hosted_cf_quality_repair import intake_allowed as quality_repair_allowed
    from hosted_native_fallback import allowed as native_allowed,validate_native_provenance,MODE as NATIVE_MODE
    from hosted_native_intake_batch import upload_bound,MODE as BATCH_MODE,complete_member
    if not upload_bound(durable,scene,body,native_batch):raise ArtError('Exact native batch file identity held')
    native=native_allowed(durable,ch,v,row,scene,cloudflare_run)
    if native:
        native_preflight_origin(body['provenance'])
        try:validate_native_provenance(body['provenance'],info,durable['forward_plan_stage'])
        except (ArtError,KeyError,TypeError,ValueError):raise NativeProvenanceInvalid('native_provenance_invalid') from None
    if q.forward_priority_blocked(durable,row) and not (candidate_epoch_allowed(durable,ch,v,row,scene,cloudflare_run) or intake_allowed(durable,ch,v,row,scene,cloudflare_run) or quality_repair_allowed(durable,ch,v,row,scene,cloudflare_run) or native):raise ArtError('Chapter 296 has priority; staged plan grants no image work')
    cf=cloudflare_intake_guard(durable,ch,v,row,scene,cloudflare_run)
    if cf is not None and (not isinstance(body.get('provenance'),dict) or body['provenance'].get('provider')!='Cloudflare Workers AI' or body['provenance'].get('model')!=cf.get('model') or body['provenance'].get('generation_id')!='client-'+cloudflare_run):raise ArtError('Cloudflare candidate provenance mismatch')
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
            if native:raise ArtError('Native fallback reserved object absent; reconcile without replaying write')
            if hasattr(w.storage.backend,'verify_folder'):w.storage.backend.verify_folder()
            # ZIP timestamps may differ on regeneration; use the reserved deterministic archive below.
            if previous['sha256']!=r['sha256']:raise ArtError('Reserved upload bytes changed')
        r=previous
    else:r['id']=w.storage.backend.reserve()
    pending={'receipt':r,'scene':scene,'repair':attempt}
    def reserve(doc):
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if reader.archive.center()!=center or reader.store.catalog()['chapters'].get(str(ch),{}).get('version')!=v or not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_plan_hash','candidate_upload','repair_pending')):raise ArtError('Intake revision changed')
        exact_native=native_allowed(doc,ch,v,old,scene,cloudflare_run)
        if not upload_bound(doc,scene,body,native_batch):raise ArtError('Exact native batch file identity held')
        if native:
            if not exact_native or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=info['registry_sha256']:raise ArtError('Exact native fallback stage changed')
            validate_native_provenance(body['provenance'],info,doc['forward_plan_stage'])
        epoch_allowed=candidate_epoch_allowed(doc,ch,v,old,scene,cloudflare_run) or intake_allowed(doc,ch,v,old,scene,cloudflare_run) or quality_repair_allowed(doc,ch,v,old,scene,cloudflare_run) or exact_native
        if old.get('qa_publish_claim') or old.get('state') not in ('queued','failed') or not old.get('alternate_intake') and ((not gpu_hold(doc) and not epoch_allowed) or owner_review_hold(old) or old.get('candidate_batches')):raise ArtError('Alternate intake no longer eligible')
        if q.forward_priority_blocked(doc,old) and not epoch_allowed:raise ArtError('Chapter 296 has priority; staged plan grants no image work')
        cloudflare_intake_guard(doc,ch,v,old,scene,cloudflare_run)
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
        cloudflare_intake_guard(doc,ch,v,old,scene,cloudflare_run)
        exact_native=native_allowed(doc,ch,v,old,scene,cloudflare_run)
        if not upload_bound(doc,scene,body,native_batch):raise ArtError('Exact native batch file identity held')
        if native and (not exact_native or digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=info['registry_sha256']):raise ArtError('Exact native fallback stage changed')
        if attempt:
            if old.get('repair_pending',{}).get(scene)!=attempt:raise ArtError('Repair revision changed')
            old.setdefault('candidate_repairs',{})[scene]={'attempt':attempt,'receipt':r};old['repair_pending'].pop(scene)
        else:
            entries=old.setdefault('candidate_batches',[])
            if any(e['start']==pos for e in entries):raise ArtError('Scene coverage changed')
            entries.append(r);entries.sort(key=lambda e:e['start']);old['done']=len(entries)
        old.pop('candidate_upload');old['updated']=time.time()
        if exact_native:
            if (doc.get('forward_plan_stage') or {}).get('kind')==BATCH_MODE:complete_member(doc,old,scene,r,h)
            else:doc.pop('forward_plan_stage')
        if old['done']==old['total'] and not old.get('repair_pending'):old.update(state='review_required',phase='awaiting_visual_QA')
        return True,{'state':'private_candidate_verified','scene':scene,'done':old['done'],'total':old['total'],'image_sha256':h,'qa_required':True,'published':False}
    return q.ledger.mutate(complete)

def native_upload_status(reader,ch,v,scene):
    """Read only: authenticate exact staged or stored candidate identity.
    A missing reserved object is uncertainty, never a retry authorization.
    """
    from hosted_native_fallback import allowed as native_allowed,MODE as NATIVE_MODE
    from hosted_native_complex_fallback import MODE as COMPLEX_MODE
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene,cache=AlternateContextCache())
    with q.ledger.lock:doc=q.ledger.read()[0]
    current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
    if current!=row or ch!=298 or reader.archive.center()!=center:raise ArtError('Exact native upload status unavailable')
    base={'scene':scene,'context':info['context'],'repair_pending':info['repair_pending'],'upload_pending':info['upload_pending'],'scene_saved':info['scene_saved'],'provider_called':False,'mutation':False,'retry_authorized':False}
    stage=doc.get('forward_plan_stage') or {}
    if info['scene_saved'] and not info['repair_pending']:
        from hosted_visual_qa import _partial_snapshot_prepared
        _,_,_,fp,detail,_,_=_partial_snapshot_prepared(ch,v,scene,(q,w,row,center,specs,timings,refs,info))
        return {**base,'state':'candidate_readback_verified','candidate':fp,'image_sha256':detail['image']['sha256'],'qa_required':True}
    if stage.get('kind') not in (NATIVE_MODE,COMPLEX_MODE) or not native_allowed(doc,ch,v,row,scene):return {**base,'state':'held_stage_unverified'}
    pending=row.get('candidate_upload')
    if not pending:return {**base,'state':'staged_no_upload_reservation'}
    if pending.get('scene')!=scene or pending.get('repair')!=info['repair_pending']:raise ArtError('Exact reserved native identity changed')
    rec=pending['receipt'];pos=info['scene_index'];req=request_for(specs[pos],info['identity']['plan_hash'],pos,rec['origin'],pending['repair'])
    if rec.get('start')!=pos or rec.get('end')!=pos+1 or rec.get('plan_hash')!=info['identity']['plan_hash'] or rec.get('repair_attempt')!=pending['repair'] or rec.get('request_hash')!=digest(canonical(req)):raise ArtError('Exact reserved native identity changed')
    identity={**base,'png_sha256':rec.get('original_png_sha256'),'provenance_sha256':digest(canonical(rec['origin']))}
    try:image=verify_alternate(w.storage.read(row,rec),req,rec)
    except ArchiveMissing:return {**identity,'state':'reserved_object_missing_held'}
    except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError):return {**identity,'state':'reserved_object_unverified_held'}
    with q.ledger.lock:current_doc=q.ledger.read()[0]
    if current_doc.get('forward_plan_stage')!=stage or current_doc['art_jobs'].get(f'{ch}:{v}')!=row:raise ArtError('Exact native upload state changed')
    return {**identity,'state':'reserved_object_readback_verified','image_sha256':digest(image),'qa_required':True}

CSS="""body{font:16px/1.5 system-ui;background:#122025;color:#eaf3ee;max-width:1000px;margin:24px auto;padding:0 16px}h1,h2{line-height:1.2}a{color:#92dfda}section,form{border:1px solid #52706a;padding:16px;margin:16px 0}figure{display:inline-block;vertical-align:top;max-width:360px;margin:12px}img{display:block;max-width:100%;height:auto}label{display:block;margin:10px 0}input:not([type=checkbox]),textarea{display:block;box-sizing:border-box;width:100%;max-width:640px;padding:8px}button{padding:12px;font-weight:bold}pre{white-space:pre-wrap;overflow-wrap:anywhere}#preview{max-width:min(100%,680px)}"""
JS="""(()=>{'use strict';const batch=document.getElementById('cf-batch');if(batch){const button=document.getElementById('cf-start'),check=document.getElementById('cf-confirm'),resume=document.getElementById('cf-resume'),upgrade=document.getElementById('cf-parallel-upgrade'),notice=document.getElementById('cf-status');button.disabled=true;check.addEventListener('change',()=>button.disabled=!check.checked);resume.addEventListener('change',()=>{upgrade.disabled=!resume.checked;if(!resume.checked)upgrade.checked=false});batch.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!check.checked)return;button.disabled=true;check.disabled=true;resume.disabled=true;upgrade.disabled=true;notice.textContent='Requesting one bounded batch grant…';try{const r=await fetch(batch.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':batch.dataset.csrf},body:JSON.stringify({confirm:true,context:batch.dataset.context,resume:resume.checked,parallel_upgrade:upgrade.checked,forward_advance:batch.dataset.forward==='true'&&!resume.checked})});if(!r.ok)throw Error();const d=await r.json();if(d.state!=='batch_authorized')throw Error();notice.textContent='Batch authorized. Up to '+String(d.parallelism||1)+' distinct scenes in flight; only verified missing candidates will be generated, then visual QA is required.'}catch{notice.textContent='Batch outcome unconfirmed or held. Check read-only status before any new action.'}});}const usage=document.getElementById('cf-usage');if(usage){const mode=document.getElementById('cf-usage-mode'),check=document.getElementById('cf-usage-confirm'),button=document.getElementById('cf-usage-submit'),count=document.getElementById('cf-usage-count'),observed=document.getElementById('cf-usage-observed'),total=document.getElementById('cf-usage-total'),status=document.getElementById('cf-usage-status');const controls=()=>{count.disabled=mode.value==='reconcile';observed.disabled=total.disabled=mode.value!=='import-baseline';button.disabled=!check.checked};mode.addEventListener('change',()=>{check.checked=false;controls()});check.addEventListener('change',controls);controls();usage.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!check.checked)return;const type=mode.value,body={confirm:true,context:usage.dataset.context};if(type!=='reconcile'){body.expected_external_count=Number(count.value);if(!Number.isSafeInteger(body.expected_external_count)||body.expected_external_count<0||!count.value.trim())return}if(type==='import-baseline'){body.pre_call_readback_confirmed=true;body.observed_at=observed.value.trim();body.external_neurons_decimal=total.value.trim();if(!body.observed_at||!body.external_neurons_decimal)return}button.disabled=true;check.disabled=true;mode.disabled=true;status.textContent='Checking read-only account usage. No image generation requested…';try{const r=await fetch(usage.dataset.base+'/cloudflare-usage-'+type,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':usage.dataset.csrf},body:JSON.stringify(body)});const d=await r.json();if(!r.ok){status.textContent='Usage held: '+String(d.detail??'unconfirmed');return}status.textContent='Usage result: '+String(d.state)+(d.effective_reserved_neurons!==undefined?' · effective reserved '+d.effective_reserved_neurons+' / '+d.budget+' neurons; original receipts preserved.':'')+'. No resume authorized.'}catch{status.textContent='Usage outcome unconfirmed. Check status before another action.'}});}const diag=document.getElementById('cf-credential-diagnostic');if(diag){const button=document.getElementById('cf-credential-submit'),check=document.getElementById('cf-credential-confirm'),status=document.getElementById('cf-credential-status');let eligible=false;check.addEventListener('change',()=>button.disabled=!check.checked||!eligible);fetch('/api/recovery/cloudflare-credential-diagnostic',{credentials:'same-origin',cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(!d)return;eligible=d.eligible===true;status.textContent='Credential diagnostic: '+String(d.state)+(d.category?' · '+d.category:'')+'. Generation hold unchanged.';button.disabled=!check.checked||!eligible}).catch(()=>{});diag.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!check.checked||!eligible)return;button.disabled=true;check.disabled=true;try{const r=await fetch('/api/recovery/cloudflare-credential-diagnostic',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':diag.dataset.csrf},body:JSON.stringify({confirm:true})});const d=await r.json();if(!r.ok||d.generation_still_held!==true)throw Error();status.textContent='Read-only credential check: HTTP '+String(d.http_status??'unverified')+' · '+d.category+'. No inference or hold clearance.'}catch{status.textContent='Diagnostic outcome unconfirmed. Check read-only status; do not repeat.'}});}const $=id=>document.getElementById(id),form=$('candidate-form'),file=$('png'),preview=$('preview'),submit=$('submit'),status=$('status'),msg=s=>status.textContent=s;if(form.hidden)return;let bytes=null,dataURL='',sha='',seq=0,busy=false;const reset=()=>{$('confirmed').checked=false;submit.disabled=true};function provenanceValid(){const vals=[['provider',80],['model',120],['generation-id',120],['notes',500]];return vals.every(([id,max])=>{const v=$(id).value;return Array.from(v.trim()).length>=1&&Array.from(v.trim()).length<=max&&[...v].every(c=>c.codePointAt(0)>=32)})}function ready(){const valid=provenanceValid();submit.disabled=busy||!bytes||!$('confirmed').checked||!form.checkValidity()||!valid;if(bytes&&!valid)msg('Generation provenance invalid: enter all fields; notes max 500 characters, no line breaks or control characters.')}for(const e of form.querySelectorAll('input,textarea'))e.addEventListener('input',ready);file.addEventListener('change',async()=>{let active=++seq;bytes=null;sha='';preview.removeAttribute('src');reset();const f=file.files?.[0];if(!f)return;try{if(f.size<8||f.size>12*1024*1024)throw Error();const b=new Uint8Array(await f.arrayBuffer());if(b.slice(0,8).join(',')!=='137,80,78,71,13,10,26,10')throw Error();const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',b))).map(x=>x.toString(16).padStart(2,'0')).join('');let binary='';for(let i=0;i<b.length;i+=16384)binary+=String.fromCharCode(...b.subarray(i,i+16384));const encoded=btoa(binary),url='data:image/png;base64,'+encoded,im=new Image();im.src=url;await im.decode();if(im.naturalWidth!==1344||im.naturalHeight!==768)throw Error();if(active!==seq)return;bytes=b;sha=digest;dataURL=encoded;preview.src=url;$('hash').textContent=digest;msg('PNG checked locally. Review exact reference and scene, then confirm.');ready()}catch{if(active===seq){bytes=null;sha='';$('hash').textContent='';msg('Choose a static, opaque RGB/RGBA PNG exactly 1344 × 768, at most 12 MiB.');reset()}}});form.addEventListener('submit',async e=>{e.preventDefault();if(submit.disabled||!bytes||busy)return;busy=true;ready();const body={context:form.dataset.context,png_base64:dataURL,png_sha256:sha,provenance:{provider:$('provider').value,model:$('model').value,generation_id:$('generation-id').value,reference_conditioned:true,notes:$('notes').value},confirm:true};msg('Saving private candidate and verifying encrypted Drive readback…');try{const res=await fetch(form.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':form.dataset.csrf},body:JSON.stringify(body)});const d=await res.json();if(!res.ok){if(d.detail==='native_provenance_invalid'){busy=false;ready();msg('native_provenance_invalid: no upload reservation admitted on this submission. Verify all exact provenance fields and current status before correcting. Notes max 500 characters, single line.');return}throw Error();}if(d.state!=='private_candidate_verified'||d.published!==false||d.qa_required!==true)throw Error();msg((d.already_verified?'Already verified: ':'Encrypted Drive candidate verified: ')+d.scene+' · '+d.done+'/'+d.total+' unique saved scenes. Not published; genuine visual QA required.');form.replaceChildren();if(d.done===d.total)$('qa').hidden=false}catch{msg('Upload outcome unconfirmed. Reload this exact scene before retrying with identical file and provenance.');form.querySelectorAll('input,textarea,button').forEach(el=>el.disabled=true)}});})();"""

def review_page(info,csrf,cloudflare_enabled=False):
    esc=lambda x:html.escape(str(x),quote=True)
    identity=info['identity'];ch=identity['chapter'];v=identity['version'];spec=identity['scene'];name=spec['id'];base=f'/api/art/{ch}/{v}/alternate/{name}'
    refs=[]
    for ref,h in identity['references'].items():
        url=base+'/reference/'+ref+'?context_sha256='+info['context']
        refs.append(f'<figure><figcaption>{esc(ref)} · SHA-256 {esc(h)}</figcaption><img alt="Reference {esc(ref)}" src="{esc(url)}"><a download="{esc(ref)}.png" href="{esc(url)}">Download reference {esc(ref)} PNG</a></figure>')
    nav=' '.join(f'<a href="/alternate-review/{ch}/{v}/scene-{i:03d}">Scene {i:03d}</a>' for i in range(1,info['total']+1))
    full=info['done']==info['total'];qa='' if full else ' hidden'
    saved=info['scene_saved'];partial_link=f'<p><a href="/review-scene/{ch}/{v}/{esc(name)}">Review this exact saved candidate now</a> (no publication)</p>' if saved else '';form_hidden=' hidden' if saved else '';initial='Exact candidate checkpoint already recorded. No duplicate upload is needed.' if saved else ('Prior upload outcome pending. Use the identical original PNG and provenance to reconcile.' if info['upload_pending'] else 'No new candidate submitted.')
    cf=''
    if cloudflare_enabled and not full and ch in (296,297,298):
        cf=f'<form id="cf-batch" data-forward="{str(ch>296).lower()}" data-context="{esc(info["context"])}" data-endpoint="{esc(base+"/generate-cloudflare-batch")}" data-csrf="{esc(csrf)}"><h2>Generate remaining scenes on verified Cloudflare Free</h2><p>One bounded background batch for this exact chapter {ch} scene plan. Earlier chapter approval and settled shared quota are required for forward chapters. Each candidate is encrypted and verified immediately. Mandatory revision-aware visual QA remains; no paid requests or automatic retries.</p><label><input type="checkbox" id="cf-confirm"> Confirm all remaining exact scenes, approved source and reference processing, verified current free-only allocation.</label><label><input type="checkbox" id="cf-resume"> Explicitly resume only genuinely unstarted scenes after verifying no active or uncertain request.</label><label><input type="checkbox" id="cf-parallel-upgrade" disabled> Explicitly upgrade a PAUSED legacy serial grant to at most three concurrent inference requests. No running or unresolved grant is modified.</label><button id="cf-start" type="submit" disabled>Start bounded batch</button><p id="cf-status" role="status">No batch start requested.</p><a href="/api/art/{ch}/{v}/alternate/cloudflare-batch-status">Read-only batch status</a></form>'
    if cloudflare_enabled and ch in (296,297,298):
        baseline_options='<option value="baseline">Record pre-call baseline before first provider request</option><option value="import-baseline">Import genuine earlier pre-call readback</option>' if ch==296 else ""
        cf+=f'<form id="cf-usage" data-context="{esc(info["context"])}" data-base="{esc(base)}" data-csrf="{esc(csrf)}"><h2>Verified account usage reconciliation</h2><p>Read-only provider check, no new image requests. Reconcile only fully settled account usage with exact matching count. Original reservations and all uncertainty are retained.</p><label>Action<select id="cf-usage-mode"><option value="reconcile">Reconcile completed usage</option>{baseline_options}</select></label><label>Verified external request count<input id="cf-usage-count" type="number" min="0" step="1" disabled></label><label>Exact earlier UTC observed timestamp<input id="cf-usage-observed" maxlength="40" disabled></label><label>Exact earlier provider neuron total (decimal)<input id="cf-usage-total" maxlength="64" disabled></label><label><input id="cf-usage-confirm" type="checkbox"> Confirm exact genuine account readback and known invocation count; no uncertain or active request. Import only a verified observation made before any Render inference.</label><button type="submit" id="cf-usage-submit" disabled>Verify usage once</button><p id="cf-usage-status" role="status">No usage check requested.</p></form>'
    if cloudflare_enabled and ch in (296,297,298):
        cf+=f'<form id="cf-credential-diagnostic" data-csrf="{esc(csrf)}"><h2>One read-only held credential check</h2><p>Only the current same-account configured temporary OAuth token, model catalog GET. No inference, token replacement, retry, hold clearance, or proof of inference permission.</p><label><input type="checkbox" id="cf-credential-confirm"> Confirm this one diagnostic if the exact provider denial is held.</label><button id="cf-credential-submit" type="submit" disabled>Check current credential once</button><p id="cf-credential-status" role="status">Checking read-only eligibility.</p></form>'
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Private alternate scene candidate</title><link rel="stylesheet" href="/alternate-review.css"><main><h1>Chapter {ch} · {esc(name)}</h1><p>Private exact grounded scene · {info['done']}/{info['total']} unique candidate images stored. A saved candidate is not published artwork.</p><nav>{nav}</nav><section><h2>Exact scene identity and cue evidence</h2><p>Context SHA-256: <code>{esc(info['context'])}</code></p><pre>{esc(json.dumps({'identity':identity,'evidence':info['evidence']},ensure_ascii=False,indent=2))}</pre></section><section><h2>Approved character references for this scene only</h2>{''.join(refs) if refs else '<p>This exact scene has no named character reference requirement.</p>'}</section><form id="candidate-form"{form_hidden} data-context="{esc(info['context'])}" data-csrf="{esc(csrf)}" data-endpoint="{esc(base+'/candidate')}"><h2>Save generated candidate PNG</h2><p>Use an actually generated scene image conditioned on the exact context and selected references. This is an encrypted checkpoint only, not a visual approval.</p><label>Generated PNG (1344 × 768)<input type="file" id="png" accept="image/png,.png" required></label><img id="preview" alt="Local candidate preview"><p>Local SHA-256: <code id="hash"></code></p><label>Actual generation provider<input id="provider" maxlength="80" required autocomplete="off"></label><label>Actual model or documented tool name<input id="model" maxlength="120" required autocomplete="off"></label><label>Actual generation identifier<input id="generation-id" maxlength="120" required autocomplete="off"></label><label>Provenance notes, references used and any framing or PNG conversion<textarea id="notes" maxlength="500" required rows="4"></textarea></label><label><input type="checkbox" id="confirmed" required> Confirm actual generated scene, exact grounding and selected references as applicable. I understand independent visual QA is still required before publication.</label><button id="submit" disabled>Save encrypted candidate and verify Drive</button></form>{cf}<p id="status" role="status" aria-live="polite">{esc(initial)}</p>{partial_link}<p id="qa"{qa}><a href="/review/{ch}/{v}">Open full visual QA review</a></p></main><script src="/alternate-review.js" defer></script></html>'''

def install(app,reader):
    def guarded(fn,*args):
        try:return fn(*args)
        except NativeProvenanceInvalid:raise HTTPException(409,'native_provenance_invalid') from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError) as exc:raise HTTPException(409,'Alternate candidate held; no upload or approval assumed confirmed.') from None
    from hosted_cf_298_epoch import install as install_epoch
    install_epoch(app,reader)
    @app.get('/native-intake-batch/{chapter}/{version}')
    def native_batch_page(chapter:int,version:str,request:Request):
        from hosted_native_intake_batch import status
        guarded(status,reader,chapter,version);csrf=html.escape(request.state.session['csrf'],quote=True);api=f'/api/art/{chapter}/{version}/alternate/native-intake-batch'
        return HTMLResponse(f'<html><meta charset="utf-8"><title>Private native candidate intake wave</title><link rel="stylesheet" href="/visual-review.css"><body><h1>Save 2–3 already-generated reviewed-scope chapter 298 candidates</h1><p>Upload exact private JSON file with existing original rejection attestations and already-generated native PNG/provenance. No generation or approval; each successful encrypted stored image requires an actual fresh review. An ambiguous write holds the entire remaining wave.</p><pre id="native-wave-status">Reading durable state…</pre><form id="native-wave" data-endpoint="{api}" data-csrf="{csrf}"><input id="native-wave-file" type="file" accept=".json,application/json"><label><input id="native-wave-confirm" type="checkbox">Confirm exact actual existing files and source-grounded authorized chapter 298 scope.</label><button id="native-wave-submit" disabled>Authorize one bounded intake wave</button></form><pre id="native-wave-result" role="status"></pre><script src="/native-intake-batch.js" defer></script></body></html>')
    @app.get('/native-intake-batch.js')
    def native_batch_js():
        return Response(r'''(()=>{'use strict';const $=id=>document.getElementById(id),f=$('native-wave'),file=$('native-wave-file'),check=$('native-wave-confirm'),go=$('native-wave-submit'),out=$('native-wave-result');let eligible=false;function update(){go.disabled=!eligible||!file.files[0]||!check.checked}file.onchange=check.onchange=update;fetch(f.dataset.endpoint,{credentials:'same-origin',cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{eligible=!!d&&d.enabled&&(d.state==='no_batch'||d.state==='complete');$('native-wave-status').textContent=d?JSON.stringify(d,null,2):'Unconfirmed state';update()}).catch(()=>{$('native-wave-status').textContent='Unconfirmed state'});f.onsubmit=async e=>{e.preventDefault();if(go.disabled)return;go.disabled=true;file.disabled=check.disabled=true;try{if(file.files[0].size>25*1024*1024)throw Error();const raw=await file.files[0].text(),d=JSON.parse(raw);if(d.confirm!==true||!Array.isArray(d.candidates)||d.candidates.length<2||d.candidates.length>3)throw Error();const r=await fetch(f.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:raw});out.textContent=JSON.stringify(await r.json(),null,2)+(r.ok?'\nWait for durable status. All saved images need independent QA.':'\nHeld. Read exact status before further action.')}catch{out.textContent='Outcome unconfirmed or invalid input. Do not replay blindly.'}}})();''',media_type='application/javascript')
    @app.get('/api/art/{chapter}/{version}/alternate/native-intake-batch')
    def native_batch_status(chapter:int,version:str):
        from hosted_native_intake_batch import status
        return guarded(status,reader,chapter,version)
    @app.post('/api/art/{chapter}/{version}/alternate/native-intake-batch',status_code=202)
    async def native_batch_start(chapter:int,version:str,request:Request,background_tasks:BackgroundTasks):
        from hosted_native_intake_batch import grant,execute,MAX_BODY
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>MAX_BODY:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:reserved=await run_in_threadpool(grant,reader,chapter,version,body)
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'Exact native intake wave unavailable or held') from None
        background_tasks.add_task(execute,reserved)
        return {'state':'native_intake_batch_authorized','batch':reserved['wave']['batch'],'scenes':reserved['wave']['member_order'],'qa_required':True,'published':False,'provider_called':False}
    @app.get('/alternate-review.js')
    def javascript():return Response(JS,media_type='application/javascript')
    @app.get('/alternate-review.css')
    def stylesheet():return Response(CSS,media_type='text/css')
    @app.get('/alternate-review/{chapter}/{version}/{scene}')
    def page(chapter:int,version:str,scene:str,request:Request):
        info=guarded(context,reader,chapter,version,scene)[-1]
        from hosted_cloudflare_image import Config,Held
        try:Config.from_env(time.time());enabled=True
        except Held:enabled=False
        return HTMLResponse(review_page(info,request.state.session['csrf'],enabled))
    @app.get('/api/art/{chapter}/{version}/alternate/{scene}/native-upload-status')
    def native_upload_status_route(chapter:int,version:str,scene:str):
        return guarded(native_upload_status,reader,chapter,version,scene)
    @app.get('/api/art/{chapter}/{version}/alternate/{scene}/context')
    def selected(chapter:int,version:str,scene:str,request:Request):
        info=guarded(context,reader,chapter,version,scene)[-1]
        return {**info,'csrf':request.state.session['csrf']}
    @app.get('/api/art/{chapter}/{version}/alternate/{scene}/reference/{name}')
    def reference(chapter:int,version:str,scene:str,name:str,context_sha256:str):
        result=guarded(context,reader,chapter,version,scene);refs,info=result[-2:]
        if context_sha256!=info['context'] or name not in refs:raise HTTPException(404,'Exact selected reference unavailable')
        return Response(refs[name],media_type='image/png')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/cloudflare-usage-import-baseline')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/cloudflare-usage-baseline')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/cloudflare-usage-reconcile')
    async def cloudflare_usage(chapter:int,version:str,scene:str,request:Request):
        from hosted_cloudflare_image import record_baseline,reconcile_completed_usage,import_observed_baseline,Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        baseline=request.url.path.endswith('/cloudflare-usage-baseline')
        imported=request.url.path.endswith('/cloudflare-usage-import-baseline')
        expected=({'confirm','context','pre_call_readback_confirmed','observed_at','expected_external_count','external_neurons_decimal'} if imported else {'confirm','context','expected_external_count'} if baseline else {'confirm','context'})
        if chapter not in (296,297,298) or (chapter!=296 and (baseline or imported)) or not isinstance(body,dict) or set(body)!=expected or body['confirm'] is not True:raise HTTPException(400,'Exact usage confirmation required')
        try:
            info=await run_in_threadpool(context,reader,chapter,version,scene)
            if body['context']!=info[-1]['context']:raise Held('cf_scope_changed')
            if chapter>296:
                from hosted_forward_owner_plan import forward_approved_stage
                q,_,row,center,*_=info
                if not forward_approved_stage(q,q.ledger.read()[0],row,chapter,version,center):raise Held('cf_forward_scope_not_verified')
            body.pop('context')
            return await run_in_threadpool(import_observed_baseline if imported else record_baseline if baseline else reconcile_completed_usage,reader,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_analytics_held') from None
    @app.get('/api/recovery/cloudflare-credential-diagnostic')
    def cloudflare_credential_status():
        from hosted_cloudflare_image import credential_diagnostic_status
        return credential_diagnostic_status(reader)
    @app.post('/api/recovery/cloudflare-credential-diagnostic')
    async def cloudflare_credential_check(request:Request):
        from hosted_cloudflare_image import diagnose_held_credential,Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:return await run_in_threadpool(diagnose_held_credential,reader,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_credential_diagnostic_unverified') from None
    @app.get('/recovery/cloudflare-runtime-preflight')
    def cloudflare_runtime_preflight_page(request:Request):
        csrf=html.escape(request.state.session['csrf'],quote=True)
        return HTMLResponse(f"""<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Private Cloudflare runtime preflight</title><link rel="stylesheet" href="/alternate-review.css"><main><h1>Cloudflare runtime read-only preflight</h1><p>Check the newly configured scoped API token's exact model catalog and today's official account meter once. No source text, reference image, inference, hold clearance, or authorization for generation is sent.</p><form id="cf-runtime-preflight" data-csrf="{csrf}"><label><input type="checkbox" id="confirm"> I authorize this one current-day diagnostic only.</label><button id="submit" disabled>Check current credential and meter</button></form><pre id="status" role="status">Checking stored receipt…</pre></main><script src="/cloudflare-runtime-preflight.js" defer></script></html>""")
    @app.get('/cloudflare-runtime-preflight.js')
    def cloudflare_runtime_preflight_js():
        return Response("""(()=>{'use strict';const form=document.getElementById('cf-runtime-preflight'),check=document.getElementById('confirm'),button=document.getElementById('submit'),status=document.getElementById('status'),endpoint='/api/recovery/cloudflare-runtime-preflight';let fresh=false;const show=d=>{status.textContent=JSON.stringify(d,null,2);fresh=d.state==='not_attempted';button.disabled=!fresh||!check.checked};fetch(endpoint,{credentials:'same-origin',cache:'no-store'}).then(r=>{if(!r.ok)throw Error();return r.json()}).then(show).catch(()=>status.textContent='Readback unverified. No check submitted.');check.addEventListener('change',()=>button.disabled=!fresh||!check.checked);form.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!fresh||!check.checked)return;fresh=false;button.disabled=true;check.disabled=true;status.textContent='One read-only credential and meter check…';try{const r=await fetch(endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':form.dataset.csrf},body:JSON.stringify({confirm:true,utc_day:new Date().toISOString().slice(0,10)})});const d=await r.json();status.textContent=JSON.stringify(d,null,2)}catch{status.textContent='Outcome unconfirmed. Reopen read-only status; do not repeat.'}})})();""",media_type='application/javascript')
    @app.get('/api/recovery/cloudflare-runtime-preflight')
    def cloudflare_runtime_preflight_status():
        from hosted_cloudflare_image import runtime_preflight_status
        return runtime_preflight_status(reader)
    @app.post('/api/recovery/cloudflare-runtime-preflight')
    async def cloudflare_runtime_preflight(request:Request):
        from hosted_cloudflare_image import preflight_runtime_credential,Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:return await run_in_threadpool(preflight_runtime_credential,reader,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError,RuntimeError):raise HTTPException(409,'cf_runtime_preflight_unconfirmed') from None
    @app.get('/api/art/{chapter}/{version}/alternate/cloudflare-batch-status')
    def cloudflare_batch_status(chapter:int,version:str):
        from hosted_cloudflare_image import batch_status
        return guarded(batch_status,reader,chapter,version)
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/generate-cloudflare-batch',status_code=202)
    async def cloudflare_batch(chapter:int,version:str,scene:str,request:Request,background_tasks:BackgroundTasks):
        from hosted_cloudflare_image import start_batch,run_batch,Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:grant=await run_in_threadpool(start_batch,reader,chapter,version,scene,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_batch_held') from None
        background_tasks.add_task(run_batch,reader,grant)
        return {'state':'batch_authorized','total':grant['total'],'parallelism':grant.get('parallelism',1),'qa_required':True,'published':False}
    @app.get('/repair-cloudflare-simple/{chapter}/{version}/{scene}')
    def cf_simple_page(chapter:int,version:str,scene:str,request:Request):
        from hosted_cf_simple_pilot import enabled
        if not enabled(chapter,version,scene):raise HTTPException(404)
        info=guarded(context,reader,chapter,version,scene)[-1];csrf=html.escape(request.state.session['csrf'],quote=True);api=f'/api/art/{chapter}/{version}/alternate/{scene}/repair-cloudflare-simple'
        return HTMLResponse(f'<html><meta charset="utf-8"><title>Private simple-scene correction</title><link rel="stylesheet" href="/visual-review.css"><body><h1>Exact one-shot simple Cloudflare correction {html.escape(scene)}</h1><p>Only this reviewed simple scene; failed broader pilot stays failed. Until both representative simple scenes genuinely pass, no other simple requests. Each later scene requires its own current exact rejection and explicit authorization.</p><form id="simple-correction" data-endpoint="{api}" data-csrf="{csrf}"><input id="simple-file" type="file" accept=".json,application/json"><label><input id="simple-confirm" type="checkbox">I confirm this exact rejected simple scene and one separate corrective request only.</label><button id="simple-submit" disabled>Authorize one exact simple correction</button></form><pre id="simple-status" role="status"></pre></body><script src="/simple-correction.js" defer></script></html>')
    @app.get('/simple-correction.js')
    def cf_simple_js():
        return Response(r'''(()=>{'use strict';const $=id=>document.getElementById(id),f=$('simple-correction'),file=$('simple-file'),check=$('simple-confirm'),go=$('simple-submit'),out=$('simple-status');function update(){go.disabled=!file.files[0]||!check.checked}file.onchange=check.onchange=update;f.onsubmit=async e=>{e.preventDefault();if(go.disabled)return;go.disabled=true;file.disabled=check.disabled=true;try{if(file.files[0].size>8192)throw Error();const d=JSON.parse(await file.files[0].text());if(d.confirm!==true||d.simple_only!==true||!d.attestation)throw Error();const r=await fetch(f.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify(d)});out.textContent=JSON.stringify(await r.json(),null,2);if(r.ok)out.textContent+=' Wait for exact stored candidate and independent QA.';else out.textContent+=' Held. Verify actual readback before any further action.'}catch{out.textContent='Outcome unconfirmed or invalid; do not repeat blindly.'}}})();''',media_type='application/javascript')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/repair-cloudflare-simple',status_code=202)
    async def cf_simple_correction(chapter:int,version:str,scene:str,request:Request,background_tasks:BackgroundTasks):
        from hosted_cf_simple_pilot import enabled
        from hosted_cf_quality_repair import reserve,execute
        from hosted_cloudflare_image import Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>8192:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not enabled(chapter,version,scene) or not isinstance(body,dict) or set(body)!={'confirm','simple_only','attestation'} or body['confirm'] is not True or body['simple_only'] is not True:raise HTTPException(409,'cf_simple_pilot_held')
        try:reserved=await run_in_threadpool(reserve,reader,chapter,version,scene,body['attestation'],_simple=True)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_simple_pilot_held') from None
        background_tasks.add_task(execute,reserved)
        return {'state':'simple_correction_authorized','scene':scene,'attempt':1,'qa_required':True,'published':False,'bulk_unlocked':False}
    @app.get('/repair-cloudflare-simple-v3/{chapter}/{version}/{scene}')
    def cf_simple_view_page(chapter:int,version:str,scene:str,request:Request):
        from hosted_cf_simple_view_diagnostic import enabled
        if not enabled(chapter,version,scene):raise HTTPException(404)
        info=guarded(context,reader,chapter,version,scene)[-1];csrf=html.escape(request.state.session['csrf'],quote=True);api=f'/api/art/{chapter}/{version}/alternate/{scene}/repair-cloudflare-simple-v3'
        return HTMLResponse(f'<html><meta charset="utf-8"><title>Private V3 simple-view diagnostic</title><link rel="stylesheet" href="/visual-review.css"><body><h1>Exact one-shot V3 simple-view diagnostic {html.escape(scene)}</h1><p>Only scene 006 first. Scene 012 is held until exact fresh 006 approval. This uses a single reviewed neutral identity view per actor, not the whole contact sheet. Old failed V2 and 005 receipts remain unchanged; no bulk grant.</p><form id="simple-view" data-endpoint="{api}" data-csrf="{csrf}"><input id="simple-view-file" type="file" accept=".json,application/json"><label><input id="simple-view-confirm" type="checkbox">I confirm this exact current original reject and one separately scoped V3 diagnostic request only.</label><button id="simple-view-submit" disabled>Authorize one exact V3 diagnostic</button></form><pre id="simple-view-status" role="status"></pre></body><script src="/simple-view-diagnostic.js" defer></script></html>')
    @app.get('/simple-view-diagnostic.js')
    def cf_simple_view_js():
        return Response(r'''(()=>{'use strict';const $=id=>document.getElementById(id),f=$('simple-view'),file=$('simple-view-file'),check=$('simple-view-confirm'),go=$('simple-view-submit'),out=$('simple-view-status');function update(){go.disabled=!file.files[0]||!check.checked}file.onchange=check.onchange=update;f.onsubmit=async e=>{e.preventDefault();if(go.disabled)return;go.disabled=true;file.disabled=check.disabled=true;try{if(file.files[0].size>8192)throw Error();const d=JSON.parse(await file.files[0].text());if(d.confirm!==true||d.diagnostic_only!==true||!d.attestation)throw Error();const r=await fetch(f.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify(d)});out.textContent=JSON.stringify(await r.json(),null,2);if(r.ok)out.textContent+=' Wait for exact stored candidate and independent QA.';else out.textContent+=' Held. Verify actual readback before any further action.'}catch{out.textContent='Outcome unconfirmed or invalid; do not repeat blindly.'}}})();''',media_type='application/javascript')
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/repair-cloudflare-simple-v3',status_code=202)
    async def cf_simple_view_correction(chapter:int,version:str,scene:str,request:Request,background_tasks:BackgroundTasks):
        from hosted_cf_simple_view_diagnostic import enabled
        from hosted_cf_quality_repair import reserve,execute
        from hosted_cloudflare_image import Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>8192:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not enabled(chapter,version,scene) or not isinstance(body,dict) or set(body)!={'confirm','diagnostic_only','attestation'} or body['confirm'] is not True or body['diagnostic_only'] is not True:raise HTTPException(409,'cf_simple_view_diagnostic_held')
        try:reserved=await run_in_threadpool(reserve,reader,chapter,version,scene,body['attestation'],_simple_view=True)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_simple_view_diagnostic_held') from None
        background_tasks.add_task(execute,reserved)
        return {'state':'simple_view_diagnostic_authorized','scene':scene,'attempt':1,'qa_required':True,'published':False,'bulk_unlocked':False}
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/repair-cloudflare',status_code=202)
    async def cloudflare_repair(chapter:int,version:str,scene:str,request:Request,background_tasks:BackgroundTasks):
        from hosted_cloudflare_image import reserve_repair,execute_repair,Held
        if 298<=chapter<=302:
            from hosted_cf_quality_repair import reserve as reserve_repair,execute as execute_repair
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:reserved=await run_in_threadpool(reserve_repair,reader,chapter,version,scene,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_repair_held') from None
        background_tasks.add_task(execute_repair,reserved)
        return {'state':'repair_authorized','scene':scene,'attempt':reserved['repair_attempt'],'qa_required':True,'published':False}
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/generate-cloudflare')
    async def cloudflare_candidate(chapter:int,version:str,scene:str,request:Request):
        from hosted_cloudflare_image import generate_scene,Held
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        try:return await run_in_threadpool(generate_scene,reader,chapter,version,scene,body)
        except Held as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,KeyError,TypeError,OSError):raise HTTPException(409,'cf_generation_held') from None
    @app.post('/api/art/{chapter}/{version}/alternate/{scene}/candidate')
    async def candidate(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>17*1024*1024:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        origin=body.get('provenance')
        if chapter==298 and isinstance(origin,dict) and (origin.get('provider')=='OpenAI ChatGPT' or origin.get('model')=='imagegen'):
            try:native_preflight_origin(origin)
            except NativeProvenanceInvalid:raise HTTPException(409,'native_provenance_invalid') from None
        return await run_in_threadpool(guarded,upload,reader,chapter,version,scene,body)
