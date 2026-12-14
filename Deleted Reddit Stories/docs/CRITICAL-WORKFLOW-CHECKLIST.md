# Deleted Reddit Stories: critical episode checklist

This file is the source-of-truth gate for every new episode. Copy it to `episodes/episode_NNN/critical_checklist.json` at episode creation and do not publish while any item is false.

- **TTS source normalization (hard rule):** apply deterministic voice-only rules before every synthesis, regardless of the legacy `DRS_TTS_PRONUNCIATION_RULES=0` flag: expand Mr./Dr./Ms./Mrs. before a name; preserve apostrophe contractions exactly; expand contextual four-digit years; say “mum” for “mom”; preserve explicit stutters with phonetic initial sound; and expand HH:MMam/p times including a leading zero as “oh”. Never mutate on-screen source wording to match spoken spelling. Store before/after text and rule names in a per-segment receipt, then ASR-check completed speech against normalized expected content to catch dropped, duplicated, or invented phrases.
- **EP30 rebuild:** never publish or re-upload without explicit user instruction. Rebuild from verified source assets, fresh adaptive episode-specific music, regenerated changed TTS, checked Synctoon comments/effects and title cards, then final decode and checklist. Do not reuse the partially uploaded transfer; no upload is authorized by a regeneration request.
- Text-card wording, typography, images, and order come from the authoritative source/render metadata and remain deterministic across runs. The randomized component is only `background_video`, which is composited behind an unchanged card.
- **Final gating:** one checklist per episode, hard-fail on any false/unverified requirement. `manual_visual_check` stays false until a human watches it. Description, thumbnail, captions, Discord receipts and pinned-comment status require read-back evidence; YouTube Data API cannot confirm pinning.
 `episodes/<episode>/tts_engine.json` proves the Higgs Audio v3 TTS shim on
  :8769 answered before any speech was generated (`engine` starts with
  `higgs-audio-v3`; legacy episodes recorded `breeze-tts-2`, `backend_ok` true,
  `cfg_scale` 2.0, emotion mode recorded). A
  PocketTTS process on that port fails this gate: it accepts the same requests but
  ignores the emotion registers. `render_manifest.json` and `master_pipeline_state.json`
  must both carry the same engine record.
- tts_normalization: honorifics expanded; apostrophes/contractions regression checked; mom->mum; intentional stutters preserved with letter sounds; leading-zero minutes preserved as `oh two` while the original am/pm suffix is retained; contextual years expanded.
- Intro order: the first timeline item is the effected Synctoon intro, followed by the master episode title. `music_starts_at_intro` must be true.
- master_title_custom_rendered: the Master episode-title card follows the intro and
  precedes story one, rendered with the Remotion `RedditTitleCard` composition
  (Morgus TTF + Crimson CRT texture, adaptive wrapping, generous padding). Story
  titles use the same composition. No FFmpeg drawtext, no static PNG substitute.
- title_cards_use_swoosh_not_typewriter: title/Master cards reveal with slide-up +
  fade and a swoosh, plus title TTS and boom. Per-letter typewriter clicks are
  retired for titles (they remain only where a card still legitimately needs them).
- intro_four_keyword_blur_alignment: exactly four distinct intro keywords aligned to
  FRESH Whisper word timings. The four words are spoken together in one compact
  cluster with no host thought/aside between them; transitions follow the requested
  quick-list cadence. Cues must remain in source order and be within four recognized
  word positions of each other; otherwise fail closed.
- intro_effects_before_assembly: the Synctoon Geko intro has vignette, grain,
  VCR/CRT, scanlines, tracking, RGB bleed, flicker, VHS degradation, blur, fades;
  audio retained and verified.
- background_plan: `episodes/<episode>/background_plan.json` exists and validates against the usable plate pool in `synctoon/core/images/backgrounds/`. It records a **random** intro plate (seeded per episode), the **same plate for the outro**, and one LLM-chosen plate per story. Evidence: the `evidence.background_plan` block of `critical_checklist.json` and the `background_plan` block of `render_manifest.json`.
- background_intro_matches_outro: the outro plate is byte-for-byte the intro plate.
- Text-card wording and order are deterministic; only the behind-card video background is randomly assigned per card.
- background_comments_match_transition: for every story N, `story_NN_comments` and `transition_NN` resolve to the same plate.
- segment_backgrounds_follow_plan: every rendered segment's own `synctoon/<segment>/segment_checklist.json` records the plate the plan asked for.
- story_titles_custom_rendered: every title is custom rendered during final assembly with its own TTS and boom, and its TTS plays only inside its own interval.
- comments_in_timeline: every eligible comments section has exact TTS, Synctoon Geko animation, full effects, mixed audio, and a manifest timeline position.
- outro: Synctoon Geko outro asks for like/comment/subscribe, has full effects, mixed audio, and a five-second fade to black.
- subscribe_cta_overlay: the outro carries the white subscribe lower third (channel
  avatar + channel name + black Subscribe/Subscribed button; no subscriber count),
  composited as the FINAL pass after the Synctoon effects pass. Cached 5 s / 30 fps
  transparent ProRes unit, offset so the button flips on the exact frame the
  narrator says "subscribe" (faster-whisper word timing from
  `outro_authoritative.wav`) and windowed so it is absent elsewhere. See
  `references/outro-subscribe-cta.md` in the `deleted-reddit-stories` skill.
