@echo off
REM Service-style launcher for the Deleted Reddit Stories queue runner.
REM No pause: this is started by a scheduled task or the watchdog, so it must
REM exit cleanly and never sit waiting for a keypress.
REM
REM It passes NO episode range: cache\Episode Queue.txt is the only episode
REM queue, so the runner picks up whatever is in it. run_queue.py holds a
REM single-instance lock, so a duplicate launch is harmless.
setlocal
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"
set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u python\run_queue.py >> logs\queue_service.log 2>&1
endlocal
