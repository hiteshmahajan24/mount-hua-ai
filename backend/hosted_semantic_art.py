"""Conservative semantic segmentation from reviewed visual cue evidence.
This does not infer unseen events from arbitrary dialogue. Missing evidence waits.
"""
from hosted_story_art import ArtError
MAX_SCENES=120
def semantic_scenes(cue_ids,beats,max_count=MAX_SCENES):
    if not isinstance(beats,list) or len(beats)!=len(cue_ids):raise ArtError('Missing semantic evidence for final cues')
    fields={'cue','location','cast','action','memory','emotion','prompt','negative','characters','seed'}
    groups=[]
    previous=None
    for cue,b in zip(cue_ids,beats):
        if not isinstance(b,dict) or set(b)!=fields or b['cue']!=cue:raise ArtError('Unexpected semantic cue')
        # State labels must be short approved scene observations, not dialogue.
        for k in ('location','action','memory','emotion'):
            if not isinstance(b[k],str) or len(b[k])>160:raise ArtError('Bad semantic state')
        if not isinstance(b['cast'],list) or len(b['cast'])>3 or any(not isinstance(x,str) for x in b['cast']):raise ArtError('Bad semantic cast')
        if not isinstance(b['characters'],list) or sorted(b['cast'])!=sorted(x.get('id','') for x in b['characters']):raise ArtError('Semantic cast/reference mismatch')
        state=(b['location'],tuple(sorted(b['cast'])),b['action'],b['memory'],b['emotion'])
        if not b['location'] or not b['action']:raise ArtError('Missing scene evidence')
        if state==previous:
            groups[-1]['last_cue']=cue
            continue
        groups.append({'id':f'scene-{len(groups)+1:03d}','first_cue':cue,'last_cue':cue,**{k:b[k] for k in ('prompt','negative','characters','seed')}})
        previous=state
    if not 1<=len(groups)<=max_count:raise ArtError('Semantic scene count exceeds resource bound; review required')
    return groups
