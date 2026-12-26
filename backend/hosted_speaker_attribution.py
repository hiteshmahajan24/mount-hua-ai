"""Evidence-first, offline attribution of owner-provided novel text.

The legacy model is a proposal, not a source of wording or ground truth. Every
render cue corresponds to an exact source span. Ambiguous speech is explicitly
unresolved and read with the neutral narrator voice, never a guessed character.
This module deliberately makes no network calls and accepts no generated code.
"""
import re
import unicodedata
from collections import Counter,defaultdict
from services.private_archive import ArchiveError

NARRATOR='narrator'
UNKNOWN='Unknown speaker'
HEADER='Tap the text to show or hide reading controls.'
# Exact site chrome copied into existing authorized text files. Exclude only
# this complete terminal UI signature, never a similar story sentence.
FOOTER=('Return of the Mount Hua Sect\n\n'
        'Supported formats: .png, .jpg, .jpeg, .webp, .gifAllowed hosts: postimg.cc, imgur.com\n\n'
        'Help us keep the community safe\n\nThis action cannot be undone\n\n'
        'Are you sure you want to delete this comment? This will permanently remove the comment and all its replies if any.')
ALIASES={
    'cheongmyeong':'Chung Myung','cheong myeong':'Chung Myung',
    'chungmyung':'Chung Myung','chung myung':'Chung Myung',
    'baekcheon':'Baek Cheon','baek cheon':'Baek Cheon',
    'yoon jong':'Yoon Jong','yun jong':'Yoon Jong',
    'jo geol':'Jo Gul','jogul':'Jo Gul','jo gul':'Jo Gul',
    'yu iseol':'Yu Yiseol','yoo iseol':'Yu Yiseol','yu i seol':'Yu Yiseol','yu yiseol':'Yu Yiseol',
    'tang so so':'Tang Soso','dang soso':'Tang Soso','tang soso':'Tang Soso',
    'hyun yeong':'Hyun Young','hyeon young':'Hyun Young','hyun young':'Hyun Young',
    'hyunsang':'Hyun Sang','hyun sang':'Hyun Sang','hyun jong':'Hyun Jong',
    'un geom':'Un Geom','ungeom':'Un Geom','un am':'Un Am','unam':'Un Am',
    'hye yeon':'Hae Yeon','hyeyeon':'Hae Yeon','hae yeon':'Hae Yeon',
    'hong dae gwang':'Hong Daekwang','hong dae kwang':'Hong Daekwang','hong daekwang':'Hong Daekwang',
    'im so byeong':'Im So-byeong','im sobyeong':'Im So-byeong',
    'jang il so':'Jang Ilso','jang ilso':'Jang Ilso',
    'namgung do wei':'Namgung Dowi','namgung dowi':'Namgung Dowi',
    'jin geum ryong':'Jin Geum-Ryong','jin geumryong':'Jin Geum-Ryong',
}
VOICE={
    'chung myung':'am_puck','baek cheon':'am_fenrir','yoon jong':'am_michael',
    'jo gul':'am_liam','yu yiseol':'af_jessica','tang soso':'af_heart',
    'hyun jong':'am_eric','hyun young':'am_eric','hyun sang':'am_eric',
    'un geom':'am_michael','un am':'am_michael','hong daekwang':'am_fenrir',
    'im so byeong':'am_onyx','hae yeon':'am_michael','jang ilso':'am_onyx',
}
VALID_VOICES=set(VOICE.values())|{'am_adam','am_echo','af_bella','af_sarah','af_nicole','af_alloy','af_aoede','af_sky'}
SAY=r'(?:said|asked|answered|replied|responded|shouted|yelled|screamed|cried|called|whispered|murmured|muttered|grunted|growled|snapped|bellowed|exclaimed|continued|spoke|snorted|hissed|stammered|stuttered|retorted|uttered|declared|begged|ordered|warned)'
THINK=r'(?:thought|wondered|reflected|reasoned|considered|realized|remembered)'
# Do not mistake punctuation in names or ordinary contractions for quote delimiters.
QUOTE=re.compile(r'“[^”]+”|"[^"\n]+"|‘(?:[^’]|’(?=\w))+?’(?=\s|$|[,.!?;:])|(?<!\w)\x60[^\n]+?[\x27’](?=\s|$|[,.!?;:])')
# Generic newly introduced proper names, additionally restricted to a reporting verb.
PROPER=r'(?!(?:When|While|After|Before|As|If|Then|Seeing|Looking|Unlike|The)\b)[A-Z][a-z]+(?:[- ][A-Z][a-z]+){0,3}'
NONNAME={'he','she','they','we','i','you','it','the','a','an','and','but','then','someone','everyone','nobody','this','that','his','her','their','all'}

