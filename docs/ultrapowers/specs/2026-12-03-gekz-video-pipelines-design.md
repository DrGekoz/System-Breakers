# GEKZ Video Pipelines — GEKZ Radio, The Sauce, Iceberg Videos

Date: 2026-12-03
Status: awaiting Joe's approval

## Problem Statement

Joe runs three tech shows as one brand on the DrGekoz YouTube channel. Today only two of
them exist as content engines and neither produces video:

- **GEKZ Radio** was a daily tech-news video pipeline whose project folder
  (`F:/aaaaaVIBECODING/GEKZ-Radio/`) is gone from disk and was never pushed to GitHub. Only
  the `gekz-radio` skill, the cron wrapper and `gekz_tts.py` survive. Its cron is disabled.
- **The Sauce** is a Discord-only curator (`~/.hermes/scripts/sauce-curator.py`, every 6
  hours): it finds new AI/dev GitHub repos and posts text plus an edge-tts voice note to
  `the-sauce` and `tools-sauce`. It is not Andrew — it is a generic Microsoft voice, it has
  no video, no thumbnails and no YouTube presence.
- **Iceberg Videos** does not exist at all, though Joe has written the full showrunner
  system prompt for it (18 entries, 5 tiers, 18–25 min, 3-day cadence).

All three should be real videos on the DrGekoz channel, in Joe's own cloned voice, with
branded motion graphics, real screenshots and demo footage of the tools and stories being
covered, thumbnails that feature Joe's face, and an announcement pipeline that posts the
description and the YouTube link. Today none of that is true for any of them.

## Solution

Three thin show pipelines sitting on one shared core, all inside
`F:/aaaaaVIBECODING/System Breakers/`:

```
System Breakers/
  video-core/          shared library: voice, script, assets, motion, timeline,
                       compose, thumbnail, upload, discord, cleanup, state, brand
  GEKZ Radio/          daily tech-news video      (15 min)
  The Sauce/           daily new-tools video      (8-10 min, 4-6 tools)
  Iceberg Videos/      every-3-days iceberg doc   (18-25 min, 18 entries / 5 tiers)
```

Every show narrates in the existing **DRS Joe Williams clone** (`HiggsTTS/refs/higgs_drs_ref.wav`)
through the **live Higgs TTS shim on `:8769`**, with a per-show register tag. Motion graphics
come from **motion-director** (HyperFrames, 266 moves), rendered locally and composited over
scraped screenshots, demo GIFs and clips so the picture always matches the line being spoken.
Thumbnails are generated with the **codex image-gen CLI** from a set of white-background
refs of Joe, and every episode ends with **YouTube upload → thumbnail → captions → Discord
(description + link) → purge of that episode's cache, assets and renders**.

Remotion is retired from these three pipelines. It stays untouched for Split Node, Crayon
Lore, Shorts and Consciousness Protocol.

## User Stories

### Shows and output

1. As Joe, I want three separate show folders under `System Breakers/`, each with its own
   entry point, so I can run or debug one show without touching the other two.
2. As Joe, I want GEKZ Radio to publish a ~15 minute episode every day at 08:00 Melbourne
   time, so the channel has a daily anchor.
3. As Joe, I want The Sauce to publish an ~8-10 minute episode every day covering 4-6 new
   tools, so the show has depth instead of a rapid-fire link dump.
4. As Joe, I want Iceberg Videos to publish an 18-25 minute episode every 3 days at 18:00,
   so it has room for 18 entries across 5 tiers.
5. As Joe, I want all three to land on the DrGekoz channel in three playlists — GEKZ Radio,
   The Sauce, Iceberg Videos — so they are separable for viewers.
6. As Joe, I want every episode to be 1920x1080 H.265 NVENC at 12 Mbps with AAC 320k and
   normalised loudness, so the whole channel looks and sounds like one product.
7. As Joe, I want every episode title to be a clickbait curiosity-gap title with no episode
   numbers and no channel name, so each video stands alone in a feed.
8. As Joe, I want a hard cap on length per show, so a weak news day cannot produce a 40
   minute Radio episode or a 6 minute Sauce episode.

### Voice

