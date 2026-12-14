@echo off
setlocal
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"
set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
set "DRS_DISABLE_THUMBNAIL_STORY_HOOK=1"
set "DRS_MUSIC_ALLOW_VALID_RESUME=0"
set "DRS_TTS_FORCE_REGEN=1"
set "DRS_TTS_ALLOW_VALID_RESUME=0"
set "DRS_ALLOW_UPLOAD=1"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "RUNSTAMP=%%i"
set "LOG=logs\visible_pipeline_%RUNSTAMP%.log"
title Deleted Reddit Stories - Production Pipeline
echo [START] visible DRS production pipeline
echo [LOG] %LOG%
type nul > "%LOG%"
start "DRS live pipeline log" powershell.exe -NoProfile -NoExit -Command "Get-Content -LiteralPath '%CD%/%LOG%' -Wait -Tail 30"
"%PY%" -u python/run_queue.py --episodes 30 --through upload > "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
echo [EXIT] %RC%
echo [SNAPSHOT] Capturing error tail before closing this console.
if not "%RC%"=="0" (
  powershell -NoProfile -Command "$p='%LOG%'; $o=Get-Content -LiteralPath $p -Tail 100; $o | Set-Content -LiteralPath ($p+'.error-snapshot.txt'); $o"
)
if "%RC%"=="0" (
  echo [DONE] EP30 queue stages completed.
  pause
) else (
  echo [FAIL] Full output: %LOG%
  echo [FAIL] Error snapshot: %LOG%.error-snapshot.txt
  ping -n 9 127.0.0.1 >nul
  exit /b %RC%
)
endlocal
