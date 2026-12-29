"""AudioStudio private Colab artifact batch: authorized noncommercial inputs only.
No local API access, no tunnel, no key in a file, no provider substitution.
Designed from verified individual Fish/MusicGen smoke tests; fresh combined GPU run unverified.
"""
from pathlib import Path
import hashlib,json,re,subprocess,sys,os,shutil,zipfile,uuid
FISH_MODEL='fishaudio/s1-mini'; FISH_REV='f4b445029346701e082b60bb63fcc2d1bb17a0e2'
FISH_SPACE='fishaudio/s1-mini'; FISH_SPACE_REV='78984635e739ec0cd5734e48bbcbaca80cf47233'
MUSIC_MODEL='facebook/musicgen-small'; MUSIC_REV='4c8334b' # official published commit; resolve full SHA and record; original smoke revision not independently recorded
TORCH='2.8.0+cu126'; TRANSFORMERS='4.57.3'
QWEN_MODEL='Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice'; QWEN_REV='0c0e305'
_QWEN_RESOLVED=None
QWEN_VOICES={'Vivian','Serena','Uncle_Fu','Dylan','Eric','Ryan','Aiden','Ono_Anna','Sohee'}
EMOTIONS={'neutral','calm','energetic','excited','overexcited','joyful','nervous','scared','scary','angry','sad','surprised','tender','stern'}
DELIVERIES={'natural','whisper','stutter','shout','breathy','hesitant'}
def qwen_hash(a):
 return hashlib.sha256(json.dumps({"voice":a['voice'],"emotion":a['emotion'],"delivery":a['delivery'],"intensity":float(a['intensity'])},sort_keys=True,separators=(",",":")).encode()).hexdigest()


def sha(data):return hashlib.sha256(data).hexdigest()
def validate(doc, confirm_noncommercial=False):
 assert isinstance(doc,dict) and isinstance(doc.get('job'),str) and re.fullmatch(r'[0-9a-f]{32}',doc['job']), 'Invalid job ID'
 assert doc.get('noncommercial',confirm_noncommercial) is True and confirm_noncommercial is True,'Explicit original/licensed, noncommercial approval required'
 artifacts=doc.get('artifacts');assert isinstance(artifacts,list) and 0<len(artifacts)<=301,'No requested artifacts or unsupported manifest size'
 seen=set()
 for a in artifacts:
  assert isinstance(a,dict) and isinstance(a.get('text'),str) and 0<len(a['text'])<=1200,'Invalid text'
  slot=a.get('slot');assert isinstance(slot,str) and slot not in seen,'Duplicate slot';seen.add(slot)
  assert a.get('endpoint')==f"/jobs/{doc['job']}/artifacts/{slot}",'Endpoint mismatch (not called from Colab)'
  if a.get('engine')==FISH_MODEL:assert re.fullmatch(r'fish-\d{4}',slot) and a.get('referenceAudio') is False,'Only built-in Fish voice, no cloning'
  elif a.get('engine')==QWEN_MODEL:
   assert re.fullmatch(r'qwen-\d{4}',slot) and a.get('referenceAudio') is False
   assert a.get('voice') in QWEN_VOICES and a.get('emotion') in EMOTIONS and a.get('delivery') in DELIVERIES and 0<=float(a.get('intensity'))<=1
   assert a.get('expression_sha256')==qwen_hash(a),'Acting metadata mismatch'
  elif a.get('engine')==MUSIC_MODEL:assert slot=='music' and a.get('originalMusicOnly') is True and len(a['text'])<=1000,'Original music only'
  else:raise ValueError('Unknown external engine; no provider substitution')
 return artifacts

def run(args,cwd=None,env=None,timeout=900):
 subprocess.run([str(x) for x in args],cwd=cwd,env=env,timeout=timeout,check=True)

