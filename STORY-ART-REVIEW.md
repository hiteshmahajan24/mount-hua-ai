# Story illustrations - source-only review

This is preparation only, NOT a generated-art release. No art model, GPU runtime,
new storage, manga panel, scene prompt, reference file or credential is included.
The default configured hosted app does not have an art provider. The authenticated
art API returns `not_ready` and no scene URLs; the original background is the
only visual. The original cinematic home, player video/photo toggle, narration
and background music source are untouched. Story art is separately OFF by default;
the preference is remembered locally. OFF aborts optional requests and unmounts
only the artwork overlay, not the original background or audio.

## Final timing contract

1. The final, verified chapter audio archive has `timestamps.json` (ordered cues
   with actual `start` and `end` seconds). Assign `cue-0001`, `cue-0002`, etc. to
   this precise array, bind art to chapter, immutable audio rendition version and
   SHA-256 of the exact final cue file. No estimated narration timing.
2. Default 11 proposed groups (requested 10-12); caller may explicitly choose
   ten, twelve or another feasible count. Each group consumes at least one cue.
   A proposal is not a semantic plan. A scene planner must choose appropriate
   contiguous real cue ranges and original compositions, each later reviewed.
   If there are fewer cues than the requested images, report the limitation
   rather than fabricate timestamps. The approved manifest may use any feasible
   number of scenes, but the initial production target remains 10-12 distinct
   high-quality illustrations per chapter.
3. Scene intervals come from the actual first-cue start and next scene first-cue
   start; final scene ends at last cue end. This holds the same frame over true
   pauses and changes at an actual cue boundary, with no early spoiler image.
   Every cue is covered exactly once. Any missing, stale, overlapping, reordered,
   invented or partial cue range, wrong audio version, or changed cue bytes fails
   closed. No scene is shown outside its interval. The player reads the actual
   audio media clock (seek, pause, resume, different speeds, end and frame updates),
   never wall-clock animation timing.
4. UI accepts only exact same-origin artwork URL patterns for the matching
   chapter/audio/art revision. A failed or still-loading image exposes only the
   original background. A new chapter or toggle OFF cancels optional asset work
   and cannot trigger narration or change playback progress.

## Optional private provider contract

An approved publisher may inject `art` into the hosted app, after original image
quality is accepted. The provider implements `get_manifest(chapter, audio_version)`
returning an approved manifest or `None`, and `read_asset(chapter, audio_version,
art_revision, scene_id)` returning the immutable WebP bytes. Deployment must not
wire an unverified provider. For future production, retrieve verified encrypted
Drive objects into owner-only ephemeral cache, select +/-2 chapters, and keep the
original audio/metadata untouched. No external image links or public static mount.
Use a separate domain-bound encrypted art catalog, readback/hash checks and
conditional revision writes; add only after separately accepted art generation.
No automatic GPU allocation in this reader. Audio remains priority; respect free
compute restrictions. Provider should serve verified cached bytes rather than
repeatedly downloading large assets on every request. No extra storage quota or
infrastructure has been purchased/provisioned.

Manifest schema:

```json
{
  "schema": 1,
  "chapter": 295,
  "audio_version": "<32-hex immutable audio rendition ID>",
  "art_revision": "<32-hex immutable art revision ID>",
  "final_cues_sha256": "<64-hex SHA-256 of final timestamps.json bytes>",
  "approved": true,
  "scenes": [
    {
      "id": "scene-001",
      "first_cue": "cue-0001",
      "last_cue": "cue-0012",
      "image": {
        "mime": "image/webp",
        "sha256": "<64-hex image hash>",
        "bytes": 1,
        "width": 1344,
        "height": 768
      }
    }
  ]
}
```

This schema example is deliberately incomplete and invalid; never use it as a
chapter fixture or claim 295 has approved art. The actual manifest must have
complete cue coverage, distinct images, correct sizes, digests and a true QA
approval. A future publisher must fully decode WebP, check dimensions, visually
verify actual character identity/anatomy/location/costume/emotion and scene
specific relevance, reject panel copies and placeholders, and publish only the
verified set, no fabricated scenes. User-authorized references only. Reader
checks the immutable hashes and WebP container after approval, avoids exposing
private prompt/reference/storage metadata and always uses existing owner auth.

Endpoints `GET /api/art/{chapter}/{audio_version}` (individual chapter status,
validated scene timing and relative URLs only), and `GET /art/{chapter}/{audio_version}/{art_revision}/{scene_id}.webp`
(owner only, no public caching, no arbitrary filesystem/Drive IDs). Missing or
partial art -> not_ready/404, not a fake photo. Wrong audio version -> 404.

## Tests

- `cd backend; python -m unittest discover -s tests -p test_hosted_story_art.py`
- `node --test frontend/tests/story-art.test.mjs frontend/tests/narration-lifecycle.test.mjs`
- `cd frontend; npm run build`

Only generated synthetic cues/bytes in tests; no private novel files contacted.
