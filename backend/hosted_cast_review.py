"""Scene-specific collision validation with explicit version-bound cast overrides."""
from copy import deepcopy
from hosted_speaker_review import digest
from hosted_speaker_attribution import key,UNKNOWN,NARRATOR
from services.private_archive import ArchiveError
VOICE={'am_adam':'Ryan','am_fenrir':'Eric','am_liam':'Aiden','am_michael':'Uncle_Fu','am_puck':'Dylan','am_echo':'Eric','am_onyx':'Uncle_Fu','am_eric':'Eric','af_heart':'Serena','af_bella':'Vivian','af_sarah':'Sohee','af_nicole':'Vivian','af_alloy':'Serena','af_aoede':'Ono_Anna','af_jessica':'Serena','af_sky':'Sohee'}
APPROVED=set(VOICE.values())
# Verified local profile class. Choose only one of the documented youthful
# Qwen presets for the elite prodigy, never random or an elder/female voice.
PROFILE_PRESETS={'elite_prodigy':('Aiden','Ryan','Dylan')}
def qwen_voice_for(c):
    if 'qwen_voice' in c:
        if c['qwen_voice'] not in APPROVED:raise ArchiveError('Unapproved Qwen cast override')
        return c['qwen_voice']
    return VOICE.get(c['voice'],'Serena' if 'f_' in c['voice'] else 'Ryan')
def collisions(plan,scenes):
    result=[]
    for i,(a,b) in enumerate(scenes):
        by_voice={}
        for c in plan:
            x,y=c['source_start'],c['source_end']
            if a<=x and y<=b and c['speaker']!=UNKNOWN:
                by_voice.setdefault(qwen_voice_for(c),{})[key(c['speaker'])]=c['speaker']
        for preset,speakers in by_voice.items():
            if len(speakers)>1:result.append({'scene':i,'preset':preset,'speakers':sorted(speakers.values())})
    return result
def validate_scenes(raw,plan,scenes):
    if not isinstance(scenes,(list,tuple)) or not 1<=len(scenes)<=60:raise ArchiveError('Invalid cast scene boundaries')
    normalized=[];pos=0
    for pair in scenes:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or type(pair[0])!=int or type(pair[1])!=int or pair[0]!=pos or not pos<pair[1]<=len(raw):raise ArchiveError('Cast scenes must cover source in order')
        normalized.append([pair[0],pair[1]]);pos=pair[1]
    if pos!=len(raw):raise ArchiveError('Cast scenes omit source intervals')
    for c in plan:
        if sum(a<=c['source_start'] and c['source_end']<=b for a,b in normalized)!=1:raise ArchiveError('Cast scene boundary cuts through a source cue')
    return normalized
def make_cast_receipt(raw,plan,scenes,overrides):
    scenes=validate_scenes(raw,plan,scenes)
    if not isinstance(overrides,list) or len(overrides)>12:raise ArchiveError('Invalid cast overrides')
    base=deepcopy(plan);seen=set()
    for request in overrides:
        if not isinstance(request,dict) or set(request)!={'speaker','preserve','profile','voice'}:raise ArchiveError('Invalid cast override fields')
        actor=key(request['speaker']);incumbent=key(request['preserve']);preset=request['voice']
        if actor==NARRATOR or actor==key(UNKNOWN) or actor in seen or actor==incumbent or preset not in PROFILE_PRESETS.get(request['profile'],()):raise ArchiveError('Invalid or unsupported cast override')
        seen.add(actor)
        existing=collisions(base,scenes)
        if not any({actor,incumbent}<={key(x) for x in row['speakers']} for row in existing):raise ArchiveError('No evidenced same-scene collision to repair')
        for c in base:
            if key(c['speaker'])==actor:c['qwen_voice']=preset
        if any(actor in {key(x) for x in row['speakers']} for row in collisions(base,scenes)):raise ArchiveError('Requested preset collides in this character’s speaking scene')
    # Residual collisions are visible, never described as fully distinct.
    remaining=collisions(base,scenes)
    return {'schema':1,'source_sha256':digest(raw),'scenes':scenes,'overrides':deepcopy(overrides),'remaining_collisions':remaining}
def apply_cast_receipt(raw,plan,receipt):
    if not isinstance(receipt,dict) or receipt.get('source_sha256')!=digest(raw) or receipt.get('schema')!=1:raise ArchiveError('Cast receipt is stale or malformed')
    if make_cast_receipt(raw,plan,receipt.get('scenes'),receipt.get('overrides'))!=receipt:raise ArchiveError('Cast receipt failed verification')
    revised=deepcopy(plan)
    for override in receipt['overrides']:
        for c in revised:
            if key(c['speaker'])==key(override['speaker']):c['qwen_voice']=override['voice']
    return revised

