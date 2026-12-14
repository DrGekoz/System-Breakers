# DRS Start Menu Production Pipeline

Status: implementation in progress; focused tests have run, but no production episode/render/upload has been executed as an end-to-end proof
Owner: DRS local production launcher
Scope: queue/ad-hoc episode generation, resumption, YouTube publication, Discord announcement, optional Shorts, service preflight, live progress, audio/TTS invariants

## Executive recommendation

Build one interactive, resumable DRS launcher that delegates production to the existing canonical queue/single-episode runners, rather than duplicating their scrape, packaging, TTS, card, Synctoon, render, upload, and announcement logic. In ADHOC mode, scan existing `ADHOC_(nn)` folders, skip locally verified public YouTube receipts, and process one unpublished folder with a non-empty story transcript. Make the production contracts executable and fail closed: exact-sentence style/action manifests; per-sentence cache fingerprints; measurable 0 dBFS normalization; exact mix/duck settings; a visible streamed log/progress dashboard; and read-back publication receipts. The launcher is the sole user entry point, while existing pipeline modules remain the production engine.

A reproducible pipeline can prevent known defects and prove technical gates. It cannot guarantee that every generated story, image, voice performance, or joke is subjectively perfect; those require model outputs and visual/listening judgment. The design below makes failures visible, preserves resumability, and prevents a failed gate from being mislabeled as a successful published episode.

## Ranked recommendations

Scores are priority (impact 1-10), reliability (confidence 1-10), and implementation risk (risk 1-10, lower is safer). Rank is by weighted priority: protect data/publication correctness first, then remove repeat defects, then improve operator experience.

| Rank | Recommendation | Impact | Confidence | Risk | Why it matters |
|---:|---|---:|---:|---:|---|
| 1 | One resumable, fail-closed orchestrator over the canonical queue and episode runners | 10 | 9 | 2 | Eliminates manual stage drift without cloning the 100+ module production graph; one selection, one status surface, one retry path. |
| 2 | Versioned exact-sentence style/action manifests and cache fingerprints | 10 | 10 | 2 | Prevents stale accented clips and invalid action instructions from surviving a prompt/profile change; only affected sentence/segment audio is regenerated. |
| 3 | Enforce the stated 0 dBFS TTS and final-mix level contract in code and evidence | 10 | 9 | 3 | A comment or mixer test is not enough; every stem and receipt must agree on the actual target and voice duck. |
| 4 | Serialize LM, Higgs, AudioGen, NVENC and render work through the existing GPU lock | 10 | 8 | 4 | Avoids GPU contention/OOM and protects the single Higgs instance; never load a model or kill unrelated services automatically. |
| 5 | Stream child output into a color-coded Rich dashboard and retain full per-episode logs | 9 | 9 | 3 | Exposes actual subprocess calls and stage progress instead of hiding all runner output in log files. |
| 6 | Queue integrity: count only eligible queued/resumable records; exclude published and orphaned building records | 9 | 9 | 2 | Prevents accidental duplicate publication or silently recreating deleted EP28 whose registry says building but whose episode directory is gone. |
| 7 | Publication hard gates and read-back receipts for video, thumbnail, captions and both Discord announcements | 10 | 8 | 4 | Stops a partial upload/announcement from being recorded as a complete publication; allows safe targeted recovery. |
| 8 | Shorts generated from the selected, successfully published episode set only | 8 | 9 | 3 | Avoids processing the entire back catalogue or shorts without a live parent-video ID. |
| 9 | Live service readiness checks: Higgs engine identity/health plus exact loaded Gemma 4 Uncensored identity | 9 | 8 | 3 | Prevents work starting against the wrong TTS backend or an unloaded/wrong LLM; never starts LM Studio or loads a model. |
| 10 | Artifact-level automated QA and immutable run manifests | 9 | 8 | 4 | Makes failures reproducible: source IDs, prompts/profile hashes, outputs, durations, peaks, ffprobe and upload receipts all belong to one run. |

### Selected highest-ranked recommendation to implement

