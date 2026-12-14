# Deleted Reddit Stories: REAL music selection

## Inventory verified

AudioMuse-AI (`033ea4ae1d75460912d44d3bc5ab0886ff72784f`) analyzed every supported file in `cache/music/REAL music` using its CPU-only CLAP/MusicNN models. The scan found 33 tracks, sorted by Windows file creation time, arranged as 16 consecutive pairs plus one final unpaired track. Exact names, timestamps, source SHA-256, pair numbers/slots, codec, duration, sample peak, global features, per-10-second CLAP scores, and energy/rise/drop candidates are retained in:

- `cache/music/real_music_analysis.json`
- `cache/music/real_music_analysis.csv`
- `cache/music/real_music_analysis.md`

Measured source runtime is 94.60 minutes. The shortest track is 90.00 seconds; the longest is 269.173 seconds. A two-hour episode must reuse selected source material, but the planner spreads reuse over tracks and prefers a different source region rather than looping one whole file. CLAP similarities are relative rankings, not probabilities.

## Ten pathways considered

Scores weigh contextual fit (30%), handling of long intros and rises/drops (20%), deterministic reproducibility (20%), timeline/crossfade integration (20%), and traceable evidence (10%).

| Rank | Pathway | Score | Main tradeoff |
|---:|---|---:|---|
| 1 | Offline AudioMuse CLAP/MusicNN + structure windows + deterministic timeline planner | 9.6/10 | Strong context and reproducibility; requires one-time offline model analysis |
| 2 | AudioMuse window tags + hand-curated pair/category map | 9.1/10 | More human control, but growing maintenance burden |
| 3 | LLM-authored emotional cue sheet + AudioMuse matching | 8.7/10 | Rich story interpretation, but extra model variability and runtime |
| 4 | Human-authored per-episode cue sheets + deterministic crossfades | 8.1/10 | Very precise; slow and not scalable for daily episodes |
| 5 | Whole-track AudioMuse CLAP similarity ranking only | 7.8/10 | Semantic fit, but misses within-track structure and long intros |
| 6 | Filename and creation-pair rules only | 7.4/10 | Fast and explainable; misses audio changes and ambiguous filenames |
| 7 | RMS/spectral-energy rise/drop detection only | 6.8/10 | Finds dynamics, not story emotion or section fit |
| 8 | Fixed cue per segment type with a 5-second crossfade | 6.3/10 | Correct structure, weak narrative adaptation |
| 9 | One continuous episode bed | 4.8/10 | Smooth, but cannot give sections/stories their own music |
| 10 | Random weighted track shuffle | 3.2/10 | Simple, but repeated and emotionally mismatched selections |

Selected and implemented pathway: #1, supplemented by filename/pair semantics and a lightweight deterministic story-emotion classifier. AudioMuse runs CPU-only; it does not start its web service or use GPU inference.

## Runtime policy

- Each new unpublished episode stores `music_selection_plan.json` and `music_timeline.m4a` next to its other episode metadata.
- Intro, Master/story titles, story narration, comments, transitions, and outro receive their own context-matched cues.
- Narration cues follow paragraph-level emotion changes and split when a track/source region cannot cover the next interval.
- Adjacent comments/personal thoughts plus Synctoon transition share one cue; compatible adjacent Synctoon sections carry music through when possible.
- Every change between cue regions uses exactly a 5-second FFmpeg audio crossfade. Source offsets are selected from measured AudioMuse windows and structure candidates, not assumed to be zero.
- Bounds derive from this inventory: the minimum two-fade cue is 10 seconds; the conservative maximum hold for all tracks is 85 seconds before subtracting a nonzero source offset. Each non-final excerpt must also fit its outgoing 5-second crossfade tail. The planner checks every source bound.
- The bed is rendered to the exact episode timeline, so it is not stream-looped. The final renderer retains its established -18 dB resting bed and approximately -21 dB under-voice side-chain ducking.
- New episodes fail closed on missing/stale analysis, missing cue coverage, invalid crossfades/source bounds, or an inexact/undecodable bed. Existing uploaded episodes and legacy manifests retain their original music.

## Pipeline wiring and verification

`run_episode.py` verifies/rebuilds the AudioMuse analysis before GPU work. `master_episode_pipeline.py` creates the episode music plan and bed from the final render timeline before writing the critical checklist. `render_episode_chunked.py` validates and uses that exact per-episode bed without looping; legacy bed selection remains only for legacy manifests. The critical checklist includes analysis freshness, complete timeline assignment, 5-second crossfades, source bounds, exact bed duration, and final music/duck verification.

Verified locally: AudioMuse analysis completed for all 33 tracks; a synthetic episode fixture with intro, two story titles, story narration, comments + transition, and outro built a 200-second AAC bed that decoded and measured within 0.15 seconds of target; planner reuse, source bounds, cue coverage and the renderer's dynamic-bed selector passed. Three focused music tests and ten existing DRS workflow checks passed.

Not yet verified: a complete new DRS episode has not been rendered with this music system. Existing published episodes were not changed.
