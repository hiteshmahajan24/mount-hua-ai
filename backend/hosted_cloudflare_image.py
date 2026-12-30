"""Disabled-by-default, free Workers AI scene adapter, no retries or paid routing.

Pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
Model: https://developers.cloudflare.com/changelog/post/2026-01-15-flux-2-klein-4b-workers-ai/
Only a separately verified Workers Free account with dedicated usage and current
UTC-day budget may be enabled. No AI Gateway credits, Workers Paid, or key rotation.
"""
import base64, datetime, io, json, math, os, re, time, uuid, hmac, hashlib, threading
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import httpx
from dataclasses import dataclass,field
from PIL import Image
from hosted_story_art import ArtError
from hosted_alt_candidate import context,upload,png_to_webp,MAX_PNG,AlternateContextCache
from hosted_visual_worker import digest,canonical
from hosted_gpu_hold import gpu_hold
from services.private_archive import ArchiveError

MODEL='@cf/black-forest-labs/flux-2-klein-4b'
MAX_DAILY_NEURONS=10000
MAX_RESPONSE=17*1024*1024
W,H=1344,768
PROMPT_REVISION='grounded-manhwa-v1'
PROMPT_REVISION_V2='grounded-distinct-cast-v2'
PROMPT_V2_FLAG='MOUNT_HUA_CF_PROMPT_V2_ENABLED'
# Anchors are tied to the exact owner-approved original bytes, never guessed
# from the character name or a provider-generated face. Scene-specific wardrobe,
# wounds, expression and weapon state still belong to the reviewed scene.
V2_IDENTITY_ANCHORS={
    ('chung_myung','73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5'):'Dark high ponytail, red eyes when readable, black/crimson martial robe; exact distinct face.',
    ('lee_song_baek','0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25'):'Indigo eyes, swept dark hair, silver-blue lozenge bun ornament, exactly two flat white hair ribbons attached behind it, ivory/navy robe; hair ties, not scarf/bandage.',
}
V2_EXACT_DRAFT_PREFIX='Original high quality Korean martial arts comic illustration, cinematic widescreen 16:9, crisp expressive 2D colored linework, restrained refined cel shadows, painterly depth, coherent muted colors, realistic period clothing and anatomy. Match each actual approved original character sheet exactly for face, hairstyle, costume, body proportions and insignia only within its assigned region; never borrow another identity. Unknown people remain anonymous silhouettes, cropped backs or blurred crowd. '
MAX_PARALLEL=3  # Only explicitly granted new batches. Legacy grants remain serial.

class Held(ArtError):
    def __init__(self,code):self.code=code;super().__init__(code)

def valid_bearer(token):
    # Existing API keys remain accepted; Cloudflare's scoped OAuth cfoat_
    # access token can include periods. Never accept arbitrary dotted strings,
    # whitespace/control characters or header delimiters.
    return isinstance(token,str) and bool(re.fullmatch('[A-Za-z0-9_-]{20,256}',token) or re.fullmatch('cfoat_[A-Za-z0-9_.-]{14,250}',token))

def day(stamp):return datetime.datetime.fromtimestamp(stamp,datetime.timezone.utc).date().isoformat()
@dataclass(frozen=True)
class Config:
    account:str
    token:str=field(repr=False)
    budget:int=0
    budget_day:str=''
    face_crops:dict=field(default_factory=dict)
    scene_face_crops:dict=field(default_factory=dict)
    crop_plan_hash:str=''
    crop_art_revision:str=''
    def valid(self,now):
        return bool(re.fullmatch('[0-9a-f]{32}',self.account) and valid_bearer(self.token) and type(self.budget) is int and 0<self.budget<=MAX_DAILY_NEURONS and self.budget_day==day(now))
    @classmethod
    def from_env(cls,now):
        # Explicit owner verification of free (not Paid), source consent, exclusive
        # usage and today's remaining quota, not just a working token/model listing.
        if os.getenv('MOUNT_HUA_CF_FREE_CONFIRMED')!='1' or os.getenv('MOUNT_HUA_CF_SOURCE_CONSENT')!='1' or os.getenv('MOUNT_HUA_CF_DEDICATED_USAGE_CONFIRMED')!='1':raise Held('cf_not_configured')
        raw=os.getenv('MOUNT_HUA_CF_NEURON_BUDGET','')
        if not re.fullmatch('[0-9]{1,5}',raw):raise Held('cf_not_configured')
        try:
            crops=validate_crop_config(json.loads(os.getenv('MOUNT_HUA_CF_FACE_CROPS_JSON','{}')))
            selections=validate_crop_selection(json.loads(os.getenv('MOUNT_HUA_CF_SCENE_FACE_CROPS_JSON','{}')),crops)
        except (ValueError,TypeError,Held):raise Held('cf_reference_crop_invalid') from None
        obj=cls(os.getenv('MOUNT_HUA_CF_ACCOUNT_ID',''),os.getenv('MOUNT_HUA_CF_TOKEN',''),int(raw),os.getenv('MOUNT_HUA_CF_BUDGET_UTC_DAY',''),crops,selections,os.getenv('MOUNT_HUA_CF_CROP_PLAN_HASH',''),os.getenv('MOUNT_HUA_CF_CROP_ART_REVISION',''))
        if not obj.valid(now):raise Held('cf_not_configured')
        if crops and (not re.fullmatch('[0-9a-f]{64}',obj.crop_plan_hash) or not re.fullmatch('[0-9a-f]{32}',obj.crop_art_revision)):raise Held('cf_reference_crop_invalid')
        return obj

def validate_crop_config(crops):
    # Owner-verified crop metadata only: an exact original PNG hash and box.
    # No automated face search, arbitrary crop or stale reference revision.
    if not isinstance(crops,dict) or len(crops)>100:raise Held('cf_reference_crop_invalid')
    for name,record in crops.items():
        if not isinstance(name,str) or not re.fullmatch('[a-z0-9_-]{1,48}',name) or not isinstance(record,dict) or set(record)!={'sha256','box'} or not isinstance(record['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',record['sha256']):raise Held('cf_reference_crop_invalid')
        box=record['box']
        if not isinstance(box,list) or len(box)!=4 or any(type(x) is not int or not 0<=x<=4096 for x in box) or not box[0]<box[2] or not box[1]<box[3]:raise Held('cf_reference_crop_invalid')
    return crops

def validate_crop_selection(selections,crops):
    if not isinstance(selections,dict) or len(selections)>120:raise Held('cf_reference_crop_invalid')
    for scene,names in selections.items():
        if not isinstance(scene,str) or not re.fullmatch('scene-[0-9]{3}',scene) or not isinstance(names,list) or any(not isinstance(n,str) or n not in crops for n in names) or len(set(names))!=len(names):raise Held('cf_reference_crop_invalid')
    return selections

def select_crops(spec,config):
    crops=validate_crop_config(config.face_crops);selection=validate_crop_selection(config.scene_face_crops,crops)
    if spec['id'] not in selection:return crops
    ids={c['id'] for c in spec['characters']};names=selection[spec['id']]
    if any(n not in ids for n in names):raise Held('cf_reference_crop_invalid')
    return {name:crops[name] for name in names}

def verify_crop_scope(config,row):
    if config.face_crops and (row.get('art_revision')!=config.crop_art_revision or row.get('owner_plan_import',{}).get('plan_sha256')!=config.crop_plan_hash or row.get('owner_plan_import',{}).get('scene_review_policy')!='all_grounded_scene_changes_v1'):raise Held('cf_reference_crop_scope_changed')

def reference_inputs(spec,refs,crops=None):
    chars=spec['characters'];ids=[c['id'] for c in chars];crops=validate_crop_config({} if crops is None else crops)
    if len(ids)>4 or len(set(ids))!=len(ids) or set(ids)!=set(refs):raise Held('cf_reference_coverage_invalid')
    if len(ids)+sum(name in crops for name in ids)>4:raise Held('cf_reference_crop_capacity')
    out=[];faces=[]
    for char in chars:
        name=char['id'];b=refs[name]
        if not isinstance(b,bytes) or not 1<=len(b)<=MAX_PNG:raise Held('cf_reference_invalid')
        try:
            with Image.open(io.BytesIO(b)) as im:
                if im.format!='PNG' or getattr(im,'n_frames',1)!=1 or not 1<=im.width<=4096 or not 1<=im.height<=4096:raise Held('cf_reference_invalid')
                im.load()
                if im.mode not in ('RGB','RGBA'):raise Held('cf_reference_invalid')
                original=digest(b)
                def part(image,kind,box=None):
                    transformed=kind=='face_crop' or max(image.size)>510
                    if transformed:
                        image=image.convert('RGB');image.thumbnail((510,510),Image.Resampling.LANCZOS);o=io.BytesIO();image.save(o,format='PNG');raw=o.getvalue()
                    else:raw=b
                    return {'id':name,'region':char['region'],'original':original,'sha256':digest(raw),'size':list(image.size),'transformed':transformed,'kind':kind,'crop_box':box,'bytes':raw}
                out.append(part(im.copy(),'full_sheet'))
                if name in crops:
                    crop=crops[name];box=crop['box']
                    if crop['sha256']!=original or box[2]>im.width or box[3]>im.height:raise Held('cf_reference_crop_invalid')
                    faces.append(part(im.crop(tuple(box)), 'face_crop',box))
        except Held:raise
        except Exception:raise Held('cf_reference_invalid') from None
    return out+faces

def reference_receipt(parts):
    return [{k:p[k] for k in ('id','original','sha256','transformed','kind','crop_box','size')} for p in parts]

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

def _fields_v1(spec,parts,evidence):
    prompt=spec['prompt'];negative=spec['negative'];seed=spec['seed']
    if not isinstance(prompt,str) or not isinstance(negative,str) or type(seed) is not int or not 0<=seed<=2**32-1:raise Held('cf_scene_invalid')
    # Exact validated plan-derived semantic state. No raw story text, dialogue,
    # or uncited imagined events are sent. Source prompt and evidence are data.
    if not isinstance(evidence,list) or not evidence:raise Held('cf_scene_grounding_invalid')
    state=evidence[0].get('semantic',{});keys={'location','cast','action','memory','emotion'}
    if not isinstance(state,dict) or set(state)!=keys or any(not isinstance(state[k],str) or len(state[k])>160 for k in keys-{'cast'}) or not isinstance(state['cast'],list) or sorted(state['cast'])!=sorted(c['id'] for c in spec['characters']):raise Held('cf_scene_grounding_invalid')
    for item in evidence:
        other=item.get('semantic',{})
        if not isinstance(other,dict) or set(other)!=keys or any(other[k]!=state[k] for k in keys-{'cast'}) or sorted(other['cast'])!=sorted(state['cast']):raise Held('cf_scene_grounding_invalid')
    placement=[]
    for i,p in enumerate(parts):
        if p['kind']=='full_sheet':placement.append(f"Reference image {i}: {p['id']} is ONE character, use face, period hairstyle, costume, silhouette from this sheet. Place in normalized [left,top,right,bottom] frame region {p['region']}. Do not draw multiple views or duplicate the character.")
        else:placement.append(f"Reference image {i}: focused face of the SAME {p['id']}, for facial identity only; not another character, not the composition.")
    lock=("STYLE: 2D Korean martial-arts manhwa illustrated panel, expressive ink linework, hand-painted cel shading, painterly natural environments, period wuxia robes and architecture. "
          "Not photography, live action, photoreal render, 3D/CGI, modern gym, exercise mats, contemporary sportswear or metal gym equipment. "
          "COMPOSITION: depict the specific grounded action and staging, not generic portraits or reference sheets. Orient eyes, head and body toward the action's described target; no viewer-facing pose unless the scene explicitly calls for it. "
          "Distinct characters maintain their own identity and approved regions, no duplicate faces or bodies. Natural anatomy and hands, cinematic staging and clear readable silhouettes; if the grounded action requires distant figures, keep them distant and distinct.")
    assembled=f"{lock}\nGROUNDED SCENE: {json.dumps(state,ensure_ascii=False,separators=(',',':'))}\nEXACT APPROVED VISUAL PROMPT: {prompt}\n" + ' '.join(placement) + f"\nAvoid: {negative}"
    if len(assembled)>7000:raise Held('cf_scene_invalid')
    return {'prompt':assembled,'width':str(W),'height':str(H),'seed':str(seed)}

def selected_prompt_revision():
    return PROMPT_REVISION_V2 if os.getenv(PROMPT_V2_FLAG)=='1' else PROMPT_REVISION

def _natural_region(region):
    if not isinstance(region,list) or len(region)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in region):raise Held('cf_reference_coverage_invalid')
    l,t,r,b=region
    if not 0<=l<r<=1 or not 0<=t<b<=1:raise Held('cf_reference_coverage_invalid')
    x=(l+r)/2;y=(t+b)/2;h='screen-left' if x<.4 else 'screen-right' if x>.6 else 'screen-center'
    vertical='upper' if y<.36 else 'lower' if y>.64 else 'middle'
    return f'{h}, {vertical} frame (exact normalized bounds {l:.3f},{t:.3f},{r:.3f},{b:.3f})'

