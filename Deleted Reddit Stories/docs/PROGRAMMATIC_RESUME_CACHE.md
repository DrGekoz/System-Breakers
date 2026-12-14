# DRS programmatic resume-cache validation

The Start Menu production launcher sets `DRS_PROGRAMMATIC_RESUME_CACHE=1`. Before a resumable model-backed stage enters `switch_for_stage`, `run_episode.py` performs local Python checks. A valid cached stage is skipped without starting Gemma or Higgs TTS.

The run_episode stage order is package -> prepare -> sound -> segments. Narrative transcript materialization and sound planning remain owned by their named stages and run once; scrape does not invoke the sound planner. The post-TTS `--prepare-cards` step inside segments builds `tts_manifest.json`/story-card entries from verified paragraph WAVs; it must not rerun narrative TTS preparation or `prepare_episode_assets.py` again.

Checks include:

- Packaging: deterministic source fingerprint, title list and required metadata.
- Narrative TTS preparation: local transcript, audio, checksum/profile receipt and ffprobe validation.
- Sound planning: story-input hashes, prompt/schema versions, voice-action sidecar hashes, exact sentence-style manifest coverage, and background-plan verification.
- Synctoon segments: verified episode state plus the frame-cache receipt, FFmpeg-effects receipt, correct background-plan assignment and final output. This only validates segment components; the `segments` stage is complete only when the final episode MP4 and its full-decode/publishable checklist, render-manifest verification, and master-state final-verification receipt are also present. If components are valid but assembly is absent, reuse them and resume assembly without starting models.
- Segment WAVs: transcript normalization, profile/style receipt and audio verification with local hashing/ffprobe. Dedicated intro/outro/transition audio uses `narrative_tts_reuse`'s stored generation receipts, not the current voice/profile fingerprint; a valid prepared asset does not trigger Higgs TTS synthesis merely because the current default profile later changed. If all segment WAVs are valid but a visual/effects output is missing, the renderer runs without launching Higgs TTS.
- SFX timeline: reuse only when the final MP4, manifest, sound plan, timeline audio inputs and the hash-bound SFX receipt all match. The SFX timeline runs after final assembly; missing word-alignment records are generated from existing paragraph audio via the renderer's shared CPU/int8 aligner, only for cache misses.
- Music bed: the timeline plan is reused when its manifest/text/AudioMuse fingerprints match. During a rebuild, per-cue trims and each crossfade node have input-bound receipts, so interruption resumes from valid WAVs instead of deleting and rebuilding the whole tree; live cue, crossfade, and AAC encode progress is written to `master_pipeline_progress.json`.
- Final FFmpeg encode: NVENC progress is read from FFmpeg `out_time_us` and written as assembly progress, replacing the previous fixed 95% placeholder.

If a cache check reports a miss or stale receipt, the stage runs and loads a model only if it needs actual model-backed generation/repair. Audit errors fail closed to normal stage execution; they do not cause a model call merely to judge the cache. `--rebuild-cache-stages` is an explicit override for intentionally rerunning otherwise-current model-backed stages. The cache audit itself does not make LLM requests or use server health/inference to decide whether files are valid.

- The narrative-preparation child writes the complete structured `narrative_assets.json` to disk, but emits only a concise summary to stdout by default. `DRS_VERBOSE_NARRATIVE_JSON=1` enables the old full-text dump for debugging.
- The Start Menu output reader continues collecting every child line, while the dashboard redraws at up to 20 Hz; checklist/hash scans remain cached for 0.75s. The dashboard makes no Gemma/Higgs TTS HTTP health requests. Higgs TTS readiness is checked only in the runtime startup/pre-TTS path when uncached TTS actually requires the service.
