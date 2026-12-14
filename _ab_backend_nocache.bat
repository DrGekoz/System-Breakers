@echo off
REM A/B test backend: same binary/model, depth-step graph cache DISABLED
REM (BREEZE_DEPTH_NO_CACHE=1) to test whether CUDA-graph recapture is the slowdown.
setlocal
set "BBIN=F:\aaaaaVIBECODING\Breeze-TTS-2.cpp\build-cuda"
set "MODEL=F:\Models\Breeze-TTS-2-Q8_0\breeze-tts-2-q8_0.gguf"
set "PATH=%BBIN%\bin;%PATH%"
set BREEZE_DEPTH_NO_CACHE=1
cd /d "%BBIN%"
"%BBIN%\breeze-server.exe" "%MODEL%" --host 127.0.0.1 --port 8768 --ws-port 8775 --chunk-first 4 --chunk-max 40 > "F:\aaaaaVIBECODING\System Breakers\breeze_backend_nocache.log" 2>&1
