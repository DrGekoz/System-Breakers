@echo off
setlocal
cd /d "%~dp0"
set "PY=C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"
set "DRS_SHORTS_RELATED_VIDEO=1"
set "DRS_HERMES_CLI=%APPDATA%\uv\tools\hermes-agent\Scripts\hermes.bat"
set "DRS_HERMES_PYTHON=%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\python.exe"
"%PY%" python\drs_gooey_gui.py %*
set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
