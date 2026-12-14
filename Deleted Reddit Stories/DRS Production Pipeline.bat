@echo off
setlocal DisableDelayedExpansion
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "DRS_RUNTIME_MANAGED="
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_SYNCTOON_VOICE_NORMALIZATION=1"
set "DRS_AMBIENCE_ENABLED=0"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
set "DRS_VERBOSE_NARRATIVE_JSON=0"
set "DRS_ENABLE_NARRATOR_THOUGHTS=0"
set "DRS_DISABLE_THUMBNAIL_STORY_HOOK=1"
title DRS Production Pipeline
set "DRS_ROOT=%~dp0"
if not defined DRS_PYTHON_EXE set "DRS_PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%DRS_PYTHON_EXE%" goto missing_python
pushd "%DRS_ROOT%" || goto missing_root
if "%~1"=="" goto interactive
rem Legacy explicit queue window: DRS Production Pipeline.bat 32,33 [force] [upload]
set "THROUGH=gpu"
set "DRS_ALLOW_UPLOAD=0"
set "FORCE_PACKAGE="
if /I "%~2"=="force" set "FORCE_PACKAGE=--force-package"
if /I "%~3"=="upload" set "DRS_ALLOW_UPLOAD=1"
if "%DRS_ALLOW_UPLOAD%"=="1" set "THROUGH=upload"
"%DRS_PYTHON_EXE%" -u "python\run_queue.py" --through %THROUGH% --episodes "%~1" %FORCE_PACKAGE%
goto exited

:interactive
"%DRS_PYTHON_EXE%" -u "python\drs_start_menu.py"

:exited
set "RC=%ERRORLEVEL%"
popd
if "%RC%"=="0" exit /b 0
echo.
echo [FAIL] DRS Production Pipeline exited with code %RC%.
echo [LOG] Check logs\start_menu_*.log, logs\epNNN_queue.log and logs\stage_*.log for stage failures.
pause
exit /b %RC%

:missing_python
echo [FAIL] DRS requires its Python 3.11 installation: "%DRS_PYTHON_EXE%"
echo [FAIL] Set DRS_PYTHON_EXE to the Python 3.11 executable with the DRS dependencies.
pause
exit /b 2

:missing_root
echo [FAIL] Cannot open DRS project directory: "%DRS_ROOT%"
pause
exit /b 2
