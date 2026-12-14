@echo off
setlocal
title Gemma 4 Uncensored cpp server - port 8083
set GEMMA_EXE=F:\LFM-Omni-2B\bench\llama-server.exe
set GEMMA_MODEL=F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf
set GEMMA_MMPROJ=F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive\mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf
set GEMMA_PORT=8083
cd /d "%~dp0"

echo ============================================================
echo   Gemma 4 uncensored llama.cpp server  ^(port %GEMMA_PORT%^)
echo   alias: gemma4-uncensored-drs   16K ctx   mmproj on
echo ============================================================

if exist "%GEMMA_EXE%" goto have_exe
echo [FAIL] llama-server.exe not found: %GEMMA_EXE%
pause
exit /b 1
:have_exe

if exist "%GEMMA_MODEL%" goto have_model
echo [FAIL] Gemma GGUF not found: %GEMMA_MODEL%
pause
exit /b 1
:have_model

curl -s --max-time 3 http://127.0.0.1:%GEMMA_PORT%/health >nul 2>&1
if errorlevel 1 goto start
echo [INFO] Something already answers on %GEMMA_PORT% - refusing to start a second server.
echo        Check: curl http://127.0.0.1:%GEMMA_PORT%/health
pause
exit /b 0

:start
echo [INFO] Loading %GEMMA_MODEL%
echo [INFO] First load takes a few minutes from cold disk.
if exist "%GEMMA_MMPROJ%" goto with_mmproj
"%GEMMA_EXE%" -m "%GEMMA_MODEL%" --alias gemma4-uncensored-drs --host 127.0.0.1 --port %GEMMA_PORT% -c 16384 -ngl 999 -fa 1 --jinja --cache-type-k q4_0 --cache-type-v q4_0 -np 1 -t 8 -b 2048 -ub 512 --reasoning-budget 0
goto done

:with_mmproj
"%GEMMA_EXE%" -m "%GEMMA_MODEL%" --mmproj "%GEMMA_MMPROJ%" --alias gemma4-uncensored-drs --host 127.0.0.1 --port %GEMMA_PORT% -c 16384 -ngl 999 -fa 1 --jinja --cache-type-k q4_0 --cache-type-v q4_0 -np 1 -t 8 -b 2048 -ub 512 --reasoning-budget 0

:done
echo.
echo [INFO] server exited. Press any key to close.
pause >nul
