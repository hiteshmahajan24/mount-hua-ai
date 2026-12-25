import episode from "./episode.json";
export async function loadChapters({signal}={}) {if(signal?.aborted)throw new DOMException("Aborted","AbortError");return [{chapter:1,title:episode.title,demo:true,rendered:true,analyzed:true}];}
