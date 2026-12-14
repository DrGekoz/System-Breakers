# Synctoon background plates — per-episode plan

Every Synctoon Geko segment (intro, comment section, transition, outro) is
composited over a looping video plate. The plates live in ONE folder:

```
F:\aaaaaVIBECODING\System Breakers\synctoon\core\images\backgrounds\
```

Before this plan existed `master_episode_pipeline.py` hardcoded
`haunted_room.mp4`, so the intro, every comment section, every transition and the
outro sat on the same plate in every episode. Now the plate is chosen per episode
and recorded in that episode's own plan file.

## Random background assignment (current production rule)

New episodes use random selection rather than content-matched or story-index ordering. An OS-entropy seed is stored in the plan; resumes reuse the saved plan exactly, while a new episode or explicit reshuffle creates a fresh order. The intro is random; outro reuses intro for continuity. Each story/comment/transition segment gets an independently shuffled pool assignment, consuming all verified plates before balanced reuse and avoiding adjacent repeats. Text-card backgrounds use the combined DRS + Synctoon video pool and are assigned per card through `text_card_background_plan.json`.

`DRS_BACKGROUND_SELECTOR=llamacpp` and `random` are retained for compatibility, but the default and forced production selector are `random`. Never use a fixed story-index or copied sequence.Never use the old hardcoded or copied plan sequence for a new episode.


| Segment | Plate |
|---|---|
| `intro` | **random** from the usable pool, seeded per episode |
| `outro` | **the same plate as the intro** |
| `story_NN_comments` (the comment section after story N) | **adaptive content match for story N** |
| `transition_NN` (the transition after story N) | **the same plate as that story's comment section** |

- Comment + transition are one continuous thought about the story that just
  played, so they deliberately share a plate.
- Each story should get a different plate while unused plates remain. The
  selector prefers unused plates and duplicates are reassigned by keyword score.
- Across episodes plates are reused freely.

## The plan file

`episodes/<episode>/background_plan.json` — written once, authoritative from then
on. The render reads the plan, never the model, so a resume or a re-run cannot
silently change an episode's look.

```json
{
  "selector": "lmstudio",
  "intro_seed": "drs-intro-episode_013",
  "pool": ["alien_crash_site", "haunted_alley", "..."],
  "intro": {"plate": "haunted_alley", "path": "...", "reason": "random intro pick (seed ...)"},
  "outro": {"plate": "haunted_alley", "path": "...", "reason": "matches the intro"},
  "stories": [
    {"story": 1, "title": "...", "plate": "alien_crash_site", "path": "...", "reason": "..."}
  ],
  "segments": {
    "intro": "haunted_alley",
    "outro": "haunted_alley",
    "story_01_comments": "alien_crash_site",
    "comments_01": "alien_crash_site",
    "transition_01": "alien_crash_site"
  },
  "verified": {"passed": true, "problems": [], "pool_size": 8, "story_count": 2}
}
```

`segments` carries all three spellings a segment can have
(`story_02_comments` / `comments_02` / `transition_02`) so any caller resolves the
same plate.

## Code

| File | Role |
|---|---|
| `synctoon/core/tools/background_registry.py` | the plate registry: which plates exist, whether each is usable (probed), and what each depicts. Writes/reads `backgrounds_index.json` in the plate folder. |
| `python/background_planner.py` | builds and resolves the per-episode plan (`ensure_plan`, `plate_for`, `verify`). |
| `python/master_episode_pipeline.py` | calls `ensure_plan()` once before any Synctoon segment and `plate_for(ep, name)` per segment; records the plate in state, manifest and checklist. |
| `python/render_synctoon_video_background.py` | validates the plate before generating frames and records `background` / `background_plate` in the segment's `segment_checklist.json`. |

Selector order in `background_planner.py`:

1. **DRS custom Gemma server** (`gemma4-uncensored-drs` on `:8083`) is given
   the plate catalogue plus each story's title, LLM summary and opening excerpt,
   and returns one plate per story as JSON.
2. **Keyword fallback** fills any story the model skipped or answered with an
   invalid name — plate tags/moods/name scored against story keywords. Used for
   the whole plan if LM Studio is unreachable.
3. **Random / rotation fallback** if there are no story keywords at all.

The selector that was actually used is recorded in the plan and in the episode
state (`background_plan_selector`).

## Adding or retiring a plate

