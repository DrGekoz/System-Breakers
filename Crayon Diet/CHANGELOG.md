# Changelog

All notable changes to The Crayon Diet.

## [1.5.8] - 2026-08-17

### Feature: Big Tony had four sons but always longed for a daughter — Skibidi Sarah is her

Refined the father-daughter canon to match Crayon Lore eps 3 + 6-10:
- **Big Tony** raised four sons (tough, loyal, steel-hearted, his pride) but
  always, quietly wished for a daughter. Skibidi Sarah is finally that daughter
  — the soft, fierce, unguarded space his boys could never fill. He's openly
  proud and protective of her while still scoring her fairly.
- **Skibidi Sarah** knows, deep down, that she's the daughter he always wanted,
  and it means the world to her — she's fiercely loyal ("Papa"), defends him
  instantly, softens (a little) around him.

Wired into both bots' `debate_role` (used by `_build_system_prompt`). Based
entirely on the relationship lore already in the project; debate format
unchanged. Joe 2026-08-17.

## [1.5.7] - 2026-08-17

### Feature: deepen the Big Tony / Skibidi Sarah father-daughter relationship

Canon-upgraded the personalities of Big Tony Mozarella and Skibidi Sarah to
match the new Crayon Lore lore (eps 3 + 6-10): Big Tony is Skibidi Sarah's
adopted father — he took her in when she had nobody, gave her a chair at his
table, and is openly, proudly protective of her, while still scoring her fairly.
Skibidi Sarah carries a fierce, secret-soft loyalty to her "Papa" under all the
brainrot, and a little of his "nobody eats alone" rule now lives in her.

Wired into each bot's `debate_role` (used by `_build_system_prompt`), so the
relationship flows naturally into their actual debate turns — he backs her
takes and checks she's fed; she defends him instantly and softens (a little)
when he's around. Based entirely on the relationship lore already in the
project; the debate format (referee scores contestants, not himself) is
unchanged. Joe 2026-08-17.

## [1.5.5] - 2026-08-16

### Fix: SA3 port prompt no longer hangs startup

- `resolve_sa3_port` auto-detects a single live SA3 UI and uses it silently; if nothing is detected it no longer hard-blocks on a bare `input()` (a run could stall indefinitely waiting for a port that was never detected). Headless/redirected runs (cron, no console, piped stdin - or `SA3_HEADLESS=1`) skip straight to the static music pool; it only prompts when nothing is detected AND stdin is a real console. The startup call is also guarded by `MUSIC_BACKEND=sa3`, so static-pool runs never touch SA3. Joe 2026-08-16.

## [1.5.4] - 2026-08-15

### Fix: intro music now plays for Big Tony's full intro line (was cut at 3s)

Joe 2026-08-15. The music intro lead-in was hardcoded to a fixed **3 seconds**
in three separate places (`adelay=3000` in the audio mix, a fixed 3s silent
intro video clip, and `time_offset=3.0` in the subtitles). So the intro music
dropped out after 3s and "fell into Big Tony" mid-sentence, and the subtitle
offset drifted out of sync with the real audio.

Now the intro lead-in is sized dynamically to **the actual duration of Big
Tony's full intro line** via a new `_intro_lead_in()` helper, and that one value
is used everywhere so audio, video intro clip, hardcoded subtitles, and YouTube
chapters all stay in lockstep:

- `_mix_audio`: `adelay` = intro line length; music bed + fade-out + timeouts
  sized to `speech_dur + intro_dur`.
- `_render_video`: silent intro clip matches the intro line length.
- `_burn_full_video_subtitles`: `time_offset` = intro line length (fixes drift).
- `_build_chapters`: chapter timestamps offset by the intro line length.

## [1.5.3] - 2026-08-14

### Fix: broken byline regex crashed every article fetch

Joe 2026-08-14. `_is_junk_paragraph`'s author-byline regex had an escaped
`\]` inside its character class, producing an unterminated character set that
threw `re.error` on EVERY `fetch_article_paragraphs` call. That made every RSS
candidate report "did not resolve" and get auto-skipped (even though the links
were fine). Rewrote the byline pattern (handles "By John Smith", "By J.R.R.
Tolkien", "by Mary-Kate Jones", initials; case-flexible "By"; no false
positives on story sentences). Verified: fetches that previously failed now
return paragraphs.

## [1.5.2] - 2026-08-14

### Parse links before presenting them

Joe 2026-08-14. Both RSS topic-pick flows now **fetch + extract each candidate
article before it's shown to you**. A link that fails to resolve (blocked, dead,
paywalled, empty) is **auto-skipped** with no prompt — you only ever see links
that actually parse, and the next working story is offered instead.

## [1.5.1] - 2026-08-14

### SA3 startup port prompt: type a port to override

Joe 2026-08-14. At the SA3 startup prompt you can now **type a different port
directly** if the auto-detected one is wrong, instead of only accepting it or
saying no. The detected-port prompt accepts Enter/Y/yes (accept detected), a
port number (override), or n/no (fall through to manual entry). Blank still
skips music and falls back to the static pool.

## [1.5.0] - 2026-08-14

Rendering, audio, and TTS stability upgrades: 1440p renders, Codex thumbnails, a real story-adaptive SA3 music bed, and a fix for the TTS GPU OOM.

