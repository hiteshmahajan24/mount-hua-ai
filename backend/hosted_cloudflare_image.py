"""Disabled-by-default, free Workers AI scene adapter, no retries or paid routing.

Pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
Model: https://developers.cloudflare.com/changelog/post/2026-01-15-flux-2-klein-4b-workers-ai/
Only a separately verified Workers Free account with dedicated usage and current
UTC-day budget may be enabled. No AI Gateway credits, Workers Paid, or key rotation.
"""
import base64, datetime, io, json, math, os, re, time, uuid
import httpx
from dataclasses import dataclass,field
from PIL import Image
from hosted_story_art import ArtError
from hosted_alt_candidate import context,upload,png_to_webp,MAX_PNG
from hosted_visual_worker import digest,canonical
from hosted_gpu_hold import gpu_hold

MODEL='@cf/black-forest-labs/flux-2-klein-4b'
MAX_DAILY_NEURONS=10000
MAX_RESPONSE=17*1024*1024
W,H=1344,768

class Held(ArtError):
    def __init__(self,code):self.code=code;super().__init__(code)

def day(stamp):return datetime.datetime.fromtimestamp(stamp,datetime.timezone.utc).date().isoformat()
@dataclass(frozen=True)
class Config:
    account:str
    token:str=field(repr=False)
    budget:int=0
    budget_day:str=''
    def valid(self,now):
        return bool(re.fullmatch('[0-9a-f]{32}',self.account) and re.fullmatch('[A-Za-z0-9_-]{20,256}',self.token) and type(self.budget) is int and 0<self.budget<=MAX_DAILY_NEURONS and self.budget_day==day(now))
    @classmethod
    def from_env(cls,now):
        # Explicit owner verification of free (not Paid), source consent, exclusive
        # usage and today's remaining quota, not just a working token/model listing.
        if os.getenv('MOUNT_HUA_CF_FREE_CONFIRMED')!='1' or os.getenv('MOUNT_HUA_CF_SOURCE_CONSENT')!='1' or os.getenv('MOUNT_HUA_CF_DEDICATED_USAGE_CONFIRMED')!='1':raise Held('cf_not_configured')
        raw=os.getenv('MOUNT_HUA_CF_NEURON_BUDGET','')
        if not re.fullmatch('[0-9]{1,5}',raw):raise Held('cf_not_configured')
        obj=cls(os.getenv('MOUNT_HUA_CF_ACCOUNT_ID',''),os.getenv('MOUNT_HUA_CF_TOKEN',''),int(raw),os.getenv('MOUNT_HUA_CF_BUDGET_UTC_DAY',''))
        if not obj.valid(now):raise Held('cf_not_configured')
        return obj

def reference_inputs(spec,refs):
    chars=spec['characters'];ids=[c['id'] for c in chars]
    if len(ids)>4 or len(set(ids))!=len(ids) or set(ids)!=set(refs):raise Held('cf_reference_coverage_invalid')
    out=[]
    for char in chars:
        name=char['id'];b=refs[name]
        if not isinstance(b,bytes) or not 1<=len(b)<=MAX_PNG:raise Held('cf_reference_invalid')
        try:
            with Image.open(io.BytesIO(b)) as im:
                if im.format!='PNG' or getattr(im,'n_frames',1)!=1 or not 1<=im.width<=4096 or not 1<=im.height<=4096:raise Held('cf_reference_invalid')
                im.load()
                if im.mode not in ('RGB','RGBA'):raise Held('cf_reference_invalid')
                transformed=max(im.size)>=512
                if transformed:
                    im.thumbnail((511,511),Image.Resampling.LANCZOS);o=io.BytesIO();im.save(o,format='PNG');part=o.getvalue()
                else:part=b
                out.append({'id':name,'region':char['region'],'original':digest(b),'sha256':digest(part),'size':im.size,'transformed':transformed,'bytes':part})
        except Held:raise
        except Exception:raise Held('cf_reference_invalid') from None
    return out

def reserve_neurons(parts):
    # Current rates per MP and earlier tile rates, plus the authenticated model
    # catalog observed 2026-12-29: USD .00115/image, .00115/output tile,
    # .000236/input tile. Treat ambiguous fixed+tile output charges as additive.
    # USD .011/1000 neurons => integer microdollar conversion (11000/1000).
    # Round upward per image. Never infer a lower charge from response success.
    def cost(w,h,out):
        mb=math.ceil(w*h/(1024*1024))*(104.20 if out else 21.48)
        tiles=math.ceil(w/512)*math.ceil(h/512)*(26.05 if out else 5.37)
        tile_count=math.ceil(w/512)*math.ceil(h/512)
        catalog_microdollars=(tile_count+1)*1150 if out else tile_count*236
        catalog_neurons=(catalog_microdollars*1000+10999)//11000
        return math.ceil(max(mb,tiles,catalog_neurons))
    return cost(W,H,True)+sum(cost(*p['size'],False) for p in parts)