Implement recommendation 1 as the entry-point architecture: `DRS Start Menu.bat` launches `python/drs_start_menu.py`; that controller performs the questionnaire and preflight, then invokes `run_queue.py` or `run_episode.py`, uses the already-installed Higgs Start Menu batch when necessary, follows progress/status/log files, and optionally builds/uploads only the new episodes' Shorts. It does not reimplement the canonical Arctic Shift, story parsing, safety, sound design, text-card, Synctoon, render, or upload stages.

The cross-cutting fixes in recommendations 2, 3, 5, 6 and 7 are required prerequisites of this orchestrator and are included in the same implementation because the launcher would otherwise reliably repeat the known accent/cache, mixing, invisible-output, deleted-episode, or incomplete-publication defects.

## Current-state findings from source inspection

1. `python/run_queue.py` already owns the ordered queue and resumable prep/GPU/upload lanes. It delegates real production to `python/run_episode.py`; that runner delegates source ingest and card/Synctoon/render work to `python/master_episode_pipeline.py`. Reimplementing those stages would create a second, divergent production system.
2. `run_queue.py::run_cmd()` previously sent child output only to the episode log. It now tees each child line to both the durable episode log and live console while preserving the child's exit code; the focused controller regression test passes.
3. Earlier connective TTS calls inherited the `warm_friendly/comments/cfg3.0` mapping, which caused the reported accented intro/outro/transition output. The authoritative replacement is the versioned style manifest: Gemma plans each exact spoken sentence first; Higgs receives a TTS-only approved rounded-parenthesis action tag when supported plus its validated style/action instruction, at default delivery and CFG 3.5, with no accent/dialect/identity direction.
4. TTS cache reuse now keys each sentence on exact source text, action/timing, combined instruction, voice-ref identity, engine family and CFG 3.5. Segment receipts bind the style-plan fingerprint to the rendered WAV hash and verified 0 dBFS normalization; a missing/stale manifest fails closed.
5. The earlier ducking implementation missed the requested under-voice targets. The code now declares SFX/ambience/music base gains of -9/-11/-13 dB and a 1 dB sidechain target of -10/-12/-14 dB (ratio 1.052632); focused audio-layer tests verify the filter graph and written contract evidence. A full episode mix has not yet been rendered/listened to end-to-end under this revision.
6. `episode_queue.py` reports 76 queue entries, EP028-EP103. The live registry currently says EP028 is `building`, but `episodes/episode_028` is absent. The launcher must report and exclude this orphan; it must not create the deleted folder. The remaining 75 are the initial eligible set before receipt/directory validation.
7. `thumbnail_codex.py` already uses the required CLIProxyAPI GPT Image 2.5 Sunburst wrapper. Keep that canonical route; verify its generated master, 1280x720 derivative, YouTube JPEG and manifest instead of adding another image backend.
8. `shorts_builder.py` only indexes parent episodes with a real YouTube `video_id`, while `run_shorts_queue.py` can process one card ID at a time and uploads by default. Build/update the shorts catalogue after parent uploads, then pass only selected parent episode cards.
9. The DRS runtime uses the canonical `System Breakers\HiggsTTS-Server.bat` only when a DRS TTS stage needs it. It must launch under DRS-safe mode, refuse occupied ports, record exact listener PIDs, and stop only those owned processes before the next Gemma stage.
10. `drs_llm_config.verify_loaded_model()` checks that the DRS-owned llama.cpp server exposes the exact `gemma4-uncensored-drs` alias on :8083. The DRS runtime starts Gemma for LLM stages and stops it before Higgs; it never loads LM Studio or replaces shared Bonsai.

## User experience and run contract

