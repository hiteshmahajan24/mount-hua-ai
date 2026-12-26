import {

  saveProgress,
  getChapterProgress

}

from "../utils/progress";
import { useCallback, useRef } from "react";
import {
  useSearchParams
}
from "react-router-dom";

import bg1 from "../assets/player/player_bg_blossoms2.jpg";
import bg2 from "../assets/player/player_bg_skytemple.jpg";
import bg3 from "../assets/player/player_bg_night.jpg";
import bg4 from "../assets/player/player_bg_blossoms.jpg";
import bg5 from "../assets/player/player_bg_training.jpg";

import { useEffect, useEffectEvent, useState } from "react";

import BackgroundVideo from "../components/BackgroundVideo";
import SubtitleOverlay from "../components/SubtitleOverlay";
import Controls from "../components/Controls";
import Sidebar from "../components/Sidebar";
import { useGlobalAudio }
from "../components/AudioContext";


import { prepareChapter,loadWindow } from "../utils/hostedApi";
import { loadChapters }
from "../utils/chapters";

export default function Player() {

  const [searchParams] =
  useSearchParams();

  const autoPlayFromUrl =

  searchParams.get(
    "autoplay"
  ) === "1";

  const backgrounds = [

  bg1,
  bg2,
  bg3,
  bg4,
  bg5

];

const [backgroundMode, setBackgroundMode] =
  useState(() => localStorage.getItem("backgroundMode") || "video");

const [backgroundIndex, setBackgroundIndex] =
  useState(() => Number(localStorage.getItem("backgroundIndex")) || 0);

  const narrationRef = useRef(null);
  const playerRef = useRef(null);

  const [sidebarOpen, setSidebarOpen] =
  useState(window.innerWidth > 768);
  useEffect(()=>{const media=window.matchMedia("(max-width: 768px)");const adjust=e=>{if(e.matches)setSidebarOpen(false);};media.addEventListener("change",adjust);return()=>media.removeEventListener("change",adjust);},[]);

  const [autoNext, setAutoNext] =
useState(

  localStorage.getItem(
    "mount_hua_autonext"
  ) === "true"

);

 const [chapter, setChapter] =
  useState(

    Number(

      searchParams.get(
        "chapter"
      )

    )

    || 285

  );
  const [status, setStatus] = useState({
  playing: false,
  paused: true,
  current_time: 0,
  duration: 0,
  volume: 300,
  speed: 1
});



const [chaptersMap, setChaptersMap] =
  useState({});

  const [search, setSearch] =
    useState("");

  const [subtitlesEnabled, setSubtitlesEnabled] =
  useState(false);

  const [timestamps, setTimestamps] =
  useState([]);

  const [playerError, setPlayerError] = useState("");
  const [preparing, setPreparing] = useState(false);
  const loadedChapter = useRef(null);
  const [windowState,setWindowState]=useState(null);
  useEffect(()=>{let active=true;const check=()=>{if(document.hidden)return;loadWindow(chapter).then(x=>{if(active)setWindowState(x)}).catch(()=>{});};check();const timer=setInterval(check,15000);return()=>{active=false;clearInterval(timer)};},[chapter]);
  const preparingRef = useRef(false);

const [currentSubtitle, setCurrentSubtitle] =
  useState(null);

  const [currentSubtitleIndex, setCurrentSubtitleIndex] =
  useState(-1);


  const {

    muted,
    toggleMute

  } = useGlobalAudio();



  const API = "";
const firstLoadRef =
  useRef(true);

const shouldAutoPlayRef =
  useRef(autoPlayFromUrl);

const saveCurrentProgress = useCallback(() => {
  const audio = narrationRef.current;
  if (audio && audio.duration) {
    saveProgress(chapter, audio.currentTime, audio.duration,true);
  }
}, [chapter]);

const playRequestedChapter = useEffectEvent(() => {
  void togglePlayback();
});

useEffect(() => {

  const audio = narrationRef.current;

  if (!audio) return;

  const interval = setInterval(() => {

    setStatus(prev => ({

      ...prev,

      current_time:
        audio.currentTime || 0,

      duration:
        audio.duration || 0,

      paused:
        audio.paused,

      playing:
        !audio.paused

    }));

  }, 300);

  return () =>
    clearInterval(interval);

}, []);


useEffect(() => {

  localStorage.setItem(
    "backgroundMode",
    backgroundMode
  );

  localStorage.setItem(
    "backgroundIndex",
    backgroundIndex
  );

}, [

  backgroundMode,
  backgroundIndex

]);


///SUBTITLE TRACKER
useEffect(() => {

  const audio =
    narrationRef.current;

  if (!audio)
    return;

  const interval =
    setInterval(() => {

      const currentTime =
        audio.currentTime;

      const index =
        timestamps.findIndex(

          segment =>

            currentTime >= segment.start

            &&

            currentTime <= segment.end

        );

      setCurrentSubtitleIndex(
        index
      );

      if (index >= 0) {

        setCurrentSubtitle(
          timestamps[index]
        );

      } else {

        setCurrentSubtitle(
          null
        );

      }

    }, 100);

  return () =>
    clearInterval(interval);

}, [timestamps]);


useEffect(() => {

  const audio =
    narrationRef.current;

  if (!audio)
    return;

  audio.onended = () => {

    saveCurrentProgress();

    if (autoNext) {

      shouldAutoPlayRef.current =
      true;

      const next=Object.keys(chaptersMap).map(Number).sort((a,b)=>a-b).find(c=>c>chapter);if(next)setChapter(next);

    }

  };

}, [autoNext, saveCurrentProgress, chapter, chaptersMap]);


useEffect(() => {

  async function fetchChapters() {

    const chapters =
      await loadChapters();

    const map = {};

    chapters.forEach(chapter => {

      map[
        chapter.chapter
      ] = chapter;

    });

    setChaptersMap(map);

  }

  fetchChapters().catch(()=>setPlayerError("Private chapter library unavailable."));

}, []);

useEffect(() => {

  const audio =
    narrationRef.current;

  if (!audio)
    return;

  audio.pause();

  loadedChapter.current=null;
  audio.removeAttribute("src");

  audio.load();

  setStatus(prev => ({

    ...prev,

    current_time: 0,
    duration: 0,

    playing: false,
    paused: true

  }));

  setCurrentSubtitle(null);

  setCurrentSubtitleIndex(-1);

  setTimestamps([]);

}, [chapter]);

useEffect(() => {

  if (

    shouldAutoPlayRef.current

  ) {

    shouldAutoPlayRef.current =
      false;

    setTimeout(() => {

      playRequestedChapter();

    }, 200);

  }

}, [chapter]);


function nextBackground() {

  setBackgroundIndex(

    prev =>

      (prev + 1)

      %

      backgrounds.length

  );

}

function previousBackground() {

  setBackgroundIndex(

    prev =>

      prev === 0

        ?

        backgrounds.length - 1

        :

        prev - 1

  );

}

function changeChapter(newChapter) {
  if(preparingRef.current || !chaptersMap[newChapter])return;

  const audio =
    narrationRef.current;

  if (

    audio

    &&

    audio.duration > 0

  ) {

   const duration =
  narrationRef.current
    ?.duration || 0;

if (!duration)
  return;

   saveProgress(

  chapter,

  narrationRef.current
    ?.currentTime || 0,

  narrationRef.current
    ?.duration || 0

);

  }

  shouldAutoPlayRef.current =
  true;

  setChapter(
    newChapter
  );

}

function previousChapter(){const prev=Object.keys(chaptersMap).map(Number).sort((a,b)=>b-a).find(c=>c<chapter);if(prev)changeChapter(prev);}
function nextChapter(){const next=Object.keys(chaptersMap).map(Number).sort((a,b)=>a-b).find(c=>c>chapter);if(next)changeChapter(next);}
function toggleAutoNext() {

  const next =
    !autoNext;

  setAutoNext(next);

  localStorage.setItem(

    "mount_hua_autonext",

    next

  );

}

function toggleFullscreen() {

  if (!document.fullscreenElement) {

    playerRef.current?.requestFullscreen();

  }

  else {

    document.exitFullscreen();

  }

}
  // ========================================
  // PLAY / PAUSE TOGGLE
  // ========================================
async function togglePlayback() {
  if (preparingRef.current) return;
  saveCurrentProgress();
  setPlayerError("");

  const audio = narrationRef.current;

  if (!audio)
    return;

  // Same chapter already loaded

  if (

  loadedChapter.current === chapter && !!audio.getAttribute("src")

) {

    if (audio.paused) {
      try {
        await audio.play();
      } catch {
        setPlayerError("Playback was blocked. Press play again to retry.");
      }
    } else
      audio.pause();

    return;

  }



  // New chapter selected

  preparingRef.current = true;
  setPreparing(true);

  try {
    const data = await prepareChapter(chapter);

    const subtitleRes = await fetch(API + data.timestamps_url);
    if (!subtitleRes.ok) throw new Error("Subtitles could not be loaded.");
    const subtitleData = await subtitleRes.json();
    if (!Array.isArray(subtitleData)) throw new Error("Subtitle data is invalid.");
    setTimestamps(subtitleData);
    loadedChapter.current=chapter;
    audio.src = API + data.audio_url;
  } catch (error) {
    setPlayerError(error instanceof TypeError
      ? "Could not retrieve the private chapter. Please retry."
      : error.message);
    return;
  } finally {

    preparingRef.current = false;
    setPreparing(false);

  }

audio.onloadedmetadata =
async () => {

  let savedTime = 0;

  if (

    firstLoadRef.current

  ) {

    savedTime =
      Number(

        searchParams.get(
          "time"
        )

      ) || 0;

    firstLoadRef.current =
      false;

  }

  if (!savedTime) {

    const saved =
      getChapterProgress(
        chapter
      );

    savedTime =
      saved?.time || 0;

    console.log(
      "RESTORE:",
      saved
    );

  }

  if (

    savedTime > 0

    &&

    savedTime < audio.duration

  ) {

    audio.currentTime =
      savedTime;

      console.log(
        "AFTER SEEK:",
        audio.currentTime
      );

  }

  try {
    await audio.play();
  } catch {
    setPlayerError("Playback was blocked. Press play again to retry.");
  }

};
  }



  // ========================================
  // SEEK
  // ========================================

function seekAudio(value) {

  if (

    narrationRef.current

  ) {

    narrationRef.current.currentTime =
      value;

  }

}

  // ========================================
  // VOLUME
  // ========================================

function changeVolume(value) {

  if (narrationRef.current) {

    narrationRef.current.volume =
      value / 300;

  }

  setStatus(prev => ({

    ...prev,

    volume: Number(value)

  }));

}

  // ========================================
  // SPEED
  // ========================================
function changeSpeed(value) {

  if (

    narrationRef.current

  ) {

    narrationRef.current.playbackRate =
      value;

  }

}


  //AUTO SAVE PROGRESS
useEffect(() => {

  if (!status.duration)
    return;

  const interval =
    setInterval(() => {

      saveProgress(

  chapter,

  narrationRef.current
    ?.currentTime || 0,

  narrationRef.current
    ?.duration || 0

);
    }, 5000);

  return () =>
    clearInterval(
      interval
    );

}, [

  chapter,
  status.duration
]);


useEffect(() => {

  const handler = () => {

    saveCurrentProgress();

  };

  window.addEventListener(
    "beforeunload",
    handler
  );

  return () =>

    window.removeEventListener(
      "beforeunload",
      handler
    );

}, [saveCurrentProgress]);





//top right buttons
const topButtonClass = `
  w-10 sm:w-14
  h-10 sm:h-14

  rounded-full

  bg-black/40

  backdrop-blur-xl

  border
  border-white/10

  flex
  items-center
  justify-center

  text-sm sm:text-xl

  hover:scale-105
  hover:bg-white/10

  transition-all
  duration-300
`;


  return (

   <div

      ref={playerRef}

      className="
        w-screen
        h-screen
        flex
        bg-black
        text-white
        overflow-hidden
      "

    >

      <div

  className="
    absolute
    top-4 sm:top-6
    right-4 sm:right-6

    z-50

    flex
    items-center
    gap-2 sm:gap-3
  "

>

  {/* wallpaper */}
   <button

  onClick={() =>

    setBackgroundMode(

      prev =>

        prev === "video"

          ? "image"

          : "video"

    )

  }

  className={`
    ${topButtonClass}

    ${
      backgroundMode === "image"

        ? "bg-cyan-500/30 border-cyan-400"

        : ""
    }
  `}

>

  🖼

</button>
  {/* previous */}

   <button

  onClick={previousBackground}

  className={topButtonClass}

>

  ❮

</button>

  {/* next */}

     <button

  onClick={nextBackground}

  className={topButtonClass}

>

  ❯

</button>
  {/* subtitles */}
       <button

  onClick={() =>

    setSubtitlesEnabled(
      prev => !prev
    )

  }

  className={`
    ${topButtonClass}

    font-bold
    text-sm

    ${
      subtitlesEnabled

        ? "bg-cyan-500/30 border-cyan-400"

        : ""
    }
  `}

>

  CC

</button>


  {/* audio */}
  <button

  onClick={toggleMute}

  className={`
    ${topButtonClass}

    ${
      !muted

        ? "bg-cyan-500/30 border-cyan-400"

        : ""
    }
  `}

>

  {

    muted

      ? "🔇"

      : "🔊"

  }

</button>

</div>








      {/* SIDEBAR */}

      <div className={`
        fixed md:relative
        top-0
        left-0
        h-full
        z-50 md:z-auto
        transition-all
        duration-300
        ${sidebarOpen ? "w-[280px] md:w-[320px]" : "w-0"}
      `}>

  {

    sidebarOpen && (

      <Sidebar

        chapter={chapter}
        setChapter={
          changeChapter
        }

        search={search}
        setSearch={setSearch}

        chaptersMap={
          chaptersMap
        }

      />

    )

  }

  <button

    onClick={() =>

      setSidebarOpen(
        prev => !prev
      )

    }

    className="
      absolute
      top-1/2
      -right-4

      -translate-y-1/2

      z-50

      w-8
      h-20

      rounded-r-xl

      bg-cyan-500

      text-black

      font-bold

      shadow-lg
    "

  >

    {

      sidebarOpen

        ? "◀"

        : "▶"

    }

  </button>

</div>

      {/* PLAYER */}

      <div className="
        flex-1
        relative
        overflow-hidden
      ">

        {

  backgroundMode === "video"

  ? (

      <BackgroundVideo />

    )

  : (

      <img

        src={
          backgrounds[
            backgroundIndex
          ]
        }

        alt="background"

        className="
          absolute
          inset-0
          w-full
          h-full
          object-cover
        "

      />

    )

}

        <div

          className={`
            absolute
            inset-0
            transition-all
            duration-500
            ${
              subtitlesEnabled
                ? "bg-black/55"
                : "bg-black/30"
            }
          `}

        />

        <div className="
          relative
          z-10
          w-full
          h-full
          flex
          flex-col
        ">

          {/* HEADER */}




         <div className="
            absolute
            top-4 sm:top-6
            left-4 sm:left-8
            z-40
            max-w-[calc(100%-150px)] sm:max-w-none
            ">

              <h1 className="
                text-lg sm:text-2xl md:text-4xl
                font-bold
                truncate sm:whitespace-normal
              ">
                {chaptersMap[chapter]?.title}
              </h1>

              <p className="
                text-xs sm:text-zinc-300
                mt-0.5 sm:mt-1
              ">
                Chapter {chapter}
              </p>

            </div>
          {/* SUBTITLE */}

          <div className="
            flex-1

            flex
            items-center
            justify-center

            min-h-0

            px-8
          ">

            <SubtitleOverlay

            enabled={
              subtitlesEnabled
            }

            previousSubtitle={

              currentSubtitleIndex > 0

                ?

                timestamps[
                  currentSubtitleIndex - 1
                ]

                :

                null

            }

            subtitle={
              currentSubtitle
            }

            nextSubtitle={

              currentSubtitleIndex <
              timestamps.length - 1

                ?

                timestamps[
                  currentSubtitleIndex + 1
                ]

                :

                null

            }

          />
          </div>

          {/* CONTROLS */}

          {playerError && (
            <div role="alert" className="mx-4 mb-3 rounded-lg bg-red-950/90 px-4 py-2 text-sm text-white">
              {playerError}
            </div>
          )}
          {preparing && (
            <p role="status" className="mx-4 mb-3 text-sm text-white">
              Preparing chapter {chapter}…

            </p>
          )}
          {windowState?.center === Number(chapter) && (
            <details className="mx-4 mb-2 rounded-lg border border-white/15 bg-black/65 px-3 py-2 text-xs text-white">
              <summary className="cursor-pointer select-none font-medium">
                Nearby chapters &amp; GPU · {windowState.chapters.filter(c => ['cached_verified','archived_verified'].includes(c.state)).length}/{windowState.chapters.length} ready
              </summary>
              <div className="mt-2 grid grid-cols-2 gap-1 sm:grid-cols-5" aria-label="Nearby chapter render status">
                {windowState.chapters.map(c => {
                  const labels = {cached_verified:'Cached', archived_verified:'In Drive', queued:'Waiting for GPU', running:'Rendering', failed:'Failed — retry', missing_render:'Not rendered', source_unanalyzed:'Analysis needed', source_missing:'No source', worker_status_unavailable:'Status unavailable', complete:'Completed'};
                  const detail = c.state === 'running' && c.total > 0 ? ` · ${c.done || 0}/${c.total}` : '';
                  return <div key={c.chapter} className="rounded bg-white/10 px-2 py-1"><strong>{c.chapter}</strong><br/>{labels[c.state] || 'Pending'}{detail}</div>;
                })}
              </div>
              <p className="mt-1 text-white/70">{windowState.worker_connected ? 'GPU worker configured; free runtime availability varies.' : 'GPU worker unavailable.'}</p>
            </details>
          )}
          <Controls
          status={status}

          togglePlayback={togglePlayback}

          seekAudio={seekAudio}

          changeVolume={changeVolume}

          changeSpeed={changeSpeed}

          chapter={chapter}

          previousChapter={
            previousChapter
          }

          nextChapter={
            nextChapter
          }

          autoNext={
            autoNext
          }

          toggleAutoNext={
            toggleAutoNext
          }
          toggleFullscreen={
          toggleFullscreen
        }
/>

        </div>

      </div>
      <audio
  ref={narrationRef}
  onError={() => setPlayerError("Chapter audio could not be loaded.")}
/>

    </div>

  );

}
