function trimContext(text, fromEnd, max = 110) {
  if (!text) return '';
  if (text.length <= max) return text;
  return fromEnd ? '…' + text.slice(-max) : text.slice(0, max) + '…';
}

export default function SubtitleOverlay({enabled, previousSubtitle, subtitle, nextSubtitle}) {
  if (!enabled) {
    return <p className="player-quote">“The Mount Hua Sect shall rise again.”</p>;
  }
  return (
    <div className="player-subtitles">
      <p className="player-subtitle-context">{trimContext(previousSubtitle?.text, true)}</p>
      <p className="player-subtitle-current">{subtitle?.text || 'Loading subtitles…'}</p>
      <p className="player-subtitle-context">{trimContext(nextSubtitle?.text, false)}</p>
    </div>
  );
}
