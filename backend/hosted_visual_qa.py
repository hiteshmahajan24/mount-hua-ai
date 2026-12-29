"""Owner-only actual visual review. Candidate, plan and final cues are independently
read back; an explicit individual review receipt is required for EVERY scene.
No provider, generation, synthetic approval or public artwork path."""
import io,json,re,tempfile,time,zipfile,threading
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool
from hosted_story_art import ArtError,parse_final_cues,validate_manifest,MAX_CUE_BYTES
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest,verify_bundle
from services.private_archive import ArchiveError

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
    return digest(canonical({k:row[k] for k in ('job','chapter','version','cue_hash','art_revision','scenes','candidate_plan_hash','candidate_batches')}))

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
    ph=digest(canonical({'inputs':ih,'model':worker.model}))
    if ph!=row.get('candidate_plan_hash'):raise ArtError('Exact candidate plan or reference revision changed')
    covered=0; records=[]; images={}; seen=set()
    for r in row.get('candidate_batches',[]):
        start,end=r['start'],r['end']
        if type(start) is not int or type(end) is not int or start!=covered or not start<end<=len(specs) or r['plan_hash']!=ph:raise ArtError('Incomplete candidate receipt coverage')
        request={'model':worker.model,'start':start,'end':end,'scenes':specs[start:end]}
        if digest(canonical(request))!=r['request_hash']:raise ArtError('Candidate request changed')
        bundle=worker.storage.read(row,r);verify_bundle(bundle,request)
        with zipfile.ZipFile(io.BytesIO(bundle)) as z:
            for spec in specs[start:end]:
                name=spec['id'];b=z.read(name+'.webp');h=digest(b)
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
    return center,q,row,signature(row),manifest,details,blob,refs,images

def receipt(row,fingerprint,scene,body):
    if set(body)!={'candidate','scene','image_sha256','decision','checks','note'} or body['candidate']!=fingerprint or body['scene']!=scene['id'] or body['image_sha256']!=scene['image']['sha256']:raise ArtError('Stale or malformed review attestation')
    decision=body['decision']; checks=body['checks']; note=body['note']
    if decision not in ('approve','reject') or not isinstance(checks,list) or any(not isinstance(k,str) for k in checks) or len(checks)!=len(set(checks)) or not set(checks).issubset(CHECKS) or decision=='approve' and set(checks)!=set(CHECKS) or not isinstance(note,str) or not 3<=len(note.strip())<=500:raise ArtError('An actual individual review with notes and all approval checks is required')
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
                if r.get('decision')!='approve' or r.get('candidate')!=fp or r.get('scene')!=scene['id'] or r.get('image_sha256')!=scene['image']['sha256'] or set(r.get('checks',[]))!=set(CHECKS):raise ArtError('Rejected or stale scene receipt')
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

HTML="""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Private visual review</title><link rel="stylesheet" href="/assets/visual-review.css"></head><body><h1>Private candidate review</h1><p>Review each exact image against source timing, action and approved character sheets. Rejection is immutable and prevents publishing. Technical checks alone do not establish visual accuracy.</p><p id="status" role="status">Loading verified candidates…</p><div id="scenes"></div><button id="publish" disabled>Publish fully reviewed images</button><script src="/assets/visual-review.js" defer></script></body></html>"""
CSS="body{font:16px/1.5 system-ui;background:#122025;color:#eaf3ee;margin:24px}article{border:1px solid #52706a;padding:16px;margin:12px 0}img{max-width:100%;height:auto;display:block}figure img{max-width:min(100%,360px)}label{display:block}textarea{width:min(98%,640px)}button{padding:10px;margin:8px}button:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere}"
JS="""(()=>{'use strict';const parts=location.pathname.split('/'),base='/api/art/'+parts[2]+'/'+parts[3]+'/review';const $=id=>document.getElementById(id),add=(parent,tag,text)=>{let e=document.createElement(tag);if(text!==undefined)e.textContent=text;parent.append(e);return e},msg=s=>$('status').textContent=s;let info;async function req(path,body){const opt=body?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':info.csrf},body:JSON.stringify(body)}:{};const r=await fetch(path,opt);if(!r.ok)throw Error('Request held or unconfirmed. Reload to check the durable review state.');return r.json()}async function start(){try{info=await req(base);$('scenes').replaceChildren();for(const s of info.scenes){if(info.receipts[s.id])continue;const a=add($('scenes'),'article');add(a,'h2',s.id+' · '+s.start+'–'+s.end+'s');let im=add(a,'img');im.src=base+'/candidate/'+s.id+'?candidate='+info.candidate;im.alt=s.id;for(const c of s.characters){let f=add(a,'figure');add(f,'figcaption',c.id);let ref=add(f,'img');ref.alt=c.id;ref.src=base+'/reference/'+c.id+'?candidate='+info.candidate}add(a,'pre',JSON.stringify({prompt:s.prompt,evidence:s.evidence},null,2));const rec=info.receipts[s.id];if(rec){add(a,'p','Recorded: '+rec.decision+' — '+rec.note);continue}const xs=[];for(const k of info.checks){let label=add(a,'label'),x=add(label,'input');x.type='checkbox';xs.push([k,x]);label.append(' Confirm '+k)}let n=add(a,'textarea');n.placeholder='Explain actual visible findings for this scene';for(const decision of ['approve','reject']){let b=add(a,'button','Record '+decision+' '+s.id);b.onclick=async()=>{try{b.disabled=true;await req(base+'/scene',{candidate:info.candidate,scene:s.id,image_sha256:s.image.sha256,decision,checks:xs.filter(([,x])=>x.checked).map(([k])=>k),note:n.value});await start()}catch(e){msg(e.message);b.disabled=false}}}break}$('publish').disabled=!info.scenes.every(s=>info.receipts[s.id]?.decision==='approve');msg('Verified candidates, '+Object.keys(info.receipts).length+'/'+info.scenes.length+' individually reviewed.')}catch(e){msg(e.message)}}$('publish').onclick=async()=>{try{$('publish').disabled=true;const result=await req(base+'/publish',{candidate:info.candidate,confirm:true});msg('Verified publication: '+result.scene_count+' images.')}catch(e){msg(e.message)}};void start()})();"""

def install(app,reader,art,verify):
    # Existing owner authentication, origin/CSRF verification & no-store middleware applies.
    lock=threading.RLock()
    def guarded(fn,*args):
        try:
            with lock:return fn(*args)
        except (ArtError,ArchiveError,KeyError,TypeError,ValueError,OSError) as exc:
            raise HTTPException(409,'Visual review held; no review or publication assumed confirmed.') from None
    @app.get('/review/{chapter}/{version}')
    def page(chapter:int,version:str):
        guarded(selected_row,reader,chapter,version);return HTMLResponse(HTML)
    @app.get('/assets/visual-review.css')
    def css():return Response(CSS,media_type='text/css')
    @app.get('/assets/visual-review.js')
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
    @app.post('/api/art/{chapter}/{version}/review/publish')
    async def publish_set(chapter:int,version:str,request:Request):
        body=await input_body(request);return await run_in_threadpool(guarded,publish,reader,art,chapter,version,body,verify)
