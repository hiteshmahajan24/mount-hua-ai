import { test } from 'node:test';
import assert from 'node:assert/strict';
import { validateStoryArt, sceneAt, matchesNarration, preloadSceneWindow } from '../src/utils/storyArt.js';
const version = 'a'.repeat(32), revision = 'b'.repeat(32), chapter = 3;
function fixture() {
  return { chapter, audio_version: version, art_revision: revision, state: 'ready', scenes: Array.from({length:11}, (_,i)=>({id:`scene-${String(i+1).padStart(3,'0')}`,start:1+i*2,end:3+i*2,url:`/art/${chapter}/${version}/${revision}/scene-${String(i+1).padStart(3,'0')}.webp`})) };
}
test('scene follows exact final audio time, pause, seeks and half-open boundaries',()=>{
  const art=validateStoryArt(fixture(),chapter,version);
  assert.equal(sceneAt(art,0),null);
  assert.equal(sceneAt(art,1).id,'scene-001');
  assert.equal(sceneAt(art,2.999).id,'scene-001');
  assert.equal(sceneAt(art,3).id,'scene-002');
  assert.equal(sceneAt(art,21).id,'scene-011');
  assert.equal(sceneAt(art,23),null);
  assert.equal(sceneAt(art,1).id,'scene-001'); // backward seek
  assert.equal(sceneAt(art,NaN),null);
});
test('stale, malformed, missing and externally linked images never display',()=>{
  assert.equal(validateStoryArt(fixture(),4,version),null);
  assert.equal(validateStoryArt(fixture(),chapter,'c'.repeat(32)),null);
  assert.equal(validateStoryArt({...fixture(),state:'not_ready',scenes:[]},chapter,version),null);
  let bad=fixture();bad.scenes[0].url='https://untrusted.invalid/art.webp';
  assert.equal(validateStoryArt(bad,chapter,version),null);
  bad=fixture();bad.scenes[1].start=2;
  assert.equal(validateStoryArt(bad,chapter,version),null);
  bad=fixture();bad.scenes[0].url='/theme/background.mp4';
  assert.equal(validateStoryArt(bad,chapter,version),null);
});
test('lineage guard refuses old detached narration, even if its currentTime is valid',()=>{
  let source=`/media/${chapter}/${version}/audio.mp3`;
  const audio={getAttribute:(key)=>key==='src'?source:null,readyState:1,ended:false};
  assert.equal(matchesNarration(audio,chapter,version),true);
  source=`/media/4/${version}/audio.mp3`;
  assert.equal(matchesNarration(audio,chapter,version),false);
  source=null;
  assert.equal(matchesNarration(audio,chapter,version),false);
  source=`/media/${chapter}/${version}/audio.mp3`;audio.ended=true;
  assert.equal(matchesNarration(audio,chapter,version),false);
});

test('preloads only the current and next two exact lineage-bound scenes',()=>{
  const art=validateStoryArt(fixture(),chapter,version);
  assert.deepEqual(preloadSceneWindow(art,sceneAt(art,1)).map(x=>x.id),['scene-001','scene-002','scene-003']);
  assert.deepEqual(preloadSceneWindow(art,sceneAt(art,3)).map(x=>x.id),['scene-002','scene-003','scene-004']);
  assert.deepEqual(preloadSceneWindow(art,sceneAt(art,21)).map(x=>x.id),['scene-011']);
  assert.equal(preloadSceneWindow(art,{id:'scene-001',url:'/not-allowed.webp'}).length,0);
  assert.equal(preloadSceneWindow(art,sceneAt(art,1),100).length,4);
  assert.equal(preloadSceneWindow(art,null).length,0);
});