import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import './StudioPage.css';

const LOCAL = ['127.0.0.1', 'localhost'].includes(window.location.hostname);
const API = LOCAL ? `http://${window.location.hostname}:8000` : '';
const defaults = { director_mode: 'offline', acting_mode: 'expressive', auto_music: true, video_direction: true, video_ai: true, colab_auto: false };
function preferences() {
  try { return { ...defaults, ...JSON.parse(localStorage.getItem('mount-hua-studio-preferences') || '{}') }; }
  catch { return defaults; }
}
async function request(path, body) {
  const result = await fetch(API + path, body === undefined ? {} : { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
  const data = await result.json();
  if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Studio request failed (HTTP ${result.status})`);
  return data;
}
export default function StudioPage() {
  const [chapter, setChapter] = useState('1');
  const [script,setScript] = useState('');
  const [cast,setCast] = useState('');
  const [scene,setScene] = useState('');
  const [settings,setSettings] = useState(preferences);
  const [consent,setConsent] = useState({ rights:false, groq:false, gemini:false, colab:false,source:false });
  const [status,setStatus] = useState(null);
  const [plan,setPlan] = useState(null);
  const [active,setActive] = useState(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [available,setAvailable] = useState(null);
  const [cacheInfo,setCacheInfo] = useState(null);
  useEffect(() => {
    if (!LOCAL) return;
    request('/private/audio-studio/providers').then(setAvailable).catch(() => setAvailable(false));
    request('/private/audio-studio/cache-status').then(setCacheInfo).catch(() => {});
  }, []);
  useEffect(() => { try {localStorage.setItem('mount-hua-studio-preferences',JSON.stringify(settings));} catch { /* private browser mode */ } }, [settings]);
  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    const poll = async () => {
      try { const next=await request(`/render-status/${active}?variant=studio`); if (!cancelled) setStatus(next);
        if (next.archive_state) request('/private/audio-studio/cache-status').then(info=>{if(!cancelled)setCacheInfo(info);}).catch(()=>{}); }
      catch(e) { if (!cancelled) setError(e.message); }
    };
    const timer=window.setInterval(poll,3000); void poll();
    return () => { cancelled=true; window.clearInterval(timer); };
  }, [active]);
  const setOption=(key,value)=>setSettings(p=>({...p,[key]:value}));
  const confirm=(key,value)=>setConsent(p=>({...p,[key]:value}));
  function payload() {
    const characters={};
    for (const line of cast.split('\n').filter(l=>l.trim())) {
      const at=line.indexOf(':');
      if (at<=0 || !line.slice(at+1).trim()) throw new Error('Use one character per line: Name: description.');
      characters[line.slice(0,at).trim()]=line.slice(at+1).trim();
    }
    if (!script.trim() || !consent.rights) throw new Error('Enter a script and confirm its authorized, noncommercial use.');
    if (!Number.isInteger(Number(chapter)) || Number(chapter)<=0) throw new Error('Enter a positive chapter number.');
    const mode=settings.director_mode;
    return { ...settings, title:`Private chapter ${chapter}`, script, characters, scene,
      authorized_original_or_licensed:true, noncommercial:true,
      free_tier_confirmed: ['groq','auto'].includes(mode)&&consent.groq, cloud_text_consent:['groq','auto'].includes(mode)&&consent.groq,
      gemini_free_tier_confirmed:['gemini','auto'].includes(mode)&&consent.gemini, gemini_text_consent:['gemini','auto'].includes(mode)&&consent.gemini,
      colab_text_consent:settings.colab_auto&&consent.colab, archive_source_text:consent.source===true };
  }
  async function execute(action) {
    setBusy(true); setError('');
    try {
      const data=payload();
      const reply=await request(action==='preview'?`/private/audio-studio/${chapter}/plan`:`/prepare/${chapter}?variant=studio`,data);
      setPlan(reply.plan || null);
      if(action!=='preview'){setStatus(reply); setActive(chapter);}
    }catch(e){setError(e.message);}finally{setBusy(false);}
  }
  if (!LOCAL) return <main className="studio-page"><h1>Private studio</h1><p>Available only in your local application, not on public hosting.</p><Link to="/">Return home</Link></main>;
  return <main className="studio-page">
    <header><Link to="/">← Mount Hua</Link><h1>Chapter production studio</h1><p>Authorized private scripts only. Existing reader audio stays unchanged until you deliberately select this private edition.</p></header>
    {available===false&&<p role="alert">Local studio unavailable. Enable MOUNT_HUA_ENABLE_AUDIOSTUDIO and start AudioStudio on port 8766.</p>}
    <div className="studio-grid">
      <section><label>Chapter number <input type="number" min="1" step="1" value={chapter} onChange={e=>setChapter(e.target.value)} /></label>
      <label>Script<textarea rows="12" value={script} onChange={e=>{setScript(e.target.value);setConsent({rights:false,groq:false,gemini:false,colab:false,source:false});}} placeholder="Narration and dialogue, or your own first-person script" /></label>
      <label>Character profiles<textarea rows="5" value={cast} onChange={e=>{setCast(e.target.value);setConsent(p=>({...p,groq:false,gemini:false,colab:false}));}} placeholder={'Maya: nervous but determined\nArun: older and calm'} /></label>
      <label>Scene and creative direction<textarea rows="4" value={scene} onChange={e=>{setScene(e.target.value);setConsent(p=>({...p,groq:false,gemini:false,colab:false}));}} placeholder="Environment, mood, pacing, character behavior" /></label>
      <details><summary>Studio settings</summary><label>Director<select value={settings.director_mode} onChange={e=>setOption('director_mode',e.target.value)}><option value="offline">Offline (no cloud text)</option><option value="groq">Groq</option><option value="gemini">Gemini</option><option value="auto">Auto (consented free providers)</option></select></label>
      <label>Voice performance<select value={settings.acting_mode} onChange={e=>setOption('acting_mode',e.target.value)}><option value="expressive">Expressive / context-aware</option><option value="fast">Fast</option></select></label>
      {Object.entries({auto_music:'Original score',video_direction:'Export synchronized video direction',video_ai:'AI-assisted visual direction',colab_auto:'Automate GPU jobs using Colab'}).map(([key,label])=><label className="studio-check" key={key}><input type="checkbox" checked={settings[key]} onChange={e=>setOption(key,e.target.checked)} />{label}</label>)}
      <p>Provider credentials are managed in AudioStudio, never copied here.</p></details>
      <label className="studio-check"><input type="checkbox" checked={consent.rights} onChange={e=>confirm('rights',e.target.checked)} />I own or have permission to use this source privately and noncommercially.</label>
      <label className="studio-check"><input type="checkbox" checked={consent.source===true} onChange={e=>confirm('source',e.target.checked)} />Include my authorized script text in the encrypted private archive.</label>
      {['groq','auto'].includes(settings.director_mode)&&<label className="studio-check"><input type="checkbox" checked={consent.groq} onChange={e=>confirm('groq',e.target.checked)} />I confirm free-tier Groq and consent to sending this script.</label>}
      {['gemini','auto'].includes(settings.director_mode)&&<label className="studio-check"><input type="checkbox" checked={consent.gemini} onChange={e=>confirm('gemini',e.target.checked)} />I confirm free-tier Gemini and consent to sending this script.</label>}
      {settings.colab_auto&&<label className="studio-check"><input type="checkbox" checked={consent.colab} onChange={e=>confirm('colab',e.target.checked)} />I consent to processing this authorized script on Colab.</label>}
      <div className="studio-buttons"><button disabled={busy||available===false} onClick={()=>execute('preview')}>Preview direction</button><button disabled={busy||available===false} onClick={()=>execute('generate')}>Generate private chapter</button></div>
      {error&&<p role="alert">{error}</p>}
      </section>
      <section><h2>Production</h2>{cacheInfo&&<details><summary>Private chapter cache</summary><p>{cacheInfo.state} · window {cacheInfo.chapters.join(", ") || "not selected"}</p><button disabled={busy} onClick={async()=>{try{await request(`/private/audio-studio/${chapter}/cache-window`,{});setCacheInfo(await request('/private/audio-studio/cache-status'));}catch(e){setError(e.message);}}}>Check current chapter ±2</button><ul>{Object.entries(cacheInfo.results||{}).map(([ch,state])=><li key={ch}>Chapter {ch}: {state.replaceAll("_"," ")}</li>)}</ul></details>}{busy&&<p role="status">Preparing your production...</p>}{status&&<><p role="status">{status.state}{status.stage?` · ${status.stage}`:''}</p>{status.error&&<p>{status.error}</p>}{status.archive_state&&<p>Private archive: {status.archive_state.replaceAll("_"," ")}</p>}{status.audio_url&&<><audio controls preload="metadata" src={API+status.audio_url}/><div className="studio-buttons"><a href={API+status.audio_url}>Audio</a><a href={API+status.captions_url}>Captions</a>{status.source_url&&<a href={API+status.source_url}>Authorized source text</a>}{status.video_state==='ready'&&<a href={API+status.video_direction_url}>Download video direction JSON</a>}{status.video_state==='generating'&&<span>Generating synchronized direction...</span>}</div></>}</>}
      {plan&&<><h3>Creative plan</h3><pre>{JSON.stringify(plan,null,2)}</pre></>}
      {!plan&&!status&&<p>Your character casting, cue emotions, effects and audio will appear here.</p>}</section>
    </div>
  </main>;
}