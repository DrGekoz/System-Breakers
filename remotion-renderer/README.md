# Remotion Renderer — Split Node / Crayon Diet / Crayon Lore / Shorts / CP

Replaces the ffmpeg ASS-title + zoompan render pipeline with a Remotion-based
rendering engine. Built Aug 20 2026 (DrGekoz).

## What it does
- Takes a **manifest JSON** (shot images/videos + durations, title events,
  audio mix) and renders a complete video:
  - Ken Burns motion (zoom-in/out, slide L/R/U/D, ~5-12%) per still shot
  - 2.5D parallax video clips per shot (parallax-maker / MiDaS depth)
  - Chapter cards (Bahnschrift "CHAPTER N" kicker + glow title)
  - Typewriter location (RED) / person (GOLD) cards bottom-left with
    blinking cursor + RGB-split glitch-off
  - Per-word keyword highlights (cyan glow, pop on spoken word)
  - Audio-reactive waveform at the bottom (real mix data)
  - SFX: chapter whoosh/riser, typewriter clicks, glitch, keyword whoosh
    (from the project's cinematic_sounds/)
- Encodes **h.265 HEVC via NVENC** (hardware acceleration required).

## Quick start
```bash
cd "F:\aaaaaVIBECODING\System Breakers\remotion-renderer"

# 1. Full pipeline (manifest -> parallax clips -> render)
python remotion_render.py --episode-dir ..\episodes\ep013 \
    --state .resume_state.json --out ep013_remotion.mp4 [--parallax]

# 2. Just render from an existing manifest
npx remotion render SplitNodeVideo out/video.mp4 --props=manifest.json

# 3. Studio preview
npx remotion studio
```

## Manifest schema
```json
{
  "width": 1920, "height": 1080, "fps": 24,
  "audioMix": "audio/mix.wav",
  "shots": [
    {"image": "shots/shot_000.png", "video": "parallax/shot_000.mp4", "duration": 6.4, "motion": "zoom-in"}
  ],
  "events": [
    {"kind": "chapter", "chapterNum": 1, "title": "THE BEGINNING", "start": 12.3, "end": 18.0, "hasArtwork": false},
    {"kind": "person", "text": "JOHN SMITH", "start": 92.7},
    {"kind": "location", "text": "SYDNEY, AUSTRALIA", "start": 45.1},
    {"kind": "keyword", "words": [{"text": "BITCOIN", "start": 100.2, "end": 101.0}], "groupStart": 100.2, "groupEnd": 102.1},
    {"kind": "sfx", "type": "chapter", "start": 12.3}
  ]
}
```
Asset paths are relative to `public/` (the renderer copies them there).

## SubscribeLowerThird (transparent subscribe lower third)
White lower third that slides up from the bottom centre and shows a channel
avatar, the channel name and a fixed-width black YouTube Subscribe button that
flips to "Subscribed". Rendered with an alpha channel so it can be composited as
the final pass over an outro.

It is a **fixed 5 s / 30 fps unit** (150 frames): slide in 0.7 s, flip a fixed
2.0 s in, hold, then slide fully down and out with a clean tail before the end.
It is channel-specific but NOT episode-specific, so the pipeline renders it once
into a cache and reuses that file:

```
remotion-renderer/cache/subscribe/<key>.mov     # ProRes 4444, alpha
remotion-renderer/cache/subscribe/<key>.json    # props + probe + component hash
```

`<key>` = sha256(composition source + every render-affecting prop), so editing
`src/SubscribeLowerThird.tsx` or the channel name/avatar automatically invalidates
it. A cache entry is only reused if it probes as ProRes with a `yuva*` pixel
format and the exact expected frame count.

```bash
# transparent ProRes 4444 (alpha) render
npx remotion render SubscribeLowerThird out/subscribe.mov \
    --props=props.json --codec=prores --prores-profile=4444 \
    --pixel-format=yuva444p10le --image-format=png \
    --hardware-acceleration=if-possible
```

Props (`src/SubscribeLowerThird.tsx`): `channelName`, `avatar` / `font` (paths
under `public/`), `slideInSeconds` (0.7), `pressLeadSeconds` (0.18),
`exitSeconds` (0.75), `exitLeadFrames` (3), `durationSeconds` (5),
`toggleSeconds` (the flip time *inside* the overlay, 2.0), `fps`, `width`,
`height`. Layout is designed at 1920x1080 and scaled by `height/1080`, so it
renders correctly at 2560x1440 too. The bar is 700px wide at the 1080p reference.

Animation is frame-based (no CSS transitions): slide-up with `Easing.out(cubic)`,
press-in to 0.93 with ease-out, release on `toggleSeconds` via `spring()`
(damping 9) which overshoots slightly before settling, label crossfade finishing
exactly on the release frame, then a slide-down + fade that completes
`exitLeadFrames` before the composition ends so it can never look cut off. Fonts
are loaded from `public/subscribe/roboto-latin.woff2` with `delayRender()` /
`FontFace`, so no network fetch and no @remotion/google-fonts dependency.

Because the overlay is a fixed-length unit, the caller places it: the composite
pass offsets it (`-itsoffset`) and gates it with
`enable='between(t,start,end)'` so the internal flip lands on the wanted frame and
the bar is absent for the rest of the video. Driver:
`Deleted Reddit Stories/python/outro_subscribe_overlay.py` (word timing -> cached
overlay -> windowed composite -> verification), fed from
`python/youtube_channel_meta.py` (curl scrape of the channel page).

## Components (src/)
| File | Purpose |
|------|---------|
| `SplitNodeVideo.tsx` | Main composition — assembles shots + events + audio |
| `SubscribeLowerThird.tsx` | Transparent subscribe lower third (ProRes 4444 alpha, 5 s unit) |
| `components/KenBurnsImage.tsx` | Still-image motion (zoom/slide cycle) |
| `components/ParallaxClip.tsx` | Plays a parallax video clip as a shot |
| `components/ChapterCard.tsx` | Chapter kicker + glow title |
| `components/TypewriterTitle.tsx` | Loc/person typewriter cards |
| `components/KeywordHighlight.tsx` | Per-word keyword pops |
| `components/AudioWaveform.tsx` | Real-audio waveform (@remotion/media-utils) |
| `components/SfxEngine.tsx` | SFX timing engine |

## Python tooling
| Script | Purpose |
|--------|---------|
| `render_manifest.py` | Adapts pipeline state (shots, title_events, mix) -> manifest JSON |
| `parallax_clips.py` | Pre-renders 2.5D parallax clips per shot (exact TTS length) |
| `remotion_render.py` | Orchestrator: manifest -> parallax -> stage assets -> render |

## Gotchas (learned the hard way)
- `--props=file.json` passes the file's JSON as **top-level props** (not nested).
- `Config.setCodec("h265")` + `setHardwareAcceleration("required")` = hevc_nvenc.
  **CRF is NOT supported with hardware acceleration** — use `setVideoBitrate("10M")`.
- `visualizeAudio` requires `numberOfSamples` (barCount) to be a **power of 2** (64, 128...).
- Images MUST be resolved via `staticFile()` (or absolute/remote detection) —
  the renderer serves them from `public/`, a bare relative path 404s.
- parallax-maker: `ImageSlice` is in `slice.py` (NOT `instance.py`).
- MiDaS `DPT_Large` is a 1.28GB download + slow; patched to `MiDaS_small`
  in `C:\Users\josep\Downloads\parallax-maker\parallax_maker\depth.py`.
- Parallax clips are encoded h264 (libx264) — they're pre-rendered, so the
  final h265 pass only re-encodes once.
- Deep parallax on 1920x1080 with `--lowvram` is slow (MiDaS + slicing);
  use `--limit N --skip-existing` to iterate.
- **Transparent renders (SubscribeLowerThird)**: `remotion.config.ts` pins
  `setHardwareAcceleration("required")` for the HEVC pipeline, and ProRes has no
  hardware encoder on Windows — the render fails at the stitch step with `Codec
  "prores" does not support hardware acceleration on win32` AFTER rendering every
  frame. Pass `--hardware-acceleration=if-possible` (or `disable`) on any ProRes
  render. `--codec=prores --prores-profile=4444 --pixel-format=yuva444p10le
  --image-format=png` is what actually keeps the alpha channel (`pix_fmt` comes
  back as `yuva444p12le`).
- **Remotion runs with `cwd=remotion-renderer`**: an output or props path passed
  as a relative path lands inside the renderer project. Always pass absolute
  paths.
- `public/` is ~1.4 GB and gets copied for every render — that copy is the slow
  part of a short render (the 150-frame 1440p subscribe overlay takes ~45 s
  total, most of it the copy). This is why the overlay is cached and reused
  instead of re-rendered per episode. Stage throwaway inputs in a small dir
  (`render_public/`) when the composition only needs one file, as
  `render_synctoon_remotion_effects.py` does.
- `public/subscribe/` holds the shared subscribe-overlay assets:
  `roboto-latin.woff2` (variable Roboto 100-900, latin subset) and
  `<channel>_avatar.jpg` (written by the pipeline's `youtube_channel_meta.py`).
