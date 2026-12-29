"""Small official Colab MCP client; never prints token or runtime URL."""
import uuid, httpx, json
import hosted_colab_connection as conn
ENDPOINT="https://colaboratory.googleapis.com/mcp"
def normalize_runtime_list(value):
    """Official ListRuntimes response has only repeated runtimes; ProtoJSON omits empty arrays.
    Call only after successful authenticated HTTP/RPC/tool and structured response validation.
    """
    if value=={}:return {"runtimes":[]}
    if isinstance(value,dict) and set(value)=={"runtimes"} and isinstance(value["runtimes"],list) and all(isinstance(item,dict) for item in value["runtimes"]):return value
    raise RuntimeError("Unverified Colab runtime list")

def call(name, args, timeout=90, *, normalize_list=True):
    with httpx.Client(timeout=timeout,trust_env=False,follow_redirects=False) as h:
        r=h.post(ENDPOINT,headers={"Authorization":"Bearer "+conn._access(),"x-goog-user-project":conn.PROJECT,"Accept":"application/json, text/event-stream"},json={"method":"tools/call","params":{"name":name,"arguments":args},"jsonrpc":"2.0","id":1})
    if r.status_code!=200: raise RuntimeError("Colab MCP HTTP "+str(r.status_code))
    if "text/event-stream" in r.headers.get("content-type",""):
        d=None
        for line in r.text.splitlines():
            if line.startswith("data:"):
                item=json.loads(line[5:].strip())
                if isinstance(item,dict) and type(item.get("id")) is int and item["id"]==1: d=item
        if d is None: raise RuntimeError("No final Colab MCP response")
    else:
        d=r.json()
    if name=="list_runtimes":
        if not isinstance(d,dict) or type(d.get("id")) is not int or d["id"]!=1 or "error" in d or not isinstance(d.get("result"),dict):raise RuntimeError("Unverified Colab runtime list envelope")
        if "isError" in d["result"] and d["result"]["isError"] is not False:raise RuntimeError("Unverified Colab runtime list result")
    if d.get("error"): raise RuntimeError("Colab MCP RPC error "+str(d["error"].get("code","unknown")))
    result=d.get("result",{})
    if result.get("isError"):
        # Preserve only formal provider status labels, not arbitrary response content.
        raw=json.dumps(result)
        safe=next((x for x in ("FAILED_PRECONDITION","RESOURCE_EXHAUSTED","PERMISSION_DENIED","UNAVAILABLE","DEADLINE_EXCEEDED","NOT_FOUND") if x in raw),"UNKNOWN")
        raise RuntimeError("Colab tool reported "+safe+" ("+name+")")
    if isinstance(result.get("structuredContent"),dict):
        structured=result["structuredContent"]
        return normalize_runtime_list(structured) if name=="list_runtimes" and normalize_list else structured
    raise RuntimeError("Unexpected Colab response")
def allocation_error(error, http_status=None):
    """Return only formal structured status and ErrorInfo reason (not tokens or messages)."""
    import re
    from hosted_gpu_hold import STATUSES,REASONS
    codes={3:"INVALID_ARGUMENT",5:"NOT_FOUND",6:"ALREADY_EXISTS",7:"PERMISSION_DENIED",8:"RESOURCE_EXHAUSTED",9:"FAILED_PRECONDITION",13:"INTERNAL",14:"UNAVAILABLE",16:"UNAUTHENTICATED"}
    status=error.get("status") or codes.get(error.get("code"),"HTTP_"+str(http_status) if http_status else "UNKNOWN")
    if not isinstance(status,str) or (status not in STATUSES and not re.fullmatch(r"HTTP_[45][0-9]{2}",status)):status="UNKNOWN"
    reason=""
    for detail in error.get("details",[]):
        if isinstance(detail,dict) and detail.get("@type")=="type.googleapis.com/google.rpc.ErrorInfo":
            value=detail.get("reason","")
            if isinstance(value,str) and value in REASONS:reason=" "+value;break
    return "Colab allocation "+status+reason

