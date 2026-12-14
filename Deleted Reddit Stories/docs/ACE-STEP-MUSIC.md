# ACE-Step 1.5 original music

Deleted Reddit Stories uses ACE-Step 1.5 for all new original music. The legacy Stable Audio generator is retired and must not be started or referenced by the DRS music workflow.

## Server

Start the official Gradio UI from `tools/DRS ACE-Step Music.bat` / the `DRS ACE-Step Original Music` shortcut or `tools/DRS ACE-Step WebUI.bat` / the `DRS ACE-Step WebUI` shortcut. It hosts the UI plus REST API at `http://127.0.0.1:7860` with `acestep-v15-base`. The DRS client probes the healthy unified UI/API at :7860 first, with :8321 retained as a compatibility fallback while the old API is still running. Do not run both model servers together on the RTX 3070. Before launching the unified UI, stop the old API launcher; the launcher waits for :8321 to close and for the complete base checkpoint before initializing. It initializes the 0.6B 5Hz LM with the PyTorch backend for Think and caption/lyrics enhancement, and adds the installed WinGet FFmpeg directory to PATH for MP3 export. The UI+API share one model process.

## Generate one track

With the server running:

```text
python python/ace_step_music.py "slow haunting piano with warm soft padded strings, cinematic horror opening, spacious emotional, no vocals" cache/music/original/01_test.wav --duration 30 --seed 9001 --steps 8
```

The client submits `/release_task`, polls `/query_result`, prints task status transitions, downloads the returned WAV, and rejects missing or suspiciously small output.

## Build the library

```text
python python/generate_original_music.py
```

This creates the eight tagged original tracks under `cache/music/original/` and writes `library.json`. The opening track is always slow piano with padded strings. If ACE-Step is unavailable, generation fails closed.

Then build the long bed:

```text
python python/build_music_bed.py --target-minutes 120
```

`build_music_bed.py` accepts only WAV paths named in a validated ACE-Step `library.json`. It ignores the old top-level MP3 pool, peak-normalizes every source before crossfades, records ACE-Step provenance, and writes `music_bed_2h.mp3`.

## Adaptive selection

`python/adaptive_music_planner.py` selects the opening, outro, and intermediate tracks from story text and emotion tags. It requires `backend: ace-step-1.5`, `original_text_prompts_only: true`, and `legacy_audio_allowed: false`. The render selector refuses a bed without matching ACE-Step provenance.

Existing published episodes are forward-only and are not regenerated because the music backend changed.
