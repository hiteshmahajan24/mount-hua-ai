"""Private approved visual inputs and durable candidate orchestration, never publication."""
import hashlib, io, json, os, re, tempfile, time, zipfile, math, logging, uuid
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from hosted_catalog import decode,encode
from hosted_story_art import ArtError
from services.private_archive import _id,atomic,ArchiveMissing
from hosted_visual_diagnostics import VisualInputIssue,PROVIDER_CODES
from hosted_gpu_hold import allocation_details,record_hold,gpu_hold
LOG=logging.getLogger("uvicorn.error")
MAX_BATCH=1  # One encrypted, readback-verified checkpoint per generated image.
MAX_BYTES=64*1024*1024
MAX_REF=8*1024*1024
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def digest(b):return hashlib.sha256(b).hexdigest()
def cipher(key,domain,b):
    n=os.urandom(12);return b'MHV1'+n+AESGCM(key).encrypt(n,b,domain.encode())
def uncipher(key,domain,b):
    if not b.startswith(b'MHV1') or len(b)>MAX_BYTES+32:raise ArtError('Invalid private visual object')
    try:return AESGCM(key).decrypt(b[4:16],b[16:],domain.encode())
    except Exception:raise ArtError('Visual object authentication failed') from None
def revision(v):return isinstance(v,str) and bool(re.fullmatch('[0-9a-f]{40}',v))
class InputsNotReady(VisualInputIssue):pass
class OwnerContextIssue(ArtError):
    def __init__(self,code):self.code=code;super().__init__(code)
class PlannerCheckpoint:
    """Encrypted validated batch checkpoints. No raw cue/evidence is retained.
    All reservations and receipts bind exact audio/art job and planner attempt.
    """
    def __init__(self,queue,metadata,backend,key,row,protocol=None):
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,RANGE_PROTOCOL_REVISION,range_checkpoint_ready
        if protocol is not None and protocol not in (PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,RANGE_PROTOCOL_REVISION):raise InputsNotReady('planner_checkpoint_invalid')
        self.queue=queue;self.metadata=metadata;self.backend=backend;self.key=key;self.row=row;self.protocol=protocol or PLANNER_PROTOCOL_REVISION
    def _entry(self,doc):
        row=doc.get('art_jobs',{}).get(f"{self.row['chapter']}:{self.row['version']}")
        if not row or row.get('job')!=self.row['job'] or row.get('art_revision')!=self.row['art_revision'] or row.get('cue_hash')!=self.row['cue_hash'] or row.get('state')!='queued' or (row.get('phase')!='planning_visual_evidence' and not (self.protocol=='whole-chapter-scene-range-v4' and row.get('planner_batches',{}).get(self.protocol+':0',{}).get('status')=='complete')) or row.get('planner_protocol_revision')!=self.protocol:raise InputsNotReady('planner_checkpoint_invalid')
        return row
    def _slot(self,slot):
        if type(slot) is not int or not 0<=slot<16:raise InputsNotReady('planner_checkpoint_invalid')
        return f'{self.protocol}:{slot}'
    def load(self,slot,context):
        row=self._entry(self.queue.ledger.read()[0]);old=row.get('planner_batches',{}).get(self._slot(slot))
        if not old:return None
        if old.get('context')!=context:raise InputsNotReady('planner_checkpoint_invalid')
        if old.get('status')!='complete':return None
        try:
            blob,_=self.metadata.read(_id(old['id']));value=decode('visual-planner-batch-v1',blob,self.key)
            if value.get('context')!=context or value.get('job')!=self.row['job'] or digest(canonical(value['payload']))!=old['payload_sha256']:raise ValueError()
            return value['payload']
        except Exception:raise InputsNotReady('planner_checkpoint_invalid') from None
    def reserve(self,slot,context):
        key=self._slot(slot)
        def op(doc):
            row=self._entry(doc);attempt=int(row.get('planner_attempt_count',0));batches=row.setdefault('planner_batches',{});old=batches.get(key)
            if not isinstance(context,str) or not re.fullmatch('[0-9a-f]{64}',context) or attempt<1:raise InputsNotReady('planner_checkpoint_invalid')
            if old and (self.protocol=='whole-chapter-scene-range-v4' or old.get('context')!=context or old.get('status')=='complete'):raise InputsNotReady('planner_checkpoint_invalid')
            if old and int(old.get('attempt',0))>=attempt:return False,False
            batches[key]={'context':context,'status':'reserved','attempt':attempt};return True,True
        if not self.queue.ledger.mutate(op):raise InputsNotReady('planner_checkpoint_reserved')
    def save(self,slot,context,payload,*,provider_verified=False):
        key=self._slot(slot);row=self._entry(self.queue.ledger.read()[0]);old=row.get('planner_batches',{}).get(key,{})
        if old.get('context')!=context or old.get('status')!='reserved' or int(old.get('attempt',0))!=int(row.get('planner_attempt_count',0)):raise InputsNotReady('planner_checkpoint_invalid')
        try:
            value={'context':context,'job':self.row['job'],'payload':payload};oid=self.backend.reserve()
            with tempfile.TemporaryDirectory(prefix='mh-visual-batch-') as temp:
                p=Path(temp)/'batch.enc';p.write_bytes(encode('visual-planner-batch-v1',value,self.key));self.backend.put(oid,p)
            blob,_=self.metadata.read(_id(oid))
            if decode('visual-planner-batch-v1',blob,self.key)!=value:raise ValueError()
            def op(doc):
                current=self._entry(doc);batch=current.get('planner_batches',{}).get(key)
                if batch!=old:raise ValueError()
                batch.update(status='complete',id=oid,payload_sha256=digest(canonical(payload)))
                from hosted_batch_recovery import record_gemini_success
                if provider_verified is True:record_gemini_success(doc,self.queue.clock())
                return True,None
            self.queue.ledger.mutate(op)
        except Exception:raise InputsNotReady('planner_checkpoint_storage_failure') from None