1. Open a visible console from the Start Menu shortcut.
2. Show current eligible queue count and any orphaned/published exclusions.
3. Ask which source mode: `ADHOC` or `From QUEUE`.
4. Ask for the number of episodes. In QUEUE mode, reject a non-positive/non-integer count and any count above the current eligible queue count before creating episode folders or starting services. Select the next N eligible queue entries in queue order, including resumable entries that still have their episode directory. In ADHOC mode, allow exactly one per launch: scan direct child folders named `ADHOC_(nn)`, skip folders with a local public YouTube upload receipt, then select the lowest-numbered unpublished folder containing at least one non-empty `story_NN_transcript.txt`. Do not allocate a new ADHOC folder or ask for source URLs/files. A folder with a pending resumable-upload marker but no public receipt remains eligible for safe resume.
5. Ask `Generate Shorts for this / these episodes? (Y/N)` before launching production.
6. Run a strict preflight: required model/launcher files, ffmpeg/ffprobe, queue source records, no competing queue run, and ports available for DRS-owned services. Do not start either GPU service during questionnaire/preflight. At each stage boundary, start only the required service, verify health, then stop only the exact DRS-owned PIDs before switching. Never unload LM Studio or kill a shared Bonsai/Higgs process; fail closed if a conflicting external service or insufficient VRAM is present.
7. Run existing `run_queue.py --episodes <explicit selection> --through upload` for QUEUE, preserving queue state/resume. For ADHOC, call `run_episode.py --episode <existing ADHOC_(nn) folder> --through publish`; its existing transcript and artifacts are the source of truth. Resume only that selected episode; do not create or rename folders.
8. Show a Rich terminal dashboard: cyan headings, green completed gates, yellow waiting/running gates, red failures; overall episode progress, per-episode prep/GPU/upload state, the active master stage's real percent, recent child output and recent Higgs shim/backend log lines. Preserve full logs on disk.
9. If YouTube credentials fail, run the canonical Split Node reauth flow once in the visible console, show its fresh authorization URL, wait for successful credential exchange, then resume publishing only. Never rebuild or double-upload an episode that already has a verified upload receipt.
10. When Shorts were requested, update the native Shorts queue after successful parent uploads; select only cards belonging to the just-selected parent episodes; run each card serially through the existing resumable short builder/uploader; verify each separate short upload receipt.
11. Exit nonzero and display exact failed stages if any required artifact/gate/receipt is missing. A run is complete only if the selected episode set has final render, valid Sunburst thumbnail, captions, YouTube upload receipt, Discord announcement receipt(s), and (when selected) every eligible selected short has a verified upload receipt.

## TTS style, expression-action and normalization invariants

### Authoritative sentence-level Higgs contract

Before any Higgs inference, create exact text transcripts for intro/outro/transitions/personal thoughts, complete story/comment transcripts, and run the sentence style-planning stage with the DRS-owned Gemma 4 Uncensored llama.cpp model. Gemma inference must finish and its server must be stopped before Higgs starts. The style manifest must cover every exact spoken sentence in story narration, intro, outro, transitions, personal thoughts and each non-empty comments/Synctoon segment. Empty or missing comments produce no plan row.

For each sentence, preserve exact source text and order and attach one concise, contextual delivery-style instruction. Reject any missing/reordered/stale sentence row. Style instructions may control emotion, pace, emphasis, energy, breathiness, suspense, intimacy, irony or pauses, but may not contain physical-action tags, SFX, accent/dialect/nationality/language, or identity changes. The clone reference WAV alone supplies voice identity/accent. Render sentences sequentially and concatenate them in source order.

Physical vocal actions remain a separate optional annotation. Only the 17 approved actions are valid; Snort is never valid. Preserve whether an action occurs before, during or after the spoken line. Use the authoritative action/instruction pair; for dialogue spoken while coughing, the TTS-only text uses `(coughs)` and its instruction is exactly `Speak the line while coughing.` The rounded-parenthesis action tag is present only in the TTS request. Never put tags into transcripts, story cards, captions, subtitles or visible text.

All style/action-enabled Higgs sentence calls use the default delivery with `cfg_scale=3.5` and `emotion=0`, plus the validated sentence style/action instruction. Do not send an accent/dialect prefix, a different-voice instruction, or the old `warm_friendly/comments/cfg3.0` register. A stale or absent style manifest is a hard failure, not a silent fallback.