9. As Joe, I want every second of narration in my own cloned voice from the existing DRS
   reference on Higgs TTS, so all three shows sound like me, not like Microsoft Andrew.
10. As Joe, I want each show to have its own register, sent as Higgs tags — Radio
    `excited`, Sauce `amused/smug`, Iceberg `measured/skeptical` — so the three shows are
    distinguishable by ear even though the clone is identical.
11. As Joe, I want narration split into sentence-sized chunks before synthesis, so one long
    paragraph can never produce the runaway clips the shim already logs.
12. As Joe, I want every clip's real duration measured with ffprobe as it is generated, so
    the video timeline is built from measured audio and never from a guessed words-per-second.
13. As Joe, I want a clip whose duration is wildly out of proportion to its word count
    treated as a failure and retried, so a 7-second line can never ship as a 163-second clip.
14. As Joe, I want the measured clip durations to become the authoritative timeline, so the
    motion graphics, screenshots and subtitles are all cut to what was actually spoken.
15. As Joe, I want synthetic delivery tags stripped from subtitle cues, so bracketed tags
    never appear as on-screen text.

### Scripts

16. As Joe, I want the script written by whichever model Hermes is currently defaulted to,
    so the shows improve automatically when I change my main model and there is no separate
    model config to keep in sync.
17. As Joe, I want Radio's script built from live RSS plus the Hacker News front page, so it
    is genuinely today's news.
18. As Joe, I want The Sauce's script built from live GitHub discovery, so it covers what
    actually shipped in the last few months.
19. As Joe, I want Iceberg Videos to use my written showrunner prompt verbatim as its system
    prompt — 18 entries, 5 tiers, the star-count criteria, the "so what?" filter, the
    verification gate, the idea bank — so the format is exactly the one I specified.
20. As Joe, I want Iceberg Videos to never mention my own projects, repos or local tooling
    as entries, so the show stays pure third-party journalism.
21. As Joe, I want every number that appears on screen or in narration to exist in the
    source material, so the show cannot invent star counts, benchmarks or dates.
22. As Joe, I want each show's description to open with a short hook, then body paragraphs,
    then chapters, then the sources list, then the other-channels box, so the description
    does real work in search.
23. As Joe, I want exactly 15 tags in the fixed 3/3/3/3/3 structure, filtered against the
    episode corpus, so tags stay relevant and never ship as misspelled noise.

### Assets — the part Joe asked for explicitly

24. As Joe, I want the pipeline to download images, screenshots, demo GIFs and short videos
    of the tools, articles and incidents being covered, so the video shows the real thing
    instead of stock art.
25. As Joe, I want official screenshots, README images and demo GIFs ranked above random search
    results, so breadth never costs trustworthiness.
26. As Joe, I want each downloaded asset named from its alt text, caption or page title plus
    its role (hero, ui, readme, demo, logo, terminal), so a human can look in the folder and
    know what each file is.
27. As Joe, I want each asset shown at the correct moment — the asset for a tool appears on
    the sentence that introduces that tool, not three entries later — so the video tracks the
    narration.
28. As Joe, I want downloaded video clips and GIFs played rather than frozen as a single
    frame, so demos actually move.
29. As Joe, I want tasteful motion applied to still screenshots and images (slow push, drift,
    parallax, highlight sweep) so a static screenshot never sits dead on screen for 40
    seconds.
30. As Joe, I want a visible attribution/sources list in the description for every external
    asset and source, so the videos are defensible.
31. As Joe, I want duplicate and off-topic assets rejected before they reach the timeline, so
    one image cannot be recycled across six entries.
32. As Joe, I want a deterministic fallback when a page yields no usable assets — a generated
    card in the show's own style rather than a broken or blank frame.
33. As Joe, I want assets that fail to download or decode to be dropped and logged rather
    than silently rendered black.

### Motion graphics

34. As Joe, I want motion-director installed as a Hermes skill and driven by its own CLI, so
    the moves are the library's proven ones and not hand-rolled ffmpeg.
35. As Joe, I want a GEKZ brand definition (colours, fonts, logo) that all three shows share,
    so the channel looks consistent.