class GroqDeferred(Exception):pass
class GroqCheckpoint(PlannerCheckpoint):
    def __init__(self,*args):
        super().__init__(*args)
        from hosted_groq_review import VISUAL_PROTOCOL,MODEL
        self.protocol=VISUAL_PROTOCOL;self.model=MODEL;self.stop_event=None;self.event_allowed=lambda:True
    def _entry(self,doc):
        row=doc.get('art_jobs',{}).get(f"{self.row['chapter']}:{self.row['version']}")
        grant=row.get('groq_visual',{}) if row else {}
        if not row or any(row.get(k)!=self.row.get(k) for k in ('job','art_revision','cue_hash')) or row.get('state')!='queued' or grant.get('status') not in ('authorized','running') or grant.get('protocol')!=self.protocol or grant.get('model')!=self.model or grant.get('gemini_attempt_count')!=4 or row.get('planner_attempt_count')!=4 or self.queue.store.progress().get('current')!=str(grant.get('center')) or not self.queue.eligible(row):raise InputsNotReady('planner_checkpoint_invalid')
        return row
    def _slot(self,slot):
        if type(slot) is not int or not 0<=slot<90:raise InputsNotReady('planner_checkpoint_invalid')
        return f'{self.protocol}:{slot}'
    def _shared_ready(self,doc,row,now):
        from hosted_batch_recovery import readiness_probe_active,latest_failure
        latest,latest_code=latest_failure(doc)
        if latest>=float(row['groq_visual'].get('gemini_failed_at',0)) and latest_code!='planner_provider_503':return False
        return not gpu_hold(doc) and not readiness_probe_active(doc,now) and not any(r.get('phase')=='planning_visual_evidence' or r.get('state')=='running' for r in doc.get('art_jobs',{}).values()) and not any(r.get('state')=='running' or (r.get('state')=='queued' and self.queue.eligible(r) and int(r.get('chapter',999999))<=row['chapter']) for r in doc.get('jobs',{}).values())
    def wait_for_pacing(self,stop,event_allowed,provider_call):
        from hosted_groq_review import request_admission,PACE_SECONDS
        if stop.is_set() or not event_allowed():return False
        doc=self.queue.ledger.read()[0]
        try:row=self._entry(doc)
        except InputsNotReady:return False
        now=self.queue.clock()
        if not self._shared_ready(doc,row,now):return False
        if not provider_call:return True
        status,at=request_admission(doc,now)
        if status=='ready':return True
        if status!='pacing' or not 0<at-now<=PACE_SECONDS:return False
        if stop.wait(at-now) or not event_allowed():return False
        doc=self.queue.ledger.read()[0]
        try:row=self._entry(doc)
        except InputsNotReady:return False
        now=self.queue.clock()
        return self._shared_ready(doc,row,now) and request_admission(doc,now)[0]=='ready'
    def reserve(self,slot,context,*,provider_call):
        from hosted_groq_review import reserve_request,GroqIssue
        key=self._slot(slot)
        def op(doc):
            if self.stop_event is not None and (self.stop_event.is_set() or not self.event_allowed()):return False,False
            try:row=self._entry(doc)
            except InputsNotReady:return False,False
            batches=row.setdefault('planner_batches',{});old=batches.get(key)
            if old:raise GroqIssue('groq_checkpoint_uncertain')
            now=self.queue.clock()
            if not self._shared_ready(doc,row,now):return False,False
            if provider_call and not reserve_request(doc,now):return False,False
            batches[key]={'context':context,'status':'reserved','attempt':4,'request_at':now if provider_call else None};row['groq_visual']['status']='running';return True,True
        if not self.queue.ledger.mutate(op):raise GroqDeferred()
    def save(self,slot,context,payload,*,provider_verified=False):
        # The same verified encrypted checkpoint path, never record Groq as Gemini success.
        return super().save(slot,context,payload,provider_verified=False)
    def reconcile_usage(self,slot,context,total):
        from hosted_groq_review import reconcile_actual_tokens,PER_REQUEST_RESERVED_TOKENS
        key=self._slot(slot)
        def op(doc):
            row=self._entry(doc);batch=row.get('planner_batches',{}).get(key,{})
            if batch.get('status')!='complete' or batch.get('context')!=context or batch.get('request_at') is None or 'actual_tokens' in batch:return False,None
            if type(total) is int and total>PER_REQUEST_RESERVED_TOKENS:
                doc.setdefault('groq_usage',{})['hold']={'code':'groq_usage_exceeds_reservation','at':self.queue.clock()};batch['actual_usage_exceeded']=True;return True,None
            if not reconcile_actual_tokens(doc,batch['request_at'],total):return False,None
            batch['actual_tokens']=total;return True,None
        try:self.queue.ledger.mutate(op)
        except Exception:pass # keep full reservation when reconciliation cannot be verified

