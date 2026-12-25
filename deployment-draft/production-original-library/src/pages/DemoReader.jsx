import {useEffect,useRef,useState} from 'react';
import {useNavigate,useSearchParams} from 'react-router-dom';
import {sampleChapters} from '../utils/chapters';
import {saveProgress} from '../utils/progress';
import {narrationFor,resumeOffset,formatTime} from '../utils/narration';
import approved from '../../approved-source.json';
import mountainArt from '../demo-art/heroBg1.svg';

const key=chapter=>`mount_hua_reader_audio_v2_${chapter}`;
const speedKey='mount_hua_reader_speed_v1';
const artKey='mount_hua_reader_art_v1';
function readSaved(k,fallback){try{return JSON.parse(localStorage.getItem(k))??fallback}catch{return fallback}}
function store(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch{/* storage optional */}}
function validSpeed(v){return [0.75,1,1.25,1.5,2].includes(v)?v:1}
async function verifiedBlob(url,signal){
 if(!/^\/original-media\/chapter-[1-7]-passage-[1-3]\.mp3$/.test(url)||!approved['public'+url])throw Error('Unapproved media');
 const response=await fetch(url,{signal,credentials:'omit',redirect:'error'});if(!response.ok)throw Error('Narration unavailable');
 const size=Number(response.headers.get('content-length'));if(size>131072)throw Error('Narration exceeds bound');
 const bytes=await response.arrayBuffer();if(!bytes.byteLength||bytes.byteLength>131072)throw Error('Invalid media size');
 const actual=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
 if(actual!==approved['public'+url])throw Error('Narration integrity check failed');
 return URL.createObjectURL(new Blob([bytes],{type:'audio/mpeg'}));
}
export default function DemoReader(){
 const [query]=useSearchParams();
 const chapter=sampleChapters.find(c=>c.chapter===Number(query.get('chapter')))??sampleChapters[0];
 return <Reader key={chapter.chapter} chapter={chapter} query={query}/>;
}
function Reader({chapter,query}){
 const nav=useNavigate();const n=narrationFor(chapter);
 const initialPage=Math.max(0,Math.min(chapter.passages.length-1,(Number(query.get('time'))||1)-1));
 const [page,setPage]=useState(initialPage),[error,setError]=useState(''),[nonce,setNonce]=useState(0);
 const [speed,setSpeed]=useState(()=>validSpeed(readSaved(speedKey,1)));
 const [art,setArt]=useState(()=>!!readSaved(artKey,false));
 const cue=n?.cues[page],sourceUrl=cue?.sources?.[0]?.src;
 const audio=useRef(null),activePage=useRef(initialPage),autoContinue=useRef(query.get('autoplay')==='1');
 const initialOffset=n&&Number(query.get('time'))>0?resumeOffset(n.cues[initialPage],(()=>{let v=readSaved(key(chapter.chapter),{});return v.index===initialPage?v.offset:NaN})()):0;
 const pendingSeek=useRef(initialOffset),lastSaved=useRef(-1);
 const [resolved,setResolved]=useState(null),[elapsed,setElapsed]=useState(n?n.cues[initialPage].start+initialOffset:0);
 useEffect(()=>{if(!sourceUrl)return;const controller=new AbortController();let objectUrl,active=true;
  verifiedBlob(sourceUrl,controller.signal).then(url=>{objectUrl=url;if(active)setResolved({sourceUrl,nonce,objectUrl:url});else URL.revokeObjectURL(url)}).catch(e=>{if(active&&e.name!=='AbortError')setError('Narration could not be verified or loaded. Retry, or read the text below.')});
  return()=>{active=false;controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl)};
 },[sourceUrl,nonce]);
 const audioSrc=resolved?.sourceUrl===sourceUrl&&resolved?.nonce===nonce?resolved.objectUrl:undefined;
 function save(p,offset){saveProgress(chapter.chapter,p+1,chapter.passages.length);if(Number.isFinite(offset))store(key(chapter.chapter),{index:p,offset});}
 function change(p,play=false){activePage.current=p;autoContinue.current=play;pendingSeek.current=0;lastSaved.current=-1;setError('');setPage(p);if(n)setElapsed(n.cues[p].start);save(p,0);nav(`/player?chapter=${chapter.chapter}&time=${p+1}`,{replace:true});}
 function retry(){pendingSeek.current=audio.current?.currentTime??pendingSeek.current;setError('');setNonce(v=>v+1)}
 function loaded(event){if(!cue||activePage.current!==page)return;const el=event.currentTarget;el.playbackRate=speed;el.currentTime=Math.min(pendingSeek.current,el.duration||cue.end-cue.start);setError('');if(autoContinue.current){autoContinue.current=false;el.play().catch(()=>setError('Tap Play to start narration.'))}}
 function timeUpdate(event){if(!cue||activePage.current!==page)return;const offset=event.currentTarget.currentTime;setElapsed(Math.min(cue.end,cue.start+offset));if(Math.abs(offset-lastSaved.current)>=.5){lastSaved.current=offset;save(page,offset)}}
 function paused(event){if(activePage.current===page)save(page,event.currentTarget.currentTime)}
 function ended(){if(activePage.current!==page)return;if(page<chapter.passages.length-1)change(page+1,true);else if(n){setElapsed(n.duration);save(page,0)}}
 function speedChange(e){const v=validSpeed(Number(e.target.value));setSpeed(v);store(speedKey,v);if(audio.current)audio.current.playbackRate=v}
 const next=sampleChapters.find(c=>c.chapter===chapter.chapter+1);
 return <main className="min-h-screen bg-[#091a20] text-white p-5 sm:p-12"><div className="max-w-3xl mx-auto">
 <div className="flex flex-wrap items-center justify-between gap-3"><button className="bg-white/10 rounded-xl px-4 py-3" onClick={()=>{save(page,audio.current?.currentTime);nav('/');}}>Back to Library</button><button aria-pressed={art} className="border border-white/20 rounded-xl px-4 py-3" onClick={()=>{setArt(!art);store(artKey,!art)}}>{art?'Reading mode':'Storybook art'}</button></div>
 <p className="mt-10 text-emerald-200 text-sm uppercase tracking-widest">Original noncanonical story · Chapter {chapter.chapter}</p>
 <h1 className="text-3xl sm:text-4xl font-bold mt-3">{chapter.title}</h1>
 <div className="relative overflow-hidden rounded-2xl mt-8 bg-white/5 border border-white/10">{art&&<><img className="absolute inset-0 w-full h-full object-cover opacity-30" src={mountainArt} alt="" aria-hidden="true"/><div className="absolute inset-0 bg-gradient-to-b from-[#091a20]/40 to-[#091a20]/90" aria-hidden="true"/></>}<p className="relative p-6 text-xl sm:text-2xl leading-relaxed">{chapter.passages[page]}</p></div>
 {cue?<section aria-label="Original narration" className="mt-6 bg-white/5 border border-white/10 rounded-xl p-4">
 <div className="flex flex-wrap justify-between items-center gap-2 mb-3"><p className="text-sm text-emerald-200">Verified original narration · passage captions</p><label className="text-sm">Speed <select className="bg-[#132c35] rounded px-3 py-2" value={speed} onChange={speedChange}>{[.75,1,1.25,1.5,2].map(v=><option key={v} value={v}>{v}×</option>)}</select></label></div>
 <audio key={`${page}-${audioSrc??sourceUrl}-${nonce}`} ref={audio} src={audioSrc} className="w-full" controls preload="metadata" onLoadedMetadata={loaded} onTimeUpdate={timeUpdate} onPause={paused} onEnded={ended} onError={()=>{if(audioSrc)setError('Audio playback failed. Retry or read the text.')}}>Your browser does not support audio.</audio>
 {!audioSrc&&!error&&<p role="status" className="mt-2 text-xs text-zinc-300">Verifying narration…</p>}
 <div className="mt-3 bg-white/10 rounded-full h-1.5 overflow-hidden" role="progressbar" aria-label="Chapter listening progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(elapsed/n.duration*100)}><div className="h-full bg-emerald-300" style={{width:`${Math.min(100,elapsed/n.duration*100)}%`}}/></div>
 <p className="mt-2 text-xs text-zinc-300">{formatTime(elapsed)} / {formatTime(n.duration)} · saved on this device</p>
 {error&&<div role="alert" className="mt-3 text-amber-200"><p>{error}</p><button className="mt-2 rounded px-3 py-2 border border-amber-200/50" onClick={retry}>Retry audio</button></div>}
 </section>:<p className="mt-5 text-zinc-300">Read the original passage above.</p>}
 <p className="mt-5 text-sm text-zinc-300">Passage {page+1} of {chapter.passages.length}</p>
 <div className="flex flex-wrap gap-3 mt-6"><button className="bg-white/10 px-5 py-3 rounded-xl disabled:opacity-40" disabled={page===0} onClick={()=>change(page-1)}>Previous</button>{page<chapter.passages.length-1?<button className="bg-cyan-300 text-black px-5 py-3 rounded-xl" onClick={()=>change(page+1)}>Next passage</button>:next?<button className="bg-cyan-300 text-black px-5 py-3 rounded-xl" onClick={()=>{save(page,0);nav(`/player?chapter=${next.chapter}&time=0`)}}>Next chapter</button>:<button className="bg-cyan-300 text-black px-5 py-3 rounded-xl" onClick={()=>nav('/')}>Return to library</button>}</div>
 <p className="mt-10 text-xs text-zinc-400">Original illustrations and pre-rendered original narration. AI authoring is local/private, not offered by this public reader.</p>
 </div></main>;
}
