@echo off
setlocal
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_SYNCTOON_VOICE_NORMALIZATION=1"
REM Keep ambience loops disabled; reviewed-loop use requires explicit per-run override.
set "DRS_AMBIENCE_ENABLED=0"
REM The canonical chunked renderer loudness-normalizes every Synctoon voice segment
REM (intro, outro, comments, transitions) to -16 LUFS / -1 dBTP before episode assembly.
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
REM Interactive: prompt for queue/ADHOC mode, episode count, and Shorts choice.
REM Do not set DRS_AUTO_QUEUE, DRS_AUTO_COUNT, or DRS_AUTO_SHORTS here.
set "DRS_AUTO_QUEUE="
set "DRS_AUTO_COUNT="
set "DRS_AUTO_SHORTS="
REM Comment-aside LLM calls are opt-in; they can otherwise spend many minutes
REM retrying verbose outputs that are rejected by the 10-18-word gate.
set "DRS_ENABLE_NARRATOR_THOUGHTS=0"
REM The old story-quote thumbnail hook is retired. Use the title-derived phrase.
set "DRS_DISABLE_THUMBNAIL_STORY_HOOK=1"
REM Gemma SSE is buffered into the dedicated dashboard stdout column.
title DRS Production Pipeline
mode con: cols=180 lines=55 >nul 2>&1
set "DRS_ROOT=F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"
set "DRS_PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%DRS_PY%" set "DRS_PY=python"
cd /d "%DRS_ROOT%"
"%DRS_PY%" -u python\drs_start_menu.py
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo [FAIL] DRS Production Pipeline exited with code %RC%.
exit /b %RC%
