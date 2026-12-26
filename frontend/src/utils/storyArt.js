// The server exposes only approved, rendition-bound image timing. Keep this
// validation independent of React so wrong chapters/URLs can be tested cheaply.
export function validateStoryArt(data, chapter, version) {
  if (!data || !Number.isInteger(chapter) || chapter < 1 || chapter > 999999 ||
      !/^[a-f0-9]{32}$/.test(version) || data.chapter !== chapter ||
      data.audio_version !== version || data.state !== 'ready' ||
      !/^[a-f0-9]{32}$/.test(data.art_revision) ||
      !Array.isArray(data.scenes) || !data.scenes.length) return null;
  const prefix = `/art/${chapter}/${version}/${data.art_revision}/`;
  let previousEnd = null;
  for (const [index, scene] of data.scenes.entries()) {
    const id = `scene-${String(index + 1).padStart(3, '0')}`;
    if (!scene || scene.id !== id || scene.url !== `${prefix}${id}.webp` ||
        !Number.isFinite(scene.start) || !Number.isFinite(scene.end) ||
        scene.start < 0 || scene.end <= scene.start || scene.end > 3600 ||
        (previousEnd !== null && scene.start !== previousEnd)) return null;
    previousEnd = scene.end;
  }
  return data;
}

export function sceneAt(manifest, time) {
  if (!manifest || !Number.isFinite(time)) return null;
  // Half-open intervals prevent showing the previous scene at a cue boundary.
  return manifest.scenes.find(scene => time >= scene.start && time < scene.end) ?? null;
}

export function preloadSceneWindow(manifest, current, ahead = 2) {
  if (!manifest || !current || !Array.isArray(manifest.scenes)) return [];
  const i = manifest.scenes.findIndex(s => s.id === current.id && s.url === current.url);
  if (i < 0) return [];
  const n = Number.isInteger(ahead) ? Math.min(3, Math.max(0, ahead)) : 2;
  return manifest.scenes.slice(i, i + 1 + n);
}
export function matchesNarration(audio, chapter, version) {
  return Boolean(audio && audio.readyState > 0 && !audio.ended && !audio.error &&
    audio.getAttribute('src') === `/media/${chapter}/${version}/audio.mp3`);
}

export async function loadStoryArt(chapter, version, signal, onGeneration) {
  if (!Number.isInteger(chapter) || !/^[a-f0-9]{32}$/.test(version)) return null;
  const response = await fetch(`/api/art/${chapter}/${version}`, {
    signal, cache:'no-store', credentials:'same-origin'
  });
  if (!response.ok) return null;
  const data = await response.json();
  if (data?.chapter === chapter && data.audio_version === version && data.state === 'not_ready') {
    const g = data.generation;
    const state = g?.state;
    if (['queued','running','review_required','failed','complete'].includes(state) && Number.isInteger(g.done) && Number.isInteger(g.total) && g.done >= 0 && g.done <= g.total && g.total <= 120) onGeneration?.({state, done:g.done, total:g.total, quotaHold:g.phase === 'waiting_colab_usage_reset', localGpu:g.compute === 'local_rtx3050'});
  }
  return validateStoryArt(data, chapter, version);
}
