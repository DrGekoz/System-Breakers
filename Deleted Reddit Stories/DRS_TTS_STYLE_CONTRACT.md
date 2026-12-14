# DRS sentence-level TTS style/instruction contract

Status: Per-sentence planner, exact-source validator, 17-action separation, Test-B instruction handling, manifest generation, and per-sentence Higgs rendering/paragraph merge are wired into the episode runner. Dialogue sidecar actions and segment discovery were refined in the latest change. Full production-episode QA is outstanding; the operator explicitly requested no tests for the latest dialogue/segment edits, and none were run.

## Style planner

Use the already-configured Gemma 4 Uncensored model for DRS LLM work. Never start or switch models. Serialize inference: all LLM planning first, then TTS, then render. Provide the full paragraph and nearby story context, episode type, and segment role. Return one short delivery style per exact source sentence, preserving order and exact wording. This applies to every spoken part: intro, outro, story narration, comments, Synctoon narration, transitions, personal thoughts, and other spoken segments.

Style may describe any non-action vocal delivery quality that serves the text: emotional color, intensity, pace, pitch contour, emphasis, restraint, warmth, fear, uncertainty, irony, or dread. Be context-specific and adaptive, not generic. Do not rewrite, add, or remove spoken words. Style must not contain physical actions, SFX, identity, accent, dialect, nationality, or language instructions. The reference WAV provides cloned identity and accent; do not append an accent-preservation prefix.

## Separate physical voice-actions

Keep the 17 explicitly approved actions only:
(chuckles), (giggles), (crying), (whimpers), (groans), (sighs), (gasps), (whispers), (shouts), (singing), (stutters), (clears throat), (coughs), (yawns), (burps), (grunts), (scoffs).

Use an action only when the source explicitly states that physical vocal action. Do not infer one from mood. Style-only output has no action tag. Store an explicit action separately with its tag, timing (before/during/after), and a source-faithful action direction. If dialogue is spoken while coughing, use a parenthesized `(coughs)` cue and an instruction equivalent to “Speak the line while coughing,” not “Cough, then speak the line.” Preserve the original sentence exactly; action metadata must not leak into visible transcript/captions. For an explicit physical action, keep `action` separate from `style` in the manifest. Use the action-specific Higgs instruction supplied by the planner for that tagged sentence; it must preserve source timing (e.g. “Speak the line while coughing,” not “Cough, then speak the line”). Combine the physical action and the sentence’s emotional delivery in that single contextual instruction when needed. In all cases use Test B: parenthesized cues and short direction only, no accent-preservation prefix.

## Per-sentence generation and paragraph merge

1. Finish text normalization and sound-design/meta-direction extraction before planning TTS.
2. Sentence-split with the DRS sentence utility. Ask Gemma for one exact-text style row per sentence, with paragraph and segment context. Style must be a very simple emotional cue of only a few plain words. Do not use technical prosody terms such as pitch, contour, or cadence, emphasis directives, or sentence-ending instructions.
3. Validate count, order, and exact text. Fail closed if any sentence is missing or changed, style is invalid, or physical action is unsupported/non-explicit.
4. Call Higgs sequentially, one sentence per request, passing unchanged sentence text, cloned `voice_wav`, matching `ref_text`, `emotion=0`, and the selected short instruction in the separate `instruction` field. Keep existing DRS TTS settings. Higgs is single-concurrency; never parallelize TTS calls across sentences or episodes.
5. Verify each sentence WAV, concatenate in source order with the existing intended natural gaps into its paragraph WAV, then assemble paragraph audio into the segment/episode. Do not time-stretch or remove silence except where the established pipeline explicitly requires it.
6. For quoted dialogue with DialogueFX, join dry sentence clips into the complete quote first; apply DialogueFX once to that quote, preserving timeline and existing normalization requirements.

## Manifest and resumability

Write `tts_style_manifest.json` per episode. Record model/prompt/schema versions; episode/type; segment and paragraph indexes; exact source sentence and order; paragraph/context hashes; style and optional action metadata; voice-reference identity; TTS settings; each sentence WAV path/hash/duration; merged paragraph path/hash/duration; and status. Cache keys must include all text/context, style/action, voice-reference, and TTS-setting inputs. On resume regenerate only a stale or invalid sentence clip and rebuild its paragraph merge; do not discard valid artifacts. Never alter published media.

## Current files and status

- `python/tts_style_instructions.py`: prompt, sentence splitting, validation, separate action allowlist, manifest helpers.
- `python/tts_client.py` and `python/master_episode_pipeline.py`: per-sentence requests and paragraph merging are wired into the normal segment renderer; segment audio receipts invalidate stale output when style records change. Receipt-verified intro/outro/transition/personal-thought audio is reused from the dedicated narrative-assets phase, independent of the current default voice reference; it is not synthesized again by the main TTS batch.
- `python/tts_style_stage.py` and `python/run_episode.py`: style planning covers the authoritative segment set (intro/outro, transitions, story bodies, and non-empty comment segments). TTS work selection is separate: the main batch keeps story/comment items eligible and excludes verified prepared narrative assets. Invalid prepared narrative assets fail closed unless the dedicated preparation stage repairs them or `--force-lipsync` is explicit. Per-episode `tts_batch_plan.json` records the reuse and work lists.
- Dialogue handling: validated sidecar cues are reconciled against exact source sentences; Gemma receives the full paragraph and tagged variant to choose action timing/instruction. Action-tagged sentence parts keep their parent sentence’s style row, including split quote/attribution audio parts.
- Targeted tests cover sidecar alignment, TTS delivery, GPU-stage locking, and prepared narrative reuse/corruption/force paths. EP028’s six prepared narrative segments were checksum-verified and reused by the actual asset-preparation wrapper; the main production render/upload was not run.

## Hard gate before production

Style-plan every spoken segment (intro/outro/comments/transitions/thoughts), then verify the TTS worklist is correct: reuse receipt-verified prepared intro/outro/transitions/thoughts without synthesis, keep incomplete story/comment audio eligible, and fail closed on invalid prepared assets. Verify transcript/profile/audio hashes, sentence/paragraph cache fingerprints, normalized WAVs, render timing, dialogue FX/action timing, and per-episode `tts_batch_plan.json`; run the relevant tests and a short end-to-end episode sample, then listen to resulting WAVs. Do not claim production readiness before these checks pass.