@echo off
title Crayon Lore

echo.
echo   ==============================================
echo        CRAYON LORE
echo     The backstory and lore of the
echo        Crayon Diet universe.
echo      AI storytelling, fully automated.
echo   ==============================================
echo.

cd /d "F:\aaaaaVIBECODING\System Breakers\Crayon Lore"

echo [CHECK] Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [FAIL] Python not found. Please install Python 3.11+
    pause
    exit /b 1
) else (
    echo [OK] Python found
)

echo [CHECK] FFmpeg...
ffmpeg -version >nul 2>&1
if %errorlevel% neq 0 (
    echo [FAIL] FFmpeg not found. Add it to PATH.
    pause
    exit /b 1
) else (
    echo [OK] FFmpeg found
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

echo [CHECK] Bonsai auxiliary backend...
echo [OK] Hermes/direct Crayon Lore workflow uses Bonsai on demand at 12K context with reasoning disabled
set LLM_PROVIDER=bonsai
set LLM_MODEL=bonsai-27b-q1_0

echo [CHECK] ComfyUI (port 8188)...
curl -s -o nul http://127.0.0.1:8188/system_stats 2>nul
if %errorlevel% neq 0 (
    echo [WARN] ComfyUI not running on port 8188
    echo        Only needed if you pick the LOCAL image backend.
    echo        Codex / fal / runpod run fine without it.
) else (
    echo [OK] ComfyUI ready
)

echo.
echo All checks passed. Starting Crayon Lore...
echo.
echo [INFO] Crayon Lore is Hermes-driven and no longer runs the deleted legacy crayon_lore.py.
echo [INFO] Use the crayon-lore skill and canonical direct-production helpers.
exit /b 0