def fields(spec,parts):
    prompt=spec['prompt'];negative=spec['negative'];seed=spec['seed']
    if not isinstance(prompt,str) or not isinstance(negative,str) or type(seed) is not int or not 0<=seed<=2**32-1:raise Held('cf_scene_invalid')
    placement=' '.join(f"Reference image {i} represents {p['id']}; keep its face, clothing and silhouette, on the {p['region']}." for i,p in enumerate(parts))
    # FLUX does not document a negative_prompt parameter; preserve exclusions in
    # natural language, not an undocumented argument. Visual QA remains mandatory.
    prompt=f"{prompt}\n{placement}\nAvoid: {negative}"
    if len(prompt)>6000:raise Held('cf_scene_invalid')
    return {'prompt':prompt,'width':str(W),'height':str(H),'seed':str(seed)}

def request(config,data,parts,*,post=None,clock=time.monotonic):
    if post is None:
        post=lambda url,**kw:httpx.stream("POST",url,**kw)
    # Always multipart, including a scene with no named character references.
    files=[(k,(None,v)) for k,v in data.items()]
    files.extend((f'input_image_{i}',(f'ref-{i}.png',p['bytes'],'image/png')) for i,p in enumerate(parts))
    start=clock()
    try:
        with post(f'https://api.cloudflare.com/client/v4/accounts/{config.account}/ai/run/{MODEL}',headers={'Authorization':'Bearer '+config.token},files=files,follow_redirects=False,timeout=httpx.Timeout(45,connect=5),trust_env=False) as resp:
            status=resp.status_code
            if status in (401,403):raise Held('cf_provider_denied')
            if status==429:raise Held('cf_provider_rate_limited')
            if status==503:raise Held('cf_provider_unavailable')
            if status!=200:raise Held('cf_provider_unverified')
            body=bytearray()
            for chunk in resp.iter_bytes(65536):
                if clock()-start>60 or len(body)+len(chunk)>MAX_RESPONSE:raise Held('cf_response_uncertain')
                body.extend(chunk)
            typ=resp.headers.get('Content-Type','').split(';',1)[0].strip().lower()
            if typ=='image/png':png=bytes(body)
            elif typ=='application/json':
                d=json.loads(body)
                if not isinstance(d,dict) or d.get('success') is not True or d.get('errors') or not isinstance(d.get('result'),dict) or not isinstance(d['result'].get('image'),str):raise Held('cf_response_uncertain')
                png=base64.b64decode(d['result']['image'],validate=True)
            else:raise Held('cf_response_uncertain')
            png_to_webp(png) # exact 1344x768, opaque static PNG; no resize/crop
            return png
    except Held:raise
    except Exception:raise Held('cf_response_uncertain') from None

def quota_hold(doc):
    # Independent provider only after explicit Colab usage/capacity refusal.
    h=gpu_hold(doc) or {}
    return h.get('code') in ('colab_allocate_failed_precondition','colab_allocate_resource_exhausted') and h.get('provider_status') in ('FAILED_PRECONDITION','RESOURCE_EXHAUSTED') and h.get('provider_reason') in ('QUOTA_EXCEEDED_USAGE_TIME','QUOTA_EXCEEDED','RESOURCE_EXHAUSTED','INSUFFICIENT_CAPACITY')

def idle(doc):
    return not any(r.get('state')=='running' for r in doc['jobs'].values()) and not any(r.get('state')=='running' for r in doc.get('art_jobs',{}).values())

