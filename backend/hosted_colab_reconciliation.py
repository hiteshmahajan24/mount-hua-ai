"""Read-only exact named Colab runtime and operation evidence; never allocate.
A missing runtime or no visible operation is not proof of a terminal request.
"""
import json,re
import httpx
from hosted_gpu_hold import gpu_hold,REASONS
from services.private_archive import ArchiveError

MAX_PAGES=4
PAGE_SIZE=20
MAX_RESPONSE_BYTES=2*1024*1024
OP_PATTERN=re.compile(r'operations/[A-Za-z0-9_./-]{1,300}')
RPC_CODES={1:'CANCELLED',2:'UNKNOWN',3:'INVALID_ARGUMENT',4:'DEADLINE_EXCEEDED',5:'NOT_FOUND',6:'ALREADY_EXISTS',7:'PERMISSION_DENIED',8:'RESOURCE_EXHAUSTED',9:'FAILED_PRECONDITION',10:'ABORTED',11:'OUT_OF_RANGE',12:'UNIMPLEMENTED',13:'INTERNAL',14:'UNAVAILABLE',15:'DATA_LOSS',16:'UNAUTHENTICATED'}

def _get(client,url,params=None):
    # Do not log response text; runtime resources may contain proxy credentials.
    try:
        with client.stream('GET',url,params=params) as r:
            status=r.status_code
            if type(status) is not int or not 100<=status<=599:return None,None
            data=bytearray()
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data)>MAX_RESPONSE_BYTES:return status,None
            try:value=json.loads(data)
            except (ValueError,UnicodeError):value=None
            return status,value if isinstance(value,dict) else None
    except (httpx.HTTPError,ValueError,TypeError,OSError):return None,None

def _op_name(x):
    return isinstance(x,str) and OP_PATTERN.fullmatch(x) and '..' not in x and not x.endswith('/')

def _correlated(op,target):
    """Only documented Runtime response, or explicit Colab create metadata target.
    Unknown free text/IDs/timestamps are never linked to the exact job.
    """
    if not isinstance(op,dict) or not _op_name(op.get('name')):return False
    result=op.get('response')
    if isinstance(result,dict) and result.get('name')==target:
        kind=result.get('@type')
        if kind is None or isinstance(kind,str) and re.fullmatch(r'type.googleapis.com/[A-Za-z0-9_.]+\.Runtime',kind) and ('colaboratory' in kind.lower() or 'colab' in kind.lower()):return True
    meta=op.get('metadata')
    if not isinstance(meta,dict):return False
    kind=meta.get('@type')
    if not isinstance(kind,str) or not re.fullmatch(r'type.googleapis.com/[A-Za-z0-9_.]+\.CreateRuntimeMetadata',kind) or not any(x in kind.lower() for x in ('colaboratory','colab')):return False
    # Check structured exact target fields only; do not search arbitrary metadata.
    uid=target.split('/',1)[1]
    request=meta.get('request');runtime=meta.get('runtime')
    targets=[]
    for key in ('runtimeName','resourceName','target'):
        if key in meta:targets.append(meta[key]==target)
    if 'runtimeId' in meta:targets.append(meta['runtimeId']==uid)
    if isinstance(runtime,dict) and 'name' in runtime:targets.append(runtime['name']==target)
    if isinstance(request,dict) and 'runtimeId' in request:targets.append(request['runtimeId']==uid)
    return bool(targets) and all(targets)

def _operation_evidence(value,target):
    if not _correlated(value,target):return {'operation_state':'unknown'}
    done=value.get('done')
    if done is False and 'error' not in value and 'response' not in value:return {'operation_state':'pending'}
    # A missing done is not counted as a verified terminal result.
    if done is not True:return {'operation_state':'unknown'}
    error=value.get('error');response=value.get('response')
    if isinstance(error,dict) and 'response' not in value and type(error.get('code')) is int and error['code'] in RPC_CODES:
        reason=None
        for detail in error.get('details',[]) if isinstance(error.get('details',[]),list) else []:
            if isinstance(detail,dict) and detail.get('@type')=='type.googleapis.com/google.rpc.ErrorInfo' and isinstance(detail.get('reason'),str) and detail['reason'] in REASONS:reason=detail['reason'];break
        status=RPC_CODES[error['code']]
        return {'operation_state':'terminal_error','operation_error_status':status,'operation_error_reason':reason}
    if isinstance(response,dict) and 'error' not in value and response.get('name')==target:return {'operation_state':'terminal_success'}
    return {'operation_state':'unknown'}

