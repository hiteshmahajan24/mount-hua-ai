import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({ server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true, include: [] }, appType: 'custom' });
const noop = () => {};
test('mobile dock retains transport and secondary options with accessible names', async () => {
  const { default: Controls } = await vite.ssrLoadModule('/src/components/Controls.jsx');
  const base = {
    status: { playing: true, paused: false, current_time: 8.5, duration: 25, volume: 240, speed: 1.25 },
    preparing: false, togglePlayback: noop, seekAudio: noop, changeVolume: noop, changeSpeed: noop,
    previousChapter: noop, nextChapter: noop, autoNext: true, toggleAutoNext: noop, toggleFullscreen: noop,
    extrasOpen: false, setExtrasOpen: noop
  };
  const html = renderToStaticMarkup(React.createElement(Controls, base, React.createElement('button', { 'aria-label': 'Story art' }, 'Story art')));
  for (const label of ['Previous chapter','Pause chapter','Next chapter','Player options','Seek chapter','Playback speed','Narration volume','Full screen','Story art']) assert.ok(html.includes(`aria-label="${label}"`), label);
  assert.ok(html.includes('aria-expanded="false"'));
  assert.ok(html.includes('hidden=""'));
  assert.ok(html.includes('aria-pressed="true"'));
  assert.equal(html.match(/<audio\b/g)?.length || 0, 0);
  const expanded = renderToStaticMarkup(React.createElement(Controls, {...base, extrasOpen:true}));
  assert.ok(expanded.includes('aria-expanded="true"'));
  assert.ok(expanded.includes('aria-label="Close player options"'));
  const preparing = renderToStaticMarkup(React.createElement(Controls, {...base, preparing:true}));
  assert.match(preparing,/disabled="" aria-label="Preparing chapter"/);
});

test('layout owns dynamic viewport and preserves an accessible restore and single narrator', async () => {
  const css = await readFile(new URL('../src/pages/PlayerPage.css', import.meta.url), 'utf8');
  const jsx = await readFile(new URL('../src/pages/PlayerPage.jsx', import.meta.url), 'utf8');
  const sidebar = await readFile(new URL('../src/components/Sidebar.jsx', import.meta.url), 'utf8');
  assert.match(css, /height:\s*100dvh/);
  assert.match(css, /env\(safe-area-inset-bottom/);
  assert.match(css, /min-height:\s*44px/);
  assert.match(css, /max-height:\s*520px/);
  assert.match(css, /player-options[^}]*max-height:[^}]*overflow:\s*auto/s);
  assert.match(jsx, /aria-label="Hide controls"/);
  assert.match(jsx, /aria-label="Show controls"/);
  assert.match(jsx, /restoreControlsRef : hideControlsRef/);
  assert.equal(jsx.match(/<audio\b/g)?.length,1);
  assert.match(jsx, /<audio ref=\{narrationRef\}/);
  assert.match(jsx, /<BackgroundVideo\s*\/>/);
  assert.match(jsx, /<StoryArtLayer/);
  assert.match(jsx, /aria-label="Story art"/);
  assert.match(sidebar, /<button key=\{c\} type="button"/);
  assert.match(sidebar, /aria-current=/);
});
test.after(async()=>vite.close());