def generate_scene(reader,ch,v,scene,body,*,config=None,clock=time.time,post=None,batch_claim=None):
    if not isinstance(body,dict) or set(body)!={'confirm','context'} or body['confirm'] is not True:raise Held('cf_confirmation_required')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene)
    if not quota_hold(q.ledger.read()[0]):raise Held('cf_scope_changed')
    if info['context']!=body['context'] or info['scene_saved'] or info['upload_pending'] or info['repair_pending']:raise Held('cf_scene_unavailable')
    pos=info['scene_index'];spec=specs[pos];parts=reference_inputs(spec,refs);data=fields(spec,parts);charge=reserve_neurons(parts)
    # One durable reservation per immutable scene, one active shared provider call.
    # Any crash/denial/uncertain response remains charged and blocks further calls.
    identity=digest(canonical({'context':info['context'],'model':MODEL,'parts':[{k:p[k] for k in ('id','original','sha256','transformed')} for p in parts]}))
    account=digest(config.account.encode());run=uuid.uuid4().hex;today=day(now)
    record={'status':'reserved','run':run,'day':today,'neurons':charge,'identity':identity,'chapter':ch,'version':v,'art_revision':row['art_revision'],'scene':scene,'model':MODEL,'references':[{k:p[k] for k in ('id','original','sha256','transformed')} for p in parts],'at':now}
    def reserve(doc):
        if not config.valid(clock()) or reader.archive.center()!=center or not quota_hold(doc):raise Held('cf_scope_changed')
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_upload','candidate_plan_hash','repair_pending')) or not idle(doc):raise Held('cf_scope_changed')
        usage=doc.setdefault('cloudflare_image_usage',{'account':account,'attempts':{},'days':{}})
        if usage.get('account')!=account or usage.get('hold') or usage.get('active') or identity in usage['attempts'] or any(a.get('chapter')==ch and a.get('version')==v and a.get('art_revision')==row['art_revision'] and a.get('scene')==scene for a in usage['attempts'].values()):raise Held('cf_provider_held')
        batch=usage.get('batch',{})
        if batch_claim is None and batch.get('status')=='running':raise Held('cf_batch_active')
        if batch_claim is not None and (batch.get('status')!='running' or batch.get('claim')!=batch_claim or batch.get('chapter')!=ch or batch.get('version')!=v or batch.get('art_revision')!=row['art_revision'] or batch.get('plan_hash')!=info['identity']['plan_hash'] or batch.get('day')!=today or batch.get('budget')!=config.budget or batch.get('center')!=center):raise Held('cf_batch_fenced')
        spent=usage['days'].get(today,0)
        if type(spent) is not int or spent<0 or spent+charge>config.budget:raise Held('cf_budget_exhausted')
        usage['days'][today]=spent+charge;usage['attempts'][identity]=record;usage['active']=run
        return True,True
    q.ledger.mutate(reserve)
    def finish(status,code=None):
        def op(doc):
            usage=doc.get('cloudflare_image_usage',{});old=usage.get('attempts',{}).get(identity,{})
            if usage.get('active')!=run or old.get('run')!=run or old.get('status')!='reserved':raise Held('cf_receipt_uncertain')
            old.update(status=status,finished_at=clock());usage.pop('active')
            if code:old['code']=code;usage['hold']={'code':code,'at':clock()}
            return True,None
        q.ledger.mutate(op)
    try:
        png=request(config,data,parts,post=post)
        # Revalidate identical context in existing encrypted intake; a race is held,
        # never regenerate. Actual local run ID, not a fabricated provider ID.
        origin={'provider':'Cloudflare Workers AI','model':MODEL,'generation_id':'client-'+run,'reference_conditioned':True,'notes':'Exact approved refs as applicable; '+str(sum(p['transformed'] for p in parts))+' full-frame references resized within documented 511px limit; provider fixed four steps; native requested 1344x768; no crop. Client receipt ID, not provider ID.'}
        result=upload(reader,ch,v,scene,{'context':info['context'],'png_base64':base64.b64encode(png).decode(),'png_sha256':digest(png),'provenance':origin,'confirm':True})
        if result.get('qa_required') is not True or result.get('published') is not False:raise Held('cf_storage_uncertain')
    except Held as e:
        finish('failed',e.code);raise
    except Exception:
        finish('failed','cf_storage_uncertain');raise Held('cf_storage_uncertain') from None
    finish('complete');return {**result,'reserved_neurons':charge}


