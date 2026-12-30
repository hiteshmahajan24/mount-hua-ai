"""Separate, model-free, owner-only reader for an ephemeral Render Free instance."""
import base64,hashlib,hmac,json,math,os,re,secrets,time,threading,tempfile
from collections import deque,OrderedDict
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs,urlparse
from dataclasses import dataclass
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import HTMLResponse,JSONResponse,PlainTextResponse,RedirectResponse,FileResponse,Response,StreamingResponse
from starlette.concurrency import run_in_threadpool
from services.private_archive import chapter_window,status_window, PrivateArchive,ArchiveError,ArchiveRangeUnsupported,atomic,load,MEDIA,SOURCE,_version,validate,validate_stream_index
from hosted_catalog import DurableCatalog,MetadataDrive

COOKIE='__Host-mh_session'; LOGIN_COOKIE='__Host-mh_login'; SESSION_SECONDS=8*3600

def b64(data):return base64.urlsafe_b64encode(data).decode().rstrip('=')
def unb64(value):return base64.b64decode(value+'='*(-len(value)%4),altchars=b'-_',validate=True)

def hash_password(password,salt=None):
    if not isinstance(password,str) or not 12<=len(password)<=256:raise ValueError('Use a password of 12 or more characters')
    salt=secrets.token_bytes(16) if salt is None else salt
    key=hashlib.scrypt(password.encode(),salt=salt,n=2**15,r=8,p=1,dklen=32,maxmem=64*1024*1024)
    return 'scrypt-v1$'+b64(salt)+'$'+b64(key)

@dataclass(frozen=True)
class Config:
    origin:str
    password_hash:str
    session_key:bytes
    def __post_init__(self):
        p=urlparse(self.origin)
        if p.scheme!='https' or not p.hostname or p.path or p.params or p.query or p.fragment or p.username or p.password or not isinstance(self.session_key,bytes) or len(self.session_key)<32:raise ValueError('Invalid hosted auth configuration')
        parts=self.password_hash.split('$')
        if len(parts)!=3 or parts[0]!='scrypt-v1' or len(unb64(parts[1]))<16 or len(unb64(parts[2]))!=32:raise ValueError('Invalid password hash')
    def verify(self,password):
        valid=isinstance(password,str) and 12<=len(password)<=256
        _,salt,expected=self.password_hash.split('$')
        actual=hash_password(password if valid else 'invalid password',unb64(salt)).split('$')[2]
        return bool(valid and hmac.compare_digest(actual,expected))
    def issue(self,purpose,seconds):
        payload={'purpose':purpose,'aud':self.origin,'exp':int(time.time())+seconds,'csrf':secrets.token_urlsafe(24)}
        body=b64(json.dumps(payload,separators=(',',':')).encode());sig=b64(hmac.new(self.session_key,body.encode(),hashlib.sha256).digest())
        return body+'.'+sig,payload
    def parse(self,token,purpose):
        if not isinstance(token,str) or len(token)>2048:return None
        try:
            body,sig=token.split('.')
            if not hmac.compare_digest(b64(hmac.new(self.session_key,body.encode(),hashlib.sha256).digest()),sig):return None
            p=json.loads(unb64(body))
            if p.get('purpose')!=purpose or p.get('aud')!=self.origin or type(p.get('exp')) is not int or p['exp']<=time.time() or not isinstance(p.get('csrf'),str):return None
            return p
        except (ValueError,TypeError,UnicodeError,AttributeError):return None

class Reader:
    def __init__(self,archive,store,broker=None):
        self.archive=archive;self.store=store;self.broker=broker;self.lock=threading.RLock();self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='reader-prefetch');self.task=None;self.cached=None;self.checked=0;self.window_results={};self.window_checked=0;self.art_cache=None
    def catalog(self):
        with self.lock:
            if self.cached is None or time.monotonic()-self.checked>12:self.cached=self.store.catalog();self.checked=time.monotonic()
            return self.cached
    def entry(self,ch,v=None):
        row=self.catalog()['chapters'].get(str(ch))
        if row is None or v is not None and row['version']!=v:raise HTTPException(404,'Chapter rendition not available')
        return row
    def prepare(self,ch,row):
        # Only records from authenticated encrypted catalog become ephemeral local cache pointers.
        version=row['version'];archive=self.archive
        old=archive._read_record(ch,version)
        if old is not None and old!=row['archive']:raise ArchiveError('Archive catalog changed for immutable rendition')
        if old is None:atomic(archive._record(ch,version),row['archive'])
        pointer=archive.root/str(ch)/'current.json';desired={'version':version,'duration':row['duration'],'private':True}
        try:prior=load(pointer) if pointer.is_file() else None
        except ArchiveError:prior=None
        if prior!=desired:atomic(pointer,desired)
    def select(self,ch):
        snapshot=self.catalog()
        with self.lock:
            before=self.archive.window();new_record=False
            if self.archive.center()!=ch:
                self.archive.set_window(ch)
                if self.art_cache is not None and hasattr(self.art_cache,"prune_focus"):
                    try:self.art_cache.prune_focus(ch)
                    except (OSError,ArchiveError):pass
            for adjacent in self.archive.window():
                row=snapshot['chapters'].get(str(adjacent))
                if row:
                    if not self.archive._read_record(adjacent,row['version']):new_record=True
                    self.prepare(adjacent,row)
            if self.task is None or self.task.done():
                if before!=self.archive.window() or new_record or time.monotonic()-self.window_checked>60:self.task=self.pool.submit(self._prefetch)
        if self.broker:self.broker.window(ch)
    def _prefetch(self):
        try:
            while True:
                snapshot=self.archive.window();self.archive.prune();results=self.archive.prefetch();self.archive.prune()
                with self.lock:self.window_results=results;self.window_checked=time.monotonic()
                if self.archive.window()==snapshot:break
        except ArchiveError:pass
    def window_status(self,ch):
        if not 1<=ch<=999999:raise HTTPException(400,'Invalid chapter')
        catalog=self.catalog()['chapters'];rows=[]
        ledger_doc=None
        if self.broker and hasattr(self.broker,'ledger'):
            try:ledger_doc=self.broker.ledger.read()[0]
            except ArchiveError:ledger_doc=None
        cache_targets=set(chapter_window(ch))
        for n in status_window(ch):
            row=catalog.get(str(n));state='missing_render'
            if row:
                state='archived_verified'
                if n in cache_targets:
                    try:
                        folder=self.archive._folder(n,row['version'])
                        if validate(folder,n)==row['archive']['manifest_hash']:state='cached_verified'
                    except (ArchiveError,OSError):pass
            detail={'state':state}
            if self.broker and not row:
                try:detail=self.broker.status(n,ledger_doc=ledger_doc)
                except (ArchiveError,TypeError):
                    try:detail=self.broker.status(n)
                    except ArchiveError:detail={'state':'worker_status_unavailable'}
            rows.append({'chapter':n,**detail})
        if self.broker:self.broker.wake()
        from hosted_gpu_hold import gpu_hold
        hold=gpu_hold(ledger_doc) if ledger_doc is not None else None
        return {'gpu_hold':hold,'center':ch,'worker_connected':self.broker is not None,'prefetch_running':self.task is not None and not self.task.done(),'chapters':rows}

    def playback_entry(self,ch,v,name):
        row=self.entry(ch,v)
        if name not in MEDIA|{SOURCE} or name==SOURCE and not row['source_text_authorized']:raise HTTPException(404,'Artifact not available')
        return row

    def progressive(self,ch,v,name,request):
        row=self.playback_entry(ch,v,name);record=row['archive']
        if 'stream' not in record or self.archive._folder(ch,v).is_dir():return None
        index=validate_stream_index(record['stream']);member=index['files'].get(name)
        if member is None:raise HTTPException(404,'Artifact not available')
        self.prepare(ch,row)
        size=member['bytes'];etag='"'+member['sha256']+'"';headers={'Accept-Ranges':'bytes','ETag':etag}
        extent=request.headers.get('range')
        if request.headers.get('if-range') not in (None,etag):extent=None
        # The browser requests a single range. RFC allows ignoring multipart
        # requests; do not invent a multipart response or mislabel partial bytes.
        if extent and ',' in extent:extent=None
        if extent:
            match=re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})',extent)
            if not match or not size or not any(match.groups()):
                return Response(status_code=416,headers={**headers,'Content-Range':f'bytes */{size}'})
            lo,hi=match.groups()
            if lo:
                start=int(lo);end=min(size-1,int(hi)) if hi else size-1
            else:
                suffix=int(hi)
                start=max(0,size-suffix);end=size-1
            if start>end or start>=size:
                return Response(status_code=416,headers={**headers,'Content-Range':f'bytes */{size}'})
            status=206;headers['Content-Range']=f'bytes {start}-{end}/{size}'
        else:start=0;end=size-1;status=200
        headers['Content-Length']=str(end-start+1)
        media=MEDIA_TYPES[name]
        if request.method=='HEAD' or not size:return Response(status_code=status,headers=headers,media_type=media)
        stream=self.archive.stream_range(ch,v,record,name,start,end)
        try:
            # Verify one block before committing HTTP headers. If later blocks
            # fail authentication the response aborts; no invalid bytes are sent.
            first=next(stream)
            if name=='audio.mp3':self.select(ch)
            return ProgressiveResponse(first,stream,status_code=status,headers=headers,media_type=media)
        except ArchiveRangeUnsupported:
            # Compatibility fallback still verifies the complete immutable
            # archive; never treat a full ciphertext response as a range.
            stream.close();return None
        except BaseException:
            stream.close();raise

    def playback_cues(self,ch,v,max_bytes):
        row=self.playback_entry(ch,v,'timestamps.json');record=row['archive']
        if 'stream' in record and not self.archive._folder(ch,v).is_dir():
            member=validate_stream_index(record['stream'])['files']['timestamps.json']
            if not 0<member['bytes']<=max_bytes:raise ArchiveError('Invalid streaming cue size')
            try:
                blob=b''.join(self.archive.stream_range(ch,v,record,'timestamps.json',0,member['bytes']-1))
                if hashlib.sha256(blob).hexdigest()!=member['sha256']:raise ArchiveError('Streaming cue hash mismatch')
                return blob
            except ArchiveRangeUnsupported:pass
        path,lease=self.lease(ch,v,'timestamps.json')
        try:
            with path.open('rb') as file:return file.read(max_bytes+1)
        finally:lease.__exit__(None,None,None)

    def lease(self,ch,v,name):
        row=self.playback_entry(ch,v,name)
        self.prepare(ch,row)
        context=self.archive.lease(ch,v);folder=context.__enter__()
        try:
            path=folder/name
            if not path.is_file() or path.is_symlink():raise HTTPException(404,'Artifact not available')
            if name=='audio.mp3':self.select(ch)
            return path,context
        except BaseException:
            context.__exit__(None,None,None);raise


MEDIA_TYPES={'audio.mp3':'audio/mpeg','captions.srt':'application/x-subrip','timestamps.json':'application/json','manifest.json':'application/json','source.txt':'text/plain; charset=utf-8'}

class ProgressiveResponse(StreamingResponse):
    def __init__(self,first,stream,**kwargs):
        self.stream=stream
        def blocks():
            yield first
            yield from stream
        super().__init__(blocks(),**kwargs)
    async def __call__(self,scope,receive,send):
        try:await super().__call__(scope,receive,send)
        finally:await run_in_threadpool(self.stream.close)

class LeasedResponse(FileResponse):
    def __init__(self,*args,lease,**kwargs):super().__init__(*args,**kwargs);self.lease=lease
    async def __call__(self,scope,receive,send):
        try:await super().__call__(scope,receive,send)
        finally:self.lease.__exit__(None,None,None)

async def bounded_body(request,limit=16384):
    data=bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data)>limit:raise HTTPException(413,'Request too large')
    return bytes(data)

