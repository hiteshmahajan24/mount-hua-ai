import { AudioContext } from "./AudioContext";
export function AudioProvider({children}) {
  return <AudioContext.Provider value={{muted:true,toggleMute:()=>{},volume:0,setVolume:()=>{},startAudio:async()=>{}}}>{children}</AudioContext.Provider>;
}