def key(name):
    return re.sub(r'[\s_-]+',' ',str(name).strip().casefold())
def canonical(name):
    n=' '.join(str(name).split())
    if not n or key(n) in NONNAME:return None
    return ALIASES.get(key(n),n)
def textkey(text):
    return ' '.join(unicodedata.normalize('NFKC',str(text)).translate(str.maketrans({'’':"'",'‘':"'",'“':'"','”':'"','\x60':"'"})).split()).strip('"').strip("'").lstrip('-—–').strip().casefold()

def story_start(raw):
    # The lone known site-reader instruction is UI chrome, not story text.
    m=re.match(r'^\s*'+re.escape(HEADER)+r'\s*',raw)
    return m.end() if m else 0

def story_end(raw):
    tail=raw.rstrip()
    return len(tail)-len(FOOTER) if tail.endswith(FOOTER) else len(raw)

def trim_span(raw,start,end):
    while start<end and raw[start].isspace():start+=1
    while start<end and raw[end-1].isspace():end-=1
    return start,end

def partition(raw):
    """Quote spans, then exact narration paragraphs, with bounded chunks."""
    start=story_start(raw);end=story_end(raw)
    def genuine_quote(m):
        if m.group()[0] not in "‘\x60":return True
        previous=raw[max(start,raw.rfind('\n',start,m.start())+1):m.start()].rstrip()
        next_line=raw.find('\n',m.end(),end)
        following=raw[m.end():end if next_line<0 else next_line].lstrip()
        content=m.group()[1:-1].rstrip()
        # Inline quoted terms/titles remain in the narration paragraph. A
        # thought introduced by a reporting comma/colon or separate line stays
        # a thought.
        inline=bool(previous and following and previous[-1] not in ',:' and content and content[-1] not in '.!?…' and re.match(r'\w',following))
        return not inline
    quotes=[m for m in QUOTE.finditer(raw,start,end) if genuine_quote(m)]
    # A stray double quote should fail before consuming a GPU, not become prose.
    remaining=raw[start:end]
    for m in reversed(quotes):
        if m.group()[0] in '"“':
            a,b=m.start()-start,m.end()-start;remaining=remaining[:a]+remaining[b:]
    if any(c in remaining for c in '“”"'):raise ArchiveError('Unbalanced dialogue quotation in source')
    out=[]
    def narration(a,b):
        boundary=a
        for sep in re.finditer(r'\n\s*\n',raw[a:b]):
            cut=a+sep.start()
            append('narration',boundary,cut)
            boundary=a+sep.end()
        append('narration',boundary,b)
    def append(kind,a,b):
        a,b=trim_span(raw,a,b)
        while a<b:
            stop=b
            if b-a>1150:
                window=raw[a:a+1150]
                ends=list(re.finditer(r'[.!?;]\s+|\s+',window))
                if not ends:raise ArchiveError('Source token exceeds render cue bound')
                stop=a+ends[-1].end()
            a,e=trim_span(raw,a,stop)
            if a<e:
                actual='remembered_dialogue' if kind=='narration' and re.match(r'^[-—–]\s*\w',raw[a:e]) else kind
                out.append((actual,a,e))
            a,b=trim_span(raw,stop,b)
    cursor=start
    for m in quotes:
        narration(cursor,m.start())
        # Keep the delimiters in subtitle/source spans; do not pronounce them.
        append('dialogue' if m.group()[0] in '"“' else 'thought',m.start(),m.end())
        cursor=m.end()
    narration(cursor,end)
    if not out or len(out)>301:raise ArchiveError('Verified source exceeds supported render cue bound')
    return out

