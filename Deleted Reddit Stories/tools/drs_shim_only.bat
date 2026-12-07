@echo off
REM Compat launcher. The old Breeze shim is retired; the DRS-owned Higgs Audio v3 TTS
REM stack (backend :8090 + compatibility shim :8769) is started through drs_runtime so
REM exact PIDs stay recorded and no foreign listener is ever touched.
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
"%DRS_PYTHON_EXE%" -c "import sys; sys.path.insert(0, 'python'); import drs_runtime; drs_runtime.start_breeze(); print('[higgs] Higgs TTS shim + backend ready on :8769/:8090')"
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" echo [FAIL] Higgs TTS start failed with code %RC%
pause
exit /b %RC%