1. Drop `<name>.mp4` (and ideally `<name>.png`) into the plate folder.
2. Write its `description`, `tags` and `moods` into `backgrounds_index.json`
   (hand-written text is never overwritten by a refresh) — or add it to
   `KNOWN_PLATES` in `background_registry.py` and refresh:

   ```
   python "F:/aaaaaVIBECODING/System Breakers/synctoon/core/tools/background_registry.py" --write --check
   ```

3. Set `"enabled": false` on any entry to keep a plate on disk but out of the pool.
   A plate that fails its probe (missing, no video stream, under 1920x1080,
   not 16:9, zero duration) is disabled automatically.
4. Plates should be 2560x1440 HEVC, 24 fps, ~3-4 s loops (RIFE-interpolated and
   NMKD-upscaled by `synctoon/upscale_backgrounds.py` +
   `synctoon/interpolate_backgrounds.py`). Any length is fine — the compositor
   loops with `-stream_loop -1` and trims to the segment's exact audio duration.

## Gates

`critical_checklist.json` carries four background gates, all of which must be
true before assembly (`assemble_episode` refuses otherwise):

- `background_plan` — the plan exists and validates against the pool.
- `background_intro_matches_outro`
- `background_comments_match_transition`
- `segment_backgrounds_follow_plan` — every rendered segment's own
  `segment_checklist.json` records the plate the plan asked for.

Evidence for all four (plan path, selector, intro plate, per-story plates, and a
per-segment used-vs-expected table) is written to the `evidence.background_plan`
block of `critical_checklist.json` and to the `background_plan` block of
`render_manifest.json`.

## Already-rendered segments

The plan is the authority, so a segment that is already verified on disk but sits
on a different plate (for example one rendered before the plan existed, on the old
hardcoded `haunted_room`) is **re-rendered** on resume, with a
`[BACKGROUND] <segment>: already rendered over X, plan says Y - re-rendering`
line. This is what stops an in-flight episode from shipping half on the old plate
and half on the new plan.

`DRS_BACKGROUND_MISMATCH=keep` suppresses that re-render: the mismatch is then
recorded as a kept exception in `evidence.background_plan.kept_mismatches` and the
gate reports the segments by name instead of failing. It never hides them.

## Overrides

| Env var | Effect |
|---|---|
| `DRS_BACKGROUND_PLAN=0` | disable the plan; every segment uses the legacy single plate (recorded as `background_mode: legacy-single-plate`) |
| `DRS_BACKGROUND_LEGACY_PLATE=<name>` | which plate the legacy mode uses (default `haunted_room`) |
| `DRS_BACKGROUND_INTRO=<name>` | force the intro (and therefore outro) plate |
| `DRS_BACKGROUND_SEED=<int>` | override the intro roll seed |
| `DRS_BACKGROUND_SELECTOR=lmstudio\|keyword\|random` | force a selector |
| `DRS_BACKGROUND_MISMATCH=keep` | keep already-rendered segments on their old plate and record them as exceptions |
| `SYNCTOON_BACKGROUNDS_DIR` | point the registry at a different plate folder |

## Commands

```bash
# show / build the plan for an episode (builds on first use)
python python/background_planner.py --episode episodes/episode_013

# re-roll (new random intro, new selector pass)
python python/background_planner.py --episode episodes/episode_013 --force

# checklist evidence only
python python/background_planner.py --episode episodes/episode_013 --verify

# plate inventory
python "F:/aaaaaVIBECODING/System Breakers/synctoon/core/tools/background_registry.py" --check
```

## Current pool

| Plate | Shows |
|---|---|
| `alien_crash_site` | crashed saucer, glowing red opening, muddy field, dark treeline, night |
| `haunted_alley` | wet brick back alley, puddles, steam, dumpster, urban night |
| `haunted_boiler_room` | flooded rusted basement boiler room under one red lamp |
| `haunted_campsite` | pine forest camp at night, campfire, tent, moonlit mist |
| `haunted_chapel` | ruined chapel, broken pews, wall cross, blue windows, red altar glow |
| `haunted_hospital_corridor` | derelict hospital corridor, wheelchair, gurney, cold blue light |
| `haunted_motel_room` | dingy motel room, bed, old TV, VACANCY sign through the open door |
| `haunted_room` | dark domestic room, tall figure in the doorway, candle, mirror |
