"""One temporary official Colab runtime; upload only fixed driver and approved visual inputs."""
import base64,json,uuid
from pathlib import Path
from urllib.parse import urlparse
import httpx
from hosted_colab_client import call,eligible_t4,create_runtime_rest
import hosted_colab_connection as conn
class RemoteVisualSession:
    def __init__(self,row):
        self.runtime='runtimes/audiostudio-visual-'+uuid.uuid4().hex[:12]
        self.session=None;self.attempted=False;self.created=False
    def proxy(self):
        with httpx.Client(timeout=25,trust_env=False,follow_redirects=False,headers={'Authorization':'Bearer '+conn._access(),'x-goog-user-project':conn.PROJECT}) as h:r=h.get(conn.API+self.runtime)
        if r.status_code!=200:raise RuntimeError('Visual runtime connection unavailable')
        info=r.json().get('connectionInfo',{});url=info.get('url','');p=urlparse(url);host=p.hostname or ''
        if p.scheme!='https' or p.username or p.password or not info.get('token') or not any(host==d or host.endswith('.'+d) for d in ('googleusercontent.com','google.com','googleapis.com','r.colab.dev')):raise RuntimeError('Unexpected visual runtime proxy')
        return url.rstrip('/'),{'X-Colab-Runtime-Proxy-Token':info['token']}
    def put(self,name,b):
        url,headers=self.proxy()
        with httpx.Client(timeout=120,trust_env=False,follow_redirects=False,headers=headers) as h:
            r=h.put(url+'/api/contents/content/'+name,json={'type':'file','format':'base64','content':base64.b64encode(b).decode()})
        if r.status_code not in (200,201):raise RuntimeError('Visual file upload failed')
    def get(self,name):
        url,headers=self.proxy();b=bytearray()
        with httpx.Client(timeout=120,trust_env=False,follow_redirects=False,headers=headers) as h:
            with h.stream('GET',url+'/files/content/'+name) as r:
                if r.status_code!=200:raise RuntimeError('Visual download failed')
                for chunk in r.iter_bytes():
                    b.extend(chunk)
                    if len(b)>64*1024*1024:raise RuntimeError('Visual download exceeds bound')
        return bytes(b)
    def execute(self,code,timeout=605):
        result=call('execute_code',{'session':self.session,'executionId':str(uuid.uuid4()),'code':code},timeout)
        if result.get('executionError') or 'MH_VISUAL_READY' not in json.dumps(result):raise RuntimeError('Visual remote execution did not complete')
    def start(self,refs):
        if not eligible_t4() or call('list_runtimes',{}).get('runtimes')!=[]:raise RuntimeError('Free idle visual GPU unavailable')
        self.attempted=True
        try:r=create_runtime_rest(self.runtime.split('/')[-1])
        except RuntimeError as exc:
            if str(exc).split(' ')[2:3] in (['RESOURCE_EXHAUSTED'],['PERMISSION_DENIED'],['INVALID_ARGUMENT'],['FAILED_PRECONDITION'],['UNAUTHENTICATED']):self.attempted=False
            raise
        if r.get('name')!=self.runtime:raise RuntimeError('Visual runtime identity mismatch')
        self.created=True
        self.session=call('create_session',{'parent':self.runtime,'sessionId':'visual-render'}).get('name')
        if self.session!=self.runtime+'/sessions/visual-render':raise RuntimeError('Visual session identity mismatch')
        self.put('mh_visual_probe.txt',b'probe')
        if self.get('mh_visual_probe.txt')!=b'probe':raise RuntimeError('Visual transport proof failed')
        self.put('mh_visual_driver.py',Path(__file__).with_name('hosted_colab_visual_driver.py').read_bytes())
        for k,b in refs.items():self.put('mh_ref_'+k+'.png',b)
        self.execute("import subprocess,sys\nsubprocess.check_call([sys.executable,'-m','pip','install','--quiet','diffusers==0.35.2','transformers==4.56.2','accelerate==1.10.1','safetensors==0.6.2','huggingface-hub==0.34.4'])\nsys.path.insert(0,'/content')\nfrom mh_visual_driver import render\nprint('MH_VISUAL_READY')")
    def render(self,request):
        self.put('mh_visual_request.json',json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode())
        self.execute("from pathlib import Path\nfrom mh_visual_driver import render\nrender(Path('/content/mh_visual_request.json'),Path('/content/mh_visual_result.zip'))\nprint('MH_VISUAL_READY')")
        return self.get('mh_visual_result.zip')
    def close(self):
        if not self.attempted:return True
        if not self.created:return False # ambiguous allocation must be reviewed, never blind retry
        try:
            if self.session==self.runtime+'/sessions/visual-render':
                try:call('delete_session',{'name':self.session})
                except Exception:pass
            call('delete_runtime',{'name':self.runtime,'allowMissing':True})
            rt=call('list_runtimes',{}).get('runtimes')
            return isinstance(rt,list) and not any(r.get('name')==self.runtime for r in rt)
        except Exception:return False