### Rendering & thumbnails
- **Default render is now 1440p (2560x1440)**: bot images are pre-upscaled with the RealESRGAN x2plus neural upscaler (2x, cover-fit) via ComfyUI's embedded Python before the zoompan render, so the higher-res output isn't just soft lanczos upscaling. Best-effort - falls back to the original image + lanczos if the upscaler is unavailable.
- **Thumbnails now use Codex CLI GPT Image 2** (bot reference images attached, deterministic "Saved at:" output claim) instead of the FAL API.

### Intro & rounds
- **Intro pulled from the RSS headline**: Big Tony opens the show by introducing the night's headline (the RSS title), announced before the article body is fetched.
- **1 round per article paragraph** in debate mode - each paragraph is debated exactly once (no repetition), capped at `max_paras` so a long article never balloons to 100+ rounds / hours of audio.

### TTS reliability
- **TTS now uses the resident PocketTTS HTTP server** (`:8769`, multipart `voice_wav`) instead of spawning a CLI subprocess, which OOM'd the 8GB GPU and returned exit 1. Calls are also serialized to avoid GPU contention.

### Music bed
- **Story-adaptive Stable Audio 3 music bed**: the resident medium model (loaded once in the Pinokio Gradio UI) generates the full bed through its `/generate` endpoint - no second model load, internally chunked @380s (6:20). The bed prompt is adapted to the debate's own text, and the bed is sidechain-ducked under the speech during the mix. Falls back to a stock SoundHelix track if SA3 is unavailable.
- **SA3 startup port prompt**: because SA3's Pinokio launcher opens on a different localhost port each run (7860, 7861, ...), the pipeline probes 7860-7890 for the SA3 `/config` signature and asks the user to confirm/enter the port before doing any work.

## [1.1.0] - 2026-08-14

Retention + reach upgrades, earned scoring, and full audio production.

### Format & retention
- Cold-open hook: best line pulled to the front of the episode and rendered as a big quote card over the intro music
- Per-segment running score ticker overlaid on the video (long-form + shorts)
- Shorts get a hook card at the start and a "Full debate / Subscribe" CTA card at the end
- New `CRAYON_FX` toggle dict to switch any visual/feature on or off without touching filter code

### Smarter scoring & topics
- Earned scores: Big Tony now judges each round out of 20 (INSANITY + DELIVERY) instead of random noise; the standings and winner reflect who actually argued well (falls back to random if unparseable)
- Trend-scored topic selection: RSS candidates are ranked by Google Trends search demand + trajectory before picking (free pytrends), with the old random pick as a fail-open fallback

### Audio
- Full-length background music bed with sidechain ducking under speech (replaces the 8-second intro-only music)
- `_generate_music_bed()` hook points at Stable Audio 3 as the bed source once installed

### Distribution
- YouTube chapters (Cold Open / Intro / Round N / Score Update / Winner) auto-appended to the description
- Auto creator comment (topic + discussion prompt + Discord invite) posted after each immediate upload

## [1.0.0] - 2026-07-31

Initial release - the complete headless AI debate show pipeline (27 commits).

### Core pipeline

- Headless AI debate show: 5 AI bots (Duck Pope, Broccolini Biceps, Big Tony Mozzarella, Bro-Tech, Skibidi Sarah) debate RSS-sourced topics via LM Studio
- Big Tony referee rework: silent scoring, intermissions every 5 rounds, proper winner ending
- RSS ingestion from Reuters (FeedSpot), junk-article filtering, paragraph cap to prevent bloated episodes
- Bot topic adherence + clickbait title/desc/tags generation
- LLM-generated YouTube tags per topic (replaced hardcoded tags)
- Custom rounds support for manually chosen topics
- Round target 48 with repeat-paragraph filling (e.g. 24 paragraphs x 2 passes)

### Rendering & effects

- Smooth 2x pre-scaled centered zoompan on video clips
- Audio waveform overlay (per-bot colors, compand + draw=full), landscape 30% width, portrait full-width
- ASS styled burned subtitles (mrbeast word-level animation), Windows path fix
- Long-form wired to zoom + waveform effects
- Removed xfade transitions (simple concat)
- `+faststart` + `avoid_negative_ts` on final outputs

### Shorts

- 5 x 9:16 vertical shorts per episode, rendered before long-form, no music
- Viral shorts: multi-factor brutal scoring (hook / retention / genz / political / quote), poll-until-8+, mid-loop 8+ stop
- Resume-safe no-overwrite rendering (skips existing short files)
- Per-short upload prompt, no staggering

### Voice & TTS

- PocketTTS voice clones per bot, one WAV reference each
- Skibidi Sarah plain ASMR reference (pitched clip), volume normalized
- TTS re-queue with exponential backoff (1s/2s/4s, then 3s/6s/9s)
- TTS worker shutdown race fixed - waits for pending tasks

### YouTube, Discord & scheduling

- YouTube upload with native scheduling (Melbourne AEST/AEDT -> UTC), tqdm progress bars
- Per-channel YouTube credentials
- Shorts playlist support, short queue system
- Discord announcements after every upload (LLM-generated rich text)
- Schedule server v4 (port 8771): deferred public uploads, ThreadingHTTPServer
- Episode counter only ticks on successful upload

### Reliability

- Resume system: skips already-rendered shorts, saved state, persistent batch reuse + cleanup
- ffmpeg timeouts scaled to audio duration (4.8h mix no longer hits 60s timeout), concat timeout 2400s
- Cancel + restart on article fetch failure
- STT self-test for TTS verification

### Security

- FAL API key moved out of source code - now read from environment / local `.env` (gitignored)
