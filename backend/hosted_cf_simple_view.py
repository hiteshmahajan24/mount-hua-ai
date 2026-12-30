"""Offline V3 proposal: exact single-view identity crops for two reviewed simple
diagnostics. No route, flag, ledger writer, admission, or provider invocation.
No change to failed simple005 or V2. It must never become a broad quality gate.
"""
import io
from PIL import Image
from hosted_visual_worker import canonical,digest
import hosted_cloudflare_image as cf

REVISION='grounded-simple-single-view-v3-prototype'
CROPS={
 'lee_song_baek':{'original':'0a6fc98c44737dbd21ffa3d99080e82db9126ab8293078575373aae857f26c25','original_size':[1536,1024],'box':[1070,128,1430,512],'size':[360,384],'sha256':'71543f28aecbee9886ff2485720210ee0d87ae887f23f72bfc15407856f351d9'},
 'chung_myung':{'original':'73ebe59fc629c66107297407c816dd785bede87d99d4fee1fb92014238b85bd5','original_size':[1536,1024],'box':[390,0,1090,1024],'size':[349,510],'sha256':'a834a29efbaf48367f34c6da19515437d3a5132b0d067fc74783aaf79520f8ab'},
}
TARGETS={
 'scene-006':{
  'spec_sha256':'c4b42a1ce2fa45697831f08d327679defc73e20fba35bc7e974b4793dc65fd4c',
  'original_rejected_image_sha256':'cc04375b21cf7a5b6d16e6086eb7aba7065c5de6548dd6e7c393bed325abf118',
  'original_candidate':'cac4dc044cbc0b87d6c99261daa5ebae6d778cecca8736096c151e4ccec5ab6f','original_review_sha256':'c4429d799959ed426bd363b1ab45cfccfeb5ea6e2fd063575b850cb7dc8ba0da',
  'first':23,'last':26,'cast':['chung_myung','lee_song_baek'],'semantic':{'location':'tournament platform','action':'Chung questions amusement','memory':'present','emotion':'bemusement'},
  'foreground':'One shared historical timber tournament platform; continuous boards and coherent perspective behind both figures. Couple of distinct actors converse across the frame, in the same physical space.',
  'actors':{'chung_myung':'Screen-left, slight questioning head tilt toward Lee, nonchalant face; black/crimson robe with small red plum emblem, black high ponytail tied in red. Hands casual, no combat.','lee_song_baek':'Screen-right, calm conversational attention toward Chung, blue eyes, short-nape hair tied into silver-blue bun and exactly two flat white hair ribbons, ivory/navy crossover robe. No injury or new ornament.'}},
 'scene-012':{
  'spec_sha256':'d62a7a6bc78362fc730a5bbfc7ae0787ed923bca8bb497fb53a2f828e9b8bb47',
  'original_rejected_image_sha256':'6024287699093f54da9d790b939d2f0266c159388d350869a92bc66b34b6a0df',
  'original_candidate':'c6e5f57a6586b8ca4d9548d4fcb2f4ca8c99eff4a9901f28976dd1b118307ff3','original_review_sha256':'18dc20550d911115d18615f90279a303185b738000016ffa251acebcd70088cd',
  'first':46,'last':48,'cast':['chung_myung'],'semantic':{'location':'tournament platform','action':'Chung dismissive ear gesture','memory':'present','emotion':'nonchalant insistence'},
  'foreground':'One continuous historical timber tournament platform behind one three-quarter waist-up actor; timber boards and rail are visible. Keep the platform softly in focus enough to identify the period tournament setting, no other people.',
  'actors':{'chung_myung':'One center actor, naturally bends his elbow and touches one index fingertip to the visible ear opening in a casual dismissive gesture, not temple, cheek or mouth. Remaining fingers curl naturally; one connected arm. Nonchalant insistence. Exact red eyes, long black ponytail with red tie, small red plum emblem and crimson-trimmed black robe.'}},
}
def held(code='cf_simple_view_v3_held'):raise cf.Held(code)
def target(spec):
    t=TARGETS.get(spec.get('id'))
    if not t or digest(canonical(spec))!=t['spec_sha256'] or [c['id'] for c in spec['characters']]!=t['cast'] or spec.get('first_cue')!=f"cue-{t['first']:04d}" or spec.get('last_cue')!=f"cue-{t['last']:04d}":held()
    return t