36. As Joe, I want the motion library chosen per beat from the catalogue — a number spoken
    gets a counter, a list gets ordinal cards, a repo gets a code/repo move, a tier change
    gets the iceberg reveal — so graphics are motivated by the words.
37. As Joe, I want never more than one move within four seconds, so the video does not turn
    into a slot machine.
38. As Joe, I want transparent overlays composited over the narration's footage where they
    help, and opaque B-roll between beats, so motion graphics enhance the assets rather than
    covering them.
39. As Joe, I want every rendered move frame-audited (contact sheet, resolution, duration,
    alpha where applicable) before it enters the timeline, so a broken render cannot ship.
40. As Joe, I want show intro, tier/chapter transitions and outro built from the same move
    library, so there is one visual language per show.
41. As Joe, I want Remotion removed from these three pipelines entirely, so there is one
    motion engine to maintain instead of two.

### Thumbnails — Joe's face

42. As Joe, I want the 10 supplied photos renamed to the expression each one actually is, so
    the reference set is usable by name.
43. As Joe, I want a definitive reference set of me on a white background: 6 expressions
    across 3 outfits (tee, hacker hoodie, collared shirt) plus pointing-left and
    pointing-right poses, so thumbnails have the right face for the right hook.
44. As Joe, I want those generated with the codex image-gen CLI using the renamed originals
    as references, so the face is recognisably me and not a stranger.
45. As Joe, I want every generated ref validated — right size, white background, single
    person, face intact — before it is accepted into the set.
46. As Joe, I want the pipeline to pick the ref that matches the episode's emotional hook
    (shocked for a shock story, smug for a "you're being ripped off" story, angry for an
    outrage story), so the thumbnail is not random.
47. As Joe, I want the thumbnail to be a 1280x720 JPEG under 2 MB with short bold text burned
    in, so it is readable at feed size and always uploads.
48. As Joe, I want the originals archived before deletion rather than destroyed outright, so
    an irreplaceable source set is never lost to a bad batch.

### Publication and cleanup

49. As Joe, I want the upload to verify it is on the DrGekoz channel before it starts, so a
    credentials mix-up cannot silently publish to the wrong channel.
50. As Joe, I want uploads to be idempotent, so a re-run never double-publishes a day.
51. As Joe, I want native captions generated from the actual narration text and uploaded, so
    captions are correct rather than machine-guessed.
52. As Joe, I want the Discord announcement to be exactly the video description plus the
    YouTube link, so it is one readable post and not a duplicate wall of text.
53. As Joe, I want Radio to keep announcing to its existing channels, The Sauce and Iceberg
    Videos to announce to the-sauce and tools-sauce, so nothing moves without my say-so.
54. As Joe, I want an episode's cache, assets and renders deleted only after the video id,
    thumbnail, captions and Discord post are all confirmed, so a half-finished episode is
    never garbage collected.
55. As Joe, I want the state file for a completed episode kept even after its media is
    purged, so history and idempotency survive the cleanup.
56. As Joe, I want resume to work for any interrupted stage before upload, so a crash at the
    render step does not re-run discovery and re-bill TTS.

### Operation

57. As Joe, I want one cron per show driving its pipeline unattended, so shows ship without
    me clicking anything.
58. As Joe, I want the existing GEKZ Radio and Sauce crons repointed at the new pipelines
    rather than duplicated, so there is one schedule per show.
59. As Joe, I want a nightly orchestrator cron with an agentic judge that inspects the day's
    runs, patches and re-runs what failed, and keeps going until the jobs are complete, so a
    transient failure does not silently cost me an episode.
60. As Joe, I want every stage to print live progress with counts and timings, so I can tell
    a slow stage from a hung one.
61. As Joe, I want inference serialised — all LLM work, then all TTS, then all rendering — so
    the 8 GB card never has two models fighting.
62. As Joe, I want the pipeline to run as an ordinary Python process I can launch by hand,
    so debugging does not require the cron.
63. As Joe, I want the three shows to be independent at runtime, so a Bonsai/Breeze/ComfyUI
    problem in one does not block another's already-generated audio from rendering.

### Asset scraping breadth, and the audio inside downloaded video