LOGIN_HTML='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Private sign-in</title><link rel="stylesheet" href="/login.css"><main><p class="eyebrow">PRIVATE ACCESS</p><h1>Private sign-in</h1><p class="intro">Authorized owner access only.</p><form action="/login" method="post"><label for="password">Password</label><input id="password" type="password" name="password" required autocomplete="current-password"><input type="hidden" name="csrf" value="{csrf}"><button type="submit">Sign in</button></form></main></html>'''
LOGIN_CSS='*{box-sizing:border-box}html{min-height:100%;color-scheme:dark}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:radial-gradient(ellipse at 78% 12%,#31544c,#182a30 45%,#111d24 80%);font:16px/1.6 system-ui,sans-serif;color:#eff5f0}main{width:min(100%,440px);background:#172a31f5;border:1px solid #49645f;border-radius:20px;padding:clamp(24px,7vw,44px);box-shadow:0 28px 90px #080e15a0}.eyebrow{color:#bad4c0;font-size:12px;letter-spacing:.22em;margin:0 0 16px}h1{font:clamp(32px,8vw,46px)/1.1 Georgia,serif;margin:0 0 12px}.intro{color:#afc1be;margin:0 0 32px}form{display:grid;gap:12px}label{font-size:14px;font-weight:600}input,button{width:100%;min-height:48px;border-radius:10px;font:inherit;padding:12px}input{color:#f4fbf6;background:#102027;border:1px solid #718b85}input:focus-visible,button:focus-visible{outline:3px solid #e2c08d;outline-offset:3px}button{margin-top:8px;color:#102720;background:#c1e2cf;border:0;font-weight:700;cursor:pointer}button:hover{background:#dcf0e5}'
READER_HTML='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Private Mount Hua Reader</title><link rel="stylesheet" href="/assets/style.css"><main><header><div><p class="eyebrow">YOUR PRIVATE LIBRARY</p><h1>Mount Hua</h1><p>Continue your journey through your private audiobook library.</p></div><button id="logout">Sign out</button></header><section><label for="chapters">Chapter</label><select id="chapters"><option>Loading…</option></select><p id="notice" role="status"></p><div class="controls"><button id="previous">Previous chapter</button><button id="next">Next chapter</button><label>Speed <select id="speed"><option value="0.8">0.8×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label><label><input type="checkbox" id="subtitleToggle" checked> Synchronized subtitles</label></div><audio id="player" controls preload="metadata"></audio><p id="subtitle"></p><div class="links"><a id="captions" hidden>Captions</a><a id="source" hidden>Authorized source text</a></div><pre id="readtext"></pre></section></main><script src="/assets/reader.js" defer></script></html>'''
STYLE='''*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 85% 0%,#365653 0%,#17292e 35%,#111d24 72%);color:#eef3ef;font:16px/1.6 system-ui,sans-serif}main{max-width:800px;margin:auto;padding:clamp(20px,5vw,60px)}header{display:flex;align-items:center;justify-content:space-between;gap:16px}h1{font:clamp(38px,8vw,65px)/1.1 Georgia,serif;margin:.2em 0}.eyebrow{letter-spacing:.18em;color:#b5cec1;font-size:12px}section{margin:35px 0;background:#1c3038;border:1px solid #39545c;padding:24px;border-radius:12px}label{display:block}select,audio{display:block;width:100%;margin:12px 0;border-radius:6px}select,button{font:inherit;padding:10px;color:#102327;background:#c4e3d5;border:0;border-radius:6px}a{color:#bdebdc;margin-right:18px}pre{white-space:pre-wrap;font:16px/1.7 Georgia,serif}#notice{min-height:1.6em;color:#e4ce99}button{cursor:pointer}.controls{display:flex;gap:12px;flex-wrap:wrap;align-items:center}.controls select{display:inline-block;width:auto;margin:0}.controls label{display:flex;align-items:center;gap:7px}.controls button:disabled{opacity:.45;cursor:default}#subtitle{min-height:3em;font-size:19px;text-align:center;color:#dcebe6}button,select{min-height:48px}button:focus-visible,select:focus-visible{outline:3px solid #e2c08d;outline-offset:3px}pre{overflow-wrap:anywhere}.controls{min-width:0}section{min-width:0}@media(max-width:520px){main{padding:18px}header{align-items:flex-start;flex-wrap:wrap}header h1{font-size:42px}section{margin:18px 0;padding:15px}.controls{gap:8px}.controls button{flex:1 1 120px}.controls label{flex-wrap:wrap}#subtitle{font-size:17px}.links{display:flex;flex-wrap:wrap;gap:8px}}'''
JS='''(()=>{let csrf='',rows=[],progress={},selected=null,last=0,busy=false,ready=false,cues=[];const $=id=>document.getElementById(id),p=$('player');async function api(path,options={}){const r=await fetch(path,{...options,headers:{...(options.headers||{}),'X-CSRF-Token':csrf}});if(!r.ok)throw Error(r.status===401?'Session expired. Sign in again.':'Private storage unavailable. Retry shortly.');return r.json();}function msg(v){$('notice').textContent=v}function nav(){const i=rows.indexOf(selected);$('previous').disabled=i<=0;$('next').disabled=i<0||i>=rows.length-1}function captions(){if(!$('subtitleToggle').checked){$('subtitle').textContent='';return}const cue=cues.find(c=>p.currentTime>=c.start&&p.currentTime<c.end);$('subtitle').textContent=cue?`${cue.speaker||''}${cue.speaker?': ':''}${cue.text||''}`:''}async function choose(id){const row=rows.find(x=>String(x.chapter)===String(id));if(!row)return;ready=false;last=0;selected=row;cues=[];captions();$('chapters').value=row.chapter;nav();const base=`/media/${row.chapter}/${row.version}`;p.src=base+'/audio.mp3';$('captions').href=base+'/captions.srt';$('captions').hidden=false;$('source').hidden=!row.source_text_authorized;$('source').href=base+'/source.txt';$('readtext').textContent='';msg('Loading verified chapter…');try{const r=await fetch(base+'/timestamps.json');if(r.ok&&selected===row){const data=await r.json();if(selected===row&&Array.isArray(data))cues=data.filter(c=>Number.isFinite(c.start)&&Number.isFinite(c.end)&&typeof c.text==='string');}}catch{}if(row.source_text_authorized){try{const r=await fetch(base+'/source.txt');if(r.ok&&selected===row){const text=await r.text();if(selected===row)$('readtext').textContent=text}}catch{}}}p.addEventListener('loadedmetadata',()=>{const saved=selected&&progress[String(selected.chapter)];if(saved&&saved.version===selected.version&&saved.seconds<=p.duration)p.currentTime=saved.seconds;p.playbackRate=Number($('speed').value);ready=true;msg('Ready to play');});p.addEventListener('error',()=>{ready=false;msg('Chapter unavailable. Retry when private storage returns.')});async function save(force=false){if(!ready||!selected||!Number.isFinite(p.currentTime)||busy||!force&&Date.now()-last<30000)return;busy=true;const row=selected;try{const data=await api('/api/progress',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chapter:row.chapter,version:row.version,seconds:p.currentTime})});progress=data.positions;last=Date.now();}catch(e){msg('Progress not saved. '+e.message)}finally{busy=false}}async function go(id){await save(true);p.pause();await choose(id)}p.addEventListener('timeupdate',()=>{captions();if(!p.paused)void save()});p.addEventListener('pause',()=>void save(true));p.addEventListener('ended',()=>void save(true));$('chapters').addEventListener('change',e=>go(e.target.value));$('previous').addEventListener('click',()=>{const row=rows[rows.indexOf(selected)-1];if(row)void go(row.chapter)});$('next').addEventListener('click',()=>{const row=rows[rows.indexOf(selected)+1];if(row)void go(row.chapter)});$('speed').addEventListener('change',()=>{p.playbackRate=Number($('speed').value)});$('subtitleToggle').addEventListener('change',captions);$('logout').addEventListener('click',async()=>{try{const r=await fetch('/logout',{method:'POST',headers:{'X-CSRF-Token':csrf}});if(!r.ok)throw Error('Sign-out failed. Retry.');location.href='/login'}catch(e){msg(e.message)}});(async()=>{try{const d=await api('/api/catalog');csrf=d.csrf;rows=d.chapters;progress=d.progress.positions;$('chapters').replaceChildren();for(const row of rows){const o=document.createElement('option');o.value=row.chapter;o.textContent=row.title;$('chapters').append(o)}if(!rows.length){nav();msg('No verified chapters have been published to your private catalog yet.');return}const first=rows.find(x=>String(x.chapter)===d.progress.current)||rows[0];await choose(first.chapter)}catch(e){nav();msg(e.message)}})();})();'''

