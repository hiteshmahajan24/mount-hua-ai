import { useEffect, useState } from 'react';
import { loadStoryArt, sceneAt, matchesNarration } from '../utils/storyArt';

function StoryFrame({ scene, onStatus }) {
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => { onStatus('loading_image'); }, [onStatus]);
  if (failed) return null;
  // The original video/photo is always mounted underneath. Show a new frame
  // only after it loads, and never keep an old scene visible while seeking.
  return <img src={scene.url} alt="" aria-hidden="true" draggable={false}
    onLoad={() => { setReady(true); onStatus('ready'); }}
    onError={() => { setFailed(true); onStatus('image_unavailable'); }}
    className={`absolute inset-0 w-full h-full object-contain pointer-events-none transition-opacity duration-150 ${ready ? 'opacity-100' : 'opacity-0'}`} />;
}

export default function StoryArtLayer({ chapter, version, audioRef, onStatus }) {
  const [manifest, setManifest] = useState(null);
  const [scene, setScene] = useState(null);
  // Parent mounts a new keyed layer per chapter/audio rendition, and unmounts
  // it when the independent toggle turns OFF. No narration action is performed.
  useEffect(() => {
    const controller = new AbortController();
    onStatus('loading');
    let timer;
    async function check() {
      let generation = null;
      try {
        const result = await loadStoryArt(chapter, version, controller.signal, g => { generation = g; });
        if (controller.signal.aborted) return;
        setManifest(result);
        onStatus(result ? 'ready' : generation || 'not_ready');
        if (!result) timer = setTimeout(check, 30000);
      } catch {
        if (!controller.signal.aborted) { onStatus('not_ready'); timer = setTimeout(check, 30000); }
      }
    }
    void check();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [chapter, version, onStatus]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !manifest) return;
    let frame = null, active = true;
    function sync() {
      if (!active) return;
      const next = matchesNarration(audio, chapter, version) ? sceneAt(manifest, audio.currentTime) : null;
      setScene(previous => previous?.id === next?.id ? previous : next);
    }
    function tick() {
      frame = null;
      sync();
      if (active && !audio.paused && !audio.ended) frame = requestAnimationFrame(tick);
    }
    function wake() {
      sync();
      if (!audio.paused && !audio.ended && frame === null) frame = requestAnimationFrame(tick);
      else if ((audio.paused || audio.ended) && frame !== null) {
        cancelAnimationFrame(frame); frame = null;
      }
    }
    const events = ['timeupdate','play','pause','seeking','seeked','loadedmetadata','ended','emptied','error'];
    events.forEach(name => audio.addEventListener(name, wake));
    wake();
    return () => {
      active = false;
      events.forEach(name => audio.removeEventListener(name, wake));
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [audioRef, chapter, version, manifest]);

  return scene ? <StoryFrame key={scene.url} scene={scene} onStatus={onStatus} /> : null;
}