Store sentence plans, prompt/model version, source/context hashes, per-sentence action/style fingerprints, cached WAV paths/hashes and CFG/normalization evidence in `tts_style_manifest.json`. Invalidate sentence caches when the style/action fingerprint, source, voice reference or engine/profile changes. For separately prepared intro/outro/transitions/personal-thought audio, reuse only when the original text/voice receipts, current style-plan fingerprints, sentence/paragraph checksums and normalized final-audio hash all verify; compare against the profile recorded when that audio was created, not today's default voice. Exclude those verified segments from the main TTS worklist. The main worklist generates missing story/comment TTS; missing/corrupt dedicated narrative assets fail closed except in their preparation phase or explicit force mode. Persist the exact work/reuse list per episode.

### Peak normalization and final mix

- Normalize every synthesized sentence WAV to verified 0 dBFS peak and every assembled TTS segment to verified 0 dBFS before final render. Persist measurement evidence and fail outside the accepted tolerance.
- Before voice ducking, normalize present SFX, ambience and music stems to 0 dBFS peak.
- Apply layer faders: SFX -9 dB, ambience -11 dB, music -13 dB.
- Under voice, use target levels: SFX -10 dB, ambience -12 dB, music -14 dB. Encode the 1 dB target reduction and threshold/attack/release explicitly; test measured outputs rather than comments alone.
- Preserve source assets, speaker timing, TTS duration intent and published renders. Keep the standalone SFX timeline artifact for independent verification.

## Implementation phases

### Phase 1 — invariant fixes (in progress)

- Replace the legacy neutral-only one-call path with one validated style/action instruction per exact sentence, preserving source text/order and keeping physical actions separate.
- Materialize narrative transcripts before style planning; run Gemma style/action planning before any Higgs generation; fail closed on missing/stale coverage.
- Use default Higgs delivery at CFG 3.5 with emotion disabled and no accent/dialect/identity direction; keep approved rounded-parenthesis action tags in TTS-only text.
- Store per-sentence fingerprints and WAV hashes in `tts_style_manifest.json`; bind segment receipts to the manifest fingerprint, final audio hash and measured 0 dBFS normalization.
- Implement ADHOC folder scanning: skip local public YouTube receipts, select the earliest eligible existing `ADHOC_(nn)` with a non-empty story transcript, one per launch, and resume through `run_episode.py` without allocating/renaming folders.
- Update mix duck targets and evidence, queue child-output tee, interactive Rich controller and Start Menu batch. Add deterministic tests for ADHOC skip/resume, exact style/action payload, stale-cache invalidation and output tee.

### Phase 2 — first controlled batch

- Run non-publishing preflight and `run_queue.py --plan` only; compare displayed count/IDs to queue file, registry and episode folders.
- Run one existing unpublished ADHOC or in-progress episode through scrape/package/TTS/render. Verify Arctic Shift source/comment records, exact style-manifest sentence coverage, 17-action allowlist, per-sentence cache receipts, final 0 dBFS peaks, complete ffprobe stream facts, full decode and representative frames.
- Listen to generated TTS personally; source code and ASR cannot prove accent/prosody quality.
- Confirm thumbnail generation manifest identifies GPT Image 2.5 Sunburst/Max and JPEG is under 2 MB.
- Publish one controlled episode, then read back YouTube video/thumbnail/caption/playlist and both Discord receipts before marking the process complete.
- Generate/upload selected Shorts and verify their own receipts and parent-video association.

### Phase 3 — operational hardening

- Exercise failure/restart at each stage (network fetch, LM timeout, Higgs timeout, render, thumbnail, captions, YouTube 401/invalid_grant, Discord post) and confirm only missing/failed artifacts rerun.
- Validate duplicate Start Menu invocation refusal; dashboard continues to show actual owner PID and status.
- Add a small run manifest tying selected source IDs, story hashes, style/action/cache fingerprints, mix contract, output paths, YouTube IDs, thumbnail hash, caption IDs, Discord message IDs and short IDs together.
- Test at least one 2+ episode QUEUE batch and one ADHOC episode; confirm queue-count rejection, episode isolation, single-ADHOC-per-launch behavior and no back-catalog Shorts processing.

