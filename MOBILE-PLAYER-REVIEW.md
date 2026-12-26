# Mobile player review (source only)

Base: live source commit `f47361e98b016e4763acb2291ef7829f26b04e77`.
This is an isolated review branch, not a deployment. No hosted chapter, user playback session, credentials, backend or art worker was accessed or changed.

## Changes

- The player owns the current dynamic viewport, preventing portfolio/page scroll during phone rotation. Safe-area inset padding and a short-height landscape layout keep controls inside the visible viewport.
- The compact playback dock has one seek row and one row for previous, play/pause, next and options; touch targets are at least 44 CSS pixels.
- "Hide controls" removes the chrome while leaving the same narration element and visual layers active. "Show controls" remains visible and receives keyboard focus. Escape restores the controls or closes the active drawer/options.
- Caption context collapses in short landscape layouts. Additional speed, narration volume, auto-next, fullscreen, theme image/video controls, subtitles, theme audio, story art and nearby GPU status open in a scrollable, bounded options panel.
- The chapter library is a dismissible drawer on phones/short viewports; chapter selection, search, selected state, and keyboard operation remain available.
- No narration lifecycle, cloud progress, theme music source, original backgrounds, rendition lineage or story-art asset was changed.

## Checks

- Vite production build passed in isolated checkout using deliberately generated synthetic placeholder artwork only; no artwork was staged. Original asset tree entries remain unchanged in the source commit.
- `node --test tests/*.test.mjs`: 9/9 pass (existing lifecycle/story-art behavior, plus responsive control layout/accessible restore/single narrator structure).
- Browser regression script parses: `python -m py_compile tests/mobile-player-browser.py`.
- Cloud browser limitations were independently resolved with a bounded headless Chromium test on the owner's computer, using an isolated source-only build, temporary clean profile, synthetic silhouette art and silent chapter audio. No live user session or private media was opened.
- Actual Chromium emulated viewport QA passed at 360×780, 390×844, 412×915 (90px dock each) and 667×375, 844×390 landscape (77px dock each), including in-place rotation, no viewport overflow, hide/show and keyboard focus restoration, scrollable options, chapter drawer, story-art toggle, speed change and a single attached narrator throughout.
- The original synthetic HTTP fixture ignored Range requests; that made the browser unable to seek despite correctly saved progress. Updated the fixture to respond with byte ranges (206), matching the production FileResponse contract. The repeat real-browser test passed actual pointer seek, pause/save and reload/resume: 18.30s saved and 18.30s resumed. Production playback logic was unchanged. Peak owned QA memory 675MB; test exit 0; the headless browser and test process exited.
- Synthetic screenshots were visually inspected at portrait and landscape dimensions. Actual physical iOS/Android hardware, private theme art/audio and live deployment remain outside this local isolated QA.
- To run on a normal development environment with the source assets and Chromium installed:
  1. `cd frontend`; install standard dependencies and build (`npm ci && npm run build`).
  2. Have Python Playwright with Chromium installed (`python -m playwright install chromium`), or set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to an existing compatible browser.
  3. Run `python tests/mobile-player-browser.py`. It serves synthetic chapter data and silence only on an ephemeral localhost port, and checks 360/390/412 portrait + 667×375 and 844×390 landscape, in-place rotation, bounded dock and extras, accessible hide/restore and drawer, one narrator, pause/resume and preserved local progress.
