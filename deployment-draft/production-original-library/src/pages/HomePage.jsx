
import {
  useState,
  useEffect
} from "react";

import { useNavigate } from "react-router-dom";
import { getContinueWatching } from "../utils/progress";
import {
  Play,
  Flame,
  Clock3,
  Sparkles,
  Volume2,
  VolumeX,
  ChevronLeft,
  ChevronRight,
  Image,
  Film
} from "lucide-react";

import {
  loadChapters
} from "../utils/chapters";

import AnimeCard from "../components/AnimeCard";
import { useGlobalAudio } from "../components/AudioContext";

import heroBg1 from "../demo-art/heroBg1.svg";
import heroBg2 from "../demo-art/heroBg2.svg";
import heroBg3 from "../demo-art/heroBg3.svg";

import logo from "../demo-art/logo.svg";

import petal1 from "../demo-art/petal1.svg";
import petal2 from "../demo-art/petal2.svg";
import petal3 from "../demo-art/petal3.svg";

import chapter285 from "../demo-art/chapter285.svg";
import chapter286 from "../demo-art/chapter286.svg";
import chapter287 from "../demo-art/chapter287.svg";
import chapter288 from "../demo-art/chapter288.svg";
import remaining from "../demo-art/remaining.svg";
import temple from "../demo-art/temple.svg";
import training from "../demo-art/training.svg";
import blossoms from "../demo-art/blossoms.svg";
import "./HomePage.css";

let introSeen = false;

