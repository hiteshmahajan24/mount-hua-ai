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