def fields(spec,parts,evidence,*,revision=PROMPT_REVISION):
    # Legacy grants retain their exact original prompt. V2 is explicit and
    # never rewrites source cues, scene identities or previous requests.
    legacy=_fields_v1(spec,parts,evidence)
    if revision==PROMPT_REVISION:return legacy
    if revision!=PROMPT_REVISION_V2:raise Held('cf_prompt_revision_invalid')
    state=evidence[0]['semantic'];chars=spec['characters'];ids=[c['id'] for c in chars]
    if len(ids)!=len(set(ids)) or len(parts)>4:raise Held('cf_reference_coverage_invalid')
    mapping={name:{'sheet':None,'face':None} for name in ids};originals=set()
    h64=lambda x:isinstance(x,str) and bool(re.fullmatch('[0-9a-f]{64}',x))
    for i,p in enumerate(parts):
        if not isinstance(p,dict) or p.get('id') not in mapping or p.get('kind') not in ('full_sheet','face_crop') or not h64(p.get('original')) or not h64(p.get('sha256')) or not isinstance(p.get('bytes'),bytes) or digest(p['bytes'])!=p['sha256']:raise Held('cf_reference_coverage_invalid')
        c=next(x for x in chars if x['id']==p['id'])
        if p.get('region')!=c['region']:raise Held('cf_reference_coverage_invalid')
        slot='sheet' if p['kind']=='full_sheet' else 'face'
        if mapping[p['id']][slot] is not None:raise Held('cf_reference_coverage_invalid')
        mapping[p['id']][slot]=(i,p)
    roles=[]
    for j,c in enumerate(chars):
        name=c['id'];m=mapping[name];sheet=m['sheet'];face=m['face']
        if not sheet or sheet[1]['original'] in originals or face and face[1]['original']!=sheet[1]['original']:raise Held('cf_reference_coverage_invalid')
        originals.add(sheet[1]['original']);i,p=sheet;label=name.replace('_',' ').replace('-',' ').title()
        if name=='lee_song_baek':label='Lee Song-Baek'
        if name=='jin_geum_ryong':label='Jin Geum-Ryong'
        line=f'Actor {chr(65+j)} = {label} ({name}), image {i} / input_image_{i}: ONE identity, {_natural_region(c["region"])}. Use only this sheet for this actor’s face, hair and costume.'
        if face:line+=f' Image {face[0]} / input_image_{face[0]} is a close-up of this SAME actor {chr(65+j)}'+'; facial detail only, no extra body or copied pose.'
        anchor=V2_IDENTITY_ANCHORS.get((name,p['original']))
        if anchor:line+=' '+anchor
        roles.append(line)
    # Only remove the exact repeated boilerplate from the reviewed 298 draft.
    # Keep every approved scene-specific word, including hair/weapon/bandage
    # continuity; there is no summarizer or arbitrary truncation.
    exact=spec['prompt']
    if exact.startswith(V2_EXACT_DRAFT_PREFIX):exact=exact[len(V2_EXACT_DRAFT_PREFIX):]
    cardinality=(f'Exactly {len(ids)} distinct named actors, each present once in the frame: '+', '.join(c['id'] for c in chars)+'.' if ids else 'Zero named actors in this scene; anonymous background figures only if specified by the approved scene.')
    intro=f'One coherent 16:9 illustrated scene. {cardinality} Source moment: {state["action"]}; setting: {state["location"]}; time/memory: {state["memory"]}; emotion: {state["emotion"]}.'
    action='EXACT ACTION, CAMERA AND CONTINUITY: '+exact
    separation='One body per actor, each distinct face/hair/costume; sheets and crops are identity guides, not layout. Separate silhouettes with source-directed gaze and interaction. Scene-specific weapon, injury and costume states override the sheet.'
    style='STYLE: original 2D Korean martial-arts manhwa, expressive ink, refined cel shadows, painterly depth, natural anatomy. One period-authentic camera frame; non-cast figures anonymous only as source specifies.'
    assembled='\n'.join([intro,*roles,action,separation,style,'EXACT EXCLUSIONS / CONTINUITY: '+spec['negative']])
    if len(assembled)>7000:raise Held('cf_scene_invalid')
    # Official FLUX.2 Klein multipart permits only prompt, image slots, width,
    # height, seed and optional guidance; retain the existing guidance default.
    return {**legacy,'prompt':assembled}

def normalize_provider_image(raw):
    if not isinstance(raw,bytes) or not 1<=len(raw)<=MAX_PNG:raise Held('cf_response_uncertain')
    try:
        with Image.open(io.BytesIO(raw)) as im:
            fmt=im.format
            if fmt not in ('PNG','JPEG') or im.size!=(W,H) or getattr(im,'n_frames',1)!=1 or im.mode not in ('RGB','RGBA'):raise Held('cf_response_uncertain')
            im.load()
            if im.mode=='RGBA' and im.getextrema()[3]!=(255,255):raise Held('cf_response_uncertain')
            if fmt=='PNG':png=raw
            else:
                out=io.BytesIO();im.convert('RGB').save(out,format='PNG');png=out.getvalue()
        png_to_webp(png)
        return png,{'original_provider_image_sha256':digest(raw),'original_provider_format':fmt,'original_provider_dimensions':[W,H],'converted_png_sha256':digest(png),'conversion':'lossless_decoded_pixels_to_png' if fmt=='JPEG' else 'none'}
    except Held:raise
    except Exception:raise Held('cf_response_uncertain') from None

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
            if status==401:
                if explicit_invalid_bearer_challenge(resp.headers.get('WWW-Authenticate','')):raise Held('cf_provider_invalid_token')
                raise Held('cf_provider_unauthenticated_unverified')
            if status==403:raise Held('cf_provider_denied')
            if status==429:raise Held('cf_provider_rate_limited')
            if status==503:raise Held('cf_provider_unavailable')
            if status!=200:raise Held('cf_provider_unverified')
            body=bytearray()
            for chunk in resp.iter_bytes(65536):
                if clock()-start>60 or len(body)+len(chunk)>MAX_RESPONSE:raise Held('cf_response_uncertain')
                body.extend(chunk)
            typ=resp.headers.get('Content-Type','').split(';',1)[0].strip().lower()
            if typ in ('image/png','image/jpeg'):png=bytes(body)
            elif typ=='application/json':
                d=json.loads(body)
                if not isinstance(d,dict) or d.get('success') is not True or d.get('errors') or not isinstance(d.get('result'),dict) or not isinstance(d['result'].get('image'),str):raise Held('cf_response_uncertain')
                png=base64.b64decode(d['result']['image'],validate=True)
            else:raise Held('cf_response_uncertain')
            normalized,media=normalize_provider_image(png)
            if typ in ('image/png','image/jpeg') and media['original_provider_format']!=('PNG' if typ=='image/png' else 'JPEG'):raise Held('cf_response_uncertain')
            return normalized,media
    except Held:raise
    except Exception:raise Held('cf_response_uncertain') from None

def quota_hold(doc):
    # Independent provider only after explicit Colab usage/capacity refusal.
    h=gpu_hold(doc) or {}
    return h.get('code') in ('colab_allocate_failed_precondition','colab_allocate_resource_exhausted') and h.get('provider_status') in ('FAILED_PRECONDITION','RESOURCE_EXHAUSTED') and h.get('provider_reason') in ('QUOTA_EXCEEDED_USAGE_TIME','QUOTA_EXCEEDED','RESOURCE_EXHAUSTED','INSUFFICIENT_CAPACITY')

def idle(doc):
    return not any(r.get('state')=='running' for r in doc['jobs'].values()) and not any(r.get('state')=='running' for r in doc.get('art_jobs',{}).values())

def active_runs(usage):
    """Durable exact parallel reservations. Unknown/malformed state is held."""
    runs=usage.get('active_runs',{})
    attempts=usage.get('attempts',{})
    if not isinstance(runs,dict) or len(runs)>MAX_PARALLEL or not isinstance(attempts,dict):raise Held('cf_provider_held')
    for run,identity in runs.items():
        if (not isinstance(run,str) or not re.fullmatch('[0-9a-f]{32}',run)
            or not isinstance(identity,str) or not re.fullmatch('[0-9a-f]{64}',identity)):raise Held('cf_provider_held')
        old=attempts.get(identity,{})
        if not isinstance(old,dict) or old.get('run')!=run or old.get('status')!='reserved' or old.get('identity')!=identity:raise Held('cf_provider_held')
    return runs

def provider_active(usage):
    return bool(usage.get('active')) or bool(active_runs(usage))

def dispatch_stopped(reader,stop):
    shutdown=getattr(reader.broker,'stop_event',None)
    return stop is not None and stop.is_set() or shutdown is not None and shutdown.is_set()

def credential_fingerprint(queue,config):
    """Private keyed equality evidence only. Never expose in route/status/logs."""
    key=queue.ledger.key
    if not isinstance(key,bytes) or len(key)!=32:raise Held('cf_credential_evidence_unavailable')
    return hmac.new(key,b'mount-hua-cloudflare-credential-v1\0'+config.token.encode(),hashlib.sha256).hexdigest()

