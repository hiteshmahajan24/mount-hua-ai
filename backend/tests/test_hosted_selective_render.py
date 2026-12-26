import hashlib,json,tempfile,zipfile,wave,io,unittest
from pathlib import Path
from hosted_qwen_render import build_manifest
from hosted_selective_render import stage_selective
from services.private_archive import ArchiveError,validate
from colab_batch_driver import QWEN_REV

def cue(text,speaker='Alice',voice='am_fenrir'):
    return {'speaker':speaker,'text':text,'spoken_text':text,'emotion':'neutral','voice':voice}
def wav():
    buf=io.BytesIO()
    with wave.open(buf,'wb') as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(24000);w.writeframes(bytes([10,0])*2400)
    return buf.getvalue()
def bundle(path,manifest):
    items=[]
    with zipfile.ZipFile(path,'x') as z:
        for a in manifest['artifacts']:
            data=wav();name=a['slot']+'.wav'
            item={'slot':a['slot'],'engine':a['engine'],'text_sha256':hashlib.sha256(a['text'].encode()).hexdigest(),'file':name,
                  'attribution':{'model_revision':QWEN_REV+'0'*33,'voice':a['voice'],'expression_sha256':a['expression_sha256']},
                  'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}
            z.writestr(name,data);items.append(item)
        z.writestr('manifest.json',json.dumps({'schema':'audiostudio-colab-artifacts-v1','job':manifest['job'],'noncommercial':True,'artifacts':items}))
    return path
class TestSelectiveRender(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.work=self.root/'work';self.work.mkdir()
        self.old=[cue('One.'),cue('Two.')]
        self.new=[cue('One.'),cue('Two changed.'),cue('Three.')]
        self.oldzip=bundle(self.root/'old.zip',build_manifest(self.old,'a'*32))
    def test_only_changed_submitted_and_exact_order_staged(self):
        calls=[]
        def mock_renderer(work,manifest,progress):
            calls.append([a['slot'] for a in manifest['artifacts']]);return bundle(work/'auto-colab-test.zip',manifest)
        out=stage_selective(295,self.new,self.old,self.oldzip,self.work,renderer=mock_renderer)
        self.assertEqual(calls,[['qwen-0002','qwen-0003']])
        validate(out,295)
        cues=json.loads((out/'timestamps.json').read_text())
        self.assertEqual([c['text'] for c in cues],[x['text'] for x in self.new])
        self.assertTrue(all(a['end']<=b['start'] for a,b in zip(cues,cues[1:])))
        self.assertTrue((out/'audio.mp3').stat().st_size>0)
        self.assertEqual(stage_selective(295,self.new,self.old,self.oldzip,self.work,renderer=lambda *a: self.fail('Duplicate render')),out)
    def test_resume_reuses_existing_verified_changed_bundle(self):
        def interrupted(work,manifest,progress):
            bundle(work/'auto-colab-recovered.zip',manifest)
            raise RuntimeError('interrupted after verified bundle download')
        with self.assertRaises(RuntimeError):stage_selective(295,self.new,self.old,self.oldzip,self.work,renderer=interrupted)
        with self.assertRaises(ArchiveError):stage_selective(295,self.new,self.old,self.oldzip,self.work,renderer=lambda *a:self.fail('Unexpected retry'))
        out=stage_selective(295,self.new,self.old,self.oldzip,self.work,resume=True,renderer=lambda *a:self.fail('Recovered complete bundle should be reused'))
        validate(out,295)
    def test_wrong_old_text_never_reused(self):
        with self.assertRaises(ArchiveError):stage_selective(295,self.new,[cue('Wrong.'),cue('Two.')],self.oldzip,self.work,renderer=lambda *a:self.fail('GPU should not run'))
if __name__=='__main__':unittest.main()

