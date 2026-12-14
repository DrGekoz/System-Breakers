@echo off
REM ============================================================
REM  Breeze TTS server stack  (the one to launch)
REM    :8768  breeze-server.exe  (inference, CUDA, model resident)
REM    :8775  breeze-server websocket
REM    :8769  breeze_tts_server.py shim (PocketTTS-compatible API)
REM
REM  ONE instance on purpose. The Q8_0 model alone is ~4.1 GB resident and
REM  this 8 GB card also carries the desktop, so a second instance has
REM  nowhere to live. Speed comes from the cached-graph build instead.
REM
REM  WHY THIS FILE EXISTS (the bug it fixes):
REM  breeze-server.exe lives in build-cuda\ but its ggml-*.dll files live in
REM  build-cuda\bin\, and they are NOT next to the exe. Launched without that
REM  bin dir on PATH the process dies instantly with
REM    "ggml-base.dll: cannot open shared object file"
REM  and because its output went nowhere the old launcher could not tell you.
REM  It now runs through _breeze_backend_run.bat, which sets both the PATH and
REM  the working directory and writes everything to breeze_backend.log.
REM
REM  Logs:
REM    breeze_backend.log  - inference backend
REM    breeze_shim.log     - shim requests / errors
REM ============================================================
setlocal enabledelayedexpansion
title Breeze TTS Server Stack

set "BREPO=F:\aaaaaVIBECODING\Breeze-TTS-2.cpp"
set "BBIN=%BREPO%\build-cuda"
set "MODEL=F:\Models\Breeze-TTS-2-Q8_0\breeze-tts-2-q8_0.gguf"
set "SHIM=F:\aaaaaVIBECODING\System Breakers\breeze_tts_server.py"
set "SSDIR=F:\aaaaaVIBECODING\System Breakers"
set "BLOG=%SSDIR%\breeze_backend.log"
set "PATH=%BBIN%\bin;%PATH%"

REM ---- env the shim reads (unchanged from the original launcher) ----
REM cfg follows the emotion register: story narration 3.0, chat bots 1.0, everything else 2.0.
set BREEZE_CFG_SCALE=2.0
set BREEZE_CFG_STORY=3.0
set BREEZE_CFG_CHAT=1.0
REM 1000 frames = 80 s of audio, and the KV canvas is allocated at this
REM ceiling for every request, so headroom above the longest narration
REM paragraph (59 s measured) is GPU memory held for nothing.
set BREEZE_MAX_NEW_TOKENS=1000
set BREEZE_SERVERS=http://127.0.0.1:8768
set BREEZE_SERVER=http://127.0.0.1:8768
set BREEZE_SHIM_PORT=8769
if /i "%DRS_BREEZE_MODE%"=="1" (
  set BREEZE_SHIM_EMOTION=0
) else (
  set BREEZE_SHIM_EMOTION=1
)
REM DRS supplies sentence-level Gemma styles and manages Gemma separately; do not
REM run shim auto-emotion or any extra model pass during DRS TTS.
REM EMOTION_MODE=all -> chat/bot voices (Discord, Fanvue, GEKZ gateway) get tags too.
set BREEZE_SHIM_EMOTION_MODE=all
set BREEZE_SHIM_EMOTION_MIN_CHARS=90
REM Deterministic keyword tagger: no model call at all, no VRAM stolen from TTS.
set BREEZE_EMOTION_ENGINE=keywords
set BREEZE_EMOTION_MODEL=bonsai-27b-q1_0
set BREEZE_REQUIRE_BONSAI=0

REM ---- pre-flight: fail loudly rather than starting half a stack ----
if not exist "%BBIN%\breeze-server.exe" goto MISSING
if not exist "%BBIN%\bin\ggml-base.dll" goto MISSINGDLL
if not exist "%MODEL%" goto MISSING
if not exist "%SSDIR%\_breeze_backend_run.bat" goto MISSING
if not exist "%SSDIR%\BreezeTTS-Shim.bat" goto MISSING

REM ---- local LLM lane check ----------------------------------------------
REM The emotion tagger only needs a local LLM for the lm/auto/hybrid engines.
REM Under the default keyword engine nothing is called at all, so demanding
REM Bonsai there would take TTS down for llmcord, fanvue and the GEKZ gateway
REM for no reason. BREEZE_REQUIRE_BONSAI=1 forces the check regardless.
set "NEED_BONSAI=0"
set "EENGINE=%BREEZE_EMOTION_ENGINE%"
if /i "%EENGINE%"=="lm" set "NEED_BONSAI=1"
if /i "%EENGINE%"=="auto" set "NEED_BONSAI=1"
if /i "%EENGINE%"=="hybrid" set "NEED_BONSAI=1"
if "%BREEZE_REQUIRE_BONSAI%"=="1" set "NEED_BONSAI=1"