export default function HomePage() {

  const navigate = useNavigate();

  const {
    muted,
    toggleMute,
    startAudio
  } = useGlobalAudio();

  const wallpapers = [
    heroBg1,
    heroBg2,
    heroBg3
  ];

  const chapterImages = {
    1: chapter285,
    2: chapter286,
    3: chapter287,
    4: chapter288
  };

  const [chaptersMap, setChaptersMap] =
    useState({});
  const [catalogStatus,setCatalogStatus]=useState("loading");
  const [winterFailed,setWinterFailed]=useState(false);
  const [showIntro,setShowIntro]=useState(()=>!introSeen&&!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [catalogRetry,setCatalogRetry]=useState(0);
  const catalog=Object.values(chaptersMap).sort((a,b)=>a.chapter-b.chapter);
  const available=catalog.filter(c=>c.demo||c.rendered||c.analyzed);
  const firstAvailable=available.find(c=>c.rendered)??available[0]??(!catalog.some(c=>"rendered" in c||"analyzed" in c)?chaptersMap[285]:null);
  const retryCatalog=()=>{setShowIntro(false);setCatalogStatus("loading");setCatalogRetry(n=>n+1);};
  function featured(preferred,excluded=[]){const found=preferred.map(n=>chaptersMap[n]).filter(c=>c&&!excluded.includes(c.chapter));for(const c of [...available,...catalog]){if(found.length>=3)break;if(!excluded.includes(c.chapter)&&!found.some(x=>x.chapter===c.chapter))found.push(c);}return found.map(c=>c.chapter);}
  const trending=featured([2,3,4]);const more=featured([5,6,7],trending);

  const [bgIndex, setBgIndex] = useState(0);

  const [videoMode, setVideoMode] = useState(false);


  const [continueWatching] =
    useState(()=>{try{return getContinueWatching().filter(item=>Number.isFinite(Number(item.time??item.currentTime)));}catch{return [];}});

  const fallbackImages = [

    chapter285,
    chapter286,
    chapter287,
    chapter288,
    remaining

  ];


  function openChapter(chapter,time=0){void startAudio();navigate(`/player?chapter=${chapter}&time=${Math.max(0,Number(time)||0)}&autoplay=1`);}
  function handleStart(){if(firstAvailable)openChapter(firstAvailable.chapter);}
  function continueJourney(){const latest=continueWatching.find(x=>Number(x.progress)<100)??continueWatching[0];if(latest)openChapter(latest.chapter,latest.time??latest.currentTime);else document.getElementById("chapter-library")?.scrollIntoView({behavior:"smooth"});}

  function nextBg() {

    setBgIndex(

      (prev) =>

        (prev + 1)
        % wallpapers.length

    );

  }

  function prevBg() {

    setBgIndex(

      (prev) =>

        prev === 0

          ?

          wallpapers.length - 1

          :

          prev - 1

    );

  }

  useEffect(()=>{introSeen=true;if(!showIntro)return;const timer=setTimeout(()=>setShowIntro(false),3000);return()=>clearTimeout(timer);},[showIntro]);
  useEffect(()=>{const controller=new AbortController();let active=true;const timer=setTimeout(()=>controller.abort(),10000);loadChapters({signal:controller.signal}).then(chapters=>{if(!active)return;setChaptersMap(Object.fromEntries(chapters.map(c=>[c.chapter,c])));setCatalogStatus(chapters.length?"ready":"empty");}).catch(()=>{if(active)setCatalogStatus("error");}).finally(()=>clearTimeout(timer));return()=>{active=false;clearTimeout(timer);controller.abort();};},[catalogRetry]);

  function getChapterImage(
    chapter
  ) {

    if (
      chapterImages[
      chapter
      ]
    ) {

      return chapterImages[
        chapter
      ];

    }

    return fallbackImages[

      chapter %

      fallbackImages.length

    ];

  }


  return (

    <div className="
      mount-home relative
      min-h-screen
      overflow-x-hidden
      bg-black
      text-white
    ">

      {/* BACKGROUND */}

      <div className="
        fixed
        inset-0
        z-0
        overflow-hidden
      ">

        {

          videoMode

            ?

            <div className="absolute inset-0 bg-cover bg-center" style={{backgroundImage:`url(${wallpapers[bgIndex]})`}} />

            :

            <div
              className="
              absolute
              inset-0
              bg-cover
              bg-center
              transition-all
              duration-700
              scale-105
            "
              style={{
                backgroundImage:
                  `url(${wallpapers[bgIndex]})`,
                filter:
                  "brightness(0.75)"
              }}
            />

        }

        {/* OVERLAYS */}

        <div className="
          absolute
          inset-0
          bg-gradient-to-b
          from-black/50
          via-black/20
          to-black
        " />

        <div className="
          absolute
          top-0
          right-0
          w-[700px]
          h-[700px]
          rounded-full
          bg-cyan-400/10
          blur-[140px]
        " />

      </div>

      {/* PETALS */}

      <img
        src={petal1}
        className="
          absolute
          top-[22%]
          left-[12%]
          w-8
          opacity-70
          z-20
          pointer-events-none
        "
      />

      <img
        src={petal2}
        className="
          absolute
          top-[35%]
          right-[20%]
          w-6
          opacity-60
          z-20
          pointer-events-none
        "
      />

      <img
        src={petal3}
        className="
          absolute
          bottom-[30%]
          left-[40%]
          w-5
          opacity-50
          z-20
          pointer-events-none
        "
      />

      {/* NAVBAR */}

      <nav className="
        relative
        z-40

        flex
        justify-between
        items-center

        px-4 sm:px-8
        xl:px-14

        pt-6 sm:pt-8
      ">

        <img
          src={logo}
          alt="logo"
          className="
            h-16 sm:h-24
            xl:h-45
            object-contain
          "
        />

        {/* RIGHT CONTROLS */}

        <div className="
          flex
          items-center
          gap-2 sm:gap-3
        ">

          {/* MODE */}

          <button

            onClick={() =>

              setVideoMode(
                !videoMode
              )

            }

            className="
              w-10 h-10 sm:w-12 sm:h-12

              rounded-full

              bg-black/40
              backdrop-blur-xl

              border
              border-white/10

              flex
              items-center
              justify-center

              hover:scale-110
              hover:bg-cyan-400/20

              transition-all
            "

          >

            {

              videoMode

                ?

                <Film size={18} />

                :

                <Image size={18} />

            }

          </button>

          {/* LEFT */}

          <button

            onClick={prevBg}

            className="
              w-10 h-10 sm:w-12 sm:h-12

              rounded-full

              bg-black/40
              backdrop-blur-xl

              border
              border-white/10

              flex
              items-center
              justify-center

              hover:scale-110
              hover:bg-cyan-400/20

              transition-all
            "

          >

            <ChevronLeft size={18} />

          </button>

          {/* RIGHT */}

          <button

            onClick={nextBg}

            className="
              w-10 h-10 sm:w-12 sm:h-12

              rounded-full

              bg-black/40
              backdrop-blur-xl

              border
              border-white/10

              flex
              items-center
              justify-center

              hover:scale-110
              hover:bg-cyan-400/20

              transition-all
            "

          >

            <ChevronRight size={18} />

          </button>

          {/* AUDIO */}

          <button

            onClick={toggleMute}
            disabled
            title="Site background sound is off; narration is in the reader"

            className="
              w-10 h-10 sm:w-12 sm:h-12

              rounded-full

              bg-black/40
              backdrop-blur-xl

              border
              border-white/10

              flex
              items-center
              justify-center

              hover:scale-110
              hover:bg-cyan-400/20

              transition-all
            "

          >

            {

              muted

                ?

                <VolumeX size={20} />

                :

                <Volume2 size={20} />

            }

          </button>

        </div>

      </nav>

      {/* HERO */}

      <section className="
        relative
        z-30

        px-4 sm:px-8
        xl:px-14

        pt-8 sm:pt-16

        min-h-[85vh]

        flex
        items-center
      ">

        <div className="
          max-w-[820px]
        ">

          {/* BADGE */}

          <div className="
            inline-flex
            items-center
            gap-2

            px-5
            py-3

            rounded-full

            bg-white/10
            backdrop-blur-md

            border
            border-white/10

            text-sm
            text-zinc-200

            mb-8
          ">

            <Sparkles size={15} />

            Original Reading Library

          </div>

          {/* TITLE */}

          <h1 className="
            text-[2.2rem] xs:text-[3rem] sm:text-[3.8rem]
            md:text-[5rem]
            xl:text-[6.2rem]

            leading-[0.88]

            font-black

            tracking-[-4px]

            drop-shadow-[0_5px_25px_rgba(0,0,0,0.8)]
          ">

            Return of the
            <br />
            Mount Hua Sect

          </h1>

          {/* DESCRIPTION */}

          <p className="
            mt-8

            text-zinc-300

            text-[1.1rem]

            leading-[1.9]

            max-w-[620px]
          ">

            Seven original, noncanonical mountain stories with verified narrated passages. Listen, read, and resume from where you left off. This library is not the commercial Mount Hua novel.

          </p>

          {catalogStatus === "error" && <div className="mh-alert" role="alert">Could not reach the chapter library. <button onClick={retryCatalog}>Retry</button></div>}
          {catalogStatus === "empty" && <div className="mh-alert" role="status">No chapters found. <button onClick={retryCatalog}>Refresh</button></div>}
          {/* BUTTONS */}

          <div className="
            flex
            flex-col xs:flex-row
            gap-4 xs:gap-5
            mt-8 xs:mt-10
            w-full xs:w-auto
          ">

            <button

              onClick={handleStart}
              disabled={!firstAvailable}

              className="
                flex
                items-center
                justify-center
                gap-3

                px-6 xs:px-10
                py-4 xs:py-5

                rounded-2xl

                bg-cyan-400

                text-black
                font-bold
                text-lg xs:text-xl
                w-full xs:w-auto

                hover:scale-105
                hover:bg-cyan-300

                transition-all

                shadow-[0_0_35px_rgba(34,211,238,0.35)]
              "

            >

              <Play
                size={20}
                fill="black"
              />

              Start Listening

            </button>

            <button

              onClick={continueJourney}
              className="
                flex
                items-center
                justify-center
                px-6 xs:px-10
                py-4 xs:py-5

                rounded-2xl

                bg-white/10
                backdrop-blur-md

                border
                border-white/10
                text-lg xs:text-xl
                w-full xs:w-auto

                hover:bg-white/20

                transition-all
              "

            >

              {continueWatching.length ? "Continue Journey" : "Explore Chapters"}
            </button>

          </div>

        </div>

      </section>

      {/* ORIGINAL LONG-FORM LIBRARY */}
<section aria-label="Standalone stories" className="relative z-30 mx-8 xl:mx-14 mt-6 p-6 rounded-2xl border border-emerald-300/20 bg-[#12262d] text-white"><p className="text-sm uppercase tracking-widest text-emerald-200">Standalone original story · 7m 45s</p><h2 className="text-2xl font-bold mt-2">The First Snow Bell</h2><p className="mt-2 text-zinc-300">A separately hosted original mountain-village story, with narration and synchronized captions. Not part of any published Mount Hua novel.</p><a href="https://first-snow-bell-showcase.pages.dev/" className="inline-block mt-4 rounded-xl bg-emerald-300 px-5 py-3 text-black font-semibold">Open original audio story</a><p className="mt-3 text-xs text-zinc-400">The public reader plays pre-rendered approved original audio. Authoring and AI generation are private/local tools.</p></section>
{/* CONTENT */}

      <section id="chapter-library" className="mh-library
        relative
        z-30

        px-8
        xl:px-14

        pb-20

        space-y-20

        mt-6
      ">

        {/* CONTINUE */}

        <div>

          <div className="
            flex
            items-center
            gap-3
            mb-5
          ">

            <Clock3 className="text-cyan-300" />

            <h2 className="
              text-3xl
              font-bold
            ">

              Continue Listening

            </h2>

          </div>

          <div className="
            flex
            gap-6
            overflow-x-auto
            pb-2
          ">


            {

              continueWatching.length > 0

                ?

                continueWatching.map((item) => (

                  <AnimeCard

                    key={item.chapter}

                    title={
                      chaptersMap[
                        item.chapter
                      ]?.title

                      ||

                      `Chapter ${item.chapter}`
                    }

                    chapter={item.chapter}

                    image={
                      getChapterImage(
                        item.chapter
                      )
                    }

                    progress={item.progress}

                    onClick={() =>

                      navigate(

                        `/player?chapter=${item.chapter
                        }&time=${item.time ?? item.currentTime ?? 0
                        }&autoplay=1`

                      )

                    }

                  />

                ))

                :

                <div className="mh-empty"><strong>Your journey awaits.</strong><p>Read a passage and your progress will appear here.</p></div>

            }


          </div>

        </div>

        {/* TRENDING */}

        <div>

          <div className="
            flex
            items-center
            gap-3
            mb-5
          ">

            <Flame className="text-orange-400" />

            <h2 className="
              text-3xl
              font-bold
            ">

              Trending Chapters

            </h2>

          </div>

          <div className="
            flex
            gap-6
            overflow-x-auto
            pb-2
          ">

            {trending.map((chapter) => (

              <AnimeCard
                key={chapter}
                title={
                  chaptersMap[chapter]?.title
                  || `Chapter ${chapter}`
                }
                chapter={chapter}
                image={getChapterImage(chapter)}
                onClick={() =>
                  navigate(`/player?chapter=${chapter}&autoplay=1`)
                }
              />

            ))}

          </div>

        </div>

        {/* MORE */}

        <div>

          <div className="
            flex
            items-center
            gap-3
            mb-5
          ">

            <Sparkles className="text-pink-300" />

            <h2 className="
              text-3xl
              font-bold
            ">

              More Chapters

            </h2>

          </div>

          <div className="
            flex
            gap-6
            overflow-x-auto
            pb-2
          ">

            {more.map((chapter, index) => (

              <AnimeCard
                key={chapter}
                title={
                  chaptersMap[chapter]?.title
                  || `Chapter ${chapter}`
                }
                chapter={chapter}
                image={chapterImages[chapter] ?? [temple,training,blossoms][index%3]}
                onClick={() =>
                  navigate(`/player?chapter=${chapter}&autoplay=1`)
                }
              />

            ))}

          </div>

        </div>

      </section>

      {showIntro && catalogStatus !== "error" && <div className="mh-loading mh-intro" role="status" aria-live="polite">{!winterFailed && <video className="mh-intro-video" src="/original-media/winter-intro.mp4" autoPlay muted playsInline preload="metadata" aria-hidden="true" onError={()=>setWinterFailed(true)}/>}<span className="mh-intro-video-shade" aria-hidden="true"/><div className="mh-intro-inner"><span className="mh-intro-mist"/><svg viewBox="0 0 160 160" className="mh-intro-crest" aria-hidden="true"><circle cx="80" cy="80" r="65" className="mh-intro-ring"/><path d="M26 113 55 76 69 92 94 43 134 113 M44 113 64 90 83 113 M94 43 104 65 94 60 85 70" className="mh-intro-peaks"/><g className="mh-intro-petals"><path d="M115 29q12 1 10 13q-11-2-10-13Z"/><path d="M133 52q10-1 10 10q-9-1-10-10Z"/><path d="M31 47q-10 2-7 11q9-3 7-11Z"/></g></svg><strong className="mh-intro-wordmark">MOUNT HUA</strong><span className="mh-intro-subtitle">THE MOUNTAIN AWAKENS</span><small>{catalogStatus === "loading" ? "Opening your chapter library" : "Welcome to the sanctuary"}</small></div></div>}
      {catalogStatus === "loading" && !showIntro && <p className="mh-loading-inline" role="status">Opening the chapter library...</p>}
    </div>

  );

}

