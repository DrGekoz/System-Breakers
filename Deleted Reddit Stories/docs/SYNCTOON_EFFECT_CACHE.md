# DRS Synctoon cached-effects pass

DRS now uses a shared, looping transparent Geko effects layer instead of rendering every Synctoon segment through the per-frame Remotion effects composition.

## Shared cache artifact

- Location: `F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/characters/geko/effects_cache/`
- Loop: `synctoon_effect_loop_30s_hevc_alpha.mkv`
- Format: 30 seconds, 900 frames, 2560x1440, 30fps.
- It has two synchronized HEVC/NVENC tracks: RGB and grayscale alpha matte. FFmpeg reconstructs RGBA with `alphamerge` before overlay. The local FFmpeg build drops alpha if encoded as one HEVC/NVENC stream.
- Cache `manifest.json` pins the effect file with SHA-256 and verified format data. DRS checks both the cache checksum and segment output checksum before reusing a segment.
- Visual layer: film grain, vignette, CRT border. This is a single reusable loop and does not encode segment-specific content.

## Segment render behavior

`python/render_synctoon_video_background.py` still creates each segment's isolated Synctoon alignment, adaptive Geko frame map, transparent intermediate, and background/audio composite. It then invokes `python/render_synctoon_remotion_effects.py` (legacy script name retained):

1. Validate the shared cache manifest, SHA-256, both HEVC video tracks, resolution, frame rate and frame count.
2. Loop the cache for the length of the current segment and merge RGB with its alpha matte.
3. Overlay grain/vignette/border on the segment video.
4. Preserve the segment's audio; for the intro, render the four aligned keyword cues and mix their validated swoosh/boom events at the declared times and gains.
5. Encode the completed, opaque segment with HEVC/NVENC at 2560x1440/30fps and AAC audio.
6. Probe streams/duration and fully decode the result. Write `<output>.effects.json` containing the backend, cache/output hashes, timings, cue counts, stream facts and decode result. Missing or stale receipts fail closed.

The default backend is `ffmpeg_cache`, and all DRS BAT entry points set it explicitly. `DRS_SYNCTOON_EFFECT_BACKEND=remotion` remains an emergency rollback only. Do not run both effect passes in sequence.

## EP028 timing evidence

A direct full-length EP028 intro integration test rendered 105.2 seconds with the 30-second loop, four keyword overlays, and eight synced keyword SFX events:

- FFmpeg encode: 63.437 seconds.
- Output: 2560x1440 HEVC, 30/1 fps, AAC 48 kHz stereo, 105.2 seconds.
- Full output decode passed. The isolated integration-test candidate is `episodes/episode_028/synctoon/intro/intro_ffmpeg_backend_pipeline_test.mp4`.

A separate invocation through the production entry-point script then rendered the same effects pass to EP028's required intro output path. It completed in 58.077 seconds and generated a checksum-bound effects receipt. The pass includes the same four keyword cues and eight swoosh/boom events. The intro's whole segment state remains marked interrupted/incomplete because the earlier user stop prevented the wrapper from writing its full segment timing/checklist receipt; this manual effects-only rerender does not claim the whole Synctoon segment was re-accepted.
- Compared to the previous Remotion effects run at 3,156 frames and 26m38s, this is materially faster; record timings per segment rather than assuming a fixed ratio.

## Resume rules

- Newly rendered Synctoon segments require a current `.effects.json` receipt whose cache hash and output hash still match.
- Keep historical/published outputs immutable. A resume of an unpublished segment with stale cache/effects receipts must regenerate or explicitly refresh its effects before it can pass the current gate.
- Keep one segment at a time. Looping the cache does not change segment order or audio authority.
- Update the receipt schema and contract tests whenever codec, effect loop, overlay, keyword, audio, or output validation behavior changes.
