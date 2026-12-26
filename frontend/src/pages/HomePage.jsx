import { signOut } from "../utils/hostedApi";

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

import heroBg1 from "../assets/hero/hero_bg_1.jpg";
import heroBg2 from "../assets/hero/hero_bg_2.jpg";
import heroBg3 from "../assets/hero/hero_bg_3.jpg";

import logo from "../assets/logos/logo.png";

import petal1 from "../assets/ui/petal_1.png";
import petal2 from "../assets/ui/petal_2.png";
import petal3 from "../assets/ui/petal_3.png";

import chapter285 from "../assets/chapters/chapter_285.jpg";
import chapter286 from "../assets/chapters/chapter_286.jpg";
import chapter287 from "../assets/chapters/chapter_287.jpg";
import chapter288 from "../assets/chapters/chapter_288.jpg";
import remaining from "../assets/chapters/remaining_chapters.jpg";
import temple from "../assets/player/player_bg_skytemple.jpg";
import training from "../assets/player/player_bg_training.jpg";
import blossoms from "../assets/player/player_bg_blossoms2.jpg";
import introWinterVideo from "../assets/ui/mount_hua_winter_intro.mp4";
import introPoster from "../assets/ui/intro_mountain.svg";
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
    285: chapter285,
    286: chapter286,
    287: chapter287,
    288: chapter288
  };

  const [chaptersMap, setChaptersMap] =
    useState({});
  const [catalogStatus,setCatalogStatus]=useState("loading");
  const [showIntro,setShowIntro]=useState(()=>!introSeen&&!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [catalogRetry,setCatalogRetry]=useState(0);
  const catalog=Object.values(chaptersMap).sort((a,b)=>a.chapter-b.chapter);
  const available=catalog.filter(c=>c.rendered||c.analyzed);
  const firstAvailable=available.find(c=>c.chapter===285&&c.rendered)??available.find(c=>c.rendered)??available[0]??(!catalog.some(c=>"rendered" in c||"analyzed" in c)?chaptersMap[285]:null);
  const retryCatalog=()=>{setShowIntro(false);setCatalogStatus("loading");setCatalogRetry(n=>n+1);};
  function featured(preferred,excluded=[]){const found=preferred.map(n=>chaptersMap[n]).filter(c=>c&&!excluded.includes(c.chapter));for(const c of [...available,...catalog]){if(found.length>=3)break;if(!excluded.includes(c.chapter)&&!found.some(x=>x.chapter===c.chapter))found.push(c);}return found.map(c=>c.chapter);}
  const trending=featured([286,287,288]);const more=featured([290,390,491],trending);

  const [bgIndex, setBgIndex] = useState(0);

  const [videoMode, setVideoMode] = useState(true);


  const [continueWatching,setContinueWatching] =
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
  useEffect(()=>{const controller=new AbortController();let active=true;const timer=setTimeout(()=>controller.abort(),10000);loadChapters({signal:controller.signal}).then(chapters=>{if(!active)return;setChaptersMap(Object.fromEntries(chapters.map(c=>[c.chapter,c])));setCatalogStatus(chapters.length?"ready":"empty");setContinueWatching(getContinueWatching().filter(item=>chapters.some(c=>c.chapter===item.chapter)));}).catch(()=>{if(active)setCatalogStatus("error");}).finally(()=>clearTimeout(timer));return()=>{active=false;clearTimeout(timer);controller.abort();};},[catalogRetry]);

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

            <video
              poster={heroBg1}
              autoPlay
              muted
              loop
              playsInline
              className="
              absolute
              inset-0

              w-full
              h-full

              object-cover
              object-center
            "
              style={{
                filter:
                  "brightness(0.45) contrast(1.05)"
              }}
            >

              <source
                src="/theme/background.mp4"
                type="video/mp4"
              />

            </video>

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

          <button className="rounded-full bg-black/40 border border-white/10 px-3 py-2 text-sm" onClick={()=>void signOut().catch(()=>alert("Sign out failed"))}>Sign out</button>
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

            Cinematic AI Audiobook Experience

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

            Experience Mount Hua like never before
            with immersive AI narration,
            emotional character voices,
            subtitles and cinematic storytelling.

          </p>

          {catalogStatus === "error" && <div className="mh-alert" role="alert">Could not reach the chapter library. <button onClick={retryCatalog}>Retry</button></div>}
          {catalogStatus === "empty" && <div className="mh-alert" role="status">No verified chapters have been imported yet. <button onClick={retryCatalog}>Refresh</button></div>}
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

              Start Watching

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

              Continue Watching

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

                <div className="mh-empty"><strong>Your journey awaits.</strong><p>Listen to a chapter and your progress will appear here.</p></div>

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

      {showIntro && catalogStatus !== "error" && <div className="mh-loading mh-intro" role="status" aria-live="polite"><video className="mh-intro-video" src={introWinterVideo} poster={introPoster} autoPlay muted playsInline preload="metadata" aria-hidden="true" tabIndex={-1} onError={(event)=>{event.currentTarget.hidden=true;}}/><div className="mh-intro-inner"><span className="mh-intro-mist"/><svg viewBox="0 0 420 236" className="mh-intro-crest" aria-hidden="true">
          <defs>
            <linearGradient id="mh-ridge-main" x1="0" y1="0" x2=".85" y2="1">
              <stop stopColor="#d7ead9" stopOpacity=".31"/><stop offset="1" stopColor="#568b83" stopOpacity=".035"/>
            </linearGradient>
            <linearGradient id="mh-ridge-shadow" x1=".15" y1="0" x2=".9" y2="1">
              <stop stopColor="#bc9c75" stopOpacity=".31"/><stop offset="1" stopColor="#51484b" stopOpacity=".06"/>
            </linearGradient>
            <linearGradient id="mh-ridge-snow" x1="0" y1="0" x2=".8" y2="1">
              <stop stopColor="#fff5db" stopOpacity=".85"/><stop offset="1" stopColor="#e0b998" stopOpacity=".15"/>
            </linearGradient>
          </defs>
          <g className="mh-intro-orbits">
            <ellipse cx="210" cy="133" rx="185" ry="61"/>
            <ellipse cx="210" cy="133" rx="151" ry="49" strokeDasharray="1 8"/>
            <path d="M25 133h370M210 72v122M81 91l258 84M81 175l258-84"/>
          </g>
          <g className="mh-intro-seal">
            <circle cx="210" cy="111" r="98" pathLength="1"/>
            <path d="M210 3v15M210 204v15M102 111h14M304 111h14M134 35l8 8M278 179l8 8M134 187l8-8M278 43l8-8"/>
          </g>
          <g className="mh-intro-depth">
            <path d="M30 179 94 130 132 150 179 82 221 122 267 76 320 132 389 179 210 214Z"/>
            <path d="M46 188 114 161 172 181 210 202 260 178 309 161 374 188M94 130l119 71 107-69M179 82l31 120 57-126"/>
          </g>
          <g className="mh-intro-facets">
            <polygon points="52,178 113,111 147,146 173,121 210,184" fill="url(#mh-ridge-main)"/>
            <polygon points="113,111 127,150 147,146" fill="url(#mh-ridge-shadow)"/>
            <polygon points="173,121 216,35 236,99 210,184" fill="url(#mh-ridge-main)"/>
            <polygon points="216,35 269,112 236,99" fill="url(#mh-ridge-shadow)"/>
            <polygon points="236,99 269,112 291,151 210,184" fill="url(#mh-ridge-shadow)"/>
            <polygon points="269,112 309,110 369,178 291,151" fill="url(#mh-ridge-main)"/>
            <polygon points="309,110 323,151 369,178" fill="url(#mh-ridge-shadow)"/>
            <polygon points="216,35 236,99 211,84 193,80" fill="url(#mh-ridge-snow)"/>
            <polygon points="52,178 210,184 369,178 210,209" fill="url(#mh-ridge-main)"/>
          </g>
          <g className="mh-intro-ridge-lines">
            <path pathLength="1" d="M52 178 113 111 147 146 173 121 216 35 269 112 291 151 309 110 369 178 210 209Z"/>
            <path pathLength="1" d="M113 111 127 150 52 178M127 150 147 146 210 184M173 121 210 184 236 99 216 35M193 80 211 84 236 99 269 112M269 112 210 184 291 151 309 110 323 151 369 178M52 178 210 184 369 178M210 184v25"/>
          </g>
          <g className="mh-intro-stars">
            <circle cx="216" cy="35" r="3.3"/><circle cx="113" cy="111" r="2.1"/><circle cx="309" cy="110" r="2.1"/>
            <circle cx="210" cy="184" r="2.2"/><circle cx="52" cy="178" r="1.4"/><circle cx="369" cy="178" r="1.4"/>
          </g>
          <g className="mh-intro-petals">
            <path d="M328 36q14-4 18 11q-15 1-18-11Z"/><path d="M354 70q9-4 12 6q-9 4-12-6Z"/>
            <path d="M68 47q-8-7-13 4q8 6 13-4Z"/><path d="M88 173q-11 4-8 13q10-1 8-13Z"/>
            <path d="M280 20q8-5 12 4q-7 5-12-4Z"/><path d="M329 190q12-2 13 9q-11 2-13-9Z"/>
          </g>
        </svg><strong className="mh-intro-wordmark">MOUNT HUA</strong><span className="mh-intro-subtitle">THE MOUNTAIN AWAKENS</span><small>{catalogStatus === "loading" ? "Opening your chapter library" : "Welcome to the sanctuary"}</small></div></div>}
      {catalogStatus === "loading" && !showIntro && <p className="mh-loading-inline" role="status">Opening the chapter library...</p>}
    </div>

  );

}