- music_selection_plan: `music_selection_plan.json` + `music_timeline.m4a` exist and
  validate. REAL music only (`cache/music/REAL music`, AudioMuse analysis) - the
  ACE-Step/legacy bed is NOT acceptable for a new episode. Gates:
  `music_all_timeline_segments_assigned`, `music_crossfades_exactly_5s`,
  `music_source_bounds_verified`, `music_timeline_matches_episode` (bed duration
  within 0.15 s of the timeline). See `references/real-music-selection.md`.
- thumbnail_text_rules: the on-image phrase is 3-6 coherent words rendered INTO the
  image by the model (NO PIL overlay), reviewed before generation via
  `tools/drs_review_thumbnail_phrase.py` (headless lane:
  `DRS_THUMB_PHRASE_AUTOREVIEW=1`). Full rules:
  `references/thumbnail-text-rules.md`.
- codex_thumbnail: the thumbnail is generated by the Codex Image Gen CLI / GPT Image 2
  path (`thumbnail_codex.py`), not a template. A missing or unverified thumbnail is a
  hard completion failure.
- sound_design_plan / sfx_track_mixed: every new episode has `sound_design.json` and the sound stage resolves every cue; `render_chunks/sfx_evidence.json` must show every cue audible, with the planned spoken anchor and hit point verified post-render. See `references/sound-design.md`.
- `audio_layer_contract`: final-render filter peak-normalizes every active voice, one-shot, ambience and music stem to 0 dBFS without rewriting source WAVs, then applies voice 0 dB, one-shot SFX -7 dB, ambience -18 dB (ducked to -20 dB under voice), music -18 dB (ducked to -21 dB). All narration generated with Higgs TTS voice-action expression tags and matching instructions remains on the voice stem and passes through its same 0 dB layer gain. `render_chunks/audio_layer_levels.json` records measured input peaks, normalization gains and applied fixed faders; `critical_checklist.json` must contain passing `audio_layer_contract` and post-render `final_audio_layer_levels` checks.
- `sfx_ambient_loop_classification`: sustained/repeating environmental cues are planned as ambience, not one-shots; exact cached prompt reuse is confirmed where available; approved source files remain unchanged; the completed ambience stem is peak-normalized to 0 dBFS in the final-render filter, then mixed at -18 dB and ducked to -20 dB under voice. Preserve loop crossfade/fades; never regenerate absent/deleted files. `catalog.html` and every index path must agree.
- `sfx_story_action_foley`: every paragraph the deterministic action detector (`python/story_action_sfx.py`) finds a physical action in carries a cue in the plan, anchored to the exact spoken word. Covers narration-only detection, quote/meta-span/negation exclusion, up to 4 cues per paragraph (narration order, 2 s minimum gap), 16 per story, and the CANONICAL SIMPLE prompt set (`CANONICAL_SFX`) - one clean sound per concept, with any free-text prompt folded onto it by `canonicalise()`. Verify against `evidence.sound_design.story_action_foley_problems` (must be empty). A missed action anchor is skipped and recorded in `render_chunks/sfx_schedule.json` as `skipped_action_cues`.
- `sfx_hit_points`: every placed one-shot LANDS on its spoken anchor, measured from the built track by `analyse_hit_points` against the ASR word time; tolerance `HIT_TOLERANCE_MS = 120`, over tolerance fails the render. Assets are cleaned at birth (`clean_one_shot`, originals in `cache/sfx_library/raw/`, report at `clean_report.json`) - a clip still carrying head silence is the usual cause of a late hit. Periodic cues must show `repeated_every_s` in the schedule, and `sfx_schedule.json` is written after the tracks so it carries applied trims, play lengths and levels. `render_episode_chunked.py` writes `sfx_evidence.json` once through the shared evidence writer for both populated and empty cue sets, preserving measured hit analysis in either case. This is a POST-render gate: do not require it before `render_episode_chunked.py` creates `render_chunks/sfx_evidence.json`; update and validate it immediately after the renderer returns.
- `dialogue_fx_per_quote`: each non-empty quotation has its own treatment chosen after the full paragraph is considered; empty/whitespace-only quote markers are ignored while later quote indices retain their original occurrence number. The per-quote exact-text assignments are present and validated. A `dialogue_coverage_fallbacks` record is safe only when the exact source quote, paragraph, occurrence index, matching dialogue row, `no_location_data_default` policy, and unset physical location all agree; the configured neutral `room` preset is not a fabricated story location. Any other fallback or mismatch fails closed.
- `dialogue_fx_isolated`: effects are applied only to exact text between matched quote marks; attributions and every unquoted narration segment remain dry (including short transitions).
- `dialogue_fx_tail_timeline`: every wet quote's full tail is placed at its exact speech-end sample on the continuous story timeline, overlays later dry speech across paragraph/card boundaries without delaying it, and completes after the last quote. Verify every expected tail event, overlap where later speech exists, exact sample counts, final-paragraph tail extension, normalized output, and exact paragraph re-slicing from `dialogue_fx_timeline.json`; this is a hard fail gate.
- `sfx_word_timing`: every one-shot uses an exact spoken anchor and fresh ASR word-start timing in `sfx_schedule.json`; guessed paragraph offsets are prohibited. Pure sound-only beats may anchor at paragraph start.
- Preserve `dialogue_fx_audit.json`, `render_chunks/sfx_word_alignment/`, `sfx_schedule.json`, and `sfx_evidence.json` as episode evidence.
- Queue repair rule: exclude any episode with an existing final MP4. For unfinished episodes, rerun only affected planning/TTS/sound/render dependencies; invalidate stale downstream chunks.
- crayon_lore_compression: final encode is hevc_nvenc preset p7, VBR, CQ 28, yuv420p, AAC 192k, +faststart, then full decode.
- title_voice_reference: every title TTS is generated from the exact same canonical Geko/narration clone as the episode narration.
- comments_source_status: comments use effected Synctoon Geko animation at exact manifest timestamps when present, otherwise explicitly record not_present_in_source.
- outro_fade_to_black: the final five seconds fade fully to black - measured on the
  artefact (mean luma), never a declared manifest value.
