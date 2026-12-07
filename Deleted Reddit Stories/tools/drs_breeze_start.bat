@echo off
REM Compat launcher. The old Breeze stack is retired: Higgs Audio v3 TTS 4B now serves
REM :8090 (audiocpp_server.exe) behind the compatible shim on :8769.
REM The DRS runtime owns that stack, so start it through drs_runtime instead of raw
REM processes - it records exact PIDs and refuses to touch a foreign listener.
setlocal
set "PYTHONHOME="
set "PYTHONPATH="
if not defined DRS_PYTHON_EXE set "DRS_PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%DRS_PYTHON_EXE%" (
  echo [FAIL] Python 3.11 not found at "%DRS_PYTHON_EXE%"
  pause
  exit /b 2
)
pushd "%~dp0.."
"%DRS_PYTHON_EXE%" -c "import sys; sys.path.insert(0, 'python'); import drs_runtime; drs_runtime.start_breeze(); print('[higgs] Higgs TTS stack ready on :8090/:8769')"
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" echo [FAIL] Higgs TTS start failed with code %RC%
pause
exit /b %RC%
