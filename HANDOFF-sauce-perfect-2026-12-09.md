# HANDOFF — The Sauce: per-shot authored shots, perfect render, Pixabay at 95%

Written 2026-12-09 for a fresh agent (deepseek v4 pro). Everything below is either measured
from disk this session or explicitly marked as unverified. Read section 2 before touching
anything: the custom-scene work that looks finished is **not wired into production yet**.

---

## 1. Mission and definition of done

Joe's goal, in his words: every motion graphic and all editing happens in HyperFrames, and a
**custom design is coded and built for each frame** — not a library template picked per beat.
That applies to all future episodes and all shows, not just this one. Pixabay footage must be
relevant to 95%, proven by five consecutive passing runs.

"The Sauce is perfect" means, concretely:

1. Every one of the 71 shots in ep002 is a bespoke, authored composition whose content comes
   from that shot's narration sentence — no library move, no substituted stock clip, no
   abstract graphic standing in for a specific claim.
2. No sampled frame in any shot is sparse, low-contrast, or legible-only-at-the-end. Rule:
   something meaningful is on screen at every second, not just the last third.
3. The episode renders to a verified master: 3840x2160, 30fps, HEVC, exact frame count, full
   decode with no errors, audio phase-synced at every shot boundary.
4. Metadata, thumbnail text, captions, chapters, description sources are correct.
5. Pixabay gate: 5 consecutive batches, each >= 95% sentence coverage and >= 95% clip
   relevance by the local vision judge, from a cold/fresh start.
6. Joe watches it and says it's good. Publishing waits for that.

---

## 2. Where the work actually stands (measured, not remembered)

Repo root: `F:\aaaaaVIBECODING\System Breakers`
Show root: `F:\aaaaaVIBECODING\System Breakers\The Sauce`
Episode: `...\The Sauce\episodes\ep002`
Python for all pipeline work: `C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe`

**ep001 is published and must not be touched** — YouTube `RMm7ky-1Zcg`, thumbnail verified,
playlist `PLSz5pbEdTyk4`, delivered to Discord channels 1497930083736879154 and
1518885507306881066. It is a working reference, not a playground.

ep002 state:

- Script hand-authored (Take-Two takedown story), 9 blocks, 77 narration clips, 1,944 words,
  939.3 s. Injected by `episodes/ep001/inject_ep002.py` from
  `episodes/ep001/script_rewrite_takedown.md`.
- Voice complete: `ep002/voice/n000..n076.wav` + `manifest.json` + `narration_map.json`.
- `ep002/episode.json` stages all report `done`: research, script, voice, assets, shotlib,
  thumbnail, metadata. Stage status is NOT quality evidence — the shotlib stage "done" shipped
  25 substituted shots.
- The template-based cut exists: `ep002/shotlib/shots/final_4K60.mp4`, 939.324 s, 3840x2160,
  30fps, 1.29 GB. `build_result.json` says 71 shots, 25 footage / 46 motion, 25 substitutions,
  relevance median 0.68, and `"25 shots were substituted"`.
- **Do not publish that cut.** Substitutions are semantically wrong, not merely weak: frames
  checked by hand include "OVERCLOCKED MEMORY, BANDWIDTH BOOST" rendering a collaboration toast
  ("You and Jordan Lee are collaborating… Accepted"), "LEAKED GTA VI BUILDS CIRCULATING"
  rendering a "Summarise this page / ctrl shift S" browser prompt, and 11:40 showing a generic
  iPhone mockup.
- Not published: no `publish-receipt.json` in ep002.
- Metadata still says title "Take-Two's GitHub Takedown and the Engineering That Survives";
  Joe approved "Take-Two Deleted 1,200 Repos in One Day". Thumbnail (`thumbnails/ep002_thumb.jpg`)
  still reads "13800 GONE"; approved copy is "1,200 REPOS / GONE". The image itself is approved.
- Captions: `captions/captions.srt`, 77 cues, 0:00-15:39, but the stage warned narration
  timestamps would overlap and fell back to sequential timing. Verify against the WAVs before
  trusting it.

The in-flight custom cut — this is the real reference implementation:

