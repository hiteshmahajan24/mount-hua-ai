"""Account-wide durable GPU usage-time hold. No automatic quota reset assumption."""
import time
from services.private_archive import ArchiveError
REASON='QUOTA_EXCEEDED_USAGE_TIME'
CODE='colab_allocate_quota_exceeded_usage_time'

def usage_hold(doc):
    result=doc.get('colab_usage_hold')
    if result is None:return None
    if not isinstance(result,dict) or result.get('reason')!=REASON or not isinstance(result.get('since'),(int,float)):raise ArchiveError('Invalid Colab usage hold')
    return result

def hold_in_doc(doc,when=None):
    if usage_hold(doc) is not None:return False
    doc['colab_usage_hold']={'reason':REASON,'since':time.time() if when is None else when};return True

def record_verified_usage_hold(ledger,reason):
    """Authorized operator may seed hold from an exact matched official operation error."""
    if reason!=REASON:raise ArchiveError('No verified usage-time quota reason')
    def op(doc):
        changed=hold_in_doc(doc);return changed,dict(usage_hold(doc))
    return ledger.mutate(op)

def reset_verified_usage_hold(ledger,*,owner_authorized,provider_reset_verified,free_eligible,idle):
    """Only explicit verified reset, not a timer or ordinary eligible-runtime spec."""
    if not all(v is True for v in (owner_authorized,provider_reset_verified,free_eligible,idle)):raise ArchiveError('Usage-time reset not verified; keep GPU hold')
    def op(doc):
        if any(r.get('state')=='running' for r in doc['jobs'].values()) or any(r.get('state')=='running' for r in doc.get('art_jobs',{}).values()):raise ArchiveError('GPU work active; keep hold')
        if usage_hold(doc) is None:return False,False
        del doc['colab_usage_hold'];doc.pop('colab_unavailable_observation',None);return True,True
    return ledger.mutate(op)

LOCAL_WINDOW_SECONDS=600
def local_fallback_allowed(doc,now=None):
    if usage_hold(doc):return True
    row=doc.get('colab_unavailable_observation')
    if not isinstance(row,dict) or row.get('reason')!='free_gpu_unavailable' or type(row.get('observed')) not in (int,float):return False
    now=time.time() if now is None else now
    return 0<=now-row['observed']<=LOCAL_WINDOW_SECONDS

def observe_free_gpu(ledger,available):
    """Cloud's official eligibility observation; no reset of a usage hold."""
    def op(doc):
        if available is True:
            if 'colab_unavailable_observation' not in doc:return False,None
            del doc['colab_unavailable_observation'];return True,None
        if local_fallback_allowed(doc):return False,None
        doc['colab_unavailable_observation']={'reason':'free_gpu_unavailable','observed':time.time()};return True,None
    return ledger.mutate(op)
