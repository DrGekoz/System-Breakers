@echo off
REM DRS episode GPU lane, launched under WMI so it belongs to no session tree.
REM Usage: drs_gpu_lane.bat <episode-number>
REM Output is appended to logs\ep<NNN>_gpu_lane.log so a silent death is diagnosable.
setlocal
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
REM Synctoon effects are looped from the shared transparent HEVC cache via FFmpeg.
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"
set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"
set "EP=%~1"
if "%EP%"=="" (
  echo [DRS] usage: drs_gpu_lane.bat ^<episode-number^>
  exit /b 2
)
set "N=00%EP%"
set "N=%N:~-2%"
set "LOG=logs\ep%N%_gpu_lane.log"
>> "%LOG%" echo.
>> "%LOG%" echo ===== [%DATE% %TIME%] starting episode %EP% segments =====
"%PY%" -u -c "import sys,subprocess; sys.path.insert(0,'python'); import run_queue; sys.exit(subprocess.run([str(c) for c in run_queue.run_episode_cmd(int('%EP%'), ['segments'])], cwd='.').returncode)" >> "%LOG%" 2>&1
>> "%LOG%" echo ===== [%DATE% %TIME%] episode %EP% exited with %ERRORLEVEL% =====
endlocal