`...\ep002\custom-hyperframes-test\`

- 71 authored scene modules, `src/scenes/000.mjs` … `070.mjs`, plus `src/pages/[shot].astro`.
- `shot-inventory.json` is the source of truth for timing: fields `shot`, `start_frame`,
  `frames`, `duration`, `voice` (list of WAV paths), `narration`, `old_cue`. 28,183 frames,
  939.4 s total, 77 voice files referenced exactly once each.
- Authoring contract per shot module (the astro page enforces all three exports exist):
  - `export const markup` — the HTML for a 1920x1080 composition, classes namespaced `.sNNN-*`
  - `export const css` — scoped styles for that markup
  - `export const motion` — anime.js v5 timeline statements against `tl`, using `ms` (shot
    length in ms) and `stagger()`, e.g. `tl.add('.s003-card',{opacity:[0,1]},ms*.20)`
- `[shot].astro` builds `#root` with `data-composition-id`, `data-start`, `data-duration`,
  `data-width/height/fps`, loads `assets/anime-5.0.1.umd.js`, and exposes a deterministic clock
  at `window.__timelines[shotId]` with `seek/time/pause/duration` so HyperFrames can seek.
- Toolchain: astro 7.4.14 + animejs 5.0.1 (pinned in package.json); HyperFrames CLI 0.8.188
  resolved from the npx cache by explicit version — the script refuses any other version.
- `render_ep002.py` stages: `build` (astro build, asserts 71 unique scene sources) →
  `preflight` (HyperFrames `check` at 6/50/88% of each shot, 3 workers, writes
  `layout-results.json`, hard-fails on any failure) → `render` (per shot: `check` then
  `render --strict --no-best-effort --workers 3`, assert exact frame count at 1920x1080@30,
  sample 3 frames for blank/motion assertions, write a per-shot receipt keyed on source hash +
  assets hash + CLI version) → `assemble` (concat, build narration WAV from the 77 clips in
  order, scale to 3840x2160 lanczos, hevc_nvenc preset p5 18M, AAC 256k, then full decode and
  a per-boundary audio cross-correlation assert > 0.97).

Measured state of that render (22:13, nothing running):

- Layout preflight: **20 of 71 pass**. Failures: 011, 016, 018-070 (51 shots).
- Render: **30 of 71 shots** complete, 362.6 s of 939.4 s. It stopped at shot 030 — that log is
  0 bytes, timestamped 21:52, and no node/python render process is alive. Cause not established;
  treat as an interrupted run, not a code bug, until proven otherwise.
- `assemble` has never run. No 4K custom master exists.
- Quality scan I ran (mid-frame only, 960x540, greyscale): ink coverage of the frame is
  **1.4-4.6%** for most shots — the graphic is barely present at the midpoint. 11 of the 30
  (003, 005, 006, 009, 011, 013, 022, 024, 026, 027, 028) fall below contrast/ink floors.
  Shots 000, 001, 021 are bright and high-variance (different treatment, worth a look).
  This is a proxy metric, not a visual verdict — the Hermes vision tool is currently broken
  (invalid Gemini key), so nobody has actually *looked* at the contact sheet yet.
- Contact sheet for eyeballing: `custom-hyperframes-test\contact-30-rendered.jpg` (I made it;
  30 mid-frames, shot-numbered).

Corresponding defects already logged in the older handoff, still open:

- Third element of a flow lands later than the spread implies, and its arrow is already visible,
  so the sequence looks unfinished mid-shot.
- Flow cards render very wide and mostly empty when only two are visible.
- `.card .det` supporting text is too dark at video scale.

**The gap that matters most:** `shot-library/python/shotlib/custom_scene.py` (LLM spec →
generated HyperFrames HTML) and `shotlib/renderers/hyperframes.py::render_scene()` (renders a
generated scene dir via `move-render.mjs --move-dir`) both exist and were proven standalone, but
**nothing in the production path imports either of them** (grepped this session). The production
path (`video_core` → `shotplan` → `shotlib/render.py`) still picks library templates and
footage. The 71 authored scenes live only inside the ep002 test directory. So there are two
competing notions of "custom" on disk and neither is the production renderer.

---

## 3. How the pipeline works today (so you don't reinvent it)