def single_views(spec,refs):
    t=target(spec);ids=t['cast']
    if not isinstance(refs,dict) or set(refs)!=set(ids):held('cf_simple_view_v3_reference_held')
    parts=[]
    for c in spec['characters']:
        n=c['id'];r=CROPS[n];b=refs[n]
        if not isinstance(b,bytes) or not 1<=len(b)<=cf.MAX_PNG or digest(b)!=r['original']:held('cf_simple_view_v3_reference_held')
        try:
            with Image.open(io.BytesIO(b)) as im:
                if im.format!='PNG' or list(im.size)!=r['original_size'] or getattr(im,'n_frames',1)!=1 or im.mode not in ('RGB','RGBA'):held('cf_simple_view_v3_reference_held')
                im.load();crop=im.crop(tuple(r['box'])).convert('RGB');crop.thumbnail((510,510),Image.Resampling.LANCZOS)
                out=io.BytesIO();crop.save(out,format='PNG');data=out.getvalue()
                if list(crop.size)!=r['size'] or digest(data)!=r['sha256']:held('cf_simple_view_v3_reference_held')
                parts.append({'id':n,'region':c['region'],'original':r['original'],'sha256':r['sha256'],'size':r['size'],'transformed':True,'kind':'single_neutral_identity_view','crop_box':r['box'],'bytes':data})
        except cf.Held:raise
        except Exception:held('cf_simple_view_v3_reference_held')
    return parts
def fields(spec,parts,evidence):
    t=target(spec);legacy=cf._fields_v1(spec,parts,evidence);ids=t['cast']
    if len(parts)!=len(ids) or len(evidence)!=t['last']-t['first']+1:held()
    for i,item in enumerate(evidence,t['first']):
        cue=item.get('cue');state=item.get('semantic')
        if not isinstance(cue,dict) or cue.get('id')!=f"cue-{i:04d}" or state!={**t['semantic'],'cast':ids}:held()
    roles=[]
    for i,(actor,p) in enumerate(zip(spec['characters'],parts)):
        n=actor['id'];r=CROPS[n]
        if p.get('id')!=n or p.get('region')!=actor['region'] or p.get('original')!=r['original'] or p.get('kind')!='single_neutral_identity_view' or p.get('crop_box')!=r['box'] or p.get('size')!=r['size'] or p.get('sha256')!=r['sha256'] or not p.get('transformed') or not isinstance(p.get('bytes'),bytes) or digest(p['bytes'])!=r['sha256']:held('cf_simple_view_v3_reference_held')
        label=n.replace('_',' ').title()
        roles.append(f"Actor {chr(65+i)} = {label}, reference image {i} / input_image_{i}; only exact identity, hair, wardrobe and insignia from this single neutral view. {t['actors'][n]}")
    exact=spec['prompt']
    if exact.startswith(cf.V2_EXACT_DRAFT_PREFIX):exact=exact[len(cf.V2_EXACT_DRAFT_PREFIX):]
    prompt='\n'.join([
        'One finished cinematic 16:9 narrative illustration, one coherent camera frame in a real period scene. Exactly '+str(len(ids))+' distinct named '+('actor' if len(ids)==1 else 'actors')+', one visible body per actor. Show the source-specific action, not a portrait reference page.',
        'POSITIVE ENVIRONMENT AND ACTION: '+t['foreground'],
        *roles,
        'The supplied neutral identity crops are not the final body pose, composition or background. Build the historical environment continuously behind the scene. No contact sheet, split beige board, border, inset portrait, duplicated standing figure or neutral studio backdrop.',
        'SOURCE STATE: '+t['semantic']['action']+'; '+t['semantic']['location']+'; '+t['semantic']['memory']+'; '+t['semantic']['emotion']+'.',
        'EXACT REVIEWED ACTION AND CONTINUITY: '+exact,
        'STYLE: original Korean martial-arts manhwa, expressive ink, refined cel shadow, natural anatomy, continuous timber environment and coherent lighting.',
        'EXACT REVIEWED EXCLUSIONS / CONTINUITY: '+spec['negative']
    ])
    if len(prompt)>7000:held()
    return {**legacy,'prompt':prompt}