def reserve_scene(reader,ch,v,scene,body,*,config=None,clock=time.time,batch_claim=None,batch_runner=None,parallel=False,stop=None,_prepared=None,context_cache=None):
    """Prepare and CAS-charge one exact scene before any outbound inference."""
    if not isinstance(body,dict) or set(body)!={'confirm','context'} or body['confirm'] is not True:raise Held('cf_confirmation_required')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    if dispatch_stopped(reader,stop):raise Held('cf_dispatch_stopped_before_request')
    # The batch coordinator can consume its immediately prepared private
    # context once. Browser callers cannot supply it. Verify its exact
    # scope/references and reread the authenticated registry before CAS,
    # avoiding another full cue/ref download for the same scene.
    if ch!=296 and (ch not in (297,298) or batch_claim is None or batch_runner is None):raise Held('cf_forward_batch_required')
    if _prepared is not None and (batch_claim is None or batch_runner is None):raise Held('cf_scene_unavailable')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene,cache=context_cache) if _prepared is None else _prepared
    ident=info['identity'];pos=info['scene_index']
    if (q is not reader.broker.art_queue or w is not reader.broker.visual_worker or ident.get('chapter')!=ch or ident.get('version')!=v
        or ident.get('art_revision')!=row['art_revision'] or ident.get('cue_hash')!=row['cue_hash'] or not 0<=pos<len(specs)
        or ident.get('scene')!=specs[pos] or specs[pos]['id']!=scene or ident.get('references')!={k:digest(b) for k,b in refs.items()}
        or info['context']!=digest(canonical(ident))):raise Held('cf_scope_changed')
    if digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=info.get('registry_sha256'):raise Held('cf_scope_changed')
    if not quota_hold(q.ledger.read()[0]):raise Held('cf_scope_changed')
    if info['context']!=body['context'] or info['scene_saved'] or info['upload_pending'] or info['repair_pending']:raise Held('cf_scene_unavailable')
    verify_crop_scope(config,row)
    pos=info['scene_index'];spec=specs[pos];parts=reference_inputs(spec,refs,select_crops(spec,config));data=fields(spec,parts,info['evidence']);charge=reserve_neurons(parts)
    # One durable reservation per immutable scene, regardless of provider
    # prompt identity or batch concurrency. No charge refund on uncertainty.
    identity=digest(canonical({'context':info['context'],'model':MODEL,'prompt_revision':PROMPT_REVISION,'prompt_sha256':digest(data['prompt'].encode()),'parts':reference_receipt(parts)}))
    account=digest(config.account.encode());run=uuid.uuid4().hex;today=day(now)
    record={'status':'reserved','run':run,'day':today,'neurons':charge,'identity':identity,'chapter':ch,'version':v,'art_revision':row['art_revision'],'scene':scene,'model':MODEL,'references':reference_receipt(parts),'prompt_revision':PROMPT_REVISION,'prompt_sha256':digest(data['prompt'].encode()),'exact_visual_prompt':data['prompt'],'seed':spec['seed'],'at':now,'credential_fingerprint':credential_fingerprint(q,config)}
    if batch_claim is not None:record.update(batch_claim=batch_claim,batch_runner=batch_runner,parallel=parallel)
    def reserve(doc):
        from hosted_forward_owner_plan import forward_stage_busy,forward_approved_stage
        if forward_stage_busy(doc):raise Held('cf_forward_metadata_stage_active')
        if dispatch_stopped(reader,stop):raise Held('cf_dispatch_stopped_before_request')
        if not config.valid(clock()) or reader.archive.center()!=center or not quota_hold(doc):raise Held('cf_scope_changed')
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_upload','candidate_plan_hash','repair_pending','owner_plan_import','semantic_bound','total')) or not idle(doc) or q.forward_priority_blocked(doc,old):raise Held('cf_scope_changed')
        usage=doc.setdefault('cloudflare_image_usage',{'account':account,'attempts':{},'days':{}})
        runs=active_runs(usage)
        if usage.get('account')!=account or usage.get('hold') or usage.get('analytics_block',{}).get('day')==today or usage.get('active') or identity in usage['attempts'] or any(a.get('chapter')==ch and a.get('version')==v and a.get('art_revision')==row['art_revision'] and a.get('scene')==scene for a in usage['attempts'].values()):raise Held('cf_provider_held')
        batch=usage.get('batch',{})
        if ch>296 and (not forward_approved_stage(q,doc,old,ch,v,center) or batch.get('forward_crop_scope')!=forward_crop_scope(w,old,specs,config)):raise Held('cf_forward_scope_not_verified')
        if batch_claim is None and batch.get('status')=='running':raise Held('cf_batch_active')
        if batch_claim is not None and (batch.get('status')!='running' or batch.get('claim')!=batch_claim or batch.get('runner')!=batch_runner or batch.get('chapter')!=ch or batch.get('version')!=v or batch.get('art_revision')!=row['art_revision'] or batch.get('plan_hash')!=info['identity']['plan_hash'] or batch.get('day')!=today or batch.get('budget')!=config.budget or batch.get('center')!=center):raise Held('cf_batch_fenced')
        if parallel:
            limit=batch.get('parallelism',1)
            if batch_claim is None or type(limit) is not int or not 2<=limit<=MAX_PARALLEL or len(runs)>=limit:raise Held('cf_provider_held')
            if any(usage['attempts'][value].get('batch_claim')!=batch_claim or usage['attempts'][value].get('batch_runner')!=batch_runner for value in runs.values()):raise Held('cf_provider_held')
        elif runs:raise Held('cf_provider_held')
        spent=usage['days'].get(today,0);effective=effective_spend(usage,today,config.budget)
        if type(spent) is not int or spent<0 or effective+charge>config.budget:raise Held('cf_budget_exhausted')
        usage['days'][today]=spent+charge;usage['attempts'][identity]=record
        if parallel:usage.setdefault('active_runs',{})[run]=identity
        else:usage['active']=run
        return True,True
    q.ledger.mutate(reserve)
    return {'q':q,'reader':reader,'ch':ch,'v':v,'scene':scene,'center':center,'row':row,'info':info,'spec':spec,'parts':parts,'data':data,'charge':charge,'identity':identity,'run':run,'parallel':parallel,'batch_claim':batch_claim,'batch_runner':batch_runner,'config':config,'context_cache':context_cache}

REPAIR_DEFECTS=frozenset(('action_gaze','character_identity','period_style','composition','anatomy','costume','duplicate_character','source_grounding','other_reviewed_visual_defect'))

