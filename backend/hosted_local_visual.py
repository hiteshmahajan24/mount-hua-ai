"""Opt-in Windows pull worker. No public endpoint, no cloud GPU, no implicit secret transfer."""
import argparse,contextlib,hashlib,hmac,json,os,re,shutil,stat,subprocess,sys,time,uuid,tempfile
from pathlib import Path
from hosted_story_art import ArtError
from hosted_visual_worker import ApprovedInputs,CandidateStore,canonical,cipher,uncipher,digest,verify_bundle,revision
from services.private_archive import ArchiveError,atomic,PrivateArchive
from hosted_colab_usage_hold import local_fallback_allowed

MIN_DISK=45*1024**3
MIN_RAM_KIB=12*1024**2
ROOT_NAME='MountHuaLocalVisualCache'
MARKER='worker-session.json'

def safe_path(p):
    return not p.is_symlink() and not getattr(p,'is_junction',lambda:False)() and not (getattr(p.lstat(),'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0))

def private_windows_acl(p,*,protected=True):
    if os.name!='nt' or not p.exists() or not safe_path(p):return False
    script="""$ErrorActionPreference='Stop';$p=$env:MH_ACL_PATH;$id=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;$a=Get-Acl -LiteralPath $p;$owner=$a.GetOwner([Security.Principal.SecurityIdentifier]).Value;$rules=@($a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]));if($owner -eq $id -and ($env:MH_REQUIRE_PROTECTED -eq '0' -or $a.AreAccessRulesProtected) -and $rules.Count -eq 1 -and $rules[0].IdentityReference.Value -eq $id -and $rules[0].AccessControlType -eq 'Allow' -and (($rules[0].FileSystemRights -band [Security.AccessControl.FileSystemRights]::FullControl) -eq [Security.AccessControl.FileSystemRights]::FullControl) -and ((-not (Test-Path -LiteralPath $p -PathType Container)) -or (($rules[0].InheritanceFlags -band [Security.AccessControl.InheritanceFlags]::ContainerInherit) -and ($rules[0].InheritanceFlags -band [Security.AccessControl.InheritanceFlags]::ObjectInherit)))){Write-Output 'OK'}"""
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],env={**{k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','PATH','COMSPEC','TEMP','TMP')},'MH_ACL_PATH':str(p),'MH_REQUIRE_PROTECTED':'1' if protected else '0'},capture_output=True,text=True,timeout=20,check=False)
        return result.returncode==0 and result.stdout.strip()=='OK'
    except (OSError,subprocess.SubprocessError):return False

def verified_gpu(root,*,initial=True):
    if shutil.disk_usage(root).free<(MIN_DISK if initial else 5*1024**3):return False
    try:
        ram=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',"[int64](Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','PATH','COMSPEC','TEMP','TMP')},capture_output=True,text=True,timeout=15,check=True)
        if int(ram.stdout.strip())<MIN_RAM_KIB:return False
    except (OSError,ValueError,subprocess.SubprocessError):return False
    try:
        r=subprocess.run(['nvidia-smi','--query-gpu=index,name,memory.total,memory.free','--format=csv,noheader,nounits'],env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','PATH','COMSPEC','TEMP','TMP')},capture_output=True,text=True,timeout=15,check=True)
        rows=[v.strip().split(',') for v in r.stdout.splitlines() if v.strip()]
        return len(rows)==1 and rows[0][0].strip()=='0' and 'RTX 3050' in rows[0][1] and int(rows[0][2])>=5500 and int(rows[0][3])>=4500
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):return False