64. As Joe, I want the scraper to pull as many relevant assets as it can find per entry, not a
    fixed 2-4, so the picture is rich — while still rejecting anything whose alt text, caption
    or surrounding context does not relate to the entry, so breadth never becomes noise.
65. As Joe, I want GEKZ Radio to also fetch other outlets' articles about the same news story
    and scrape their images, so one story can be illustrated from several sources instead of a
    single hero image.
66. As Joe, I want every downloaded video classified by faster-whisper before it is placed:
    has speech, or no speech, and separately silent or not silent.
67. As Joe, I want a clip that is not silent and has no speech treated as carrying its own
    music, so our music bed fades out and the clip's own music is used in its place.
68. As Joe, I want that clip's music ducked down to our own music-bed level under narration, so
    the mix stays consistent whether the music is ours or theirs.
69. As Joe, I want a silent clip to leave our own music bed running underneath it, so silent
    B-roll never creates a hole in the soundtrack.
70. As Joe, I want a clip that contains speech to never have our narration spoken over the top
    of it, so we are not talking across someone else's voice.
71. As Joe, I want a speech-bearing clip placed in a narration gap — its own beat with the
    voice held, then narration resumes — so the clip is heard cleanly and nothing overlaps.
72. As Joe, I want any clip whose audio classification fails to be treated as speech-bearing
    and placed in a gap, so a detector failure can never produce two voices at once.

## Implementation Decisions

### Layout and shared core

`video-core` is an importable package next to the three show folders. Each show folder holds
only: `config.py` (its own words-per-second targets, entry counts, register tags, source
adapters), `sources.py` (where its material comes from), `prompts.py` (its LLM prompts), and
`pipeline.py` (the stage sequence). Everything else is imported. Adding a fourth show should
be a config-and-prompts job, not a copy-paste job.

The stage sequence is identical across shows and lives in the core as a named pipeline:
`discover → script → fact-check → assets → tts → timeline → motion → compose → subtitle →
thumbnail → upload → captions → discord → purge`. Every stage writes a state marker so resume
is per-stage.

### Seams (where this gets checked)

Three seams, highest possible:

1. **`video-core.voice.synthesise(text, register) -> [Clip]`** — the one place audio enters.
   Everything downstream trusts `Clip.duration_sec` measured by ffprobe. Replacing Higgs with
   another engine is a one-function change.
2. **`video-core.motion.place(beats, brand) -> [RenderedMove]`** — the one place a graphic is
   chosen and rendered. Swapping motion-director for something else touches nothing else.
3. **`pipeline.run(episode) -> EpisodeResult`** — the one place an episode is produced. Every
   show is a different config and prompt bank behind the same call, so a single integration
   test proves all three.

### Voice

Higgs TTS shim at `http://127.0.0.1:8769`, multipart `POST /tts`, fields `text`,
`voice_wav` (path to `HiggsTTS/refs/higgs_drs_ref.wav`), `instruction` (register tags),
`seed`, plus the legacy `emotion` field the shim already tolerates. Chunks are sentence-sized
with a hard character cap, synthesised sequentially, each measured with ffprobe.

Two guards learned from the shim's own log: a duration sanity check (actual seconds vs
expected from word count — anything beyond roughly 2.5x is a runaway and is retried with a
new seed), and a retry ladder with backoff for HTTP and decode failures. The shim reports
register drift; that is logged, not fatal.

TTS is the second stage in the global GPU order. The pipeline refuses to start TTS if the
shim health check fails, and prints the exact launch command instead of silently producing
nothing.

### Scripts

Script generation shells out to the Hermes CLI one-shot, so the model is whatever Hermes is
defaulted to at run time — no model name is pinned anywhere in the pipelines. Bonsai remains in
use only for cheap tagging/fact-check passes where the existing code already depends on it.

Radio keeps the surviving method: RSS + Hacker News, top 5-8 stories, cold open, per-story
beats, sign-off. Length is steered by writing additional stories from the unused pool rather
than by asking for more words, and the final measured duration is compared to target and
logged.

The Sauce turns discovery into 4-6 deeply-covered tools: for each, a plain-English what-it-is,
a screen walkthrough of the README/UI via its own screenshots, and what it replaces.

