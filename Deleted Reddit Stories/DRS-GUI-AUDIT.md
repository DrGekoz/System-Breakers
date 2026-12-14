# DRS desktop control surface: audited contracts

## Entry points

- Existing: `DRS Production Pipeline.bat` in this directory.
- New GUI: `DRS Production Pipeline GUI.bat` -> `python/drs_gooey_gui.py`.
- Both execute the same canonical runner: `python/run_queue.py`; the GUI does not duplicate production logic.
- Gooey's generated form is too limited for the required multi-tab live dashboard. The app uses Gooey's `GooeyParser` CLI model and wxPython (Gooey's toolkit) for the custom dashboard widgets.

## Existing batch argument mapping

- `%~1`: explicit comma-separated episode list. The batch previously assigned this to `EPISODES` but failed to forward it. Fixed: nonempty values now become `--episodes ...`.
- `%~2=force` (case-insensitive): `--force-package`; otherwise false.
- `%~3=upload` (case-insensitive): `DRS_ALLOW_UPLOAD=1`; otherwise `0`.
- Always `--through upload`; Shorts remain enabled by default.
- Environment defaults: `DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache`, `DRS_PROGRAMMATIC_RESUME_CACHE=1`, `DRS_VERBOSE_NARRATIVE_JSON=0`, `DRS_DISABLE_THUMBNAIL_STORY_HOOK=1`, `DRS_MUSIC_ALLOW_VALID_RESUME=0`; GUI also sets `PYTHONUNBUFFERED=1`, equivalent to the batch's `-u`.
- The batch reports per-episode logs under `logs/epNNN_queue.log` and shared queue status in `logs/queue_status.json`.

## Runner parameters and production gates

`python/run_queue.py` accepts `--from`, `--to`, `--episodes`, `--through {prep,gpu,upload}`, `--prep-ahead` (default 2), `--upload-from` (default 0), `--skip-shorts`, `--force-package`, `--status`, and `--plan`. The GUI exposes the production settings, and its preview button invokes `--plan` only. Upload permission stays off unless explicitly checked; no upload occurs in the startup/API test.

The runner resolves actual episode availability from `cache/Episode Queue.txt`; missing requested episodes fail before processing. Queue lanes (prep/GPU/upload), locking, resume, stage ordering, and publish gates remain in `run_queue.py`. The GUI detects another running DRS runner and refuses to start a duplicate.

## Auth and GitHub data

- Existing auth helper: `../youtube_reauth.py`, channel configuration `split-node` (the DRS/Split Node YouTube credentials). It creates the Google authorization URL and exchanges the pasted localhost callback; the GUI's separate Test calls YouTube Data API `channels.list(mine=true)` after refreshing credentials in memory. No test upload.
- Credential location/client-secret selection is delegated to the existing helper; GUI does not embed or print secrets. Failed refresh/API checks display `Needs Re-Auth`.
- Canonical JSON source: private GitHub repo `DrGekoz/drs-story-queue`, branch `main`, files `queue.json` and `completed_episodes.json`. The GUI uses the authenticated `gh api repos/DrGekoz/drs-story-queue/contents/{file}` command (never reads or logs the GH token), then falls back to anonymous `raw.githubusercontent.com` for public access. It does not silently mislabel local data as live GitHub data.
- At implementation verification, authenticated GitHub reads returned 101 queue entries and 29 completed entries. The counts reflect that fetch only.

## Live telemetry and checklist

- Process stdout/stderr: streamed from the runner subprocess into the scrollable, color-coded Process Output control.
- Gemma stream: `logs/runtime_telemetry.json` (`llm_stream_text` / `llm_stream_active`) plus `logs/llm_stdout.log`; the in-progress transcript is replaced in place, not duplicated every poll.
- Status: `logs/runtime_telemetry.json`; runner lanes: `logs/queue_status.json`; active child process: process scan (`psutil`). Gemma/Higgs running indicators use `python/drs_dashboard_telemetry.py:scan_runtime()` and its DRS-owned process records; the UI makes no HTTP inference/health calls to either service.
- Fifteen stage bars reuse `python/drs_start_menu.py:_episode_progress_metrics`, based on stage artifacts/receipts, not elapsed-time estimates. Active-stage percent is shown only when the runner publishes numeric `percent` in the episode's `master_pipeline_progress.json`.
- Full checklist rows are read from the active episode's `critical_checklist.json`; an absent file is presented as not yet created, not as passed.
- GitHub lists occupy separate independently scrollable columns with a manual refresh button.

- Gemma stdout is read in bounded 64 KB chunks from the file tail; startup never loads the historical transcript wholesale, and each output control is capped at 500 KB.
- UI refreshes do not enumerate all Windows processes. Server chips validate only DRS-owned PID records via direct PID checks; active-run detection uses `logs/queue.lock`. Stage metric calculations run on a worker thread, and the checklist re-renders only when its file changes.
- A debug smoke reproduced the freeze: one UI refresh took 114.31 seconds while scanning the system process table. The Gemma transcript was also 80,472,388 bytes and had been read from offset zero on startup. Both main-thread blocking paths are now removed.

## Verification boundary

Contract tests, wx construction smoke, runner `--plan` dry run, and authenticated GitHub JSON reads are safe and do not launch a production episode or upload. The `.bat` was changed only to forward its already-declared episode-list argument. YouTube refresh was tested against the saved account during implementation; Google returned `invalid_grant` (expired/revoked). This is shown by the GUI as `Needs Re-Auth`; finish the in-GUI auth flow to restore it.