class Cache:
    """Only signed direct session folders are worker-created; stale active subprocesses fail closed."""
    def __init__(self,root,key):self.root=Path(root).resolve();self.key=key
    def _sign(self,body):return hmac.new(self.key,canonical(body),hashlib.sha256).hexdigest()
    def verify(self,p):
        if p.parent!=self.root or not re.fullmatch('(?:session|input)-[0-9a-f]{32}',p.name) or not p.is_dir() or not safe_path(p):raise ArtError('Invalid local cache session')
        if os.name=='nt' and not private_windows_acl(p,protected=False):raise ArtError('Local cache ACL changed')
        marker=p/MARKER
        if not marker.is_file() or not safe_path(marker) or marker.stat().st_size>4096:raise ArtError('Missing local cache marker')
        doc=json.loads(marker.read_text(encoding='utf-8'));body=doc.get('body')
        if not isinstance(body,dict) or body.get('session')!=p.name or not hmac.compare_digest(self._sign(body),str(doc.get('mac',''))):raise ArtError('Unsigned local cache marker')
        return body
    def write(self,p,body):atomic(p/MARKER,{'body':body,'mac':self._sign(body)})
    def create(self,row,*,input_only=False):
        p=self.root/(('input-' if input_only else 'session-')+uuid.uuid4().hex);p.mkdir(exist_ok=False)
        if os.name=='nt' and not private_windows_acl(p,protected=False):
            p.rmdir();raise ArtError('Owner-only inherited local cache ACL not verified')
        body={'session':p.name,'job':row['job'],'chapter':row['chapter'],'version':row['version'],'claim':row['claim'],'worker_id':row['worker_id'],'active_child':False,'clean':input_only};self.write(p,body);return p
    def flag(self,p,**changes):
        body=self.verify(p);body.update(changes);self.write(p,body)
    def cleanup(self,p):
        body=self.verify(p)
        if body['active_child'] or not body['clean'] or (p/'pending.enc').exists() or (p/'pending.json').exists() or (p/'candidate.zip').exists():raise ArtError('Local results or subprocess may still be active')
        for child in p.rglob('*'):
            if not safe_path(child) or not child.resolve().is_relative_to(p):raise ArtError('Refusing cache cleanup through a reparse point')
        shutil.rmtree(p)
    def sweep(self,exclude=None):
        for p in list(self.root.glob('session-*'))+list(self.root.glob('input-*')):
            if p==exclude:continue
            try:
                if self.verify(p).get('clean'):self.cleanup(p)
            except (ArtError,OSError,ValueError):pass

@contextlib.contextmanager
def exclusive(root):
    """OS-owned process lock; no process can steal a live local worker claim."""
    if os.name!='nt':raise ArtError('Local worker requires Windows')
    import msvcrt
    p=root/'worker.lock'
    if p.exists() and not safe_path(p):raise ArtError('Unsafe local lock')
    with p.open('r+b' if p.exists() else 'x+b') as f:
        if f.seek(0,os.SEEK_END)==0:f.write(b'0');f.flush()
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ArtError('Local visual worker already running') from None
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