def nearest_clause(raw,a,b,side):
    # Context is tightly bounded and never crosses another quote. On the right,
    # a fresh paragraph is not evidence that the last dialogue was spoken by it.
    if side=='before':
        start=max(0,a-350);text=raw[start:a]
        marks=list(re.finditer(r'["“”‘’]\s*(?=\n|$)',text))
        if marks:start+=marks[-1].end();text=raw[start:a]
        return start,text
    text=raw[b:min(len(raw),b+240)]
    end=re.search(r'\n\s*\n|["“”]',text)
    return b,text[:end.start()] if end else text

def candidate_names(legacy):
    result={v for v in ALIASES.values()}
    for c in legacy:
        n=canonical(c.get('speaker',''))
        if n and key(n) not in {NARRATOR,key(UNKNOWN)} and len(n)<=80:result.add(n)
    return result

def direct(raw,a,b,kind,names):
    verb=THINK if kind=='thought' else SAY
    # Name aliases are recognized even when the legacy label is incorrect.
    variants=set(names)|set(ALIASES)
    variants={re.escape(n).replace(r'\ ',r'[\s-]+') for n in variants if n}
    name='(?:'+'|'.join(sorted(variants,key=len,reverse=True))+'|(?-i:'+PROPER+'))'
    # Named reporting verb. Words like "Alice asked Bob" support Alice, not Bob.
    subj=rf'(?<![\w-])(?P<name>{name})(?:,\s*(?:who|having)\s+[^,\n.!?]{{1,65}},)?(?:\s+(?:looked|turned|stood|smiled|frowned|glared|gestured|lifted|raised|lowered|opened|closed|took|clenched|nodded|shook|paused)\b[^\n.!?"]{{0,75}}?\s+and)?\s+(?:(?:quietly|slowly|softly|loudly|angrily|calmly|finally|then|firmly|suddenly|habitually|simply)\s+)?(?P<verb>{verb})(?!\w)'
    inv=rf'(?P<verb>{verb})\s+(?:(?:quietly|slowly|softly|loudly)\s+)?(?P<name>{name})(?![\w-])'
    found=[]
    for side in ('before','after'):
        base,clause=nearest_clause(raw,a,b,side)
        if side=='before':
            # Last complete clause immediately leading into the quote.
            for m in re.finditer(subj,clause,flags=re.I):
                tail=clause[m.end():]
                if len(tail)>85 or '"' in tail or '”' in tail or '“' in tail:continue
                if re.search(r'[.!?]\s*\S',tail) or re.search(r'\n\s*\n\s*\S',tail):continue
                if re.search(r'\b(?:and|but)\s+(?:he|she|they|I)\b',tail,re.I):continue
                n=canonical(m.group('name'))
                # Generic names require original capitalized spelling; do not
                # interpret phrases such as "his opponent" as names.
                actual=m.group('name')
                if n and (key(n) in {key(v) for v in names} or re.fullmatch(PROPER,actual)):
                    found.append((n,base+m.start(),base+m.end(),'before'))
        else:
            for pattern in (subj,inv):
                m=re.match(r"^\s*[,.;:]?\s*"+pattern,clause,re.I)
                if m:
                    n=canonical(m.group('name'))
                    if n and (key(n) in {key(v) for v in names} or re.fullmatch(PROPER,m.group('name'))):
                        found.append((n,base+m.start(),base+m.end(),'after'))
    before=[item for item in found if item[3]=='before']
    if len(before)>1:
        # In "When Alice shouted, Bob nodded and said, ...", the last
        # explicit reporting clause introduces the actual following quote.
        # Still hold when a subsequent post-quotation tag contradicts it.
        nearest=max(before,key=lambda x:x[2])
        found=[nearest]+[item for item in found if item[3]=='after']
    unique={key(x[0]) for x in found}
    if len(unique)>1:return 'conflict',None
    if found:
        name,s,e,side=found[-1];return name,{'method':'explicit_reporting_clause','start':s,'end':e,'side':side}
    return None,None