class ApprovedInputs:
    def __init__(self,metadata,backend,key,index,archive,store,planner=None,queue=None,model_valid=True,groq=None):self.stop_event=None;self.event_allowed=lambda:True;self.groq=groq;self.metadata=metadata;self.backend=backend;self.key=key;self.index=index;self.archive=archive;self.store=store;self.planner=planner;self.queue=queue;self.model_valid=model_valid
    def read(self,kind,oid):
        b,_=self.metadata.read(_id(oid));return decode(kind,b,self.key)
    def _reference(self,name,record):
        if not isinstance(record,dict) or record.get('approved') is not True or record.get('original') is not True:raise InputsNotReady('visual_references_unapproved')
        try:
            if not isinstance(name,str) or not re.fullmatch('[a-z0-9_-]{1,48}',name):raise ValueError()
            rev=record.get('revision');sha=record.get('sha256')
            if not isinstance(rev,str) or not re.fullmatch('[0-9a-f]{32}',rev) or not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError()
            with tempfile.TemporaryDirectory(prefix='mh-reference-') as temp:
                p=Path(temp)/'ref.enc';self.backend.get(_id(record['id']),p)
                if p.stat().st_size>MAX_REF+32:raise ValueError()
                data=uncipher(self.key,f'visual-reference-v1:{name}:{rev}',p.read_bytes())
            if digest(data)!=sha:raise ValueError()
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                if im.format!='PNG' or not (128<=im.width<=4096 and 128<=im.height<=4096):raise ValueError()
                im.load()
            return data
        except Exception:raise InputsNotReady('visual_reference_invalid') from None
    def _preflight_references(self,index):
        approved={k:v for k,v in index['refs'].items() if v.get('approved') is True and v.get('original') is True}
        if not approved:raise InputsNotReady('visual_references_unapproved')
        if len(approved)>64:raise InputsNotReady('visual_reference_invalid')
        cache={};size=0
        for name,record in approved.items():
            data=self._reference(name,record);size+=len(data)
            if size>MAX_BYTES:raise InputsNotReady('visual_reference_invalid')
            cache[name]=data
        return cache
    def verified_first_batch_lower_bound(self,row,now):
        """Conservative migration for a v2 checkpoint made before success timestamps existed.
        First batch must contain a normal cue; exact current-attempt encrypted readback, no provider call.
        """
        from hosted_visual_planner import PLANNER_PROTOCOL_REVISION
        from hosted_batch_recovery import SUCCESS_SECONDS
        try:
            stamp=row.get('planner_attempt_started_at');count=row.get('planner_attempt_count')
            if row.get('planner_protocol_revision')!=PLANNER_PROTOCOL_REVISION or type(stamp) not in (int,float) or not 0<=now-stamp<=SUCCESS_SECONDS or type(count) is not int:return None
            receipt=row.get('planner_batches',{}).get(PLANNER_PROTOCOL_REVISION+':0',{})
            if receipt.get('status')!='complete' or receipt.get('attempt')!=count:return None
            blob,_=self.metadata.read(_id(receipt['id']));value=decode('visual-planner-batch-v1',blob,self.key);payload=value['payload']
            if value.get('job')!=row.get('job') or value.get('context')!=receipt.get('context') or digest(canonical(payload))!=receipt.get('payload_sha256'):return None
            decisions=payload['decisions'];evidence=payload['evidence']
            if not isinstance(decisions,list) or not isinstance(evidence,list) or len(decisions)!=len(evidence) or not decisions or not any(type(e.get('start')) is int and type(e.get('end')) is int and e['end']-e['start']>=3 for e in evidence if isinstance(e,dict)):return None
            return float(stamp) # conservative lower bound, not asserted exact completion time
        except Exception:return None
    def revision_plan_absent(self,ch,version):
        # Read registry metadata only; no source/media or provider request.
        if self.planner is None or not self.model_valid or not self.index:return False
        try:
            blob,_=self.metadata.read(_id(self.index));index=decode('visual-inputs-v1',blob,self.key)
            return isinstance(index,dict) and index.get('schema')==1 and isinstance(index.get('plans',{}),dict) and isinstance(index.get('refs'),dict) and any(isinstance(v,dict) and v.get('approved') is True and v.get('original') is True for v in index['refs'].values()) and not index.get('plans',{}).get(f'{ch}:{version}')
        except Exception:return False
    def _owner_cue_blob(self,ch,version,row):
        from hosted_story_art import parse_final_cues,MAX_CUE_BYTES
        current=self.store.catalog()['chapters'].get(str(ch),{})
        if current.get('version')!=version or current.get('archive',{}).get('state')!='verified':raise OwnerContextIssue('owner_context_archive_not_verified')
        atomic(self.archive._record(ch,version),current['archive'])
        with self.archive.lease(ch,version) as folder:
            with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
        if digest(blob)!=row['cue_hash']:raise OwnerContextIssue('owner_context_cue_hash_mismatch')
        count=len(parse_final_cues(blob))
        if 'cue_count' in row and (type(row['cue_count']) is not int or row['cue_count']!=count):raise OwnerContextIssue('owner_context_cue_count_mismatch')
        return blob,count
    def owner_import_context(self,ch,version,center,*,write_required=True):
        if not self.model_valid:raise OwnerContextIssue('owner_context_model_pins_invalid')
        if not self.index or self.queue is None:raise OwnerContextIssue('owner_context_registry_unconfigured')
        from hosted_forward_owner_plan import FORWARD,valid_scope,verify_text_array
        if not (ch==296 and type(center) is int and center<ch<=center+7 or valid_scope(ch,version,center)):raise OwnerContextIssue('owner_context_scope_invalid')
        try:actual_center=self.archive.center() if hasattr(self.archive,'center') else int(self.store.progress().get('current'))
        except Exception:raise OwnerContextIssue('owner_context_focus_unavailable') from None
        if actual_center!=center:raise OwnerContextIssue('owner_context_focus_mismatch')
        try:doc=self.queue.ledger.read()[0];row=doc.get('art_jobs',{}).get(f'{ch}:{version}')
        except Exception:raise OwnerContextIssue('owner_context_ledger_unavailable') from None
        if not row:raise OwnerContextIssue('owner_context_exact_job_missing')
        if not isinstance(row.get('cue_hash'),str) or not re.fullmatch('[0-9a-f]{64}',row['cue_hash']):raise OwnerContextIssue('owner_context_cue_hash_missing_or_invalid')
        if not isinstance(row.get('art_revision'),str) or not re.fullmatch('[0-9a-f]{32}',row['art_revision']):raise OwnerContextIssue('owner_context_art_revision_missing_or_invalid')
        if 'cue_count' in row and (type(row['cue_count']) is not int or not 1<=row['cue_count']<=10000):raise OwnerContextIssue('owner_context_cue_count_invalid')
        try:eligible=self.queue.eligible(row)
        except Exception:raise OwnerContextIssue('owner_context_window_unavailable') from None
        if not eligible:raise OwnerContextIssue('owner_context_outside_work_window')
        try:current=self.store.catalog()['chapters'].get(str(ch),{})
        except Exception:raise OwnerContextIssue('owner_context_catalog_unavailable') from None
        if current.get('version')!=version:raise OwnerContextIssue('owner_context_rendition_mismatch')
        if current.get('archive',{}).get('state')!='verified':raise OwnerContextIssue('owner_context_archive_not_verified')
        try:blob,tag=self.metadata.read(_id(self.index));index=decode('visual-inputs-v1',blob,self.key)
        except Exception:raise OwnerContextIssue('owner_context_registry_unavailable') from None
        if not isinstance(index,dict) or index.get('schema')!=1:raise OwnerContextIssue('owner_context_registry_schema_invalid')
        if not isinstance(index.get('plans',{}),dict):raise OwnerContextIssue('owner_context_registry_plans_invalid')
        if not isinstance(index.get('refs'),dict) or any(not isinstance(v,dict) for v in index['refs'].values()):raise OwnerContextIssue('owner_context_registry_refs_invalid')
        allowed=sorted(k for k,v in index['refs'].items() if v.get('approved') is True and v.get('original') is True)
        if not allowed or any(not isinstance(k,str) or not re.fullmatch('[a-z0-9_-]{1,48}',k) for k in allowed):raise OwnerContextIssue('owner_context_approved_refs_invalid')
        # Only read-write authorization checks run after independent scoped read proof;
        # unavailable write state is false, never a grant. Read metadata may still be useful.
        try:conditions=self.queue.owner_import_conditions(ch,version,center,doc)
        except Exception:conditions={'write_conditions_available':False}
        conditions.update(no_indexed_plan=f'{ch}:{version}' not in index.get('plans',{}),approved_references_present=bool(allowed))
        if ch==298:conditions['approved_lee_original_present']='lee_song_baek' in allowed
        legacy_count='cue_count' not in row
        if legacy_count or ch in FORWARD:
            # Forward editions additionally require the exact witnessed cue-text hash.
            # Legacy rows derive count only from immutable actual audio cue bytes.
            try:
                exact_blob,count=self._owner_cue_blob(ch,version,row)
                if ch in FORWARD:verify_text_array(ch,version,center,exact_blob,count)
            except OwnerContextIssue:raise
            except Exception:raise OwnerContextIssue('owner_context_verified_cues_unavailable') from None
            row={**row,'cue_count':count}
        try:registry_hash=digest(canonical(index['refs']))
        except Exception:raise OwnerContextIssue('owner_context_registry_hash_invalid') from None
        eligible=all(conditions.values())
        if write_required and not eligible:raise ArtError('Owner import unavailable')
        public={'chapter':ch,'version':version,'center':center,'cue_hash':row['cue_hash'],'art_revision':row['art_revision'],'registry_sha256':registry_hash,'cue_count':row['cue_count'],'legacy_cue_count_derived':legacy_count,'approved_character_ids':allowed,'approved_references':[{'id':name,'title':name.replace('_',' ').replace('-',' ')} for name in allowed],'verified_cue_path':f'/api/art/{ch}/{version}/owner-plan-cues?center={center}','write_eligible':eligible,'write_conditions':conditions,'registry_plans_map_present':'plans' in index,'old_plan_sha256':row.get('owner_plan_import',{}).get('plan_sha256'),'supersession_state':row.get('owner_plan_supersession',{}).get('status'),'supersession_mode':self.queue._supersession_mode(doc,row)}
        return row,index,tag,public
    def owner_verified_cues(self,ch,version,center):
        row,_,_,_=self.owner_import_context(ch,version,center,write_required=False)
        blob,_=self._owner_cue_blob(ch,version,row)
        return blob
    def import_owner_plan(self,ch,version,body):
        from hosted_visual_planner import validate_import_decisions,PLANNER_PROTOCOL_REVISION
        from hosted_story_art import parse_final_cues,MAX_CUE_BYTES
        row,index,tag,context=self.owner_import_context(ch,version,body['center'])
        if any(body[k]!=context[k] for k in ('cue_hash','art_revision','registry_sha256')) or body['planner_revision']!=PLANNER_PROTOCOL_REVISION:raise ArtError('Owner import identity mismatch')
        blob,verified_count=self._owner_cue_blob(ch,version,row)
        self._preflight_references(index)
        beats=validate_import_decisions(body['decisions'],json.loads(blob),index)
        if ch==298 and not any('lee_song_baek' in beat.get('cast',[]) for beat in beats):raise ArtError('Reviewed 298 plan must use the approved Lee reference')
        plan={'approved':True,'chapter':ch,'version':version,'cue_hash':row['cue_hash'],'art_revision':row['art_revision'],'beats':beats,'origin':'owner_grounding_reviewed_visual_draft'}
        from hosted_forward_owner_plan import FORWARD,MODE,POLICY,verify_text_array,conditions
        forward=ch in FORWARD
        if forward:
            verify_text_array(ch,version,body['center'],blob,verified_count)
            plan['scene_review_policy']=POLICY
        plan_hash=digest(canonical(plan))
        if not self.queue.reserve_owner_plan_import(row,body['center'],plan_hash,verified_cue_count=verified_count):raise ArtError('Owner import unavailable')
        try:
            oid=self.backend.reserve()
            with tempfile.TemporaryDirectory(prefix='mh-owner-visual-plan-') as temp:
                p=Path(temp)/'plan.enc';p.write_bytes(encode('visual-plan-v1',plan,self.key));self.backend.put(oid,p)
            if self.read('visual-plan-v1',oid)!=plan:raise ArtError('Owner draft readback failure')
            durable=self.queue.ledger.read()[0]
            if forward:
                if not all(conditions(self.queue,ch,version,body['center'],durable,reserved=True).values()):raise ArtError('Forward import prerequisites changed')
            elif gpu_hold(durable) or self.store.progress().get('current')!=str(body['center']) or self.queue.already_approved(ch,version) or self.store.catalog()['chapters'].get(str(ch),{}).get('version')!=version:raise ArtError('Owner import focus changed')
            index.setdefault('plans',{})[f'{ch}:{version}']=oid
            self.metadata.replace(self.index,encode('visual-inputs-v1',index,self.key),tag)
            if self.read('visual-inputs-v1',self.index)!=index:raise ArtError('Owner draft index readback failure')
            if not self.queue.finish_owner_plan_import(row,plan_hash,complete=True):raise ArtError('Owner import ledger readback failure')
        except Exception:
            try:self.queue.finish_owner_plan_import(row,plan_hash,complete=False)
            except Exception:pass
            raise InputsNotReady('visual_plan_storage_failure') from None
        result={'state':'validated_draft_imported','chapter':ch,'version':version,'artwork_approved':False,'provider_attempt_count':row.get('planner_attempt_count',1 if row.get('planner_attempted') is True else 0)}
        if forward:result.update(metadata_only=True,generation_still_held=True)
        return result
    def supersede_owner_plan(self,ch,version,body):
        from hosted_visual_planner import validate_import_decisions,PLANNER_PROTOCOL_REVISION
        from hosted_semantic_art import semantic_scenes
        from hosted_story_art import parse_final_cues
        row,index,tag,context=self.owner_import_context(ch,version,body['center'],write_required=False)
        if any(body[k]!=context[k] for k in ('cue_hash','art_revision','registry_sha256')) or body['planner_revision']!=PLANNER_PROTOCOL_REVISION or body['old_plan_sha256']!=context['old_plan_sha256'] or row.get('owner_plan_supersession',{}).get('status')!='held':raise ArtError('Owner supersession identity not confirmed')
        key=f'{ch}:{version}';old_oid=index.get('plans',{}).get(key)
        old_plan=self.read('visual-plan-v1',old_oid)
        if not isinstance(old_plan,dict) or old_plan.get('origin')!='owner_grounding_reviewed_visual_draft' or digest(canonical(old_plan))!=body['old_plan_sha256'] or old_plan.get('art_revision')!=row['art_revision'] or old_plan.get('cue_hash')!=row['cue_hash'] or old_plan.get('version')!=version or old_plan.get('chapter')!=ch:raise ArtError('Original owner draft not verified')
        blob,_=self._owner_cue_blob(ch,version,row);cue_ids=[c['id'] for c in parse_final_cues(blob)];self._preflight_references(index)
        beats=validate_import_decisions(body['decisions'],json.loads(blob),index)
        old_count=len(semantic_scenes(cue_ids,old_plan['beats']));new_count=len(semantic_scenes(cue_ids,beats))
        # This particular supersession is the owner's explicit correction of incomplete coverage.
        # The number comes from actual semantic changes, never a desired image target.
        if new_count<=old_count:raise ArtError('Expanded scene coverage not established')
        revision=uuid.uuid4().hex;plan={'approved':True,'chapter':ch,'version':version,'cue_hash':row['cue_hash'],'art_revision':revision,'beats':beats,'origin':'owner_grounding_reviewed_visual_draft','scene_review_policy':'all_grounded_scene_changes_v1'};plan_hash=digest(canonical(plan))
        if not self.queue.reserve_owner_supersession(row,body['center'],body['old_plan_sha256'],old_oid,plan_hash,revision,old_count,new_count):raise ArtError('Owner supersession unavailable')
        try:
            oid=self.backend.reserve()
            with tempfile.TemporaryDirectory(prefix='mh-owner-superseding-plan-') as temp:
                p=Path(temp)/'plan.enc';p.write_bytes(encode('visual-plan-v1',plan,self.key));self.backend.put(oid,p)
            if self.read('visual-plan-v1',oid)!=plan:raise ArtError('New owner draft readback failure')
            # Check original plan pointer with the exact registry revision acquired on read.
            index['plans'][key]=oid;self.metadata.replace(self.index,encode('visual-inputs-v1',index,self.key),tag)
            if self.read('visual-inputs-v1',self.index)!=index:raise ArtError('New owner draft index readback failure')
            if not self.queue.finish_owner_supersession(row,body['center'],body['old_plan_sha256'],plan_hash,revision,complete=True):raise ArtError('Owner supersession ledger readback failure')
        except Exception:
            try:self.queue.finish_owner_supersession(row,body['center'],body['old_plan_sha256'],plan_hash,revision,complete=False)
            except Exception:pass
            raise InputsNotReady('visual_plan_storage_failure') from None
        return {'state':'reviewed_draft_superseded','chapter':ch,'version':version,'old_scene_count':old_count,'new_scene_count':new_count,'artwork_approved':False,'generation_still_held':row.get('state')=='failed'}
    def prepare(self,row):
        from hosted_art_queue import owner_review_hold
        if owner_review_hold(row):raise GroqDeferred()
        if not self.model_valid:raise InputsNotReady('visual_model_revision_invalid')
        if not self.index:raise InputsNotReady('visual_index_missing')
        try:_id(self.index)
        except Exception:raise InputsNotReady('visual_index_invalid') from None
        try:index_blob,index_tag=self.metadata.read(self.index)
        except ArchiveMissing:raise InputsNotReady('visual_index_missing') from None
        except Exception:raise InputsNotReady('visual_index_unavailable') from None
        try:index=decode('visual-inputs-v1',index_blob,self.key)
        except Exception:raise InputsNotReady('visual_index_invalid') from None
        if not isinstance(index,dict) or index.get('schema')!=1 or not isinstance(index.get('plans',{}),dict) or not isinstance(index.get('refs'),dict) or any(not isinstance(v,dict) for v in index['refs'].values()):raise InputsNotReady('visual_index_invalid')
        oid=index.get('plans',{}).get(f"{row['chapter']}:{row['version']}")
        owner_import=row.get('owner_plan_import',{});manual_ready=owner_import.get('state')=='complete' and bool(oid)
        if owner_import.get('state') in ('reserved','storage_uncertain') or owner_import.get('state')=='complete' and not oid:raise GroqDeferred()
        groq_state=row.get('groq_visual',{}).get('status')
        use_groq=not oid and groq_state in ('authorized','running')
        if (groq_state in ('failed','storage_uncertain') and not manual_ready) or oid and groq_state in ('authorized','running'):raise GroqDeferred()
        from hosted_visual_planner import range_checkpoint_ready
        cached_range=not oid and not use_groq and range_checkpoint_ready(row)
        if not oid and not use_groq and not cached_range:
            from hosted_visual_planner import PLANNER_PROTOCOL_REVISION,EVIDENCE_PROTOCOL_REVISION,RANGE_PROTOCOL_REVISION,range_checkpoint_ready
            if row.get('planner_attempted') and row.get('planner_retry_authorized') is not True and row.get('planner_revision_authorized')!=PLANNER_PROTOCOL_REVISION and row.get('planner_503_continuation_authorized')!=PLANNER_PROTOCOL_REVISION and row.get('planner_evidence_revision_authorized')!=EVIDENCE_PROTOCOL_REVISION:
                raise InputsNotReady('planner_attempt_reserved' if row.get('phase')=='planning_visual_evidence' else 'planner_attempt_already_used')
            if self.planner is None:raise InputsNotReady('planner_unavailable')
            if not any(v.get('approved') is True and v.get('original') is True for v in index['refs'].values()):raise InputsNotReady('visual_references_unapproved')
            if self.queue is not None and self.queue.planner_cooldown():raise InputsNotReady('planner_cooldown')
        try:plan=self.read('visual-plan-v1',oid) if oid else None
        except Exception:raise InputsNotReady('visual_plan_invalid') from None
        if manual_ready and (not isinstance(plan,dict) or plan.get('origin')!='owner_grounding_reviewed_visual_draft' or digest(canonical(plan))!=owner_import.get('plan_sha256')):raise InputsNotReady('visual_plan_invalid')
        from hosted_story_art import parse_final_cues,MAX_CUE_BYTES
        from hosted_semantic_art import semantic_scenes
        current=self.store.catalog()['chapters'].get(str(row['chapter']),{})
        if current.get('version')!=row['version'] or current.get('archive',{}).get('state')!='verified':raise InputsNotReady('visual_audio_revision_invalid')
        atomic(self.archive._record(row['chapter'],row['version']),current['archive'])
        with self.archive.lease(row['chapter'],row['version']) as folder:
            with (folder/'timestamps.json').open('rb') as f:blob=f.read(MAX_CUE_BYTES+1)
        if digest(blob)!=row['cue_hash']:raise InputsNotReady('visual_audio_revision_invalid')
        cues=parse_final_cues(blob)
        preflight_refs={};new_plan=plan is None
        if new_plan:
            # Confirm approved original reference bytes and actual source cue shape before spending a provider attempt.
            preflight_refs=self._preflight_references(index)
            planner=self.groq if use_groq else self.planner
            if planner is None and not cached_range:raise GroqDeferred() if use_groq else InputsNotReady('planner_unavailable')
            try:
                raw_rows=json.loads(blob)
                if cached_range:
                    from hosted_visual_planner import range_data
                    range_data(raw_rows,index)
                else:planner.preflight(raw_rows,index)
            except VisualInputIssue:raise
            except Exception:raise InputsNotReady('visual_audio_revision_invalid') from None
            if cached_range:
                from hosted_visual_planner import restore_range_plan,RANGE_PROTOCOL_REVISION
                beats=restore_range_plan(raw_rows,index,PlannerCheckpoint(self.queue,self.metadata,self.backend,self.key,row,RANGE_PROTOCOL_REVISION))
            elif use_groq:
                from hosted_groq_review import GroqIssue
                try:
                    checkpoint=GroqCheckpoint(self.queue,self.metadata,self.backend,self.key,row)
                    if self.stop_event is None:beats=planner.plan_next(raw_rows,index,checkpoint)
                    else:
                        checkpoint.stop_event=self.stop_event;checkpoint.event_allowed=self.event_allowed
                        def still_approved():
                            if not self.event_allowed():return False
                            try:
                                _,tag=self.metadata.read(self.index)
                                return tag==index_tag and self.store.catalog()['chapters'].get(str(row['chapter']),{}).get('version')==row['version'] and not self.queue.already_approved(row['chapter'],row['version'])
                            except Exception:return False
                        beats=planner.plan_next(raw_rows,index,checkpoint,continue_wait=lambda call:checkpoint.wait_for_pacing(self.stop_event,still_approved,call))
                    if beats is None or self.queue.ledger.read()[0].get('groq_usage',{}).get('hold'):raise GroqDeferred()
                except GroqDeferred:raise
                except GroqIssue as exc:
                    self.queue.finish_groq_visual(row,'failed',exc.code);raise GroqDeferred() from None
                except Exception:
                    self.queue.finish_groq_visual(row,'failed','groq_validation_failed');raise GroqDeferred() from None
            else:
                from hosted_visual_planner import protocol_for
                protocol=protocol_for(row)
                if protocol=='whole-chapter-scene-range-v4':
                    from hosted_visual_planner import range_request_payload
                    range_request_payload(raw_rows,index) # complete shape preflight before reserve
                if self.queue is None or not self.queue.reserve_planner(row,protocol=protocol):
                    if self.queue is not None and self.queue.planner_cooldown():raise InputsNotReady('planner_cooldown')
                    raise InputsNotReady('planner_attempt_already_used')
                try:beats=planner.plan(raw_rows,index,checkpoint=PlannerCheckpoint(self.queue,self.metadata,self.backend,self.key,row,protocol),protocol=protocol)
                except VisualInputIssue:raise
                except Exception:raise InputsNotReady('planner_attempt_failed') from None
            plan={'approved':True,'chapter':row['chapter'],'version':row['version'],'cue_hash':row['cue_hash'],'art_revision':row['art_revision'],'beats':beats,'origin':'groq_validated_visual_draft' if use_groq else 'automatic_validated_visual_draft'}
        if not isinstance(plan,dict):raise InputsNotReady('visual_plan_invalid')
        if (plan.get('approved') is not True or plan.get('chapter')!=row['chapter'] or plan.get('version')!=row['version'] or plan.get('cue_hash')!=row['cue_hash'] or plan.get('art_revision')!=row['art_revision']):raise InputsNotReady('visual_plan_unapproved')
        if new_plan:
            from hosted_visual_planner import validated_semantics
            scenes=validated_semantics([c['id'] for c in cues],plan.get('beats'))
        else:scenes=semantic_scenes([c['id'] for c in cues],plan.get('beats'))
        timings=[{k:s[k] for k in ('id','first_cue','last_cue')} for s in scenes]
        if row.get('semantic_bound') and timings!=row['scenes']:raise ArtError('Semantic revision changed')
        refs={}
        for spec,timing in zip(scenes,timings):
            if not isinstance(spec,dict) or set(spec)!={'id','first_cue','last_cue','prompt','negative','characters','seed'} or {k:spec[k] for k in timing}!=timing:raise InputsNotReady('planner_validation_shape' if new_plan else 'visual_plan_invalid')
            if not isinstance(spec['prompt'],str) or not 20<=len(spec['prompt'])<=1600 or not isinstance(spec['negative'],str) or len(spec['negative'])>1000 or type(spec['seed']) is not int or not 0<=spec['seed']<2**32:raise InputsNotReady('planner_validation_prompt' if new_plan else 'visual_plan_invalid')
            cast=spec['characters']
            if not isinstance(cast,list) or len(cast)>3:raise InputsNotReady('planner_validation_reference_region' if new_plan else 'visual_plan_invalid')
            seen=set()
            for item in cast:
                if not isinstance(item,dict) or set(item)!={'id','region'}:raise InputsNotReady('planner_validation_reference_region' if new_plan else 'visual_plan_invalid')
                name=item['id'];box=item['region']
                if not isinstance(name,str) or not re.fullmatch('[a-z0-9_-]{1,48}',name) or name in seen or not isinstance(box,list) or len(box)!=4 or any(type(x) not in (float,int) or not math.isfinite(x) or not 0<=x<=1 for x in box) or not (box[0]<box[2] and box[1]<box[3]):raise InputsNotReady('planner_validation_reference_region' if new_plan else 'visual_plan_invalid')
                seen.add(name)
                if name in refs:continue
                refs[name]=preflight_refs[name] if name in preflight_refs else self._reference(name,index.get('refs',{}).get(name,{}))
        if new_plan:
            try:
                oid=self.backend.reserve()
                with tempfile.TemporaryDirectory(prefix='mh-visual-plan-') as t:
                    p=Path(t)/'plan.enc';p.write_bytes(encode('visual-plan-v1',plan,self.key));self.backend.put(oid,p)
                if self.read('visual-plan-v1',oid)!=plan:raise ArtError('Visual draft readback failure')
                index.setdefault('plans',{})[f"{row['chapter']}:{row['version']}"]=oid
                self.metadata.replace(self.index,encode('visual-inputs-v1',index,self.key),index_tag)
                if use_groq:
                    if self.read('visual-inputs-v1',self.index)!=index:raise ValueError()
                    self.queue.finish_groq_visual(row,'complete')
            except Exception:
                if use_groq:
                    self.queue.finish_groq_visual(row,'storage_uncertain','groq_storage_uncertain');raise GroqDeferred() from None
                raise InputsNotReady('visual_plan_storage_failure') from None
        fingerprint=digest(canonical({'plan':plan,'references':{k:digest(v) for k,v in refs.items()}}))
        return scenes,refs,fingerprint,timings