def create_runtime_rest(uid,timeout=180):
    """Use one idempotent official REST allocation, poll its operation, never submit duplicates."""
    import re,time
    if not re.fullmatch(r"audiostudio-[a-z]+-[0-9a-f]{12}",uid):raise RuntimeError("Unexpected runtime identity")
    name="runtimes/"+uid
    reqid=str(uuid.uuid4())
    with httpx.Client(timeout=25,trust_env=False,follow_redirects=False,headers={"Authorization":"Bearer "+conn._access(),"x-goog-user-project":conn.PROJECT}) as h:
        try:
            r=h.post(conn.API+"runtimes",params={"runtimeId":uid,"requestId":reqid},json={"runtimeSpec":{"variant":"VARIANT_GPU","accelerator":"T4","shape":"SHAPE_STANDARD"}})
        except (httpx.TimeoutException,httpx.RemoteProtocolError):
            # Reconcile the single named request; do not issue another allocation.
            r=h.get(conn.API+name)
            if r.status_code==200 and r.json().get("name")==name:return r.json()
            raise RuntimeError("Colab allocation REQUEST_UNCERTAIN")
        try:doc=r.json()
        except ValueError:raise RuntimeError("Colab allocation HTTP_"+str(r.status_code))
        if r.status_code not in (200,201,202):raise RuntimeError(allocation_error(doc.get("error",{}),r.status_code))
        deadline=time.monotonic()+timeout
        while not doc.get("done",False):
            op=doc.get("name","")
            if not re.fullmatch(r"operations/[A-Za-z0-9_./-]{1,300}",op) or ".." in op:raise RuntimeError("Colab allocation INVALID_OPERATION")
            if time.monotonic()>=deadline:raise RuntimeError("Colab allocation OPERATION_PENDING")
            time.sleep(4)
            r=h.get(conn.API+op)
            try:doc=r.json()
            except ValueError:raise RuntimeError("Colab allocation HTTP_"+str(r.status_code))
            if r.status_code!=200:raise RuntimeError(allocation_error(doc.get("error",{}),r.status_code))
        if doc.get("error"):raise RuntimeError(allocation_error(doc["error"]))
        result=doc.get("response",{})
        if result.get("name")!=name:
            r=h.get(conn.API+name)
            if r.status_code==200 and r.json().get("name")==name:return r.json()
            raise RuntimeError("Unexpected runtime identity")
        return result
def diagnostic_status():
    """Read-only explicit owner check. No allocation, hold mutation, or raw responses."""
    import re
    result=conn.diagnostic_subscription()
    result.update(list_runtimes_http=None,list_runtimes_state="not_checked",runtime_count=None,idle_verified=False,free_t4_ready_for_existing_gate=False)
    if result["auth"] not in ("authorized","provider_denied"):return result
    try:
        data=call("list_runtimes",{},timeout=25,normalize_list=False);result["list_runtimes_http"]=200
        if not isinstance(data,dict):result["list_runtimes_state"]="malformed"
        elif data=={}:
            result["list_runtimes_state"]="verified_empty_omission";result["runtime_count"]=0;result["idle_verified"]=True
        else:
            try:
                normalized=normalize_runtime_list(data);result["list_runtimes_state"]="explicit_list";result["runtime_count"]=len(normalized["runtimes"]);result["idle_verified"]=normalized["runtimes"]==[]
            except RuntimeError:result["list_runtimes_state"]="malformed"
    except Exception as exc:
        result["list_runtimes_state"]="unavailable"
        # Strict match known messages only. Never emit exception or response text.
        msg=str(exc);match=re.fullmatch(r"Colab MCP HTTP ([1-5][0-9]{2})",msg)
        if match:
            result["list_runtimes_http"]=int(match[1]);result["list_runtimes_state"]="http_error"
            if int(match[1]) in (401,403):result["auth"]="provider_denied"
        elif msg=="Colab authorization unavailable":result["auth"]="unavailable";result["list_runtimes_state"]="auth_unavailable"
        elif re.fullmatch(r"Colab tool reported (FAILED_PRECONDITION|RESOURCE_EXHAUSTED|PERMISSION_DENIED|UNAVAILABLE|DEADLINE_EXCEEDED|NOT_FOUND|UNKNOWN) \(list_runtimes\)",msg):result["list_runtimes_state"]="tool_error";result["list_runtimes_http"]=200
        elif re.fullmatch(r"Colab MCP RPC error -?[0-9]{1,8}",msg):result["list_runtimes_state"]="rpc_error";result["list_runtimes_http"]=200
    result["free_t4_ready_for_existing_gate"]=result["subscription_http"]==200 and result["runtime_specs_http"]==200 and result["subscription_tier"]=="free" and result["free_t4_spec_eligible"] is True and result["idle_verified"] is True
    return result