def inspect_named_runtime(job,*,client_factory=None):
    """One named runtime GET, at most four list pages and one correlated GET.
    No POST/DELETE, no operation replay, no raw payload or connectionInfo return.
    """
    import hosted_colab_connection as conn
    if not isinstance(job,str) or not re.fullmatch('[0-9a-f]{32}',job):raise ValueError('Invalid job identity')
    target='runtimes/audiostudio-job-'+job[:12]
    out={'auth':'unverified','runtime_http_status':None,'named_runtime_state':'unknown','operations_http_status':None,'operations_state':'not_checked','operation_pages_checked':0,'pagination_complete':False,'correlated_operation_count':0,'operation_get_http_status':None,'operation_state':'unknown','reconciliation':'unknown','provider_allocation_called':False,'hold_cleared':False}
    factory=client_factory or httpx.Client
    try:
        token=conn._access()
        if not isinstance(token,str) or not token:return out
        with factory(timeout=25,trust_env=False,follow_redirects=False,headers={'Authorization':'Bearer '+token,'x-goog-user-project':conn.PROJECT}) as client:
            out['auth']='authorized';status,value=_get(client,conn.API+target);out['runtime_http_status']=status
            if status==200 and value and value.get('name')==target:out['named_runtime_state']='assigned_exact'
            elif status==404 and value and isinstance(value.get('error'),dict) and value['error'].get('status')=='NOT_FOUND':out['named_runtime_state']='formal_not_found'
            elif status in (401,403):out['auth']='provider_denied';return out
            else:out['named_runtime_state']='unknown'
            matched={};seen_names=set();seen_tokens=set();page_token=None
            for _ in range(MAX_PAGES):
                params={'pageSize':PAGE_SIZE}
                if page_token:params['pageToken']=page_token
                status,value=_get(client,conn.API+'operations',params);out['operations_http_status']=status;out['operation_pages_checked']+=1
                if status in (401,403):out['auth']='provider_denied';out['operations_state']='denied';break
                if status==501 or isinstance(value,dict) and isinstance(value.get('error'),dict) and value['error'].get('status')=='UNIMPLEMENTED':out['operations_state']='unimplemented';break
                if status!=200:out['operations_state']='http_or_transport_error';break
                if not isinstance(value,dict) or not set(value)<={'operations','nextPageToken'} or not isinstance(value.get('operations',[]),list) or len(value.get('operations',[]))>PAGE_SIZE:out['operations_state']='malformed';break
                rows=value.get('operations',[])
                if any(not isinstance(r,dict) or not _op_name(r.get('name')) for r in rows):out['operations_state']='malformed';break
                names=[r['name'] for r in rows]
                if len(set(names))!=len(names) or set(names)&seen_names:out['operations_state']='pagination_ambiguous';break
                seen_names.update(names)
                for row in rows:
                    if _correlated(row,target):matched[row['name']]=True
                page_token=value.get('nextPageToken','')
                if not isinstance(page_token,str) or len(page_token)>1024 or any(ord(c)<32 for c in page_token) or page_token in seen_tokens:out['operations_state']='pagination_ambiguous';break
                if not page_token:out.update(operations_state='complete',pagination_complete=True);break
                seen_tokens.add(page_token)
            else:out['operations_state']='bounded_incomplete'
            out['correlated_operation_count']=len(matched)
            if out['pagination_complete'] and len(matched)==1:
                name=next(iter(matched));status,value=_get(client,conn.API+name);out['operation_get_http_status']=status
                if status==200 and value and value.get('name')==name:out.update(_operation_evidence(value,target))
            if out['named_runtime_state']=='assigned_exact':out['reconciliation']='named_runtime_currently_assigned'
            elif out['named_runtime_state']=='formal_not_found' and out['operation_state']=='terminal_error':out['reconciliation']='exact_named_operation_terminal_error_runtime_not_found'
            elif out['operation_state']=='pending':out['reconciliation']='exact_named_operation_pending'
            elif out['operation_state']=='terminal_success':out['reconciliation']='exact_named_operation_terminal_success_current_runtime_unverified'
            # No operation, unsupported/incomplete list, or multiple matches stays unknown.
    except (RuntimeError,httpx.HTTPError,ValueError,TypeError,OSError):pass
    return out

def exact_failed_job_reconciliation(reader,ch,job,*,inspect=None):
    """Only the exact held 299 job, no active/unknown shared mutation.
    Read current ledger before and after official GETs; never alter it.
    """
    if ch!=299 or not isinstance(job,str) or not re.fullmatch('[0-9a-f]{32}',job):raise ArchiveError('Exact held job unavailable')
    broker=reader.broker;q=broker.ledger
    def snapshot():
        with q.lock:d=q.read()[0]
        row=d.get('jobs',{}).get(str(ch),{});h=gpu_hold(d)
        center=reader.archive.center()
        # The exact UNKNOWN allocation is independent of subsequent reading
        # focus advances; only its existing in-window held job is queryable.
        if type(center) is not int or not 1<=center<=ch<=center+7:raise ArchiveError('Exact held job unavailable')
        if row.get('chapter')!=ch or row.get('job')!=job or row.get('state')!='failed' or row.get('phase')!='Allocating free T4 GPU' or row.get('failure_code')!='colab_allocate_unknown' or not h or h.get('code')!='colab_allocate_unknown' or h.get('provider_status')!='UNKNOWN' or type(row.get('updated')) not in (int,float) or abs(row['updated']-h['at'])>2 or not broker.eligible(row) or d.get('forward_plan_stage') or any(r.get('state')=='running' for r in d.get('jobs',{}).values()) or any(r.get('state')=='running' for r in d.get('art_jobs',{}).values()):raise ArchiveError('Exact held job unavailable')
        return row,h,center
    before=snapshot();evidence=(inspect or inspect_named_runtime)(job)
    if snapshot()!=before:return {'state':'metadata_changed','reconciliation':'unknown','hold_cleared':False,'worker_woken':False,'allocation_called':False}
    return {'state':'read_only_evidence','chapter':ch,'job':job,'gpu_hold':before[1],'evidence':evidence,'worker_woken':False,'allocation_called':False,'hold_cleared':False,'retry_authorized':False}