def verify_bundle(blob,request):
    if not 1<=len(blob)<=MAX_BYTES:raise ArtError('Candidate size exceeds bound')
    from PIL import Image
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names=z.namelist();expected={s['id']+'.webp' for s in request['scenes']}
        if len(names)!=len(set(names)) or set(names)!=expected|{'receipt.json'} or sum(x.file_size for x in z.infolist())>MAX_BYTES:raise ArtError('Candidate bundle coverage mismatch')
        receipt=json.loads(z.read('receipt.json'))
        if receipt.get('request_sha256')!=digest(canonical(request)) or receipt.get('gpu')!='T4' or set(receipt.get('images',{}))!=expected:raise ArtError('Invalid remote visual receipt')
        for name in expected:
            data=z.read(name)
            if digest(data)!=receipt['images'][name]:raise ArtError('Candidate image checksum mismatch')
            with Image.open(io.BytesIO(data)) as im:
                if im.format!='WEBP' or im.size!=(1344,768):raise ArtError('Candidate dimensions mismatch')
                im.load()
        timing=receipt.get('inference_seconds',[])
        if len(timing)!=len(expected) or any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in timing):raise ArtError('Invalid measured inference times')
        prep=receipt.get('prep_seconds')
        if type(prep) not in (int,float) or not math.isfinite(prep) or prep<0:raise ArtError('Invalid setup timing')
        return {'inference_seconds':timing,'prep_seconds':prep,'gpu':'T4'}

