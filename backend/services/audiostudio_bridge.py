"""Opt-in localhost AudioStudio orchestration for the existing chapter renderer.

No automatic publishing or inference in playback requests. Private media stays in the
ignored cache, separate from legacy rendered chapter pointers. This is a single-worker
local-only adapter; external Colab artifacts remain an explicit operator workflow.
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener

from config.settings import CACHE_FOLDER

HEX32 = re.compile(r"^[a-f0-9]{32}$")
CHUNK = re.compile(r"^chunk-\d{4}(?:-retry-[a-f0-9]{8})?$")
FILE = re.compile(r"^[A-Za-z0-9_.-]+$")
BASE = "http://127.0.0.1:8766"
MEDIA = {"audio.mp3", "captions.srt", "timestamps.json", "manifest.json"}
MAX_JSON = 4 * 1024 * 1024
MAX_MP3 = 32 * 1024 * 1024
DEFAULT_FFPROBE = "ffprobe"


class BridgeError(RuntimeError):
    """Sanitized local workflow failure."""
    def __init__(self, message, http_code=None):
        super().__init__(message)
        self.http_code=http_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpClient:
    def __init__(self, base=BASE):
        # Do not accept arbitrary hosts, proxies, credentials or redirects.
        if base != BASE:
            raise BridgeError("AudioStudio must run at the fixed loopback endpoint")
        self.base = base
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def __call__(self, path, method="GET", payload=None, limit=MAX_JSON):
        if not path.startswith("/") or path.startswith("//") or ".." in path or "?" in path or "#" in path:
            raise BridgeError("Unsafe local AudioStudio path")
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        if data is not None and len(data) > MAX_JSON:
            raise BridgeError("AudioStudio request is too large")
        req = Request(self.base + path, data=data, method=method, headers={"Content-Type":"application/json"})
        try:
            with self.opener.open(req, timeout=110 if path in {"/plan", "/jobs/auto"} else 15) as reply:
                content_length = reply.headers.get("Content-Length")
                if content_length and int(content_length) > limit:
                    raise BridgeError("AudioStudio response too large")
                body = reply.read(limit + 1)
            if len(body) > limit:
                raise BridgeError("AudioStudio response too large")
            if "/outputs/" in path or path.endswith("/video-direction.md"):
                return body
            return json.loads(body)
        except HTTPError as exc:
            raise BridgeError("AudioStudio returned HTTP " + str(exc.code), http_code=exc.code) from None
        except (URLError, OSError, TimeoutError, ValueError) as exc:
            raise BridgeError("AudioStudio unavailable or returned invalid data") from None


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + "-" + uuid.uuid4().hex)
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BridgeError("Private AudioStudio state unavailable") from None


def _json_bytes(data):
    try:
        return json.loads(data)
    except (ValueError, TypeError):
        raise BridgeError("Invalid AudioStudio JSON artifact") from None


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}"


def _srt(timeline):
    lines = []
    for n, cue in enumerate(timeline, 1):
        lines += [str(n), f"{_stamp(cue['start'])} --> {_stamp(cue['end'])}", f"{cue['speaker']}: {cue['text']}", ""]
    return "\n".join(lines)


def _probe(path):
    tool = os.environ.get("MOUNT_HUA_FFPROBE") or shutil.which("ffprobe") or DEFAULT_FFPROBE
    try:
        r = subprocess.run([tool,"-v","error","-show_entries","format=duration:stream=codec_name,codec_type,channels","-of","json",str(path)],
                           capture_output=True,text=True,check=True,timeout=30)
        d = json.loads(r.stdout)
        streams = d["streams"]
        duration = float(d["format"]["duration"])
        if len(streams) != 1 or streams[0]["codec_name"] != "mp3" or streams[0]["codec_type"] != "audio" or streams[0]["channels"] not in (1,2):
            raise BridgeError("Expected one valid MP3 audio stream")
        if not math.isfinite(duration) or not 0 < duration <= 3600:
            raise BridgeError("MP3 duration invalid")
        return duration
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise BridgeError("FFprobe cannot validate the MP3") from None


def _concat(paths, output):
    # Safe fixed filenames, no shell and no network.
    tool = os.environ.get("MOUNT_HUA_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
    listfile = output.parent / "concat.txt"
    listfile.write_text("".join("file '" + p.name + "'\n" for p in paths), encoding="ascii")
    try:
        subprocess.run([tool,"-v","error","-f","concat","-safe","1","-i",str(listfile),"-c","copy",str(output)],
                       capture_output=True,check=True,timeout=90,cwd=str(output.parent))
    except (OSError, subprocess.SubprocessError):
        raise BridgeError("Unable to join validated MP3 chunks") from None


class AudioStudioBridge:
    def __init__(self, root=None, fetch=None, probe=None):
        self.root = Path(root or CACHE_FOLDER / "audiostudio-private").resolve()
        self.fetch = fetch or HttpClient()
        self.probe = probe or _probe
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-import")
        self.pending = {}
        self.errors = {}

    @staticmethod
    def _rights(payload):
        if not isinstance(payload, dict) or payload.get("authorized_original_or_licensed") is not True or payload.get("noncommercial") is not True:
            raise BridgeError("Private authorized original/licensed and noncommercial confirmation required")
        mode = payload.get("director_mode", "offline")
        if mode not in {"offline", "groq", "gemini", "auto"}:
            raise BridgeError("Unsupported AudioStudio director")
        groq = payload.get("free_tier_confirmed") is True and payload.get("cloud_text_consent") is True
        gemini = payload.get("gemini_free_tier_confirmed") is True and payload.get("gemini_text_consent") is True
        if mode == "groq" and not groq or mode == "gemini" and not gemini or mode == "auto" and not (groq or gemini):
            raise BridgeError("Explicit confirmation of the selected free-tier provider and separate script consent are required")
        if payload.get("colab_auto") is True and payload.get("colab_text_consent") is not True:
            raise BridgeError("Explicit consent to process this authorized script in Colab is required")

    @classmethod
    def _normalize(cls, payload):
        cls._rights(payload)
        # AudioStudio's AutoRequest contract; keys remain with AudioStudio.
        defaults = {"title":"Original story", "characters":{}, "scene":"", "noncommercial":True,
                    "auto_music":True, "acting_mode":"fast", "colab_auto":False,
                    "director_mode":"offline", "gemini_free_tier_confirmed":False,
                    "gemini_text_consent":False, "video_direction":False, "video_ai":True,
                    "free_tier_confirmed":False, "cloud_text_consent":False}
        allowed = set(defaults) | {"script", "authorized_original_or_licensed", "colab_text_consent"}
        if set(payload) - allowed:
            raise BridgeError("Unsupported AudioStudio option; manage credentials in AudioStudio only")
        normalized = {**defaults, **{k:v for k,v in payload.items() if k != "colab_text_consent"}}
        for key, value in defaults.items():
            if isinstance(value, bool) and not isinstance(normalized[key], bool):
                raise BridgeError("Studio preferences must use explicit boolean values")
        if normalized.get("acting_mode") not in {"fast", "expressive"}:
            raise BridgeError("Unknown voice acting mode")
        if not isinstance(normalized.get("script"), str) or not normalized["script"].strip():
            raise BridgeError("An original or licensed script is required")
        if not isinstance(normalized.get("characters"), dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in normalized["characters"].items()):
            raise BridgeError("Character profiles must map names to descriptions")
        return normalized

    def _chapter(self, chapter):
        if isinstance(chapter, bool) or not isinstance(chapter, int) or chapter <= 0:
            raise BridgeError("Chapter must be a positive integer")
        return self.root / str(chapter)

    @staticmethod
    def _job(job):
        if not isinstance(job,str) or not HEX32.fullmatch(job):
            raise BridgeError("Invalid AudioStudio job ID")
        return job

    def plan(self, payload):
        return self.fetch("/plan", method="POST", payload=self._normalize(payload))

    def submit(self, chapter, payload):
        normalized = self._normalize(payload)
        folder = self._chapter(chapter)
        digest = _sha(json.dumps({k:v for k,v in normalized.items() if k != "title"},ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"))
        record = folder / "job.json"
        with self.lock:
            old = _read(record) if record.exists() else None
            if old:
                # Legacy records used the original raw payload hash; accept them without new inference.
                legacy_digest = _sha(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"))
                if old.get("fingerprint") in {digest,legacy_digest} and old.get("id"):
                    return {"id":old["id"],"deduplicated":True,"plan":old.get("plan"),"reasons":old.get("reasons",[])}
                if not old.get("id"):
                    raise BridgeError("Previous submission outcome is unknown; adopt the actual job rather than duplicate inference")
                state=self.fetch("/jobs/"+self._job(old["id"])).get("state")
                if state not in {"complete","failed","needs_review","interrupted"}:
                    raise BridgeError("Chapter already has an active private studio job; finish it before starting a changed revision")
                if chapter in self.pending and not self.pending[chapter].done():
                    raise BridgeError("Chapter import in progress; retry after import")
            # A network interruption after POST can be ambiguous. Persist a reservation;
            # do not blindly repeat it; adopt the actual service job after investigation.
            _atomic(record, {"fingerprint":digest,"state":"submitting","authorized":True,"noncommercial":True,
                             "previous_job":old.get("id") if old else None})
            try:
                result = self.fetch("/jobs/auto", method="POST", payload=normalized)
            except BridgeError as exc:
                # These specific server responses guarantee the request was rejected before creation.
                # Unknown errors/timeouts retain the reservation to prevent duplicate work.
                if exc.http_code in {400,401,403,409,422,429}:
                    if old: _atomic(record,old)
                    else: record.unlink()
                raise
            if not isinstance(result,dict):
                raise BridgeError("Invalid AudioStudio planner response")
            job = self._job(result.get("id"))
            _atomic(record, {"id":job,"fingerprint":digest,"plan":result.get("plan"),"reasons":result.get("reasons",[]),
                             "authorized":True,"noncommercial":True,"video_requested":normalized["video_direction"]})
            self.errors.pop(chapter,None)
            return result

    def adopt(self, chapter, job, authorized, noncommercial):
        self._rights({"authorized_original_or_licensed":authorized,"noncommercial":noncommercial})
        folder = self._chapter(chapter)
        self._job(job)
        record = folder / "job.json"
        with self.lock:
            if record.exists() and _read(record).get("id") not in (None,job):
                raise BridgeError("Chapter already has another private studio job")
            status = self.fetch("/jobs/"+job)
            if not isinstance(status,dict) or status.get("state") not in {"queued","rendering","mixing","waiting_external","complete","failed","interrupted","needs_review"}:
                raise BridgeError("Invalid AudioStudio job state")
            if not record.exists() or _read(record).get("id") is None:
                _atomic(record, {"id":job,"authorized":True,"noncommercial":True,"adopted":True})
            return status

    def _registered(self, chapter):
        record = _read(self._chapter(chapter) / "job.json")
        if record.get("authorized") is not True or record.get("noncommercial") is not True:
            raise BridgeError("Private authorization missing")
        return record, self._job(record.get("id"))

    def resume(self, chapter):
        _,job = self._registered(chapter)
        return self.fetch("/jobs/"+job+"/resume", method="POST", payload={})

    def external(self, chapter):
        _,job = self._registered(chapter)
        return self.fetch("/jobs/"+job+"/external")

    def providers(self):
        return self.fetch("/director/providers")

    def voices(self):
        return self.fetch("/voices")

    def colab_auto(self, chapter, consent):
        if consent is not True:
            raise BridgeError("Explicit consent to send this authorized script to Colab required")
        _,job=self._registered(chapter)
        return self.fetch("/jobs/"+job+"/colab-auto",method="POST",payload={})

    def direction(self, chapter, version):
        # Bind the optional export to the exact verified private mixed-audio version.
        manifest=_read(self.resolve(chapter,version,"manifest.json"))
        job=self._job(manifest.get("job"))
        status=self.fetch("/jobs/"+job)
        if status.get("state")!="complete" or status.get("video_state")!="ready":
            raise BridgeError("AudioStudio video direction is not ready")
        data=self.fetch("/jobs/"+job+"/video-direction")
        if not isinstance(data,dict) or not isinstance(data.get("shots"),list):
            raise BridgeError("Malformed direction export")
        parts=data.get("audio_parts",[]) if isinstance(data,dict) else []
        sources=manifest.get("source_chunks",[])
        if len(parts)!=len(sources) or not sources:
            raise BridgeError("Video direction differs from verified audio parts")
        for part,source in zip(parts,sources):
            files=source["manifest"]["files"]
            if (part.get("part")!=source["chunk"] or part.get("file") not in files
                or part.get("sha256")!=files[part["file"]].get("sha256")
                or not _number(part.get("duration")) or abs(part["duration"]-source["manifest"]["duration"])>.05):
                raise BridgeError("Video direction references audio other than this private version")
        timeline=_read(self.resolve(chapter,version,"timestamps.json"))
        shots=data.get("shots",[])
        spoken=[x for x in shots if isinstance(x,dict) and x.get("type")=="speech"]
        if [(x.get("speaker"),x.get("dialogue")) for x in spoken]!=[(x.get("speaker"),x.get("text")) for x in timeline]:
            raise BridgeError("Video direction dialogue differs from verified chapter")
        for row,cue in zip(spoken,timeline):
            if not all(_number(row.get(k)) and abs(row[k]-cue[k]) <= .35 for k in ("start","end")):
                raise BridgeError("Video direction timing disagrees with verified chapter playback")
        # The visual export is bound by manifests; a concatenated MP3 may differ slightly in padding.
        return data

    def _ready(self, chapter):
        pointer=self._chapter(chapter)/"current.json"
        if not pointer.exists():
            return None
        doc=_read(pointer)
        for name in MEDIA:
            self.resolve(chapter,doc.get("version"),name)
        return doc

    def poll(self, chapter):
        record,job = self._registered(chapter)
        ready=self._ready(chapter)
        if ready and ready.get("job")==job:
            result={**ready,"state":"ready","video_state":"off"}
            if record.get("video_requested"):
                try:
                    upstream=self.fetch("/jobs/"+job)
                    result["video_state"]=upstream.get("video_state","pending")
                except BridgeError:
                    result["video_state"]="unavailable"
            return result
        with self.lock:
            if chapter in self.pending and not self.pending[chapter].done():
                return {"state":"importing","id":job}
            if chapter in self.errors:
                return {"state":"import_failed","id":job,"error":self.errors[chapter]}
        status=self.fetch("/jobs/"+job)
        if status.get("state")=="complete":
            with self.lock:
                if chapter not in self.pending or self.pending[chapter].done():
                    self.pending[chapter]=self.pool.submit(self._import_task,chapter,job)
            return {"state":"importing","id":job}
        return {**status,"id":job}

    def _import_task(self, chapter, job):
        try:
            self.import_complete(chapter,job)
        except Exception:
            with self.lock:
                self.errors[chapter]="Private import validation failed; existing playback unchanged. Review artifacts before retrying."

    def retry_import(self, chapter):
        with self.lock:
            self.errors.pop(chapter,None)
        return self.poll(chapter)

    def _chunk(self, job, item, stage, index):
        if not isinstance(item,dict):
            raise BridgeError("Invalid chunk listing")
        chunk=item.get("chunk")
        files=item.get("files")
        if not isinstance(chunk,str) or not CHUNK.fullmatch(chunk) or not isinstance(files,list):
            raise BridgeError("Invalid chunk listing")
        mp3=[name for name in files if isinstance(name,str) and FILE.fullmatch(name) and name.endswith(".mp3")]
        if len(mp3)!=1 or not {"manifest.json","captions.json","captions.srt","quality-report.json"}.issubset(set(files)):
            raise BridgeError("Incomplete or ambiguous chunk artifacts")
        prefix="/jobs/"+job+"/outputs/"+chunk+"/"
        manifest=_json_bytes(self.fetch(prefix+"manifest.json",limit=MAX_JSON))
        timeline=manifest.get("timeline")
        dur=manifest.get("duration")
        metrics=manifest.get("metrics",{})
        if not _number(dur) or not 0<dur<=1800 or not isinstance(timeline,list) or not timeline:
            raise BridgeError("Invalid timeline or duration")
        if not _number(metrics.get("peak")) or not 0.001<=metrics["peak"]<1 or metrics.get("clipped_samples")!=0:
            raise BridgeError("Shared AudioStudio audio QC rejected peak/clipping")
        qa=_json_bytes(self.fetch(prefix+"quality-report.json",limit=MAX_JSON))
        if (not isinstance(qa,dict) or qa.get("schema")!="audiostudio-objective-quality-v1"
            or qa.get("status")!="PASS_TECHNICAL" or qa.get("issues")!=[]
            or not _number(qa.get("metrics",{}).get("duration"))
            or abs(qa["metrics"]["duration"]-dur)>.05):
            raise BridgeError("Shared AudioStudio objective QA report missing, stale or did not pass")
        if manifest.get("qa",{}).get("passed") is False:
            raise BridgeError("Shared AudioStudio QA rejected output")
        previous=0.0
        for cue in timeline:
            if not isinstance(cue,dict) or not all(isinstance(cue.get(k),str) and cue[k].strip() for k in ("speaker","text")):
                raise BridgeError("Invalid caption cue")
            start,end=cue.get("start"),cue.get("end")
            if not _number(start) or not _number(end) or start<previous-0.001 or end<=start or end>dur+0.02:
                raise BridgeError("Caption times are non-monotonic or outside audio")
            previous=end
        captions=_json_bytes(self.fetch(prefix+"captions.json",limit=MAX_JSON))
        if captions!=timeline:
            raise BridgeError("Caption JSON does not match AudioStudio manifest")
        try:
            srt=self.fetch(prefix+"captions.srt",limit=MAX_JSON).decode("utf-8").replace("\r\n","\n")
        except (UnicodeError,AttributeError):
            raise BridgeError("Invalid UTF-8 captions") from None
        if srt.strip()!=_srt(timeline).strip():
            raise BridgeError("Subtitle text/timeline mismatch")
        audio=self.fetch(prefix+mp3[0],limit=MAX_MP3)
        meta=manifest.get("files",{}).get(mp3[0],{})
        if meta.get("sha256")!=_sha(audio) or meta.get("bytes")!=len(audio):
            raise BridgeError("MP3 SHA-256 or byte count mismatch")
        out=stage/f"source-{index:04}.mp3"
        out.write_bytes(audio)
        measured=self.probe(out)
        if not _number(measured) or abs(measured-dur)>.25:
            raise BridgeError("MP3 duration differs from manifest")
        return out,timeline,measured,manifest,qa

    def import_complete(self, chapter, job):
        record,registered=self._registered(chapter)
        if self._job(job)!=registered:
            raise BridgeError("Job not registered for this chapter")
        with self.lock:
            ready=self._ready(chapter)
            if ready and ready.get("job")==job:
                return ready
        status=self.fetch("/jobs/"+job)
        if status.get("state")!="complete":
            raise BridgeError("AudioStudio job not complete")
        listing=self.fetch("/jobs/"+job+"/outputs")
        if not isinstance(listing,list) or not 1<=len(listing)<=30 or [x.get("chunk") for x in listing]!=status.get("chunks"):
            raise BridgeError("Output listing differs from completed job status")
        versions=self._chapter(chapter)/"versions"
        versions.mkdir(parents=True,exist_ok=True)
        version=uuid.uuid4().hex
        final=versions/version
        with tempfile.TemporaryDirectory(prefix=".partial-",dir=versions) as temp:
            stage=Path(temp)
            all_cues=[]; sources=[]; parts=[]; offset=0.0
            for index,item in enumerate(listing,1):
                part,timeline,duration,manifest,qa=self._chunk(job,item,stage,index)
                parts.append(part)
                for cue in timeline:
                    all_cues.append({**cue,"index":len(all_cues)+1,"start":round(cue["start"]+offset,6),"end":round(cue["end"]+offset,6)})
                sources.append({"chunk":item["chunk"],"manifest":manifest,"quality_report":qa,"measured_duration":duration})
                offset+=duration
            planned=(record.get("plan") or {}).get("cues")
            if planned and [(c["speaker"],c["text"]) for c in planned]!=[(c["speaker"],c["text"]) for c in all_cues]:
                raise BridgeError("Imported narrative differs from registered planner script")
            output=stage/"audio.mp3"
            if len(parts)==1:
                os.replace(parts[0],output)
            else:
                _concat(parts,output)
                # Only remove ephemeral copies produced in this staging directory;
                # original AudioStudio source artifacts remain untouched.
                for part in parts:
                    part.unlink()
                (stage/"concat.txt").unlink()
            length=self.probe(output)
            if not _number(length) or abs(length-offset)>.35 or all_cues[-1]["end"]>length+.05:
                raise BridgeError("Joined chapter duration invalid")
            (stage/"captions.srt").write_text(_srt(all_cues),encoding="utf-8")
            _atomic(stage/"timestamps.json",all_cues)
            files={name:{"bytes":(stage/name).stat().st_size,"sha256":_sha((stage/name).read_bytes())}
                   for name in ("audio.mp3","captions.srt","timestamps.json")}
            _atomic(stage/"manifest.json",{"job":job,"chapter":chapter,"private":True,"noncommercial":True,"duration":length,
                                          "quality":"technical AudioStudio manifest validated; subjective listening not verified",
                                          "source_chunks":sources,"files":files})
            # Publish only to the ignored private cache; current legacy WAV pointer untouched.
            os.replace(stage,final)
            pointer={"job":job,"version":version,"private":True,"duration":length,"noncommercial":True}
            with self.lock:
                _atomic(self._chapter(chapter)/"current.json",pointer)
                self.errors.pop(chapter,None)
            return pointer

    def resolve(self, chapter, version, filename):
        if not isinstance(version,str) or not HEX32.fullmatch(version) or filename not in MEDIA:
            raise BridgeError("Invalid private artifact identifier")
        parent=self._chapter(chapter)/"versions"/version
        result=parent/filename
        if not parent.resolve().is_relative_to(self.root) or not result.is_file() or result.resolve().parent!=parent.resolve():
            raise BridgeError("Private audio artifact unavailable")
        return result


_instance=None
_instance_lock=threading.Lock()

def local_bridge():
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance=AudioStudioBridge()
        return _instance