Iceberg Videos takes Joe's showrunner prompt verbatim as the system prompt, plus a theme
picker over the 65-entry idea bank with a seen-themes store so episodes do not repeat. Its 18
entries are researched per tier with the star-count windows from the prompt, each entry
passing the three-part "so what?" filter and the verification gate before it is allowed into
the script. Output is the exact markdown package from section 7 of that prompt, and the
production manifest becomes the asset plan directly.

### Assets

Breadth first, then filter. Per entry the resolver walks the whole preference ladder and keeps
everything that survives: the canonical page's `og:image` and `twitter:image`, every in-page
`<img>` with non-empty alt text, README embeds, `<video>`/`<source>` tags, linked demo clips,
and GitHub social preview. For GEKZ Radio it additionally runs the same scrape against other
outlets' coverage of the same story (matched by headline entities and publication date), so a
single news beat can be illustrated from several articles. There is no per-entry asset cap;
the constraint is relevance, not count.

Relevance is judged from alt text, caption, figure context and page title: an asset is kept
when it shares entities or keywords with its entry, and dropped otherwise. Near-duplicate
images are collapsed by perceptual hash. Images and GIFs download directly; demo clips that
only exist on video platforms are fetched with yt-dlp at capped resolution and trimmed.

Naming is `NN_<role>_<slug-from-alt>.ext` where the slug comes from alt text, caption or page
title, so the folder is self-describing and the timeline can match on role and slug.

Motion on footage is deliberately restrained — a slow push or drift on stills, a highlight
sweep on UI screenshots — and is applied when the still would otherwise hold for more than a
few seconds.

Attribution is collected as it is scraped and emitted into the description's sources section.

### Audio of downloaded video

Every downloaded clip is classified before it can enter the timeline, using faster-whisper for
speech detection plus a silence measurement (mean and peak loudness over the clip).

| Clip audio            | Our music            | Our narration                       |
|-----------------------|----------------------|-------------------------------------|
| Silent                | keeps playing        | plays over the clip                 |
| Not silent, no speech | fades out; clip's own music used, ducked to our music-bed level | plays over the clip |
| Speech                | fades out            | held — the clip gets its own beat   |

A clip classified as speech-bearing is scheduled as a narration gap: the clip plays in full
with its own audio, the voice is silent for that window, and narration resumes on the next
sentence. Classification failure is treated as speech-bearing, so two voices can never collide.

The mix therefore has three inputs — narration, our music bed, and per-clip audio — with music
ducking driven by whichever music source is active in that window.

### Motion

motion-director is cloned and installed into the Hermes skills folder
(`skills/creative/motion-director`), not vendored into the repo. The pipelines call it as
`node <skill>/scripts/move-render.mjs --move <id> --brand <brandDir> --aspect 16:9 ...` and
`node <skill>/scripts/check-setup.mjs` first, so a missing HyperFrames/Chrome is reported with
its exact fix instead of failing deep in a render.

A GEKZ brand directory is authored by hand rather than scraped, because there is no GEKZ
website to intake and the channel look is Joe's call: dark base, one accent per show, a
display face and a mono face, and a GEKZ wordmark (generated once with the codex image CLI
since the old Radio logo lives only in the deleted project).

Beat→move selection reads only the catalogue files for the categories in play, picks one move
per idea, enforces the four-second spacing rule, and writes a placement list before rendering
so the plan is inspectable. Renders are frame-audited.

### Thumbnails

Two-step. First, a one-time ref build: the 10 supplied photos are visually read, renamed to
their real expressions, then used as references for a white-background set — 6 expressions ×
3 outfits plus pointing-left and pointing-right. Each output is validated (dimensions, single
face, near-white background, subject present) and rejects are regenerated once.

Second, per episode: immediately after the script is written, the same Hermes default model that
wrote it selects the ref — it sees the script, the hook and the list of available refs
(expression, outfit, pose, and a one-line description of each) and returns both the chosen ref and
the thumbnail's short bold text. This is a model decision, not a keyword scorer, because the
right face depends on the episode's emotional argument rather than on a word list. The codex
image CLI then composes a 1280x720 thumbnail from that ref with the show's graphic language. Text is burned with ffmpeg as well, so the thumbnail is
readable even if the image model ignores the layout instruction. Final JPEG is checked under
2 MB before upload.