def measured_capacity(receipts):
    warm=[];wall=0.;prep=0.;startup=0.;count=0
    for receipt in receipts:
        m=receipt['measurements'];samples=m['inference_seconds']
        count+=len(samples);prep+=m['prep_seconds'];wall+=m.get('batch_wall_seconds',0);startup+=m.get('runtime_start_seconds',0)
        warm.extend(samples[1:] if m['prep_seconds']>1 else samples)
    return {'samples':count,'warm_samples':len(warm),'estimated_warm_images_per_hour':round(3600/(sum(warm)/len(warm)),2) if len(warm)>=3 else None,'measured_batch_wall_seconds':round(wall,2),'measured_model_prep_seconds':round(prep,2),'measured_runtime_start_seconds':round(startup,2),'measured_total_runtime_and_batch_seconds':round(startup+wall,2),'quota_guaranteed':False}

class CandidateStore:
    def __init__(self,backend,key):self.backend=backend;self.key=key
    def domain(self,row,receipt):return f"visual-candidate-v1:{row['chapter']}:{row['version']}:{row['art_revision']}:{receipt['start']}:{receipt['end']}:{receipt['request_hash']}"
    def reserve(self,row,request,blob,plan_hash):
        measurements=verify_bundle(blob,request)
        receipt={'id':self.backend.reserve(),'sha256':digest(blob),'bytes':len(blob),'start':request['start'],'end':request['end'],'plan_hash':plan_hash,'request_hash':digest(canonical(request)),'measurements':measurements}
        return receipt
    def upload(self,row,receipt,blob):
        if len(blob)!=receipt['bytes'] or digest(blob)!=receipt['sha256']:raise ArtError('Candidate reservation mismatch')
        with tempfile.TemporaryDirectory(prefix='mh-candidate-') as t:
            p=Path(t)/'candidate.enc';p.write_bytes(cipher(self.key,self.domain(row,receipt),blob));self.backend.put(receipt['id'],p)
        if self.read(row,receipt)!=blob:raise ArtError('Candidate readback mismatch')
        return receipt
    def save(self,row,request,blob,plan_hash):
        return self.upload(row,self.reserve(row,request,blob,plan_hash),blob)
    def read(self,row,r):
        with tempfile.TemporaryDirectory(prefix='mh-candidate-read-') as t:
            p=Path(t)/'candidate.enc';self.backend.get(_id(r['id']),p)
            if p.stat().st_size>MAX_BYTES+32:raise ArtError('Candidate ciphertext too large')
            b=uncipher(self.key,self.domain(row,r),p.read_bytes())
        if len(b)!=r['bytes'] or digest(b)!=r['sha256']:raise ArtError('Candidate checksum mismatch')
        return b

