import {pushProgress,catalogRow} from "./hostedApi";
const STORAGE_KEY="mount_hua_progress";
let map={};const pending=new Map(), lastPush=new Map();
try{map=JSON.parse(localStorage.getItem(STORAGE_KEY)||"{}");}catch{/* Invalid or unavailable local storage starts with an empty map. */}
function persist(){localStorage.setItem(STORAGE_KEY,JSON.stringify(map));}
export function hydrateCloudProgress(data){
  const next={};
  for(const row of data.chapters){const p=data.progress.positions[String(row.chapter)];if(p&&p.version===row.version)next[row.chapter]={time:p.seconds,duration:row.duration,progress:Math.floor(100*p.seconds/row.duration),updatedAt:p.updated*1000,version:row.version};if(map[row.chapter]?.version===row.version&&(!next[row.chapter]||map[row.chapter].updatedAt>next[row.chapter].updatedAt))next[row.chapter]=map[row.chapter];}
  map=next;persist();
}
export function getProgressMap(){return map;}
export function getChapterProgress(chapter){return map[chapter]||null;}
export function getContinueWatching(){return Object.entries(map).map(([chapter,data])=>({chapter:Number(chapter),...data})).sort((a,b)=>b.updatedAt-a.updatedAt).slice(0,10);}
export function saveProgress(chapter,currentTime,duration,force=false){
  if(!Number.isFinite(duration)||duration<=0||!Number.isFinite(currentTime))return;
  const time=Math.max(0,Math.min(duration,currentTime));map[chapter]={...map[chapter],time,duration,progress:Math.floor(time/duration*100),updatedAt:Date.now(),version:catalogRow(chapter)?.version};persist();
  pending.set(chapter,time);
  if(force||Date.now()-(lastPush.get(chapter)||0)>30000){lastPush.set(chapter,Date.now());const seconds=pending.get(chapter);pending.delete(chapter);void pushProgress(chapter,seconds).catch(()=>{pending.set(chapter,seconds);lastPush.delete(chapter);});}
}