The first supplied photos are archived to a zip before the loose files are deleted.

### Publication

Credential file `~/.youtube-upload-credentials-gekz.json`, channel asserted as
`UCttvR9fM-xSqfDTVJ_sBEpg` before upload. Resumable upload honours HTTP 308 acknowledged
ranges. Idempotency: a per-day record of published video ids plus a channel-side check before
uploading.

Captions are built from the narration text and measured clip boundaries (not STT), uploaded as
native captions.

Discord posts the description text and then the watch URL. GEKZ Radio keeps its existing
channels; The Sauce and Iceberg Videos post to `the-sauce` and `tools-sauce`.

### Cleanup and state

Per-episode work directory `<Show>/work/<episode_id>/` holds `cache/`, `assets/`,
`renders/`. State lives separately in `<Show>/state/episodes/<episode_id>.json` and is
never purged. The purge stage runs only when a single gate evaluates true: video id present
AND thumbnail attached AND captions inserted AND every Discord post acknowledged. It deletes
the work directory only; it does not touch state, credentials, brand assets or the ref set.

### Crons

One production cron per show plus one nightly supervisor:

- GEKZ Radio — daily 08:00, no-agent script, repoints the existing job.
- The Sauce — daily ~12:00, no-agent script, replaces `the-sauce-curator` (the 6-hourly
  Discord tool posts stop).
- Iceberg Videos — every 3 days 18:00, no-agent script.
- Nightly supervisor — agentic, 02:00 daily, inspects the day's runs, patches and re-runs
  failures until the episodes are complete, and reports what it changed.

## Testing Decisions

Good tests here assert observable output, not internal wiring: a stage's artefacts on disk, a
returned dataclass's fields, the ffprobe of a produced file, the payload posted to Discord.

- **Unit-testable in isolation, no GPU and no network:** asset naming and slugging from alt
  text, alt-text relevance rejection, perceptual-hash dedupe, tier assignment by star count,
  beat→move selection and the four-second spacing rule, duration sanity checking, the
  clip-audio classification table (silent / music-only / speech) driving both the narration
  gap and the music-duck decision, description assembly with the character budget, tag-block
  slicing, purge gating, state transitions and resume.
- **Contract tests against fakes:** the Higgs client against a local stub HTTP server
  (including a deliberately runaway response), the motion wrapper against a fake renderer,
  the uploader against a fake resumable endpoint that returns a 308 mid-stream.
- **One integration test per show** driving `pipeline.run()` with LLM, TTS, motion and upload
  faked, asserting the produced timeline is complete, every narration clip is placed, every
  asset appears at most once, and the purge gate is false until all four confirmations are set.
- **Prior art:** the repo already has `pytest.ini` and per-project `tests/` folders
  (Deleted Reddit Stories, Crayon Lore). Same shape, same runner.

## Out of Scope

- Split Node, Crayon Lore, Shorts and Consciousness Protocol — untouched, they keep Remotion.
- Any new YouTube channel. All three publish on DrGekoz.
- Recover the deleted `GEKZ-Radio` project; this is a clean rebuild from the documented method.
- Rewriting the Iceberg showrunner prompt; used verbatim.
- Live-action filming, talking-head footage, or lip sync.
- Music: a light bed only, from the existing local pool, not a new music pipeline.
- Deleting or modifying any already-published video.

## Further Notes

- The Higgs shim's log already shows a runaway clip (163 s where 7.4 s was expected), which is
  why the duration guard and sentence-sized chunking are spec'd as requirements rather than
  niceties.
- motion-director needs Node 22+ (have 26) and ffmpeg (have 8.1.1); HyperFrames is fetched via
  `npx` on first run, about 2 GB of disk.
- `cross_channel_descriptions.py` already owns the channel registry and the other-channels
  box; the new shows should register there rather than growing a second registry.
- The 10 supplied reference photos are the only source of Joe's likeness for thumbnails, hence
  the archive-before-delete decision.