def scene_request(model,scenes,start,end,repair=0):
    selected=scenes[start:end]
    if repair:
        if end!=start+1 or type(repair) is not int or not 1<=repair<=5:raise ArtError('Invalid scene repair')
        selected=[dict(selected[0],seed=(selected[0]['seed']+repair*104729)%2147483647)]
    return {'model':model,'start':start,'end':end,'scenes':selected}

class VisualWorker:
    def __init__(self,queue,inputs,storage,session_factory,model):
        self.queue=queue;self.inputs=inputs;self.storage=storage;self.session_factory=session_factory;self.model=model
    def run_one(self):
        for row in self.queue.pending():
            try:scenes,refs,plan_hash,timings=self.inputs.prepare(row)
            except GroqDeferred:continue
            except VisualInputIssue as exc:
                changed=self.queue.wait_for_inputs(row,exc.phase,code=exc.code)
                if changed:LOG.info('Mount Hua visual input hold chapter=%d category=%s',row['chapter'],changed.get('visual_input_error',exc.code))
                continue
            except Exception:
                if self.queue.wait_for_inputs(row,code='visual_input_invalid'):LOG.info('Mount Hua visual input hold chapter=%d category=visual_input_invalid',row['chapter'])
                continue
            plan_hash=digest(canonical({'inputs':plan_hash,'model':self.model}))
            if row.get('candidate_plan_hash',plan_hash)!=plan_hash:self.queue.wait_for_inputs(row,code='visual_plan_invalid');continue
            row=self.queue.bind_semantic(row,timings) if not row.get('semantic_bound') else row
            if not row:continue
            from hosted_cf_forward_chain import forward_plan_preferred
            if forward_plan_preferred(self.queue.ledger.read()[0],row):
                if callable(getattr(self,'cf_forward_wake',None)):self.cf_forward_wake()
                return False
            self.queue.wait_for_inputs(row,'waiting_free_gpu')
            claim=self.queue.claim_free_colab(job=row['job'],expected_revision=row['art_revision'])
            if not claim:self.queue.wait_for_inputs(row,'waiting_free_gpu');return False
            row=claim;session=None;failed=False;startup=0.;allocation_pending=False
            try:
                if self.queue.audio_pending(row['chapter']):return True
                covered=0
                for receipt in row.get('candidate_batches',[]):
                    if receipt['start']!=covered or receipt['plan_hash']!=plan_hash:raise ArtError('Candidate resume coverage conflict')
                    request=scene_request(self.model,scenes,receipt['start'],receipt['end'])
                    if digest(canonical(request))!=receipt['request_hash']:raise ArtError('Candidate resume input mismatch')
                    verify_bundle(self.storage.read(row,receipt),request);covered=receipt['end']
                if covered!=row['done']:raise ArtError('Unverified prior visual checkpoint')
                for name,entry in row.get('candidate_repairs',{}).items():
                    r=entry['receipt'];i=r['start'];request=scene_request(self.model,scenes,i,i+1,entry['attempt'])
                    if scenes[i]['id']!=name or r['end']!=i+1 or r['plan_hash']!=plan_hash or digest(canonical(request))!=r['request_hash']:raise ArtError('Candidate repair mismatch')
                    verify_bundle(self.storage.read(row,r),request)
                # A completed upload with a lost response is recovered by exact reserved ID, not rerendered.
                pending=row.get('candidate_upload')
                if pending:
                    r=pending['receipt'];i=r['start'];repair=pending.get('repair',0)
                    request=scene_request(self.model,scenes,i,r['end'],repair)
                    if r['plan_hash']!=plan_hash or digest(canonical(request))!=r['request_hash']:raise ArtError('Reserved candidate input changed')
                    try:verify_bundle(self.storage.read(row,r),request)
                    except ArchiveMissing:
                        # Distinguish missing reserved object from a missing/unauthorized archive folder.
                        if hasattr(self.storage.backend,'verify_folder'):self.storage.backend.verify_folder()
                        row=self.queue.clear_missing_candidate_upload(row,pending)
                    else:row=self.queue.commit_candidate_upload(row,pending)
                if row['done']<row['total'] or row.get('repair_pending'):
                    session=self.session_factory(row)
                    allocation_pending=True;started=time.monotonic();session.start(refs);startup=time.monotonic()-started;allocation_pending=False
                while (row['done']<row['total'] or row.get('repair_pending')) and not self.queue.audio_pending(row['chapter']):
                    repair=0
                    if row['done']<row['total']:start=row['done']
                    else:
                        name,repair=next(iter(row['repair_pending'].items()))
                        start=next(i for i,s in enumerate(scenes) if s['id']==name)
                    end=start+1
                    request=scene_request(self.model,scenes,start,end,repair)
                    t=time.monotonic();b=session.render(request)
                    if repair:
                        with zipfile.ZipFile(io.BytesIO(b)) as z:h=digest(z.read(scenes[start]['id']+'.webp'))
                        if h in {e['review']['image_sha256'] for e in row.get('qa_rejected_history',{}).get(scenes[start]['id'],[])}:raise ArtError('Repair reproduced a previously rejected image')
                    receipt=self.storage.reserve(row,request,b,plan_hash)
                    receipt['measurements']['batch_wall_seconds']=time.monotonic()-t
                    receipt['measurements']['runtime_start_seconds']=startup;startup=0.
                    pending={'receipt':receipt,'repair':repair,'scene':scenes[start]['id']}
                    row=self.queue.reserve_candidate_upload(row,pending)
                    self.storage.upload(row,receipt,b)
                    row=self.queue.commit_candidate_upload(row,pending)
            except Exception as exc:
                failed=True;details=allocation_details(exc)
                if details or allocation_pending:
                    code='colab_allocate_'+details['provider_status'].lower() if details else 'colab_allocation_uncertain'
                    record_hold(self.queue.ledger,code,details)
            finally:
                try:released=session is None or session.close()
                except Exception:released=False
                if not released:record_hold(self.queue.ledger,'runtime_cleanup_unconfirmed')
                if released:
                    if not failed and row['done']==row['total'] and not row.get('repair_pending') and not row.get('candidate_upload'):self.queue.finish_candidates(row,runtime_released=True)
                    else:self.queue.release(row,runtime_released=True,failed=failed)
            return True
        return False

def configured_visual_worker(queue,archive,ledger):
    if queue is None or os.getenv('MOUNT_HUA_FREE_VISUAL_WORKER')!='1':return None
    index=os.getenv('MOUNT_HUA_VISUAL_INPUTS_ID','')
    model={'base_revision':os.getenv('MOUNT_HUA_VISUAL_MODEL_REVISION',''),'adapter_revision':os.getenv('MOUNT_HUA_VISUAL_ADAPTER_REVISION','')}
    from hosted_colab_visual_session import RemoteVisualSession
    from hosted_visual_planner import configured_planner
    try:planner=configured_planner()
    except ArtError:planner=None
    from hosted_groq_review import configured_client,GroqIssue
    from hosted_visual_planner import GroqVisualPlanner
    try:client=configured_client('visual');groq=GroqVisualPlanner(client) if client else None
    except GroqIssue:groq=None
    return VisualWorker(queue,ApprovedInputs(ledger.transport,archive.backend,ledger.key,index,archive,queue.store,planner,queue,all(revision(v) for v in model.values()),groq),CandidateStore(archive.backend,ledger.key),RemoteVisualSession,model)
