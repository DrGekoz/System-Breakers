@echo off
REM ============================================================
REM  Breeze TTS - inference backend (:8768)
REM
REM  Kept as a separate helper on purpose: breeze-server.exe needs the
REM  ggml-*.dll files that live in build-cuda\bin, NOT next to the exe, so the
REM  PATH and working directory must be set here first. Launching it directly
REM  fails with "ggml-base.dll: cannot open shared object file".
REM ============================================================
set "BBIN=F:\aaaaaVIBECODING\Breeze-TTS-2.cpp\build-cuda"
set "MODEL=F:\Models\Breeze-TTS-2-Q8_0\breeze-tts-2-q8_0.gguf"
set "PATH=%BBIN%\bin;%PATH%"
cd /d "%BBIN%"
"%BBIN%\breeze-server.exe" "%MODEL%" --host 127.0.0.1 --port 8768 --ws-port 8775 --chunk-first 4 --chunk-max 40 > "F:\aaaaaVIBECODING\System Breakers\breeze_backend.log" 2>&1