RECOVERY_HTML='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mount Hua recovery controls</title><link rel="stylesheet" href="/login.css"><link rel="stylesheet" href="/assets/recovery.css"><main class="recovery"><p class="eyebrow">OWNER ONLY</p><h1>Recovery controls</h1><p class="intro">Explicit one-time planner rearm. No automatic requests or retries. Existing verified media is preserved.</p><p id="hold">Checking GPU hold…</p><button id="colab-check" type="button">Check official Colab status (read only)</button><p id="colab-status" role="status" aria-live="polite">No provider check requested.</p><form id="planner-form"><label for="chapter">Chapter with a matching queued art attempt</label><select id="chapter" disabled></select><p id="planner-status"></p><label><input id="planner-confirm" type="checkbox"> I verified Gemini quota and authorize one bounded retry for this chapter.</label><button id="planner-submit" type="submit" disabled>Rearm selected planner once</button></form><hr><form id="revision-form"><p>Only for exhausted legacy validation failures after the reviewed structured/checkpoint v2 repair.</p><label><input id="revision-confirm" type="checkbox"> I verified Gemini quota and explicitly authorize one new v2 planner attempt, preserving previous attempts.</label><button id="revision-submit" type="submit" disabled>Authorize one revised planner attempt</button></form><hr><form id="continuation-form"><p>Only after the reviewed v2 attempt received an explicit Gemini 503 and the full cooldown is complete. Verified checkpoints are reused.</p><label><input id="continuation-confirm" type="checkbox"> I confirm free Gemini quota and authorize one 503-only continuation after cooldown. Provider recovery is not guaranteed.</label><button id="continuation-submit" type="submit" disabled>Continue v2 after provider 503 once</button></form><hr><form id="evidence-revision-form"><p>One substantive V3 evidence ID repair for a V2 literal-evidence failure after two attempts. Prior attempt and batch receipts remain unchanged. No new authorization for exhausted 503 continuations.</p><label><input id="evidence-revision-confirm" type="checkbox"> I confirm free Gemini quota and authorize this one reviewed evidence-ID repair after cooldown. Provider recovery is not guaranteed.</label><button id="evidence-revision-submit" type="submit" disabled>Authorize evidence-ID repair once</button></form><hr><form id="batch-form"><p>Authorize bounded automatic recovery for the current seven forward chapters only. Existing retry caps and verified availability checks remain; no paid GPU or automatic GPU hold resume.</p><p id="batch-status">Checking batch policy…</p><label><input id="batch-confirm" type="checkbox"> I confirm free Gemini quota and authorize eligible bounded recovery for this fixed reading window. Provider recovery is not guaranteed.</label><button id="batch-submit" type="submit" disabled>Authorize current +7 batch recovery</button></form><hr><form id="groq-form"><p>Separate one-time Groq fallback for an exhausted formal Gemini 503. No new Gemini retry, no key rotation; Groq free-plan configuration and source consent required.</p><label><input id="groq-confirm" type="checkbox"> I confirm the configured free Groq project, privacy settings and authorized source processing.</label><button id="groq-submit" type="submit">Authorize one Groq visual fallback</button><p id="groq-status"></p></form><button id="groq-diagnostic" type="button" disabled>Check primary Groq credential once (read only)</button><p id="groq-diagnostic-status" role="status"></p><hr><form id="owner-plan-form"><p>Import one independently source-grounding-reviewed draft for an exhausted 503 attempt. This is not artwork approval or another provider retry.</p><button id="owner-plan-context" type="button">Load exact import context</button><pre id="owner-plan-info" class="owner-plan-info"></pre><label for="owner-plan-file">Optional private reviewed JSON file (up to 2 MiB)</label><input id="owner-plan-file" type="file" accept="application/json,.json"><label for="owner-plan-json">Reviewed plan JSON</label><textarea id="owner-plan-json" rows="6" maxlength="2097152" autocomplete="off"></textarea><label><input id="owner-plan-confirm" type="checkbox"> I confirm the authorized source and grounding have been reviewed; artwork still requires visual QA.</label><button id="owner-plan-submit" type="submit">Import verified draft once</button><hr><button id="owner-plan-hold" type="button">Hold untouched old draft for scene review</button><label><input id="owner-scene-confirm" type="checkbox"> I reviewed every actual grounded visual scene change against the exact source; the revised draft is not a fixed-count compromise.</label><button id="owner-plan-supersede" type="button">Supersede held draft once</button></form><hr><form id="gpu-form"><p>Resume the free GPU queue only when capacity is verified. This resumes queued work, not a single-chapter allocation.</p><label><input id="gpu-confirm" type="checkbox"> I authorize resuming the free GPU queue. No paid GPU.</label><button id="gpu-submit" type="submit" disabled>Resume free GPU queue</button></form><p id="notice" role="status" aria-live="polite">Loading safe queue status…</p><button id="refresh" type="button">Refresh status (read only)</button><p><a href="/">Return to reader</a></p></main><script src="/assets/recovery.js" defer></script></html>'''
RECOVERY_CSS=".owner-plan-info{white-space:pre-wrap;overflow-wrap:anywhere}.recovery textarea{display:block;width:100%}.recovery{width:min(100%,550px)}.recovery select{width:100%;min-height:44px;border-radius:8px;padding:8px;background:#102027;color:#eff5f0}.recovery input[type=checkbox]{width:18px;min-height:18px;height:18px;margin-right:8px;vertical-align:middle}.recovery button:disabled{opacity:.45;cursor:not-allowed}.recovery a{color:#c1e2cf}.recovery hr{border:0;border-top:1px solid #49645f;margin:24px 0}"
RECOVERY_JS='''(()=>{"use strict";const $=id=>document.getElementById(id);let csrf="",rows=[],hold=null,batch=null,focus=null,busy=false,groqConfigured=false,groqDiagnosticEligible=false;const chapter=$("chapter"),pc=$("planner-confirm"),gc=$("gpu-confirm"),rc=$("revision-confirm"),rs=$("revision-submit"),cc=$("continuation-confirm"),cs=$("continuation-submit"),bc=$("batch-confirm"),bs=$("batch-submit"),ps=$("planner-submit"),gs=$("gpu-submit"),notice=$("notice");
const selected=()=>rows.find(r=>String(r.chapter)===chapter.value);function controls(){const row=selected();$("groq-diagnostic").disabled=busy||!csrf||!groqDiagnosticEligible;$("groq-submit").disabled=busy||!csrf||!groqConfigured||!row||row.attempt_count!==4||row.error!=="planner_provider_503"||Boolean(row.groq_visual_state)||row.cooldown_remaining_seconds>0||!$("groq-confirm").checked;$("groq-status").textContent=groqConfigured?(row?.groq_visual_state?"Groq draft status: "+row.groq_visual_state+" • "+row.groq_checkpoint_count+" completed checkpoints":"Groq configured; provider availability not guaranteed."):"Groq not configured; no fallback requests will be made.";$("evidence-revision-submit").disabled=busy||!row||!row.evidence_revision_eligible||!$("evidence-revision-confirm").checked||!csrf;chapter.disabled=busy||!rows.length;ps.disabled=busy||!row||!row.rearm_eligible||!pc.checked||!csrf;rs.disabled=busy||!row||!row.revision_eligible||!rc.checked||!csrf;cs.disabled=busy||!row||!row.continuation_eligible||!cc.checked||!csrf;bs.disabled=busy||!Number.isInteger(focus)||!bc.checked||!csrf||(batch?.center===focus&&batch?.state!=="not_authorized");gs.disabled=busy||!hold||!gc.checked||!csrf;$("batch-status").textContent=batch?`Policy: ${batch.state}; focus: ${focus??"unknown"}; actions: ${batch.actions_used??0}/${batch.max_actions??0}; reason: ${batch.reason??"not authorized"}; recent validated Gemini response: ${batch.recent_verified_gemini_success??false}; readiness kind: ${batch.readiness_kind??"none"}; synthetic probe: ${batch.synthetic_probe_state??"not attempted"}. A synthetic response does not guarantee work success or quota; free quota is separately owner-confirmed.`:"No batch policy checked.";$("refresh").disabled=busy;$("colab-check").disabled=busy;$("planner-status").textContent=row?`State: ${row.state}; phase: ${row.phase}; attempts: ${row.attempt_count}; Completed planner checkpoint records: ${row.planner_checkpoint_count??0}${row.cooldown_remaining_seconds>0?"; cooldown earliest "+new Date(row.cooldown_until*1000).toLocaleString()+" ("+row.cooldown_remaining_seconds+"s remaining; other checks required)":""}${row.retry_authorized?"; one retry already armed":""}${row.revision_authorized?"; v2 attempt already armed":""}${row.continuation_authorized?"; 503 continuation already armed":""}${row.error?"; "+row.error:""}`:"No matching eligible art job in current reading focus.";$("hold").textContent=hold?"GPU hold: "+hold.code+(hold.provider_reason?" / "+hold.provider_reason:""):"No account GPU hold.";}
async function refresh(){busy=true;$("groq-confirm").checked=false;$("evidence-revision-confirm").checked=false;pc.checked=false;gc.checked=false;rc.checked=false;cc.checked=false;bc.checked=false;controls();try{const r=await fetch("/api/recovery/status",{credentials:"same-origin",cache:"no-store"});if(!r.ok)throw Error("Recovery status unavailable. Sign in if needed.");const data=await r.json();groqConfigured=data.groq?.visual_configured===true;groqDiagnosticEligible=data.groq?.hold_code==="groq_provider_denied"&&data.groq?.credential_diagnostic?.status==="not_attempted";const dg=data.groq?.credential_diagnostic;$("groq-diagnostic-status").textContent=dg?.status==="complete"?"Primary credential check: "+dg.category+" (HTTP "+String(dg.http_status??"unverified")+"). Generation remains held.":dg?.status==="reserved"?"Diagnostic outcome uncertain; no repeat.":"No primary credential check completed.";csrf=data.csrf;hold=data.gpu_hold;batch=data.batch_recovery;focus=data.reading_center;rows=Array.isArray(data.art_jobs)?data.art_jobs:[];const prior=chapter.value||new URLSearchParams(location.search).get("chapter")||"296";chapter.replaceChildren();for(const row of rows){const option=document.createElement("option");option.value=String(row.chapter);option.textContent="Chapter "+row.chapter;chapter.append(option);}if(rows.some(row=>String(row.chapter)===prior))chapter.value=prior;notice.textContent="Status checked. No provider request sent.";}catch(e){csrf="";rows=[];hold=null;batch=null;focus=null;notice.textContent="Recovery status unavailable. No action taken.";}finally{busy=false;controls();}}
async function checkColab(){if(busy)return;busy=true;controls();$("colab-status").textContent="Checking subscription, runtime specs and list only…";try{const r=await fetch("/api/recovery/colab-status",{credentials:"same-origin",cache:"no-store"});if(!r.ok)throw Error();const d=await r.json();$("colab-status").textContent=`Auth: ${d.auth}; subscription HTTP: ${d.subscription_http??"unknown"}; tier: ${d.subscription_tier}; specs HTTP: ${d.runtime_specs_http??"unknown"}; spec state: ${d.runtime_specs_state}; free T4 eligible: ${d.free_t4_spec_eligible??"unknown"}; list HTTP: ${d.list_runtimes_http??"unknown"}; list state: ${d.list_runtimes_state}; runtime count: ${d.runtime_count??"unknown"}; explicit idle verified: ${d.idle_verified}; existing resume gate ready: ${d.free_t4_ready_for_existing_gate??false}. No GPU allocated.`;}catch(e){$("colab-status").textContent="Read-only check unavailable. No GPU or hold action taken.";}finally{busy=false;controls();}}
async function action(path,body){if(busy||!csrf)return;busy=true;controls();try{const r=await fetch(path,{method:"POST",credentials:"same-origin",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(body)});if(!r.ok)throw Error("Request was not confirmed; do not repeat blindly.");const d=await r.json();notice.textContent=d.state==="rearmed"?"One planner retry armed. Generation has not been confirmed.":d.state==="revision_rearmed"?"One reviewed v2 revision attempt armed. Previous attempts preserved; generation not yet confirmed.":d.state==="continuation_rearmed"?"One 503-only continuation armed. Previous attempts and checkpoints preserved; generation not yet confirmed.":d.state==="authorized"?"Fixed +7 recovery authorized. Ordinary worker wakes apply only eligible actions; no provider success promised.":d.state==="evidence_revision_rearmed"?"One reviewed V3 evidence-ID repair armed. Prior attempt history preserved; generation not confirmed.":d.state==="groq_authorized"?"One Groq fallback authorized. Gemini history unchanged; generation is not yet confirmed.":d.state==="old_draft_held"?"Old untouched draft held for scene review. No new generation authorized.":d.state==="reviewed_draft_superseded"?"Revised scene-complete draft stored. Original preserved; candidate generation and visual QA pending.":d.state==="validated_draft_imported"?"Reviewed scene draft imported. No new provider attempt; artwork generation and visual QA still pending.":d.state==="resumed"?"Free GPU queue resumed; generation is not yet confirmed.":"No action completed: "+String(d.reason||d.state||"held");}catch(e){notice.textContent="Request outcome unconfirmed. Refresh status before any further action.";}finally{busy=false;pc.checked=false;gc.checked=false;rc.checked=false;cc.checked=false;bc.checked=false;csrf="";controls();}}
$("evidence-revision-confirm").addEventListener("change",controls);$("evidence-revision-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if($("evidence-revision-submit").disabled||!row||!Number.isInteger(focus))return;$("evidence-revision-confirm").checked=false;void action("/api/art/"+row.chapter+"/"+row.version+"/rearm-evidence-revision",{confirm:true,provider_ready:true,planner_revision:"evidence-span-checkpoint-v3",center:focus});});
$("groq-diagnostic").addEventListener("click",async()=>{if($("groq-diagnostic").disabled)return;busy=true;controls();try{const r=await fetch("/api/recovery/groq-credential-status",{method:"POST",credentials:"same-origin",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify({confirm:true})});if(!r.ok)throw Error();const d=await r.json();$("groq-diagnostic-status").textContent="Primary credential check: "+String(d.category)+" (HTTP "+String(d.http_status??"unverified")+"). Generation remains held.";groqDiagnosticEligible=false;}catch{$("groq-diagnostic-status").textContent="Outcome unconfirmed. Refresh status; do not repeat blindly.";}finally{busy=false;controls();}});
$("groq-confirm").addEventListener("change",controls);$("groq-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if($("groq-submit").disabled||!row)return;$("groq-confirm").checked=false;void action("/api/art/"+row.chapter+"/"+row.version+"/authorize-groq",{confirm:true,free_confirmed:true,source_consent:true,center:focus});});
$("owner-plan-context").addEventListener("click",async()=>{const row=selected();if(busy||!row||!Number.isInteger(focus))return;$("owner-plan-info").textContent="Checking exact import identity…";try{const r=await fetch("/api/art/"+row.chapter+"/"+row.version+"/owner-plan-context?center="+focus,{credentials:"same-origin",cache:"no-store"});if(!r.ok)throw Error();$("owner-plan-info").textContent=JSON.stringify(await r.json(),null,2);}catch{$("owner-plan-info").textContent="Owner import unavailable.";}});$("owner-plan-file").addEventListener("change",async()=>{const file=$("owner-plan-file").files?.[0];$("owner-plan-confirm").checked=false;if(!file)return;try{if(file.size<=0||file.size>2*1024*1024)throw Error();const text=await file.text(),value=JSON.parse(text);if(!value||typeof value!=="object"||Array.isArray(value)||!Array.isArray(value.decisions))throw Error();$("owner-plan-json").value=text;$("notice").textContent="Private draft loaded locally. Review grounding and confirm explicitly before importing; nothing submitted.";}catch{$("owner-plan-json").value="";$("notice").textContent="Invalid or oversized private JSON file. Nothing submitted.";}finally{$("owner-plan-file").value="";}});function ownerContext(){const row=selected(),ctx=JSON.parse($("owner-plan-info").textContent);if(!row||!ctx||ctx.chapter!==row.chapter||ctx.version!==row.version||ctx.center!==focus||typeof ctx.old_plan_sha256!=="string")throw Error();return ctx;}$("owner-plan-hold").addEventListener("click",()=>{if(busy||!csrf)return;try{const ctx=ownerContext();void action("/api/art/"+ctx.chapter+"/"+ctx.version+"/owner-plan-hold",{confirm:true,center:ctx.center,old_plan_sha256:ctx.old_plan_sha256,art_revision:ctx.art_revision});}catch{$("notice").textContent="Load the exact current draft context first.";}});$("owner-plan-supersede").addEventListener("click",()=>{if(busy||!csrf||!$("owner-plan-confirm").checked||!$("owner-scene-confirm").checked)return;try{const ctx=ownerContext(),body=JSON.parse($("owner-plan-json").value);if(!body||typeof body!=="object"||Array.isArray(body)||body.center!==ctx.center||body.art_revision!==ctx.art_revision)throw Error();body.confirm=true;body.source_grounding_reviewed=true;body.all_grounded_scene_changes_reviewed=true;body.old_plan_sha256=ctx.old_plan_sha256;$("owner-plan-json").value="";$("owner-plan-confirm").checked=false;$("owner-scene-confirm").checked=false;void action("/api/art/"+ctx.chapter+"/"+ctx.version+"/owner-plan-supersede",body);}catch{$("notice").textContent="Load exact current context and locally reviewed expanded draft first.";}});
$("owner-plan-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if(busy||!row||!$("owner-plan-confirm").checked||!csrf)return;try{const body=JSON.parse($("owner-plan-json").value);if(!body||typeof body!=="object"||Array.isArray(body)||body.center!==focus)throw Error();body.confirm=true;body.source_grounding_reviewed=true;$("owner-plan-json").value="";$("owner-plan-confirm").checked=false;void action("/api/art/"+row.chapter+"/"+row.version+"/owner-plan",body);}catch{$("notice").textContent="Provide a reviewed JSON plan for the exact current identity.";}});
$("planner-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if(ps.disabled||!row)return;void action("/api/art/"+row.chapter+"/"+row.version+"/rearm-planner",{confirm:true,provider_ready:true});});$("revision-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if(rs.disabled||!row)return;void action("/api/art/"+row.chapter+"/"+row.version+"/rearm-planner-revision",{confirm:true,provider_ready:true,planner_revision:"structured-checkpoint-v2"});});rc.addEventListener("change",controls);$("continuation-form").addEventListener("submit",e=>{e.preventDefault();const row=selected();if(cs.disabled||!row)return;void action("/api/art/"+row.chapter+"/"+row.version+"/rearm-planner-503-continuation",{confirm:true,provider_ready:true,planner_revision:"structured-checkpoint-v2"});});cc.addEventListener("change",controls);$("batch-form").addEventListener("submit",e=>{e.preventDefault();if(bs.disabled)return;void action("/api/recovery/batch-policy",{confirm:true,quota_confirmed:true,center:focus});});bc.addEventListener("change",controls);$("gpu-form").addEventListener("submit",e=>{e.preventDefault();if(gs.disabled)return;void action("/api/gpu/resume",{confirm:true});});chapter.addEventListener("change",()=>{pc.checked=false;rc.checked=false;cc.checked=false;controls()});pc.addEventListener("change",controls);gc.addEventListener("change",controls);$("refresh").addEventListener("click",()=>void refresh());$("colab-check").addEventListener("click",()=>void checkColab());void refresh();})();'''

