"""Owner-only actual visual review. Candidate, plan and final cues are independently
read back; an explicit individual review receipt is required for EVERY scene.
No provider, generation, synthetic approval or public artwork path."""
import io,json,re,tempfile,time,zipfile,threading,html,base64
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, Response, JSONResponse
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError,parse_final_cues,validate_manifest,MAX_CUE_BYTES
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest,verify_bundle,scene_request
from services.private_archive import ArchiveError
from hosted_catalog import encode,MetadataReadChanged,MetadataPreconditionConflict

CHECKS=('identity','composition','action','anatomy','continuity','source_alignment')

def selected_row(reader,ch,v):
    if type(ch) is not int or not 1<=ch<=999999 or not re.fullmatch('[0-9a-f]{32}',v):raise ArtError('Invalid review target')
    broker=reader.broker
    if not broker or not broker.art_queue or not broker.visual_worker:raise ArtError('Visual review unavailable')
    q=broker.art_queue;worker=broker.visual_worker
    center=reader.archive.center()
    if type(center) is not int or not center<=ch<=center+7:raise ArtError('Review focus changed')
    current=reader.store.catalog()['chapters'].get(str(ch),{})
    if current.get('version')!=v or current.get('archive',{}).get('state')!='verified':raise ArtError('Audio edition unavailable')
    row=q.ledger.read()[0].get('art_jobs',{}).get(f'{ch}:{v}')
    if not row or not q.eligible(row) or row.get('state')!='review_required' or row.get('phase')!='awaiting_visual_QA' or not row.get('semantic_bound') or row.get('done')!=row.get('total') or not row.get('total') or row.get('qa_publish_claim'):
        raise ArtError('No complete unclaimed candidate set')
    return center,q,worker,row,current

def signature(row):
    payload={k:row[k] for k in ('job','chapter','version','cue_hash','art_revision','scenes','candidate_plan_hash','candidate_batches')}
    if row.get('alternate_intake'):payload['alternate_intake']=row['alternate_intake']
    if row.get('candidate_repairs'):payload['candidate_repairs']=row['candidate_repairs']
    return digest(canonical(payload))

def snapshot(reader,ch,v,*,write_to=None,image_name=None):
    center,q,worker,row,current=selected_row(reader,ch,v)
    inputs=worker.inputs
    # NEVER call prepare here: that routine can request a provider.
    index=inputs.read('visual-inputs-v1',inputs.index)
    oid=index.get('plans',{}).get(f'{ch}:{v}')
    if index.get('schema')!=1 or not oid:raise ArtError('Approved plan missing')
    plan=inputs.read('visual-plan-v1',oid)
    expected={'approved':True,'chapter':ch,'version':v,'cue_hash':row['cue_hash'],'art_revision':row['art_revision']}
    if any(plan.get(k)!=value for k,value in expected.items()):raise ArtError('Approved plan changed')
    reader.prepare(ch,current)
    with reader.archive.lease(ch,v) as folder:
        with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
    if digest(blob)!=row['cue_hash']:raise ArtError('Final cue revision changed')
    cues=parse_final_cues(blob); raw=json.loads(blob)
    specs=semantic_scenes([c['id'] for c in cues],plan['beats'])
    timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in specs]
    if timings!=row['scenes']:raise ArtError('Candidate scene coverage changed')
    refs={}
    for s in specs:
        for it in s['characters']:
            name=it['id']
            if name not in refs:refs[name]=inputs._reference(name,index['refs'].get(name,{}))
    ih=digest(canonical({'plan':plan,'references':{k:digest(b) for k,b in refs.items()}}))
    alternate=row.get('alternate_intake')
    from hosted_alt_candidate import plan_hash,request_for,verify_alternate,MODE
    ph=plan_hash(ih) if alternate else digest(canonical({'inputs':ih,'model':worker.model}))
    if alternate and (alternate.get('source')!=MODE or alternate.get('plan_hash')!=ph):raise ArtError('Alternate provenance mismatch')
    if ph!=row.get('candidate_plan_hash'):raise ArtError('Exact candidate plan or reference revision changed')
    covered=0; records=[]; images={}; seen=set(); repairs=row.get('candidate_repairs',{})
    if not set(repairs).issubset({s['id'] for s in specs}):raise ArtError('Unknown repaired scene')
    for r in row.get('candidate_batches',[]):
        start,end=r['start'],r['end']
        if type(start) is not int or type(end) is not int or start!=covered or not start<end<=len(specs) or r['plan_hash']!=ph:raise ArtError('Incomplete candidate receipt coverage')
        request=request_for(specs[start],ph,start,r['origin'],0) if alternate else {'model':worker.model,'start':start,'end':end,'scenes':specs[start:end]}
        if alternate and (r.get('source')!=MODE or end!=start+1 or r.get('repair_attempt')!=0):raise ArtError('Invalid alternate single-scene coverage')
        if digest(canonical(request))!=r['request_hash']:raise ArtError('Candidate request changed')
        bundle=worker.storage.read(row,r)
        if alternate:verify_alternate(bundle,request,r)
        else:verify_bundle(bundle,request)
        with zipfile.ZipFile(io.BytesIO(bundle)) as z:
            for spec in specs[start:end]:
                name=spec['id'];b=z.read(name+'.webp')
                if name in repairs:
                    e=repairs[name];r2=e['receipt'];i=next(j for j,x in enumerate(specs) if x['id']==name)
                    req2=request_for(spec,ph,i,r2['origin'],e['attempt']) if alternate else scene_request(worker.model,specs,i,i+1,e['attempt'])
                    if r2['start']!=i or r2['end']!=i+1 or r2['plan_hash']!=ph or digest(canonical(req2))!=r2['request_hash']:raise ArtError('Repaired candidate request changed')
                    b2=worker.storage.read(row,r2)
                    if alternate:
                        if r2.get('source')!=MODE or r2.get('repair_attempt')!=e['attempt']:raise ArtError('Alternate repair provenance mismatch')
                        verify_alternate(b2,req2,r2)
                    else:verify_bundle(b2,req2)
                    with zipfile.ZipFile(io.BytesIO(b2)) as replacement:b=replacement.read(name+'.webp')
                h=digest(b)
                if h in seen:raise ArtError('Duplicate candidate illustration')
                seen.add(h)
                records.append({'id':name,'first_cue':spec['first_cue'],'last_cue':spec['last_cue'],'image':{'mime':'image/webp','sha256':h,'bytes':len(b),'width':1344,'height':768}})
                if write_to is not None:(write_to/(name+'.webp')).write_bytes(b)
                elif image_name==name:images[name]=b
        covered=end
    if covered!=len(specs) or covered!=row['total']:raise ArtError('Incomplete candidate set')
    manifest={'schema':1,'chapter':ch,'audio_version':v,'art_revision':row['art_revision'],'final_cues_sha256':row['cue_hash'],'approved':True,'scenes':records}
    verified=validate_manifest(manifest,ch,v,blob)
    details=[]; pos={c['id']:i for i,c in enumerate(cues)}
    for scene,spec in zip(verified['scenes'],specs):
        lo,hi=pos[scene['first_cue']],pos[scene['last_cue']]
        details.append({**scene,'prompt':spec['prompt'],'characters':spec['characters'],'evidence':[{'cue':cues[i], 'text':raw[i].get('text',''),'speaker':raw[i].get('speaker',''),'semantic':{k:plan['beats'][i][k] for k in ('location','cast','action','memory','emotion')}} for i in range(lo,hi+1)]})
    if alternate:
        for i,detail in enumerate(details):
            origin=repairs.get(detail['id'],{}).get('receipt',row['candidate_batches'][i]);detail['generation_provenance']=origin['origin']
    return center,q,row,signature(row),manifest,details,blob,refs,images

def selected_candidate_receipt(row,scene):
    if not row.get('alternate_intake') or not isinstance(scene,str):raise ArtError('Not an alternate candidate')
    if row.get('repair_pending',{}).get(scene) or row.get('candidate_upload',{}).get('scene')==scene:raise ArtError('Selected scene revision is not committed')
    pos=next((i for i,s in enumerate(row['scenes']) if s['id']==scene),None)
    if pos is None:raise ArtError('Unknown selected scene')
    found=[r for r in row.get('candidate_batches',[]) if r['start']==pos]
    if len(found)!=1 or found[0]['end']!=pos+1:raise ArtError('Selected scene is not uniquely checkpointed')
    repair=row.get('candidate_repairs',{}).get(scene)
    return pos,repair['receipt'] if repair else found[0],repair['attempt'] if repair else 0