if "%NEED_BONSAI%"=="0" goto BONSAI_SKIP
echo === emotion engine "%EENGINE%" needs the local LLM - checking Bonsai on :8081 ===
curl -s --max-time 6 -o "%TEMP%\bonsai_h.txt" http://127.0.0.1:8081/health
if %ERRORLEVEL% EQU 0 goto BONSAI_OK
echo.
echo [FAIL] The emotion engine is "%EENGINE%", which needs the local LLM, and
echo        nothing is answering on http://127.0.0.1:8081.
echo.
echo        Start the Bonsai model first, then run this launcher again.
echo        Nothing was started, so you are not left with a half-running stack.
echo        To run Breeze with no LLM at all, set BREEZE_EMOTION_ENGINE=keywords.
echo.
ping -n 61 127.0.0.1 >nul
exit /b 1

:BONSAI_OK
python "%SSDIR%\breeze_console.py" ok "    Bonsai lane healthy:"
type "%TEMP%\bonsai_h.txt"
echo.
goto BONSAI_DONE

:BONSAI_SKIP
echo === emotion engine "%EENGINE%" - no local LLM required for TTS ===

:BONSAI_DONE

python "%SSDIR%\breeze_console.py" dim "=== checking ports 8768 / 8769 / 8775 ==="
if /i "%DRS_BREEZE_MODE%"=="1" goto DRS_PORT_CHECK_DONE
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":8768 .*LISTENING"') do taskkill /F /PID %%p >nul 2>&1
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":8769 .*LISTENING"') do taskkill /F /PID %%p >nul 2>&1
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":8775 .*LISTENING"') do taskkill /F /PID %%p >nul 2>&1
goto DRS_PORT_CHECK_DONE
:DRS_PORT_CHECK_DONE
ping -n 3 127.0.0.1 >nul

python "%SSDIR%\breeze_console.py" head "=== starting the inference backend on :8768 ==="
if exist "%BLOG%" del "%BLOG%" >nul 2>&1
start "Breeze backend :8768" /min "%SSDIR%\_breeze_backend_run.bat"

python "%SSDIR%\breeze_console.py" dim "=== waiting for the backend - model load takes 30-60s, this is normal ==="
set /a TRIES=0
:WAITLOOP
ping -n 6 127.0.0.1 >nul
set /a TRIES+=1
curl -s --max-time 4 -o "%TEMP%\breeze_h.txt" http://127.0.0.1:8768/health
if %ERRORLEVEL% EQU 0 goto BACKEND_UP
if !TRIES! GEQ 40 goto BACKEND_FAILED
echo    ... still loading (attempt !TRIES! of 40)
goto WAITLOOP

:BACKEND_FAILED
echo.
python "%SSDIR%\breeze_console.py" bad "[FAIL] The inference backend never came up after about 4 minutes."
echo        Last lines of breeze_backend.log:
echo ------------------------------------------------------------
if exist "%BLOG%" powershell -NoProfile -Command "Get-Content -LiteralPath '%BLOG%' -Tail 15" 2>nul
echo ------------------------------------------------------------
echo If the log mentions a ggml DLL, the build-cuda\bin folder is
echo not being found. Nothing else was started, so you are not left
echo with a half-running stack. This window closes itself shortly.
echo.
ping -n 61 127.0.0.1 >nul
exit /b 1

:BACKEND_UP
python "%SSDIR%\breeze_console.py" ok "    backend healthy:"
type "%TEMP%\breeze_h.txt"
echo.

python "%SSDIR%\breeze_console.py" head "=== starting the Breeze shim on :8769 - THIS WINDOW IS THE SHIM CONSOLE ==="
python "%SSDIR%\breeze_console.py" dim "    calls, per-sentence style, emotion pass, generation progress and completion print below."
python "%SSDIR%\breeze_console.py" head "=== TTS progress ==="
python "%SSDIR%\breeze_console.py" dim "    Each sentence shows its own style/instruction, then a live generation bar."
python "%SSDIR%\breeze_console.py" dim "    DRS explicitly disables shim auto-emotion; only its planned sentence direction applies."
python "%SSDIR%\breeze_console.py" dim "    Leave it open. Closing it stops TTS for every pipeline and bot."
echo.

REM Foreground on purpose: running the shim as a child of this console is what
REM makes its output visible. The old launcher backgrounded it with a file
REM redirect, which is why per-clip timings and progress were never on screen.
python "%SHIM%"

echo.
echo ============================================================
python "%SSDIR%\breeze_console.py" bad "[FAIL] the shim exited unexpectedly."
echo        If that was a crash the reason is printed above.
echo        the backend on :8768 is still running - close its window to stop it.
echo ============================================================
ping -n 61 127.0.0.1 >nul
exit /b 1

:MISSINGDLL
echo.
echo [FAIL] %BBIN%\bin\ggml-base.dll is missing.
echo        The inference backend cannot run without the ggml DLLs.
echo.
ping -n 61 127.0.0.1 >nul
exit /b 1

:MISSING
echo.
python "%SSDIR%\breeze_console.py" bad "[FAIL] A required file is missing. Check these paths:"
echo   %BBIN%\breeze-server.exe
echo   %MODEL%
echo   %SSDIR%\_breeze_backend_run.bat
echo   %SSDIR%\BreezeTTS-Shim.bat
echo.
ping -n 61 127.0.0.1 >nul
exit /b 1