def reserve_repair(reader,ch,v,scene,body,*,config=None,clock=time.time):
    """One owner-approved corrective image for a verified QA-rejected revision.
    Initial/rejected assets and all sibling approvals survive. No retry of an
    attempted provider call; each new correction requires a new actual QA rejection.
    """
    keys={'confirm','correction_reviewed','candidate','image_sha256','review_sha256','defect','correction'}
    if not isinstance(body,dict) or set(body)!=keys or body['confirm'] is not True or body['correction_reviewed'] is not True or ch!=296 or not isinstance(body['defect'],str) or body['defect'] not in REPAIR_DEFECTS or not isinstance(body['correction'],str) or not 3<=len(body['correction'].strip())<=400 or any(ord(c)<32 for c in body['correction']):raise Held('cf_repair_confirmation_required')
    if any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{64}',body[k]) for k in ('candidate','image_sha256','review_sha256')):raise Held('cf_repair_identity_invalid')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now) or dispatch_stopped(reader,None):raise Held('cf_not_configured')
    from hosted_visual_qa import partial_snapshot,scene_fingerprint,selected_candidate_receipt,signature
    center,q,row,fp,detail,_,_=partial_snapshot(reader,ch,v,scene)
    old_review=row.get('qa_scene_receipts',{}).get(scene)
    if fp!=body['candidate'] or detail['image']['sha256']!=body['image_sha256'] or not old_review or old_review.get('decision')!='reject' or old_review.get('image_sha256')!=body['image_sha256'] or digest(canonical(old_review))!=body['review_sha256']:raise Held('cf_repair_identity_invalid')
    if old_review.get('scope')=='exact_scene_qa_v1' and old_review.get('candidate')!=fp:raise Held('cf_repair_identity_invalid')
    if old_review.get('scope')!='exact_scene_qa_v1' and old_review.get('candidate') not in [signature(row),*row.get('qa_prior_candidate_signatures',[])]:raise Held('cf_repair_identity_invalid')
    cache=AlternateContextCache();q2,w,selected_row,focus,specs,timings,refs,info=context(reader,ch,v,scene,cache=cache)
    if q2 is not q or focus!=center or selected_row!=row or not info['scene_saved'] or info['upload_pending'] or info['repair_pending']:raise Held('cf_repair_identity_invalid')
    verify_crop_scope(config,row)
    pos,previous_receipt,prior_attempt=selected_candidate_receipt(row,scene);attempt=prior_attempt+1
    if not 1<=attempt<=5:raise Held('cf_repair_limit')
    spec=specs[pos];parts=reference_inputs(spec,refs,select_crops(spec,config));data=fields(spec,parts,info['evidence'])
    # Same exact grounded source, seed and selected reference mapping; the
    # correction is a separately reviewed description of a visual defect only.
    # Do not introduce new character, scene, action, location or story event.
    note=old_review.get('note','')
    if not isinstance(note,str) or not 3<=len(note.strip())<=500:raise Held('cf_repair_identity_invalid')
    correction=body['correction'].strip()
    data['prompt']+=f"\nISOLATED REVIEWED VISUAL CORRECTION ({body['defect']}): {correction}\nReview finding: {note}. Preserve every source-grounded event, cast, setting, time, costume, style, and all non-defective details. Correct only the reviewed visual defect; no new story event, duplicate character or changed source identity."
    if len(data['prompt'])>8000:raise Held('cf_scene_invalid')
    if digest(canonical(w.inputs.read('visual-inputs-v1',w.inputs.index)))!=info.get('registry_sha256'):raise Held('cf_scope_changed')
    charge=reserve_neurons(parts);account=digest(config.account.encode());run=uuid.uuid4().hex;today=day(now);prior_hash=digest(canonical(previous_receipt))
    identity=digest(canonical({'context':info['context'],'model':MODEL,'repair_attempt':attempt,'rejected_image_sha256':body['image_sha256'],'rejected_review_sha256':body['review_sha256'],'prior_receipt_sha256':prior_hash,'prompt_sha256':digest(data['prompt'].encode()),'parts':reference_receipt(parts)}))
    record={'status':'reserved','run':run,'day':today,'neurons':charge,'identity':identity,'chapter':ch,'version':v,'art_revision':row['art_revision'],'scene':scene,'model':MODEL,'references':reference_receipt(parts),'prompt_revision':PROMPT_REVISION,'prompt_sha256':digest(data['prompt'].encode()),'exact_visual_prompt':data['prompt'],'seed':spec['seed'],'at':now,'credential_fingerprint':credential_fingerprint(q,config),'repair_attempt':attempt,'rejected_image_sha256':body['image_sha256'],'rejected_review_sha256':body['review_sha256'],'prior_receipt_sha256':prior_hash,'defect':body['defect'],'correction_sha256':digest(correction.encode())}
    def op(doc):
        from hosted_forward_owner_plan import forward_stage_busy
        if forward_stage_busy(doc):raise Held('cf_forward_metadata_stage_active')
        if not config.valid(clock()) or dispatch_stopped(reader,None) or reader.archive.center()!=center or not quota_hold(doc) or not idle(doc):raise Held('cf_scope_changed')
        current=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not current or current.get('state')!='review_required' or current.get('done')!=current.get('total') or len(current.get('candidate_batches',[]))!=current.get('total') or current.get('qa_publish_claim') or current.get('candidate_upload') or current.get('repair_pending') or any(current.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','candidate_plan_hash','qa_scene_receipts','candidate_repairs','qa_rejected_history')) or scene_fingerprint(current,scene)!=fp:raise Held('cf_repair_identity_invalid')
        if digest(canonical(reader.broker.visual_worker.inputs.read('visual-inputs-v1',reader.broker.visual_worker.inputs.index)))!=info['registry_sha256']:raise Held('cf_scope_changed')
        usage=doc.get('cloudflare_image_usage')
        # All actual prior calls settled. Do not use a repair to evade another
        # provider hold, an unresolved request or any failed reservation.
        if not isinstance(usage,dict) or usage.get('account')!=account or usage.get('hold') or usage.get('analytics_block',{}).get('day')==today or provider_active(usage) or usage.get('batch',{}).get('status')=='running' or any(a.get('status')!='complete' for a in usage.get('attempts',{}).values()) or identity in usage.get('attempts',{}) or any(a.get('chapter')==ch and a.get('version')==v and a.get('art_revision')==row['art_revision'] and a.get('scene')==scene and a.get('repair_attempt')==attempt for a in usage['attempts'].values()):raise Held('cf_provider_held')
        spent=usage['days'].get(today,0);effective=effective_spend(usage,today,config.budget)
        if type(spent) is not int or spent<0 or effective+charge>config.budget:raise Held('cf_budget_exhausted')
        # History and exact new charge/claim are one CAS; no window where a
        # pinned worker could claim an unreserved rejected scene.
        previous=current.get('candidate_repairs',{}).get(scene)
        current.setdefault('qa_rejected_history',{}).setdefault(scene,[]).append({'review':current['qa_scene_receipts'][scene],'candidate':previous or previous_receipt})
        sig=signature(current);history=current.setdefault('qa_prior_candidate_signatures',[])
        if sig not in history:history.append(sig)
        current['qa_scene_receipts'].pop(scene);current['repair_pending']={scene:attempt};current.update(state='queued',phase='waiting_approved_worker',updated=clock())
        usage['days'][today]=spent+charge;usage['attempts'][identity]=record;usage['active']=run
        return True,dict(current)
    reserved_row=q.ledger.mutate(op)
    return {'q':q,'reader':reader,'ch':ch,'v':v,'scene':scene,'center':center,'row':reserved_row,'info':info,'spec':spec,'parts':parts,'data':data,'charge':charge,'identity':identity,'run':run,'parallel':False,'batch_claim':None,'batch_runner':None,'config':config,'context_cache':cache,'repair_attempt':attempt,'rejected_review_sha256':body['review_sha256']}

def execute_repair(reserved,*,clock=time.time,post=None):
    try:
        png,media=request_reserved(reserved,clock=clock,post=post)
        return store_reserved(reserved,png,media,clock=clock)
    except Held as exc:return {'state':'repair_held','reason':exc.code,'qa_required':True}
    except Exception:return {'state':'repair_held','reason':'cf_receipt_uncertain','qa_required':True}

def reservation_active(usage,reserved):
    identity=reserved['identity'];run=reserved['run'];old=usage.get('attempts',{}).get(identity,{})
    active=active_runs(usage).get(run)==identity if reserved['parallel'] else usage.get('active')==run
    return active and old.get('run')==run and old.get('status')=='reserved' and old.get('identity')==identity

def finish_scene(reserved,status,code=None,media=None,*,clock=time.time):
    def op(doc):
        usage=doc.get('cloudflare_image_usage',{})
        if not reservation_active(usage,reserved):raise Held('cf_receipt_uncertain')
        old=usage['attempts'][reserved['identity']]
        old.update(status=status,finished_at=clock())
        if reserved['parallel']:
            usage['active_runs'].pop(reserved['run'])
            if not usage['active_runs']:usage.pop('active_runs')
        else:usage.pop('active')
        if media is not None:old['provider_media']=media
        if code:
            old['code']=code
            if code=='cf_provider_invalid_token' and old.get('credential_fingerprint'):old.update(provider_http_status=401,provider_auth_error='invalid_token')
            # Preserve the first failure as the gate; later already-reserved
            # calls may finish independently but cannot replace/clear this hold.
            usage.setdefault('hold',{'code':code,'at':clock(),**({'failed_identity':reserved['identity'],'credential_fingerprint':old['credential_fingerprint'],'provider_http_status':401,'provider_auth_error':'invalid_token'} if code=='cf_provider_invalid_token' and old.get('credential_fingerprint') else {})})
        return True,None
    reserved['q'].ledger.mutate(op)

def request_reserved(reserved,*,clock=time.time,post=None,stop=None):
    """One outbound request for one verified reservation. No retry."""
    reader=reserved['reader'];config=reserved['config'];q=reserved['q'];media=None
    try:
        if dispatch_stopped(reader,stop):raise Held('cf_dispatch_stopped_before_request')
        # Read back the exact reservation and current gate immediately before
        # the request. The lock only guards a local metadata read, never HTTP.
        with q.ledger.lock:doc=q.ledger.read()[0]
        usage=doc.get('cloudflare_image_usage',{});old=doc.get('art_jobs',{}).get(f"{reserved['ch']}:{reserved['v']}",{})
        if (not reservation_active(usage,reserved) or not config.valid(clock()) or usage.get('hold') or not quota_hold(doc) or not idle(doc)
            or reader.archive.center()!=reserved['center'] or any(old.get(k)!=reserved['row'].get(k) for k in ('job','art_revision','cue_hash'))):raise Held('cf_scope_changed')
        if reserved.get('repair_attempt'):
            history=old.get('qa_rejected_history',{}).get(reserved['scene'],[])
            if old.get('repair_pending',{}).get(reserved['scene'])!=reserved['repair_attempt'] or not history or digest(canonical(history[-1]['review']))!=reserved['rejected_review_sha256']:raise Held('cf_repair_identity_invalid')
        if reserved['batch_claim'] is not None:
            batch=usage.get('batch',{})
            if batch.get('claim')!=reserved['batch_claim'] or batch.get('runner')!=reserved['batch_runner'] or batch.get('status')!='running':raise Held('cf_batch_fenced')
        if dispatch_stopped(reader,stop):raise Held('cf_dispatch_stopped_before_request')
        return request(config,reserved['data'],reserved['parts'],post=post)
    except Held as exc:
        if stop is not None:stop.set()
        finish_scene(reserved,'failed',exc.code,media,clock=clock)
        raise
    except Exception:
        if stop is not None:stop.set()
        finish_scene(reserved,'failed','cf_response_uncertain',media,clock=clock)
        raise Held('cf_response_uncertain') from None

def store_reserved(reserved,png,media,*,clock=time.time,stop=None):
    """Serial encrypted candidate intake; exact private readback before done."""
    data=reserved['data'];parts=reserved['parts'];run=reserved['run'];info=reserved['info']
    try:
        # A provider gate may have been set by an independent already-in-flight
        # scene. A successfully returned current scene may still be checkpointed.
        origin={'provider':'Cloudflare Workers AI','model':MODEL,'generation_id':'client-'+run,'reference_conditioned':True,'notes':'Exact approved refs as applicable; '+str(sum(p['kind']=='face_crop' for p in parts))+' verified same-identity focused face crops; full sheets preserved, resized to <=510px as needed. Native 1344x768, fixed 4 steps, no output crop. Prompt rev '+PROMPT_REVISION+' SHA '+digest(data['prompt'].encode())+'. Native provider '+media['original_provider_format']+' SHA '+media['original_provider_image_sha256']+'; '+media['conversion']+'. Client receipt ID.'}
        result=upload(reserved['reader'],reserved['ch'],reserved['v'],reserved['scene'],{'context':info['context'],'png_base64':base64.b64encode(png).decode(),'png_sha256':digest(png),'provenance':origin,'confirm':True},cloudflare_run=run,context_cache=reserved.get('context_cache'))
        if result.get('qa_required') is not True or result.get('published') is not False:raise Held('cf_storage_uncertain')
    except Held as exc:
        if stop is not None:stop.set()
        finish_scene(reserved,'failed',exc.code,media,clock=clock);raise
    except Exception:
        if stop is not None:stop.set()
        finish_scene(reserved,'failed','cf_storage_uncertain',media,clock=clock);raise Held('cf_storage_uncertain') from None
    try:finish_scene(reserved,'complete',media=media,clock=clock)
    except Exception:
        if stop is not None:stop.set()
        raise Held('cf_receipt_uncertain') from None
    return {**result,'reserved_neurons':reserved['charge']}

def generate_scene(reader,ch,v,scene,body,*,config=None,clock=time.time,post=None,batch_claim=None,batch_runner=None):
    reserved=reserve_scene(reader,ch,v,scene,body,config=config,clock=clock,batch_claim=batch_claim,batch_runner=batch_runner)
    png,media=request_reserved(reserved,clock=clock,post=post)
    return store_reserved(reserved,png,media,clock=clock)


def forward_crop_scope(w,row,specs,config):
    """New forward batches need their own reviewed crop/scene selection, never 296's."""
    from hosted_alt_candidate import reference_metadata
    rec=row.get('owner_plan_import',{});crops=validate_crop_config(config.face_crops);selections=validate_crop_selection(config.scene_face_crops,crops)
    if config.crop_art_revision!=row.get('art_revision') or config.crop_plan_hash!=rec.get('plan_sha256') or set(selections)!={s['id'] for s in specs}:raise Held('cf_forward_crop_scope_not_verified')
    index=w.inputs.read('visual-inputs-v1',w.inputs.index);used={c['id'] for spec in specs for c in spec['characters']};hashes={name:reference_metadata(name,index['refs'].get(name,{})) for name in used}
    if any(name not in hashes or record['sha256']!=hashes[name] for name,record in crops.items()):raise Held('cf_forward_crop_scope_not_verified')
    for spec in specs:
        chosen=select_crops(spec,config)
        if len(spec['characters'])+len(chosen)>4:raise Held('cf_reference_crop_capacity')
    return digest(canonical({'owner_plan':config.crop_plan_hash,'art_revision':config.crop_art_revision,'refs':hashes,'crops':crops,'scenes':selections}))

def forward_settled_chain(q,doc,prior,ch,today,config):
    """Preserve the prior exact chapter, existing reservations and reconciliation."""
    from hosted_forward_owner_plan import FORWARD,PRIOR_VERSION,approved_chapter,quiescent_provider
    usage=doc.get('cloudflare_image_usage',{});previous=ch-1;pv=PRIOR_VERSION if previous==296 else FORWARD[previous][0]
    if not quiescent_provider(doc) or not prior or prior.get('chapter')!=previous or prior.get('version')!=pv or prior.get('status')!='complete' or prior.get('reason')!='visual_qa_required' or prior.get('day')!=today or prior.get('budget')!=config.budget or prior.get('center')!=295 or not approved_chapter(q,doc,previous,pv):return False
    row=doc.get('art_jobs',{}).get(f'{previous}:{pv}',{})
    if any(prior.get(k)!=row.get(f) for k,f in (('art_revision','art_revision'),('cue_hash','cue_hash'),('plan_hash','candidate_plan_hash'),('total','total'))) or row.get('done')!=row.get('total'):return False
    attempts=usage.get('attempts',{});covered=covered_receipts(usage,today);base=usage.get('analytics_baselines',{}).get(today,{});proofs=usage.get('analytics_reconciliations',{}).get(today,[])
    if not covered or any(a.get('status')!='complete' for a in attempts.values()) or not proofs or not isinstance(proofs,list) or not base or base.get('account')!=usage.get('account') or base.get('budget')!=config.budget or base.get('external_reserved_neurons',MAX_DAILY_NEURONS)+config.budget>MAX_DAILY_NEURONS:return False
    proof=proofs[-1];reserved=usage.get('days',{}).get(today);upper=sum(a['neurons'] for a in covered)
    if type(reserved) is not int or upper!=reserved or proof.get('covered')!=covered or proof.get('account')!=usage.get('account') or proof.get('day')!=today or proof.get('ledger_reserved_neurons')!=reserved or proof.get('count')!=base.get('count',-1)+len(covered) or proof.get('expected_count')!=proof['count'] or proof.get('baseline_count')!=base['count'] or proof.get('baseline_neurons_micro')!=base.get('neurons_micro'):return False
    actual=proof.get('neurons_micro',-1)-base.get('neurons_micro',0)
    if type(actual) is not int or not 0<actual<=reserved*1000000 or effective_spend(usage,today,config.budget)!=(actual+999999)//1000000:return False
    return True

def start_batch(reader,ch,v,scene,body,*,config=None,clock=time.time):
    """One exact owner-confirmed sequential batch; shared budget and prior receipts survive."""
    if not isinstance(body,dict) or not {'confirm','context','resume'}<=set(body) or not set(body)<={'confirm','context','resume','parallel_upgrade','forward_advance'} or body['confirm'] is not True or type(body['resume']) is not bool or type(body.get('parallel_upgrade',False)) is not bool or type(body.get('forward_advance',False)) is not bool or ch not in (296,297,298):raise Held('cf_confirmation_required')
    upgrade=body.get('parallel_upgrade',False);advance=body.get('forward_advance',False)
    if (ch==296 and advance) or (ch>296 and advance==body['resume']):raise Held('cf_confirmation_required')
    if upgrade and not body['resume']:raise Held('cf_confirmation_required')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    q,w,row,center,specs,timings,refs,info=context(reader,ch,v,scene)
    verify_crop_scope(config,row)
    if info['context']!=body['context'] or info['upload_pending'] or row.get('candidate_upload') or row.get('repair_pending') or info['done']>=info['total'] or not 1<=len(specs)<=120:raise Held('cf_scene_unavailable')
    account=digest(config.account.encode());claim=uuid.uuid4().hex;today=day(now);ph=info['identity']['plan_hash']
    scope={'chapter':ch,'version':v,'art_revision':row['art_revision'],'cue_hash':row['cue_hash'],'plan_hash':ph,'center':center,'total':len(specs)}
    crop_scope=forward_crop_scope(w,row,specs,config) if ch>296 else None
    if crop_scope is not None:scope['forward_crop_scope']=crop_scope
    def op(doc):
        from hosted_forward_owner_plan import forward_stage_busy,forward_approved_stage
        if forward_stage_busy(doc):raise Held('cf_forward_metadata_stage_active')
        old=doc.get('art_jobs',{}).get(f'{ch}:{v}')
        if not config.valid(clock()) or not quota_hold(doc) or not idle(doc) or reader.archive.center()!=center or not old or any(old.get(k)!=row.get(k) for k in ('job','art_revision','cue_hash','state','done','candidate_upload','candidate_plan_hash','repair_pending')):raise Held('cf_scope_changed')
        usage=doc.setdefault('cloudflare_image_usage',{'account':account,'attempts':{},'days':{}})
        if usage.get('account')!=account or usage.get('hold') or usage.get('analytics_block',{}).get('day')==today or provider_active(usage):raise Held('cf_provider_held')
        prior=usage.get('batch')
        if ch>296 and (not forward_approved_stage(q,doc,old,ch,v,center) or forward_crop_scope(w,old,specs,config)!=crop_scope):raise Held('cf_forward_scope_not_verified')
        if advance:
            if not forward_settled_chain(q,doc,prior,ch,today,config) or any(a.get('chapter')==ch and a.get('version')==v for a in usage['attempts'].values()) or old.get('candidate_batches') or old.get('done')!=0:raise Held('cf_forward_prior_not_settled')
        elif prior and (not body['resume'] or any(prior.get(k)!=val for k,val in scope.items()) or prior.get('status') not in ('running','paused')):raise Held('cf_batch_already_granted')
        elif not prior and body['resume']:raise Held('cf_batch_already_granted')
        # Upgrade only the explicitly owner-confirmed, paused legacy serial grant.
        # Never change a running grant, an active request, or its saved receipts.
        if upgrade and (not prior or prior.get('status')!='paused' or prior.get('parallelism',1)!=1):raise Held('cf_parallel_upgrade_not_eligible')
        if effective_spend(usage,today,config.budget)>=config.budget:raise Held('cf_budget_exhausted')
        # An explicit resume fences a prior idle-between-scenes claim at CAS.
        # If any previous call is reserved or uncertain, the active/hold gate
        # above blocks resume. No expiry-based takeover or provider retry.
        history=usage.setdefault('batch_history',[])
        if prior:
            if len(history)>=120:raise Held('cf_batch_history_bound')
            history.append(dict(prior))
        parallelism=MAX_PARALLEL if prior is None or upgrade or advance else prior.get('parallelism',1)
        if type(parallelism) is not int or not 1<=parallelism<=MAX_PARALLEL:raise Held('cf_batch_scope_held')
        usage['batch']={**scope,'status':'running','claim':claim,'day':today,'budget':config.budget,'parallelism':parallelism,'started_at':now}
        return True,dict(usage['batch'])
    return q.ledger.mutate(op)

def run_batch(reader,grant,*,config=None,clock=time.time,post=None):
    """Bounded exact provider parallelism; one serial durable candidate checkpoint per image.

    No polling or replay. A successful in-flight provider call can be stored
    after another scene hits a provider gate, but no new reservation is allowed.
    """
    q=reader.broker.art_queue;claim=grant['claim'];ch=grant['chapter'];v=grant['version'];runner=uuid.uuid4().hex
    signal=threading.Event();reason=None
    def begin(doc):
        usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
        # Duplicate coordinator/restart cannot perform work using the same
        # grant. Explicit owner resume may fence an idle claim, never active.
        if batch.get('claim')!=claim or batch.get('status')!='running' or batch.get('runner') or usage.get('hold') or provider_active(usage):return False,False
        batch['runner']=runner
        return True,True
    def stop(state,reason):
        def op(doc):
            usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
            if batch.get('claim')!=claim or batch.get('runner')!=runner or batch.get('status')!='running':return False,None
            if state=='complete' and provider_active(usage):raise Held('cf_batch_completion_unverified')
            batch.update(status=state,reason=reason,finished_at=clock())
            return True,None
        q.ledger.mutate(op)
    def scoped(pending):
        # Local lock prevents our own finish receipt from racing its readback.
        with q.ledger.lock:doc=q.ledger.read()[0]
        usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
        if batch.get('claim')!=claim or batch.get('runner')!=runner or batch.get('status')!='running':raise Held('cf_batch_fenced')
        runs=active_runs(usage);local={r['run'] for r in pending.values()}
        if (not config.valid(clock()) or day(clock())!=grant['day'] or config.budget!=grant['budget'] or usage.get('hold') or usage.get('analytics_block',{}).get('day')==grant['day']
            or not set(runs)<=local or usage.get('active') and usage['active'] not in local or not quota_hold(doc)
            or not idle(doc) or reader.archive.center()!=grant['center']):raise Held('cf_batch_scope_held')
        return doc
    try:
        if not q.ledger.mutate(begin):return
        config=config or Config.from_env(clock())
        limit=grant.get('parallelism',1)
        if type(limit) is not int or not 1<=limit<=MAX_PARALLEL:raise Held('cf_batch_scope_held')
        cache=AlternateContextCache()  # private bounded memory for this exact runner only
        pending={};i=1;checked_boundaries=set()
        # Only inference runs in parallel. The coordinator alone invokes the
        # existing alternate upload singleton; candidate receipt CAS remains
        # serialized and immediately readback-verified on each completion.
        with ThreadPoolExecutor(max_workers=limit,thread_name_prefix='mh-cf-scene') as pool:
            while pending or i<=grant['total'] and reason is None or reason=='cf_budget_exhausted':
                complete=[f for f in pending if f.done()]
                if not complete and pending and (reason is not None or dispatch_stopped(reader,signal) or len(pending)>=limit or i>grant['total']):
                    complete=list(wait(tuple(pending),return_when=FIRST_COMPLETED).done)
                if complete:
                    for future in complete:
                        reserved=pending.pop(future)
                        try:
                            png,media=future.result();store_reserved(reserved,png,media,clock=clock,stop=signal)
                        except Held as exc:
                            signal.set();reason=reason or exc.code
                        except Exception:
                            signal.set();reason=reason or 'cf_receipt_uncertain'
                    continue
                if reason=='cf_budget_exhausted' and not pending:
                    # Failed admission did not reserve or call a provider.
                    # All in-flight candidates must be settled before one
                    # authenticated account readback for this receipt set.
                    try:
                        doc=scoped(pending);usage=doc.get('cloudflare_image_usage',{})
                        if not usage.get('analytics_baselines',{}).get(grant['day']):break
                        boundary=digest(canonical(covered_receipts(usage,grant['day'])))
                        if boundary in checked_boundaries:break
                        checked_boundaries.add(boundary)
                        before=effective_spend(usage,grant['day'],config.budget)
                        result=reconcile_completed_usage(reader,{'confirm':True},config=config,clock=clock,_batch_claim=claim,_batch_runner=runner)
                        if result.get('state')!='usage_reconciled' or result.get('effective_reserved_neurons',before)>=before:break
                        i=max(1,i-1);reason=None;continue
                    except Held as exc:
                        reason=exc.code;break
                    except Exception:
                        reason='cf_analytics_unavailable';break
                if reason is not None or i>grant['total']:break
                if dispatch_stopped(reader,signal):
                    reason='cf_dispatch_stopped_before_request';continue
                try:
                    doc=scoped(pending)
                    pos=i-1;scene=f'scene-{i:03d}';i+=1
                    current=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
                    if current.get('art_revision')!=grant['art_revision'] or current.get('cue_hash')!=grant['cue_hash'] or current.get('candidate_upload') or current.get('repair_pending'):raise Held('cf_batch_scope_held')
                    # Skip only an exact already-readback-verified scene
                    # receipt under this plan. Final independent QA still
                    # rechecks the actual image bytes; no provider repeat.
                    saved=[r for r in current.get('candidate_batches',[]) if r.get('start')==pos]
                    if saved:
                        if (len(saved)!=1 or saved[0].get('end')!=pos+1 or saved[0].get('plan_hash')!=grant['plan_hash']
                            or saved[0].get('source')!='owner_alternate_generation_v1' or current.get('candidate_plan_hash')!=grant['plan_hash']):raise Held('cf_batch_scope_held')
                        continue
                    prepared=context(reader,ch,v,scene,cache=cache)
                    _,_,row,center,specs,_,_,info=prepared
                    if row['art_revision']!=grant['art_revision'] or row['cue_hash']!=grant['cue_hash'] or info['identity']['plan_hash']!=grant['plan_hash'] or len(specs)!=grant['total'] or info['upload_pending'] or row.get('candidate_upload') or row.get('repair_pending'):raise Held('cf_batch_scope_held')
                    if info['scene_saved']:continue
                    reserved=reserve_scene(reader,ch,v,scene,{'confirm':True,'context':info['context']},config=config,clock=clock,batch_claim=claim,batch_runner=runner,parallel=limit>1,stop=signal,_prepared=prepared,context_cache=cache)
                    try:future=pool.submit(request_reserved,reserved,clock=clock,post=post,stop=signal)
                    except Exception:
                        signal.set();finish_scene(reserved,'failed','cf_dispatch_uncertain',clock=clock);raise Held('cf_dispatch_uncertain') from None
                    pending[future]=reserved
                except Held as exc:
                    # Scheduling gate (e.g. insufficient budget for another
                    # scene) stops admission; already reserved calls may still
                    # begin if their own immediate durable preflight passes.
                    reason=exc.code
                except Exception:
                    reason='cf_batch_state_uncertain'
        doc=q.ledger.read()[0];usage=doc.get('cloudflare_image_usage',{});row=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
        if usage.get('hold'):reason=usage['hold'].get('code') or reason or 'cf_batch_scope_held'
        if reason is not None:stop('paused',reason);return
        if provider_active(usage) or row.get('art_revision')!=grant['art_revision'] or row.get('done')!=grant['total'] or row.get('total')!=grant['total'] or row.get('state')!='review_required':raise Held('cf_batch_completion_unverified')
        stop('complete','visual_qa_required')
    except Held as exc:
        stop('paused',exc.code)
    except Exception:
        stop('paused','cf_batch_state_uncertain')

def batch_status(reader,ch,v):
    q=reader.broker.art_queue
    def uncertain(reason):return {'state':'unverified','reason':reason,'active_request':None,'active_count':None,'provider_held':None,'qa_required':True}
    # MetadataDrive verifies the ETag before and after download. Serialize
    # local readback with the same ledger lock used for QA/candidate CAS;
    # external/process races still fail closed, never imply an idle provider.
    try:
        with q.ledger.lock:doc=q.ledger.read()[0]
    except (ArchiveError,OSError,ValueError,KeyError,TypeError):return uncertain('cf_status_ledger_unverified')
    try:
        usage=doc.get('cloudflare_image_usage',{});batch=usage.get('batch',{})
        if batch.get('chapter')!=ch or batch.get('version')!=v:return {'state':'not_granted'}
        row=doc.get('art_jobs',{}).get(f'{ch}:{v}',{})
        if row.get('art_revision')!=batch.get('art_revision') or reader.archive.center()!=batch.get('center'):return {'state':'scope_changed'}
        active=provider_active(usage);count=int(bool(usage.get('active')))+len(active_runs(usage))
        return {'state':batch['status'],'reason':batch.get('reason'),'done':row.get('done',0),'total':batch['total'],'reserved_neurons':usage.get('days',{}).get(batch['day'],0),'effective_reserved_neurons':effective_spend(usage,batch['day'],batch['budget']),'budget':batch['budget'],'utc_day':batch['day'],'active_request':active,'active_count':count,'parallelism':batch.get('parallelism',1),'provider_held':bool(usage.get('hold')),'qa_required':True}
    except (Held,ArchiveError,OSError,ValueError,KeyError,TypeError):return uncertain('cf_status_state_unverified')


def account_usage_snapshot(config,*,clock=time.time,post=None):
    """Read-only official GraphQL daily account totals, no inference or token logs.
    Empty groups are zero only for one confirmed filtered account with no errors.
    These are analytics, not an instantaneous billing guarantee.
    """
    from decimal import Decimal,InvalidOperation,ROUND_CEILING,ROUND_FLOOR
    now=clock()
    if not config.valid(now):raise Held('cf_analytics_unavailable')
    today=day(now)
    query='query { viewer { accounts(filter:{accountTag:"'+config.account+'"}) { aiInferenceAdaptiveGroups(limit:1,filter:{date:"'+today+'"}) { count sum { totalNeurons } } } } }'
    if post is None:post=lambda **kw:httpx.stream('POST','https://api.cloudflare.com/client/v4/graphql',**kw)
    try:
        with post(headers={'Authorization':'Bearer '+config.token},json={'query':query},follow_redirects=False,trust_env=False,timeout=httpx.Timeout(20,connect=5)) as r:
            if r.status_code!=200:raise Held('cf_analytics_unavailable')
            raw=bytearray()
            for piece in r.iter_bytes(16384):
                if len(raw)+len(piece)>65536:raise Held('cf_analytics_unavailable')
                raw.extend(piece)
        doc=json.loads(raw,parse_float=Decimal)
        if not isinstance(doc,dict) or doc.get('errors'):raise Held('cf_analytics_unavailable')
        accounts=doc['data']['viewer']['accounts']
        if not isinstance(accounts,list) or len(accounts)!=1 or not isinstance(accounts[0],dict):raise Held('cf_analytics_unavailable')
        groups=accounts[0]['aiInferenceAdaptiveGroups']
        if not isinstance(groups,list) or len(groups)>1:raise Held('cf_analytics_unavailable')
        if not groups:count,total=0,Decimal(0)
        else:
            count=groups[0]['count'];total=groups[0]['sum']['totalNeurons']
            if isinstance(total,bool) or not isinstance(total,(int,Decimal)):raise Held('cf_analytics_unavailable')
            total=Decimal(total)
        if type(count) is not int or count<0 or not total.is_finite() or total<0 or (count==0 and total!=0) or (count>0 and total==0) or total>Decimal(10000):raise Held('cf_analytics_unavailable')
        # Provider can return more than six fractional digits. Store the exact
        # decimal and conservative bounds: baseline floor, later usage ceiling.
        exact=format(total,'f')
        if len(exact)>64:raise Held('cf_analytics_unavailable')
        micro=total*1000000
        return {'day':today,'account':digest(config.account.encode()),'count':count,'neurons_decimal':exact,'neurons_micro':int(micro.to_integral_value(rounding=ROUND_CEILING)),'neurons_floor_micro':int(micro.to_integral_value(rounding=ROUND_FLOOR)),'checked_at':now}
    except Held:raise
    except (KeyError,ValueError,TypeError,InvalidOperation,OSError,httpx.HTTPError):raise Held('cf_analytics_unavailable') from None

def compare_usage_snapshot(doc,snapshot,*,baseline_count,baseline_neurons_micro,baseline_reserved_neurons):
    """Reconcile an exact complete account count to ledger, but never release reserves.
    Baseline includes all prior external account work and its conservative reserve,
    independently verified by owner from same UTC day. Any lag/mixed work holds.
    """
    if any(type(v) is not int or v<0 for v in (baseline_count,baseline_neurons_micro,baseline_reserved_neurons)) or baseline_neurons_micro>baseline_reserved_neurons*1000000:raise Held('cf_analytics_baseline_invalid')
    usage=doc.get('cloudflare_image_usage') or {}
    if usage and usage.get('account')!=snapshot['account']:raise Held('cf_analytics_account_mismatch')
    attempts=[a for a in usage.get('attempts',{}).values() if a.get('day')==snapshot['day']]
    reserved=usage.get('days',{}).get(snapshot['day'],0)
    if provider_active(usage) or usage.get('hold') or any(a.get('status')!='complete' for a in attempts) or sum(a.get('neurons',0) for a in attempts)!=reserved:raise Held('cf_analytics_unsettled')
    expected=baseline_count+len(attempts)
    if snapshot['count']!=expected:raise Held('cf_analytics_count_mismatch')
    if not baseline_neurons_micro<=snapshot['neurons_micro']<=(baseline_reserved_neurons+reserved)*1000000:raise Held('cf_analytics_total_mismatch')
    prior=usage.get('analytics_verified',{})
    if prior.get('day')==snapshot['day'] and (snapshot['count']<prior.get('count',0) or snapshot['neurons_micro']<prior.get('neurons_micro',0)):raise Held('cf_analytics_nonmonotonic')
    return {**snapshot,'expected_count':expected,'baseline_count':baseline_count,'baseline_neurons_micro':baseline_neurons_micro,'baseline_reserved_neurons':baseline_reserved_neurons,'ledger_reserved_neurons':reserved,'reconciled':True,'reservations_released':False}


def covered_receipts(usage,today):
    return sorted(({'identity':identity,'run':a['run'],'status':a['status'],'neurons':a['neurons']} for identity,a in usage.get('attempts',{}).items() if a.get('day')==today),key=lambda a:a['identity'])

def effective_spend(usage,today,budget):
    """Conservative fallback on malformed/stale reconciliation or changed budget."""
    reserved=usage.get('days',{}).get(today,0)
    if type(reserved) is not int or reserved<0:raise Held('cf_budget_ledger_invalid')
    try:
        baseline=usage.get('analytics_baselines',{}).get(today,{})
        proof=usage.get('analytics_reconciliations',{}).get(today,[])
        if not proof or usage.get('analytics_block',{}).get('day')==today:return reserved
        p=proof[-1];covered=p['covered'];current={a['identity']:a for a in covered_receipts(usage,today)}
        if baseline['budget']!=budget or baseline['external_reserved_neurons']+budget>MAX_DAILY_NEURONS or p['account']!=usage['account'] or p['day']!=today or p['baseline_count']!=baseline['count'] or p['baseline_neurons_micro']!=baseline['neurons_micro']:return reserved
        if not isinstance(covered,list) or len({a['identity'] for a in covered})!=len(covered) or any(a['status']!='complete' or current.get(a['identity'])!=a for a in covered):return reserved
        upper=sum(a['neurons'] for a in covered)
        if upper!=p['ledger_reserved_neurons'] or upper>reserved or p['count']!=baseline['count']+len(covered) or p['expected_count']!=p['count']:return reserved
        actual=p['neurons_micro']-baseline['neurons_micro']
        if type(actual) is not int or not 0<actual<=upper*1000000:return reserved
        effective=(actual+999999)//1000000
        return effective+reserved-upper
    except (KeyError,TypeError,ValueError,IndexError):return reserved

def record_baseline(reader,body,*,config=None,clock=time.time,post=None):
    """Explicit owner preflight before the first same-day provider reservation."""
    if not isinstance(body,dict) or set(body)!={'confirm','expected_external_count'} or body['confirm'] is not True or type(body['expected_external_count']) is not int or body['expected_external_count']<0:raise Held('cf_analytics_baseline_invalid')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    q=reader.broker.art_queue;today=day(now);acct=digest(config.account.encode());external_reserved=MAX_DAILY_NEURONS-config.budget
    def eligible(doc):
        usage=doc.get('cloudflare_image_usage',{})
        return config.valid(clock()) and quota_hold(doc) and idle(doc) and not provider_active(usage) and not usage.get('hold') and usage.get('batch',{}).get('status')!='running' and (not usage or usage.get('account')==acct) and not usage.get('analytics_baselines',{}).get(today) and not any(a.get('day')==today for a in usage.get('attempts',{}).values()) and usage.get('days',{}).get(today,0)==0
    before=q.ledger.read()[0]
    if not eligible(before):raise Held('cf_analytics_baseline_not_eligible')
    snapshot=account_usage_snapshot(config,clock=clock,post=post)
    if snapshot['count']!=body['expected_external_count'] or snapshot['neurons_micro']>external_reserved*1000000:raise Held('cf_analytics_baseline_unverified')
    # Hold any empty/lagged count mismatch and never bootstrap after local calls.
    baseline={**snapshot,'neurons_micro':snapshot['neurons_floor_micro'],'budget':config.budget,'external_reserved_neurons':external_reserved,'origin':'before_first_provider_call_readback'}
    def op(doc):
        if not eligible(doc):raise Held('cf_analytics_baseline_not_eligible')
        usage=doc.setdefault('cloudflare_image_usage',{'account':acct,'attempts':{},'days':{}})
        usage.setdefault('analytics_baselines',{})[today]=baseline
        return True,{'state':'baseline_verified','day':today,'count':baseline['count'],'neurons_micro':baseline['neurons_micro'],'external_reserved_neurons':external_reserved,'budget':config.budget}
    return q.ledger.mutate(op)

def reconcile_completed_usage(reader,body,*,config=None,clock=time.time,post=None,_batch_claim=None,_batch_runner=None):
    """One explicit read-only provider check and local CAS accounting record.
    No generation request, no retry authorization, no quota hold alteration.
    """
    if not isinstance(body,dict) or set(body)!={'confirm'} or body['confirm'] is not True:raise Held('cf_confirmation_required')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    q=reader.broker.art_queue;today=day(now);acct=digest(config.account.encode())
    def checked(doc):
        usage=doc.get('cloudflare_image_usage',{});base=usage.get('analytics_baselines',{}).get(today,{})
        if not config.valid(clock()) or not quota_hold(doc) or not idle(doc) or usage.get('account')!=acct or provider_active(usage) or usage.get('hold') or (_batch_claim is None and usage.get('batch',{}).get('status')=='running') or (_batch_claim is not None and (usage.get('batch',{}).get('status')!='running' or usage['batch'].get('claim')!=_batch_claim or usage['batch'].get('runner')!=_batch_runner)) or not base or base.get('account')!=acct or base.get('budget')!=config.budget or base.get('external_reserved_neurons',MAX_DAILY_NEURONS)+config.budget>MAX_DAILY_NEURONS:raise Held('cf_analytics_unsettled')
        covered=covered_receipts(usage,today)
        if not covered or any(a['status']!='complete' for a in covered):raise Held('cf_analytics_unsettled')
        return usage,base,covered
    before=q.ledger.read()[0];usage,base,covered=checked(before)
    # Exact ledger snapshot before read-only request; no claims during check.
    previous=usage.get('analytics_reconciliations',{}).get(today,[])
    if previous and previous[-1].get('covered')==covered:raise Held('cf_analytics_already_reconciled')
    snapshot=account_usage_snapshot(config,clock=clock,post=post)
    def op(doc):
        live,base2,covered2=checked(doc)
        if base2!=base or covered2!=covered or live.get('days')!=usage.get('days') or live.get('analytics_reconciliations',{})!=usage.get('analytics_reconciliations',{}):raise Held('cf_analytics_state_changed')
        # A count ahead of known requests or impossible total indicates external
        # activity or billing ambiguity. Hold generation for this account/day.
        expected_count=base['count']+len(covered)
        if snapshot['count']>expected_count or snapshot['neurons_micro']<base['neurons_micro'] or snapshot['neurons_micro']>(base['external_reserved_neurons']+live['days'][today])*1000000:
            live['analytics_block']={'day':today,'code':'cf_analytics_unexpected_usage','at':clock(),'count':snapshot['count'],'expected_count':expected_count}
            return True,{'state':'held','reason':'cf_analytics_unexpected_usage','resume_authorized':False}
        result=compare_usage_snapshot(doc,snapshot,baseline_count=base['count'],baseline_neurons_micro=base['neurons_micro'],baseline_reserved_neurons=base['external_reserved_neurons'])
        actual=snapshot['neurons_micro']-base['neurons_micro'];reserved=live['days'][today]
        if not 0<actual<=reserved*1000000:raise Held('cf_analytics_total_mismatch')
        # Compare prior monotonic account readback, preserve every proof and original charge.
        result.update(covered=covered,actual_local_neurons_micro=actual,reservations_released=False,effective_spend_reconciled=True)
        history=live.setdefault('analytics_reconciliations',{}).setdefault(today,[])
        if len(history)>=120:raise Held('cf_analytics_history_bound')
        history.append(result);live['analytics_verified']={k:snapshot[k] for k in ('day','count','neurons_micro','checked_at')}
        return True,{'state':'usage_reconciled','day':today,'count':snapshot['count'],'neurons_micro':snapshot['neurons_micro'],'conservative_reserved_neurons':reserved,'effective_reserved_neurons':effective_spend(live,today,config.budget),'budget':config.budget,'resume_authorized':False}
    return q.ledger.mutate(op)


def import_observed_baseline(reader,body,*,config=None,clock=time.time,post=None):
    """Import a genuine pre-call owner-verified readback after all known calls settle.
    This is not inference of a prior value from today's total. The user must supply
    the exact earlier provider readback (timestamp, count and decimal total).
    """
    from decimal import Decimal,InvalidOperation,ROUND_FLOOR
    fields={'confirm','pre_call_readback_confirmed','observed_at','expected_external_count','external_neurons_decimal'}
    if not isinstance(body,dict) or set(body)!=fields or body['confirm'] is not True or body['pre_call_readback_confirmed'] is not True or type(body['expected_external_count']) is not int or body['expected_external_count']<0:raise Held('cf_analytics_baseline_invalid')
    now=clock();config=config or Config.from_env(now)
    if not config.valid(now):raise Held('cf_not_configured')
    raw=body['external_neurons_decimal'];observed=body['observed_at']
    if not isinstance(raw,str) or not re.fullmatch(r'[0-9]{1,5}(\.[0-9]{1,40})?',raw) or not isinstance(observed,str) or len(observed)>40:raise Held('cf_analytics_baseline_invalid')
    try:
        stamp=datetime.datetime.fromisoformat(observed)
        if stamp.utcoffset()!=datetime.timedelta(0):raise Held('cf_analytics_baseline_invalid')
        observed_at=stamp.timestamp();total=Decimal(raw)
    except (ValueError,InvalidOperation,OverflowError):raise Held('cf_analytics_baseline_invalid') from None
    today=day(now);acct=digest(config.account.encode());external_reserved=MAX_DAILY_NEURONS-config.budget
    count=body['expected_external_count'];baseline_micro=int((total*1000000).to_integral_value(rounding=ROUND_FLOOR))
    if day(observed_at)!=today or not observed_at<now or total>external_reserved or (count==0)!=(total==0):raise Held('cf_analytics_baseline_invalid')
    q=reader.broker.art_queue
    def checked(doc):
        usage=doc.get('cloudflare_image_usage',{});attempts=[a for a in usage.get('attempts',{}).values() if a.get('day')==today]
        if not config.valid(clock()) or not quota_hold(doc) or not idle(doc) or usage.get('account')!=acct or provider_active(usage) or usage.get('hold') or usage.get('analytics_block',{}).get('day')==today or usage.get('batch',{}).get('status')=='running' or usage.get('analytics_baselines',{}).get(today) or not attempts or any(a.get('status')!='complete' or type(a.get('at')) not in (int,float) or a['at']<=observed_at for a in attempts):raise Held('cf_analytics_baseline_not_eligible')
        return usage,covered_receipts(usage,today)
    before=q.ledger.read()[0];usage,covered=checked(before);snapshot=account_usage_snapshot(config,clock=clock,post=post)
    if snapshot['count']!=count+len(covered):raise Held('cf_analytics_count_mismatch')
    if Decimal(snapshot['neurons_decimal'])<=total:raise Held('cf_analytics_total_mismatch')
    baseline={'day':today,'account':acct,'count':count,'neurons_decimal':raw,'neurons_micro':baseline_micro,'observed_at':observed_at,'observed_at_iso':observed,'budget':config.budget,'external_reserved_neurons':external_reserved,'origin':'owner_confirmed_exact_pre_call_provider_readback'}
    def op(doc):
        live,covered2=checked(doc)
        if covered2!=covered or live.get('days')!=usage.get('days'):raise Held('cf_analytics_state_changed')
        result=compare_usage_snapshot(doc,snapshot,baseline_count=count,baseline_neurons_micro=baseline_micro,baseline_reserved_neurons=external_reserved)
        reserved=live['days'][today];actual=snapshot['neurons_micro']-baseline_micro
        if not 0<actual<=reserved*1000000:raise Held('cf_analytics_total_mismatch')
        result.update(covered=covered,actual_local_neurons_micro=actual,reservations_released=False,effective_spend_reconciled=True)
        live.setdefault('analytics_baselines',{})[today]=baseline
        live.setdefault('analytics_reconciliations',{}).setdefault(today,[]).append(result)
        live['analytics_verified']={k:snapshot[k] for k in ('day','count','neurons_micro','checked_at')}
        return True,{'state':'baseline_imported_and_usage_reconciled','day':today,'count':snapshot['count'],'neurons_micro':snapshot['neurons_micro'],'conservative_reserved_neurons':reserved,'effective_reserved_neurons':effective_spend(live,today,config.budget),'budget':config.budget,'resume_authorized':False}
    return q.ledger.mutate(op)

def explicit_invalid_bearer_challenge(challenge):
    """Parse one bounded RFC6750 Bearer challenge, never scan free-form text."""
    if not isinstance(challenge,str) or len(challenge)>1024 or not re.match(r'^Bearer\s+',challenge,re.I):return False
    rest=re.sub(r'^Bearer\s+','',challenge,count=1,flags=re.I);params={}
    while rest:
        match=re.match(r'([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(?:"([^"\\]*)"|([A-Za-z0-9_.-]+))\s*(,|$)',rest)
        if not match:return False
        key=match[1].lower();value=match[2] if match[2] is not None else match[3]
        if key in params:return False
        params[key]=value;rest=rest[match.end():].lstrip()
    return params.get('error')=='invalid_token'

def model_catalog_credential_check(config,*,get=None):
    """One read-only official account model search. Never return raw provider data."""
    if get is None:get=lambda url,**kw:httpx.stream('GET',url,**kw)
    status=None
    try:
        with get(f'https://api.cloudflare.com/client/v4/accounts/{config.account}/ai/models/search',params={'search':MODEL,'per_page':5},headers={'Authorization':'Bearer '+config.token},follow_redirects=False,trust_env=False,timeout=httpx.Timeout(20,connect=5)) as r:
            status=r.status_code
            if status==401:
                # RFC 6750 explicitly labels invalid/expired/revoked bearer
                # tokens. A bare 401 has no such proof; never infer it.
                challenge=r.headers.get('WWW-Authenticate','')
                valid=explicit_invalid_bearer_challenge(challenge)
                return {'http_status':401,'category':'cf_credential_invalid_token' if valid else 'cf_credential_unauthenticated_unverified'}
            if status==403:return {'http_status':403,'category':'cf_credential_permission_denied'}
            if status!=200:return {'http_status':status if type(status) is int and 100<=status<=599 else None,'category':'cf_credential_unverified'}
            raw=bytearray()
            for part in r.iter_bytes(16384):
                if len(raw)+len(part)>512*1024:return {'http_status':200,'category':'cf_credential_catalog_unverified'}
                raw.extend(part)
            d=json.loads(raw)
            exact=isinstance(d,dict) and d.get('success') is True and not d.get('errors') and isinstance(d.get('result'),list) and any(isinstance(x,dict) and (x.get('name')==MODEL or x.get('id')==MODEL) for x in d['result'])
            return {'http_status':200,'category':'cf_credential_model_catalog_read_ok' if exact else 'cf_credential_catalog_unverified'}
    except Exception:return {'http_status':status if type(status) is int and 100<=status<=599 else None,'category':'cf_credential_unverified'}

def diagnose_held_credential(reader,body,*,config=None,clock=time.time,get=None):
    """One durable owner-confirmed diagnostic for the same currently configured token.
    No credential replacement, retry, inference, hold mutation or budget release.
    """
    if not isinstance(body,dict) or set(body)!={'confirm'} or body['confirm'] is not True:raise Held('cf_confirmation_required')
    config=config or Config.from_env(clock())
    if not config.valid(clock()) or not config.token.startswith('cfoat_'):raise Held('cf_credential_diagnostic_unavailable')
    q=reader.broker.art_queue;account=digest(config.account.encode());receipt=uuid.uuid4().hex;checked_fingerprint=credential_fingerprint(q,config)
    def op(doc):
        usage=doc.get('cloudflare_image_usage',{});hold=usage.get('hold',{});batch=usage.get('batch',{})
        failures=[{'identity':a.get('identity'),'run':a.get('run'),'scene':a.get('scene'),'code':a.get('code')} for a in usage.get('attempts',{}).values() if a.get('status')=='failed' and a.get('code') in ('cf_provider_denied','cf_provider_invalid_token','cf_provider_unauthenticated_unverified')]
        if usage.get('account')!=account or hold.get('code') not in ('cf_provider_denied','cf_provider_invalid_token','cf_provider_unauthenticated_unverified') or not failures or batch.get('status')!='paused' or provider_active(usage) or not idle(doc) or usage.get('credential_diagnostic'):raise Held('cf_credential_diagnostic_unavailable')
        usage['credential_diagnostic']={'status':'reserved','receipt':receipt,'account':account,'model':MODEL,'hold':dict(hold),'failed_attempts_sha256':digest(canonical(failures)),'checked_credential_fingerprint':checked_fingerprint,'at':clock()}
        return True,None
    q.ledger.mutate(op)
    result=model_catalog_credential_check(config,get=get)
    def finish(doc):
        usage=doc.get('cloudflare_image_usage',{});prior=usage.get('credential_diagnostic',{})
        if prior.get('status')!='reserved' or prior.get('receipt')!=receipt or usage.get('hold')!=prior.get('hold') or usage.get('account')!=account:raise Held('cf_credential_diagnostic_uncertain')
        prior.update(status='complete',finished_at=clock(),**result)
        return True,{'state':'credential_diagnostic_complete',**result,'generation_still_held':True,'resume_authorized':False}
    return q.ledger.mutate(finish)

def credential_diagnostic_status(reader):
    q=reader.broker.art_queue
    try:
        with q.ledger.lock:usage=q.ledger.read()[0].get('cloudflare_image_usage',{})
        d=usage.get('credential_diagnostic',{})
        return {'state':d.get('status','not_attempted'),'http_status':d.get('http_status'),'category':d.get('category'),'generation_still_held':bool(usage.get('hold')),'resume_authorized':False,'eligible':usage.get('hold',{}).get('code') in ('cf_provider_denied','cf_provider_invalid_token','cf_provider_unauthenticated_unverified') and not d and not provider_active(usage) and usage.get('batch',{}).get('status')=='paused'}
    except (ArchiveError,Held,ValueError,TypeError,KeyError,OSError):return {'state':'unverified','eligible':False,'resume_authorized':False}

def runtime_preflight_config():
    """New scoped API token diagnostics only, independent of generation flags."""
    account=os.getenv('MOUNT_HUA_CF_ACCOUNT_ID','');token=os.getenv('MOUNT_HUA_CF_TOKEN','')
    # Prior temporary cfoat OAuth credentials and invalid headers are not allowed.
    if not re.fullmatch('[0-9a-f]{32}',account) or not valid_bearer(token) or token.startswith('cfoat_'):raise Held('cf_runtime_preflight_unavailable')
    return account,token

def _runtime_preflight_public(record):
    return {'state':record.get('state','not_attempted'),'day':record.get('day'),'model':record.get('model'),'catalog_http_status':record.get('catalog_http_status'),'catalog_category':record.get('catalog_category'),'analytics_http_status':record.get('analytics_http_status'),'analytics_category':record.get('analytics_category'),'recorded_count':record.get('recorded_count'),'recorded_neurons_decimal':record.get('recorded_neurons_decimal'),'checked_at':record.get('finished_at'),'generation_authorized':False,'holds_modified':False,'inference_permission_verified':False}

def runtime_preflight_status(reader,*,clock=time.time):
    q=reader.broker.art_queue
    try:
        usage=q.ledger.read()[0].get('cloudflare_image_usage',{});r=usage.get('runtime_preflights',{}).get(day(clock()),{})
        return _runtime_preflight_public(r)
    except (ArchiveError,ValueError,TypeError,KeyError,OSError):return _runtime_preflight_public({'state':'unverified'})

def preflight_runtime_credential(reader,body,*,clock=time.time,get=None,post=None):
    """One owner-authorized read-only catalog and meter check per UTC day.
    CAS reservation is separate from past denial diagnostics, does not change
    any hold/budget/attempt/grant, and no inference endpoint is contacted.
    """
    from contextlib import contextmanager
    from hosted_forward_owner_plan import quiescent_provider,forward_stage_busy
    if not isinstance(body,dict) or set(body)!={'confirm','utc_day'} or body['confirm'] is not True or body['utc_day']!=day(clock()):raise Held('cf_runtime_preflight_confirmation_required')
    account,token=runtime_preflight_config();today=day(clock());q=reader.broker.art_queue;acct=digest(account.encode());rid=uuid.uuid4().hex
    config=Config(account,token,MAX_DAILY_NEURONS,today);fingerprint=credential_fingerprint(q,config)
    def quiet(doc):
        usage=doc.get('cloudflare_image_usage',{})
        return usage.get('account')==acct and idle(doc) and quiescent_provider(doc) and not forward_stage_busy(doc) and not any(not isinstance(a,dict) or a.get('status') not in ('complete','failed') or a.get('day')==today for a in usage.get('attempts',{}).values())
    def reserve(doc):
        if day(clock())!=today or not quiet(doc):raise Held('cf_runtime_preflight_unavailable')
        usage=doc['cloudflare_image_usage'];records=usage.setdefault('runtime_preflights',{})
        if not isinstance(records,dict) or today in records or len(records)>=32:raise Held('cf_runtime_preflight_already_checked')
        records[today]={'state':'reserved','receipt':rid,'day':today,'account':acct,'model':MODEL,'credential_fingerprint':fingerprint,'prior_hold':usage.get('hold'),'at':clock()}
        return True,None
    q.ledger.mutate(reserve)
    catalog=model_catalog_credential_check(config,get=get)
    result={'catalog_http_status':catalog['http_status'],'catalog_category':catalog['category'],'analytics_http_status':None,'analytics_category':'not_checked_catalog_unverified'}
    if catalog=={'http_status':200,'category':'cf_credential_model_catalog_read_ok'} and day(clock())==today:
        observed={'status':None}
        if post is None:post=lambda **kw:httpx.stream('POST','https://api.cloudflare.com/client/v4/graphql',**kw)
        @contextmanager
        def tracked_post(**kwargs):
            with post(**kwargs) as response:
                status=response.status_code
                if type(status) is int and 100<=status<=599:observed['status']=status
                yield response
        try:
            snapshot=account_usage_snapshot(config,clock=clock,post=tracked_post)
            if snapshot['day']!=today or snapshot['account']!=acct:raise Held('cf_analytics_unavailable')
            result.update(analytics_category='cf_analytics_exact_account_day',recorded_count=snapshot['count'],recorded_neurons_decimal=snapshot['neurons_decimal'])
        except Held:result['analytics_category']='cf_analytics_unverified'
        result['analytics_http_status']=observed['status']
    def finish(doc):
        usage=doc.get('cloudflare_image_usage',{});record=usage.get('runtime_preflights',{}).get(today,{})
        if not quiet(doc) or day(clock())!=today or record.get('state')!='reserved' or record.get('receipt')!=rid or record.get('credential_fingerprint')!=fingerprint or record.get('prior_hold')!=usage.get('hold'):raise Held('cf_runtime_preflight_unconfirmed')
        live_account,live_token=runtime_preflight_config()
        if live_account!=account or not hmac.compare_digest(credential_fingerprint(q,Config(live_account,live_token,MAX_DAILY_NEURONS,today)),fingerprint):raise Held('cf_runtime_preflight_unconfirmed')
        record.update(state='complete',finished_at=clock(),**result)
        return True,_runtime_preflight_public(record)
    return q.ledger.mutate(finish)

def credential_expiry_recovery_evidence(doc,*,account,new_fingerprint,replacement_readback,same_account_refresh_confirmed):
    """Pure prospective eligibility only; no hold reset, no retry or credential use.
    The historical merged denial receipt is deliberately ineligible.
    """
    usage=doc.get('cloudflare_image_usage',{});hold=usage.get('hold',{});diag=usage.get('credential_diagnostic',{});batch=usage.get('batch',{})
    if same_account_refresh_confirmed is not True or usage.get('account')!=account or hold.get('code')!='cf_provider_invalid_token' or hold.get('provider_http_status')!=401 or hold.get('provider_auth_error')!='invalid_token' or not isinstance(new_fingerprint,str) or not re.fullmatch('[0-9a-f]{64}',new_fingerprint) or provider_active(usage) or batch.get('status')!='paused' or usage.get('credential_expiry_recovery') or replacement_readback!={'http_status':200,'category':'cf_credential_model_catalog_read_ok'}:raise Held('cf_expiry_recovery_unproven')
    ident=hold.get('failed_identity');prior=usage.get('attempts',{}).get(ident,{})
    failed=[a for a in usage.get('attempts',{}).values() if a.get('status')!='complete']
    oldfp=prior.get('credential_fingerprint')
    if len(failed)!=1 or failed[0]!=prior or not isinstance(oldfp,str) or not re.fullmatch('[0-9a-f]{64}',oldfp) or hmac.compare_digest(oldfp,new_fingerprint) or prior.get('status')!='failed' or prior.get('code')!='cf_provider_invalid_token' or prior.get('provider_http_status')!=401 or prior.get('provider_auth_error')!='invalid_token' or hold.get('credential_fingerprint')!=oldfp or prior.get('repair_attempt') or prior.get('model')!=MODEL:raise Held('cf_expiry_recovery_unproven')
    expected_failures=[{'identity':prior.get('identity'),'run':prior.get('run'),'scene':prior.get('scene'),'code':prior.get('code')}]
    if diag.get('status')!='complete' or diag.get('account')!=account or diag.get('hold')!=hold or diag.get('http_status')!=401 or diag.get('category')!='cf_credential_invalid_token' or diag.get('checked_credential_fingerprint')!=oldfp or diag.get('failed_attempts_sha256')!=digest(canonical(expected_failures)):raise Held('cf_expiry_recovery_unproven')
    row=doc.get('art_jobs',{}).get(f"{prior.get('chapter')}:{prior.get('version')}",{})
    untouched_failed=row.get('state')=='failed' and row.get('phase')=='candidate_retry_required' and row.get('done')==0 and not row.get('candidate_batches') and not row.get('claim') and row.get('owner_plan_import',{}).get('state')=='complete' and row.get('owner_plan_import',{}).get('scene_review_policy')=='all_grounded_scene_changes_v1'
    if prior.get('chapter')!=296 or batch.get('chapter')!=prior.get('chapter') or batch.get('version')!=prior.get('version') or batch.get('art_revision')!=prior.get('art_revision') or row.get('art_revision')!=prior.get('art_revision') or row.get('candidate_upload') or row.get('repair_pending') or not idle(doc) or not quota_hold(doc) or (row.get('state')!='queued' and not untouched_failed):raise Held('cf_expiry_recovery_unproven')
    match=re.fullmatch('scene-([0-9]{3})',prior.get('scene',''))
    if not match or any(r.get('start')==int(match[1])-1 for r in row.get('candidate_batches',[])):raise Held('cf_expiry_recovery_unproven')
    return {'state':'exact_expiry_evidence_verified_for_review','chapter':prior['chapter'],'scene':prior['scene'],'failed_identity':ident,'inference_retry_authorized':False,'generation_still_held':True}
