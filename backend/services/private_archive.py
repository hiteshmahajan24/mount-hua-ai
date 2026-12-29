"""Opt-in private Drive archive and chapter-window cache. No sharing or user-wide listing."""
import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.exceptions import InvalidTag

MEDIA = {"audio.mp3", "timestamps.json", "captions.srt", "manifest.json"}
SOURCE = "source.txt"
MAX_BUNDLE = 512 * 1024 * 1024
SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
MAGIC = b"MHARC1"
CACHE_BEHIND=1
CACHE_FORWARD=3
WORK_FORWARD=7
MAX_CHAPTER=999999

class ArchiveError(RuntimeError): pass
class ArchiveMissing(ArchiveError): pass


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,256}",value):
        raise ArchiveError("Invalid archive object identifier")
    return value


def _version(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{32}",value):
        raise ArchiveError("Invalid chapter version")
    return value


def _chapter(value):
    if isinstance(value,bool) or not isinstance(value,int) or value<=0: raise ArchiveError("Invalid chapter")
    return value


def chapter_window(center):
    center=_chapter(center)
    if center>MAX_CHAPTER:raise ArchiveError("Invalid chapter")
    return range(max(1,center-CACHE_BEHIND),min(MAX_CHAPTER,center+CACHE_FORWARD)+1)

def work_lookahead():
    # Production stays at seven unless the owner later explicitly changes this config to twelve.
    return 12 if os.environ.get("MOUNT_HUA_LOOKAHEAD_CHAPTERS",str(WORK_FORWARD))=="12" else WORK_FORWARD

def generation_window(center):
    center=_chapter(center)
    if center>MAX_CHAPTER:raise ArchiveError("Invalid chapter")
    return range(center,min(MAX_CHAPTER,center+work_lookahead())+1)

def status_window(center):
    # Status includes the one retained previous chapter and all pre-generation targets.
    return range(max(1,center-CACHE_BEHIND),generation_window(center).stop)

def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()


def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name("."+path.name+"-"+uuid.uuid4().hex)
    with tmp.open("x",encoding="utf-8") as f:
        json.dump(data,f,separators=(",",":"));f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)


def load(path):
    try:return json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):raise ArchiveError("Private archive metadata invalid") from None


def validate(folder,chapter):
    if folder.is_symlink() or not folder.is_dir():raise ArchiveMissing("Cache version absent")
    if any(not (folder/n).is_file() or (folder/n).is_symlink() for n in MEDIA):raise ArchiveError("Incomplete private cache")
    manifest=load(folder/"manifest.json")
    if not isinstance(manifest,dict) or manifest.get("chapter")!=chapter or manifest.get("private") is not True or manifest.get("noncommercial") is not True:
        raise ArchiveError("Private manifest does not match authorized chapter")
    files=manifest.get("files",{})
    expected=MEDIA-{"manifest.json"}
    if manifest.get("source_text_authorized") is True:expected=expected|{SOURCE}
    if not isinstance(files,dict) or set(files)!=expected:raise ArchiveError("Unexpected private media manifest")
    if {p.name for p in folder.iterdir()} != expected|{"manifest.json"}:raise ArchiveError("Unlisted private artifact")
    if any(not (folder/n).is_file() or (folder/n).is_symlink() for n in expected):raise ArchiveError("Unsafe private artifact")
    total=(folder/"manifest.json").stat().st_size
    for name,meta in files.items():
        path=folder/name;size=path.stat().st_size;total+=size
        if not isinstance(meta,dict) or meta.get("bytes")!=size or meta.get("sha256")!=sha(path):raise ArchiveError("Cached media hash mismatch")
    if total>MAX_BUNDLE:raise ArchiveError("Chapter exceeds configured archive bound")
    return sha(folder/"manifest.json")