def action_context(raw,a,b,name):
    """Find a grammatical subject, not a name merely mentioned as an object.

    Adjacent narration only, excluding all quoted content. Action evidence is
    weaker than a reporting clause and can corroborate a model proposal, not
    independently name an otherwise unknown speaker.
    """
    candidate=canonical(name)
    if not candidate:return None
    variants={candidate}|{alias for alias,n in ALIASES.items() if key(n)==key(candidate)}
    alternatives='|'.join(sorted((re.escape(n).replace(r'\ ',r'[\s-]+') for n in variants),key=len,reverse=True))
    action=r'(?:said|asked|spoke|called|shouted|smiled|grinned|laughed|sneered|snorted|frowned|looked|turned|stood|rose|approached|stepped|moved|nodded|shook|stared|glared|clenched|gripped|bit|took|pressed|cursed|gestured|sighed|gulped|thought|wondered|remembered|realized)'
    pattern=rf'(?:^|[.!?\n]\s*|,\s*)(?P<subject>{alternatives})\s+(?:(?:then|slowly|firmly|finally|suddenly|quietly|habitually|simply)\s+)?{action}\b'
    base=max(story_start(raw),a-650);context=raw[base:a]
    # Drop text through the most recent dialogue boundary. The previous
    # character's utterance is not a safe attribution hint.
    matches=list(QUOTE.finditer(context))
    if matches:
        base+=matches[-1].end();context=raw[base:a]
    matches=list(re.finditer(pattern,context,re.I))
    if not matches:return None
    m=matches[-1]
    if len(context)-m.end()>300:return None
    return {'start':base+m.start('subject'),'end':base+m.end()}


def forward_action_context(raw,a,b,name):
    """A close subsequent speaking/expressive action can confirm a proposal."""
    candidate=canonical(name)
    if not candidate:return None
    tail=raw[b:min(len(raw),b+320)]
    quote=QUOTE.search(tail)
    if quote:tail=tail[:quote.start()]
    variants={candidate}|{alias for alias,n in ALIASES.items() if key(n)==key(candidate)}
    alternative='|'.join(sorted((re.escape(n).replace(r'\ ',r'[\s-]+') for n in variants),key=len,reverse=True))
    verbs=r'(?:jumped|stood|rose|shouted|yelled|cried|spoke|continued|said|asked|replied|growled|laughed|smiled|snorted|cursed|called|exclaimed|murmured)'
    m=re.search(rf'(?:^|[.!?\n]\s*)(?P<subject>{alternative})\s+(?:(?:then|suddenly|slowly|firmly)\s+)?{verbs}\b',tail.lstrip(),re.I)
    if not m:return None
    base=b+(len(tail)-len(tail.lstrip()))
    return {'start':base+m.start('subject'),'end':base+m.end()}

