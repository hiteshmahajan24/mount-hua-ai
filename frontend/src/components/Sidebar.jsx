import logo from "../assets/logos/logo_icon_transparent.png";

export default function Sidebar({chapter, setChapter, search, setSearch, chaptersMap, onClose, closeRef}) {
  const chapters = Object.keys(chaptersMap).map(Number).sort((a, b) => a - b);
  const filtered = chapters.filter(c => String(c).includes(search) ||
    (chaptersMap[c]?.title || '').toLowerCase().includes(search.toLowerCase()));
  return (
    <div className="chapter-library-content">
      <div className="chapter-library-header">
        <img src={logo} alt="" />
        <div><h2>Mount Hua</h2><p>Cinematic Audiobook</p></div>
        <button ref={closeRef} type="button" className="player-control" aria-label="Close chapters" onClick={onClose}>×</button>
      </div>
      <input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search chapter…"
        aria-label="Search chapters" className="chapter-search" />
      <div className="chapter-playing">
        <span>NOW PLAYING</span><strong>Chapter {chapter}</strong>
        <p>{chaptersMap[chapter]?.title || 'Loading…'}</p>
      </div>
      <div className="chapter-list" aria-label="Chapters">
        {filtered.map(c => (
          <button key={c} type="button" className="chapter-choice"
            aria-current={chapter === c ? 'true' : undefined} onClick={() => setChapter(c)}>
            <strong>Chapter {c}</strong><span>{chaptersMap[c]?.title}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