class DriveBackend:
    """Authorized user session; drive.file only. Generated object IDs avoid duplicate uploads."""
    def __init__(self,session,folder_id):self.session=session;self.folder_id=_id(folder_id)

    @classmethod
    def configured(cls,credential_file,folder_id):
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import AuthorizedSession
        info=load(Path(credential_file))
        scopes=info.get("scopes",[])
        if isinstance(scopes,str):scopes=scopes.split()
        if set(scopes)!={SCOPE} or info.get("token_uri","https://oauth2.googleapis.com/token")!="https://oauth2.googleapis.com/token":
            raise ArchiveError("Drive credentials must grant only drive.file using Google's token endpoint")
        try:credentials=Credentials.from_authorized_user_info(info,scopes=[SCOPE]);return cls(AuthorizedSession(credentials),folder_id)
        except (ValueError,KeyError):raise ArchiveError("Drive authorization unavailable") from None

    def _request(self,method,url,**kwargs):
        try:return self.session.request(method,url,timeout=(15,120),allow_redirects=False,**kwargs)
        except Exception:raise ArchiveError("Private Drive connection unavailable") from None

    def _metadata(self,object_id):
        fields="id,mimeType,trashed,ownedByMe,parents,permissions(type,role,deleted)"
        with self._request("GET",DRIVE+"/"+_id(object_id),params={"fields":fields}) as r:
            if r.status_code==404:raise ArchiveMissing("Authorized archive object not found")
            if r.status_code!=200:raise ArchiveError("Drive object permissions unavailable")
            try:return r.json()
            except (ValueError,TypeError):raise ArchiveError("Invalid Drive metadata") from None

    @staticmethod
    def _private(meta):
        permissions=meta.get("permissions") if isinstance(meta,dict) else None
        return (isinstance(permissions,list) and bool(permissions) and meta.get("ownedByMe") is True
                and meta.get("trashed") is False and all(isinstance(p,dict) and p.get("type")=="user"
                and p.get("role")=="owner" and p.get("deleted") is not True for p in permissions))

    def verify_folder(self):
        meta=self._metadata(self.folder_id)
        if not self._private(meta) or meta.get("id")!=self.folder_id or meta.get("mimeType")!="application/vnd.google-apps.folder":
            raise ArchiveError("Drive archive folder must be an authorized, owner-only folder")

    def verify_object(self,object_id):
        meta=self._metadata(object_id)
        if (not self._private(meta) or meta.get("id")!=object_id or meta.get("parents")!=[self.folder_id]
            or meta.get("mimeType")!="application/octet-stream"):
            raise ArchiveError("Drive archive does not belong to the selected owner-only folder")

    def reserve(self):
        self.verify_folder()
        with self._request("GET",DRIVE+"/generateIds",params={"count":1,"space":"drive","type":"files"}) as r:
            if r.status_code!=200:raise ArchiveError("Drive cannot reserve archive ID")
            try:return _id(r.json()["ids"][0])
            except (ValueError,KeyError,IndexError):raise ArchiveError("Invalid Drive archive ID response") from None

    def put(self,object_id,path):
        object_id=_id(object_id)
        self.verify_folder()
        # Existing generated ID means a previous upload may have succeeded. Never overwrite it.
        try:self.verify_object(object_id);return
        except ArchiveMissing:pass
        metadata={"id":object_id,"name":"mount-hua-vault-"+uuid.uuid4().hex+".enc","mimeType":"application/octet-stream","parents":[self.folder_id]}
        size=path.stat().st_size
        with self._request("POST",UPLOAD,params={"uploadType":"resumable"},json=metadata,headers={"X-Upload-Content-Type":"application/octet-stream","X-Upload-Content-Length":str(size)}) as r:
            if r.status_code==409:return
            if r.status_code not in {200,201}:raise ArchiveError("Drive archive upload could not start")
            location=r.headers.get("Location","");u=urlparse(location)
            if u.scheme!="https" or u.hostname not in {"www.googleapis.com","upload.googleapis.com"} or not u.path.startswith("/upload/drive/v3/files") or u.username or u.password or u.port not in {None,443}:
                raise ArchiveError("Drive upload returned an unexpected location")
        with path.open("rb") as f:
            with self._request("PUT",location,data=f,headers={"Content-Type":"application/octet-stream","Content-Length":str(size)}) as r:
                if r.status_code not in {200,201,409}:raise ArchiveError("Drive archive upload incomplete; retry same ID")

    def get(self,object_id,path):
        self.verify_folder();self.verify_object(object_id)
        with self._request("GET",DRIVE+"/"+_id(object_id),params={"alt":"media"},stream=True) as r:
            if r.status_code==404:raise ArchiveMissing("Private archive unavailable in Drive")
            if r.status_code!=200:raise ArchiveError("Private Drive download failed")
            size=0
            with path.open("wb") as f:
                for chunk in r.iter_content(1024*1024):
                    size+=len(chunk)
                    if size>MAX_BUNDLE+1024*1024:raise ArchiveError("Encrypted archive exceeds download bound")
                    f.write(chunk)


