"""Explicit, source-bound local contextual review; no claim of human authorship."""
from copy import deepcopy
from hosted_speaker_attribution import canonical,key,textkey,VOICE,VALID_VOICES,UNKNOWN,NARRATOR
from hosted_speaker_review import digest,cue_id,mentions
from services.private_archive import ArchiveError
GROUP='Unnamed Mount Hua disciple / crowd'
ANNOUNCER='Unnamed tournament announcer'
AUDIENCE='Unnamed tournament audience / crowd'
REFEREE='Unnamed tournament referee'

def make_local_receipt(raw,legacy,plan,decisions,*,reviewed=False):
    if reviewed is not True or not isinstance(decisions,list) or len(decisions)>301:raise ArchiveError('Explicit local context review required')
    rows={cue_id(c):c for c in plan}
    seen=set();verified=[]
    for row in decisions:
        required={'id','speaker','kind','evidence_start','evidence_end','rationale','voice'}
        if not isinstance(row,dict) or set(row)!=required or row['id'] not in rows or row['id'] in seen:raise ArchiveError('Invalid or duplicate locally reviewed cue')
        ident=row['id'];seen.add(ident);c=rows[ident]
        same_identity=key(canonical(row['speaker']))==key(c['speaker']) and row['kind']==c['kind']
        voice_only=same_identity and c['kind']!='narration' and row['voice']!=c['voice']
        if c['attribution']['confidence'] not in ('unresolved','corroborated') and not (c['kind']=='narration' and row['kind'] in ('thought','remembered_dialogue')) and not voice_only:
            raise ArchiveError('Local review cannot silently override a resolved dialogue')
        if row['kind'] not in ('dialogue','thought','remembered_dialogue') or c['kind']!='narration' and c['kind']!=row['kind']:raise ArchiveError('Invalid local cue kind')
        a,b=row['evidence_start'],row['evidence_end']
        if type(a)!=int or type(b)!=int or not 0<=a<b<=len(raw) or b-a>600 or b-a<12 or not (b<=c['source_start'] or a>=c['source_end']) or min(abs(a-c['source_end']),abs(b-c['source_start']))>1600:raise ArchiveError('Local review evidence is not nearby exact source')
        speaker=canonical(row['speaker'])
        if not speaker or speaker in (NARRATOR,UNKNOWN) or row['voice'] not in VALID_VOICES or not isinstance(row['rationale'],str) or not 15<=len(row['rationale'])<=500:raise ArchiveError('Invalid local speaker evidence')
        if speaker==GROUP:
            if 'disciples' not in raw[a:b].casefold():raise ArchiveError('Unresolved individual cannot be assigned to an unsupported group')
        elif speaker==AUDIENCE:
            if 'audience' not in raw[a:b].casefold():raise ArchiveError('Audience group role lacks exact source evidence')
        elif speaker==REFEREE:
            if 'referee' not in raw[a:b].casefold() and 'refereeing' not in raw[a:b].casefold():raise ArchiveError('Referee role lacks exact source evidence')
        elif speaker==ANNOUNCER:
            if 'winner' not in c['spoken_text'].casefold() or 'cheers' not in raw[a:b].casefold():raise ArchiveError('Unidentified announcer role lacks result and audience context')
        elif not mentions(raw[a:b],speaker):raise ArchiveError('Named local speaker does not appear in the evidence')
        item={**row,'speaker':speaker,'evidence_sha256':digest(raw[a:b])}
        if speaker in (GROUP,AUDIENCE,ANNOUNCER,REFEREE):item['individual_identity']='unresolved_group_label' if speaker in (GROUP,AUDIENCE) else 'unresolved_role_label'
        verified.append(item)
    return {'schema':1,'reviewer':'local_context_review','source_sha256':digest(raw),'decisions':verified}

def apply_local_receipt(raw,legacy,plan,receipt):
    if not isinstance(receipt,dict) or set(receipt)!={'schema','reviewer','source_sha256','decisions'} or receipt.get('schema')!=1 or receipt.get('reviewer')!='local_context_review' or receipt.get('source_sha256')!=digest(raw) or not isinstance(receipt.get('decisions'),list):raise ArchiveError('Local speaker review is stale or malformed')
    decisions=[]
    for d in receipt['decisions']:
        if not isinstance(d,dict) or 'evidence_sha256' not in d:raise ArchiveError('Incomplete local evidence')
        decisions.append({k:v for k,v in d.items() if k not in ('evidence_sha256','individual_identity')})
    if make_local_receipt(raw,legacy,plan,decisions,reviewed=True)!=receipt:raise ArchiveError('Local source review failed verification')
    revised=deepcopy(plan);byid={cue_id(c):c for c in revised}
    for d in receipt['decisions']:
        c=byid[d['id']]
        c.update(speaker=d['speaker'],voice=d['voice'],kind=d['kind'])
        legacy_matches=[x for x in legacy if textkey(x.get('text',''))==textkey(c['spoken_text']) and key(canonical(x.get('speaker','')))==key(d['speaker'])]
        if len(legacy_matches)==1:
            c['emotion']=str(legacy_matches[0].get('emotion','neutral'))
            speed=legacy_matches[0].get('speed',1.0)
            c['speed']=speed if isinstance(speed,(int,float)) and .5<=speed<=2 else 1.0
        c['attribution']={'confidence':'local_context_review','method':'explicit_local_evidence_review','start':d['evidence_start'],'end':d['evidence_end'],'evidence_sha256':d['evidence_sha256'],'rationale':d['rationale']}
        if d.get('individual_identity'):c['attribution']['individual_identity']=d['individual_identity']
    return revised