VOICE_PROOF_298_VERSION='ce9a39725690455cb71592be5f0302e8'
VOICE_PROOF_ROLES=('Lee Song-Baek','Unnamed tournament audience / crowd')

def prior_voice_proof_298(reader):
    """Read only the approved prior role mapping; never invoke a reviewer or cast mutation."""
    from hosted_speaker_attribution import key,VALID_VOICES
    from hosted_cast_review import VOICE,APPROVED,qwen_voice_for
    from hosted_speaker_review import apply_artifact
    from hosted_speaker_auto import content_hash
    from hosted_qwen_render import build_manifest
    from hosted_visual_worker import canonical,digest
    from copy import deepcopy
    def held(reason):return {'state':'held','chapter':298,'version':VOICE_PROOF_298_VERSION,'reason':reason,'roles':[],'provider_called':False,'writes':False}
    try:
        broker=reader.broker;source=broker.source;catalog=reader.store.catalog();chapter=catalog['chapters'].get('298',{})
        if chapter.get('version')!=VOICE_PROOF_298_VERSION or chapter.get('archive',{}).get('state')!='verified':return held('prior_archive_unverified')
        if 298<source.min_chapter:return held('prior_source_outside_review_scope')
        doc=broker.ledger.read()[0];archive=source.get();raw=archive['raw']['298'];raw=raw.get('text') if isinstance(raw,dict) else raw;legacy=archive['plans']['298'];plan=source.plan(298)
        if not isinstance(raw,str) or not raw or not isinstance(plan,list) or not plan:return held('prior_source_unverified')
        # The authenticated SourceArchive.plan validates its source-local artifacts.
        # If the rendering broker used the durable provider receipt instead, apply
        # only that exact already-complete content-bound receipt; no reserve or call.
        review_kind=[k for k in ('local_speaker_reviews','speaker_reviews','cast_reviews') if '298' in archive.get(k,{})]
        if not source.has_review(298) and any(c['attribution']['confidence']=='unresolved' for c in plan):
            att=doc.get('speaker_attempts',{}).get(content_hash(raw,legacy),{})
            if att.get('chapter')==298:
                gr=att.get('groq_attempt',{})
                if gr.get('status')=='complete':
                    from hosted_groq_review import MODEL as GROQ_MODEL
                    plan=apply_artifact(raw,legacy,plan,gr['receipt'],model=GROQ_MODEL);review_kind.append('durable_independent_review')
                elif not gr and att.get('status')=='complete':
                    plan=apply_artifact(raw,legacy,plan,att['receipt']);review_kind.append('durable_independent_review')
        if any(c['attribution']['confidence']=='unresolved' for c in plan):return held('prior_source_attribution_incomplete')
        row=doc.get('jobs',{}).get('298',{});cp=row.get('audio_checkpoints');checkpoint_verified=False;manifest_sha=None;rendered_plan=plan
        if cp is not None:
            if row.get('job')!=VOICE_PROOF_298_VERSION or row.get('state')!='complete' or not isinstance(cp,dict) or not isinstance(cp.get('context'),dict):return held('prior_checkpoint_unverified')
            ctx=cp['context'];variants=[plan];cast=doc.get('speaker_cast_registry',{}).get('jin geum ryong',{})
            # Only replay an existing validated profile in memory, never call future_cast.
            if cast.get('voice')=='Aiden' and cast.get('profile')=='elite_prodigy' and type(cast.get('from_chapter')) is int and cast['from_chapter']<=298:
                alternate=deepcopy(plan)
                for c in alternate:
                    if key(c['speaker'])=='jin geum ryong':c['qwen_voice']='Aiden'
                if alternate!=plan:variants.append(alternate)
            matches=[]
            for variant in variants:
                ph=digest(canonical(variant))
                if ctx.get('plan_sha256')!=ph:continue
                mh=digest(canonical(build_manifest(variant,row['job'])))
                if ctx.get('manifest_sha256')==mh:matches.append((variant,mh))
            if len(matches)!=1:return held('prior_checkpoint_identity_changed')
            rendered_plan,manifest_sha=matches[0];checkpoint_verified=True
        elif not review_kind:return held('prior_approved_review_missing')
        roles=[]
        for name in VOICE_PROOF_ROLES:
            relevant=[cue for cue in rendered_plan if key(cue.get('speaker'))==key(name) and cue.get('kind') in ('dialogue','thought','remembered_dialogue')]
            if not relevant:roles.append({'speaker':name,'state':'held','reason':'prior_role_not_verified'});continue
            pairs=set();conf=set();invalid=False
            for cue in relevant:
                voice=cue.get('voice');confidence=cue.get('attribution',{}).get('confidence');preset=qwen_voice_for(cue)
                # Reject unspecified default voice/fallback and any conflicting mapping.
                if voice not in VALID_VOICES or voice not in VOICE or preset not in APPROVED or confidence not in ('high','corroborated','model_corroborated','local_context_review') or ('qwen_voice' not in cue and VOICE[voice]!=preset):invalid=True;break
                pairs.add((voice,preset));conf.add(confidence)
            if invalid or len(pairs)!=1 or not checkpoint_verified and not (conf&{'model_corroborated','local_context_review'}):roles.append({'speaker':name,'state':'held','reason':'prior_role_mapping_unverified_or_conflicting'});continue
            voice,preset=next(iter(pairs));roles.append({'speaker':name,'state':'verified','voice':voice,'qwen_preset':preset,'confidence_categories':sorted(conf),'cue_count':len(relevant),'proof':'archive_checkpoint_plan_and_manifest' if checkpoint_verified else 'validated_prior_source_review_not_rendered_proof'})
        return {'state':'verified' if all(r['state']=='verified' for r in roles) else 'partial' if any(r['state']=='verified' for r in roles) else 'held','chapter':298,'version':VOICE_PROOF_298_VERSION,'source_sha256':digest(raw.encode('utf-8')),'plan_sha256':digest(canonical(rendered_plan)),'manifest_sha256':manifest_sha,'checkpoint_plan_manifest_verified':checkpoint_verified,'validated_review_kinds':review_kind,'roles':roles,'provider_called':False,'writes':False}
    except (ArchiveError,AttributeError,KeyError,TypeError,ValueError,OSError,ImportError):return held('prior_voice_proof_unavailable')

VOICE_REVIEW_299_JS="""(()=>{'use strict';const $=x=>document.getElementById(x),f=$('voice-review'),file=$('voice-file'),confirm=$('voice-confirm'),validate=$('voice-validate'),admit=$('voice-admit'),out=$('voice-result'),api='/api/recovery/voice-review-299';let context=null,validated=null,busy=false;function controls(){validate.disabled=busy||!context||!file.files[0]||!confirm.checked;admit.disabled=busy||!validated||!confirm.checked}async function read(){try{const r=await fetch(api,{credentials:'same-origin',cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();$('voice-context').textContent=JSON.stringify(d,null,2);context=d.state==='review_context_verified'?d.context:null}catch{$('voice-context').textContent='Review context unavailable.'}controls()}for(const el of [file,confirm])el.addEventListener('change',()=>{validated=null;controls()});async function send(kind,body){busy=true;controls();try{const r=await fetch(api+'/'+kind,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':f.dataset.csrf},body:JSON.stringify(body)});const data=await r.json();out.textContent=JSON.stringify(data,null,2);if(kind==='validate'&&r.ok&&data.state==='review_complete_validated'&&data.write_eligible===true)validated=body;else validated=null;if(kind==='admit')context=null}catch{out.textContent='Outcome unconfirmed. Read authoritative status before any further action.';validated=null;context=null}finally{busy=false;controls()}}f.addEventListener('submit',async e=>{e.preventDefault();if(validate.disabled)return;try{const b=file.files[0];if(b.size>200000)throw Error();const d=JSON.parse(await b.text());const body={confirm:true,context,decisions:d.decisions};if('cast_scenes' in d)body.cast_scenes=d.cast_scenes;if('ambiguity' in d)body.ambiguity=d.ambiguity;if('high_correction' in d)body.high_correction=d.high_correction;await send('validate',body)}catch{out.textContent='Invalid review JSON.';validated=null;controls()}});admit.addEventListener('click',()=>{if(!admit.disabled&&validated)void send('admit',validated)});read()})();"""

