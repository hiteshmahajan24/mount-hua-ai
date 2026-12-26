"""Verify a private Colab artifact ZIP and import only to the existing local AudioStudio API."""
import argparse,hashlib,json,re,urllib.request,urllib.error,zipfile
from pathlib import Path
BASE='http://127.0.0.1:8766'; MAX_WAV=25*1024*1024
ENGINES={'fishaudio/s1-mini','facebook/musicgen-small','Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice'}
def sha(b):return hashlib.sha256(b).hexdigest()
def job_id(x):
 if not isinstance(x,str) or not re.fullmatch(r'[0-9a-f]{32}',x):raise ValueError('Invalid job ID')
 return x

def bundle_meta(path):
 with zipfile.ZipFile(path) as z:
  members=z.infolist();names=[x.filename for x in members]
  if len(names)!=len(set(names)) or len(names)>302 or 'manifest.json' not in names:raise ValueError('Unexpected or duplicate ZIP entries')
  if any(x.is_dir() or x.filename!=Path(x.filename).name or x.flag_bits&1 for x in members):raise ValueError('Unsafe ZIP member')
  if z.getinfo('manifest.json').file_size>1024*1024:raise ValueError('Manifest too large')
  m=json.loads(z.read('manifest.json'));job_id(m.get('job'))
  if m.get('schema')!='audiostudio-colab-artifacts-v1' or m.get('noncommercial') is not True:raise ValueError('Wrong manifest or license scope')
  items=m.get('artifacts');assert isinstance(items,list) and 0<len(items)<=301
  slots=set();allowed={'manifest.json'}
  for a in items:
   slot=a.get('slot');engine=a.get('engine');name=a.get('file')
   if not isinstance(slot,str) or slot in slots or name!=slot+'.wav' or engine not in ENGINES:raise ValueError('Unexpected artifact metadata')
   if not ((engine=='fishaudio/s1-mini' and re.fullmatch(r'fish-\d{4}',slot)) or (engine=='Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice' and re.fullmatch(r'qwen-\d{4}',slot)) or (engine=='facebook/musicgen-small' and slot=='music')):raise ValueError('Slot does not match engine')
   slots.add(slot);allowed.add(name);info=z.getinfo(name)
   if not 0<info.file_size<=MAX_WAV or a.get('bytes')!=info.file_size or not re.fullmatch(r'[0-9a-f]{64}',str(a.get('sha256',''))):raise ValueError('Invalid size/hash metadata')
  if set(names)!=allowed:raise ValueError('Unexpected bundle content')
 return m

def verify_bundle(path, expected):
 m=bundle_meta(path)
 if m['job']!=job_id(expected.get('job')):raise ValueError('Wrong job')
 pending={a['slot']:a for a in expected['artifacts']};items={a['slot']:a for a in m['artifacts']}
 if not pending or not pending.keys()<=items.keys():raise ValueError('Bundle does not cover all pending slots')
 with zipfile.ZipFile(path) as z:
  for slot,q in pending.items():
   a=items[slot];endpoint=f"/jobs/{m['job']}/artifacts/{slot}"
   if q.get('endpoint')!=endpoint or q.get('engine')!=a['engine'] or sha(q['text'].encode('utf-8'))!=a.get('text_sha256'):raise ValueError('Artifact text, engine or endpoint mismatch')
   if q['engine'].startswith('Qwen/') and (a.get('attribution',{}).get('expression_sha256')!=q.get('expression_sha256') or a.get('attribution',{}).get('voice')!=q.get('voice')):raise ValueError('Voice or expression metadata mismatch')
   data=z.read(a['file']);assert len(data)==a['bytes'];assert sha(data)==a['sha256'],'Checksum mismatch'
   if data[:4] not in (b'RIFF',b'RF64') or data[8:12]!=b'WAVE':raise ValueError('Expected WAV file')
 return m,[items[k] for k in pending],sorted(items.keys()-pending.keys())
