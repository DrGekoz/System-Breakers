@echo off
REM A/B test shim: detached, logged, smaller KV canvas for the short test lines.
setlocal
set "SSDIR=F:\aaaaaVIBECODING\System Breakers"
set "LOG=%SSDIR%\breeze_shim_abtest.log"
set BREEZE_SERVERS=http://127.0.0.1:8768
set BREEZE_SERVER=http://127.0.0.1:8768
set BREEZE_SHIM_PORT=8769
set BREEZE_MAX_NEW_TOKENS=800
set BREEZE_CFG_SCALE=2.0
set BREEZE_CFG_STORY=3.0
set BREEZE_CFG_CHAT=1.0
set BREEZE_EMOTION_ENGINE=keywords
set BREEZE_SHIM_EMOTION_MODE=known
cd /d "%SSDIR%"
python "%SSDIR%\breeze_tts_server.py" > "%LOG%" 2>&1
