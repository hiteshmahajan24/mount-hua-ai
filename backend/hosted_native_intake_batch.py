"""Atomic owner grant for 2–3 already-generated native candidate files.
Only the existing exact complex direct-fallback scope, zero generation calls.
Encrypted writes are serialized and the shared stage survives every sibling.
"""
import copy,time,uuid,base64,re,os
from hosted_story_art import ArtError
from hosted_visual_worker import canonical,digest
from hosted_gpu_hold import gpu_hold
from hosted_native_complex_fallback import proof,eligible_target,REFS
from hosted_native_fallback import validate_native_provenance
from hosted_visual_qa import (manual_repair_idle,manual_repair_metadata,_partial_snapshot_prepared,authoritative_scene_receipt,scene_fingerprint,selected_candidate_receipt)
from hosted_alt_candidate import context,AlternateContextCache,request_for,make_bundle,verify_alternate
import hosted_cloudflare_image as cf

MODE='cf_complex_native_intake_batch_v1'
FLAG='MOUNT_HUA_NATIVE_COMPLEX_BATCH_ENABLED'
MAX_FILE=6*1024*1024
MAX_BODY=25*1024*1024

def hold():raise ArtError('Exact native candidate batch held')

def grant(reader,ch,v,body):
    if os.getenv(FLAG)!='1' or ch!=298 or not isinstance(body,dict) or set(body)!={'confirm','candidates'} or body['confirm'] is not True or not isinstance(body['candidates'],list) or not 2<=len(body['candidates'])<=3:hold()
    incoming=body['candidates']
    if any(not isinstance(x,dict) or set(x)!={'scene','attestation','upload'} or not isinstance(x['scene'],str) or not eligible_target(ch,x['scene']) for x in incoming) or len({x['scene'] for x in incoming})!=len(incoming):hold()
    cache=AlternateContextCache();prepared=[];all_hashes=set();image_hashes=set()
    # All real PNGs and exact current review/plan/ref identities are validated
    # before reserving anything; invalid sibling leaves whole grant untouched.
    for x in incoming:
        n=x['scene'];a=x['attestation'];file=x['upload']
        if not isinstance(a,dict) or set(a)!={'confirm','candidate','full_candidate','image_sha256','review_sha256','registry_sha256'} or a['confirm'] is not True or any(not isinstance(a[k],str) or not re.fullmatch('[0-9a-f]{64}',a[k]) for k in set(a)-{'confirm'}):hold()
        if not isinstance(file,dict) or set(file)!={'confirm','context','png_base64','png_sha256','provenance'} or file['confirm'] is not True or not isinstance(file['png_base64'],str) or len(file['png_base64'])>MAX_FILE*4//3+4:hold()
        data=base64.b64decode(file['png_base64'],validate=True)
        if not 1<=len(data)<=MAX_FILE or digest(data)!=file['png_sha256'] or file['png_sha256'] in all_hashes:hold()
        all_hashes.add(file['png_sha256'])
        p=context(reader,ch,v,n,cache=cache);q,w,row,center,specs,timings,refs,info=p
        if info['context']!=file['context']:hold()
        _,_,_,fp,detail,_,_=_partial_snapshot_prepared(ch,v,n,p);full=manual_repair_metadata(row,specs);receipt=authoritative_scene_receipt(row,fp,detail);old=receipt.get('receipt')
        doc=q.ledger.read()[0];manual_repair_idle(doc);archive=reader.store.catalog()['chapters'].get(str(ch),{});archive_fp=digest(canonical(archive.get('archive',{})))
        if archive.get('version')!=v or archive.get('archive',{}).get('state')!='verified' or not cache.scope or cache.scope[-1]!=archive_fp or a['candidate']!=fp or a['full_candidate']!=full or a['image_sha256']!=detail['image']['sha256'] or a['registry_sha256']!=detail['registry_sha256'] or not old or old.get('decision')!='reject' or receipt['receipt_sha256']!=a['review_sha256']:hold()
        pos,prior,attempt=selected_candidate_receipt(row,n)
        native=proof(doc,ch,v,row,n,specs=specs,w=w,info=info,_verified_v2_proof=prepared[0]['native']['failed_v2_proof'] if prepared else None)
        if not native or attempt!=0:hold()
        validate_native_provenance(file['provenance'],info,{'cf_proof':native,'reference_hashes':info['identity']['references']})
        # Same canonical PNG validation and WebP bundle conversion as normal
        # intake. No provider calls. Reject duplicated visual bytes in this wave.
        request=request_for(specs[pos],row['candidate_plan_hash'],pos,file['provenance'],1);bundle=make_bundle(request,data)
        candidate={'sha256':digest(bundle),'bytes':len(bundle),'start':pos,'end':pos+1,'plan_hash':row['candidate_plan_hash'],'request_hash':digest(canonical(request)),'source':'owner_alternate_generation_v1','origin':request['origin'],'original_png_sha256':digest(data),'repair_attempt':1}
        visual=digest(verify_alternate(bundle,request,candidate))
        if visual==old['image_sha256'] or visual in image_hashes:hold()
        image_hashes.add(visual)
        prepared.append({'scene':n,'native':native,'review':old,'original':prior,'full':full,'candidate_fp':fp,'info':info,'archive_fp':archive_fp,'doc':doc,'row':row,'specs':specs,'visual_sha256':visual,'body':file})
    first=prepared[0];row=first['row'];doc=first['doc'];full=first['full'];specs=first['specs'];archive_fp=first['archive_fp']
    if any(x['row']!=row or x['doc']!=doc or x['full']!=full or x['specs']!=specs or x['archive_fp']!=archive_fp for x in prepared):hold()
    ident=uuid.uuid4().hex;stamp=time.time();members={}
    for x in prepared:
        n=x['scene'];file=x['body'];native=x['native'];review=x['review'];prior=x['original']
        queued={'mode':MODE,'batch':ident,'scene':n,'attempt':1,'candidate':x['candidate_fp'],'full_candidate':full,'image_sha256':review['image_sha256'],'review_sha256':digest(canonical(review)),'registry_sha256':native['registry_sha256'],'reference_hashes':copy.deepcopy(native['reference_hashes']),'prior_candidate_receipt_sha256':digest(canonical(prior)),'queued_at':stamp,'replacement_png_sha256':file['png_sha256'],'replacement_visual_sha256':x['visual_sha256'],'provenance_sha256':digest(canonical(file['provenance'])),'context':file['context']}
        members[n]={'queue':queued,'queue_sha256':digest(canonical(queued)),'cf_proof':native}
    wave={'batch':ident,'chapter':ch,'version':v,'member_order':[x['scene'] for x in prepared],'members':members,'completed':{},'state':'admitted','at':stamp,'preserved_gpu_hold':gpu_hold(doc),'archive_fp':archive_fp}
    def op(d):
        manual_repair_idle(d);current=d['art_jobs'][f'{ch}:{v}'];catalog=reader.store.catalog()['chapters'].get(str(ch),{})
        if reader.archive.center()!=center or catalog.get('version')!=v or catalog.get('archive',{}).get('state')!='verified' or digest(canonical(catalog['archive']))!=archive_fp or current!=row or manual_repair_metadata(current,specs)!=full or gpu_hold(d)!=wave['preserved_gpu_hold'] or not q.eligible(current) or q.already_approved(ch,v):hold()
        if digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=first['info']['registry_sha256']:hold()
        for x in prepared:
            if proof(d,ch,v,current,x['scene'])!=x['native']:hold()
        for x in prepared:
            n=x['scene'];current.setdefault('qa_rejected_history',{}).setdefault(n,[]).append({'review':copy.deepcopy(x['review']),'candidate':copy.deepcopy(x['original']),'manual_queue':copy.deepcopy(members[n]['queue'])})
            current['qa_scene_receipts'].pop(n);current.setdefault('repair_pending',{})[n]=1
        if full not in current.setdefault('qa_prior_candidate_signatures',[]):current['qa_prior_candidate_signatures'].append(full)
        current.update(state='queued',phase='waiting_approved_worker',updated=stamp);d.setdefault('native_complex_intake_batches',{})[ident]=copy.deepcopy(wave);d['forward_plan_stage']=stage_for(wave,wave['member_order'][0]);return True,True
    if not q.ledger.mutate(op):hold()
    return {'reader':reader,'q':q,'wave':wave,'files':{x['scene']:x['body'] for x in prepared}}