- `video_core/episode.py` owns an episode: stages in `episode.json`, resumable. Run with
  `python -m video_core.episode --show sauce --episode 2` (also `--restart`, `--minutes`).
  A stage resumes from its status; to force one, set `stages.<name>.status = "pending"` and
  delete the artifacts you want regenerated.
- Voice is resumable per clip: `voice/manifest.json` now maps clip filename → text, and
  `voice_pending()` lets a resumed run skip the whole LLM→voice→LLM swap when every clip is on
  disk. GPU handoff (`gpu_handoff.pause_local_llm()`, disable with `GEKZ_VRAM_HANDOFF=0`) pauses
  the local LLM around TTS so the 8 GB card isn't double-booked.
- `video_core/publish.py` gates: measured narration duration vs master duration (show-aware,
  sauce must match its own narration), receipt bound to a release marker, thumbnail gate.
- `shotplan/assignment.py` decides per beat: `kind` is `footage` or `motion`; footage slots are
  spread, never adjacent, jittered by seed; motion beats get a `template` (library id) and an
  `engine` (`hyperframes` | `manim` | `remotion` | `rapier3d`). It also enforces a footage-mix
  band and rejects unknown engine templates.
- `shotlib/render.py` renders by bucket (browser/manim/footage) in parallel, caches segments at
  `work/segments/NNN_FFFFFFFF.mp4` with an audit check, and on any failure substitutes another
  template up to `MAX_SUBSTITUTES` then falls back to `FALLBACK_TEMPLATE`. **This substitution
  loop is the mechanism that shipped wrong visuals** — it prefers something-on-screen over
  nothing, which is exactly backwards for this show.
- `shotlib/render.py::_render_one` footage branch calls
  `footage_verify.pick_verified(beat, duration, context=show)` and raises when nothing passes,
  so an unverified clip can no longer ship *as footage*. But the raise is then swallowed by the
  substitute loop — that is the bug to close.
- Relevance stack: `queries.plan()` (sentence → Pixabay query, `physical|abstract`, with a
  deterministic `_physical_override()` for technical-sounding but filmable beats),
  `vision.judge_*()` (local Gemma judge, `GEKZ_VISION_BASE=http://127.0.0.1:8083/v1`,
  `GEKZ_VISION_MODEL=gemma4-uncensored-drs`, returns `depicts` + `score` 0-100),
  `footage_verify.pick_verified()` (per (clip, sentence) cached verdicts, retries with head
  noun, never returns a rejected clip).
