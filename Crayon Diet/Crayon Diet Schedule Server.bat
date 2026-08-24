@echo off
title Crayon Diet Schedule Server
setlocal enabledelayedexpansion

echo.
echo   ==============================================
echo     CRAYON DIET SCHEDULE SERVER
echo     Local YouTube scheduling daemon
echo     Auto-publish + Discord announcements
echo   ==============================================
echo.

cd /d "F:\aaaaaVIBECODING\System Breakers\Crayon Diet"

echo [CHECK] Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [FAIL] Python not found! Please install Python 3.11+
    pause
    exit /b 1
) else (
    echo [OK] Python found
)

echo [CHECK] YouTube credentials...
if exist "%USERPROFILE%\.youtube-upload-credentials.json" (
    echo [OK] YouTube credentials found
) else (
    echo [FAIL] YouTube credentials not found at %%USERPROFILE%%\.youtube-upload-credentials.json
    echo        Run Crayon Diet once to authenticate first.
    pause
    exit /b 1
)

echo [CHECK] Port 8771...
netstat -an | find ":8771 " >nul 2>&1
if %errorlevel% equ 0 (
    echo [WARN] Port 8771 already in use - schedule server may already be running
    echo        Close other instances first or restart.
    pause
    exit /b 1
) else (
    echo [OK] Port 8771 available
)

echo.
echo [STARTING] Crayon Diet Schedule Server...
echo.
echo   Server will run in this window.
echo   Press Ctrl+C to stop.
echo.

python crayon_schedule_server.py

echo.
echo [STOPPED] Server exited.
pause