def owner_voice_review_299(reader,body=None,*,admit=False):
    from hosted_speaker_auto import manual_source_identity,validate_owner_299,MANUAL_OWNER_299
    from hosted_visual_worker import canonical,digest
    from hosted_forward_owner_plan import approved_chapter,quiescent_provider
    from hosted_gpu_hold import gpu_hold
    from hosted_cloudflare_image import idle,provider_active
    from hosted_batch_recovery import readiness_probe_active
    def held(reason,**extra):return {'state':'held','chapter':299,'reason':reason,'provider_called':False,'queued':False,**extra}
    try:
        broker=reader.broker;source=broker.source;ledger=broker.ledger;q=broker.art_queue;doc=ledger.read()[0];row=doc.get('jobs',{}).get('299',{});center=reader.archive.center();raw,legacy,base,identity=manual_source_identity(source,299);proof=prior_voice_proof_298(reader)
        if center!=295 or reader.store.progress().get('current')!='295' or not broker.eligible(row) or str(299) in reader.store.catalog()['chapters'] or source.has_review(299) or proof.get('state')!='verified' or proof.get('checkpoint_plan_manifest_verified') is not False:return held('current_owner_review_scope_unverified')
        existing=doc.get('manual_owner_speaker_reviews',{}).get('299')
        if existing:return {'state':'reviewed_receipt_admitted','chapter':299,'queued':row.get('state')=='queued','receipt_sha256':existing.get('receipt_sha256'),'provider_called':False}
        attempt=doc.get('speaker_attempts',{}).get(identity['provider_attempt_identity'],{})
        if row.get('chapter')!=299 or row.get('state')!='failed' or row.get('phase')!='speaker_attribution_review_required' or row.get('audio_checkpoints') or attempt.get('chapter')!=299 or attempt.get('status')!='unavailable' or attempt.get('groq_attempt') or any(k!=identity['provider_attempt_identity'] and isinstance(a,dict) and a.get('chapter')==299 for k,a in doc.get('speaker_attempts',{}).items()):return held('historical_speaker_attempt_unverified')
        ph=digest(canonical(proof));historical=digest(canonical(attempt));scope={**identity,'center':center,'job':row['job'],'prior_proof_sha256':ph,'historical_attempt_sha256':historical}
        def allowed(d):
            from hosted_art_queue import independent_cf_audio_scope
            u=d.get('cloudflare_image_usage',{})
            if d.get('gpu_hold') or gpu_hold(d) or d.get('forward_plan_stage') or readiness_probe_active(d,time.time()) or not idle(d) or any(a.get('status')=='reserved' or a.get('groq_attempt',{}).get('status') in ('authorized','reserved') for a in d.get('speaker_attempts',{}).values()):return False
            sequential=quiescent_provider(d) and not provider_active(u) and u.get('scene_epoch_298',{}).get('state')=='complete' and approved_chapter(q,d,298,VOICE_PROOF_298_VERSION)
            independent=independent_cf_audio_scope(d,center) is not None
            return sequential or independent
        if body is None:return {'state':'review_context_verified','chapter':299,'context':scope,'unresolved_ids':[f"{c['source_start']}:{c['source_end']}" for c in base if c['attribution']['confidence']=='unresolved'],'base_cue_count':len(base),'review_cues':[{'id':f"{c['source_start']}:{c['source_end']}",'kind':c['kind'],'speaker':c['speaker'],'voice':c['voice'],'confidence':c['attribution']['confidence']} for c in base if c['kind']!='narration'],'cue_boundaries':[[c['source_start'],c['source_end']] for c in base],'source_length':len(raw),'prior_roles':proof['roles'],'write_eligible':allowed(doc),'provider_called':False,'queued':False}
        if not isinstance(body,dict) or not {'confirm','context','decisions'}<=set(body) or not set(body)<={'confirm','context','decisions','cast_scenes','ambiguity','high_correction'} or body['confirm'] is not True or body['context']!=scope:return held('review_confirmation_or_identity_changed')
        _,receipt,resolved,unresolved,ambiguity_record,high_record=validate_owner_299(source,proof,body['decisions'],body.get('ambiguity'),body.get('high_correction'))
        if unresolved:return held('review_remains_ambiguous',unresolved_ids=unresolved,validated_decision_count=len(receipt['decisions']))
        cast_receipt=None
        if 'cast_scenes' in body:
            from hosted_cast_review import make_cast_receipt
            cast_receipt=make_cast_receipt(raw,resolved,body['cast_scenes'],[])
            if cast_receipt.get('remaining_collisions'):return held('reviewed_cast_collision_remaining')
        else:
            from hosted_speaker_auto import nearby_collisions
            if nearby_collisions(resolved):return held('exact_cast_scene_review_required')
        if not admit:return {'state':'review_complete_validated','chapter':299,'receipt_sha256':digest(canonical(receipt)),'resolved_plan_sha256':digest(canonical(resolved)),'intentional_ambiguity_preserved':ambiguity_record is not None,'explicit_high_correction_verified':high_record is not None,'write_eligible':allowed(doc),'provider_called':False,'queued':False}
        if not allowed(doc):return held('chapter_298_or_shared_worker_not_settled')
        record={'mode':MANUAL_OWNER_299,'state':'complete','chapter':299,'identity':identity,'receipt':receipt,'receipt_sha256':digest(canonical(receipt)),'resolved_plan_sha256':digest(canonical(resolved)),'prior_proof':proof,'prior_proof_sha256':ph,'historical_attempt_sha256':historical,'cast_receipt':cast_receipt,'ambiguity':ambiguity_record,'high_correction':high_record,'high_correction_sha256':digest(canonical(high_record)) if high_record is not None else None,'prior_audio_row_sha256':digest(canonical(row)),'owner_reviewed_at':time.time()}
        def op(d):
            if d.get('manual_owner_speaker_reviews',{}).get('299') or d.get('jobs',{}).get('299')!=row or digest(canonical(d.get('speaker_attempts',{}).get(identity['provider_attempt_identity'],{})))!=historical or not allowed(d) or reader.archive.center()!=center or reader.store.progress().get('current')!='295' or str(299) in reader.store.catalog()['chapters'] or manual_source_identity(source,299)[3]!=identity:return False,False
            d.setdefault('manual_owner_speaker_reviews',{})['299']=record;d['jobs']['299'].update(state='queued',phase='owner_source_review_verified',updated=time.time());return True,True
        if not ledger.mutate(op):return held('review_admission_unconfirmed')
        woken=False
        # Admission is an actual owner-authorized work event. Existing worker
        # rechecks current focus, free Colab eligibility, empty runtimes and lane.
        if callable(getattr(broker,'wake',None)):
            try:broker.wake();woken=True
            except (ArchiveError,RuntimeError,OSError):pass
        return {'state':'reviewed_receipt_admitted','chapter':299,'receipt_sha256':record['receipt_sha256'],'queued':True,'provider_called':False,'worker_wake_requested':woken}
    except (ArchiveError,AttributeError,KeyError,TypeError,ValueError,OSError,ImportError):return held('local_review_validation_failed')

def exact_audio_job_diagnostics(reader,ch,job):
    """Private sanitized durable metadata only; no wake, source, media or provider check."""
    from hosted_gpu_hold import gpu_hold
    from services.private_archive import _id
    if type(ch) is not int or not 1<=ch<=999999 or not isinstance(job,str) or not re.fullmatch('[0-9a-f]{32}',job):raise HTTPException(400,'Invalid audio job identity')
    broker=reader.broker
    if not broker:raise HTTPException(503,'Audio metadata unavailable')
    with broker.ledger.lock:doc=broker.ledger.read()[0]
    row=doc.get('jobs',{}).get(str(ch),{})
    if row.get('chapter')!=ch or row.get('job')!=job or not broker.eligible(row):raise HTTPException(404,'Exact audio job unavailable')
    states={'queued','running','failed','complete'};phase=row.get('phase')
    labels={'queued','auto_retry_queued','checkpoint_retry_queued','checking_source','speaker_review','speaker_review_cooldown','speaker_review_rearmed','speaker_attribution_review_required','cast_review_required','speaker_review_shadow_fallback','speaker_review_verified','cast_review_shadow_fallback','source_plan_verified','validating_final_audio','archiving','publishing_catalog','verified_in_drive','already_archived','recovered_after_idle_runtime','checkpoint_crash_recovered','checkpoint_paused'}
    progress={'Validating remote request':'validating_remote_request','Checking free T4 eligibility':'checking_free_t4_eligibility','Allocating free T4 GPU':'allocating_free_t4_gpu','GPU allocated; starting session':'gpu_allocated_starting_session','Checking secure Colab file transfer':'checking_secure_file_transfer','File transfer verified; uploading render request':'uploading_verified_request','Generating audio on free Colab GPU; this may take several minutes':'generating_audio','Merging verified GPU batches':'merging_verified_batches','Remote audio generated; downloading result ZIP':'downloading_audio_result','Releasing temporary Colab GPU':'releasing_temporary_gpu'}
    stage=phase if isinstance(phase,str) and phase in labels else progress.get(phase,'other') if isinstance(phase,str) else 'other';batch=None
    if isinstance(phase,str):
        m=re.fullmatch(r'(Verified and saved GPU batch|Rendering verified GPU batch) ([0-9]{1,3})/([0-9]{1,3})(?: \(([1-4]) assets\))?',phase)
        if m and 1<=int(m[2])<=int(m[3])<=76:
            stage='saved_gpu_batch' if m[1].startswith('Verified') else 'rendering_gpu_batch';batch={'index':int(m[2]),'total':int(m[3])}
        m=re.fullmatch(r'Restored ([0-9]{1,3}) verified Drive speech cues',phase)
        if m and 1<=int(m[1])<=301:stage='restored_verified_speech_cues'
    done=row.get('done');total=row.get('total')
    if type(done) is not int or type(total) is not int or not 0<=done<=total<=301:done=total=None
    cp=row.get('audio_checkpoints');counts={'state':'not_initialized','total_batches':None,'verified_batches':None,'verified_cues':None,'reserved_batches':None,'missing_batches':None}
    if cp is not None:
        counts['state']='metadata_unverified'
        try:
            ctx=cp['context'];parts=ctx['parts'];receipts=cp['receipts'];h64=lambda v:isinstance(v,str) and bool(re.fullmatch('[0-9a-f]{64}',v))
            if set(ctx)!={'schema','plan_sha256','manifest_sha256','parts'} or ctx['schema']!=1 or not h64(ctx['plan_sha256']) or not h64(ctx['manifest_sha256']) or not isinstance(parts,list) or not 1<=len(parts)<=76 or any(not h64(x) for x in parts) or not isinstance(receipts,dict) or len(receipts)>len(parts) or total is None or not total or len(parts)!=(total+3)//4:raise ValueError()
            verified=reserved=verified_cues=0;revisions=set()
            for k,r in receipts.items():
                if not isinstance(k,str) or not re.fullmatch('0|[1-9][0-9]{0,2}',k):raise ValueError()
                i=int(k)
                if not 0<=i<len(parts) or type(r.get('index')) is not int or r['index']!=i or r.get('request_sha256')!=parts[i] or r.get('slots')!=[f'qwen-{j+1:04d}' for j in range(i*4,min(i*4+4,total))]:raise ValueError()
                _id(r['id'])
                if r.get('state')=='verified':
                    rev=r.get('model_revision')
                    if not h64(r.get('sha256')) or not isinstance(rev,str) or not re.fullmatch('[0-9a-f]{40}',rev) or not rev.startswith('0c0e305'):raise ValueError()
                    revisions.add(rev);verified+=1;verified_cues+=len(r['slots'])
                elif r.get('state')=='reserved':reserved+=1
                else:raise ValueError()
            if len(revisions)>1:raise ValueError()
            counts={'state':'authenticated_receipt_metadata','total_batches':len(parts),'verified_batches':verified,'verified_cues':verified_cues,'reserved_batches':reserved,'missing_batches':len(parts)-verified-reserved}
        except (KeyError,TypeError,AttributeError,ValueError,ArchiveError):pass
    hold=gpu_hold(doc)
    # Worker stages are recorded progress, NOT a fresh official runtime query.
    # Existing account hold is the only persisted official failure evidence.
    return {'state':row['state'] if row.get('state') in states else 'unknown','chapter':ch,'job':job,'phase':stage,'phase_batch':batch,'done':done,'total':total,'updated':row.get('updated') if type(row.get('updated')) in (int,float) else None,'checkpoints':counts,'official_runtime_checked':False,'current_runtime_count':None,'account_gpu_hold':hold,'worker_woken':False,'provider_called':False,'media_downloaded':False,'checkpoint_scope':'Previously readback-verified receipts only; no fresh audio bytes or runtime verification.'}