def prepare(base,need_fish,need_music):
 # Dedicated Colab runtime venv; existing Colab GPU must be explicitly enabled by user.
 assert shutil.disk_usage(base).free>=12*1024**3,'Insufficient temporary disk space'
 assert shutil.which('nvidia-smi') and subprocess.run(['nvidia-smi','-L'],capture_output=True).returncode==0,'GPU runtime not available; stop, no paid fallback'
 venv=base/'venv'; py=venv/'bin/python'
 if not py.exists():run([sys.executable,'-m','venv','--without-pip','--system-site-packages',venv])
 # Same matched CUDA wheel versions as successful Fish run; isolated from base Colab packages.
 run([sys.executable,'-m','pip','--python',py,'install','--index-url','https://download.pytorch.org/whl/cu126',f'torch=={TORCH}','torchaudio==2.8.0+cu126','torchvision==0.23.0+cu126'],timeout=1800)
 deps=[f'transformers=={TRANSFORMERS}','huggingface_hub<1','accelerate','soundfile','numpy','safetensors','sentencepiece']
 if need_fish:deps+=['hydra-core==1.3.2','einx[torch]==0.2.2','vector-quantize-pytorch==1.14.24','descript-audio-codec==1.0.0','descript-audiotools==0.7.2','pytorch-lightning==2.5.5','lightning==2.5.5','loguru','natsort','librosa','pyrootutils','tiktoken','einops','omegaconf','rich','msgpack','ormsgpack','pydub']
 constraints=base/'constraints.txt';constraints.write_text('torch==2.8.0+cu126\ntorchaudio==2.8.0+cu126\ntorchvision==0.23.0+cu126\ntransformers==4.57.3\n',encoding='utf-8');run([sys.executable,'-m','pip','--python',py,'install','--constraint',constraints,*deps],timeout=1800)
 run([py,'-c','import torch,torchaudio; assert torch.cuda.is_available() and torch.__version__.startswith("2.8.0") and torchaudio.__version__.startswith("2.8.0"); print(torch.__version__,torchaudio.__version__,torch.cuda.get_device_name())'])
 return py

def pull_fish(base,token):
 from huggingface_hub import snapshot_download
 weights=Path(snapshot_download(FISH_MODEL,revision=FISH_REV,token=token,local_dir=base/'fish-weights'))
 code=Path(snapshot_download(FISH_SPACE,repo_type='space',revision=FISH_SPACE_REV,token=False,local_dir=base/'fish-source',allow_patterns=['fish_speech/**','tools/**','configs/**','pyproject.toml']))
 assert (weights/'model.pth').stat().st_size==1735122974 and (weights/'codec.pth').stat().st_size==1871099728,'Unexpected checkpoint size'
 assert (code/'fish_speech').is_dir(),'Pinned official CLI unavailable'
 return weights,code

def split_text(text,max_chars=180,max_words=25):
 # Split only at whitespace, prefer sentence endings; never silently truncate.
 words=text.split();chunks=[];cur=[]
 for word in words:
  if cur and (len(' '.join(cur+[word]))>max_chars or len(cur)>=max_words):chunks.append(' '.join(cur));cur=[]
  cur.append(word)
  if len(cur)>=12 and re.search(r'[.!?]["\']?$',word):chunks.append(' '.join(cur));cur=[]
 if cur:chunks.append(' '.join(cur))
 assert ' '.join(chunks)==' '.join(words) and all(chunks)
 return chunks

