@echo off
REM ============================================================
REM  Register the Deleted Reddit Stories queue runner as a
REM  Windows scheduled task.
REM
REM  RIGHT-CLICK THIS FILE -> "Run as administrator".
REM  Creating a scheduled task needs elevation; a normal double-click
REM  fails with "Access is denied".
REM
REM  What it does:
REM    * creates the task "DRS Queue Runner", triggered at logon
REM    * the task runs tools\run_queue_service.bat, which resumes the
REM      episode queue from wherever it stopped (every stage is
REM      resumable, nothing already validated is regenerated)
REM    * run_queue.py holds a single-instance lock, so this can never
REM      produce two competing runners
REM
REM  Once registered you can also start it by hand at any time:
REM      schtasks /Run /TN "DRS Queue Runner"
REM ============================================================
setlocal
set "BAT=F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories\tools\run_queue_service.bat"

net session >nul 2>&1
if errorlevel 1 (
  echo [FAIL] This needs an elevated command prompt.
  echo        Close this window, right-click the file, choose "Run as administrator".
  pause
  exit /b 1
)

echo === registering "DRS Queue Runner" (trigger: at logon) ===
schtasks /Create /TN "DRS Queue Runner" /TR "cmd /c \"%BAT%\"" /SC ONLOGON /RL HIGHEST /F
if errorlevel 1 (
  echo [FAIL] schtasks could not create the task.
  pause
  exit /b 1
)

echo.
echo === verifying ===
schtasks /Query /TN "DRS Queue Runner" /FO LIST
echo.
echo [OK] Registered. It will start whenever you log in.
echo      Start it now without logging out:  schtasks /Run /TN "DRS Queue Runner"
pause
endlocal
