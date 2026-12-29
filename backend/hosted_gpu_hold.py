"""Account-wide durable GPU refusal gate; no elapsed-time or eligibility-only retry."""
import re,time
from services.private_archive import ArchiveError
STATUSES=frozenset({'UNKNOWN','REQUEST_UNCERTAIN','OPERATION_PENDING','INVALID_OPERATION','RESOURCE_EXHAUSTED','FAILED_PRECONDITION','PERMISSION_DENIED','UNAVAILABLE','DEADLINE_EXCEEDED','INTERNAL','UNAUTHENTICATED','INVALID_ARGUMENT','NOT_FOUND','ALREADY_EXISTS'})
REASONS=frozenset({'QUOTA_EXCEEDED_USAGE_TIME','QUOTA_EXCEEDED','RESOURCE_EXHAUSTED','INSUFFICIENT_CAPACITY'})
HOLD_CODES=frozenset({'runtime_cleanup_unconfirmed','free_gpu_unavailable','another_runtime_active','colab_runtime_identity','colab_tool_resource_exhausted','colab_tool_failed_precondition','colab_tool_permission_denied','colab_tool_unauthenticated','colab_tool_unknown','colab_tool_deadline_exceeded','colab_tool_unavailable','colab_allocation_uncertain'})
def allocation_retry_hold(code):
    return isinstance(code,str) and (code in HOLD_CODES or (code.startswith('colab_allocate_') and (code[15:].upper() in STATUSES or re.fullmatch(r'http_[45][0-9]{2}',code[15:]))))
def allocation_details(exc):
    # Only fixed formal labels; all other exception text discarded.
    if not isinstance(exc,RuntimeError):return {}
    match=re.fullmatch(r'Colab allocation ([A-Z0-9_]{1,64})(?: ([A-Z0-9_]{1,80}))?',str(exc))
    if not match:return {}
    status,reason=match.groups()
    status=status if status in STATUSES or re.fullmatch(r'HTTP_[45][0-9]{2}',status) else 'UNKNOWN'
    return {'provider_status':status,**({'provider_reason':reason} if isinstance(reason,str) and reason in REASONS else {})}
def safe_hold(code,stamp,details=None):
    if not allocation_retry_hold(code):code='colab_allocation_uncertain'
    details=details or {};status=details.get('provider_status');reason=details.get('provider_reason')
    if not status and code.startswith('colab_allocate_'):status=code[15:].upper()
    return {'code':code,'at':float(stamp),**({'provider_status':status} if isinstance(status,str) and (status in STATUSES or re.fullmatch(r'HTTP_[45][0-9]{2}',status)) else {}),**({'provider_reason':reason} if isinstance(reason,str) and reason in REASONS else {})}
def gpu_hold(doc):
    """Migrate legacy failure rows in place logically; no writes on status read."""
    saved=doc.get('gpu_hold');resume=float(doc.get('gpu_resumed_at',0))
    candidates=[]
    if isinstance(saved,dict) and allocation_retry_hold(saved.get('code')):candidates.append(safe_hold(saved['code'],saved['at'],saved))
    for row in doc['jobs'].values():
        if row.get('state') in ('failed','queued') and allocation_retry_hold(row.get('failure_code')):
            stamp=float(row.get('updated',0))
            if stamp>resume or resume==0:candidates.append(safe_hold(row['failure_code'],stamp,row))
    return max(candidates,key=lambda h:h['at']) if candidates else None

def record_hold(ledger,code,details=None):
    def op(doc):
        prior=doc.get('gpu_hold') or {}
        clean=details or (prior if code=='runtime_cleanup_unconfirmed' else {})
        doc['gpu_hold']=safe_hold(code,time.time(),clean);return True,None
    return ledger.mutate(op)