def eligible_t4():
    info=conn.check()
    return info.get("ok") and info.get("tier")=="SUBSCRIPTION_TIER_FREE" and any(s.get("eligible") and s.get("key",{}).get("variant")=="VARIANT_GPU" and s["key"].get("accelerator")=="T4" and s["key"].get("shape")=="SHAPE_STANDARD" for s in info.get("specs",[]))
def smoke():
    if not eligible_t4(): raise RuntimeError("Free T4 not confirmed")
    if call("list_runtimes",{}).get("runtimes"): raise RuntimeError("Existing runtime detected; not touching it")
    uid="audiostudio-smoke-"+uuid.uuid4().hex[:12]
    runtime="runtimes/"+uid
    created=False;session=None
    try:
        print("Requesting one eligible free T4",flush=True)
        result=call("create_runtime",{"runtimeId":uid,"requestId":str(uuid.uuid4()),"runtime":{"runtimeSpec":{"variant":"VARIANT_GPU","accelerator":"T4","shape":"SHAPE_STANDARD"}}},timeout=180)
        if result.get("name")!=runtime: raise RuntimeError("Unexpected runtime identity")
        created=True;print("Runtime allocated",flush=True)
        session=call("create_session",{"parent":runtime,"sessionId":"audio-smoke"}).get("name")
        if session!=runtime+"/sessions/audio-smoke":raise RuntimeError("Unexpected session")
        r=call("execute_code",{"session":session,"executionId":str(uuid.uuid4()),"code":"import subprocess\nassert 2+2==4\nprint(subprocess.check_output(['nvidia-smi','--query-gpu=name','--format=csv,noheader'],text=True).strip())\nprint('AUDIOSTUDIO_SMOKE_OK')"},timeout=120)
        if r.get("executionError") or "AUDIOSTUDIO_SMOKE_OK" not in json.dumps(r):raise RuntimeError("GPU smoke did not pass")
        print("GPU smoke passed",flush=True)
    finally:
        if session:
            try:call("delete_session",{"name":session});print("Smoke session closed",flush=True)
            except Exception:print("Smoke session cleanup not confirmed",flush=True)
        if created:
            try:call("delete_runtime",{"name":runtime,"allowMissing":True});print("Smoke runtime released",flush=True)
            except Exception:print("Smoke runtime cleanup not confirmed",flush=True)
        else:print("Runtime creation not confirmed; check the allocated smoke name in Colab if needed",flush=True)
if __name__=="__main__":
    try:smoke()
    except Exception as e:print("Smoke failed:",type(e).__name__,str(e));raise SystemExit(1)


def initial_uploads(driver_bytes,manifest,entries):
    # Long Qwen jobs upload verified submanifests below; never send a duplicate full text manifest.
    uploads=[("audiostudio_driver.py",driver_bytes)]
    if sum(a['engine'].startswith('Qwen/') for a in entries)<=4:
        uploads.append(("audiostudio_request.json",json.dumps(manifest,ensure_ascii=False).encode()))
    return uploads

