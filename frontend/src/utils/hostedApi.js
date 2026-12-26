let catalog=null, csrf="";
export async function loadCatalog({signal}={}) {
  const r=await fetch("/api/catalog",{signal,credentials:"same-origin",cache:"no-store"});
  if(r.status===401){location.assign("/login");throw Error("Session expired");}
  if(!r.ok)throw Error("Private chapter library unavailable");
  const data=await r.json();
  if(!Array.isArray(data.chapters)||!data.progress||typeof data.csrf!=="string")throw Error("Invalid library response");
  catalog=data;csrf=data.csrf;return data;
}
export function catalogRow(chapter){return catalog?.chapters?.find(c=>c.chapter===Number(chapter));}
export async function prepareChapter(chapter,{signal}={}){
  const data=await loadCatalog({signal});const row=data.chapters.find(c=>c.chapter===Number(chapter));
  if(!row){const result=await requestRender(chapter,{signal});throw Error(result.state==="source_unanalyzed"?"Source is stored but analysis is not ready.":result.state==="source_missing"?"Source is not available.":result.state==="source_attribution_review"?"Speaker attribution requires review ("+(result.unresolved??"some")+" uncertain cues). No GPU render was started.":result.state==="source_attribution_invalid"?"Source quotation/attribution could not be verified. Review the source before rendering.":"Chapter queued for source/voice checks and Colab rendering. Check progress below and play when ready.");}
  const base="/media/"+row.chapter+"/"+row.version;
  return {version:row.version,audio_url:base+"/audio.mp3",timestamps_url:base+"/timestamps.json"};
}
export async function pushProgress(chapter,seconds){
  const row=catalogRow(chapter);if(!row||!csrf)return false;
  const r=await fetch("/api/progress",{method:"POST",credentials:"same-origin",keepalive:true,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify({chapter:Number(chapter),version:row.version,seconds:Math.max(0,Math.min(seconds,row.duration))})});
  if(!r.ok)throw Error("Cloud progress did not save");
  return true;
}
export async function signOut(){
  if(!csrf)await loadCatalog();
  const r=await fetch("/logout",{method:"POST",credentials:"same-origin",headers:{"X-CSRF-Token":csrf}});
  if(!r.ok)throw Error("Sign out failed");location.assign("/login");
}

export async function requestRender(chapter,{signal}={}){if(!csrf)await loadCatalog({signal});const r=await fetch("/api/render/"+Number(chapter),{signal,method:"POST",credentials:"same-origin",headers:{"X-CSRF-Token":csrf}});if(!r.ok)throw Error("Remote render worker unavailable. Try again later.");return r.json();}
export async function loadWindow(chapter){const r=await fetch("/api/window/"+Number(chapter),{cache:"no-store",credentials:"same-origin"});if(!r.ok)throw Error("Window status unavailable");return r.json();}
export async function loadSourceIndex(signal){try{const r=await fetch("/api/source-index",{signal,credentials:"same-origin",cache:"no-store"});if(r.ok)return (await r.json()).chapters||[];}catch{/* The optional source index may be unavailable; rendered chapters still work. */}return [];}
