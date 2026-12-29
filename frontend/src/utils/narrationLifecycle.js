// Each player owns exactly one cancellable source. A detached media element can
// keep playing, so release the actual element rather than relying on the DOM.
export class NarrationLifecycle {
  current = null;
  begin(audio) {
    this.stop();
    const controller = new AbortController();
    const token = {audio, controller, signal: controller.signal};
    this.current = token;
    return token;
  }
  isCurrent(token) {return this.current === token && !token.signal.aborted;}
  stop() {
    const token = this.current;
    this.current = null;
    if (!token) return;
    token.controller.abort();
    const audio = token.audio;
    audio.onloadedmetadata = null;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  }
}

// Open the native browser range stream and small verified cue response in
// parallel. No chapter-sized Blob is downloaded. Metadata callback receives a
// settled cue result and callers must still guard their active lifecycle.
export function openProgressiveNarration(audio, audioURL, cuesURL, signal, onMetadata, fetcher=fetch) {
  const cues = fetcher(cuesURL,{signal}).then(async response => {
    if (!response.ok) throw new Error('Subtitles could not be loaded.');
    const value = await response.json();
    if (!Array.isArray(value)) throw new Error('Subtitle data is invalid.');
    return value;
  }).then(value=>({value}), error=>({error}));
  const metadata = async () => {
    if (signal.aborted || audio.onloadedmetadata !== metadata) return;
    audio.onloadedmetadata = null;
    const result = await cues;
    if (!signal.aborted) await onMetadata(result);
  };
  audio.onloadedmetadata = metadata;
  audio.preload = 'auto';
  audio.src = audioURL;
}
