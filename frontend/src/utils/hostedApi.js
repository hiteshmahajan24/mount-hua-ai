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
export async function prepareChapter(chapter){
  const data=await loadCatalog();const row=data.chapters.find(c=>c.chapter===Number(chapter));
  if(!row)throw Error("This chapter has not yet been verified and imported.");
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
