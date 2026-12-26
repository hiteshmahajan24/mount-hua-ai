"""Local-only selective Qwen stage: verified reuse, changed-only Colab, no publication."""
import hashlib,json,os,tempfile,uuid,zipfile,re
from pathlib import Path
from collections import defaultdict
from hosted_qwen_render import build_manifest,render
from hosted_colab_client import render_manifest
from bundle_verify import bundle_meta,verify_bundle
from colab_batch_driver import QWEN_REV,QWEN_MODEL
from services.private_archive import ArchiveError,atomic,load,sha,validate

def stable(doc):
    return hashlib.sha256(json.dumps(doc,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()
def expected_key(a):
    return (a['engine'],hashlib.sha256(a['text'].encode('utf8')).hexdigest(),a['expression_sha256'],a['voice'])
def artifact_key(a):
    return (a['engine'],a['text_sha256'],a['attribution']['expression_sha256'],a['attribution']['voice'])
def checked_bundle(path,manifest):
    try:
        meta,items,extra=verify_bundle(path,manifest)
        if extra or len(items)!=len(manifest['artifacts']):raise ValueError()
        revisions={x['attribution'].get('model_revision','') for x in items}
        if len(revisions)!=1:raise ValueError()
        rev=next(iter(revisions))
        if not isinstance(rev,str) or not re.fullmatch(r'[0-9a-f]{40}',rev) or not rev.startswith(QWEN_REV):raise ValueError()
        return items,rev
    except (ValueError,AssertionError,KeyError,TypeError,OSError,zipfile.BadZipFile):raise ArchiveError('Existing bundle is not exact, complete, and pinned to the expected Qwen revision') from None

def prepare_selection(chapter,plan,legacy,old_bundle):
    if any(c.get('attribution',{}).get('confidence')=='unresolved' for c in plan):raise ArchiveError('Selective rendering requires a resolved speaker plan')
    old_bundle=Path(old_bundle)
    try:old_meta=bundle_meta(old_bundle)
    except (ValueError,AssertionError,KeyError,TypeError,OSError,zipfile.BadZipFile):raise ArchiveError('Original private bundle is malformed') from None
    old_manifest=build_manifest(legacy,old_meta['job'])
    old_items,revision=checked_bundle(old_bundle,old_manifest)
    fingerprint=stable({'chapter':chapter,'plan':plan,'old_bundle_sha256':sha(old_bundle),'revision':revision})
    jid=fingerprint[:32]
    full=build_manifest(plan,jid)
    if jid==old_meta['job']:raise ArchiveError('New edition job identity collides with old edition')
    pool=defaultdict(list)
    for item in old_items:pool[artifact_key(item)].append(item)
    reusable={};changed=[]
    for a in full['artifacts']:
        candidates=pool[expected_key(a)]
        if candidates:reusable[a['slot']]=candidates.pop(0)
        else:changed.append(a)
    return {'chapter':chapter,'fingerprint':fingerprint,'job':jid,'revision':revision,'old_job':old_meta['job'],'old_sha256':sha(old_bundle),'full':full,'reusable':reusable,'changed':{**full,'artifacts':changed}}

def _stage_selective(chapter,plan,legacy,old_bundle,work,*,resume=False,renderer=render_manifest,progress=lambda phase:None):
    """Prepare one resumable staged audio version; caller explicitly invokes when GPU idle."""
    work=Path(work);old_bundle=Path(old_bundle)
    if not work.is_dir() or work.is_symlink():raise ArchiveError('Existing private work directory is required')
    select=prepare_selection(chapter,plan,legacy,old_bundle)
    statepath=work/'selective-state.json'
    base={'schema':1,'chapter':chapter,'job':select['job'],'plan_sha256':select['fingerprint'],'old_bundle_sha256':select['old_sha256'],'revision':select['revision'],'reused':len(select['reusable']),'synthesized':len(select['changed']['artifacts'])}
    stage=work/'verified-qwen'
    state=load(statepath) if statepath.exists() else None
    if state is not None and any(state.get(k)!=v for k,v in base.items()):raise ArchiveError('Existing selective workspace belongs to another source/version; no overwrite')
    if stage.exists():
        validate(stage,chapter)
        m=load(stage/'manifest.json')
        if m.get('technical_validation',{}).get('selection')!=base:raise ArchiveError('Existing staged version does not match this plan')
        return stage
    if state and state.get('phase') in ('rendering','failed') and not resume:raise ArchiveError('Interrupted selective stage; explicitly resume after verifying no active Colab runtime')
    if state and state.get('phase')=='complete':raise ArchiveError('Completed stage is missing its verified media')
    atomic(statepath,{**base,'phase':'prepared'})
    try:
        full=select['full'];changed=select['changed'];olditems=select['reusable'];newitems={}
        if changed['artifacts']:
            ready=None
            # A complete downloaded result survives an interrupted process. Verify
            # against the exact changed-subset manifest before considering reuse.
            for candidate in sorted(work.glob('auto-colab-*.zip')):
                if candidate.is_symlink():continue
                try:
                    items,revision=checked_bundle(candidate,changed)
                    if revision!=select['revision']:continue
                    ready=candidate;break
                except ArchiveError:continue
            if ready is None:
                atomic(statepath,{**base,'phase':'rendering'})
                progress(f"Selective render: {base['reused']} exact existing cues, {base['synthesized']} changed cues")
                # Existing official client checks free T4 and all active runtimes
                # before allocation. Its fixed manifest/job hashes resume partials.
                ready=Path(renderer(work,changed,progress))
                if ready.resolve().parent!=work.resolve() or ready.is_symlink():raise ArchiveError('Unexpected changed-bundle location')
                items,revision=checked_bundle(ready,changed)
                if revision!=select['revision']:raise ArchiveError('New and reused cues have different model revisions')
            else:
                items,revision=checked_bundle(ready,changed)
            newitems={x['slot']:x for x in items}
        merged=work/'selective-merged.zip'
        if merged.exists():
            checked_bundle(merged,full)
        else:
            tmp=work/f'.merge-{uuid.uuid4().hex}.zip'
            allmeta=[]
            with zipfile.ZipFile(old_bundle) as prior,zipfile.ZipFile(tmp,'x',compression=zipfile.ZIP_STORED) as dest:
                recent=zipfile.ZipFile(ready) if changed['artifacts'] else None
                try:
                    for a in full['artifacts']:
                        slot=a['slot']
                        source=olditems.get(slot) or newitems.get(slot)
                        if source is None:raise ArchiveError('Missing selective cue')
                        reused=slot in olditems
                        data=(prior if reused else recent).read(source['file'])
                        if len(data)!=source['bytes'] or hashlib.sha256(data).hexdigest()!=source['sha256']:raise ArchiveError('Selected WAV changed after verification')
                        item=dict(source);item.update(slot=slot,file=slot+'.wav')
                        if reused:item['reused_from']={'job':select['old_job'],'slot':source['slot'],'sha256':source['sha256']}
                        dest.writestr(item['file'],data);allmeta.append(item)
                    dest.writestr('manifest.json',json.dumps({'schema':'audiostudio-colab-artifacts-v1','job':full['job'],'noncommercial':True,'request_sha256':stable(full),'artifacts':allmeta,'note':'Verified exact original reuse and changed Qwen cues'},ensure_ascii=False))
                finally:
                    if recent:recent.close()
            checked_bundle(tmp,full)
            if merged.exists():raise ArchiveError('Another selective merge already exists; no overwrite')
            os.replace(tmp,merged)
        # Existing assembly path verifies full bundle and decodes every WAV and
        # final MP3. Assemble within a unique private temp dir, then stage once.
        progress('Assembling complete verified edition and synchronizing subtitles')
        with tempfile.TemporaryDirectory(prefix='.assemble-',dir=work) as t:
            folder,duration=render(chapter,plan,select['job'],Path(t),lambda *a:None,bundle_override=merged)
            cues=load(folder/'timestamps.json')
            if len(cues)!=len(plan) or [c['text'] for c in cues]!=[c['text'] for c in plan] or [c['speaker'] for c in cues]!=[c['speaker'] for c in plan] or any(a['end']>b['start'] for a,b in zip(cues,cues[1:])):
                raise ArchiveError('Final ordered cue coverage or timing failed')
            m=load(folder/'manifest.json');m['technical_validation']['selection']=base
            atomic(folder/'manifest.json',m);validate(folder,chapter)
            if stage.exists():raise ArchiveError('A staged edition already exists; no overwrite')
            os.replace(folder,stage)
        validate(stage,chapter)
        atomic(statepath,{**base,'phase':'complete'})
        return stage
    except Exception:
        atomic(statepath,{**base,'phase':'failed'})
        raise


def stage_selective(chapter,plan,legacy,old_bundle,work,*,resume=False,renderer=render_manifest,progress=lambda phase:None):
    work=Path(work)
    if not work.is_dir() or work.is_symlink():raise ArchiveError('Existing private work directory is required')
    lock=work/'selective.lock'
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:raise ArchiveError('Selective workspace already locked; verify the previous local process and Colab runtime before stale-lock recovery') from None
    try:
        with os.fdopen(fd,'w') as f:f.write(str(os.getpid()))
        return _stage_selective(chapter,plan,legacy,old_bundle,work,resume=resume,renderer=renderer,progress=progress)
    finally:
        lock.unlink(missing_ok=True)