def fish_render(py,weights,code,text,out,work,index):
 env=dict(os.environ,HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',PYTHONPATH=str(code));env.pop('HF_TOKEN',None)
 parts=split_text(text);wavs=[]
 for i,part in enumerate(parts):
  partdir=work/f'part-{i:04d}';partdir.mkdir();seed=417+index*100+i
  run([py,'-m','fish_speech.models.text2semantic.inference','--text',part,'--checkpoint-path',weights,'--device','cuda','--half','--no-compile','--num-samples','1','--max-new-tokens','220','--seed',str(seed),'--output-dir',partdir],cwd=code,env=env,timeout=900)
  codes=partdir/'codes_0.npy';assert codes.is_file(),'Missing semantic codes';wav=partdir/'part.wav'
  run([py,'-m','fish_speech.models.dac.inference','--input-path',codes,'--output-path',wav,'--checkpoint-path',weights/'codec.pth','--device','cuda'],cwd=code,env=env,timeout=900)
  assert wav.is_file();wavs.append(wav)
 # Exact decoded original outputs, concatenate with 70ms pauses for split text.
 import numpy as np,soundfile as sf
 samples=[];rate=None
 for wav in wavs:
  x,sr=sf.read(wav,dtype='float32',always_2d=True);assert np.isfinite(x).all() and x.shape[1]==1 and 8000<=sr<=48000
  if rate is None:rate=sr
  assert rate==sr
  if samples:samples.append(np.zeros((round(rate*.07),1),dtype=np.float32))
  samples.append(x)
 data=np.concatenate(samples);assert 0.2<=len(data)/rate<=180,'Artifact exceeds endpoint duration; split cue in original job, no truncation'
 peak=float(np.max(np.abs(data)));assert peak>0;data*=min(1,.98/peak)
 sf.write(out,data,rate,subtype='PCM_16')
 return {'model_revision':FISH_REV,'source_revision':FISH_SPACE_REV,'segments':len(parts),'seed_base':417+index*100,'license':'CC BY-NC-SA 4.0'}

def music_render(py,text,out,work):
 # Resolve official model commit to full SHA at run time; prior single smoke exact package pin was not recorded.
 from huggingface_hub import HfApi
 revision=HfApi().model_info(MUSIC_MODEL,revision=MUSIC_REV,token=False).sha
 assert revision.startswith(MUSIC_REV),'Unexpected official MusicGen revision'
 helper=work/'music_driver.py';helper.write_text('''from pathlib import Path\nimport json,sys,torch,soundfile as sf,numpy as np\nfrom transformers import AutoProcessor,MusicgenForConditionalGeneration\na=json.loads(Path(sys.argv[1]).read_text());torch.manual_seed(417);p=AutoProcessor.from_pretrained(a["model"],revision=a["revision"],token=False,trust_remote_code=False);m=MusicgenForConditionalGeneration.from_pretrained(a["model"],revision=a["revision"],token=False,trust_remote_code=False).to("cuda").eval();inputs=p(text=[a["text"]],padding=True,return_tensors="pt").to("cuda");\nwith torch.inference_mode():\n y=m.generate(**inputs,max_new_tokens=256,do_sample=True,guidance_scale=3.0)\nx=y[0].detach().cpu().float().numpy().T;assert np.isfinite(x).all();peak=float(np.max(np.abs(x)));assert peak>0;x*=min(1,.98/peak);sf.write(a["output"],x,m.config.audio_encoder.sampling_rate,subtype="PCM_16")\n''',encoding='utf-8')
 c=work/'music_config.json';c.write_text(json.dumps({'model':MUSIC_MODEL,'revision':revision,'text':text,'output':str(out)}),encoding='utf-8');run([py,helper,c],timeout=900)
 return {'model_revision':revision,'license':'CC BY-NC 4.0','seed':417,'max_new_tokens':256,'note':'Original short music cue; combined driver not previously GPU-tested'}


def qwen_revision():
 # Same immutable model revision, resolved once per runtime process rather than per 4-cue batch.
 global _QWEN_RESOLVED
 if _QWEN_RESOLVED is None:
  from huggingface_hub import HfApi
  rev=HfApi().model_info(QWEN_MODEL,revision=QWEN_REV,token=False).sha
  assert isinstance(rev,str) and re.fullmatch(r'[0-9a-f]{40}',rev) and rev.startswith(QWEN_REV)
  _QWEN_RESOLVED=rev
 return _QWEN_RESOLVED

def qwen_batch(base, entries, outdir, shared_base=None):
 print('QWEN_STAGE_MODEL_RESOLUTION',flush=True)
 rev=qwen_revision()
 print('QWEN_STAGE_VENV',flush=True)
 shared=Path(shared_base) if shared_base else base
 shared.mkdir(parents=True,exist_ok=True)
 venv=shared/'qwen-venv';py=venv/'bin/python';ready=shared/'qwen-env-ready'
 if not (ready.is_file() and py.is_file()):
  run([sys.executable,'-m','venv','--without-pip','--system-site-packages',venv])
  print('QWEN_STAGE_TORCH',flush=True)
  # Reuse Colab's official CUDA Torch if usable; avoid downloading a second
  # gigabyte-scale wheel unnecessarily. Keep the fallback pinned and isolated.
  probe=subprocess.run([str(py),'-c','import torch, torchaudio; assert torch.cuda.is_available(); assert int(torch.__version__.split(".")[0])>=2'],capture_output=True,timeout=60)
  if probe.returncode!=0:run([sys.executable,'-m','pip','--python',py,'install','--index-url','https://download.pytorch.org/whl/cu126',f'torch=={TORCH}','torchaudio==2.8.0+cu126'],timeout=1800)
  print('QWEN_STAGE_DEPENDENCIES',flush=True)
  run([sys.executable,'-m','pip','--python',py,'install','qwen-tts==0.1.1','transformers==4.57.3','soundfile','numpy','accelerate'],timeout=1800)
  ready.write_text("ready",encoding="utf-8")
 emotions={'neutral':'naturally conversational','calm':'calm and composed','energetic':'energetic and animated','excited':'excited with lively rising intonation','overexcited':'very enthusiastic and almost breathless','joyful':'joyful, genuinely delighted','nervous':'nervous with tense, hesitant rhythm','scared':'audibly frightened, trembling and urgently worried','scary':'chilling, restrained and ominous','angry':'angry and forceful','sad':'sad, subdued','surprised':'surprised and incredulous','tender':'warm and tender','stern':'firm and stern'}
 deliveries={'natural':'natural articulation','whisper':'soft hushed whisper','stutter':'hesitant stuttering delivery, keep the exact words','shout':'projected urgent voice','breathy':'breathy restrained delivery','hesitant':'hesitant with natural brief pauses'}
 work=base/'qwen-input.json';items=[]
 for a in entries:
  level='subtle' if a['intensity']<.35 else 'clear' if a['intensity']<.7 else 'strong'
  items.append({'text':a['text'],'voice':a['voice'],'out':str(outdir/(a['slot']+'.wav')),'instruct':f"Deliver the provided line in English with {level} emotion: {emotions[a['emotion']]}. Use {deliveries[a['delivery']]}. Do not add or omit words."})
 work.write_text(json.dumps({'model':QWEN_MODEL,'revision':rev,'items':items}),encoding='utf-8')
 helper=base/'qwen_render.py';helper.write_text('''import sys,json,torch,numpy as np,soundfile as sf
from pathlib import Path
from qwen_tts import Qwen3TTSModel
a=json.loads(Path(sys.argv[1]).read_text())
assert torch.cuda.is_available()
print("QWEN_STAGE_MODEL_LOAD",flush=True)
m=Qwen3TTSModel.from_pretrained(a["model"],revision=a["revision"],device_map="cuda:0",dtype=torch.float16,attn_implementation="sdpa",trust_remote_code=False)
print("QWEN_STAGE_INFERENCE",flush=True)
supported={s.casefold() for s in m.get_supported_speakers()}
for i,item in enumerate(a["items"]):
 assert item["voice"].casefold() in supported
 torch.manual_seed(791+i)
 wavs,sr=m.generate_custom_voice(text=item["text"],language="English",speaker=item["voice"],instruct=item["instruct"],max_new_tokens=1024)
 y=np.asarray(wavs[0],dtype=np.float32).reshape(-1)
 assert np.isfinite(y).all() and .2<=len(y)/sr<=180
 peak=float(np.max(np.abs(y)));assert peak>0;y*=min(1,.98/peak)
 sf.write(item["out"],y,sr,subtype="PCM_16")
 print("Qwen native take rendered",i+1,flush=True)
''',encoding='utf-8')
 print("QWEN_STAGE_RENDER_PROCESS",flush=True)
 run([py,helper,work],timeout=1200)
 return {a['slot']:{'model_revision':rev,'license':'Apache-2.0','seed':791+i,'voice':a['voice'],'expression_sha256':a['expression_sha256']} for i,a in enumerate(entries)}

def verify_wav(path):
 import numpy as np,soundfile as sf
 x,sr=sf.read(path,dtype='float32',always_2d=True);size=path.stat().st_size;duration=len(x)/sr;peak=float(np.max(np.abs(x)))
 assert path.suffix=='.wav' and 0<size<=25*1024*1024 and 0.2<=duration<=180 and 8000<=sr<=48000 and x.shape[1] in (1,2) and np.isfinite(x).all() and 0<peak<1,'Invalid WAV artifact'
 return {'bytes':size,'sha256':sha(path.read_bytes()),'duration':duration,'sample_rate':sr,'channels':x.shape[1],'peak':peak,'technical_qa':'finite, bounded WAV; no subjective listening or ASR verification'}

def render_batch(doc,confirm_noncommercial=True,shared_base=None):
 entries=validate(doc,confirm_noncommercial);base=Path('/content')/f"audiostudio-{doc['job']}-{uuid.uuid4().hex[:8]}";base.mkdir();outdir=base/'artifacts';outdir.mkdir();need_fish=any(a['engine']==FISH_MODEL for a in entries);need_music=any(a['engine']==MUSIC_MODEL for a in entries);py=prepare(base,need_fish,need_music) if need_music or need_fish else None;verified=[];weights=code=None
 qwen_entries=[a for a in entries if a['engine']==QWEN_MODEL];qwen_results=qwen_batch(base,qwen_entries,outdir,shared_base) if qwen_entries else {}
 if need_fish:
  from google.colab import userdata
  token=userdata.get('HF_TOKEN');assert token,'Add authorized HF_TOKEN in Colab Secrets, never in notebook code';weights,code=pull_fish(base,token);del token
 for i,a in enumerate(entries):
  work=base/f'work-{i:04d}';work.mkdir();out=outdir/(a['slot']+'.wav');print('Rendering approved slot',a['slot'],a['engine'],flush=True)
  details=qwen_results[a['slot']] if a['engine']==QWEN_MODEL else fish_render(py,weights,code,a['text'],out,work,i) if a['engine']==FISH_MODEL else music_render(py,a['text'],out,work)
  verified.append({'slot':a['slot'],'engine':a['engine'],'text_sha256':sha(a['text'].encode('utf-8')),'file':out.name,'attribution':details,**verify_wav(out)})
 manifest={'schema':'audiostudio-colab-artifacts-v1','job':doc['job'],'noncommercial':True,'request_sha256':sha(json.dumps(doc,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')),'artifacts':verified,'note':'Private noncommercial approved original assets; no local API called; no secrets included'}
 bundle=base/f"audiostudio-{doc['job']}-artifacts.zip"
 with zipfile.ZipFile(bundle,'x',compression=zipfile.ZIP_STORED) as z:
  z.writestr('manifest.json',json.dumps(manifest,indent=2,ensure_ascii=False));[z.write(outdir/a['file'],a['file']) for a in verified]
 print('Verified requested artifacts:',len(verified),'bundle:',bundle.name,'bytes:',bundle.stat().st_size);return bundle