- full_decode: final MP4 probe and full decode pass; no text-only fallback; all critical assets present.
- `manual_visual_check`: remains pending until the final MP4 and thumbnail are manually checked.

Hard critique questions:
1. Is any title merely a static text overlay? If yes, FAIL.
2. Is any comment section represented by a card when animation is required? If yes, FAIL.
3. Does music start at intro time zero and is the first timeline item the intro? If no, FAIL.
4. Were intro/comment/outro effects applied before final assembly and audio preserved? If no, FAIL.
5. Is the outro visible and audible, with a measured 5-second fade to black? If no, FAIL.
6. Does the intro sit on a randomly rolled plate, and the outro on that SAME plate? If no, FAIL.
7. Do the comment section and the transition after story N share story N's chosen plate? If no, FAIL.
8. Is every Synctoon segment on a different plate than the others where the pool allows it? If no, FAIL.
9. Does the outro carry the subscribe lower third, with the button flipping on the
   spoken word? If no, FAIL.
10. Does `music_timeline.m4a` come from the REAL music library (not ACE-Step) and
    match the episode duration to within 0.15 s? If no, FAIL.

## TTS engine boundary

- Higgs Audio v3 TTS 4B is the current engine (backend :8090 behind the compatible
  shim on :8769). Episodes rendered before the swap keep the audio they were rendered
  with; never regenerate an existing episode's TTS merely because the engine changed.
- Every spoken string goes through `python/tts_sentence_utils.py` first. Higgs TTS
  reads contractions, numbers and clock times natively.
- Narration is generated per PARAGRAPH (not per sentence): Higgs TTS only tags a request
  at 90+ characters in the shim config, so sentence-level calls would silently lose
  the vocal events.

## Local-LLM output gates

Every stage that validates LLM output runs against the DRS-managed Gemma 4 Uncensored
custom llama.cpp server (`gemma4-uncensored-drs` on :8083), never LM Studio. DRS prose may swear only sparingly
for emphasis or authentic emotional impact; never add profanity merely for style.
A re-roll must state the exact unmet requirement and raise temperature only when
that retry is safe. Bonsai is not an automatic fallback. See
`references/local-llm-validation-gates.md`.

The exact manifest must list in order: the effected Synctoon intro, Master title,
title/story pairs, optional effected Synctoon comments, effected Synctoon
transitions, effected Synctoon outro, five-second fade, continuous REAL music
timeline, all TTS/swoosh/boom paths, measured durations, and inclusion status. No
separate black transition is permitted.
