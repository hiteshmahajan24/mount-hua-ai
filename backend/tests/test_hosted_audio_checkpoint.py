import hashlib,json,tempfile,unittest,zipfile,wave,io
from pathlib import Path
from unittest.mock import patch
from hosted_audio_checkpoint import AudioCheckpoints,canonical,digest
from hosted_colab_client import render_manifest
from hosted_qwen_render import build_manifest
from hosted_render_jobs import JobLedger
from hosted_catalog import encode
from services.private_archive import ArchiveError,ArchiveMissing

class Meta:
    def __init__(self,key,ch,jid):
        self.rev=0;self.blob=encode('jobs',{'schema':1,'jobs':{str(ch):{'job':jid,'state':'running','chapter':ch}}},key)
    def read(self,id):return self.blob,str(self.rev)
    def replace(self,id,blob,etag):
        assert etag==str(self.rev);self.blob=blob;self.rev+=1
class Backend:
    def __init__(self):self.files={};self.reserves=0;self.puts=0
    def reserve(self):self.reserves+=1;return 'object-'+str(self.reserves)
    def put(self,id,p):self.puts+=1;self.files.setdefault(id,p.read_bytes())
    def get(self,id,p):
        if id not in self.files:raise ArchiveMissing('missing')
        p.write_bytes(self.files[id])
def make_bundle(path,manifest,*,bad_seed=False):
    raw=io.BytesIO()
    with wave.open(raw,'wb') as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(24000);f.writeframes((b'\x01\x00')*4800)
    wav=raw.getvalue();items=[]
    with zipfile.ZipFile(path,'w') as z:
        for i,a in enumerate(manifest['artifacts']):
            name=a['slot']+'.wav';z.writestr(name,wav)
            items.append({'slot':a['slot'],'file':name,'engine':a['engine'],'text_sha256':digest(a['text'].encode()),'bytes':len(wav),'sha256':digest(wav),'attribution':{'model_revision':'0c0e305'+'f'*33,'seed':790+i if bad_seed else 791+i,'expression_sha256':a['expression_sha256'],'voice':a['voice']}})
        z.writestr('manifest.json',json.dumps({'schema':'audiostudio-colab-artifacts-v1','job':manifest['job'],'noncommercial':True,'request_sha256':digest(canonical(manifest)),'artifacts':items}))