def resolve_plan(raw,legacy):
    if not isinstance(raw,str) or not raw.strip():raise ArchiveError('Exact source text unavailable')
    if not isinstance(legacy,list) or not legacy:raise ArchiveError('Legacy scene analysis unavailable')
    spans=partition(raw)
    names=candidate_names(legacy)
    by_text=defaultdict(list);voices=defaultdict(Counter)
    for c in legacy:
        if not isinstance(c,dict):raise ArchiveError('Invalid legacy scene analysis')
        n=canonical(c.get('speaker',''))
        if n:
            by_text[textkey(c.get('text',''))].append(c)
            if c.get('voice') in VALID_VOICES:voices[key(n)][c['voice']]+=1
    direct_idx={}
    for i,(kind,a,b) in enumerate(spans):
        if kind!='narration':direct_idx[i]=direct(raw,a,b,kind,names)
    result=[]
    for i,(kind,a,b) in enumerate(spans):
        original=raw[a:b]
        # Strip delimiters only, preserve all source words and punctuation.
        spoken=original
        if kind!='narration':
            if spoken[0] in '"“‘\x60-—–':spoken=spoken[1:]
            if spoken.endswith(('"','”','’',"'")):spoken=spoken[:-1]
        spoken=spoken.strip()
        choices=by_text[textkey(spoken)]
        proposal=choices[0] if len(choices)==1 else {}
        legacy_name=canonical(proposal.get('speaker',''))
        speaker=NARRATOR
        attribution={'confidence':'high','method':'source_narration'}
        if kind!='narration':
            speaker,ev=direct_idx[i]
            if speaker and speaker!='conflict':
                attribution={'confidence':'high',**ev}
            elif speaker=='conflict':
                speaker=UNKNOWN;attribution={'confidence':'unresolved','method':'conflicting_reporting_clauses'}
            else:
                speaker=UNKNOWN;attribution={'confidence':'unresolved','method':'no_independent_evidence'}
                # A model proposal is only used when independently anchored by a
                # nearby verified reporting clause. A name inside the current
                # quoted dialogue can be an addressee and is not evidence.
                if legacy_name and key(legacy_name) not in (NARRATOR,key(UNKNOWN)):
                    nearby=[]
                    for j,(n,evidence) in direct_idx.items():
                        if n and n!='conflict' and evidence and key(n)==key(legacy_name) and abs(j-i)<=8 and abs(spans[j][1]-a)<=700:
                            nearby.append((abs(spans[j][1]-a),j,evidence))
                    # Reject explicit vocative at the start ("Alice, ...").
                    vocative=re.match(r'^\s*'+re.escape(legacy_name)+r'\s*[,!?:]',spoken,re.I)
                    action_evidence=action_context(raw,a,b,legacy_name) or forward_action_context(raw,a,b,legacy_name)
                    if action_evidence and not vocative:
                        speaker=legacy_name
                        attribution={'confidence':'corroborated','method':'legacy_proposal_and_adjacent_action_subject',**action_evidence}
                    elif nearby and not vocative:
                        _,j,evidence=min(nearby,key=lambda x:x[0])
                        speaker=legacy_name
                        attribution={'confidence':'corroborated','method':'legacy_proposal_and_nearby_reporting_clause','anchor_index':j,'start':evidence['start'],'end':evidence['end']}
        if speaker in (NARRATOR,UNKNOWN):voice='am_adam'
        else:voice=VOICE.get(key(speaker)) or (voices[key(speaker)].most_common(1)[0][0] if voices[key(speaker)] else 'am_adam')
        # Old emotion is only inherited with the same cue AND same speaker,
        # rather than transferring another character's actor direction.
        emotion=str(proposal.get('emotion','neutral')) if legacy_name and key(legacy_name)==key(speaker) else 'neutral'
        speed=proposal.get('speed',1.0) if legacy_name and key(legacy_name)==key(speaker) else 1.0
        if not isinstance(speed,(int,float)) or not .5<=speed<=2:speed=1.0
        result.append({'speaker':speaker,'voice':voice,'text':original,'spoken_text':spoken,'kind':kind,'emotion':emotion,'speed':speed,'source_start':a,'source_end':b,'attribution':attribution})
    verify(raw,result,names)
    return result

def verify(raw,plan,names):
    """Independent structural/evidence gate; checks against original text again."""
    pos=story_start(raw)
    spans=partition(raw)
    if len(plan)!=len(spans):raise ArchiveError('Plan does not cover verified source segments')
    for i,(cue,(kind,a,b)) in enumerate(zip(plan,spans)):
        if (cue['kind'],cue['source_start'],cue['source_end'])!=(kind,a,b) or cue['text']!=raw[a:b] or raw[pos:a].strip() or not cue['spoken_text'].strip():
            raise ArchiveError('Plan omitted or modified source words')
        pos=b
        speaker=cue['speaker'];att=cue['attribution']
        if kind=='narration':
            if speaker!=NARRATOR or cue['voice']!='am_adam':raise ArchiveError('Narration assigned to an actor')
        elif speaker==UNKNOWN:
            if cue['voice']!='am_adam' or att['confidence']!='unresolved':raise ArchiveError('Unknown speaker must remain neutral')
        elif att['confidence']=='high':
            found,evidence=direct(raw,a,b,kind,names)
            if key(found)!=key(speaker) or not evidence or (evidence['start'],evidence['end'])!=(att['start'],att['end']):raise ArchiveError('Unverified direct speaker claim')
        elif att['confidence']=='corroborated' and att['method']=='legacy_proposal_and_adjacent_action_subject':
            ev=action_context(raw,a,b,speaker) or forward_action_context(raw,a,b,speaker)
            if not ev or (ev['start'],ev['end'])!=(att['start'],att['end']):raise ArchiveError('Unverified action subject claim')
        elif att['confidence']=='corroborated':
            j=att['anchor_index'];k,sa,sb=spans[j]
            found,evidence=direct(raw,sa,sb,k,names)
            if k=='narration' or not evidence or key(found)!=key(speaker) or abs(j-i)>8 or abs(sa-a)>700 or (evidence['start'],evidence['end'])!=(att['start'],att['end']):raise ArchiveError('Unverified contextual speaker claim')
        else:raise ArchiveError('Speaker claim has no verified evidence')
    if raw[pos:story_end(raw)].strip():raise ArchiveError('Trailing source text lost')