def scene_fingerprint(row,scene):
    pos,r,attempt=selected_candidate_receipt(row,scene)
    return digest(canonical({'schema':'exact_scene_qa_v1','job':row['job'],'chapter':row['chapter'],'version':row['version'],'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'candidate_plan_hash':row['candidate_plan_hash'],'scene':row['scenes'][pos],'candidate_receipt':r,'repair_attempt':attempt}))

def partial_snapshot(reader,ch,v,scene):
    # Use fresh exact registry/plan/archive and selected PNG verification. Batch cache is scoped to this
    # read only, never shared with provider writes or a different page/revision.
    from hosted_alt_candidate import context,AlternateContextCache
    prepared=context(reader,ch,v,scene,cache=AlternateContextCache())
    return _partial_snapshot_prepared(ch,v,scene,prepared)

def _partial_snapshot_prepared(ch,v,scene,prepared):
    # Private internal snapshot only; callers cannot supply a prepared context.
    from hosted_alt_candidate import request_for,verify_alternate,MODE
    q,w,row,center,specs,timings,refs,info=prepared
    if not row.get('alternate_intake') or not row.get('semantic_bound') or row.get('scenes')!=timings or row.get('qa_publish_claim'):raise ArtError('Selected candidate unavailable')
    owner=row.get('owner_plan_import')
    if (ch==296 or owner is not None) and (not owner or owner.get('state')!='complete' or owner.get('scene_review_policy')!='all_grounded_scene_changes_v1'):raise ArtError('Owner grounding receipt incomplete')
    pos,r,attempt=selected_candidate_receipt(row,scene)
    req=request_for(specs[pos],row['candidate_plan_hash'],pos,r['origin'],attempt)
    if r['start']!=pos or r['end']!=pos+1 or r['plan_hash']!=row['candidate_plan_hash'] or r.get('source')!=MODE or r.get('repair_attempt')!=attempt or r['request_hash']!=digest(canonical(req)):raise ArtError('Exact scene candidate receipt mismatch')
    b=verify_alternate(w.storage.read(row,r),req,r)
    fp=scene_fingerprint(row,scene)
    detail={'id':scene,'image':{'sha256':digest(b),'bytes':len(b),'width':1344,'height':768,'mime':'image/webp'},'scene':specs[pos],'evidence':info['evidence'],'reference_hashes':info['identity']['references'],'generation_provenance':r['origin'],'registry_sha256':info['registry_sha256']}
    return center,q,row,fp,detail,refs,b

class ReviewOutcome(ArtError):
    """Fixed non-sensitive outcome categories. No raw storage or provider errors."""
    STATES={'not_accepted','check_receipt','unconfirmed'}
    CATEGORIES={'candidate_unavailable','candidate_changed','invalid_review_attestation','invalid_review_checks_or_note','receipt_already_exists','metadata_read_changed','metadata_conflict_no_write','metadata_write_unconfirmed','metadata_readback_unconfirmed','reference_registry_changed'}
    def __init__(self,state,category):
        if state not in self.STATES or category not in self.CATEGORIES:raise ValueError('Invalid fixed review outcome')
        self.state=state;self.category=category;super().__init__(category)

def mutate_exact_review(q,op,verify):
    """Retry only known before-write read drift or formal CAS 412, never uncertain writes.
    The only successful outcome is a fresh encrypted readback of this exact scene receipt.
    """
    ledger=q.ledger
    with ledger.lock:
        for attempt in range(2):
            try:
                doc,tag=ledger.read()
                changed,result=op(doc)
                if not changed:raise ReviewOutcome('check_receipt','receipt_already_exists')
                data=encode('jobs',doc,ledger.key)
            except MetadataReadChanged:
                if attempt==0:continue
                raise ReviewOutcome('not_accepted','metadata_read_changed') from None
            except ReviewOutcome:raise
            except (ArchiveError,ArtError,KeyError,TypeError,ValueError,OSError):
                raise ReviewOutcome('not_accepted','candidate_unavailable') from None
            try:ledger.transport.replace(ledger.id,data,tag)
            except MetadataPreconditionConflict:
                # HTTP 412 formally means the conditional write was rejected. Fresh op rechecks exact scene.
                if attempt==0:continue
                raise ReviewOutcome('not_accepted','metadata_conflict_no_write') from None
            except Exception:
                raise ReviewOutcome('unconfirmed','metadata_write_unconfirmed') from None
            # No retry here, even on read drift. Read exact committed receipt independently later if uncertain.
            try:
                actual,_=ledger.read()
                if not verify(actual):raise ReviewOutcome('unconfirmed','metadata_readback_unconfirmed')
            except Exception:
                raise ReviewOutcome('unconfirmed','metadata_readback_unconfirmed') from None
            return result
    raise ReviewOutcome('not_accepted','metadata_conflict_no_write')

def review_partial(reader,ch,v,scene,body):
    for attempt in range(2):
        try:
            center,q,row,fp,detail,refs,b=partial_snapshot(reader,ch,v,scene)
            break
        except MetadataReadChanged:
            if attempt==0:continue
            raise ReviewOutcome('not_accepted','metadata_read_changed') from None
        except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError):
            raise ReviewOutcome('not_accepted','candidate_unavailable') from None
    rec=receipt(row,fp,detail,body);rec['scope']='exact_scene_qa_v1'
    def op(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        from hosted_native_fallback import MODE as NATIVE_MODE
        from hosted_native_complex_fallback import MODE as COMPLEX_MODE
        from hosted_native_intake_batch import MODE as BATCH_MODE
        if (doc.get('forward_plan_stage') or {}).get('kind') in (NATIVE_MODE,COMPLEX_MODE,BATCH_MODE):raise ArtError('Exact native fallback metadata stage active')
        if reader.archive.center()!=center or reader.store.catalog()['chapters'].get(str(ch),{}).get('version')!=v or not current or current.get('state') not in ('queued','review_required') or current.get('qa_publish_claim') or scene_fingerprint(current,scene)!=fp:raise ReviewOutcome('not_accepted','candidate_changed')
        inputs=reader.broker.visual_worker.inputs
        if digest(canonical(inputs.read('visual-inputs-v1',inputs.index)))!=detail['registry_sha256']:raise ReviewOutcome('not_accepted','reference_registry_changed')
        entries=current.setdefault('qa_scene_receipts',{})
        if scene in entries:raise ReviewOutcome('check_receipt','receipt_already_exists')
        entries[scene]=rec
        return True,{'state':'recorded','scene':scene,'decision':rec['decision'],'candidate':fp,'image_sha256':rec['image_sha256'],'receipt_sha256':digest(canonical(rec)),'publication':False}
    def verify(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        return bool(current and scene_fingerprint(current,scene)==fp and current.get('qa_scene_receipts',{}).get(scene)==rec)
    return mutate_exact_review(q,op,verify)

def authoritative_scene_receipt(row,fp,detail):
    """Fresh selected candidate and encrypted ledger readback; absence never implies approval."""
    scene=detail['id'];image=detail['image']['sha256']
    current=row.get('qa_scene_receipts',{}).get(scene)
    result={'state':'not_recorded','scene':scene,'candidate':fp,'image_sha256':image,'published':False,'full_candidate':signature(row),'registry_sha256':detail['registry_sha256']}
    if current is None:return result
    exact=current.get('candidate')==fp if current.get('scope')=='exact_scene_qa_v1' else current.get('candidate') in [signature(row)]+row.get('qa_prior_candidate_signatures',[])
    if not exact or current.get('scene')!=scene or current.get('image_sha256')!=image or current.get('decision') not in ('approve','reject'):raise ArtError('Stored review receipt does not match exact candidate')
    checks=current.get('checks')
    if not isinstance(checks,list) or any(not isinstance(x,str) for x in checks) or len(set(checks))!=len(checks) or not set(checks).issubset(CHECKS) or current['decision']=='approve' and set(checks)!=set(CHECKS) or not isinstance(current.get('note'),str) or not 3<=len(current['note'].strip())<=500:raise ArtError('Stored exact review receipt malformed')
    result.update(state='recorded',receipt=current,receipt_sha256=digest(canonical(current)),corrections=len(row.get('qa_review_corrections',{}).get(scene,[])))
    return result

def reopen_partial(reader,ch,v,scene,body):
    """Explicit later actual defect supersedes an earlier approval, preserving immutable history."""
    if set(body)!={'candidate','scene','image_sha256','reason','confirm'} or body['confirm'] is not True or body['scene']!=scene or not isinstance(body['reason'],str) or not 12<=len(body['reason'].strip())<=500:raise ArtError('Specific independently inspected defect and explicit confirmation required')
    center,q,row,fp,detail,refs,b=partial_snapshot(reader,ch,v,scene)
    if body['candidate']!=fp or body['image_sha256']!=detail['image']['sha256']:raise ArtError('Exact selected candidate changed')
    old=row.get('qa_scene_receipts',{}).get(scene)
    if not old or old.get('decision')!='approve' or old.get('scene')!=scene or old.get('image_sha256')!=detail['image']['sha256']:raise ArtError('No approved exact scene receipt to supersede')
    if old.get('scope')=='exact_scene_qa_v1' and old.get('candidate')!=fp:raise ArtError('Prior approval revision changed')
    new={'candidate':fp,'scope':'exact_scene_qa_v1','scene':scene,'image_sha256':detail['image']['sha256'],'decision':'reject','checks':[],'note':body['reason'].strip(),'reviewed_at':time.time(),'supersedes_sha256':digest(canonical(old))}
    def op(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        from hosted_native_fallback import MODE as NATIVE_MODE
        from hosted_native_complex_fallback import MODE as COMPLEX_MODE
        from hosted_native_intake_batch import MODE as BATCH_MODE
        if (doc.get('forward_plan_stage') or {}).get('kind') in (NATIVE_MODE,COMPLEX_MODE,BATCH_MODE):raise ArtError('Exact native fallback metadata stage active')
        if reader.archive.center()!=center or reader.store.catalog()['chapters'].get(str(ch),{}).get('version')!=v or not current or current.get('state') not in ('queued','review_required') or current.get('qa_publish_claim') or scene_fingerprint(current,scene)!=fp:raise ArtError('Selected scene revision changed')
        inputs=reader.broker.visual_worker.inputs
        if digest(canonical(inputs.read('visual-inputs-v1',inputs.index)))!=detail['registry_sha256']:raise ArtError('Selected reference registry changed')
        entries=current.get('qa_scene_receipts',{})
        if entries.get(scene)!=old:raise ArtError('Prior approval decision changed')
        history=current.setdefault('qa_review_corrections',{}).setdefault(scene,[])
        if any(entry['superseded_sha256']==new['supersedes_sha256'] for entry in history):raise ArtError('Prior review already superseded')
        history.append({'superseded_sha256':new['supersedes_sha256'],'prior_receipt':old,'replacement_receipt':new,'recorded_at':time.time()})
        entries[scene]=new
        return True,{'state':'review_reopened_rejected','scene':scene,'publication':False,'repair_queued':False}
    return q.ledger.mutate(op)

def receipt(row,fingerprint,scene,body):
    if set(body)!={'candidate','scene','image_sha256','decision','checks','note'} or body['candidate']!=fingerprint or body['scene']!=scene['id'] or body['image_sha256']!=scene['image']['sha256']:raise ReviewOutcome('not_accepted','invalid_review_attestation')
    decision=body['decision']; checks=body['checks']; note=body['note']
    if decision not in ('approve','reject') or not isinstance(checks,list) or any(not isinstance(k,str) for k in checks) or len(checks)!=len(set(checks)) or not set(checks).issubset(CHECKS) or decision=='approve' and set(checks)!=set(CHECKS) or not isinstance(note,str) or not 3<=len(note.strip())<=500:raise ReviewOutcome('not_accepted','invalid_review_checks_or_note')
    return {'candidate':fingerprint,'scene':scene['id'],'image_sha256':body['image_sha256'],'decision':decision,'checks':sorted(checks),'note':note.strip(),'reviewed_at':time.time()}

def review_one(reader,ch,v,body):
    center,q,row,fp,manifest,detail,blob,refs,images=snapshot(reader,ch,v)
    scene=next((s for s in detail if s['id']==body.get('scene')),None)
    if scene is None:raise ArtError('Unknown review scene')
    rec=receipt(row,fp,scene,body)
    def op(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if reader.archive.center()!=center or not current or current.get('state')!='review_required' or current.get('qa_publish_claim') or signature(current)!=fp:raise ArtError('Review set changed')
        entries=current.setdefault('qa_scene_receipts',{})
        if scene['id'] in entries:raise ArtError('Scene review decision is immutable')
        entries[scene['id']]=rec
        return True,{'state':'recorded','scene':scene['id'],'decision':rec['decision']}
    return q.ledger.mutate(op)

def manual_repair_metadata(row,specs):
    """Validate complete alternate candidate receipt metadata, not visual QA.

    Unselected bundles have already been encrypted-readback checkpointed by
    upload(). Their exact request/coverage and object identities are checked
    here without downloading them again. Full publication still independently
    decrypts EVERY artifact, detects visual duplicates and validates all QA.
    """
    from hosted_alt_candidate import request_for,MODE
    from services.private_archive import _id
    total=row.get('total');batches=row.get('candidate_batches');repairs=row.get('candidate_repairs',{})
    if type(total) is not int or not 1<=total<=120 or row.get('state')!='review_required' or row.get('phase')!='awaiting_visual_QA' or row.get('done')!=total or row.get('semantic_bound') is not True or row.get('qa_publish_claim') or row.get('candidate_upload') or row.get('repair_pending') or row.get('claim') or not isinstance(batches,list) or len(batches)!=total or len(specs)!=total or not isinstance(repairs,dict):raise ArtError('Complete idle reviewed candidate metadata required')
    if row.get('scenes')!=[{k:spec[k] for k in ('id','first_cue','last_cue')} for spec in specs] or len({a['id'] for a in specs})!=total or not set(repairs).issubset({a['id'] for a in specs}):raise ArtError('Exact metadata scene coverage changed')
    ph=row.get('candidate_plan_hash');alt=row.get('alternate_intake',{});seen=set();h64=lambda x:isinstance(x,str) and bool(re.fullmatch('[0-9a-f]{64}',x))
    if not h64(ph) or alt.get('source')!=MODE or alt.get('plan_hash')!=ph:raise ArtError('Exact alternate plan changed')
    def check(r,pos,attempt):
        if not isinstance(r,dict) or type(r.get('start')) is not int or type(r.get('end')) is not int or r['start']!=pos or r['end']!=pos+1 or r.get('plan_hash')!=ph or r.get('source')!=MODE or type(r.get('repair_attempt')) is not int or r['repair_attempt']!=attempt or not all(h64(r.get(k)) for k in ('sha256','original_png_sha256','request_hash')) or type(r.get('bytes')) is not int or not 0<r['bytes']<=16*1024*1024:raise ArtError('Invalid committed candidate metadata')
        oid=_id(r.get('id'))
        if oid in seen:raise ArtError('Duplicate committed candidate object identity')
        seen.add(oid)
        if digest(canonical(request_for(specs[pos],ph,pos,r['origin'],attempt)))!=r['request_hash']:raise ArtError('Candidate request metadata changed')
    for pos,r in enumerate(batches):
        check(r,pos,0)
        repair=repairs.get(specs[pos]['id'])
        if repair is not None:
            if not isinstance(repair,dict) or type(repair.get('attempt')) is not int or not 1<=repair['attempt']<=5:raise ArtError('Invalid repaired candidate metadata')
            check(repair.get('receipt'),pos,repair['attempt'])
    return signature(row)

MAX_BATCH_REVIEW_BYTES=128*1024

def batch_review_metadata(reader,ch,v):
    """Read-only exact ledger identities, never claim visual inspection."""
    center,q,w,row,current=selected_row(reader,ch,v)
    if not row.get('alternate_intake') or row.get('candidate_upload') or row.get('repair_pending') or row.get('claim'):raise ArtError('Exact complete alternate candidate set required')
    registry=digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))
    out=[]
    for scene in row['scenes']:
        name=scene['id'];fp=scene_fingerprint(row,name);old=row.get('qa_scene_receipts',{}).get(name)
        out.append({'scene':name,'candidate':fp,'receipt_state':'recorded' if old else 'not_recorded',**({'decision':old['decision'],'image_sha256':old['image_sha256'],'receipt_sha256':digest(canonical(old))} if old else {})})
    return {'state':'metadata_only','chapter':ch,'version':v,'full_candidate':signature(row),'registry_sha256':registry,'checks':CHECKS,'scenes':out,'publication':False}

def review_exact_batch(reader,ch,v,body):
    """Record genuine individually inspected alternate candidates in one CAS.
    Read exact registry/plan/audio and all approved references once; decrypt
    every *selected* current image independently. Structural full coverage
    remains checked and publication still decrypts all scenes and detects
    duplicates. No render, repair, publication, or partial batch writes.
    """
    keys={'confirm','full_candidate','registry_sha256','decisions'}
    h64=lambda x:isinstance(x,str) and bool(re.fullmatch('[0-9a-f]{64}',x))
    if not isinstance(body,dict) or set(body)!=keys or body['confirm'] is not True or not h64(body['full_candidate']) or not h64(body['registry_sha256']) or not isinstance(body['decisions'],list) or not 1<=len(body['decisions'])<=120:raise ReviewOutcome('not_accepted','invalid_review_attestation')
    decisions=body['decisions'];names=[]
    for item in decisions:
        if not isinstance(item,dict) or set(item)!={'candidate','scene','image_sha256','decision','checks','note'} or not isinstance(item['scene'],str) or not re.fullmatch('scene-[0-9]{3}',item['scene']) or not h64(item['candidate']) or not h64(item['image_sha256']) or item['scene'] in names or not isinstance(item['note'],str) or len(item['note'].strip())<12:raise ReviewOutcome('not_accepted','invalid_review_attestation')
        names.append(item['scene'])
    from hosted_alt_candidate import context,request_for,verify_alternate
    # One fresh immutable context validates all original reference bytes.
    # No provider or public artwork operation; context reads existing source,
    # exact archive cues, original refs and candidate plan.
    for attempt in range(2):
        try:
            archive=reader.store.catalog()['chapters'].get(str(ch),{})
            archive_fp=digest(canonical(archive['archive']))
            q,w,row,center,specs,timings,_,info=context(reader,ch,v,names[0])
            full=manual_repair_metadata(row,specs)
            if full!=body['full_candidate'] or info['registry_sha256']!=body['registry_sha256'] or any(n in row.get('qa_scene_receipts',{}) for n in names):raise ReviewOutcome('not_accepted','candidate_changed')
            if digest(canonical(reader.store.catalog()['chapters'][str(ch)]['archive']))!=archive_fp:raise ReviewOutcome('not_accepted','candidate_changed')
            records={};seen=set()
            for item in decisions:
                name=item['scene'];pos,prior,rep=selected_candidate_receipt(row,name);fp=scene_fingerprint(row,name)
                if fp!=item['candidate']:raise ReviewOutcome('not_accepted','candidate_changed')
                req=request_for(specs[pos],row['candidate_plan_hash'],pos,prior['origin'],rep)
                b=verify_alternate(w.storage.read(row,prior),req,prior)
                sha=digest(b)
                if sha!=item['image_sha256'] or sha in seen:raise ReviewOutcome('not_accepted','candidate_changed')
                seen.add(sha);r=receipt(row,fp,{'id':name,'image':{'sha256':sha}},item);r['scope']='exact_scene_qa_v1';records[name]=r
            break
        except MetadataReadChanged:
            if attempt==0:continue
            raise ReviewOutcome('not_accepted','metadata_read_changed') from None
        except ReviewOutcome:raise
        except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError):raise ReviewOutcome('not_accepted','candidate_unavailable') from None
    def op(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}');cat=reader.store.catalog()['chapters'].get(str(ch),{})
        if reader.archive.center()!=center or cat.get('version')!=v or cat.get('archive',{}).get('state')!='verified' or digest(canonical(cat['archive']))!=archive_fp or not current or not q.eligible(current) or q.already_approved(ch,v) or manual_repair_metadata(current,specs)!=full or any(n in current.get('qa_scene_receipts',{}) or scene_fingerprint(current,n)!=records[n]['candidate'] for n in names):raise ReviewOutcome('not_accepted','candidate_changed')
        if digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=body['registry_sha256']:raise ReviewOutcome('not_accepted','reference_registry_changed')
        entries=current.setdefault('qa_scene_receipts',{});entries.update(records)
        return True,{'state':'batch_recorded','recorded_count':len(records),'full_candidate':full,'receipts':[{'scene':n,'candidate':r['candidate'],'image_sha256':r['image_sha256'],'decision':r['decision'],'receipt_sha256':digest(canonical(r))} for n,r in records.items()],'publication':False,'provider_called':False,'repair_queued':False}
    def verify(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
        return bool(current and signature(current)==full and all(current.get('qa_scene_receipts',{}).get(n)==r and scene_fingerprint(current,n)==r['candidate'] for n,r in records.items()))
    return mutate_exact_review(q,op,verify)

def manual_repair_idle(doc):
    """A provider denial remains held; never race any active/uncertain work."""
    from hosted_alt_candidate import cloudflare_intake_guard
    usage=doc.get('cloudflare_image_usage',{});jobs=doc.get('art_jobs',{})
    if not isinstance(usage,dict) or not isinstance(jobs,dict) or not isinstance(usage.get('batch',{}),dict) or not isinstance(usage.get('attempts',{}),dict):raise ArtError('Provider ledger unavailable')
    cloudflare_intake_guard(doc,296,'',{},'',None)
    if usage.get('batch') and usage['batch'].get('status') not in ('paused','complete'):raise ArtError('Unresolved provider batch')
    settled_failure_codes=('cf_provider_denied','cf_provider_invalid_token','cf_provider_rate_limited','cf_provider_unavailable','cf_dispatch_stopped_before_request')
    if usage.get('hold') and (not isinstance(usage['hold'],dict) or usage['hold'].get('code') not in settled_failure_codes):raise ArtError('Unresolved provider hold')
    if any(not isinstance(a,dict) or a.get('status') not in ('complete','failed') or a.get('status')=='failed' and a.get('code') not in settled_failure_codes for a in usage.get('attempts',{}).values()):raise ArtError('Unresolved provider attempt')
    if not isinstance(doc.get('jobs'),dict) or any(not isinstance(r,dict) or r.get('state')=='running' for r in doc['jobs'].values()) or any(not isinstance(r,dict) or r.get('state')=='running' or r.get('candidate_upload') or r.get('repair_pending') or r.get('qa_publish_claim') and r.get('state')!='complete' for r in jobs.values()):raise ArtError('Other active or ambiguous work')
    # `cloudflare_intake_guard` checks all reserved running routes and forward
    # metadata fence without clearing any existing provider/GPU hold.
    return True

def manual_repair_rejected(reader,ch,v,scene,body,*,_complex=False):
    """One owner-confirmed native/manual replacement only; no provider call.

    The existing full-set repair/publish paths remain unchanged. This fast
    path reads back the one actual rejected scene and exact current reference
    bytes, and validates the complete committed candidate metadata at CAS.
    """
    keys={'confirm','candidate','full_candidate','image_sha256','review_sha256','registry_sha256'}
    if ch not in (296,298) or not isinstance(body,dict) or set(body)!=keys or body['confirm'] is not True or any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{64}',body[k]) for k in keys-{'confirm'}):raise ReviewOutcome('not_accepted','invalid_review_attestation')
    from hosted_alt_candidate import context,AlternateContextCache
    from hosted_native_fallback import MODE as NATIVE_MODE,proof as native_proof
    from hosted_native_complex_fallback import MODE as COMPLEX_MODE,proof as complex_proof
    if _complex and ch!=298:raise ReviewOutcome('not_accepted','invalid_review_attestation')
    from hosted_gpu_hold import gpu_hold
    for attempt_read in range(2):
        try:
            cache=AlternateContextCache();prepared=context(reader,ch,v,scene,cache=cache);q,w,row,center,specs,timings,refs,info=prepared
            _,_,_,fp,detail,_,_=_partial_snapshot_prepared(ch,v,scene,prepared)
            full=manual_repair_metadata(row,specs);receipt_info=authoritative_scene_receipt(row,fp,detail);old=receipt_info.get('receipt')
            doc,_=q.ledger.read();manual_repair_idle(doc)
            current_archive=reader.store.catalog()['chapters'].get(str(ch),{})
            if current_archive.get('version')!=v or current_archive.get('archive',{}).get('state')!='verified':raise ArtError('Audio archive unavailable')
            archive_fp=digest(canonical(current_archive['archive']))
            if not cache.scope or cache.scope[-1]!=archive_fp:raise ArtError('Exact archive revision changed after scene readback')
            if body['candidate']!=fp or body['full_candidate']!=full or body['image_sha256']!=detail['image']['sha256'] or body['registry_sha256']!=detail['registry_sha256'] or not old or old.get('decision')!='reject' or digest(canonical(old))!=body['review_sha256']:raise ReviewOutcome('not_accepted','candidate_changed')
            pos,prior_receipt,prior_attempt=selected_candidate_receipt(row,scene);attempt=prior_attempt+1
            native=None
            if ch==298:
                native=complex_proof(doc,ch,v,row,scene,specs=specs,w=w,info=info) if _complex else native_proof(doc,ch,v,row,scene)
                if not native or prior_attempt!=(0 if _complex else 1) or old.get('scope')!='exact_scene_qa_v1' or len(old.get('note','').strip())<12 or native['registry_sha256']!=detail['registry_sha256']:raise ArtError('Exact genuinely rejected authorized Cloudflare candidate required')
            if not 1<=attempt<=5:raise ArtError('Scene repair bound reached')
            break
        except MetadataReadChanged:
            if attempt_read==0:continue
            raise ReviewOutcome('not_accepted','metadata_read_changed') from None
        except ReviewOutcome:raise
        except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError):raise ReviewOutcome('not_accepted','candidate_unavailable') from None
    stamp=time.time();previous=row.get('candidate_repairs',{}).get(scene)
    queued={'mode':'exact_scene_manual_repair_v1','scene':scene,'attempt':attempt,'candidate':fp,'full_candidate':full,'image_sha256':body['image_sha256'],'review_sha256':body['review_sha256'],'registry_sha256':body['registry_sha256'],'prior_candidate_receipt_sha256':digest(canonical(prior_receipt)),'queued_at':stamp}
    native_stage=None
    if native:
        mode=COMPLEX_MODE if _complex else NATIVE_MODE
        queued.update(mode=mode,reference_hashes=info['identity']['references'])
        native_stage={'kind':mode,'chapter':ch,'version':v,'scene':scene,'attempt':attempt,'queue_sha256':digest(canonical(queued)),'cf_proof':native,'reference_hashes':info['identity']['references'],'preserved_gpu_hold':gpu_hold(doc)}
    history_entry={'review':old,'candidate':previous or prior_receipt,'manual_queue':queued}
    def op(doc):
        manual_repair_idle(doc)
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}');catalog=reader.store.catalog()['chapters'].get(str(ch),{})
        if reader.archive.center()!=center or catalog.get('version')!=v or catalog.get('archive',{}).get('state')!='verified' or digest(canonical(catalog['archive']))!=archive_fp or not current or not q.eligible(current) or q.already_approved(ch,v) or manual_repair_metadata(current,specs)!=full or scene_fingerprint(current,scene)!=fp or current.get('owner_plan_import')!=row.get('owner_plan_import') or current.get('qa_scene_receipts',{}).get(scene)!=old or current.get('qa_rejected_history',{}).get(scene,[])!=row.get('qa_rejected_history',{}).get(scene,[]):raise ReviewOutcome('not_accepted','candidate_changed')
        if digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=detail['registry_sha256']:raise ReviewOutcome('not_accepted','reference_registry_changed')
        if native_stage:
            if (complex_proof(doc,ch,v,current,scene) if _complex else native_proof(doc,ch,v,current,scene))!=native or gpu_hold(doc)!=native_stage['preserved_gpu_hold'] or doc.get('forward_plan_stage'):raise ReviewOutcome('not_accepted','candidate_changed')
            doc['forward_plan_stage']=native_stage
        entries=current['qa_scene_receipts'];history=current.setdefault('qa_rejected_history',{}).setdefault(scene,[])
        if any(h.get('manual_queue',{}).get('attempt')==attempt for h in history):raise ReviewOutcome('check_receipt','receipt_already_exists')
        history.append(history_entry);siblings=current.setdefault('qa_prior_candidate_signatures',[])
        if full not in siblings:siblings.append(full)
        entries.pop(scene);current['repair_pending']={scene:attempt};current.update(state='queued',phase='waiting_approved_worker',updated=stamp)
        return True,{'state':'queued_rejected_scene_only','scene':scene,'attempt':attempt,'manual_only':True,'publication':False,'provider_called':False,'queue_receipt_sha256':digest(canonical(queued))}
    def verify(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}',{});history=current.get('qa_rejected_history',{}).get(scene,[])
        return bool(current.get('state')=='queued' and current.get('phase')=='waiting_approved_worker' and signature(current)==full and current.get('repair_pending')=={scene:attempt} and not current.get('candidate_upload') and scene not in current.get('qa_scene_receipts',{}) and history and history[-1]==history_entry and full in current.get('qa_prior_candidate_signatures',[]) and current.get('owner_plan_import')==row.get('owner_plan_import') and (not native_stage or doc.get('forward_plan_stage')==native_stage))
    return mutate_exact_review(q,op,verify)

def repair_rejected(reader,ch,v,body):
    if set(body)!={'candidate','scene','confirm'} or body['confirm'] is not True:raise ArtError('Explicit repair confirmation required')
    center,q,row,fp,manifest,detail,blob,refs,images=snapshot(reader,ch,v)
    if fp!=body['candidate']:raise ArtError('Candidate revision changed')
    scene=next((s for s in detail if s['id']==body['scene']),None)
    if scene is None:raise ArtError('Unknown rejected scene')
    name=scene['id']
    def op(doc):
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if reader.archive.center()!=center or not current or current.get('state')!='review_required' or current.get('qa_publish_claim') or signature(current)!=fp:raise ArtError('Review set changed')
        old=current.get('qa_scene_receipts',{}).get(name)
        if not old or old.get('decision')!='reject' or old.get('image_sha256')!=scene['image']['sha256']:raise ArtError('No rejected revision for that scene')
        previous=current.get('candidate_repairs',{}).get(name);attempt=1+(previous['attempt'] if previous else 0)
        if attempt>5:raise ArtError('Scene repair limit requires further operator review')
        history=current.setdefault('qa_rejected_history',{}).setdefault(name,[])
        history.append({'review':old,'candidate':previous or next(r for r in current['candidate_batches'] if r['start']<=next(i for i,s in enumerate(detail) if s['id']==name)<r['end'])})
        prior=current.setdefault('qa_prior_candidate_signatures',[])
        if fp not in prior:prior.append(fp)
        current['qa_scene_receipts'].pop(name)
        current['repair_pending']={name:attempt}
        current.update(state='queued',phase='waiting_approved_worker',updated=time.time())
        return True,{'state':'queued_rejected_scene_only','scene':name,'attempt':attempt}
    return q.ledger.mutate(op)

def publish(reader,art,ch,v,body,verify):
    if art is None or set(body)!={'candidate','confirm'} or body['confirm'] is not True:raise ArtError('Explicit publish confirmation required')
    with tempfile.TemporaryDirectory(prefix='mh-reviewed-publish-') as d:
        center,q,row,fp,m,detail,blob,refs,images=snapshot(reader,ch,v,write_to=Path(d))
        if fp!=body['candidate']:raise ArtError('Candidate revision changed')
        def claim(doc):
            current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
            if reader.archive.center()!=center or not current or current.get('qa_publish_claim') or current.get('state')!='review_required' or signature(current)!=fp:raise ArtError('Review set changed')
            receipts=current.get('qa_scene_receipts',{})
            if set(receipts)!={s['id'] for s in detail}:raise ArtError('Incomplete visual review')
            for scene in detail:
                r=receipts[scene['id']]
                allowed=(r.get('candidate')==scene_fingerprint(current,scene['id']) if r.get('scope')=='exact_scene_qa_v1' else r.get('candidate') in [fp]+current.get('qa_prior_candidate_signatures',[]))
                if r.get('decision')!='approve' or not allowed or r.get('scene')!=scene['id'] or r.get('image_sha256')!=scene['image']['sha256'] or set(r.get('checks',[]))!=set(CHECKS):raise ArtError('Rejected or stale scene receipt')
            current['qa_publish_claim']={'candidate':fp,'authorized_at':time.time()}
            return True,True
        q.ledger.mutate(claim)
        # A failed/uncertain publish is not auto-retried. Durable claim/candidates remain.
        if reader.archive.center()!=center or reader.store.catalog()['chapters'].get(str(ch),{}).get('version')!=v:raise ArtError('Review focus or audio version changed')
        q.publish_reviewed(row,m,blob,Path(d),art,visual_qa=True)
    with art.lock:art.index=None;art.index_at=0
    checked=verify(ch,v)
    if not checked or checked['art_revision']!=m['art_revision']:raise ArtError('Published artwork readback not confirmed')
    return {'state':'approved_verified','scene_count':len(m['scenes']),'art_revision':m['art_revision']}

HTML="""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Private visual review</title><link rel="stylesheet" href="/visual-review.css"></head><body><h1>Private candidate review</h1><p>Review each exact image against source timing, action and approved character sheets. Rejected revisions are preserved; only the exact rejected scene can be queued for repair. Technical checks alone do not establish visual accuracy.</p><p id="status" role="status">Loading verified candidates…</p><div id="scenes"></div><button id="publish" disabled>Publish fully reviewed images</button><script src="/visual-review.js" defer></script></body></html>"""
CSS="body{font:16px/1.5 system-ui;background:#122025;color:#eaf3ee;margin:24px}article{border:1px solid #52706a;padding:16px;margin:12px 0}img{max-width:100%;height:auto;display:block}figure img{max-width:min(100%,360px)}label{display:block}textarea{width:min(98%,640px)}button{padding:10px;margin:8px}button:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere}"
JS="""(()=>{'use strict';const parts=location.pathname.split('/'),base='/api/art/'+parts[2]+'/'+parts[3]+'/review';const $=id=>document.getElementById(id),add=(parent,tag,text)=>{let e=document.createElement(tag);if(text!==undefined)e.textContent=text;parent.append(e);return e},msg=s=>$('status').textContent=s;let info;async function req(path,body){const opt=body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':info.csrf},body:JSON.stringify(body)}:{};const r=await fetch(path,opt);if(!r.ok)throw Error('Request held or unconfirmed. Reload to check the durable review state.');return r.json()}async function start(){try{info=await req(base);$('scenes').replaceChildren();for(const s of info.scenes){if(info.receipts[s.id]?.decision==='approve')continue;const a=add($('scenes'),'article');add(a,'h2',s.id+' · '+s.start+'–'+s.end+'s');let im=add(a,'img');im.src=base+'/candidate/'+s.id+'?candidate='+info.candidate;im.alt=s.id;for(const c of s.characters){let f=add(a,'figure');add(f,'figcaption',c.id);let ref=add(f,'img');ref.alt=c.id;ref.src=base+'/reference/'+c.id+'?candidate='+info.candidate}add(a,'pre',JSON.stringify({prompt:s.prompt,evidence:s.evidence,generation_provenance:s.generation_provenance},null,2));const rec=info.receipts[s.id];if(rec){add(a,'p','Recorded: '+rec.decision+' — '+rec.note);let b=add(a,'button','Regenerate only this rejected scene');b.onclick=async()=>{try{b.disabled=true;await req(base+'/repair',{candidate:info.candidate,scene:s.id,confirm:true});msg('Exact rejected scene queued; all other checkpoints preserved.')}catch(e){msg(e.message);b.disabled=false}};break}const xs=[];for(const k of info.checks){let label=add(a,'label'),x=add(label,'input');x.type='checkbox';xs.push([k,x]);label.append(' Confirm '+k)}let n=add(a,'textarea');n.placeholder='Explain actual visible findings for this scene';for(const decision of ['approve','reject']){let b=add(a,'button','Record '+decision+' '+s.id);b.onclick=async()=>{try{b.disabled=true;await req(base+'/scene',{candidate:info.candidate,scene:s.id,image_sha256:s.image.sha256,decision,checks:xs.filter(([,x])=>x.checked).map(([k])=>k),note:n.value});await start()}catch(e){msg(e.message);b.disabled=false}}}break}$('publish').disabled=!info.scenes.every(s=>info.receipts[s.id]?.decision==='approve');msg('Verified candidates, '+Object.keys(info.receipts).length+'/'+info.scenes.length+' individually reviewed.')}catch(e){msg(e.message)}}$('publish').onclick=async()=>{try{$('publish').disabled=true;const result=await req(base+'/publish',{candidate:info.candidate,confirm:true});msg('Verified publication: '+result.scene_count+' images.')}catch(e){msg(e.message)}};void start()})();"""

PARTIAL_JS="""(()=>{'use strict';const manual=document.getElementById('manual-repair');if(manual){const confirm=document.getElementById('manual-repair-confirm'),button=document.getElementById('manual-repair-submit'),status=document.getElementById('manual-repair-status');confirm.addEventListener('change',()=>button.disabled=!confirm.checked);manual.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!confirm.checked)return;button.disabled=true;confirm.disabled=true;status.textContent='Queuing only this exact rejected scene…';try{const r=await fetch(manual.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':manual.dataset.csrf},body:JSON.stringify({confirm:true,candidate:manual.dataset.candidate,full_candidate:manual.dataset.full,image_sha256:manual.dataset.image,review_sha256:manual.dataset.review,registry_sha256:manual.dataset.registry})});const d=await r.json();if(!r.ok||d.state!=='queued_rejected_scene_only'||d.manual_only!==true||d.provider_called!==false||d.publication!==false)throw Error();status.textContent='Verified manual replacement queued. Open candidate status to upload the exact replacement PNG; new QA required.'}catch{status.textContent='Held or unconfirmed. Check candidate status before any further action; do not repeat blindly.'}});}const repair=document.getElementById('cf-repair'),repairStatus=document.getElementById('cf-repair-status');if(repair){const confirm=document.getElementById('cf-repair-confirm'),button=document.getElementById('cf-repair-submit');confirm.addEventListener('change',()=>button.disabled=!confirm.checked);repair.addEventListener('submit',async e=>{e.preventDefault();if(button.disabled||!confirm.checked)return;const correction=document.getElementById('cf-repair-correction').value.trim(),defect=document.getElementById('cf-repair-defect').value;if(correction.length<3)return;button.disabled=true;confirm.disabled=true;repairStatus.textContent='Requesting one verified isolated corrective candidate…';try{const r=await fetch(repair.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':repair.dataset.csrf},body:JSON.stringify({confirm:true,correction_reviewed:true,candidate:repair.dataset.candidate,image_sha256:repair.dataset.image,review_sha256:repair.dataset.review,defect,correction})});const d=await r.json();if(!r.ok||d.state!=='repair_authorized'||d.published!==false)throw Error();repairStatus.textContent='One isolated correction authorized. Wait for verified new candidate and review it independently; no publication.'}catch{repairStatus.textContent='Repair held or outcome unconfirmed. Reload to verify; do not repeat blindly.'}});}const form=document.getElementById('partial-review'),status=document.getElementById('partial-status');const correction=document.getElementById('partial-correction');if(correction){const btn=document.getElementById('reopen'),reason=document.getElementById('defect'),ack=document.getElementById('defect-confirm');btn.onclick=async()=>{if(btn.disabled||!ack.checked||reason.value.trim().length<12)return;btn.disabled=true;try{const r=await fetch(correction.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':correction.dataset.csrf},body:JSON.stringify({candidate:correction.dataset.candidate,scene:correction.dataset.scene,image_sha256:correction.dataset.image,reason:reason.value,confirm:true})});if(!r.ok)throw Error();const d=await r.json();if(d.state!=='review_reopened_rejected'||d.publication!==false||d.repair_queued!==false)throw Error();status.textContent='Prior approval preserved in audit history; exact scene rejected for documented defect. No publication or repair started.';correction.replaceChildren()}catch{status.textContent='Correction outcome unconfirmed. Reload exact scene before any action.'}}}if(!form)return;let busy=false;for(const decision of ['approve','reject'])document.getElementById(decision).onclick=async()=>{if(busy)return;const checks=[...form.querySelectorAll('input:checked')].map(x=>x.value),note=document.getElementById('note').value;if((decision==='approve'&&checks.length!==6)||note.trim().length<3)return;busy=true;form.querySelectorAll('button').forEach(b=>b.disabled=true);try{const r=await fetch(form.dataset.endpoint,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':form.dataset.csrf},body:JSON.stringify({candidate:form.dataset.candidate,scene:form.dataset.scene,image_sha256:form.dataset.image,decision,checks,note})});const d=await r.json();if(!r.ok){const cats=['candidate_unavailable','candidate_changed','invalid_review_attestation','invalid_review_checks_or_note','receipt_already_exists','metadata_read_changed','metadata_conflict_no_write','metadata_write_unconfirmed','metadata_readback_unconfirmed','reference_registry_changed'];const category=cats.includes(d.category)?d.category:'response_unconfirmed';const prefix=d.state==='not_accepted'?'This submission was not accepted. ':d.state==='check_receipt'?'An exact receipt may already exist. ':'Review outcome unconfirmed. ';status.textContent=prefix+category+'. Read authoritative exact receipt details before any action.';return}if(d.state!=='recorded'||d.publication!==false||d.candidate!==form.dataset.candidate||d.image_sha256!==form.dataset.image||!d.receipt_sha256||d.decision!==decision)throw Error();status.textContent='Exact scene '+decision+' receipt recorded. Not published. Other scenes may continue.';form.replaceChildren()}catch{status.textContent='Review outcome unconfirmed. Reload exact scene before any action.'}}})();"""

MAX_INLINE_QA_MEDIA=6*1024*1024  # bound decoded image bytes; base64 adds at most 8 MiB per response
def partial_page(ch,v,scene,fp,detail,row,csrf,ref_bytes,candidate_bytes):
    esc=lambda x:html.escape(str(x),quote=True)
    base=f'/api/art/{ch}/{v}/review-scene/{scene}';params='?candidate='+fp
    budget=MAX_INLINE_QA_MEDIA
    def media_url(data,mime,expected,fallback):
        nonlocal budget
        if not isinstance(data,bytes) or digest(data)!=expected:raise ArtError('Private preview bytes/hash changed')
        if len(data)>budget:return fallback
        budget-=len(data)
        return 'data:'+mime+';base64,'+base64.b64encode(data).decode('ascii')
    candidate_src=media_url(candidate_bytes,'image/webp',detail['image']['sha256'],base+'/candidate'+params)
    refs=''.join('<figure><figcaption>'+esc(k)+' · '+esc(h)+'</figcaption><img alt="Reference '+esc(k)+'" src="'+esc(media_url(ref_bytes[k],'image/png',h,base+'/reference/'+k+params))+'"></figure>' for k,h in detail['reference_hashes'].items())
    verified_receipt=authoritative_scene_receipt(row,fp,detail)
    actual=verified_receipt.get('receipt')
    receipt_status=('Authoritative encrypted scene receipt: '+esc(actual['decision'])+'; exact current candidate SHA '+esc(detail['image']['sha256'])+'.') if actual else ('Authoritative encrypted ledger: no review receipt recorded for this exact candidate SHA '+esc(detail['image']['sha256'])+'.')
    if actual:
        controls='<p>Recorded: '+esc(actual['decision'])+' — '+esc(actual['note'])+'. Rejected revisions can be repaired after the complete set is available.</p>'
        if actual['decision']=='approve':
            controls+=f'<form id="partial-correction" data-endpoint="{esc(base+"/reopen")}" data-candidate="{fp}" data-scene="{esc(scene)}" data-image="{detail["image"]["sha256"]}" data-csrf="{esc(csrf)}"><h2>Document a newly identified actual defect</h2><p>Supersede the current approval with a rejection. Prior immutable receipt remains in audit history; no generation or publication starts here.</p><label>Specific actual visible defect<textarea id="defect" maxlength="500" rows="4"></textarea></label><label><input type="checkbox" id="defect-confirm"> Confirm actual newly identified defect and reopen this exact approved scene.</label><button type="button" id="reopen">Record correction and reject this exact scene</button></form>'
        from hosted_native_complex_fallback import eligible_target
        class_target=eligible_target(ch,scene) and not row.get('candidate_repairs',{}).get(scene) and not row.get('qa_rejected_history',{}).get(scene)
        if actual.get('decision')=='reject' and (ch==296 or ch==298 and row.get('candidate_repairs',{}).get(scene,{}).get('attempt')==1 and row.get('candidate_repairs',{}).get(scene,{}).get('receipt',{}).get('origin',{}).get('provider')=='Cloudflare Workers AI' or class_target) and row.get('state')=='review_required' and row.get('done')==row.get('total'):
            endpoint=base+('/manual-repair-complex' if class_target else '/manual-repair')
            heading='Reviewed chapter 298 native fallback only' if class_target else 'Manual replacement only'
            controls+=f'<form id="manual-repair" data-endpoint="{esc(endpoint)}" data-csrf="{esc(csrf)}" data-candidate="{fp}" data-full="{signature(row)}" data-image="{detail["image"]["sha256"]}" data-review="{digest(canonical(actual))}" data-registry="{detail["registry_sha256"]}"><h2>{heading}</h2><p>Queue only this exact rejected scene for a privately supplied replacement. No provider request, quota change, or publication. The original and sibling approvals remain. New candidate needs independent QA.</p><label><input type="checkbox" id="manual-repair-confirm"> Confirm this exact rejected scene for manual replacement only.</label><button type="submit" id="manual-repair-submit" disabled>Queue one manual replacement</button><p id="manual-repair-status" role="status">No manual replacement queued.</p></form>'
        if actual.get('decision')=='reject' and (ch==296 or 298<=ch<=302) and row.get('state')=='review_required' and row.get('done')==row.get('total'):
            from hosted_cloudflare_image import REPAIR_DEFECTS
            options=''.join(f'<option value="{esc(k)}">{esc(k.replace("_"," "))}</option>' for k in sorted(REPAIR_DEFECTS))
            endpoint=f'/api/art/{ch}/{v}/alternate/{scene}/repair-cloudflare'
            controls+=f'<form id="cf-repair" data-endpoint="{esc(endpoint)}" data-csrf="{esc(csrf)}" data-candidate="{fp}" data-image="{detail["image"]["sha256"]}" data-review="{digest(canonical(actual))}"><h2>One isolated Cloudflare correction</h2><p>Only the rejected scene and actual reviewed visual defect, with exact source, style and reference identity preserved. Requires settled free account budget and no active or held provider request. Original and approved siblings remain; new candidate needs QA.</p><label>Defect<select id="cf-repair-defect">{options}</select></label><label>Reviewed visual correction<textarea id="cf-repair-correction" rows="3" maxlength="400"></textarea></label><label><input type="checkbox" id="cf-repair-confirm"> Confirm the actual rejected scene, exact reviewed correction and authorized free-only generation.</label><button type="submit" id="cf-repair-submit" disabled>Authorize one exact correction</button><p id="cf-repair-status" role="status">No correction authorized yet.</p></form>'
    else:
        checks=''.join('<label><input type="checkbox" value="'+k+'"> Confirm '+k+'</label>' for k in CHECKS)
        controls=f'<form id="partial-review" data-endpoint="{esc(base)}" data-candidate="{fp}" data-scene="{esc(scene)}" data-image="{detail["image"]["sha256"]}" data-csrf="{esc(csrf)}">{checks}<label>Actual visual findings<textarea id="note" rows="4" maxlength="500"></textarea></label><button type="button" id="approve">Record exact scene approval</button><button type="button" id="reject">Record exact scene rejection</button></form>'
    return f'<html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Private individual candidate QA</title><link rel="stylesheet" href="/visual-review.css"><body><h1>Chapter {ch} · {esc(scene)} independent QA</h1><p>Encrypted candidate readback verified. No publication or player/cache change from individual review.</p><img alt="Exact candidate {esc(scene)}" src="{esc(candidate_src)}">{refs}<pre>{esc(json.dumps(detail,ensure_ascii=False,indent=2))}</pre>{controls}<p id="partial-status" role="status">{receipt_status}</p><p><a href="{esc(base+"/receipt")}">Read authoritative exact receipt details</a></p><p><a href="/alternate-review/{ch}/{v}/{esc(scene)}">Return to candidate status</a></p><script src="/visual-scene-review.js" defer></script></body></html>'

def install(app,reader,art,verify):
    # Existing owner authentication, origin/CSRF verification & no-store middleware applies.
    from hosted_alt_candidate import install as install_alt
    install_alt(app,reader)
    lock=threading.RLock()
    def guarded(fn,*args):
        try:
            with lock:return fn(*args)
        except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError) as exc:
            raise HTTPException(409,'Visual review held; no review or publication assumed confirmed.') from None
    @app.get('/review-batch/{chapter}/{version}')
    def batch_page(chapter:int,version:str,request:Request):
        guarded(selected_row,reader,chapter,version)
        csrf=html.escape(request.state.session['csrf'],quote=True);endpoint=f'/api/art/{chapter}/{version}/review/batch'
        return HTMLResponse(f'<html><meta charset="utf-8"><title>Private reviewed scene receipts</title><link rel="stylesheet" href="/visual-review.css"><body><h1>Record individually inspected scenes</h1><p>Only submit scenes you already genuinely inspected against their source, candidate and reference images. Exact fingerprints and image hashes are required. Approvals require all six checks; rejects require a specific visible defect. This does not render, repair or publish anything. No partial writes.</p><pre id="batch-context">Reading private metadata…</pre><form id="review-batch" data-csrf="{csrf}" data-endpoint="{endpoint}"><label>Exact reviewed JSON file<input id="batch-file" type="file" accept="application/json,.json"></label><label><input id="batch-confirm" type="checkbox">I confirm each submitted decision reflects actual independent visual inspection.</label><button id="batch-submit" disabled>Record exact selected receipts once</button></form><pre id="batch-result" role="status"></pre><script src="/visual-review-batch.js" defer></script></body></html>')
    @app.get('/visual-review-batch.js')
    def batch_js():return Response("(()=>{'use strict';const $=x=>document.getElementById(x),f=$('review-batch'),file=$('batch-file'),confirm=$('batch-confirm'),go=$('batch-submit'),out=$('batch-result'),api=f.dataset.endpoint;let current=null,busy=false;function controls(){go.disabled=busy||!current||!file.files[0]||!confirm.checked}file.onchange=confirm.onchange=controls;fetch(api,{credentials:'same-origin',cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(!d||d.state!=='metadata_only')throw Error();current=d;$('batch-context').textContent=JSON.stringify(d,null,2);controls()}).catch(()=>{$('batch-context').textContent='Exact metadata unavailable; no submission authorized.'});f.onsubmit=async e=>{e.preventDefault();if(go.disabled)return;busy=true;controls();try{const chosen=file.files[0];if(chosen.size>131072)throw Error();const d=JSON.parse(await chosen.text());if(d.full_candidate!==current.full_candidate||d.registry_sha256!==current.registry_sha256||!Array.isArray(d.decisions))throw Error();const body={confirm:true,full_candidate:d.full_candidate,registry_sha256:d.registry_sha256,decisions:d.decisions};const r=await fetch(api,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify(body)});const result=await r.json();out.textContent=JSON.stringify(result,null,2);if(!r.ok)out.textContent+='\\nCheck exact current receipts before any new action.'}catch{out.textContent='Submission outcome unconfirmed or input changed. Read exact current receipts before any action.'}finally{current=null;controls()}}})();",media_type='application/javascript')
    @app.get('/api/art/{chapter}/{version}/review/batch')
    def batch_status(chapter:int,version:str):
        return guarded(batch_review_metadata,reader,chapter,version)
    @app.post('/api/art/{chapter}/{version}/review/batch')
    async def batch_submit(chapter:int,version:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>MAX_BATCH_REVIEW_BYTES:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        def run():
            try:
                with lock:return review_exact_batch(reader,chapter,version,body)
            except ReviewOutcome as exc:return JSONResponse({'state':exc.state,'category':exc.category,'publication':False},status_code=409)
            except Exception:return JSONResponse({'state':'unconfirmed','category':'metadata_readback_unconfirmed','publication':False},status_code=409)
        return await run_in_threadpool(run)
    @app.get('/visual-scene-review.js')
    def partial_js():return Response(PARTIAL_JS,media_type='application/javascript')
    @app.get('/review-scene/{chapter}/{version}/{scene}')
    def partial(chapter:int,version:str,scene:str,request:Request):
        center,q,row,fp,detail,refs,b=guarded(partial_snapshot,reader,chapter,version,scene)
        return HTMLResponse(partial_page(chapter,version,scene,fp,detail,row,request.state.session['csrf'],refs,b))
    @app.get('/api/art/{chapter}/{version}/review-scene/{scene}/candidate')
    def partial_image(chapter:int,version:str,scene:str,candidate:str):
        center,q,row,fp,detail,refs,b=guarded(partial_snapshot,reader,chapter,version,scene)
        if candidate!=fp:raise HTTPException(404,'Selected candidate revision unavailable')
        return Response(b,media_type='image/webp')
    @app.get('/api/art/{chapter}/{version}/review-scene/{scene}/reference/{name}')
    def partial_reference(chapter:int,version:str,scene:str,name:str,candidate:str):
        center,q,row,fp,detail,refs,b=guarded(partial_snapshot,reader,chapter,version,scene)
        if candidate!=fp or name not in refs:raise HTTPException(404,'Selected reference unavailable')
        return Response(refs[name],media_type='image/png')
    def guarded_review(*args):
        try:
            with lock:return review_partial(*args)
        except ReviewOutcome as exc:
            return JSONResponse({'state':exc.state,'category':exc.category,'publication':False},status_code=409)
        except Exception:
            return JSONResponse({'state':'unconfirmed','category':'metadata_readback_unconfirmed','publication':False},status_code=409)
    @app.post('/api/art/{chapter}/{version}/review-scene/{scene}')
    async def partial_decision(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        return await run_in_threadpool(guarded_review,reader,chapter,version,scene,body)
    @app.post('/api/art/{chapter}/{version}/review-scene/{scene}/manual-repair-complex')
    async def partial_manual_repair_complex(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        def run():
            try:
                with lock:return manual_repair_rejected(reader,chapter,version,scene,body,_complex=True)
            except ReviewOutcome as exc:return JSONResponse({'state':exc.state,'category':exc.category,'publication':False},status_code=409)
            except Exception:return JSONResponse({'state':'unconfirmed','category':'metadata_readback_unconfirmed','publication':False},status_code=409)
        return await run_in_threadpool(run)
    @app.post('/api/art/{chapter}/{version}/review-scene/{scene}/manual-repair')
    async def partial_manual_repair(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        def run():
            try:
                with lock:return manual_repair_rejected(reader,chapter,version,scene,body)
            except ReviewOutcome as exc:return JSONResponse({'state':exc.state,'category':exc.category,'publication':False},status_code=409)
            except Exception:return JSONResponse({'state':'unconfirmed','category':'metadata_readback_unconfirmed','publication':False},status_code=409)
        return await run_in_threadpool(run)
    @app.get('/api/art/{chapter}/{version}/review-scene/{scene}/receipt')
    def partial_receipt(chapter:int,version:str,scene:str):
        center,q,row,fp,detail,refs,b=guarded(partial_snapshot,reader,chapter,version,scene)
        return guarded(authoritative_scene_receipt,row,fp,detail)
    @app.post('/api/art/{chapter}/{version}/review-scene/{scene}/reopen')
    async def partial_reopen(chapter:int,version:str,scene:str,request:Request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        return await run_in_threadpool(guarded,reopen_partial,reader,chapter,version,scene,body)
    @app.get('/review/{chapter}/{version}')
    def page(chapter:int,version:str):
        guarded(selected_row,reader,chapter,version);return HTMLResponse(HTML)
    @app.get('/visual-review.css')
    def css():return Response(CSS,media_type='text/css')
    @app.get('/visual-review.js')
    def js():return Response(JS,media_type='application/javascript')
    @app.get('/api/art/{chapter}/{version}/review')
    def status(chapter:int,version:str,request:Request):
        center,q,row,fp,m,detail,blob,refs,images=guarded(snapshot,reader,chapter,version)
        return {'candidate':fp,'scenes':detail,'receipts':row.get('qa_scene_receipts',{}),'checks':CHECKS,'csrf':request.state.session['csrf']}
    def image(chapter,version,candidate,name,reference):
        center,q,row,fp,m,detail,blob,refs,images=guarded(lambda:snapshot(reader,chapter,version,image_name=name if not reference else None))
        result=(refs if reference else images).get(name)
        if candidate!=fp or result is None:raise HTTPException(404,'Candidate revision unavailable')
        return Response(result,media_type='image/png' if reference else 'image/webp')
    @app.get('/api/art/{chapter}/{version}/review/candidate/{name}')
    def candidate_image(chapter:int,version:str,name:str,candidate:str):return image(chapter,version,candidate,name,False)
    @app.get('/api/art/{chapter}/{version}/review/reference/{name}')
    def reference_image(chapter:int,version:str,name:str,candidate:str):return image(chapter,version,candidate,name,True)
    async def input_body(request):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>4096:raise HTTPException(413)
        try:body=json.loads(raw)
        except (ValueError,UnicodeError):raise HTTPException(400) from None
        if not isinstance(body,dict):raise HTTPException(400)
        return body
    @app.post('/api/art/{chapter}/{version}/review/scene')
    async def decide(chapter:int,version:str,request:Request):
        body=await input_body(request);return await run_in_threadpool(guarded,review_one,reader,chapter,version,body)
    @app.post('/api/art/{chapter}/{version}/review/repair')
    async def repair(chapter:int,version:str,request:Request):
        body=await input_body(request);return await run_in_threadpool(guarded,repair_rejected,reader,chapter,version,body)
    @app.post('/api/art/{chapter}/{version}/review/publish')
    async def publish_set(chapter:int,version:str,request:Request):
        body=await input_body(request);result=await run_in_threadpool(guarded,publish,reader,art,chapter,version,body,verify)
        # Actual verified publication is a genuine dependency event, not a ping.
        from hosted_cf_forward_chain import FLAG
        import os
        if result.get('state')=='approved_verified' and os.getenv(FLAG)=='1':
            broker=getattr(reader,'broker',None)
            try:
                if callable(getattr(broker,'cf_forward_wake',None)):broker.cf_forward_wake()
                if callable(getattr(broker,'wake',None)):broker.wake()
            except Exception:pass
        return result
