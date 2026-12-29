import test from 'node:test';
import assert from 'node:assert/strict';
import { openProgressiveNarration, NarrationLifecycle } from '../src/utils/narrationLifecycle.js';

test('starts native audio source before the cue request finishes, waits for both', async()=>{
  let settle,ready;
  const calls=[];
  const audio={
    set src(value){calls.push(value);assert.equal(typeof this.onloadedmetadata,'function');},
    pause(){},removeAttribute(){},load(){}
  };
  const controller=new AbortController();
  const fetched=new Promise(r=>{settle=r});
  openProgressiveNarration(audio,'/media/audio.mp3','/media/timestamps.json',controller.signal,
    result=>{ready=result;},(url,{signal})=>{calls.push(url);assert.equal(signal,controller.signal);return fetched;});
  assert.deepEqual(calls,['/media/timestamps.json','/media/audio.mp3']);
  assert.equal(audio.preload,'auto');
  const metadata=audio.onloadedmetadata();
  assert.equal(ready,undefined);
  settle({ok:true,json:async()=>[{start:0,end:1}]});await metadata;
  assert.deepEqual(ready,{value:[{start:0,end:1}]});
});
test('old cue response cannot start detached narration after chapter change',async()=>{
  let done,called=0;
  const audio={pause(){},removeAttribute(){},load(){}};
  const lifecycle=new NarrationLifecycle();
  const token=lifecycle.begin(audio);
  openProgressiveNarration(audio,'/a','/t',token.signal,()=>{called++},()=>new Promise(r=>{done=r}));
  const metadata=audio.onloadedmetadata();
  lifecycle.stop();done({ok:true,json:async()=>[]});await metadata;
  assert.equal(called,0);assert.equal(audio.onloadedmetadata,null);
});
test('failed cues yield an explicit error rather than mismatched playback',async()=>{
  const audio={};let loaded;
  openProgressiveNarration(audio,'/a','/t',new AbortController().signal,r=>{loaded=r},async()=>({ok:false}));
  await audio.onloadedmetadata();
  assert.match(loaded.error.message,/Subtitles could not be loaded/);
});

test('old metadata callback cannot clear a new source handler',async()=>{
  const audio={pause(){},removeAttribute(){},load(){}};
  const lifecycle=new NarrationLifecycle();
  const first=lifecycle.begin(audio);
  openProgressiveNarration(audio,'/a','/t',first.signal,()=>assert.fail('old metadata must not play'),async()=>({ok:true,json:async()=>[]}));
  const old=audio.onloadedmetadata;
  const second=lifecycle.begin(audio);
  let completed=false;
  openProgressiveNarration(audio,'/b','/u',second.signal,()=>{completed=true},async()=>({ok:true,json:async()=>[]}));
  const fresh=audio.onloadedmetadata;
  await old();assert.equal(audio.onloadedmetadata,fresh);
  await fresh();assert.equal(completed,true);
});
