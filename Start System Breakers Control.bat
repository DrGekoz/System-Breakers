@echo off
setlocal EnableExtensions
cd /d "F:\aaaaaVIBECODING\System Breakers"
set "LOG=%~dp0system_breakers_control_debug.log"

echo.>>"%LOG%"
echo ============================================================>>"%LOG%"
echo [%date% %time%] LAUNCHER START>>"%LOG%"
echo [%date% %time%] Working directory: %CD%>>"%LOG%"
echo [%date% %time%] Checking port 8773>>"%LOG%"

for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8773" ^| findstr "LISTENING"') do (
    echo [%date% %time%] Stopping existing control PID %%P>>"%LOG%"
    taskkill /PID %%P /T /F >>"%LOG%" 2>&1
)
timeout /t 1 /nobreak >nul

for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8773" ^| findstr "LISTENING"') do echo [%date% %time%] WARNING port still owned by PID %%P>>"%LOG%"
echo [%date% %time%] Starting control server>>"%LOG%"
start "" "http://127.0.0.1:8773/system_breakers.html"

rem The server stays attached to this console; closing it triggers owned-service cleanup.
"C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe" -u "run_control_with_log.py"
set "RC=%ERRORLEVEL%"
echo [%date% %time%] Python exited with code %RC%>>"%LOG%"
echo [%date% %time%] LAUNCHER END>>"%LOG%"
echo.
endlocal & exit /b %RC%