def create_app(config=None,reader=None,frontend=None,theme=None,art=None):
    frontend=Path(frontend).resolve() if frontend is not None else None
    if frontend is not None and not (frontend/"index.html").is_file():return create_app()
    @asynccontextmanager
    async def lifespan(app):
        try:yield
        finally:
            broker=getattr(reader,"broker",None)
            if broker is not None and hasattr(broker,"stop_worker"):broker.stop_worker()
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,debug=False,lifespan=lifespan)
    attempts=deque();attempt_lock=threading.Lock()
    @app.middleware('http')
    async def authorize(request,call_next):
        if config is None or reader is None:response=PlainTextResponse('Private reader not configured.',503)
        elif request.headers.get('host','').lower()!=urlparse(config.origin).netloc.lower():response=PlainTextResponse('Access denied.',403)
        elif (request.url.path=='/login' and request.method in {'GET','POST'}) or (request.url.path=='/login.css' and request.method=='GET'):response=await call_next(request)
        else:
            session=config.parse(request.cookies.get(COOKIE),'session')
            if session is None:response=RedirectResponse('/login',303) if request.method=='GET' and request.url.path in {'/','/player'} else PlainTextResponse('Authentication required.',401)
            elif request.method not in {'GET','HEAD'} and (request.headers.get('origin')!=config.origin or not hmac.compare_digest(request.headers.get('x-csrf-token',''),session['csrf'])):response=PlainTextResponse('Request verification failed.',403)
            else:request.state.session=session;response=await call_next(request)
        response.headers.update({'Cache-Control':'private, no-store','Pragma':'no-cache','X-Content-Type-Options':'nosniff','X-Robots-Tag':'noindex, nofollow, noarchive','Referrer-Policy':'same-origin','X-Frame-Options':'DENY','Strict-Transport-Security':'max-age=31536000','Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; media-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"})
        return response
    @app.exception_handler(ArchiveError)
    async def archive_failed(request,exc):return JSONResponse({'error':'Private storage unavailable or verification failed.'},status_code=503)
    @app.get('/login')
    def login_page():
        token,payload=config.issue('login',600);r=HTMLResponse(LOGIN_HTML.format(csrf=payload['csrf']));r.set_cookie(LOGIN_COOKIE,token,max_age=600,secure=True,httponly=True,samesite='strict',path='/');return r
    @app.get('/login.css')
    def login_styles():return Response(LOGIN_CSS,media_type='text/css')
    @app.post('/login')
    async def login(request:Request):
        cookie=config.parse(request.cookies.get(LOGIN_COOKIE),'login')
        if request.headers.get('origin')!=config.origin or cookie is None:return PlainTextResponse('Request verification failed.',403)
        try:form=parse_qs((await bounded_body(request)).decode(),max_num_fields=4,strict_parsing=True)
        except (ValueError,UnicodeError):return PlainTextResponse('Invalid credentials.',400)
        if not hmac.compare_digest(form.get('csrf',[''])[0],cookie['csrf']):return PlainTextResponse('Request verification failed.',403)
        with attempt_lock:
            now=time.monotonic()
            while attempts and now-attempts[0]>600:attempts.popleft()
            if len(attempts)>=8:return PlainTextResponse('Too many attempts. Try later.',429)
            attempts.append(now)
        if not await run_in_threadpool(config.verify,form.get('password',[''])[0]):return PlainTextResponse('Invalid credentials.',401)
        with attempt_lock:attempts.clear()
        token,_=config.issue('session',SESSION_SECONDS);r=RedirectResponse('/',303);r.set_cookie(COOKIE,token,max_age=SESSION_SECONDS,secure=True,httponly=True,samesite='strict',path='/');r.delete_cookie(LOGIN_COOKIE,path='/',secure=True,httponly=True,samesite='strict');return r
    @app.post('/logout')
    def logout():
        r=JSONResponse({'signed_out':True});r.delete_cookie(COOKIE,path='/',secure=True,httponly=True,samesite='strict');return r
    @app.get('/')
    def home():return FileResponse(frontend/'index.html',media_type='text/html') if frontend else HTMLResponse(READER_HTML)
    @app.get('/player')
    def player_page():return home() if frontend else RedirectResponse('/',303)
    @app.get('/recovery')
    def recovery_page():return HTMLResponse(RECOVERY_HTML)
    @app.get('/assets/recovery.css')
    def recovery_styles():return Response(RECOVERY_CSS,media_type='text/css')
    @app.get('/assets/recovery.js')
    def recovery_script():return Response(RECOVERY_JS,media_type='application/javascript')
    @app.get('/api/recovery/colab-status')
    def recovery_colab_status():
        if not reader.broker:raise HTTPException(503,'Remote worker not configured')
        from hosted_colab_client import diagnostic_status
        return diagnostic_status()
    @app.get('/api/recovery/status')
    def recovery_status(request:Request):
        broker=reader.broker
        if not broker:raise HTTPException(503,'Remote worker not configured')
        from hosted_gpu_hold import gpu_hold
        from hosted_art_queue import PLANNER_REARM_CODES,PLANNER_REARM_COOLDOWN,active_art
        from hosted_visual_diagnostics import CODES
        from hosted_groq_review import diagnostic_public
        try:
            doc=broker.ledger.read()[0];catalog=reader.store.catalog()['chapters'];queue=broker.art_queue;rows=[]
            worker=getattr(broker,'visual_worker',None);planner_configured=getattr(getattr(worker,'inputs',None),'planner',None) is not None
            idle=not any(r.get('state')=='running' for r in doc['jobs'].values()) and not active_art(doc)
            archive=getattr(broker,'archive',None);center=archive.center() if archive is not None and hasattr(archive,'center') else None
            if type(center) is not int:center=None
            for row in doc.get('art_jobs',{}).values():
                ch=row.get('chapter');version=row.get('version')
                if type(ch) is not int or not isinstance(version,str) or not re.fullmatch('[0-9a-f]{32}',version) or catalog.get(str(ch),{}).get('version')!=version or not queue or not queue.eligible(row):continue
                count=int(row.get('planner_attempt_count',1 if row.get('planner_attempted') else 0));code=row.get('visual_input_error');phase=row.get('phase');retry=row.get('planner_retry_authorized') is True
                queued=row.get('state')=='queued'
                metadata_only=ch==296 and queue._supersession_mode(doc,row)=='failed_quota_metadata_only' and row.get('owner_plan_import',{}).get('state')=='complete' and row.get('done')==0 and not row.get('candidate_batches') and not row.get('candidate_plan_hash')
                if not (queued or metadata_only) or not row.get('planner_attempted'):continue
                stamp=float(row.get('planner_attempt_finished_at',row.get('updated',0)));cooldown_until=max(stamp+PLANNER_REARM_COOLDOWN,float(doc.get("visual_planner_next_allowed",0)));remaining=max(0,math.ceil(cooldown_until-time.time()));eligible=queued and planner_configured and idle and count==1 and not retry and code in PLANNER_REARM_CODES and phase!='planning_visual_evidence' and row.get('done')==0 and time.time()>=stamp+PLANNER_REARM_COOLDOWN
                revision_eligible=queued and planner_configured and idle and count==2 and not retry and not row.get('planner_revision_authorized') and not row.get('planner_revision_history') and row.get('planner_protocol_revision') not in ('structured-checkpoint-v2','evidence-span-checkpoint-v3') and not row.get('planner_revision_attempt_count') and isinstance(code,str) and code in CODES and (code=='planner_attempt_failed' or code.startswith('planner_validation_')) and phase!='planning_visual_evidence' and row.get('done')==0 and time.time()>=stamp+PLANNER_REARM_COOLDOWN and worker.inputs.revision_plan_absent(ch,version) is True
                history=row.get('planner_revision_history',{});continuation_eligible=queued and planner_configured and idle and count==3 and row.get('planner_revision_attempt_count')==1 and row.get('planner_protocol_revision')=='structured-checkpoint-v2' and history.get('legacy_attempt_count')==2 and history.get('new_protocol')=='structured-checkpoint-v2' and not retry and not row.get('planner_revision_authorized') and not row.get('planner_503_continuation_authorized') and not row.get('planner_503_continuation_history') and not row.get('planner_503_continuation_count') and code=='planner_provider_503' and type(row.get('planner_attempt_finished_at')) in (int,float) and row['planner_attempt_finished_at']>0 and phase!='planning_visual_evidence' and row.get('done')==0 and time.time()>=cooldown_until and worker.inputs.revision_plan_absent(ch,version) is True
                evidence_until=max(cooldown_until,float(doc.get('speaker_review_next_allowed',0)))
                evidence_eligible=queued and planner_configured and idle and center is not None and center<ch<=center+7 and count==2 and row.get('planner_protocol_revision')=='structured-checkpoint-v2' and code=='planner_validation_evidence' and not retry and not row.get('semantic_bound') and not any(row.get(k) for k in ('planner_evidence_revision_authorized','planner_evidence_revision_history','planner_revision_authorized','planner_revision_history','planner_revision_attempt_count','planner_503_continuation_authorized','planner_503_continuation_history','planner_503_continuation_count')) and phase!='planning_visual_evidence' and row.get('done')==0 and type(row.get('planner_attempt_finished_at')) in (int,float) and row['planner_attempt_finished_at']>0 and time.time()>=evidence_until and worker.inputs.revision_plan_absent(ch,version) is True
                rows.append({'chapter':ch,'version':version,'state':row['state'],'phase':phase if phase in ('waiting_approved_visual_inputs','waiting_approved_references','planning_visual_evidence','waiting_free_gpu','candidate_retry_required') else 'other','attempt_count':count,'retry_authorized':retry,'error':code if code in CODES else None,'rearm_eligible':eligible,'revision_eligible':revision_eligible,'revision_authorized':bool(row.get('planner_revision_authorized')),'continuation_eligible':continuation_eligible,'continuation_authorized':bool(row.get('planner_503_continuation_authorized')),'continuation_count':int(row.get('planner_503_continuation_count',0)),'planner_checkpoint_count':sum(1 for k,v in row.get('planner_batches',{}).items() if k.startswith('structured-checkpoint-v2:') and isinstance(v,dict) and v.get('status')=='complete'),'cooldown_until':cooldown_until,'cooldown_remaining_seconds':remaining,'groq_visual_state':row.get('groq_visual',{}).get('status'),'groq_checkpoint_count':sum(1 for k,v in row.get('planner_batches',{}).items() if k.startswith('groq-120b-evidence-span-v3:') and isinstance(v,dict) and v.get('status')=='complete'),'evidence_revision_eligible':evidence_eligible,'evidence_revision_authorized':bool(row.get('planner_evidence_revision_authorized')),'evidence_revision_count':int(row.get('planner_evidence_revision_count',0)),'evidence_revision_cooldown_until':evidence_until,'evidence_revision_checkpoint_count':sum(1 for k,v in row.get('planner_batches',{}).items() if k.startswith('evidence-span-checkpoint-v3:') and isinstance(v,dict) and v.get('status')=='complete')})
            from hosted_batch_recovery import public_status
            archive=getattr(broker,'archive',None);center=archive.center() if archive is not None and hasattr(archive,'center') else None
            if type(center) is not int:center=None
            return {'csrf':request.state.session['csrf'],'gpu_hold':gpu_hold(doc),'reading_center':center,'batch_recovery':public_status(doc,center,time.time()),'art_jobs':sorted(rows,key=lambda r:r['chapter']),'groq':{'visual_configured':getattr(getattr(worker,'inputs',None),'groq',None) is not None,'speaker_configured':getattr(getattr(broker,'reviewer',None),'groq',None) is not None,'hold_code':doc.get('groq_usage',{}).get('hold',{}).get('code'),'credential_diagnostic':diagnostic_public(doc)}}
        except (ArchiveError,ValueError,TypeError,KeyError):raise HTTPException(503,'Recovery status unavailable') from None
    @app.get('/assets/reader.js')
    def javascript():return Response(JS,media_type='text/javascript')
    @app.get('/assets/style.css')
    def stylesheet():return Response(STYLE,media_type='text/css')
    @app.get('/assets/{name:path}')
    def cinematic_asset(name:str):
        if not frontend or not name or '/' in name or chr(92) in name or name.startswith('.') or name.endswith('.map'):raise HTTPException(404)
        path=(frontend/'assets'/name).resolve()
        if path.parent!=(frontend/'assets').resolve() or not path.is_file():raise HTTPException(404)
        return FileResponse(path)
    @app.api_route('/theme/{name}',methods=['GET','HEAD'])
    def original_theme(name:str):
        from hosted_theme import NAMES
        if theme is None or name not in NAMES or name not in theme.records:raise HTTPException(404)
        return FileResponse(theme.resolve(name),media_type=NAMES[name])
    # Optional story art remains independent of audio and theme. No art provider
    # is configured by default and there is no public art/static directory.
    art_manifest_cache=OrderedDict();art_manifest_lock=threading.RLock()
    def verified_story_art(chapter,version,*,playback=False):
        from hosted_story_art import validate_manifest,asset_bytes,MAX_CUE_BYTES,ArtError
        entry=reader.entry(chapter,version)
        if art is None:return None
        try:
            # Only ArtVault's authenticated published index is eligible for
            # lazy playback. Untrusted/legacy providers and owner QA still
            # verify EVERY current image before returning a complete result.
            lazy=playback and callable(getattr(art,'get_published_manifest_for_playback',None))
            manifest=art.get_published_manifest_for_playback(chapter,version) if lazy else art.get_manifest(chapter,version)
            if manifest is None:return None
            cache_key=None
            if lazy:
                # Identity includes the immutable audio manifest AND exact
                # current published art manifest. Still read the index first
                # on every request so a new revision cannot use a stale cache.
                cache_key=(chapter,version,entry.get('archive',{}).get('manifest_hash'),hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest())
                with art_manifest_lock:
                    if cache_key in art_manifest_cache:
                        art_manifest_cache.move_to_end(cache_key)
                        return art_manifest_cache[cache_key]
            if lazy and callable(getattr(reader,'playback_cues',None)):
                blob=reader.playback_cues(chapter,version,MAX_CUE_BYTES)
            else:
                path,lease=reader.lease(chapter,version,'timestamps.json')
                try:
                    with path.open('rb') as stream:blob=stream.read(MAX_CUE_BYTES+1)
                finally:lease.__exit__(None,None,None)
            verified=validate_manifest(manifest,chapter,version,blob)
            if not lazy:
                for scene in verified['scenes']:asset_bytes(art,verified,scene['id'])
            elif cache_key is not None:
                with art_manifest_lock:
                    art_manifest_cache[cache_key]=verified
                    art_manifest_cache.move_to_end(cache_key)
                    while len(art_manifest_cache)>8:art_manifest_cache.popitem(last=False)
            return verified
        except (ArtError,ArchiveError,OSError):return None
    from hosted_cf_forward_chain import install as install_forward_chain
    install_forward_chain(app,reader,verified_story_art)
    from hosted_visual_qa import install as install_visual_qa
    install_visual_qa(app,reader,art,verified_story_art)
    from hosted_reference_registration import install as install_reference_registration
    install_reference_registration(app,reader)
    @app.get('/api/art/{chapter}/{version}')
    def story_art_index(chapter:int,version:str):
        from hosted_story_art import public_manifest
        verified=verified_story_art(chapter,version,playback=True)
        if verified:return public_manifest(verified)
        status=None
        broker=getattr(reader,'broker',None)
        queue=getattr(broker,'art_queue',None)
        if queue:
            try:
                status=queue.status(chapter,version,explicit=True)
                if status is None and hasattr(broker,'reconcile_art'):
                    threading.Thread(target=broker.reconcile_art,args=(chapter,),kwargs={'explicit':True},daemon=True,name='mh-art-open-enqueue').start()
                    status={'state':'queued','phase':'enqueueing_missing_art','done':0,'total':0,'scene_mode':'pending_semantic'}
            except (ArchiveError,ValueError):pass
        return {'chapter':chapter,'audio_version':version,'state':'not_ready','scenes':[],**({'generation':status} if status else {})}
    @app.api_route('/art/{chapter}/{version}/{revision}/{scene_id}.webp',methods=['GET','HEAD'])
    def story_art_asset(chapter:int,version:str,revision:str,scene_id:str):
        from hosted_story_art import asset_bytes,ArtError
        verified=verified_story_art(chapter,version,playback=True)
        if not verified or verified['art_revision']!=revision:raise HTTPException(404,'Approved story art unavailable')
        try:return Response(asset_bytes(art,verified,scene_id),media_type='image/webp')
        except (ArtError,ArchiveError,OSError):raise HTTPException(404,'Approved story art unavailable') from None
    @app.get('/api/catalog')
    def catalog(request:Request):
        rows=reader.catalog()['chapters'];progress=reader.store.progress()
        return {'chapters':[{'chapter':int(ch),**{k:row[k] for k in ('title','version','duration','source_text_authorized')}} for ch,row in sorted(rows.items(),key=lambda k:int(k[0]))],'progress':progress,'csrf':request.state.session['csrf']}
    @app.get('/api/audio-job/{chapter}/{job}/allocation-reconciliation')
    def colab_allocation_reconciliation(chapter:int,job:str):
        from hosted_colab_reconciliation import exact_failed_job_reconciliation
        try:return exact_failed_job_reconciliation(reader,chapter,job)
        except (ArchiveError,ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'Exact held allocation evidence unavailable') from None
    @app.get('/api/audio-job/{chapter}/{job}/diagnostics')
    def audio_job_diagnostics(chapter:int,job:str):
        try:return exact_audio_job_diagnostics(reader,chapter,job)
        except (ArchiveError,ValueError,TypeError,KeyError,AttributeError):raise HTTPException(503,'Audio metadata unavailable') from None
    @app.get('/api/work-queue/diagnostics')
    def work_queue_diagnostics():
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        from hosted_queue_diagnostics import summarize
        try:return summarize(reader.broker)
        except (ArchiveError,ValueError,TypeError,KeyError):raise HTTPException(503,'Queue metadata unavailable') from None
    @app.get('/api/window/{chapter}')
    def window_status(chapter:int):return reader.window_status(chapter)
    @app.post('/api/render/{chapter}',status_code=202)
    def request_render(chapter:int):
        if not 1<=chapter<=999999:raise HTTPException(400,'Invalid chapter')
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        return reader.broker.queue(chapter,retry=True)
    async def confirm_provider_ready(request):
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','provider_ready'} or body['confirm'] is not True or body['provider_ready'] is not True:raise HTTPException(400,'Explicit confirmation and verified provider readiness required')
    @app.post('/api/art/{chapter}/{version}/rearm-planner',status_code=202)
    async def rearm_visual_planner(chapter:int,version:str,request:Request):
        await confirm_provider_ready(request)
        broker=reader.broker;queue=getattr(broker,'art_queue',None);worker=getattr(broker,'visual_worker',None)
        if queue is None or worker is None or worker.inputs.planner is None:raise HTTPException(503,'Visual planner not configured')
        try:return await run_in_threadpool(queue.rearm_planner,chapter,version,provider_ready=True)
        except (ValueError,TypeError):raise HTTPException(400,'Invalid chapter or rendition') from None
    @app.post('/api/art/{chapter}/{version}/rearm-planner-revision',status_code=202)
    async def rearm_visual_revision(chapter:int,version:str,request:Request):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit revision confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','provider_ready','planner_revision'} or body['confirm'] is not True or body['provider_ready'] is not True or body['planner_revision']!=PLANNER_PROTOCOL_REVISION:raise HTTPException(400,'Explicit revision and verified provider readiness required')
        broker=reader.broker;queue=getattr(broker,'art_queue',None);worker=getattr(broker,'visual_worker',None)
        if queue is None or worker is None or worker.inputs.planner is None:raise HTTPException(503,'Visual planner not configured')
        if not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Invalid chapter or rendition')
        absent=await run_in_threadpool(worker.inputs.revision_plan_absent,chapter,version)
        return await run_in_threadpool(queue.rearm_planner_revision,chapter,version,provider_ready=True,plan_absent_verified=absent,protocol=PLANNER_PROTOCOL_REVISION)
    @app.post('/api/art/{chapter}/{version}/rearm-planner-503-continuation',status_code=202)
    async def rearm_visual_503_continuation(chapter:int,version:str,request:Request):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit 503 continuation confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','provider_ready','planner_revision'} or body['confirm'] is not True or body['provider_ready'] is not True or body['planner_revision']!=PLANNER_PROTOCOL_REVISION:raise HTTPException(400,'Explicit revision and verified provider readiness required')
        broker=reader.broker;queue=getattr(broker,'art_queue',None);worker=getattr(broker,'visual_worker',None)
        if queue is None or worker is None or worker.inputs.planner is None:raise HTTPException(503,'Visual planner not configured')
        if not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Invalid chapter or rendition')
        absent=await run_in_threadpool(worker.inputs.revision_plan_absent,chapter,version)
        return await run_in_threadpool(queue.rearm_planner_503_continuation,chapter,version,provider_ready=True,plan_absent_verified=absent,protocol=PLANNER_PROTOCOL_REVISION)
    @app.post('/api/art/{chapter}/{version}/rearm-evidence-revision',status_code=202)
    async def rearm_evidence_revision(chapter:int,version:str,request:Request):
        from hosted_visual_planner import EVIDENCE_PROTOCOL_REVISION
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit evidence revision confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','provider_ready','planner_revision','center'} or body['confirm'] is not True or body['provider_ready'] is not True or body['planner_revision']!=EVIDENCE_PROTOCOL_REVISION or type(body['center']) is not int or not 1<=body['center']<=999999 or not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Explicit revision, focus and free provider confirmation required')
        broker=reader.broker;queue=getattr(broker,'art_queue',None);worker=getattr(broker,'visual_worker',None)
        if queue is None or worker is None or worker.inputs.planner is None:raise HTTPException(503,'Visual planner not configured')
        if broker.archive.center()!=body['center']:raise HTTPException(409,'Reading focus changed')
        absent=await run_in_threadpool(worker.inputs.revision_plan_absent,chapter,version)
        return await run_in_threadpool(queue.rearm_evidence_revision,chapter,version,body['center'],provider_ready=True,plan_absent_verified=absent,protocol=EVIDENCE_PROTOCOL_REVISION)
    @app.post('/api/recovery/groq-credential-status')
    async def groq_credential_status(request:Request):
        from hosted_groq_review import diagnose_held_primary
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit diagnostic confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm'} or body['confirm'] is not True:raise HTTPException(400,'Explicit diagnostic confirmation required')
        broker=reader.broker
        if broker is None:raise HTTPException(503,'Worker unavailable')
        return await run_in_threadpool(diagnose_held_primary,broker.ledger)
    @app.post('/api/art/{chapter}/{version}/authorize-groq',status_code=202)
    async def authorize_groq_visual(chapter:int,version:str,request:Request):
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit Groq authorization required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','free_confirmed','source_consent','center'} or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent')) or type(body['center']) is not int or not 1<=body['center']<=999999 or not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Explicit free Groq and scoped source consent required')
        worker=getattr(reader.broker,'visual_worker',None);queue=getattr(reader.broker,'art_queue',None)
        if not worker or not queue or getattr(worker.inputs,'groq',None) is None:raise HTTPException(503,'Groq not configured')
        absent=await run_in_threadpool(worker.inputs.revision_plan_absent,chapter,version)
        return await run_in_threadpool(queue.authorize_groq_visual,chapter,version,body['center'],free_confirmed=True,plan_absent_verified=absent)
    @app.post('/api/render/{chapter}/authorize-groq',status_code=202)
    async def authorize_groq_speaker(chapter:int,request:Request):
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit Groq authorization required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','free_confirmed','source_consent','center'} or any(body[k] is not True for k in ('confirm','free_confirmed','source_consent')) or type(body['center']) is not int or not body['center']<chapter<=min(999999,body['center']+7):raise HTTPException(400,'Explicit free Groq and scoped source consent required')
        broker=reader.broker;reviewer=getattr(broker,'reviewer',None)
        if not reviewer or getattr(reviewer,'groq',None) is None:raise HTTPException(503,'Groq not configured')
        if broker.archive.center()!=body['center'] or str(chapter) in reader.store.catalog()['chapters']:raise HTTPException(409,'Focus or archived edition changed')
        return await run_in_threadpool(reviewer.authorize_groq,chapter,free_confirmed=True,eligible=lambda row:broker.archive.center()==body['center'] and broker.eligible(row))
    @app.get('/api/art/{chapter}/{version}/owner-plan-context')
    def owner_plan_context(chapter:int,version:str,center:int):
        from hosted_story_art import ArtError
        from hosted_visual_worker import OwnerContextIssue
        from hosted_visual_diagnostics import VisualInputIssue
        if not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version) or not 1<=center<=999999:raise HTTPException(400,'Invalid import identity')
        worker=getattr(reader.broker,'visual_worker',None)
        if worker is None:raise HTTPException(503,'Visual worker unavailable')
        try:return worker.inputs.owner_import_context(chapter,version,center,write_required=False)[3]
        except OwnerContextIssue as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,VisualInputIssue,ArchiveError,ValueError,TypeError,KeyError):raise HTTPException(409,'owner_context_unverified') from None
    @app.get('/api/art/{chapter}/{version}/owner-plan-cues')
    def owner_plan_cues(chapter:int,version:str,center:int):
        from hosted_story_art import ArtError
        from hosted_visual_diagnostics import VisualInputIssue
        from hosted_forward_owner_plan import valid_scope
        if not (chapter==296 and re.fullmatch('[0-9a-f]{32}',version) and 1<=center<=999999 or valid_scope(chapter,version,center)):raise HTTPException(400,'Invalid import identity')
        worker=getattr(reader.broker,'visual_worker',None)
        if worker is None:raise HTTPException(503,'Visual worker unavailable')
        try:return Response(worker.inputs.owner_verified_cues(chapter,version,center),media_type='application/json')
        except (ArtError,VisualInputIssue,ArchiveError,ValueError,TypeError,KeyError):raise HTTPException(409,'Verified owner cue export unavailable') from None
    @app.post('/api/art/{chapter}/{version}/owner-plan',status_code=202)
    async def owner_plan_import(chapter:int,version:str,request:Request):
        from hosted_story_art import ArtError
        from hosted_visual_diagnostics import VisualInputIssue
        if not 1<=chapter<=999999 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Invalid import identity')
        if request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json':raise HTTPException(415,'JSON required')
        payload=bytearray()
        async for chunk in request.stream():
            if len(payload)+len(chunk)>2*1024*1024:raise HTTPException(413,'Plan exceeds size limit')
            payload.extend(chunk)
        def unique(pairs):
            result={}
            for k,v in pairs:
                if k in result:raise ValueError()
                result[k]=v
            return result
        def invalid_constant(_):raise ValueError()
        try:body=json.loads(payload,object_pairs_hook=unique,parse_constant=invalid_constant)
        except (ValueError,RecursionError):raise HTTPException(400,'Invalid plan JSON') from None
        if not isinstance(body,dict) or set(body)!={'confirm','source_grounding_reviewed','center','cue_hash','art_revision','registry_sha256','planner_revision','decisions'} or body['confirm'] is not True or body['source_grounding_reviewed'] is not True or type(body['center']) is not int or not 1<=body['center']<=999999 or any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{%d}'%n,body[k]) for k,n in (('cue_hash',64),('art_revision',32),('registry_sha256',64))) or not isinstance(body['decisions'],list):raise HTTPException(400,'Explicit source grounding review and exact import identity required')
        worker=getattr(reader.broker,'visual_worker',None)
        if worker is None:raise HTTPException(503,'Visual worker unavailable')
        try:return await run_in_threadpool(worker.inputs.import_owner_plan,chapter,version,body)
        except VisualInputIssue as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,RecursionError):raise HTTPException(409,'Owner plan rejected') from None
    @app.post('/api/art/{chapter}/{version}/owner-plan-hold',status_code=202)
    async def hold_owner_plan(chapter:int,version:str,request:Request):
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit owner draft hold required') from None
        if chapter!=296 or not re.fullmatch('[0-9a-f]{32}',version) or not isinstance(body,dict) or set(body)!={'confirm','center','old_plan_sha256','art_revision'} or body['confirm'] is not True or type(body['center']) is not int or any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{%d}'%n,body[k]) for k,n in (('old_plan_sha256',64),('art_revision',32))):raise HTTPException(400,'Exact owner draft identity required')
        broker=reader.broker;queue=getattr(broker,'art_queue',None)
        if queue is None or broker.archive.center()!=body['center']:raise HTTPException(409,'Reading focus changed')
        return await run_in_threadpool(queue.hold_owner_plan,chapter,version,body['center'],body['old_plan_sha256'],body['art_revision'])
    @app.post('/api/art/{chapter}/{version}/owner-plan-supersede',status_code=202)
    async def supersede_owner_plan(chapter:int,version:str,request:Request):
        from hosted_story_art import ArtError
        from hosted_visual_diagnostics import VisualInputIssue
        if chapter!=296 or not re.fullmatch('[0-9a-f]{32}',version):raise HTTPException(400,'Invalid import identity')
        if request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json':raise HTTPException(415,'JSON required')
        payload=bytearray()
        async for chunk in request.stream():
            if len(payload)+len(chunk)>2*1024*1024:raise HTTPException(413,'Plan exceeds size limit')
            payload.extend(chunk)
        def unique(pairs):
            result={}
            for k,v in pairs:
                if k in result:raise ValueError()
                result[k]=v
            return result
        def invalid(_):raise ValueError()
        try:body=json.loads(payload,object_pairs_hook=unique,parse_constant=invalid)
        except (ValueError,RecursionError):raise HTTPException(400,'Invalid plan JSON') from None
        if not isinstance(body,dict) or set(body)!={'confirm','source_grounding_reviewed','all_grounded_scene_changes_reviewed','center','cue_hash','art_revision','registry_sha256','planner_revision','decisions','old_plan_sha256'} or any(body[k] is not True for k in ('confirm','source_grounding_reviewed','all_grounded_scene_changes_reviewed')) or type(body['center']) is not int or not 1<=body['center']<=999999 or any(not isinstance(body[k],str) or not re.fullmatch('[0-9a-f]{%d}'%n,body[k]) for k,n in (('cue_hash',64),('art_revision',32),('registry_sha256',64),('old_plan_sha256',64))) or not isinstance(body['decisions'],list):raise HTTPException(400,'Exact old draft and full source grounding/scene review required')
        worker=getattr(reader.broker,'visual_worker',None)
        if worker is None:raise HTTPException(503,'Visual worker unavailable')
        try:return await run_in_threadpool(worker.inputs.supersede_owner_plan,chapter,version,body)
        except VisualInputIssue as exc:raise HTTPException(409,exc.code) from None
        except (ArtError,ArchiveError,ValueError,TypeError,KeyError,RecursionError):raise HTTPException(409,'Owner supersession rejected') from None
    @app.post('/api/recovery/batch-policy',status_code=202)
    async def authorize_batch_policy(request:Request):
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit batch confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm','quota_confirmed','center'} or body['confirm'] is not True or body['quota_confirmed'] is not True or type(body['center']) is not int or not 1<=body['center']<=999999:raise HTTPException(400,'Explicit fixed-window and free quota confirmation required')
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        return await run_in_threadpool(reader.broker.authorize_batch_recovery,body['center'],quota_confirmed=True)
    @app.get('/recovery/voice-review-299')
    def voice_review_299_page(request:Request):
        from html import escape
        csrf=escape(request.state.session['csrf'],quote=True)
        return HTMLResponse(f"<html><meta charset='utf-8'><title>Private 299 speaker review</title><link rel='stylesheet' href='/assets/recovery.css'><main class='recovery'><h1>Chapter 299 source-reviewed speaker decisions</h1><p>No provider request. Every uncertain cue remains held. Only complete source and cast review may queue speech, after chapter 298 is fully approved.</p><pre id='voice-context'>Reading exact context…</pre><form id='voice-review' data-csrf='{csrf}'><label>Reviewed decisions JSON (optional cast_scenes, no chapter text)<input id='voice-file' type='file' accept='application/json,.json' required></label><label><input id='voice-confirm' type='checkbox'> I reviewed each exact cue and the voice and cast evidence. No ambiguous cue is guessed.</label><button id='voice-validate' type='submit' disabled>Validate read-only</button></form><button id='voice-admit' disabled>Admit fully verified review and queue 299</button><pre id='voice-result' role='status'></pre></main><script src='/recovery/voice-review-299/script.js' defer></script></html>")
    @app.get('/recovery/voice-review-299/script.js')
    def voice_review_299_js():return Response(VOICE_REVIEW_299_JS,media_type='application/javascript')
    @app.get('/api/recovery/voice-review-299')
    def voice_review_299_context():return owner_voice_review_299(reader)
    @app.post('/api/recovery/voice-review-299/validate')
    @app.post('/api/recovery/voice-review-299/admit')
    async def voice_review_299_submit(request:Request):
        try:body=json.loads(await bounded_body(request,limit=262144))
        except (TypeError,ValueError,UnicodeError):raise HTTPException(400) from None
        return await run_in_threadpool(owner_voice_review_299,reader,body,admit=request.url.path.endswith('/admit'))
    @app.get('/api/recovery/voice-proof-298')
    def voice_proof_298():return prior_voice_proof_298(reader)
    @app.post('/api/render/{chapter}/rearm-speaker',status_code=202)
    async def rearm_speaker(chapter:int,request:Request):
        await confirm_provider_ready(request)
        if not 1<=chapter<=999999:raise HTTPException(400,'Invalid chapter')
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        return await run_in_threadpool(reader.broker.rearm_speaker,chapter,provider_ready=True)
    @app.post('/api/gpu/resume',status_code=202)
    async def resume_gpu(request:Request):
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'Explicit confirmation required') from None
        if not isinstance(body,dict) or set(body)!={'confirm'} or body['confirm'] is not True:raise HTTPException(400,'Explicit confirmation required')
        return await run_in_threadpool(reader.broker.resume_gpu)
    @app.post('/api/render/{chapter}/recover',status_code=202)
    def recover_render(chapter:int):
        if not 1<=chapter<=999999:raise HTTPException(400,'Invalid chapter')
        if not reader.broker:raise HTTPException(503,'Remote render worker not configured')
        try:return reader.broker.recover_stale(chapter)
        except RuntimeError as exc:raise HTTPException(409,str(exc)) from None
    @app.get('/api/source-index')
    def source_index():
        if not reader.broker:return {'chapters':[]}
        doc=reader.broker.source.get();return {'chapters':[{'chapter':int(n),'title':str(doc['raw'][n].get('title','Chapter '+n))[:200],'analyzed':n in doc['plans'],'rendered':False} for n in sorted(doc['raw'],key=int)]}
    @app.post('/api/progress')
    async def save(request:Request):
        try:
            data=json.loads(await bounded_body(request))
            if not isinstance(data,dict) or set(data)!={'chapter','version','seconds'} or type(data['chapter']) is not int:raise ValueError()
            return await run_in_threadpool(reader.store.save,data['chapter'],data['version'],data['seconds'])
        except (ValueError,TypeError,KeyError):raise HTTPException(400,'Invalid progress request') from None
    @app.api_route('/media/{chapter}/{version}/{name}',methods=['GET','HEAD'])
    def media(chapter:int,version:str,name:str,request:Request):
        if callable(getattr(reader,'progressive',None)):
            response=reader.progressive(chapter,version,name,request)
            if response is not None:return response
        path,lease=reader.lease(chapter,version,name)
        return LeasedResponse(path,lease=lease,media_type=MEDIA_TYPES[name])
    return app

