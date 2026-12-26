import {loadCatalog,loadSourceIndex} from "./hostedApi";
import {hydrateCloudProgress} from "./progress";
export async function loadChapters(options={}) {
  const data=await loadCatalog(options);
  hydrateCloudProgress(data);
  const rendered=data.chapters.map(row=>({...row,rendered:true,analyzed:true}));
  const index=await loadSourceIndex(options.signal); const all=new Map(index.map(row=>[row.chapter,{...row,title:row.title+(row.analyzed?" · awaiting render":" · awaiting analysis")} ]));for(const row of rendered){const src=index.find(x=>x.chapter===row.chapter);all.set(row.chapter,{...row,title:src?.title||row.title});}return [...all.values()].sort((a,b)=>a.chapter-b.chapter);
}
