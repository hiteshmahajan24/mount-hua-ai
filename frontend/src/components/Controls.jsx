const formatTime = seconds => {
  const t = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
};

export default function Controls({
  status, preparing, togglePlayback, seekAudio, changeVolume, changeSpeed,
  previousChapter, nextChapter, autoNext, toggleAutoNext, toggleFullscreen,
  extrasOpen, setExtrasOpen, optionsButtonRef, children
}) {
  const playing = status.playing && !status.paused;
  const duration = Number.isFinite(status.duration) ? status.duration : 0;
  const time = Math.min(Math.max(0, status.current_time || 0), duration);
  return (
    <div className="player-dock" aria-label="Chapter playback controls">
      <div className="player-seek-row">
        <span aria-label="Elapsed time">{formatTime(time)}</span>
        <input type="range" aria-label="Seek chapter" min="0" max={duration}
          step="0.25" value={time} disabled={!duration}
          onChange={event => seekAudio(Number(event.target.value))} />
        <span aria-label="Chapter duration">{formatTime(duration)}</span>
      </div>
      <div className="player-transport">
        <button type="button" className="player-control" aria-label="Previous chapter" onClick={previousChapter}>
          <span aria-hidden="true">⏮</span>
        </button>
        <button type="button" className="player-control player-play" disabled={preparing}
          aria-label={preparing ? 'Preparing chapter' : playing ? 'Pause chapter' : 'Play chapter'} onClick={togglePlayback}>
          <span aria-hidden="true">{preparing ? '…' : playing ? '⏸' : '▶'}</span>
        </button>
        <button type="button" className="player-control" aria-label="Next chapter" onClick={nextChapter}>
          <span aria-hidden="true">⏭</span>
        </button>
        <button ref={optionsButtonRef} type="button" className="player-control player-options-toggle"
          aria-label={extrasOpen ? 'Close player options' : 'Player options'}
          aria-expanded={extrasOpen} aria-controls="player-options"
          onClick={() => setExtrasOpen(value => !value)}>
          <span aria-hidden="true">⚙</span><span>Options</span>
        </button>
      </div>
      <section id="player-options" className="player-options" aria-label="Player options" hidden={!extrasOpen}>
        <div className="player-options-grid">
          <label className="player-option-field">
            <span>Playback speed</span>
            <select aria-label="Playback speed" value={status.speed || 1} onChange={e => changeSpeed(Number(e.target.value))}>
              {[0.9, 1, 1.25, 1.5, 2].map(value => <option key={value} value={value}>{value}×</option>)}
            </select>
          </label>
          <label className="player-option-field">
            <span>Narration volume</span>
            <input type="range" aria-label="Narration volume" min="0" max="300" value={status.volume}
              onChange={e => changeVolume(Number(e.target.value))} />
          </label>
          <button type="button" className="player-option-button" aria-pressed={autoNext} onClick={toggleAutoNext}>
            Auto next: {autoNext ? 'ON' : 'OFF'}
          </button>
          <button type="button" className="player-option-button" aria-label="Full screen" onClick={toggleFullscreen}>⛶ Full screen</button>
        </div>
        {children}
      </section>
    </div>
  );
}