class LocalSession:
    def __init__(self,cache,folder):self.cache=cache;self.folder=folder;self.py=folder/'venv'/'Scripts'/'python.exe'
    def environment(self):
        env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','PATH','COMSPEC','PATHEXT','NUMBER_OF_PROCESSORS')}
        for k in ('TEMP','TMP','TMPDIR','HF_HOME','XDG_CACHE_HOME','TORCH_HOME','PIP_CACHE_DIR','USERPROFILE','HOME','APPDATA','LOCALAPPDATA'):
            p=self.folder/('env-'+k.lower());p.mkdir(exist_ok=True);env[k]=str(p)
        env.update(HF_HUB_DISABLE_IMPLICIT_TOKEN='1',HF_HUB_DISABLE_TELEMETRY='1',PIP_CONFIG_FILE=os.devnull,PIP_DISABLE_PIP_VERSION_CHECK='1',CUDA_VISIBLE_DEVICES='0');return env
    def run(self,args,timeout):
        self.cache.flag(self.folder,active_child=True)
        # run waits for its own direct process, and on timeout kills that process. If the
        # parent dies mid-command the signed active flag stays set and recovery stops.
        try:subprocess.run(args,cwd=self.folder,env=self.environment(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=timeout,check=True)
        except subprocess.CalledProcessError:
            self.cache.flag(self.folder,active_child=False);raise ArtError('Local subprocess exited unsuccessfully') from None
        except BaseException:raise ArtError('Local subprocess requires verified cleanup') from None
        else:self.cache.flag(self.folder,active_child=False)
    def setup(self,refs):
        if not self.py.is_file():
            self.run([os.environ['MOUNT_HUA_LOCAL_PYTHON'],'-m','venv',str(self.folder/'venv')],180)
            self.run([str(self.py),'-m','pip','install','--index-url','https://download.pytorch.org/whl/cu126','torch==2.8.0'],1800)
            self.run([str(self.py),'-m','pip','install','--index-url','https://pypi.org/simple','diffusers==0.35.2','transformers==4.56.2','accelerate==1.10.1','safetensors==0.6.2','huggingface-hub==0.34.4','Pillow==12.0.0'],1800)
        refdir=self.folder/'refs';refdir.mkdir(exist_ok=True)
        for k,b in refs.items():
            if not re.fullmatch('[a-z0-9_-]{1,48}',k):raise ArtError('Invalid local reference identifier')
            (refdir/(k+'.png')).write_bytes(b)
    def render(self,request):
        p=self.folder/'request.json';p.write_bytes(canonical(request));o=self.folder/'candidate.zip'
        self.run([str(self.py),str(Path(__file__).with_name('hosted_local_visual_driver.py').resolve()),str(p),str(o),str(self.folder/'refs')],3600)
        if o.stat().st_size>64*1024*1024:raise ArtError('Local candidate exceeds bound')
        return o.read_bytes()

class LocalWorker:
    def __init__(self,queue,inputs,storage,cache,model,worker_id,session_factory=LocalSession,resource_check=lambda initial=True:True,input_folder=None):self.queue=queue;self.inputs=inputs;self.storage=storage;self.cache=cache;self.model=model;self.worker_id=worker_id;self.session_factory=session_factory;self.resource_check=resource_check;self.input_folder=input_folder
    def _request(self,row,scenes):
        start=row['done'];return {'model':self.model,'execution':'local_rtx3050','start':start,'end':start+1,'scenes':scenes[start:start+1]}
    def _save_candidate(self,row,folder,request,blob,plan_hash):
        measurement=verify_bundle(blob,request);pending=folder/'pending.enc';journal=folder/'pending.json'
        if journal.is_file():
            receipt=json.loads(journal.read_text(encoding='utf-8'))
            if receipt['start']!=request['start'] or receipt['end']!=request['end'] or receipt['plan_hash']!=plan_hash or receipt['request_hash']!=digest(canonical(request)) or receipt['sha256']!=digest(blob) or receipt['bytes']!=len(blob):raise ArtError('Pending local receipt identity mismatch')
            if uncipher(self.storage.key,self.storage.domain(row,receipt),pending.read_bytes())!=blob:raise ArtError('Pending local ciphertext mismatch')
        else:
            receipt={'id':self.storage.backend.reserve(),'sha256':digest(blob),'bytes':len(blob),'start':request['start'],'end':request['end'],'plan_hash':plan_hash,'request_hash':digest(canonical(request)),'measurements':measurement}
            pending.write_bytes(cipher(self.storage.key,self.storage.domain(row,receipt),blob));atomic(journal,receipt)
        self.storage.backend.put(receipt['id'],pending)
        if self.storage.read(row,receipt)!=blob:raise ArtError('Local candidate readback mismatch')
        row=self.queue.record_batch(row,receipt)
        self._clear_batch(folder);return row
    @staticmethod
    def _clear_batch(folder):
        for name in ('candidate.zip','pending.enc','pending.json','request.json'):(folder/name).unlink(missing_ok=True)
    def _recover(self,folder):
        body=self.cache.verify(folder)
        if body.get('active_child'):raise ArtError('Interrupted local subprocess cleanup unverified')
        if body.get('worker_id')!=self.worker_id:raise ArtError('Local worker identity mismatch')
        doc,_=self.queue.ledger.read();row=doc.get('art_jobs',{}).get(f"{body['chapter']}:{body['version']}")
        if not row or row['job']!=body['job']:raise ArtError('Local recovery job changed')
        journal=folder/'pending.json';candidate=folder/'candidate.zip';pending=folder/'pending.enc';request_path=folder/'request.json'
        if journal.is_file():
            receipt=json.loads(journal.read_text(encoding='utf-8'))
            if receipt in row.get('candidate_batches',[]):
                self.storage.read(row,receipt);self._clear_batch(folder)
        if row.get('claim')!=body['claim'] or row.get('state')!='running' or row.get('compute')!='local_rtx3050':
            if candidate.exists() or pending.exists() or journal.exists():raise ArtError('Pending local output belongs to changed job')
            self.cache.flag(folder,clean=True);self.cache.cleanup(folder);return
        if candidate.exists() or journal.exists() or pending.exists():
            scenes,refs,plan_hash,timings=self.inputs.prepare(row);plan_hash=digest(canonical({'inputs':plan_hash,'model':self.model}));expected=self._request(row,scenes)
            if not request_path.is_file() or json.loads(request_path.read_text(encoding='utf-8'))!=expected:raise ArtError('Pending local request changed')
            if candidate.is_file():blob=candidate.read_bytes()
            elif journal.is_file() and pending.is_file():
                receipt=json.loads(journal.read_text(encoding='utf-8'));blob=uncipher(self.storage.key,self.storage.domain(row,receipt),pending.read_bytes())
            else:raise ArtError('Incomplete local pending batch')
            if len(blob)>64*1024*1024:raise ArtError('Local pending batch exceeds bound')
            row=self._save_candidate(row,folder,expected,blob,plan_hash)
        # Restart only from durable verified partial results, releasing the local
        # claim after all pending objects are readback-verified. This doesn't clear cloud hold.
        if row['done']==row['total']:self.queue.finish_candidates(row,runtime_released=True)
        else:self.queue.release(row,runtime_released=True)
        self.cache.flag(folder,clean=True);self.cache.cleanup(folder)
    def run_one(self):
        self.cache.sweep(exclude=self.input_folder)
        for folder in self.cache.root.glob('session-*'):
            try:body=self.cache.verify(folder)
            except (ArtError,ValueError,OSError):continue
            if not body.get('clean'):self._recover(folder)
        for row in self.queue.pending(local=True):
            if not self.resource_check(True):return False
            try:scenes,refs,plan_hash,timings=self.inputs.prepare(row)
            except Exception:continue
            plan_hash=digest(canonical({'inputs':plan_hash,'model':self.model}))
            if row.get('candidate_plan_hash',plan_hash)!=plan_hash:continue
            row=self.queue.bind_semantic(row,timings) if not row.get('semantic_bound') else row
            if not row:continue
            if not self.resource_check(True):return False
            row=self.queue.claim_local(job=row['job'],worker_id=self.worker_id,owner_opt_in=True,resources_verified=True)
            if not row:return False
            folder=None
            try:
                folder=self.cache.create(row);session=self.session_factory(self.cache,folder)
                covered=0
                for receipt in row.get('candidate_batches',[]):
                    if receipt['start']!=covered or receipt['plan_hash']!=plan_hash:raise ArtError('Candidate resume coverage conflict')
                    self.storage.read(row,receipt);covered=receipt['end']
                if covered!=row['done']:raise ArtError('Unverified prior candidate checkpoint')
                if row['done']<row['total'] and self.queue.local_can_continue(row):session.setup(refs)
                while row['done']<row['total'] and self.queue.local_can_continue(row) and self.resource_check(False):
                    request=self._request(row,scenes);blob=session.render(request);row=self._save_candidate(row,folder,request,blob,plan_hash)
                if row['done']==row['total']:self.queue.finish_candidates(row,runtime_released=True)
                else:self.queue.release(row,runtime_released=True)
                self.cache.flag(folder,clean=True);self.cache.cleanup(folder);return True
            except BaseException:
                if folder is None:self.queue.release(row,runtime_released=True,failed=True)
                elif not self.cache.verify(folder).get('active_child') and not any((folder/n).exists() for n in ('candidate.zip','pending.enc','pending.json')):
                    self.queue.release(row,runtime_released=True,failed=True);self.cache.flag(folder,clean=True);self.cache.cleanup(folder)
                # Otherwise preserve signed journal; next startup re-verifies exact
                # upload/ledger before any new work. Active child remains held.
                raise
        return False

def local_root():
    if os.name!='nt' or os.getenv('MOUNT_HUA_LOCAL_VISUAL_WORKER')!='1':raise ArtError('Local GPU worker not enabled on Windows')
    root=Path('H:/'+ROOT_NAME)
    if not root.is_dir() or root.resolve()!=root.absolute() or not private_windows_acl(root):raise ArtError('Dedicated H: owner-only cache is not provisioned')
    return root

@contextlib.contextmanager
def configured_local(root):
    for name in ('MOUNT_HUA_DRIVE_OAUTH_FILE','MOUNT_HUA_ARCHIVE_KEY_FILE'):
        path=Path(os.environ.get(name,''))
        if not path.is_file() or not private_windows_acl(path):raise ArtError('Existing private local authorization unavailable')
    python=Path(os.environ.get('MOUNT_HUA_LOCAL_PYTHON',''))
    if not python.is_file() or not safe_path(python) or python.resolve().drive.upper()!='H:' or python.resolve().is_relative_to(root):raise ArtError('Approved portable H: Python 3.12 required')
    try:
        version=subprocess.run([str(python),'-I','--version'],capture_output=True,text=True,check=True,timeout=15).stdout.strip()
        if not re.fullmatch(r'Python 3\.12\.\d+',version):raise ArtError('Approved portable Python 3.12 required')
    except (OSError,subprocess.SubprocessError):raise ArtError('Approved portable Python unavailable') from None
    from hosted_catalog import DurableCatalog,MetadataDrive
    from hosted_render_jobs import JobLedger
    from hosted_art_queue import ArtQueue
    import base64
    key=base64.b64decode(Path(os.environ['MOUNT_HUA_ARCHIVE_KEY_FILE']).read_bytes().strip(),validate=True)
    cache=Cache(root,key);worker_id=hmac.new(key,str(root.resolve()).encode(),hashlib.sha256).hexdigest()[:32]
    scratch=cache.create({'job':'input','chapter':0,'version':'input','claim':'input','worker_id':worker_id},input_only=True)
    try:
        archive=PrivateArchive.from_env(scratch)
        if archive is None:raise ArtError('Private archive disabled')
        archive.backend.verify_folder();meta=MetadataDrive(archive.backend);ledger=JobLedger(meta,archive.key,os.environ['MOUNT_HUA_RENDER_JOBS_ID']);store=DurableCatalog(meta,os.environ['MOUNT_HUA_CATALOG_ID'],os.environ['MOUNT_HUA_PROGRESS_ID'],archive.key);queue=ArtQueue(ledger,store)
        model={'base_revision':os.getenv('MOUNT_HUA_VISUAL_MODEL_REVISION',''),'adapter_revision':os.getenv('MOUNT_HUA_VISUAL_ADAPTER_REVISION','')}
        if not all(revision(v) for v in model.values()):raise ArtError('Pinned official visual model revisions required')
        inputs=ApprovedInputs(meta,archive.backend,archive.key,os.environ['MOUNT_HUA_VISUAL_INPUTS_ID'],archive,store,planner=None,queue=None)
        # New sessions require full initial preflight; batches check free RAM/VRAM
        # as well as remaining disk instead of repeating the initial full reserve.
        def resources(initial=True):return verified_gpu(root,initial=initial)
        yield LocalWorker(queue,inputs,CandidateStore(archive.backend,archive.key),cache,model,worker_id,resource_check=resources,input_folder=scratch)
    finally:cache.cleanup(scratch)

def main():
    p=argparse.ArgumentParser();p.add_argument('--once',action='store_true',required=True);p.parse_args()
    try:
        root=local_root()
        with exclusive(root):
            with configured_local(root) as worker:worked=worker.run_one()
        print('local_worker_checkpointed' if worked else 'local_worker_idle')
    except Exception:print('local_worker_blocked');return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
