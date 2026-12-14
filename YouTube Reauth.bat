@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"
echo Starting Split Node YouTube reauthorization...
"%PY%" "%~dp0youtube_reauth.py" --channel split-node
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [FAIL] Reauthorization did not complete. Exit code %RC%.
  pause
  exit /b %RC%
)
echo.
echo [OK] YouTube reauthorization completed.
pause
endlocal
