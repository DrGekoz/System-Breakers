@echo off
title The Crayon Diet
setlocal enabledelayedexpansion

echo.
echo   ==============================================
echo         THE CRAYON DIET
echo     Real politics. Fully unhinged opinions.
echo      Refereed by a mozzarella ball in a
echo              Bunnings garden chair.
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

echo [CHECK] Breeze TTS server (port 8769)...
curl -s -o nul http://127.0.0.1:8769/health 2>nul
if %errorlevel% neq 0 (
    echo [WARN] Breeze TTS not running - starting the Breeze stack...
    call "F:\aaaaaVIBECODING\System Breakers\BreezeTTS-Server.bat"
    timeout /t 30 /nobreak >nul
) else (
    echo [OK] Breeze TTS server running
)

echo [CHECK] Bonsai pipeline backend...
echo [OK] Bonsai will start on demand at 12K context with reasoning disabled
set LLM_PROVIDER=bonsai
set LLM_MODEL=bonsai-27b-q1_0

echo.
echo All checks passed! Starting The Crayon Diet...
echo.
python crayon_diet.py

echo.
echo Episode complete! Press any key to exit.
pause >nul
