import { createContext, useContext } from "react";

export const AudioContext = createContext(null);

export function useGlobalAudio() {
  return useContext(AudioContext);
}