def _secret_files():
    # Render secret-file permissions can differ by builder/runtime. Permit explicit secret ENV
    # values and materialize owner-only disposable files; never write project files or print values.
    variants={'MOUNT_HUA_DRIVE_OAUTH_FILE':'MOUNT_HUA_DRIVE_OAUTH_B64','MOUNT_HUA_ARCHIVE_KEY_FILE':'MOUNT_HUA_ARCHIVE_KEY_B64','MOUNT_HUA_SESSION_KEY_FILE':'MOUNT_HUA_SESSION_KEY_B64'}
    pending={name:os.environ[env] for name,env in variants.items() if not os.environ.get(name) and os.environ.get(env)}
    if not pending:return
    folder=Path(tempfile.mkdtemp(prefix='mount-hua-secrets-'))
    if os.name!='nt':os.chmod(folder,0o700)
    for name,value in pending.items():
        data=base64.b64decode(value,validate=True)
        if name=='MOUNT_HUA_DRIVE_OAUTH_FILE':
            if len(data)>65536:raise ValueError('invalid OAuth secret')
        else:
            if len(data)!=32:raise ValueError('invalid encryption or signing key')
            data=base64.b64encode(data)
        path=folder/name
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as f:f.write(data)
        os.environ[name]=str(path)

def configured_app():
    if os.environ.get('MOUNT_HUA_HOSTED_MODE')!='1':return create_app()
    try:
        _secret_files()
        config=Config(os.environ['MOUNT_HUA_HOSTED_ORIGIN'],os.environ['MOUNT_HUA_OWNER_PASSWORD_HASH'],base64.b64decode(Path(os.environ['MOUNT_HUA_SESSION_KEY_FILE']).read_bytes().strip(),validate=True))
        root=Path(os.environ.get('MOUNT_HUA_HOSTED_CACHE','/tmp/mount-hua-private-cache')).resolve();archive=PrivateArchive.from_env(root)
        if archive is None:raise ValueError('archive disabled')
        store=DurableCatalog(MetadataDrive(archive.backend),os.environ['MOUNT_HUA_CATALOG_ID'],os.environ['MOUNT_HUA_PROGRESS_ID'],archive.key)
        broker=None
        if os.environ.get("MOUNT_HUA_COLAB_CREDENTIAL_ENC") or os.environ.get("MOUNT_HUA_COLAB_CREDENTIAL_B64"):
            try:
                from hosted_render_jobs import configured_broker
                broker=configured_broker(archive,store)
            except (ArchiveError,RuntimeError,ValueError,KeyError,ImportError):broker=None
        theme=None
        if os.environ.get('MOUNT_HUA_THEME_ASSETS'):
            try:
                from hosted_theme import PrivateTheme
                theme=PrivateTheme(root/'.theme',archive.backend,archive.key,json.loads(os.environ['MOUNT_HUA_THEME_ASSETS']))
            except (ArchiveError,ValueError,TypeError,KeyError,OSError):theme=None
        art=None
        if os.environ.get('MOUNT_HUA_ART_CATALOG_ID'):
            try:
                from hosted_art_vault import ArtVault
                art=ArtVault(archive.backend,MetadataDrive(archive.backend),archive.key,os.environ['MOUNT_HUA_ART_CATALOG_ID'],root/'.art',focus=archive.center)
            except (ArchiveError,ValueError,TypeError,KeyError,OSError):art=None
        reader=Reader(archive,store,broker);reader.art_cache=art
        return create_app(config,reader,frontend=os.environ.get("MOUNT_HUA_FRONTEND_DIST"),theme=theme,art=art)
    except (ArchiveError,OSError,KeyError,ValueError,TypeError):return create_app()

app=configured_app()

if __name__=='__main__':
    import argparse,getpass
    p=argparse.ArgumentParser();p.add_argument('--password-hash',action='store_true');a=p.parse_args()
    if a.password_hash:
        password=getpass.getpass('Owner password: ')
        if password!=getpass.getpass('Confirm: '):raise SystemExit('Passwords do not match')
        print(hash_password(password))
