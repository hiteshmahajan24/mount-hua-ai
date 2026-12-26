"""Owner-local stage of reviewed chapter; preview is read-only, no publication."""
import argparse,base64,json,os,sys
from pathlib import Path
from hosted_sources import decode_sources,SourceArchive
from hosted_selective_render import prepare_selection,stage_selective
from services.private_archive import ArchiveError

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--state-dir',type=Path,required=True)
    p.add_argument('--chapter',type=int,required=True)
    p.add_argument('--old-bundle',type=Path,required=True)
    p.add_argument('--execute',action='store_true')
    p.add_argument('--confirm-free-colab',action='store_true')
    p.add_argument('--resume',action='store_true')
    p.add_argument('--local-colab-module-dir',type=Path)
    a=p.parse_args()
    if not 1<=a.chapter<=999999:raise ArchiveError('Invalid chapter')
    state=a.state_dir.resolve(strict=True)
    old=a.old_bundle.resolve(strict=True)
    if not old.is_relative_to(state) or not state.is_dir():raise ArchiveError('Use the existing owner-private provision directory and bundle within it')
    key=base64.b64decode((state/'archive-key.b64').read_text().strip(),validate=True)
    original=decode_sources((state/'source-package.enc').read_bytes(),key)
    ch=str(a.chapter)
    local=json.loads((state/f'speaker-local-review-{ch}.private.json').read_text(encoding='utf8'))
    cast=json.loads((state/f'speaker-cast-review-{ch}.private.json').read_text(encoding='utf8'))
    # Private in-memory review only: never update Drive, source archive, catalog,
    # progress, or existing live media in this CLI.
    original.setdefault('local_speaker_reviews',{})[ch]=local
    original.setdefault('cast_reviews',{})[ch]=cast
    source=SourceArchive(None,key,'source_id');source.cached=original
    plan=source.render_plan(a.chapter);legacy=original['plans'][ch]
    selection=prepare_selection(a.chapter,plan,legacy,old)
    print(json.dumps({'chapter':a.chapter,'new_version':selection['job'],'cue_count':len(plan),'exact_reusable':len(selection['reusable']),'new_gpu_cues':len(selection['changed']['artifacts']),'stage_only':True}))
    if not a.execute:return
    if a.confirm_free_colab is not True:raise ArchiveError('Explicit free-only Colab confirmation required')
    if a.local_colab_module_dir:
        # Existing owner-authorized local AudioStudio Colab credential, in memory
        # only; no new OAuth client, token output, key rotation or paid fallback.
        directory=a.local_colab_module_dir.resolve(strict=True)
        sys.path.insert(0,str(directory))
        import colab_connection as local_colab
        client=local_colab._client();token=local_colab._read(local_colab.TOKEN)
        if set(token.get('scope',local_colab.SCOPE).split())!={local_colab.SCOPE}:raise ArchiveError('Unexpected Colab scope')
        os.environ['MOUNT_HUA_COLAB_CREDENTIAL_B64']=base64.b64encode(json.dumps({'client_id':client['client_id'],'client_secret':client['client_secret'],'refresh_token':token['refresh_token'],'scope':local_colab.SCOPE}).encode()).decode()
    work=state/f'ReviewedChapter{ch}-{selection["job"]}'
    work.mkdir(exist_ok=True)
    staged=stage_selective(a.chapter,plan,legacy,old,work,resume=a.resume,progress=lambda phase:print(phase,flush=True))
    print('Verified staging completed; no Drive upload or live publication.')
if __name__=='__main__':
    try:main()
    except ArchiveError as e:print(str(e));raise SystemExit(2)
    except Exception as e:print('Selective staging stopped:',type(e).__name__);raise SystemExit(2)

