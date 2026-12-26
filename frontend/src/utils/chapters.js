import {loadCatalog} from "./hostedApi";
import {hydrateCloudProgress} from "./progress";
export async function loadChapters(options={}) {
  const data=await loadCatalog(options);
  hydrateCloudProgress(data);
  return data.chapters.map(row=>({...row,rendered:true,analyzed:true}));
}
