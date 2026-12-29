"""Reuse the proven AudioStudio Qwen preset-voice Colab workflow for authorized analyzed chapters."""
import hashlib,json,math,subprocess,wave,zipfile,re,os
from pathlib import Path
import imageio_ffmpeg
from mutagen.mp3 import MP3
from hosted_colab_client import render_manifest
from bundle_verify import verify_bundle
from colab_batch_driver import QWEN_MODEL,QWEN_VOICES,EMOTIONS,qwen_hash
from services.private_archive import ArchiveError,atomic,sha,validate
from hosted_cast_review import qwen_voice_for
VOICE={"am_adam":"Ryan","am_fenrir":"Eric","am_liam":"Aiden","am_michael":"Uncle_Fu","am_puck":"Dylan","am_echo":"Eric","am_onyx":"Uncle_Fu","am_eric":"Eric","af_heart":"Serena","af_bella":"Vivian","af_sarah":"Sohee","af_nicole":"Vivian","af_alloy":"Serena","af_aoede":"Ono_Anna","af_jessica":"Serena","af_sky":"Sohee"}
ALIAS={"fear":"scared","fearful":"scared","anger":"angry","happiness":"joyful","happy":"joyful","sadness":"sad","excitement":"excited","surprise":"surprised","anxious":"nervous","serious":"stern","whispering":"calm"}
def stamp(t):
    ms=round(t*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000);return f'{h:02}:{m:02}:{s:02},{ms:03}'
def build_manifest(plan,jobid):
    if not 1<=len(plan)<=301:raise ArchiveError("Chapter exceeds validated remote cue limit")
    entries=[]
    for i,c in enumerate(plan,1):
        if not c.get('text') or not c.get('spoken_text') or len(c['spoken_text'])>1200:raise ArchiveError("Invalid source cue")
        emotion=str(c["emotion"]).lower().strip();emotion=ALIAS.get(emotion,emotion);emotion=emotion if emotion in EMOTIONS else "neutral"
        delivery="whisper" if "whisper" in c["emotion"].lower() else "stutter" if "stutter" in c["emotion"].lower() else "natural"
        voice=qwen_voice_for(c)
        slot=f"qwen-{i:04d}"
        a={"slot":slot,"text":c["spoken_text"],"engine":QWEN_MODEL,"voice":voice,"emotion":emotion,"delivery":delivery,"intensity":.72 if emotion!="neutral" else .5,"referenceAudio":False,"endpoint":f"/jobs/{jobid}/artifacts/{slot}"}
        a["expression_sha256"]=qwen_hash(a);entries.append(a)
    return {"job":jobid,"noncommercial":True,"artifacts":entries}

def render(chapter,plan,jobid,work,progress,*,bundle_override=None,checkpoints=None):
    manifest=build_manifest(plan,jobid)
    progress("Validating remote request",0,len(plan))
    last_done=0
    def report(phase):
        nonlocal last_done
        match=re.search(r'Verified and saved GPU batch (\d+)/(\d+)',phase)
        restore=re.search(r'Restored (\d+) verified Drive speech cues',phase)
        if restore:last_done=max(last_done,min(len(plan),int(restore[1])))
        if match:last_done=max(last_done,min(len(plan),int(match[1])*4))
        progress(phase,last_done,len(plan))
    zip_path=bundle_override if bundle_override is not None else render_manifest(work,manifest,progress=report,**({"checkpoints":checkpoints} if checkpoints is not None else {}))
    _,items,skipped=verify_bundle(zip_path,manifest)
    if skipped:raise ArchiveError("Unexpected extra GPU artifacts")
    folder=work/"verified-qwen";folder.mkdir(exist_ok=False);audio=folder/"audio.mp3";frames=0;cues=[];ff=imageio_ffmpeg.get_ffmpeg_exe()
    try:
        with zipfile.ZipFile(zip_path) as z,wave.open(str(work/"joined.wav"),"wb") as merged:
            merged.setnchannels(1);merged.setsampwidth(2);merged.setframerate(24000)
            for i,(source,item) in enumerate(zip(plan,items)):
                inp=work/"cue.wav";inp.write_bytes(z.read(item["file"]))
                pcm=subprocess.run([ff,'-v','error','-nostdin','-i',str(inp),'-f','s16le','-ac','1','-ar','24000','pipe:1'],check=True,capture_output=True,timeout=75).stdout
                if not pcm or len(pcm)%2 or len(pcm)>25*1024*1024:raise ArchiveError("Invalid remote speech PCM")
                start=frames/24000;merged.writeframesraw(pcm);frames+=len(pcm)//2
                cue={"speaker":source["speaker"],"text":source["text"],"emotion":source["emotion"],"start":start,"end":frames/24000}
                if "kind" in source:cue.update(kind=source["kind"],source_start=source["source_start"],source_end=source["source_end"],attribution_confidence=source["attribution"]["confidence"])
                cues.append(cue)
                if i+1<len(plan):merged.writeframesraw(bytes(7200));frames+=3600
        subprocess.run([ff,'-v','error','-nostdin','-i',str(work/"joined.wav"),'-c:a','libmp3lame','-b:a','96k',str(audio)],check=True,capture_output=True,timeout=600)
        subprocess.run([ff,'-v','error','-nostdin','-i',str(audio),'-f','null','-'],check=True,capture_output=True,timeout=300)
        duration=frames/24000
        if not 0<duration<=3600 or abs(MP3(audio).info.length-duration)>.3:raise ArchiveError("MP3 duration verification failed")
        (folder/"timestamps.json").write_text(json.dumps(cues,ensure_ascii=False),encoding='utf8')
        (folder/"captions.srt").write_text('\n\n'.join(f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}" for i,c in enumerate(cues,1))+'\n',encoding='utf8')
        files={n:{"bytes":(folder/n).stat().st_size,"sha256":sha(folder/n)} for n in ("audio.mp3","timestamps.json","captions.srt")}
        atomic(folder/"manifest.json",{"chapter":chapter,"private":True,"noncommercial":True,"source_text_authorized":False,"duration":duration,"origin":"owner-authorized-colab-qwen","technical_validation":{"decoded":True,"cue_count":len(cues),"model":QWEN_MODEL,"native_acting_verified_by_bundle":True},"files":files})
        validate(folder,chapter);return folder,duration
    finally:
        for n in ("cue.wav","joined.wav"):
            p=work/n
            if p.is_file():p.unlink()
