@echo off
REM ============================================================
REM  Deleted Reddit Stories - episode queue runner
REM
REM  There is ONE queue: cache\Episode Queue.txt. This launcher passes
REM  NO episode range, so run_queue.py runs exactly what the queue holds.
REM  Nothing here goes stale when episodes are published or added.
REM
REM  Preview what the queue resolves to:
REM      python python\run_queue.py --plan
REM
REM  Lanes: prep = scrape/package/thumbnail, gpu = segments,
REM  upload = publish. Episodes run in numeric order and every stage is
REM  resumable. run_queue.py holds a single-instance lock, so a duplicate
REM  launch is harmless.
REM ============================================================
setlocal
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
REM Cached 30s transparent Geko effects are looped by FFmpeg; no Remotion pass.
title Deleted Reddit Stories - Queue Runner
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"

set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"

echo === what the queue holds ===
"%PY%" -u python\run_queue.py --plan
if errorlevel 1 goto NOQUEUE
echo.
echo === starting the queue runner ===
"%PY%" -u python\run_queue.py
echo.
echo === queue runner exited ===
pause
endlocal
exit /b 0

:NOQUEUE
echo.
echo Nothing to run - the queue is empty. Add an episode, then run this again.
echo   python python\queue_admin.py status
pause
endlocal
exit /b 1