def merge_audio_parts(job,manifest,verified):
    import pathlib,zipfile,hashlib
    from bundle_verify import verify_bundle
    entries=manifest["artifacts"]
    out=pathlib.Path(job)/("auto-colab-merged-"+uuid.uuid4().hex+".zip")
    allmeta=[]
    with zipfile.ZipFile(out,"x",compression=zipfile.ZIP_STORED) as dest:
        for path,subdoc in verified:
            bm,items,_=verify_bundle(path,subdoc)
            with zipfile.ZipFile(path) as src:
                for item in items:
                    dest.writestr(item["file"],src.read(item["file"]));allmeta.append(item)
        expected={a["slot"] for a in entries}
        if len(allmeta)!=len(expected) or {a["slot"] for a in allmeta}!=expected:raise RuntimeError("Batch merge incomplete")
        dest.writestr("manifest.json",json.dumps({"schema":"audiostudio-colab-artifacts-v1","job":manifest["job"],"noncommercial":True,"request_sha256":hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest(),"artifacts":allmeta,"note":"Verified independent GPU batches"},ensure_ascii=False))
    verify_bundle(out,manifest)
    return out

def render_manifest(job, manifest, progress=lambda phase: None, *, checkpoints=None):
    """Only upload validated artifact manifest and reviewed driver; import through local API."""
    import base64, pathlib, re
    from urllib.parse import urlparse
    from colab_batch_driver import validate
    entries=validate(manifest,confirm_noncommercial=True)
    # For hosted speech, hydrate exact durable batches before any GPU request.
    # Keep original 4-cue grouping and seed order; local/non-speech paths unchanged.
    parts=[];restored={};partial=None
    if checkpoints is not None:
        import hashlib,zipfile
        from bundle_verify import verify_bundle
        if not all(x["engine"].startswith("Qwen/") for x in entries):raise RuntimeError("Hosted audio checkpoint requires Qwen speech")
        parts=[{**manifest,"artifacts":entries[i:i+4]} for i in range(0,len(entries),4)]
        checkpoints.guard()
        checkpoints.init(manifest,parts)
        partial=pathlib.Path(job)/"partial-colab";partial.mkdir(exist_ok=True)
        for index,subdoc in enumerate(parts):
            digest=hashlib.sha256(json.dumps(subdoc,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
            out=partial/(f"part-{index:03d}-{digest[:16]}.zip")
            if checkpoints.restore(index,subdoc,out):
                restored[index]=out
        progress(f"Restored {sum(len(parts[i]['artifacts']) for i in restored)} verified Drive speech cues")
        if len(restored)==len(parts):
            return merge_audio_parts(job,manifest,[(restored[i],p) for i,p in enumerate(parts)])
    if checkpoints is not None:checkpoints.guard()
    progress("Checking free T4 eligibility")
    if not eligible_t4(): raise RuntimeError("Free T4 is not eligible")
    if call("list_runtimes",{}).get("runtimes"): raise RuntimeError("Colab already has a runtime; finish it first")
    uid="audiostudio-job-"+manifest["job"][:12]
    runtime="runtimes/"+uid; session=None; created=False
    driver=pathlib.Path(__file__).with_name("colab_batch_driver.py")
    def proxy():
        # REST API returns the complete connectionInfo under the documented runtime resource.
        with httpx.Client(timeout=25,trust_env=False,follow_redirects=False,headers={"Authorization":"Bearer "+conn._access(),"x-goog-user-project":conn.PROJECT}) as g:
            r=g.get(conn.API+runtime)
        if r.status_code!=200:raise RuntimeError("Colab runtime connection lookup failed HTTP "+str(r.status_code))
        info=r.json().get("connectionInfo",{})
        url=info.get("url",""); parsed=urlparse(url);host=parsed.hostname or ""
        if parsed.scheme!="https" or not host or parsed.username or parsed.password or not info.get("token"):raise RuntimeError("Unexpected runtime endpoint")
        if not any(host==d or host.endswith("."+d) for d in ("googleusercontent.com","google.com","googleapis.com","google","r.colab.dev")):raise RuntimeError("Colab runtime host not recognized")
        return url.rstrip("/"),{"X-Colab-Runtime-Proxy-Token":info["token"]}
    def execute(code, timeout=120):
        args={"session":session,"executionId":str(uuid.uuid4()),"code":code}
        try:return call("execute_code",args,timeout)
        except (httpx.TimeoutException,httpx.RemoteProtocolError):
            return call("execute_code",args,timeout)
    try:
        if checkpoints is not None:checkpoints.guard()
        progress("Allocating free T4 GPU")
        r=create_runtime_rest(uid)
        if r.get("name")!=runtime:raise RuntimeError("Unexpected runtime identity")
        created=True
        progress("GPU allocated; starting session")
        session=call("create_session",{"parent":runtime,"sessionId":"audio-render"}).get("name")
        if session!=runtime+"/sessions/audio-render":raise RuntimeError("Unexpected session")
        progress("Checking secure Colab file transfer")
        url,headers=proxy()
        with httpx.Client(timeout=60,trust_env=False,follow_redirects=False,headers=headers) as h:
            # Prove the exact authenticated proxy route with a harmless tiny file before uploading story data.
            probe="audiostudio-transfer-check-"+uuid.uuid4().hex[:8]+".txt"
            test=h.put(url+"/api/contents/content/"+probe,json={"type":"file","format":"text","content":"audiostudio-test"})
            if test.status_code not in (200,201):raise RuntimeError("Colab file upload failed HTTP "+str(test.status_code))
            test=h.get(url+"/files/content/"+probe)
            if test.status_code!=200 or test.content!=b"audiostudio-test":raise RuntimeError("Colab file roundtrip failed")
            progress("File transfer verified; uploading render request")
            for name,data in initial_uploads(driver.read_bytes(),manifest,entries):
                r=h.put(url+"/api/contents/content/"+name,json={"type":"file","format":"base64","content":base64.b64encode(data).decode("ascii")})
                if r.status_code not in (200,201):raise RuntimeError("Colab file upload failed HTTP "+str(r.status_code))
        progress("Generating audio on free Colab GPU; this may take several minutes")
        # Qwen long-form work is checkpointed in bounded batches; the model
        # cache and virtualenv are reused on the same temporary runtime.
        qw=[x for x in entries if x["engine"].startswith("Qwen/")]
        rest=[x for x in entries if not x["engine"].startswith("Qwen/")]
        if len(qw)>4 or checkpoints is not None:
            from bundle_verify import verify_bundle
            import hashlib,zipfile
            parts=[qw[i:i+4] for i in range(0,len(qw),4)]
            if rest:parts.append(rest)
            partial=pathlib.Path(job)/"partial-colab";partial.mkdir(exist_ok=True)
            verified=[]
            for index,part in enumerate(parts):
                if checkpoints is not None:checkpoints.guard()
                subdoc={**manifest,"artifacts":part}
                digest=hashlib.sha256(json.dumps(subdoc,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
                out=partial/(f"part-{index:03d}-{digest[:16]}.zip")
                if checkpoints is not None and index in restored:
                    verified.append((restored[index],subdoc));progress(f"Verified and saved GPU batch {index+1}/{len(parts)}");continue
                if out.is_file():
                    try:
                        verify_bundle(out,subdoc)
                        if checkpoints is not None:checkpoints.save(index,subdoc,out)
                        verified.append((out,subdoc));continue
                    except (ValueError,AssertionError,OSError,zipfile.BadZipFile):
                        out=partial/(f"part-{index:03d}-{digest[:16]}-retry-{uuid.uuid4().hex[:8]}.zip")
                progress(f"Rendering verified GPU batch {index+1}/{len(parts)} ({len(part)} assets)")
                url,headers=proxy()
                fname=f"audiostudio_part_{index:03d}.json";zname=f"audiostudio_part_{index:03d}.zip"
                with httpx.Client(timeout=60,trust_env=False,follow_redirects=False,headers=headers) as h:
                    rr=h.put(url+"/api/contents/content/"+fname,json={"type":"file","format":"base64","content":base64.b64encode(json.dumps(subdoc,ensure_ascii=False).encode()).decode("ascii")})
                    if rr.status_code not in (200,201):raise RuntimeError("Colab file upload failed HTTP "+str(rr.status_code))
                code=("import sys,json,shutil\nfrom pathlib import Path\nsys.path.insert(0,'/content')\nfrom audiostudio_driver import render_batch\n"
                      f"part=json.loads(Path('/content/{fname}').read_text())\n"
                      f"bundle=render_batch(part,confirm_noncommercial=True,shared_base='/content/audiostudio_shared')\nshutil.copyfile(bundle,'/content/{zname}')\nprint('AUDIOSTUDIO_BATCH_READY')")
                r=execute(code,605)
                if r.get("executionError") or "AUDIOSTUDIO_BATCH_READY" not in json.dumps(r):
                    raise RuntimeError(f"AudioStudio GPU batch {index+1} failed")
                url,headers=proxy()
                with httpx.Client(timeout=90,trust_env=False,follow_redirects=False,headers=headers) as h:
                    with h.stream("GET",url+"/files/content/"+zname) as rr:
                        if rr.status_code!=200:raise RuntimeError("Colab download failed")
                        with out.open("xb") as f:
                            total=0
                            for chunk in rr.iter_bytes():
                                total+=len(chunk)
                                if total>256*1024*1024:raise RuntimeError("Bundle exceeds local safety limit")
                                f.write(chunk)
                verify_bundle(out,subdoc)
                if checkpoints is not None:checkpoints.save(index,subdoc,out)
                verified.append((out,subdoc))
                progress(f"Verified and saved GPU batch {index+1}/{len(parts)}")
            progress("Merging verified GPU batches")
            return merge_audio_parts(job,manifest,verified)
        # Small jobs retain original single-pass workflow.
        r=execute("import sys, json, shutil\nfrom pathlib import Path\nsys.path.insert(0,'/content')\nfrom audiostudio_driver import render_batch\ndoc=json.loads(Path('/content/audiostudio_request.json').read_text())\nbundle=render_batch(doc,confirm_noncommercial=True)\nshutil.copyfile(bundle, '/content/audiostudio_result.zip')\nprint('AUDIOSTUDIO_BUNDLE_READY')",605)
        if r.get("executionError") or "AUDIOSTUDIO_BUNDLE_READY" not in json.dumps(r):
            if any(a.get("engine","").startswith("Qwen/") for a in manifest.get("artifacts",[])):
                raw=json.dumps(r)
                stages=("MODEL_RESOLUTION","VENV","TORCH","DEPENDENCIES","RENDER_PROCESS","MODEL_LOAD","INFERENCE")
                seen=[stage for stage in stages if "QWEN_STAGE_"+stage in raw]
                raise RuntimeError("Qwen remote stage "+(seen[-1] if seen else "UNKNOWN")+" failed")
            raise RuntimeError("Remote rendering did not finish; Fish may need authorized model access")
        progress("Remote audio generated; downloading result ZIP")
        url,headers=proxy()
        out=pathlib.Path(job)/("auto-colab-"+uuid.uuid4().hex+".zip")
        with httpx.Client(timeout=90,trust_env=False,follow_redirects=False,headers=headers) as h:
            with h.stream("GET",url+"/files/content/audiostudio_result.zip") as r:
                if r.status_code!=200:raise RuntimeError("Colab download failed")
                with out.open("xb") as f:
                    total=0
                    for part in r.iter_bytes():
                        total+=len(part)
                        if total>256*1024*1024:raise RuntimeError("Bundle exceeds local safety limit")
                        f.write(part)
        return out
    finally:
        if session:
            try:call("delete_session",{"name":session})
            except Exception:pass
        if created:
            progress("Releasing temporary Colab GPU")
            try:
                call("delete_runtime",{"name":runtime,"allowMissing":True})
                remaining=call("list_runtimes",{}).get("runtimes")
                if not isinstance(remaining,list) or any(r.get("name")==runtime for r in remaining):raise RuntimeError("Runtime release unverified")
            except Exception as exc:
                raise RuntimeError("Colab runtime release not confirmed") from None
