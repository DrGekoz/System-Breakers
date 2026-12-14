# DRS Synctoon adaptive Geko frame cache

DRS now resolves transparent Geko poses through an on-demand shared cache for every Synctoon segment. It never pre-builds the full combination space.

## Cache behavior

- Shared cache: `synctoon/core/images/characters/geko/frame_cache/`.
- A key contains the rendered visual state (resolved body, eyes/blink, mouth shape/family, quantized mustache lift), transparent/background mode, output dimensions, Synctoon renderer version, and SHA-256 fingerprints of the dependent artwork, layout data, and compositor code.
- Episode and segment IDs are intentionally excluded. Identical Geko composites can be reused across segments and episodes; different source assets or rendering settings get different keys.
- Filenames have readable pose labels plus a digest. Each PNG has a JSON sidecar containing the full identity and the PNG checksum. Cache hits verify identity, RGBA dimensions, and checksum; invalid or stale entries are regenerated atomically under a per-key lock.
- Each segment receives the stable cache key in its frame map and exposes that PNG in its isolated `video_frames/` directory by hard link when supported, with a verified copy fallback. The segment emits `synctoon_state/frame_cache_manifest.json` with the timeline-index map, cache hits/misses, link counts, and validation status.
- The segment wrapper and pre-assembly checklist fail closed if cache evidence is missing, stale, or incomplete. Resume only reuses a segment with current frame-cache, FFmpeg cached-effects, and timing receipts. Old unpublished segments without those receipts rerender through the current cache/effects path.
- Bump `FRAME_RENDERER_VERSION` when the compositor's pixel-producing behavior changes. Artwork/layout changes are detected from their content fingerprints automatically.

## Per-segment timing

`segment_timing.json` reports measured seconds for audio normalization/probe, Synctoon alignment and frame generation, frame-map/PNG staging, FFmpeg transparent QTRLE encode, FFmpeg background+audio composite, FFmpeg cached-effects pass, and total runtime. A `[SYNC_TIMING]` line is printed for each measured pass.

The older EP028 `story_05_comments` artifacts had no dedicated timing receipt; their filesystem modification times provide approximate stage durations:

- CSV ready to frame map ready: 3m18s (alignment/frame generation).
- Frame map ready to transparent intermediate: 1m24s (numbered-PNG staging plus FFmpeg alpha encode).
- Transparent intermediate to background+audio composite: 1m01s (FFmpeg composite).
- Composite to previous Remotion effects output: 26m38s (historical baseline, no longer production backend).

These are timestamp-derived estimates, not wall-clock timers. The new timing receipt separates the passes precisely on the next segment render.

## Verification before accepting a segment

1. Confirm `frameCreationInfo.json` and `frame_cache_manifest.json` agree for every timeline index.
2. Confirm each unique cache PNG, sidecar, and segment-local reference exists, and that cache hit/miss totals reconcile with the unique keys.
3. Confirm FFmpeg outputs the expected duration, frame rate, audio, and transparent intermediate.
4. Confirm the FFmpeg cached-effects output decodes and has a current checksum-bound receipt with a measured duration.
5. Confirm `segment_checklist.json` records verified cache evidence and `segment_timing.json` has all required stage timings.
6. Confirm the episode critical checklist reports every Synctoon segment cache receipt current before assembly.

This change does not introduce parallel segment execution or parallel frame generation. Segments remain sequential; adaptive cache lookup/generation is the only frame-generation change.
