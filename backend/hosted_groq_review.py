"""Optional Groq text-only outage fallback. One configured project, strict JSON, no retry.
No key rotation, provider discovery, logging, tools, billing changes or automatic paid use.
"""
import json,os,re,math,urllib.request,urllib.error
from hosted_speaker_review import NoRedirect
MODEL='openai/gpt-oss-120b'
PROTOCOL='groq-120b-structured-v1'
VISUAL_PROTOCOL='groq-120b-evidence-span-v3'
ENDPOINT='https://api.groq.com/openai/v1/chat/completions'
MAX_COMPLETION=3000
MAX_INPUT_BYTES=4500 # conservative admission estimate (not a provider tokenizer or quota proof)
MAX_RESPONSE=256*1024
PACE_SECONDS=61
MAX_DAILY_REQUESTS=90
MAX_DAILY_RESERVED_TOKENS=190000 # headroom below advertised 200k free/day
PER_REQUEST_RESERVED_TOKENS=MAX_INPUT_BYTES+MAX_COMPLETION
class GroqIssue(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)

def strict_schema(value):
    if isinstance(value,dict):
        out={k:strict_schema(v) for k,v in value.items()}
        if isinstance(out.get('type'),str):out['type']=out['type'].lower()
        if out.get('type')=='object':out['additionalProperties']=False
        return out
    if isinstance(value,list):return [strict_schema(v) for v in value]
    return value

def request_payload(prompt,data,schema):
    messages=[{'role':'system','content':prompt},{'role':'user','content':json.dumps(data,ensure_ascii=False,separators=(',',':'))}]
    shape={'name':'private_review','strict':True,'schema':strict_schema(schema)}
    payload={'model':MODEL,'messages':messages,'response_format':{'type':'json_schema','json_schema':shape},'temperature':0.1,'reasoning_effort':'low','max_completion_tokens':MAX_COMPLETION,'stream':False}
    if len(json.dumps({'messages':messages,'schema':shape},ensure_ascii=False,separators=(',',':')).encode())>MAX_INPUT_BYTES:raise GroqIssue('groq_input_budget')
    return payload

def strict_json(data):
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:raise ValueError()
            out[k]=v
        return out
    def invalid(_):raise ValueError()
    return json.loads(data,object_pairs_hook=unique,parse_constant=invalid)

class GroqClient:
    def __init__(self,key,*,free_confirmed,privacy_confirmed,text_consent):
        if free_confirmed is not True or privacy_confirmed is not True or text_consent is not True or not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_.~+=-]{20,256}',key):raise GroqIssue('groq_not_configured')
        self.key=key;self.last_usage_tokens=None
    def request(self,prompt,data,schema):
        self.last_usage_tokens=None
        payload=request_payload(prompt,data,schema)
        req=urllib.request.Request(ENDPOINT,data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'},method='POST')
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect).open(req,timeout=75) as r:blob=r.read(MAX_RESPONSE+1)
            if len(blob)>MAX_RESPONSE:raise ValueError()
            doc=strict_json(blob);choices=doc['choices']
            if doc.get('model')!=MODEL or not isinstance(choices,list) or len(choices)!=1 or choices[0].get('finish_reason')!='stop':raise ValueError()
            msg=choices[0]['message']
            if msg.get('role')!='assistant' or msg.get('tool_calls') or msg.get('refusal') or not isinstance(msg.get('content'),str):raise ValueError()
            result=strict_json(msg['content'])
            usage=doc.get('usage',{});p=usage.get('prompt_tokens') if isinstance(usage,dict) else None;c=usage.get('completion_tokens') if isinstance(usage,dict) else None;t=usage.get('total_tokens') if isinstance(usage,dict) else None
            if all(type(v) is int and v>=0 for v in (p,c,t)) and t==p+c and 0<t:self.last_usage_tokens=t
            return result
        except urllib.error.HTTPError as exc:raise GroqIssue({429:'groq_provider_429',503:'groq_provider_503',401:'groq_provider_denied',403:'groq_provider_denied'}.get(exc.code,'groq_provider_unavailable')) from None
        except (urllib.error.URLError,TimeoutError,OSError):raise GroqIssue('groq_transport_failure') from None
        except Exception:raise GroqIssue('groq_response_invalid') from None

def configured_client(scope):
    if scope not in ('visual','speaker') or os.getenv('MOUNT_HUA_GROQ_FREE_CONFIRMED')!='1' or os.getenv('MOUNT_HUA_GROQ_PRIVACY_CONFIRMED')!='1' or os.getenv('MOUNT_HUA_GROQ_'+scope.upper()+'_TEXT_CONSENT')!='1':return None
    key=os.getenv('MOUNT_HUA_GROQ_REVIEW_KEY')
    return GroqClient(key,free_confirmed=True,privacy_confirmed=True,text_consent=True) if key else None

def request_admission(doc,now):
    record=doc.get('groq_usage',{})
    if record.get('hold'):return 'held',None
    recent=record.get('requests',[]);actual=record.get('actual_tokens',{})
    if type(now) not in (int,float) or not math.isfinite(now) or not isinstance(recent,list) or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=now for v in recent) or recent!=sorted(set(recent)) or not isinstance(actual,dict) or any(type(v) is not int or not 0<v<=PER_REQUEST_RESERVED_TOKENS for v in actual.values()):return 'held',None
    recent=[v for v in recent if now-v<86400]
    used=sum(actual.get(str(v),PER_REQUEST_RESERVED_TOKENS) for v in recent)
    if len(recent)>=MAX_DAILY_REQUESTS or used+PER_REQUEST_RESERVED_TOKENS>MAX_DAILY_RESERVED_TOKENS:return 'daily_cap',None
    if recent and now-recent[-1]<PACE_SECONDS:return 'pacing',recent[-1]+PACE_SECONDS
    return 'ready',now

def reserve_request(doc,now):
    """Same shared pace/request caps; only securely reconciled actual token receipts reduce the daily reservation."""
    if request_admission(doc,now)[0]!='ready':return False
    record=doc.setdefault('groq_usage',{});recent=[v for v in record.get('requests',[]) if now-v<86400]
    record['actual_tokens']={k:v for k,v in record.get('actual_tokens',{}).items() if k in {str(n) for n in recent}};record['requests']=recent+[now];return True

def reconcile_actual_tokens(doc,request_at,total):
    if type(total) is not int or not 0<total<=PER_REQUEST_RESERVED_TOKENS:return False
    record=doc.get('groq_usage',{});requests=record.get('requests',[])
    if request_at not in requests:return False
    actual=record.setdefault('actual_tokens',{});key=str(request_at)
    if key in actual:return False
    actual[key]=total;return True

def record_failure(doc,code,now):
    # All Groq provider failures hold further requests pending review; no fallback back to Gemini.
    if code in ('groq_provider_429','groq_provider_503','groq_provider_denied','groq_provider_unavailable','groq_transport_failure','groq_response_invalid'):
        doc.setdefault('groq_usage',{})['hold']={'code':code,'at':now}
