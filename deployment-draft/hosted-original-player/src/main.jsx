import React from 'react';
import ReactDOM from 'react-dom/client';
import {BrowserRouter,Routes,Route} from 'react-router-dom';
import HomePage from './pages/HomePage';
import HostedPlayer from './pages/HostedPlayer';
import {AudioContext} from './components/AudioContext';
import './styles.css';
ReactDOM.createRoot(document.getElementById('root')).render(<React.StrictMode><AudioContext.Provider value={{muted:true,toggleMute:()=>{},startAudio:async()=>{}}}><BrowserRouter><Routes><Route path="/" element={<HomePage/>}/><Route path="/player" element={<HostedPlayer/>}/></Routes></BrowserRouter></AudioContext.Provider></React.StrictMode>);
