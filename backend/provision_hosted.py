"""Explicit local provisioning/publishing utility. Never runs on import or in the hosted image."""
import argparse,base64,getpass,hashlib,json,os,re,secrets,stat,subprocess,tempfile,sys,warnings
from pathlib import Path
from services.private_archive import ArchiveError,ArchiveMissing,DriveBackend,PrivateArchive,DRIVE,SCOPE,_id,_version,atomic,load,validate,sha
from hosted_catalog import MetadataDrive,encode,decode,validate_catalog,validate_progress

FOLDER_MIME='application/vnd.google-apps.folder'
AUTH_URIS={'https://accounts.google.com/o/oauth2/auth','https://accounts.google.com/o/oauth2/v2/auth'}
TOKEN_URI='https://oauth2.googleapis.com/token'
STATE='provision-state.json'; CREDENTIAL='drive-oauth.json'; ARCHIVE_KEY='archive-key.b64';SESSION_KEY='session-key.b64';PASSWORD_HASH='owner-password.hash'
CONFIG='render-config.json'

class ProvisionError(RuntimeError):pass

def _reparse(path):
    if path.is_symlink():return True
    try:return bool(getattr(path.lstat(),'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0))
    except OSError:return False

def windows_acl_command(path,script):
    # PowerShell 7 parent sessions may pass incompatible PSModulePath values to Windows PowerShell.
    # Use the system executable and its own default module search path.
    exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    env={k:v for k,v in os.environ.items() if k.upper()!='PSMODULEPATH'}
    env['MH_PRIVATE_ACL_PATH']=str(path)
    return subprocess.run([str(exe),'-NoProfile','-NonInteractive','-Command',script],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)


def secure_root(path):
    path=Path(path).expanduser()
    if not path.is_absolute() or _reparse(path):raise ProvisionError('Choose a dedicated absolute, non-linked private state directory')
    root=path.resolve()
    if root==Path(root.anchor) or root==Path.home().resolve() or root.is_relative_to(Path(__file__).resolve().parents[1]) or any((p/'.git').exists() for p in (root,*root.parents)):
        raise ProvisionError('Private state must be outside every project checkout and use a dedicated directory')
    if root.exists() and not root.is_dir():raise ProvisionError('Private state path is not a directory')
    if root.exists() and any(root.iterdir()) and not (root/STATE).is_file():raise ProvisionError('Existing nonempty directory lacks the provisioning state marker; choose a new dedicated folder')
    root.mkdir(parents=True,exist_ok=True)
    if os.name=='nt':
        # A dedicated newly created/user-owned directory only. Replace inherited rules
        # with one explicit current-user SID ACE; files created inside inherit it.
        script=r'''
$ErrorActionPreference='Stop'
$p=$env:MH_PRIVATE_ACL_PATH
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
function Test-OwnerOnly($descriptor) {
    $rules=$descriptor.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
    if(-not $descriptor.AreAccessRulesProtected -or $descriptor.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value -or $rules.Count -ne 1){return $false}
    $rule=$rules[0]
    return (($rule.IdentityReference.Value -eq $sid.Value) -and ($rule.AccessControlType -eq 'Allow') -and ($rule.FileSystemRights -eq [Security.AccessControl.FileSystemRights]::FullControl) -and ($rule.InheritanceFlags -eq [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit') -and ($rule.PropagationFlags -eq 'None') -and (-not $rule.IsInherited))
}
$acl=Get-Acl -LiteralPath $p
if($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value){throw 'private state directory must be owned by current user'}
# Do not attempt to rewrite an already-correct ACL; Windows can require SeSecurityPrivilege on reapplication.
if(Test-OwnerOnly $acl){exit 0}
$acl.SetAccessRuleProtection($true,$false)
foreach($rule in @($acl.Access)){[void]$acl.RemoveAccessRuleAll($rule)}
$r=[Security.AccessControl.FileSystemAccessRule]::new($sid,[Security.AccessControl.FileSystemRights]::FullControl,[Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit',[Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow)
$acl.SetAccessRule($r);Set-Acl -LiteralPath $p -AclObject $acl
$verified=Get-Acl -LiteralPath $p
if(-not (Test-OwnerOnly $verified)){throw 'could not verify owner-only DACL'}
'''
        try:windows_acl_command(root,script)
        except (OSError,subprocess.SubprocessError):raise ProvisionError('Cannot establish and verify owner-only Windows ACL; no secrets written') from None
    else:
        if root.stat().st_uid!=os.getuid():raise ProvisionError('Private directory must be owned by the current user')
        os.chmod(root,0o700)
        if root.stat().st_mode&0o077:raise ProvisionError('Could not verify owner-only directory permissions')
    return root

def checked_file(root,name):
    p=root/name
    if p.exists() and (not p.is_file() or _reparse(p) or p.resolve().parent!=root):raise ProvisionError('Unsafe private state file')
    if p.exists() and os.name!='nt' and (p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o077):raise ProvisionError('Private state files must be owner-only')
    if p.exists() and os.name=='nt':
        script=r"$ErrorActionPreference='Stop'; $acl=Get-Acl -LiteralPath $env:MH_PRIVATE_ACL_PATH; $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User; if($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value){throw 'owner mismatch'}; if(@($acl.Access).Count -lt 1){throw 'missing ACL'}; foreach($r in $acl.Access){if($r.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value -or $r.AccessControlType -ne 'Allow'){throw 'ACL not owner-only'}}"
        try:windows_acl_command(p,script)
        except (OSError,subprocess.SubprocessError):raise ProvisionError('Cannot verify owner-only existing state file ACL; no overwrite') from None
    return p

def exclusive(path,data):
    if os.name=='nt':flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_BINARY
    else:flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(path,flags,0o600)
    with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())

def state_atomic(root,doc):
    path=checked_file(root,STATE);tmp=root/('.state-'+secrets.token_hex(16))
    exclusive(tmp,json.dumps(doc,separators=(',',':')).encode());os.replace(tmp,path)

def _key(root,name):
    path=checked_file(root,name)
    if not path.exists():exclusive(path,base64.b64encode(secrets.token_bytes(32)))
    try:key=base64.b64decode(path.read_bytes().strip(),validate=True)
    except (ValueError,OSError):raise ProvisionError('Existing key is invalid; refusing replacement') from None
    if len(key)!=32:raise ProvisionError('Existing key is not 256-bit; refusing replacement')
    return key

def _password_hash(root,prompt):
    path=checked_file(root,PASSWORD_HASH)
    if path.exists():
        # Preserve the pre-existing credential; validate format only.
        parts=path.read_text().strip().split('$')
        try:
            if len(parts)!=3 or parts[0]!='scrypt-v1' or len(_decode(parts[1]))<16 or len(_decode(parts[2]))!=32:raise ValueError()
        except (ValueError,TypeError):raise ProvisionError('Existing owner password hash invalid; refusing replacement') from None
        return
    password=prompt('Create strong owner password (at least 16 characters): ')
    if not isinstance(password,str) or not 16<=len(password)<=256 or len(set(password))<8:raise ProvisionError('Choose a longer, non-repeating password or passphrase')
    if password!=prompt('Confirm owner password: '):raise ProvisionError('Passwords do not match')
    salt=secrets.token_bytes(16);digest=hashlib.scrypt(password.encode(),salt=salt,n=2**15,r=8,p=1,dklen=32,maxmem=64*1024*1024)
    exclusive(path,('scrypt-v1$'+_encode(salt)+'$'+_encode(digest)).encode())

def _encode(data):return base64.urlsafe_b64encode(data).decode().rstrip('=')
def _decode(s):return base64.b64decode(s+'='*(-len(s)%4),altchars=b'-_',validate=True)

def credentials(root,client_file,flow_factory=None):
    path=checked_file(root,CREDENTIAL)
    if path.exists():
        info=load(path);_validate_credentials(info);return path
    if not client_file:raise ProvisionError('Provide official desktop OAuth client JSON from your own Google Cloud project; first-time manual browser consent required')
    client_path=Path(client_file).resolve()
    if any((parent/'.git').exists() for parent in (client_path.parent,*client_path.parents)):raise ProvisionError('Desktop OAuth client JSON must be outside project repositories')
    client=load(client_path);installed=client.get('installed') if isinstance(client,dict) else None
    if (not isinstance(installed,dict) or 'web' in client or installed.get('auth_uri') not in AUTH_URIS or installed.get('token_uri')!=TOKEN_URI
        or not isinstance(installed.get('client_id'),str) or not installed['client_id'].endswith('.apps.googleusercontent.com') or not installed.get('client_secret')):
        raise ProvisionError('Use an official desktop-app OAuth client with Google authorization/token endpoints')
    if flow_factory is None:
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow_factory=InstalledAppFlow.from_client_config
    flow=flow_factory(client,scopes=[SCOPE])
    # Installed-app loopback, random local port, real browser consent by the owner.
    credential=flow.run_local_server(host='127.0.0.1',port=0,open_browser=True,authorization_prompt_message='Continue in your browser and approve only the displayed per-file access.',success_message='Authorization complete. Return to the private provisioning terminal.',access_type='offline',prompt='consent',include_granted_scopes='false',timeout_seconds=300)
    scopes=credential.granted_scopes if credential.granted_scopes is not None else credential.scopes
    if set(scopes or [])!={SCOPE}:raise ProvisionError('Unexpected OAuth grants; credentials not saved')
    info=json.loads(credential.to_json());info['scopes']=[SCOPE];_validate_credentials(info)
    exclusive(path,json.dumps(info,separators=(',',':')).encode());return path

def _validate_credentials(info):
    if not isinstance(info,dict):raise ProvisionError('Invalid OAuth credential file')
    scopes=info.get('scopes',[])
    if isinstance(scopes,str):scopes=scopes.split()
    if set(scopes)!={SCOPE} or info.get('token_uri',TOKEN_URI)!=TOKEN_URI or not all(isinstance(info.get(k),str) and info[k] for k in ('refresh_token','client_id','client_secret')):
        raise ProvisionError('Credential must contain only drive.file grant and an offline refresh token; refusing broader or invalid access')

class GoogleProvisionAPI:
    """Uses official fixed endpoints only. Never lists files or changes sharing."""
    def __init__(self,credential_file):
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import AuthorizedSession
        info=load(credential_file);_validate_credentials(info)
        self.session=AuthorizedSession(Credentials.from_authorized_user_info(info,scopes=[SCOPE]))
        self.transport=DriveBackend(self.session,'unused-id') # request helper only before folder is created
    def reserve_folder_id(self):
        with self.transport._request('GET',DRIVE+'/generateIds',params={'count':1,'space':'drive','type':'files'}) as r:
            if r.status_code!=200:raise ProvisionError('Could not reserve private folder ID')
            try:return _id(r.json()['ids'][0])
            except (ValueError,KeyError,IndexError):raise ProvisionError('Invalid folder ID reservation') from None
    def backend(self,folder_id):return DriveBackend(self.session,folder_id)
    def verify_folder(self,folder_id):self.backend(folder_id).verify_folder()
    def ensure_folder(self,folder_id):
        try:self.verify_folder(folder_id);return
        except ArchiveMissing:pass
        data={'id':_id(folder_id),'name':'Mount Hua Private Archive','mimeType':FOLDER_MIME}
        with self.transport._request('POST',DRIVE,params={'fields':'id'},json=data) as r:
            if r.status_code not in (200,201,409):raise ProvisionError('Could not create owner-only folder')
        self.verify_folder(folder_id)


def read_state(root):
    path=checked_file(root,STATE)
    if not path.exists():
        doc={'schema':1};state_atomic(root,doc);return doc
    doc=load(path)
    if not isinstance(doc,dict) or doc.get('schema')!=1 or set(doc)-{'schema','folder_id','folder_reserved','catalog_id','progress_id','archive_key_hash','session_key_hash','password_hash_digest'}:
        raise ProvisionError('Unrecognized provisioning state; no changes made')
    for name in ('folder_id','catalog_id','progress_id'):
        if name in doc:_id(doc[name])
    ids=[doc.get(n) for n in ('folder_id','catalog_id','progress_id') if doc.get(n)]
    if ids and (not doc.get('archive_key_hash') or not doc.get('session_key_hash')):raise ProvisionError('Provisioned IDs lack key identity markers; restore original state instead of generating replacements')
    if len(set(ids))!=len(ids):raise ProvisionError('Folder and metadata IDs must be distinct')
    return doc

def local_secrets(root,prompt):
    state=read_state(root)
    # A lost key for existing encrypted objects must never be silently regenerated.
    for marker,name in [('archive_key_hash',ARCHIVE_KEY),('session_key_hash',SESSION_KEY)]:
        if marker in state and not checked_file(root,name).is_file():raise ProvisionError('Existing key file missing; restore its original backup instead of replacing it')
    archive=_key(root,ARCHIVE_KEY);session=_key(root,SESSION_KEY)
    if archive==session:raise ProvisionError('Archive and session keys must differ')
    for marker,key in [('archive_key_hash',archive),('session_key_hash',session)]:
        digest=hashlib.sha256(key).hexdigest()
        if marker in state and state[marker]!=digest:raise ProvisionError('Key differs from provisioning state; restore original backup')
        state[marker]=digest
    state_atomic(root,state)
    if state.get('password_hash_digest') and not checked_file(root,PASSWORD_HASH).is_file():raise ProvisionError('Existing owner password hash missing; restore original backup')
    _password_hash(root,prompt)
    digest=sha(checked_file(root,PASSWORD_HASH))
    if state.get('password_hash_digest') not in (None,digest):raise ProvisionError('Owner password hash differs from provisioning state')
    state['password_hash_digest']=digest;state_atomic(root,state)
    return state,archive,session

def _init_metadata(root,backend,state,key,kind):
    field=kind+'_id'
    if field not in state:
        candidate=_id(backend.reserve())
        if candidate in {state.get('folder_id'),state.get('progress_id'),state.get('catalog_id')}:raise ProvisionError('Metadata IDs must be distinct')
        state[field]=candidate;state_atomic(root,state)
    object_id=state[field]
    if object_id==state['folder_id'] or object_id==state.get('progress_id' if kind=='catalog' else 'catalog_id'):
        raise ProvisionError('Metadata IDs must be distinct')
    verifier=validate_catalog if kind=='catalog' else validate_progress
    empty={'schema':1,'chapters':{}} if kind=='catalog' else {'schema':1,'positions':{},'current':None}
    with tempfile.TemporaryDirectory(prefix='.provision-',dir=root) as temp:
        local=Path(temp)/'remote.enc'
        try:backend.get(object_id,local)
        except ArchiveMissing:
            initial=Path(temp)/'initial.enc';exclusive(initial,encode(kind,empty,key));backend.put(object_id,initial);backend.get(object_id,local)
        # On rerun, verify and retain an existing nonempty catalog/progress document.
        if local.stat().st_size>2*1024*1024+64:raise ProvisionError('Metadata object exceeds configured bound')
        verifier(decode(kind,local.read_bytes(),key))
    return object_id


def provision(root,api,existing_folder=None,prompt=getpass.getpass):
    """Requires explicit caller action. Reserve durable IDs before each creation."""
    state,key,_=local_secrets(root,prompt)
    if 'folder_id' in state:
        if existing_folder and existing_folder!=state['folder_id']:raise ProvisionError('Existing provisioning uses another folder; no replacement allowed')
        if state.get('folder_reserved') is True:api.ensure_folder(state['folder_id'])
        else:api.verify_folder(state['folder_id'])
    else:
        if existing_folder:
            try:api.verify_folder(_id(existing_folder));state['folder_id']=existing_folder;state['folder_reserved']=False
            except ArchiveMissing:pass # connector folder not visible under drive.file; create our own
        if 'folder_id' not in state:
            state['folder_id']=_id(api.reserve_folder_id());state['folder_reserved']=True;state_atomic(root,state);api.ensure_folder(state['folder_id'])
        state_atomic(root,state)
    backend=api.backend(state['folder_id'])
    for kind in ('catalog','progress'):_init_metadata(root,backend,state,key,kind)
    state_atomic(root,state)
    # Non-secret configuration pointer file; the actual secrets remain in separate owner-only files.
    info={'MOUNT_HUA_DRIVE_FOLDER_ID':state['folder_id'],'MOUNT_HUA_CATALOG_ID':state['catalog_id'],'MOUNT_HUA_PROGRESS_ID':state['progress_id'],
          'MOUNT_HUA_DRIVE_OAUTH_FILE':str(root/CREDENTIAL),'MOUNT_HUA_ARCHIVE_KEY_FILE':str(root/ARCHIVE_KEY),'MOUNT_HUA_SESSION_KEY_FILE':str(root/SESSION_KEY),'MOUNT_HUA_OWNER_PASSWORD_HASH_FILE':str(root/PASSWORD_HASH)}
    config=checked_file(root,CONFIG)
    if config.exists():
        if load(config)!=info:raise ProvisionError('Existing render configuration differs; refusing replacement')
    else:exclusive(config,json.dumps(info,separators=(',',':')).encode())
    return state


def publish_selected(root,api,archive_root,chapter_ids,confirm_rights=False,noncommercial=False,transport_factory=MetadataDrive):
    """Only user-selected, QA-verified private editions; no legacy chapter scanning."""
    if confirm_rights is not True or noncommercial is not True or not chapter_ids or len(set(chapter_ids))!=len(chapter_ids):raise ProvisionError('Explicit original/licensed/noncommercial confirmation and unique chapter IDs required')
    if any(type(ch) is not int or not 1<=ch<=999999 for ch in chapter_ids):raise ProvisionError('Invalid chapter selection')
    state=read_state(root)
    if not checked_file(root,ARCHIVE_KEY).is_file():raise ProvisionError('Original archive key must be restored; refusing replacement')
    key=_key(root,ARCHIVE_KEY)
    if not all(name in state for name in ('folder_id','catalog_id','progress_id')) or state.get('archive_key_hash')!=hashlib.sha256(key).hexdigest():raise ProvisionError('Provisioning incomplete; restore original keys and IDs')
    backend=api.backend(state['folder_id']);transport=transport_factory(backend)
    blob,etag=transport.read(state['catalog_id']);catalog=validate_catalog(decode('catalog',blob,key))
    archive_path=Path(archive_root).resolve()
    if archive_path.name!='audiostudio-private':raise ProvisionError('Provide only the private AudioStudio cache root, never a legacy chapter folder')
    archive=PrivateArchive(archive_path,backend,key);entries={}
    for ch in chapter_ids:
        pointer=load(archive.root/str(ch)/'current.json');v=_version(pointer.get('version'));folder=archive._folder(ch,v)
        if pointer.get('private') is not True or pointer.get('noncommercial') is not True:raise ProvisionError('Selected chapter is not an authorized private rendition')
        # Hydrate existing verified private object when needed; never synthesize or fetch a source novel.
        try:folder=archive.ensure(ch,v)
        except ArchiveMissing:raise ProvisionError('Selected chapter lacks a verified local or archived rendition') from None
        validate(folder,ch);manifest=load(folder/'manifest.json');duration=pointer.get('duration')
        qa=manifest.get('source_chunks')
        if (not isinstance(qa,list) or not qa or not all(isinstance(x,dict) and x.get('quality_report',{}).get('status')=='PASS_TECHNICAL' and x.get('quality_report',{}).get('issues')==[] for x in qa)
            or duration!=manifest.get('duration')):raise ProvisionError('Selected chapter lacks completed technical audio QA')
        old=catalog['chapters'].get(str(ch))
        if old is not None and old['version']!=v:raise ProvisionError('Existing published rendition differs; explicit revision review required')
        entries[ch]=(v,folder,manifest,duration)
    # Archive only after every selected entry has passed validation. No content is taken from unrelated chapters.
    revised={'schema':1,'chapters':dict(catalog['chapters'])}
    for ch,(v,folder,manifest,duration) in entries.items():
        rec=archive.archive(ch,v)
        # A preexisting local index may refer to another folder or encryption key. Read back
        # against the newly selected same-app private folder before publishing any pointer.
        with tempfile.TemporaryDirectory(prefix='.publish-verification-',dir=root) as temp:
            mirror=PrivateArchive(Path(temp),backend,key);atomic(mirror._record(ch,v),rec)
            restored=mirror.ensure(ch,v)
            if validate(restored,ch)!=rec['manifest_hash']:raise ProvisionError('Verified archive readback differs')
        row={'title':'Chapter '+str(ch),'version':v,'duration':duration,'archive':{k:rec[k] for k in ('id','manifest_hash','cipher_hash','state')},'source_text_authorized':manifest.get('source_text_authorized') is True}
        old=revised['chapters'].get(str(ch))
        if old is not None and old!=row:raise ProvisionError('Published record changed for immutable rendition')
        revised['chapters'][str(ch)]=row
    if revised!=catalog:
        transport.replace(state['catalog_id'],encode('catalog',validate_catalog(revised),key),etag)
        actual,_=transport.read(state['catalog_id'])
        if validate_catalog(decode('catalog',actual,key))!=revised:raise ProvisionError('Published private catalog revision could not be verified')
    return len(entries)


def secure_password_prompt(message):
    if not sys.stdin.isatty() or not sys.stderr.isatty():raise ProvisionError('Use an interactive local terminal for hidden owner password entry')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:
            if sys.version_info >= (3,14):return getpass.getpass(message,echo_char='*')
            return getpass.getpass(message)
        except getpass.GetPassWarning:raise ProvisionError('Secure hidden password entry unavailable; no password accepted') from None

def main():
    parser=argparse.ArgumentParser(description='Private Mount Hua setup; no secrets printed. Explicit manual OAuth/Drive operations.')
    default=Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local/share')))/'MountHuaPrivate'/'HostedProvision'
    parser.add_argument('--state-dir',default=str(default));sub=parser.add_subparsers(dest='command',required=True)
    init=sub.add_parser('provision');init.add_argument('--client-json');init.add_argument('--folder-id');init.add_argument('--confirm-oauth-policy',action='store_true',help='Use only after you have reviewed and accepted applicable Google OAuth User Data Policy')
    pub=sub.add_parser('publish');pub.add_argument('--archive-root',required=True);pub.add_argument('--chapter',type=int,action='append',required=True);pub.add_argument('--confirm-authorized-original-or-licensed',action='store_true');pub.add_argument('--noncommercial',action='store_true')
    args=parser.parse_args()
    try:
        if args.command=='provision' and not args.confirm_oauth_policy:raise ProvisionError('OAuth User Data Policy approval required before actual provisioning')
        root=secure_root(Path(args.state_dir));read_state(root)
        if args.command=='provision':
            # Create local state/owner password before opening any consent browser; re-run preserves them.
            local_secrets(root,secure_password_prompt)
            credential=credentials(root,args.client_json);api=GoogleProvisionAPI(credential);provision(root,api,args.folder_id,secure_password_prompt)
            print('Private provisioning verified. Owner-only configuration files saved; no secrets displayed.')
        else:
            if not args.confirm_authorized_original_or_licensed or not args.noncommercial:raise ProvisionError('Explicit selected source rights and noncommercial confirmation required')
            credential=checked_file(root,CREDENTIAL)
            if not credential.is_file():raise ProvisionError('Complete private provisioning before publishing')
            count=publish_selected(root,GoogleProvisionAPI(credential),args.archive_root,args.chapter,True,True)
            print(f'Verified private catalog publication completed for {count} selected chapter(s).')
    except (ArchiveError,ProvisionError) as exc:
        raise SystemExit(str(exc)) from None
    except (Exception,KeyboardInterrupt):
        # Do not print raw provider exceptions, authorization responses, opaque IDs or secret file contents.
        raise SystemExit('Private operation stopped safely. Review the setup instructions and existing state; no secret displayed.') from None

if __name__=='__main__':main()