def start_batch(reader,ch,v,scene,body,*,config=None,clock=time.time):
    """Owner grant for one fixed 296 plan and current UTC budget. No provider call."""
    if not isinstance(body,dict) or set(body)!={'confirm','context','resume'} or body['confirm'] is not True or type(body['resume']) is not bool or ch!=296:raise Held('cf_confirmation_required')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene)
    if info['context']!=body['context'] or info['upload_pending'] or row.get('candidate_upload') or row.get('repair_pending') or info['done']>=info['total'] or not 1<=len(specs)<=120:raise Held('cf_scene_unavailable')
    account=digest(config.account.encode());claim=uuid.uuid4().hex;today=day(now);ph=info['identity']['plan_hash']
    scope={'chapter':ch,'version':v,'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':ph,'center':center,'total':len(specs)}
    def op(doc):
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not config.valid(clock()) or not quota_hold(doc) or not idle(doc) or reader.archive.center()!=center or not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_upload','candidate_plan_hash','repair_pending')):raise Held('cf_scope_changed')
        usage=doc.setdefault('cloudflare_image_usage',{'account':account,'attempts':{},'days':{}})
        if usage.get('account')!=account or usage.get('hold') or usage.get('active'):raise Held('cf_provider_held')
        prior=usage.get('batch')
        if prior and (not body['resume'] or any(prior.get(k)!=val for k,val in scope.items()) or prior.get('status') not in ('running','paused')):raise Held('cf_batch_already_granted')
        if not prior and body['resume']:raise Held('cf_batch_already_granted')
        if usage['days'].get(today,0)>=config.budget:raise Held('cf_budget_exhausted')
        # An explicit resume fences a prior idle-between-scenes claim at CAS.
        # If any previous call is reserved or uncertain, the active/hold gate
        # above blocks resume. No expiry-based takeover or provider retry.
        history=usage.setdefault('batch_history',[])
        if prior:
            if len(history)>=120:raise Held('cf_batch_history_bound')
            history.append(dict(prior))
        usage['batch']={**scope,'status':'running','claim':claim,'day':today,'budget':config.budget,'started_at':now}
        return True,dict(usage['batch'])
    return q.ledger.mutate(op)

def run_batch(reader,grant,*,config=None,clock=time.time,post=None):
    """Process actual eligible scenes only; save each before advancing. No polling."""
    q=reader.broker.art_queue;claim=grant['claim'];ch=grant['chapter'];v=grant['version']
    def stop(state,reason):
        def op(doc):
            usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
            if batch.get('claim')!=claim or batch.get('status')!='running':return False,None
            # A still-active reservation is ambiguous; keep it and don't resume.
            batch.update(status=state,reason=reason,finished_at=clock())
            return True,None
        q.ledger.mutate(op)
    try:
        config=config or Config.from_env(clock())
        for i in range(1,grant['total']+1):
            doc=q.ledger.read()[0];usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
            if batch.get('claim')!=claim or batch.get('status')!='running':return
            if not config.valid(clock()) or day(clock())!=grant['day'] or config.budget!=grant['budget'] or usage.get('hold') or usage.get('active') or not quota_hold(doc) or not idle(doc) or reader.archive.center()!=grant['center']:raise Held('cf_batch_scope_held')
            scene=f'scene-{i:03d}'
            _,_,row,center,specs,_,_,info=context(reader,ch,v,scene)
            if row['art_revision']!=grant['art_revision'] or row['cue_hash']!=grant['cue_hash'] or info['identity']['plan_hash']!=grant['plan_hash'] or len(specs)!=grant['total'] or info['upload_pending'] or row.get('candidate_upload') or row.get('repair_pending'):raise Held('cf_batch_scope_held')
            if info['scene_saved']:continue
            generate_scene(reader,ch,v,scene,{'confirm':True,'context':info['context']},config=config,clock=clock,post=post,batch_claim=claim)
        doc=q.ledger.read()[0];row=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
        if row.get('art_revision')!=grant['art_revision'] or row.get('done')!=grant['total'] or row.get('total')!=grant['total'] or row.get('state')!='review_required':raise Held('cf_batch_completion_unverified')
        stop('complete','visual_qa_required')
    except Held as exc:
        stop('paused',exc.code)
    except Exception:
        stop('paused','cf_batch_state_uncertain')

def batch_status(reader,ch,v):
    doc=reader.broker.art_queue.ledger.read()[0];usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
    if batch.get('chapter')!=ch or batch.get('version')!=v:return {'state':'not_granted'}
    row=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
    if row.get('art_revision')!=batch.get('art_revision') or reader.archive.center()!=batch.get('center'):return {'state':'scope_changed'}
    return {'state':batch['status'],'reason':batch.get('reason'),'done':row.get('done',0),'total':batch['total'],'reserved_neurons':usage.get('days',{}).get(batch['day'],0),'budget':batch['budget'],'utc_day':batch['day'],'active_request':bool(usage.get('active')),'provider_held':bool(usage.get('hold')),'qa_required':True}
