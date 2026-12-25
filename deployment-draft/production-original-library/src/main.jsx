import React from 'react';
import ReactDOM from 'react-dom/client';
import {BrowserRouter,Routes,Route} from 'react-router-dom';
import HomePage from './pages/HomePage';
import DemoReader from './pages/DemoReader';
import {AudioContext} from './components/AudioContext';
import './styles.css';
ReactDOM.createRoot(document.getElementById('root')).render(<React.StrictMode><AudioContext.Provider value={{muted:true,toggleMute:()=>{},startAudio:async()=>{}}}><BrowserRouter><Routes><Route path="/" element={<HomePage/>}/><Route path="/player" element={<DemoReader/>}/></Routes></BrowserRouter></AudioContext.Provider></React.StrictMode>);
