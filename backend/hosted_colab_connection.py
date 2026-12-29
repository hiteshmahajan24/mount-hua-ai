"""Only the explicitly approved Colab scope; no other provider or Drive credentials."""
import base64,json,os,threading,time
import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
SCOPE="https://www.googleapis.com/auth/colaboratory"
TOKEN_URL="https://oauth2.googleapis.com/token"
API="https://colaboratory.googleapis.com/v1beta/"
PROJECT="audiostudio-colab"
_lock=threading.Lock();_token=None;_until=0;_credentials=None
def configure(key):
    global _credentials
    value=os.environ.get("MOUNT_HUA_COLAB_CREDENTIAL_ENC")
    if value:
        try:
            blob=base64.b64decode(value,validate=True)
            _credentials=json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],b"mount-hua-colab-credential-v1"))
            if set(_credentials)!={"client_id","client_secret","refresh_token","scope"} or _credentials["scope"]!=SCOPE:raise ValueError()
        except Exception:raise RuntimeError("Colab encrypted credential unavailable") from None
def configured():return _credentials is not None or bool(os.environ.get("MOUNT_HUA_COLAB_CREDENTIAL_B64"))
def _access():
    global _token,_until
    with _lock:
        if _token and _until>time.time()+60:return _token
        try:
            data=_credentials or json.loads(base64.b64decode(os.environ["MOUNT_HUA_COLAB_CREDENTIAL_B64"],validate=True))
            if set(data)!={"client_id","client_secret","refresh_token","scope"} or data["scope"]!=SCOPE:raise ValueError()
            with httpx.Client(timeout=30,trust_env=False,follow_redirects=False) as h:r=h.post(TOKEN_URL,data={"client_id":data["client_id"],"client_secret":data["client_secret"],"refresh_token":data["refresh_token"],"grant_type":"refresh_token"})
            if r.status_code!=200:raise ValueError()
            doc=r.json();scope=doc.get("scope")
            if scope and set(scope.split())!={SCOPE}:raise ValueError()
            _token=doc["access_token"];_until=time.time()+int(doc.get("expires_in",3600));return _token
        except Exception:raise RuntimeError("Colab authorization unavailable") from None
def check():
    try:
        with httpx.Client(timeout=25,trust_env=False,follow_redirects=False,headers={"Authorization":"Bearer "+_access(),"x-goog-user-project":PROJECT}) as h:
            subscription=h.get(API+"subscription");specs=h.get(API+"runtimespecs")
        if subscription.status_code!=200 or specs.status_code!=200:return {"ok":False}
        return {"ok":True,"tier":subscription.json().get("tier"),"specs":[{k:v for k,v in item.items() if k in {"key","eligible"}} for item in specs.json().get("runtimeSpecs",[])]}
    except Exception:return {"ok":False}


def diagnostic_subscription():
    """Explicit read-only subscription/spec checks; return only fixed safe categories."""
    result={"auth":"unconfigured" if not configured() else "unavailable","subscription_http":None,"runtime_specs_http":None,"subscription_tier":"unknown","runtime_specs_state":"not_checked","free_t4_spec_eligible":None}
    if not configured():return result
    try:token=_access()
    except Exception:return result
    result["auth"]="authorized"
    try:
        with httpx.Client(timeout=25,trust_env=False,follow_redirects=False,headers={"Authorization":"Bearer "+token,"x-goog-user-project":PROJECT}) as h:
            for endpoint,field in (("subscription","subscription_http"),("runtimespecs","runtime_specs_http")):
                try:r=h.get(API+endpoint)
                except Exception:continue
                status=r.status_code
                if type(status) is int and 100<=status<=599:result[field]=status
                if status in (401,403):result["auth"]="provider_denied"
                if status!=200:continue
                try:doc=r.json()
                except Exception:
                    if endpoint=="runtimespecs":result["runtime_specs_state"]="malformed"
                    continue
                if not isinstance(doc,dict):
                    if endpoint=="runtimespecs":result["runtime_specs_state"]="malformed"
                    continue
                if endpoint=="subscription":
                    tier=doc.get("tier");result["subscription_tier"]="free" if tier=="SUBSCRIPTION_TIER_FREE" else "not_free" if isinstance(tier,str) and tier.startswith("SUBSCRIPTION_TIER_") else "unknown"
                else:
                    if "runtimeSpecs" not in doc:result["runtime_specs_state"]="missing_field";continue
                    specs=doc["runtimeSpecs"]
                    if not isinstance(specs,list) or any(not isinstance(v,dict) or not isinstance(v.get("key"),dict) for v in specs):result["runtime_specs_state"]="malformed";continue
                    result["runtime_specs_state"]="explicit_list"
                    matches=[v for v in specs if v["key"].get("variant")=="VARIANT_GPU" and v["key"].get("accelerator")=="T4" and v["key"].get("shape")=="SHAPE_STANDARD"]
                    result["free_t4_spec_eligible"]=True if any(v.get("eligible") is True for v in matches) else False if not matches or all(v.get("eligible") is False for v in matches) else None
    except Exception:pass
    return result
