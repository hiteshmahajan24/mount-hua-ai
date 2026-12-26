import { test } from 'node:test';
import assert from 'node:assert/strict';
import { NarrationLifecycle } from '../src/utils/narrationLifecycle.js';
function fakeAudio(){return {paused:true,src:'',onloadedmetadata:null,onended:null,play(){this.paused=false;return Promise.resolve();},pause(){this.paused=true;},removeAttribute(name){if(name==='src')this.src='';},load(){},getAttribute(name){return name==='src'?this.src:null;}};}
test('leaving the player stops and releases playing audio', async()=>{
  const player=new NarrationLifecycle();const audio=fakeAudio();const request=player.begin(audio);audio.src='/chapter-285';await audio.play();player.stop();
  assert.equal(audio.paused,true);assert.equal(audio.src,'');assert.equal(player.isCurrent(request),false);assert.equal(request.signal.aborted,true);
});
test('a late old chapter response cannot restart after changing chapters',async()=>{
  const player=new NarrationLifecycle();const old=fakeAudio();const first=player.begin(old);let resolve;const pending=new Promise(r=>{resolve=r});const attempt=pending.then(async()=>{if(player.isCurrent(first)){old.src='/chapter-285';await old.play();}});
  const current=fakeAudio();const second=player.begin(current);current.src='/chapter-286';await current.play();resolve();await attempt;
  assert.equal(old.paused,true);assert.equal(old.src,'');assert.equal(current.paused,false);assert.equal(player.isCurrent(second),true);player.stop();
});
test('late metadata handler is invalidated on navigation',async()=>{
  const player=new NarrationLifecycle();const audio=fakeAudio();const token=player.begin(audio);const late=()=>{if(player.isCurrent(token))return audio.play()};audio.onloadedmetadata=late;audio.src='/chapter-285';player.stop();await late();assert.equal(audio.paused,true);assert.equal(audio.onloadedmetadata,null);
});