def stage_for(wave,scene):
    m=wave['members'][scene]
    return {'kind':MODE,'batch':wave['batch'],'chapter':wave['chapter'],'version':wave['version'],'scene':scene,'attempt':1,'queue_sha256':m['queue_sha256'],'cf_proof':m['cf_proof'],'reference_hashes':copy.deepcopy(m['cf_proof']['reference_hashes']),'preserved_gpu_hold':wave['preserved_gpu_hold']}

def allowed(doc,ch,v,row,scene,run=None):
    if run is not None or os.getenv(FLAG)!='1':return False
    try:
        stage=doc['forward_plan_stage'];wave=doc['native_complex_intake_batches'][stage['batch']]
        if wave['state']!='admitted' or stage!=stage_for(wave,scene) or ch!=wave['chapter'] or v!=wave['version'] or gpu_hold(doc)!=stage['preserved_gpu_hold'] or row.get('state')!='queued' or row.get('phase')!='waiting_approved_worker':return False
        order=wave['member_order'];done=wave['completed'];remaining=[n for n in order if n not in done]
        if len(order) not in (2,3) or len(set(order))!=len(order) or set(order)!=set(wave['members']) or set(done)!=set(order[:len(done)]) or not remaining or remaining[0]!=scene or row.get('repair_pending')!={n:1 for n in remaining}:return False
        for n,x in done.items():
            candidate=row.get('candidate_repairs',{}).get(n,{})
            if candidate.get('attempt')!=1 or digest(canonical(candidate.get('receipt',{})))!=x['candidate_receipt_sha256'] or row.get('qa_scene_receipts',{}).get(n):return False
        for job in doc.get('art_jobs',{}).values():
            if job.get('job')==row.get('job'):continue
            if job.get('state')=='running' or job.get('candidate_upload') or job.get('repair_pending') or job.get('qa_publish_claim') and job.get('state')!='complete':return False
        history=row['qa_rejected_history'][scene];entry=history[-1];m=wave['members'][scene];queued=m['queue']
        return bool(len(history)==1 and entry.get('manual_queue')==queued and digest(canonical(queued))==m['queue_sha256'] and not row.get('qa_scene_receipts',{}).get(scene) and proof(doc,ch,v,row,scene,queued=True,_batch_members=set(order))==m['cf_proof'] and (not row.get('candidate_upload') or row['candidate_upload'].get('scene')==scene and row['candidate_upload'].get('repair')==1))
    except (ArtError,KeyError,TypeError,ValueError,IndexError):return False

