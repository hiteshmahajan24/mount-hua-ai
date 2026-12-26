
import {

  useEffect,
  useRef,
  useState

} from "react";

import { AudioContext } from "./AudioContext";

export function AudioProvider({

  children

}) {

  const audioRef = useRef(null);

  const [muted, setMuted] =
    useState(false);


  const [volume, setVolume] =
    useState(0.35);

  // ========================================
  // INIT AUDIO
  // ========================================

  useEffect(() => {

    const audio = new Audio(
      "/theme/background.m4a"
    );

    audio.loop = true;

    audioRef.current = audio;
    audio.preload = 'metadata';
    audio.volume = 0.35;
    const firstGesture = () => { if (audio.paused) void audio.play().catch(() => {}); };
    document.addEventListener('pointerdown', firstGesture, {once:true});

    return () => {
      document.removeEventListener('pointerdown', firstGesture);
      audio.pause();
      if (audioRef.current === audio) audioRef.current = null;
    };

  }, []);

  // ========================================
  // START AUDIO
  // ========================================

  async function startAudio() {

    if (
      audioRef.current
      &&
      audioRef.current.paused
    ) {

      try {

        await audioRef.current.play();


        console.log(
          "Background audio started"
        );

      } catch (err) {

        console.log(
          "Audio failed:",
          err
        );

      }

    }

  }

  // ========================================
  // UPDATE VOLUME
  // ========================================

  useEffect(() => {

    if (audioRef.current) {

      audioRef.current.volume = muted
        ? 0
        : volume;

    }

  }, [muted, volume]);

  // ========================================
  // TOGGLE MUTE
  // ========================================

  function toggleMute() {

    setMuted(prev => !prev);
    if (muted && audioRef.current?.paused) void startAudio();

  }

  return (

    <AudioContext.Provider

      value={{

        muted,
        toggleMute,

        volume,
        setVolume,

        startAudio

      }}

    >

      {children}

    </AudioContext.Provider>

  );

}
