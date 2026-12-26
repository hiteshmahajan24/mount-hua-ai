"""Owner-private source archive revision staging. No upload unless explicitly asked.

Never writes existing source/cat/progress objects. Local staging uses exact
reviewed receipts, preserves every raw/legacy plan, authenticates encryption
and records a separate new-object reservation/readback receipt for recovery.
"""
import argparse,base64,hashlib,json,os,re,tempfile,uuid
from pathlib import Path
from hosted_sources import SourceArchive,encode_sources,decode_sources
from provision_hosted import checked_file,exclusive,GoogleProvisionAPI
from services.private_archive import ArchiveError,_id,sha,load

def stable(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()
def source_key(root):
    k=base64.b64decode(checked_file(root,'archive-key.b64').read_bytes().strip(),validate=True)
    if len(k)!=32:raise ArchiveError('Invalid existing archive key')
    return k
def verify_reviewed(doc,key,chapters):
    source=SourceArchive(None,key,'local_source');source.cached=doc
    summary={}
    for ch in chapters:
        plan=source.render_plan(ch)
        cast=doc.get('cast_reviews',{}).get(str(ch))
        if not cast or cast.get('remaining_collisions')!=[]:raise ArchiveError('Chapter scene cast receipt incomplete')
        if any(c['attribution']['confidence']=='unresolved' for c in plan):raise ArchiveError('Unresolved speaker cue in staged source')
        summary[str(ch)]={'cue_count':len(plan),'source_sha256':doc['local_speaker_reviews'][str(ch)]['source_sha256']}
    return summary
def safe_chapters(chapters):
    chapters=sorted(set(chapters))
    if not chapters or len(chapters)>50 or any(type(c)!=int or not 296<=c<=999999 for c in chapters):
        raise ArchiveError('Only explicitly selected future chapters >=296 are permitted')
    return chapters

def stage_revision(root,chapters):
    root=Path(root).resolve(strict=True);chapters=safe_chapters(chapters)
    key=source_key(root)
    prior=checked_file(root,'source-package.enc')
    old=load(checked_file(root,'source-archive-receipt.json'))
    if old.get('state')!='verified' or sha(prior)!=old.get('sha256'):raise ArchiveError('Original local source package does not match verified archive receipt')
    old_id=_id(old['object_id'])
    doc=decode_sources(prior.read_bytes(),key)
    if old.get('raw_count')!=len(doc['raw']) or old.get('analyzed_count')!=len(doc['plans']):raise ArchiveError('Original source counts do not match verified archive')
    source_digest=stable({'raw':doc['raw'],'plans':doc['plans']})
    hashes={}
    for ch in chapters:
        for kind,prefix in (('local_speaker_reviews','speaker-local-review'),('cast_reviews','speaker-cast-review')):
            f=checked_file(root,f'{prefix}-{ch}.private.json')
            review=load(f);target=doc.setdefault(kind,{})
            if not isinstance(target,dict):raise ArchiveError('Invalid existing review index')
            existing=target.get(str(ch))
            if existing is not None and existing!=review:raise ArchiveError('A different source review exists; no overwrite')
            target[str(ch)]=review;hashes[f'{prefix}-{ch}']=sha(f)
        if str(ch) in doc.get('speaker_reviews',{}):raise ArchiveError('Conflicting independent review; no overwrite')
    summary=verify_reviewed(doc,key,chapters)
    if stable({'raw':doc['raw'],'plans':doc['plans']})!=source_digest:raise ArchiveError('Original source content changed')
    fingerprint=stable({'prior':old['sha256'],'reviews':hashes,'chapters':chapters})
    filename='source-revision-'+fingerprint[:24]+'.enc'
    path=checked_file(root,filename)
    if not path.exists():exclusive(path,encode_sources(doc,key))
    path=checked_file(root,filename)
    if decode_sources(path.read_bytes(),key)!=doc:raise ArchiveError('New encrypted source revision failed exact decrypt/readback')
    receipt={'schema':1,'state':'local_staged_not_uploaded','file':filename,'cipher_sha256':sha(path),'prior_cipher_sha256':old['sha256'],'prior_object_id':old_id,
             'raw_count':len(doc['raw']),'analyzed_count':len(doc['plans']),'chapters':chapters,'review_hashes':hashes,'verified_chapters':summary}
    rp=checked_file(root,'source-revision-'+fingerprint[:24]+'.receipt.json')
    if rp.exists():
        if load(rp)!=receipt:raise ArchiveError('Conflicting staged-source receipt; no overwrite')
    else:exclusive(rp,json.dumps(receipt,separators=(',',':'),ensure_ascii=False).encode('utf8'))
    checked_file(root,rp.name)
    return receipt
def verify_stage(root,receipt):
    if not isinstance(receipt,dict) or receipt.get('state')!='local_staged_not_uploaded' or not re.fullmatch(r'source-revision-[0-9a-f]{24}\.enc',receipt.get('file','')):raise ArchiveError('Invalid local stage receipt')
    expected=stage_revision(root,receipt.get('chapters',[]))
    if expected!=receipt:raise ArchiveError('Staging receipt no longer matches verified review and source')
    return checked_file(root,receipt['file']),source_key(root)

def publish_revision(root,receipt,backend,*,confirm_owner_private=False):
    """Optional explicitly approved new-object-only publication; no deployment.
    Do not call from the stage-only workflow.
    """
    if confirm_owner_private is not True:raise ArchiveError('Explicit owner-private new-source revision approval required')
    root=Path(root).resolve(strict=True)
    path,key=verify_stage(root,receipt);stem=path.stem
    rp=checked_file(root,stem+'.upload-receipt.json')
    backend.verify_folder()
    upload=load(rp) if rp.exists() else None
    identity={'schema':1,'stage_cipher_sha256':receipt['cipher_sha256'],'prior_object_id':receipt['prior_object_id'],'chapters':receipt['chapters']}
    if upload is None:
        new_id=_id(backend.reserve())
        if new_id==_id(receipt['prior_object_id']):raise ArchiveError('Reserved source ID collided with old object')
        upload={**identity,'new_object_id':new_id,'state':'reserved_new_source_object'}
        exclusive(rp,json.dumps(upload,separators=(',',':')).encode('utf8'))
    elif any(upload.get(k)!=v for k,v in identity.items()) or upload.get('state') not in ('reserved_new_source_object','verified_new_source_object'):
        raise ArchiveError('Conflicting new-source reservation; no overwrite')
    new_id=_id(upload['new_object_id'])
    if new_id==receipt['prior_object_id']:raise ArchiveError('New object is the existing source ID')
    if upload['state']=='reserved_new_source_object':backend.put(new_id,path)
    backend.verify_object(new_id)
    with tempfile.TemporaryDirectory(prefix='.source-readback-',dir=root) as t:
        readback=Path(t)/'source.enc';backend.get(new_id,readback)
        if sha(readback)!=receipt['cipher_sha256'] or decode_sources(readback.read_bytes(),key)!=decode_sources(path.read_bytes(),key):raise ArchiveError('New owner-private source readback could not be authenticated')
    final={**identity,'new_object_id':new_id,'state':'verified_new_source_object'}
    if upload!=final:
        tmp=checked_file(root,stem+'.upload-receipt-'+uuid.uuid4().hex+'.pending')
        exclusive(tmp,json.dumps(final,separators=(',',':')).encode('utf8'));os.replace(tmp,rp)
    checked_file(root,rp.name)
    return final

def main():
    p=argparse.ArgumentParser();p.add_argument('--state-dir',type=Path,required=True);p.add_argument('--chapter',type=int,action='append',required=True)
    p.add_argument('--publish-new-object',action='store_true');p.add_argument('--confirm-owner-private',action='store_true')
    a=p.parse_args();root=a.state_dir.resolve(strict=True)
    # Verify the existing provision marker and protected files, never generate
    # a new key, grant or folder as part of source revision staging.
    checked_file(root,'provision-state.json')
    receipt=stage_revision(root,a.chapter)
    print(json.dumps({'state':receipt['state'],'file':receipt['file'],'chapters':receipt['verified_chapters'],'cipher_sha256':receipt['cipher_sha256']}))
    if a.publish_new_object:
        if not a.confirm_owner_private:raise ArchiveError('Explicit new private Drive object confirmation required')
        config=load(checked_file(root,'render-config.json'))
        backend=GoogleProvisionAPI(checked_file(root,'drive-oauth.json')).backend(config['MOUNT_HUA_DRIVE_FOLDER_ID'])
        result=publish_revision(root,receipt,backend,confirm_owner_private=True)
        # Identifier is stored only in owner-private receipt for deployment;
        # no raw credential, URL or source text appears in terminal.
        print(json.dumps({'state':result['state'],'chapters':result['chapters'],'receipt_file':Path(receipt['file']).stem+'.upload-receipt.json'}))
if __name__=='__main__':
    try:main()
    except Exception as e:print('Source revision stopped:',type(e).__name__,str(e) if isinstance(e,ArchiveError) else 'Check local owner-only provisioning state.');raise SystemExit(2)