- Editorial gates in `video_core/sources.py`: for sauce, the description must carry **one link
  per tool the script names**, and publication is refused when the script names none of the
  researched tools. Committed as 5a7895b ("source links must be evidence, and visuals must match
  their sentence").
- Local inference: Gemma 4 uncensored llama.cpp server everywhere (commit bb043aa). **Do not
  start LM Studio.** Do not route LLM work to a cloud model — the deterministic/adaptive logic
  belongs in code around the model, not in prompt hope.

---

## 4. Work plan, in order. Do not skip ahead; each phase has a gate.

### Phase 0 — Environment preflight (15 min, blocks everything)

Verify, and do not proceed on assumption:

1. `py -3.11` exists at the path above; `node` on PATH; HyperFrames 0.8.188 present in the npx
   cache (the script asserts this); `node_modules/astro/package.json` version 7.4.14 in the test
   dir.
2. Local LLM reachable (Gemma 4 cpp server). If it is down, start **that**, never LM Studio.
3. Vision judge: `GET http://127.0.0.1:8083/v1/models` lists `gemma4-uncensored-drs`. Without
   this, every footage verification silently degrades — no Pixabay work can be measured.
4. TTS shim: `:8769` answering, backend on `:8090`. Restart with
   `py -3.11 higgs_service.py start`. After any restart the **first** request costs ~160 s
   (model + KV warm-up); never read that as throughput. Warm throughput is 1.6-2.0x realtime.
5. GPU discipline: RTX 3070, 8 GB. One GPU job at a time. LLM, TTS, HyperFrames render, NVENC
   must not overlap. This is why the nightly chain runs stages strictly sequentially.

### Phase 1 — Fix the authored-scene timeline and legibility (the current blocker)

Why first: the renderer switch exists to kill irrelevance, but the current failure mode is
sparseness. Rendering the remaining 41 shots as-is buys 41 more seconds of nearly-blank frames.

Rules to implement in the authoring contract, then enforce in code:

1. **Land early, hold long.** Every element lands by 35% of the shot and holds to ~95%. No cue
   may exceed `duration - 1.2 s`. Nothing may fade out before the cut except an explicit
   transition element.
2. **A permanent anchor.** Each shot always keeps a structural element on screen from 35% to the
   cut — kicker+headline, the big index numeral, the case-file rule, whatever the composition
   is built around. A frame with zero structural content is a failure.
3. **Density floor.** Every sampled frame must carry at least two visible elements. Add a
   background texture layer to the house style (hairline rules, index numerals, dot hatching,
   gradient veil) so the frame is never flat-empty even during the first 300 ms.
4. **Contrast floor.** Lift muted/supporting text (`.det`-class equivalents) so it reads at
   1080p on a phone. Measure it, don't eyeball it: assert per-frame greyscale stddev and ink
   coverage thresholds in the render step.
5. **Width discipline.** No card wider than ~26% of frame width in a 3-card row; if only two
   cards are up, they must not stretch to fill the row — cap max-width and centre, or land all
   three together and hold.
6. **Variety check.** No two adjacent shots share a composition skeleton. Enforce with a
   signature check across all 71 (e.g. per-shot primary layout tag declared in the scene module,
   plus a structural hash of markup) and fail the build on a repeat.

Then upgrade the automated gate — this is the part that stops the problem coming back:

- Extend the render gate from 3 samples to 5 (`6%, 25%, 50%, 75%, 92%`) and assert, per shot:
  ink coverage above the measured floor, greyscale stddev above the floor, and at least two
  structural elements visible. Calibrate the numbers from shots 000/001/021 (which look
  populated) against 005/009/013 (which look empty), then hard-code them.
- Make the layout preflight (`hyperframes check --at ... --max-issues 0`) a hard gate before
  rendering, and make the render step refuse to write a receipt for a shot that fails the
  frame checks. A failing shot must be fixed, never substituted.
- Delete the substitution path for authored scenes. If an authored shot fails, the run stops
  and names the shot. No fallback template, no "least-bad" pick.

Gate: re-render the 30 existing shots; every one passes the 5-sample frame gate; a fresh
contact sheet (5 frames per shot) shows no sparse frame. Show Joe that sheet before going wider.

### Phase 2 — Make per-shot authorship the production renderer (the forever fix)

The reference implementation is the ep002 test cut. Promote it; do not build a parallel path.

1. Add an `authored` engine to `shotlib`: it takes (narration sentence, measured duration,
   voice clips, show brand tokens) and produces an authored scene module, builds via Astro,
   renders via HyperFrames, and returns a segment with an exact-frame audit. Reuse
   `renderers/hyperframes.py::render_scene()` and the `--move-dir` patch to
   `motion-director/scripts/move-render.mjs` where useful, but keep the Astro+`[shot].astro`
   determinism (deterministic clock via `window.__timelines`) because that is what made the
   current cut renderable at all.
2. Per-shot authorship means: the LLM writes markup + css + motion **for that sentence**, with
   the sentence's own nouns, numbers, entities and outcomes on screen. Not a layout family with
   slots filled. Layouts (flow/stack/vs/stat/callout) from `custom_scene.py` are acceptable as a
   *starting vocabulary*, never as the finished answer — that module's whole reason for
   existing is that a template can't depict an abstract beat.
3. Never invent facts. Everything on screen must come from that sentence or from facts the
   script states. Same rule the `custom_scene.SYSTEM` prompt already encodes — keep it.
4. Routing: in `assignment.py`, a beat with no **verified** footage becomes `authored`.
   Footage stays only where the 95% gate passed. In `render.py`, close the substitution loop for
   authored shots (Phase 1) and log the failure reason per shot.
5. Determinism and receipts: key each shot on (scene source hash, assets hash, CLI version,
   duration, frame count). Reuse only on exact key+audit match. Assert 1920x1080@30 and exact
   frames after every render.
6. Then repeat the same engine for GEKZ Radio and Iceberg (Joe's rule: every show). Do Sauce
   first and get it signed off.

Gate: a Sauce episode completes start to finish with 0 substitutions and 0 library templates in
the shot plan, using the production entry point (`python -m video_core.episode --show sauce`),
not a standalone script.

### Phase 3 — Finish ep002's custom cut

1. After Phase 1: delete `rendered/NNN.mp4` + `NNN.json` for shots 000-029 and re-render them;
   the receipt key will change anyway once scene source changes, so most will re-render
   automatically.
2. Render shots 030-070. Watch for whatever killed the 21:52 run; if it recurs, capture the
   tail of the failing `render-logs/NNN-render.log` before retrying, and fix the cause rather
   than re-running blind.
3. `assemble`: concat → narration WAV from the 77 clips in shot order → 4K HEVC NVENC → full
   decode (`-xerror`) → per-boundary audio correlation > 0.97. Expect
   `The-Sauce-ep002-custom-HyperFrames-4K30.mp4` at 71 shots / 28,183 frames / 939.43 s.
4. Keep `shotlib/shots/final_4K60.mp4` for comparison. Do not delete working artifacts.
5. Rebuild the contact sheet (5 frames/shot) for review.

Gate: ffprobe shows 3840x2160, 30fps, 28183 frames, hevc + aac, duration within one frame of
939.43 s; decode clean; audio sync assert passes at all 71 boundaries; contact sheet has no
sparse or broken shot.

### Phase 4 — Harden Pixabay to 95% × 5 consecutive

Tool: `shot-library/tools/pixabay_bench.py`
Run: `py -3.11 tools/pixabay_bench.py --episode "<episode dir>" --n 20 --consecutive 5
--target 0.95 --relevance 0.95 --min-picks 3 --fresh --context "<episode subject>"`

Metric definitions, because they are not the same number:

- **coverage** = sentences that got a pick at all / sentences sampled. Must be >= 95%.
- **relevance** = judge-accepted clips / clips actually used. Must be >= 95%.
- **The gate is 5 consecutive batches, fresh** (no cache reuse between them) — one good batch
  is noise. Last known partial: batch 1 at 95.8% decisions / 100% clip relevance before it was
  killed to free the GPU.

Where to harden, in order of expected payoff:

1. `queries.plan()` — subject extraction and the `physical|abstract` call. Most misses are
   queries that describe the *topic* rather than something a camera can film. Extend the
   deterministic `_physical_override()` (action verb + filmable object) rather than trusting the
   LLM to self-correct; it exists precisely because the model refuses filmable beats.
2. `vision.judge_*()` — rubric must force literal subject depiction and return partial credit
   honestly. Log `depicts` + `score` for every candidate, not just tallies, so failures are
   diagnosable after the fact.
3. `footage_verify.pick_verified()` — acceptance threshold, head-noun retry, and the candidate
   shortlist ordering. Cache is keyed per (clip, sentence); make sure a threshold change
   invalidates it.
4. Duration fit — `--min-seconds 6` and the clip's own length vs the shot's measured duration.
5. Build a fixed regression set of hard sentences and require it to pass every run. Include the
   two that killed previous attempts verbatim: "overclocked memory, bandwidth boost" and
   "leaked GTA VI builds circulating", plus "1,200 repositories were removed in a fortnight".

Report path: `shot-library/cache/relevance/*.json`. Attach the 5-batch summary with per-batch
coverage, relevance and pass/fail.

Gate: 5 consecutive fresh batches at >= 95% coverage and >= 95% relevance, log attached.

### Phase 5 — Packaging (only after the visuals are approved)

1. Title: "Take-Two Deleted 1,200 Repos in One Day" (Joe approved; current metadata is the old
   working title).
2. Thumbnail: keep the approved image, replace text with "1,200 REPOS / GONE" (currently
   "13800 GONE"). Export a YouTube-compatible JPEG under 2 MB. The thumbnail is a hard gate
   before captions, Discord announcement or upload success.
3. Captions: rebuild SRT from the **actual TTS input text** (`narration_map.json` + clip
   durations), not from STT and not from the sequential fallback. Verify cue boundaries against
   `voice/*.wav` durations; max two lines, ~42 chars per line.
4. Description: keep the takedown narrative, keep sources — sauce requires one link per tool the
   script names (GitHub DMCA notice 2026-12-03, Inven Global, XDA, VideoCardz, Freewares as
   applicable). `video_core/sources.py` enforces this; make it pass rather than bypassing it.
5. Chapters, playlist, then Discord announcement for the Sauce channels.

### Phase 6 — Publish

Only after Joe reviews the master and says it's good. Upload, verify the thumbnail landed,
verify captions, write the publish receipt, then announce. Never re-upload to "fix" something —
once an episode is out it is permanent; fix forward in the next episode.

---

## 5. Non-negotiables and traps

- **Never kill all `python.exe`.** The TTS shim, the LLM server, MCP servers and episode runs
  all live there. Find the exact PID (`netstat -ano | grep <port>`, then `taskkill /F /PID N`).
- **Never start LM Studio.** Local inference is the Gemma 4 uncensored llama.cpp server.
- **Never fabricate results.** No invented frames, metrics, video IDs, or "should work". If a
  gate can't run, say which gate and why.
- **Never re-add something Joe removed.** If a level, shot, asset or file is missing from a set,
  assume he deleted it deliberately.
- **Do not touch ep001** or any published artifact.
- **Bash heredocs break on apostrophes** in this environment. Use a file-write tool for code
  containing quotes; don't fight it in the shell.
- HyperFrames specifics that cost hours if forgotten:
  - it refuses to capture without `data-composition-id` **and** `data-duration` on `#root`
  - `move.js` must load **after** `#root` exists (it reads `document.getElementById("root")`)
  - `move.js` is served at `assets/move.js`, not `./move.js`
  - a scene that captures but shows nothing is usually a light-ink-on-light-surface bug, or the
    clock isn't seekable — the deterministic `window.__timelines[id]` proxy is the fix
- Repo hygiene: `video-core` is almost entirely **untracked** in git (only 6 files tracked); the
  new engine, shotlib modules and `tools/` are uncommitted, and `video-core/.venv` is loose in
  the tree. Take a checkpoint commit before starting, and follow Joe's rules: README stays
  compact (pitch + instructions, ~150-250 lines), depth goes to CHANGELOG and release notes,
  and every feature change gets a README update plus a release ("rv" = release version:
  commit, tag, push, gh release) in the same pass — never batched.
- The nightly chain is **PAUSED** (`F:\aaaaaVIBECODING\Nightly Pipeline\PAUSED`, since Dec 7).
  Sauce is a stage in it. Do not unpause; Joe dials that himself.
- Joe's working style: no options menus, no permission asks mid-task, no cheerleading. Report
  what is verified vs unverified, in plain text, with real numbers. He runs things himself to
  check, and he reads the frames.

---

## 6. Verification cheat sheet

```
# exact master check (replace path)
ffprobe -v error -show_entries stream=codec_name,codec_type,width,height,r_frame_rate,nb_frames,duration \
  -of json "The-Sauce-ep002-custom-HyperFrames-4K30.mp4"

# full decode
ffmpeg -v error -xerror -i <master> -map 0:v:0 -map 0:a:0 -f null NUL

# per-shot authored render (in custom-hyperframes-test)
py -3.11 render_ep002.py preflight
py -3.11 render_ep002.py render
py -3.11 render_ep002.py assemble

# production episode run (once Phase 2 lands)
py -3.11 -m video_core.episode --show sauce --episode 2

# pixabay gate
py -3.11 tools/pixabay_bench.py --episode "<ep002>" --n 20 --consecutive 5 \
  --target 0.95 --relevance 0.95 --min-picks 3 --fresh

# contact sheet of a rendered set (adapt the inline python already used today)
```

Numbers to assert, not approximate: 71 shots, 28,183 frames, 939.43 s, 3840x2160, 30 fps, hevc +
aac, 77 narration clips used exactly once each in shot order.

---

## 7. What to report back

After each phase: what changed (files), what you measured (command + output numbers), what
passed, what is still unverified, and the single next action. No prose about intent. If a gate
fails, stop and name the failing shot or batch — do not paper over it with a substitute.