class PrivateArchive:
    def __init__(self,root,backend,key):
        if not isinstance(key,bytes) or len(key)!=32:raise ArchiveError("Archive encryption key must be 256 bits")
        self.root=Path(root).resolve();self.backend=backend;self.key=key
        self.meta=self.root/"_archive_index";self.meta.mkdir(parents=True,exist_ok=True)
        if self.meta.is_symlink() or not self.meta.resolve().is_relative_to(self.root):raise ArchiveError("Unsafe archive index path")
        if os.name!="nt":os.chmod(self.root,0o700);os.chmod(self.meta,0o700)
        self.guard=threading.RLock();self.locks={};self.pins={}

    @classmethod
    def from_env(cls,root):
        if os.environ.get("MOUNT_HUA_ENABLE_DRIVE_ARCHIVE")!="1":return None
        cred=os.environ.get("MOUNT_HUA_DRIVE_OAUTH_FILE");keyfile=os.environ.get("MOUNT_HUA_ARCHIVE_KEY_FILE")
        folder_id=os.environ.get("MOUNT_HUA_DRIVE_FOLDER_ID")
        if not cred or not keyfile or not folder_id:raise ArchiveError("Configure private Drive OAuth, owner-only folder ID and separate encryption key files")
        try:
            for path in (Path(cred),Path(keyfile)):
                # Hosted Docker layout is /app/services; repository layout is project/backend/services.
                module_parent=Path(__file__).resolve().parents[1]
                project_root=module_parent.parent if module_parent.name == 'backend' else module_parent
                if path.resolve().is_relative_to(project_root) or path.resolve().is_relative_to(Path(root).resolve()):raise ArchiveError("Secrets must be outside cache/project data")
                if os.name!="nt" and path.stat().st_mode & 0o077:raise ArchiveError("Secret files must be owner-only")
            key=base64.b64decode(Path(keyfile).read_bytes().strip(),validate=True)
        except (OSError,ValueError):raise ArchiveError("Archive key unavailable or invalid") from None
        return cls(root,DriveBackend.configured(cred,folder_id),key)

    def _folder(self,ch,v):
        path=self.root/str(_chapter(ch))/"versions"/_version(v)
        if not path.resolve().is_relative_to(self.root) or any(p.is_symlink() for p in (path,path.parent,path.parent.parent)):
            raise ArchiveError("Unsafe cache path")
        return path

    def _record(self,ch,v):return self.meta/(str(_chapter(ch))+"-"+_version(v)+".json")
    def _lock(self,ch,v):
        with self.guard:return self.locks.setdefault((ch,v),threading.RLock())
    def _read_record(self,ch,v):
        p=self._record(ch,v);return load(p) if p.is_file() else None

    @contextmanager
    def lease(self,ch,v):
        self._folder(ch,v);pair=(ch,v)
        with self.guard:self.pins[pair]=self.pins.get(pair,0)+1
        try:yield self.ensure(ch,v)
        finally:
            with self.guard:
                self.pins[pair]-=1
                if self.pins[pair]==0:self.pins.pop(pair)
            # If focus changed mid-stream, remove only this verified, now-unpinned out-of-window local copy.
            try:
                keep=self.window()
                if keep and ch not in keep:self.prune(chapters={ch})
            except (ArchiveError,OSError):pass

    def _aad(self,ch,v):return f"mount-hua-private-v1:{ch}:{v}".encode("ascii")

    def _encrypt(self,folder,out,ch,v,tmp):
        plain=tmp/"archive.zip"
        with zipfile.ZipFile(plain,"w",compression=zipfile.ZIP_STORED) as z:
            for n in sorted(p.name for p in folder.iterdir()):z.write(folder/n,n)
        if plain.stat().st_size>MAX_BUNDLE:raise ArchiveError("Archive too large")
        nonce=os.urandom(12);enc=Cipher(algorithms.AES(self.key),modes.GCM(nonce)).encryptor();enc.authenticate_additional_data(self._aad(ch,v))
        with plain.open("rb") as f,out.open("xb") as g:
            g.write(MAGIC+nonce)
            for block in iter(lambda:f.read(1024*1024),b""):g.write(enc.update(block))
            g.write(enc.finalize());g.write(enc.tag)
        plain.unlink()

    def _unpack(self,encrypted,out,ch,v,tmp):
        size=encrypted.stat().st_size
        if not len(MAGIC)+12+16<size<=MAX_BUNDLE+1024*1024:raise ArchiveError("Invalid encrypted archive length")
        plain=tmp/"decoded.zip"
        try:
            with encrypted.open("rb") as f,plain.open("xb") as g:
                header=f.read(len(MAGIC)+12)
                if not header.startswith(MAGIC):raise ArchiveError("Invalid archive format")
                f.seek(-16,2);tag=f.read(16);f.seek(len(header))
                dec=Cipher(algorithms.AES(self.key),modes.GCM(header[len(MAGIC):],tag)).decryptor();dec.authenticate_additional_data(self._aad(ch,v))
                remaining=size-len(header)-16
                while remaining:
                    block=f.read(min(remaining,1024*1024))
                    if not block:raise ArchiveError("Truncated encrypted archive")
                    remaining-=len(block);g.write(dec.update(block))
                g.write(dec.finalize())
            out.mkdir()
            with zipfile.ZipFile(plain) as z:
                entries=z.infolist()
                names={i.filename for i in entries}
                if len(entries)!=len(names) or names not in (MEDIA,MEDIA|{SOURCE}) or sum(i.file_size for i in entries)>MAX_BUNDLE:
                    raise ArchiveError("Unexpected archive members")
                for i in entries:
                    with z.open(i) as src,(out/i.filename).open("xb") as dst:
                        for block in iter(lambda:src.read(1024*1024),b""):dst.write(block)
            return validate(out,ch)
        except (OSError,ValueError,InvalidTag,zipfile.BadZipFile):raise ArchiveError("Archive authentication or validation failed") from None
        finally:
            if plain.exists():plain.unlink()

    def archive(self,ch,v):
        with self._lock(ch,v):
            folder=self._folder(ch,v);fingerprint=validate(folder,ch);rec=self._read_record(ch,v)
            if rec and rec.get("manifest_hash")!=fingerprint:raise ArchiveError("Version changed; will not overwrite immutable archive")
            if rec and rec.get("state")=="verified":return rec
            if rec is None:
                rec={"id":_id(self.backend.reserve()),"manifest_hash":fingerprint,"state":"reserved"};atomic(self._record(ch,v),rec)
            with tempfile.TemporaryDirectory(prefix=".archive-",dir=self.meta) as d:
                tmp=Path(d);remote=tmp/"remote.enc"
                try:self.backend.get(rec["id"],remote)
                except ArchiveMissing:
                    encrypted=tmp/"upload.enc";self._encrypt(folder,encrypted,ch,v,tmp)
                    self.backend.put(rec["id"],encrypted);self.backend.get(rec["id"],remote)
                restored=tmp/"verified"
                if self._unpack(remote,restored,ch,v,tmp)!=fingerprint:raise ArchiveError("Drive archive differs from local validated rendition")
                rec={**rec,"state":"verified","cipher_hash":sha(remote)};atomic(self._record(ch,v),rec)
                return rec

    def ensure(self,ch,v):
        with self._lock(ch,v):
            folder=self._folder(ch,v)
            rec=self._read_record(ch,v)
            try:
                fingerprint=validate(folder,ch)
                if rec and rec.get("state")=="verified" and rec.get("manifest_hash")!=fingerprint:
                    raise ArchiveError("Cache manifest differs from immutable archive")
                return folder
            except ArchiveError:pass
            if not rec or rec.get("state")!="verified":raise ArchiveMissing("No verified cached or archived rendition")
            folder.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".restore-",dir=folder.parent) as d:
                tmp=Path(d);encrypted=tmp/"remote.enc";self.backend.get(rec["id"],encrypted)
                if sha(encrypted)!=rec.get("cipher_hash"):raise ArchiveError("Encrypted Drive archive hash mismatch")
                restore=tmp/"restored"
                if self._unpack(encrypted,restore,ch,v,tmp)!=rec.get("manifest_hash"):raise ArchiveError("Restored manifest hash mismatch")
                if folder.exists():
                    # Preserve a corrupt original cache for diagnosis; never overwrite it silently.
                    os.replace(folder,folder.parent/(".corrupt-"+v+"-"+uuid.uuid4().hex))
                os.replace(restore,folder);return folder

    def set_window(self,ch):
        chapter_window(ch);atomic(self.meta/"window.json",{"center":ch})
    def center(self):
        p=self.meta/"window.json"
        return _chapter(load(p)["center"]) if p.exists() else None
    def window(self):
        center=self.center();return set(chapter_window(center)) if center is not None else set()
    def work_window(self):
        # Behind is cache-only. Never start unattended work for old chapters.
        center=self.center();return set(generation_window(center)) if center is not None else set()

    def prefetch(self):
        result={}
        for ch in sorted(self.window()):
            pointer=self.root/str(ch)/"current.json"
            if not pointer.is_file():result[ch]="missing_render";continue
            try:
                v=_version(load(pointer).get("version"));folder=self._folder(ch,v)
                try:
                    fingerprint=validate(folder,ch);rec=self._read_record(ch,v)
                    if rec and rec.get("state")=="verified" and rec.get("manifest_hash")!=fingerprint:raise ArchiveError("Cache manifest does not match archive")
                    result[ch]="verified_cached";continue
                except ArchiveError:pass
                rec=self._read_record(ch,v)
                if not rec or rec.get("state")!="verified":result[ch]="corrupt_render" if folder.exists() else "missing_render";continue
                self.ensure(ch,v);result[ch]="verified_hydrated"
            except ArchiveMissing:result[ch]="missing_archive"
            except ArchiveError:result[ch]="archive_unavailable_or_corrupt"
        return result

    def prune(self,*,chapters=None):
        keep=self.window()
        if not keep:return
        for chapter_dir in self.root.iterdir():
            if not chapter_dir.name.isdecimal():continue
            ch=int(chapter_dir.name)
            if chapters is not None and ch not in chapters:continue
            versions=chapter_dir/"versions"
            if not versions.is_dir() or versions.is_symlink():continue
            for folder in versions.iterdir():
                v=folder.name
                if not re.fullmatch(r"[a-f0-9]{32}",v):continue
                with self._lock(ch,v),self.guard:
                    if self.pins.get((ch,v)):continue
                    if ch in self.window():
                        pointer=chapter_dir/"current.json"
                        try:
                            if pointer.is_file() and load(pointer).get("version")==v:continue
                        except ArchiveError:continue
                    rec=self._read_record(ch,v)
                    if not rec or rec.get("state")!="verified":continue
                    folder=self._folder(ch,v)
                    if not folder.is_dir() or {x.name for x in folder.iterdir()} not in (MEDIA,MEDIA|{SOURCE}):continue
                    try:
                        if validate(folder,ch)!=rec.get("manifest_hash"):continue
                    except ArchiveError:continue
                    for n in [p.name for p in folder.iterdir()]:(folder/n).unlink()
                    folder.rmdir()