class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.plan=[{'text':f'Line {i}','spoken_text':f'Line {i}','speaker':'Narrator','voice':'am_adam','emotion':'neutral'} for i in range(6)]
        self.jid='b'*32;self.ch=301;key=b'a'*32;self.backend=Backend();self.ledger=JobLedger(Meta(key,self.ch,self.jid),key,'ledger')
        self.manifest=build_manifest(self.plan,self.jid)
        self.parts=[{**self.manifest,'artifacts':self.manifest['artifacts'][i:i+4]} for i in range(0,6,4)]
    def checkpoint(self,plan=None):
        cp=AudioCheckpoints(self.ledger,self.backend,self.ch,self.jid,self.plan if plan is None else plan);cp.init(self.manifest,self.parts);return cp
    def test_restart_restores_only_verified_batches(self):
        with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b:
            cp=self.checkpoint();p=Path(a)/'p.zip';make_bundle(p,self.parts[0]);cp.save(0,self.parts[0],p)
            self.assertEqual(self.backend.reserves,1);self.assertEqual(self.backend.puts,1);self.assertNotIn(b'Line 0',next(iter(self.backend.files.values())))
            cp=self.checkpoint();q=Path(b)/'restored.zip';self.assertTrue(cp.restore(0,self.parts[0],q));self.assertEqual(q.read_bytes(),p.read_bytes())
            self.assertFalse(cp.restore(1,self.parts[1],Path(b)/'missing.zip'));self.assertEqual(self.backend.puts,1)
    def test_all_complete_no_gpu_and_exact_merge(self):
        with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b:
            cp=self.checkpoint()
            for i,m in enumerate(self.parts):
                p=Path(a)/f'p{i}.zip';make_bundle(p,m);cp.save(i,m,p)
            from bundle_verify import verify_bundle
            with patch('hosted_colab_client.eligible_t4') as eligible,patch('hosted_colab_client.call') as call:
                result=render_manifest(Path(b),self.manifest,checkpoints=AudioCheckpoints(self.ledger,self.backend,self.ch,self.jid,self.plan));eligible.assert_not_called();call.assert_not_called()
            _,items,extra=verify_bundle(result,self.manifest);self.assertEqual(len(items),6);self.assertEqual(extra,[])
    def test_restarted_final_stitch_preserves_exact_audio_and_cues(self):
        from hosted_qwen_render import render
        from hosted_colab_client import merge_audio_parts
        with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b,tempfile.TemporaryDirectory() as c:
            cp=self.checkpoint();parts=[]
            for i,m in enumerate(self.parts):
                p=Path(a)/f'p{i}.zip';make_bundle(p,m);cp.save(i,m,p);parts.append((p,m))
            original=merge_audio_parts(Path(a),self.manifest,parts)
            baseline,base_duration=render(self.ch,self.plan,self.jid,Path(b),lambda *args:None,bundle_override=original)
            with patch('hosted_colab_client.eligible_t4') as eligible,patch('hosted_colab_client.call') as call:
                restored,duration=render(self.ch,self.plan,self.jid,Path(c),lambda *args:None,checkpoints=AudioCheckpoints(self.ledger,self.backend,self.ch,self.jid,self.plan));eligible.assert_not_called();call.assert_not_called()
            for n in ('audio.mp3','timestamps.json','captions.srt'):
                self.assertEqual((baseline/n).read_bytes(),(restored/n).read_bytes())
            self.assertEqual(duration,base_duration)
            cues=json.loads((restored/'timestamps.json').read_text())
            self.assertTrue(all(abs(b['start']-a['end']-.15)<1e-8 for a,b in zip(cues,cues[1:])))
    def test_interrupted_upload_ack_reuses_reserved_object(self):
        with tempfile.TemporaryDirectory() as a:
            cp=self.checkpoint();p=Path(a)/'p.zip';make_bundle(p,self.parts[0])
            with patch.object(cp,'_finish',side_effect=ArchiveError('crash')):
                with self.assertRaises(ArchiveError):cp.save(0,self.parts[0],p)
            cp=self.checkpoint();q=Path(a)/'read.zip';self.assertTrue(cp.restore(0,self.parts[0],q));self.assertEqual(self.backend.puts,1)
            self.assertEqual(self.ledger.read()[0]['jobs'][str(self.ch)]['audio_checkpoints']['receipts']['0']['state'],'verified')
    def test_tampering_or_source_change_fails_closed(self):
        with tempfile.TemporaryDirectory() as a:
            cp=self.checkpoint();p=Path(a)/'p.zip';make_bundle(p,self.parts[0]);cp.save(0,self.parts[0],p)
            with self.assertRaises(ArchiveError):self.checkpoint([{**x,'speaker':'Changed'} for x in self.plan])
            oid=next(iter(self.backend.files));blob=self.backend.files[oid];self.backend.files[oid]=blob[:-1]+bytes([blob[-1]^1])
            with self.assertRaises(ArchiveError):self.checkpoint().restore(0,self.parts[0],Path(a)/'bad.zip')
    def test_incorrect_voice_seed_rejected(self):
        with tempfile.TemporaryDirectory() as a:
            p=Path(a)/'bad.zip';make_bundle(p,self.parts[0],bad_seed=True)
            with self.assertRaises(ArchiveError):self.checkpoint().save(0,self.parts[0],p)
            self.assertEqual(self.backend.reserves,0)
if __name__=='__main__':unittest.main()
