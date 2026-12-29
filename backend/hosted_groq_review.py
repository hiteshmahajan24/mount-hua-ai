"""Optional Groq text-only outage fallback. One configured project, strict JSON, no retry.
No key rotation, provider discovery, logging, tools, billing changes or automatic paid use.
"""
import json,os,re,math,time,urllib.request,urllib.error
from hosted_speaker_review import NoRedirect
MODEL='openai/gpt-oss-120b'
PROTOCOL='groq-120b-structured-v1'
VISUAL_PROTOCOL='groq-120b-evidence-span-v3'
ENDPOINT='https://api.groq.com/openai/v1/chat/completions'
MODELS_ENDPOINT='https://api.groq.com/openai/v1/models'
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

def _invalid_key_error(exc):
    # Exact allowlisted official response, bounded; never retain arbitrary message/body.
    if exc.code!=401:return False
    try:
        blob=exc.read(4097)
        if len(blob)>4096:return False
        error=strict_json(blob)['error']
        return isinstance(error,dict) and error.get('code')=='invalid_api_key' and error.get('message')=='Invalid API Key' and error.get('type')=='invalid_request_error'
    except Exception:return False

def _provider_error_code(exc):
    if exc.code==401:return 'groq_provider_invalid_api_key' if _invalid_key_error(exc) else 'groq_provider_auth_unclassified'
    return {403:'groq_provider_permissions_denied',429:'groq_provider_429',503:'groq_provider_503'}.get(exc.code,'groq_provider_unavailable')

def primary_config_status(key):
    if not isinstance(key,str) or not key:return 'missing'
    if key!=key.strip():return 'surrounding_whitespace'
    return 'valid_format' if re.fullmatch(r'[A-Za-z0-9_.~+=-]{20,256}',key) else 'invalid_format'

def diagnostic_models_get(key):
    status=primary_config_status(key)
    if status!='valid_format':return {'http_status':None,'category':'primary_config_'+status}
    req=urllib.request.Request(MODELS_ENDPOINT,headers={'Authorization':'Bearer '+key,'Accept':'application/json'},method='GET')
    http_status=None
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect).open(req,timeout=15) as r:
            status=r.status;http_status=status if type(status) is int and 100<=status<=599 else None;blob=r.read(MAX_RESPONSE+1)
        if status!=200 or len(blob)>MAX_RESPONSE:return {'http_status':status if type(status) is int and 100<=status<=599 else None,'category':'response_unverified'}
        doc=strict_json(blob)
        if not isinstance(doc,dict) or doc.get('object')!='list' or not isinstance(doc.get('data'),list) or any(not isinstance(x,dict) or not isinstance(x.get('id'),str) for x in doc['data']):return {'http_status':200,'category':'response_unverified'}
        return {'http_status':200,'category':'credential_authenticated_model_listed' if any(x['id']==MODEL for x in doc['data']) else 'credential_authenticated_model_absent'}
    except urllib.error.HTTPError as exc:
        status=exc.code if type(exc.code) is int and 100<=exc.code<=599 else None
        return {'http_status':status,'category':_provider_error_code(exc)}
    except (urllib.error.URLError,TimeoutError,OSError):return {'http_status':None,'category':'groq_transport_failure'}
    except Exception:return {'http_status':http_status,'category':'response_unverified'}

def diagnostic_public(doc):
    receipt=doc.get('groq_usage',{}).get('credential_diagnostic',{})
    if not isinstance(receipt,dict) or receipt.get('status') not in ('reserved','complete'):return {'status':'not_attempted'}
    categories={'primary_config_missing','primary_config_surrounding_whitespace','primary_config_invalid_format','response_unverified','credential_authenticated_model_listed','credential_authenticated_model_absent','groq_provider_invalid_api_key','groq_provider_auth_unclassified','groq_provider_permissions_denied','groq_provider_429','groq_provider_503','groq_provider_unavailable','groq_transport_failure'}
    result={'status':receipt['status']}
    for k in ('at','completed_at'):
        v=receipt.get(k)
        if type(v) in (int,float) and math.isfinite(v):result[k]=v
    if receipt['status']=='complete':
        status=receipt.get('http_status');result['http_status']=status if type(status) is int and 100<=status<=599 else None
        category=receipt.get('category');result['category']=category if isinstance(category,str) and category in categories else 'response_unverified'
    return result

def diagnose_held_primary(ledger,*,clock=time.time):
    """One read-only diagnostic for legacy merged denial only; never clear the hold."""
    from hosted_batch_recovery import readiness_probe_active
    def reserve(doc):
        usage=doc.get('groq_usage',{});hold=usage.get('hold',{})
        if hold.get('code')!='groq_provider_denied' or usage.get('credential_diagnostic'):return False,None
        if readiness_probe_active(doc,clock()) or any(r.get('state')=='running' for r in doc.get('jobs',{}).values()) or any(r.get('state')=='running' or r.get('phase')=='planning_visual_evidence' or r.get('groq_visual',{}).get('status') in ('authorized','running') for r in doc.get('art_jobs',{}).values()) or any(r.get('status')=='reserved' or r.get('groq_attempt',{}).get('status')=='reserved' for r in doc.get('speaker_attempts',{}).values()):return False,None
        receipt={'status':'reserved','at':clock(),'hold':dict(hold)};usage['credential_diagnostic']=receipt;return True,dict(receipt)
    receipt=ledger.mutate(reserve)
    if receipt is None:return {'status':'held','category':'diagnostic_not_eligible_or_already_used'}
    result=diagnostic_models_get(os.getenv('MOUNT_HUA_GROQ_REVIEW_KEY'))
    def finish(doc):
        usage=doc.get('groq_usage',{});current=usage.get('credential_diagnostic')
        if current!=receipt or usage.get('hold')!=receipt['hold']:return False,False
        current.update(status='complete',completed_at=clock(),**result);return True,True
    if not ledger.mutate(finish):return {'status':'held','category':'diagnostic_outcome_unconfirmed'}
    return {'status':'complete',**result,'hold_preserved':True,'generation_authorized':False}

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
        except urllib.error.HTTPError as exc:raise GroqIssue(_provider_error_code(exc)) from None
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
    if code in ('groq_provider_429','groq_provider_503','groq_provider_denied','groq_provider_invalid_api_key','groq_provider_auth_unclassified','groq_provider_permissions_denied','groq_provider_unavailable','groq_transport_failure','groq_response_invalid'):
        doc.setdefault('groq_usage',{})['hold']={'code':code,'at':now}