def upload_bound(doc,scene,body,token):
    stage=doc.get('forward_plan_stage') or {}
    if stage.get('kind')!=MODE:return token is None
    try:
        wave=doc['native_complex_intake_batches'][stage['batch']];q=wave['members'][scene]['queue']
        return token==wave['batch']==stage['batch'] and stage['scene']==scene and body['context']==q['context'] and body['png_sha256']==q['replacement_png_sha256'] and digest(canonical(body['provenance']))==q['provenance_sha256']
    except (KeyError,TypeError):return False

def complete_member(doc,row,scene,receipt,image_sha):
    stage=doc['forward_plan_stage'];wave=doc['native_complex_intake_batches'][stage['batch']];q=wave['members'][scene]['queue']
    if scene in wave['completed'] or receipt.get('original_png_sha256')!=q['replacement_png_sha256'] or image_sha!=q['replacement_visual_sha256']:hold()
    wave['completed'][scene]={'image_sha256':image_sha,'candidate_receipt_sha256':digest(canonical(receipt)),'at':time.time()}
    remaining=[n for n in wave['member_order'] if n not in wave['completed']]
    if remaining:doc['forward_plan_stage']=stage_for(wave,remaining[0])
    else:wave.update(state='complete',finished_at=time.time());doc.pop('forward_plan_stage')

def execute(granted):
    from hosted_alt_candidate import upload
    wave=granted['wave'];q=granted['q'];cache=AlternateContextCache()
    for n in wave['member_order']:
        try:
            with q.ledger.lock:doc=q.ledger.read()[0]
            live=doc.get('native_complex_intake_batches',{}).get(wave['batch'],{})
            if live.get('state')!='admitted' or n in live.get('completed',{}):return
            result=upload(granted['reader'],wave['chapter'],wave['version'],n,granted['files'][n],native_batch=wave['batch'],context_cache=cache)
            if result.get('qa_required') is not True or result.get('published') is not False:hold()
        except Exception:
            # Never replay an ambiguous write or clear the shared stage.
            def stop(doc):
                current=doc.get('native_complex_intake_batches',{}).get(wave['batch'])
                if not current or current.get('state')!='admitted':return False,None
                current.update(state='held',held_scene=n,held_at=time.time());return True,None
            try:q.ledger.mutate(stop)
            except Exception:pass
            return

def status(reader,ch,v):
    q=reader.broker.art_queue
    if ch!=298 or not isinstance(v,str) or not re.fullmatch('[0-9a-f]{32}',v) or not reader.archive.center()<=ch<=reader.archive.center()+7:hold()
    with q.ledger.lock:d=q.ledger.read()[0]
    candidates=[x for x in d.get('native_complex_intake_batches',{}).values() if x.get('chapter')==ch and x.get('version')==v]
    result={'state':'no_batch','enabled':os.getenv(FLAG)=='1','published':False,'qa_required':True}
    if not candidates:return result
    b=max(candidates,key=lambda x:x['at']);result.update(state=b['state'],batch=b['batch'],scenes=b['member_order'],completed=b['completed'],held_scene=b.get('held_scene'))
    return result