## Acceptance criteria

- [ ] A visible Start Menu shortcut launches one questionnaire and one dashboard.
- [ ] Mode, count and shorts prompt appear before any job/service starts.
- [ ] QUEUE count comes from canonical queue minus published/receipted/orphaned records; count > eligible fails before side effects.
- [ ] ADHOC scans existing `ADHOC_(nn)` folders, skips local verified-public YouTube receipts, requires a non-empty `story_NN_transcript.txt`, resumes exactly one eligible folder per launch, and never allocates or renames an ADHOC folder.
- [ ] The selected ADHOC folder with a pending upload marker resumes the same upload/episode state rather than creating a duplicate video.
- [ ] Deleted EP028 is reported as orphaned/excluded and never recreated by this launcher.
- [ ] Existing queued `building` episodes with directories resume from validated on-disk artifacts.
- [ ] DRS text inference uses only the Gemma 4 Uncensored model through the dedicated llama.cpp server on :8083; no DRS stage falls back to LM Studio, Bonsai, or cloud text inference.
- [ ] The runtime loads Gemma only for LLM stages, verifies the alias and 32K context, then unloads the exact DRS-owned PID before starting Higgs.
- [ ] Higgs is loaded only for TTS stages; the DRS launch refuses occupied shared ports, verifies health, records its exact process PIDs, and unloads them before the next LLM stage.
- [ ] Queue/watchdog/start-menu launchers do not prestart or keep either model loaded; cleanup leaves no DRS-owned model listener after each episode.
- [ ] Child process output is simultaneously logged to disk and surfaced in the dashboard; subprocess failures preserve nonzero exit codes.
- [ ] Before Higgs, the configured Gemma style stage creates a fresh exact-sentence manifest covering all non-empty story, intro, outro, transition, personal-thought and comment/Synctoon transcripts; stale/missing/reordered coverage fails closed.
- [ ] Style/action plans use only the 17 approved actions (no Snort); action timing is preserved and accent/dialect/identity directions are rejected.
- [ ] Every styled Higgs sentence request uses default delivery, CFG 3.5, emotion disabled, validated style/action instruction, and no accent prefix; action tags remain TTS-only.
- [ ] Every sentence WAV cache has a plan/action/profile fingerprint in `tts_style_manifest.json`; any source/style/action/voice/profile change invalidates it.
- [ ] All synthesized sentence WAVs and assembled segment outputs have verified 0 dBFS peak receipts.

- [ ] SFX, ambience, music and their under-voice targets match exactly -9/-11/-13 and -10/-12/-14 dB in code, plan metadata, render evidence and tests.
- [ ] Publication cannot pass with missing/invalid thumbnail, missing captions, missing final MP4/checklist, or absent Discord receipt.
- [ ] YouTube auth failure yields a fresh Split Node authorization link and retries only the publication step; existing receipts prevent duplicate uploads/announcements.
- [ ] Optional Shorts are generated/uploaded only for the selected newly published episode IDs and each has a verified upload receipt.
- [ ] Tests include negative assertions proving stale/incorrect settings are rejected; `run_queue.py --plan` is verified against the controller's own selection logic.

## Known limits / deliberate non-actions

- No API can guarantee subjective perfection of generated prose, thumbnail spelling/composition, TTS accent/prosody, or Synctoon lip-sync. Production manifests plus automated validators catch structural/technical failures; representative human listening/visual review remains the gold standard where required.
- The DRS episode runtime intentionally starts/stops only processes it launched and recorded by exact PID/command signature. It never loads/unloads LM Studio or kills shared Bonsai/Higgs processes, changes credentials, deletes published media, or rewrites the canonical queue to remove EP028. If a shared service occupies a required port or VRAM is unavailable, it fails closed and reports the owner/remediation.
- No production episode is generated, uploaded or announced while implementing the launcher. External publishing happens only when the user deliberately starts the new launcher and completes its questionnaire/auth prompt.
