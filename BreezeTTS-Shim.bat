@echo off
REM Breeze shim wrapper: same shim the stack always ran, but its log goes to a file
REM (breeze_shim.log) instead of a minimized console window, so per-clip timings and
REM voice registrations are readable. Started by BreezeTTS-Server.bat.
REM
REM Emotion tagging runs on the deterministic keyword engine here (no LM Studio call,
REM so LM Studio no longer needs to be loaded for narration to carry vocal tags).
REM BREEZE_EMOTION_ENGINE=lm restores the old model-based tagger.
setlocal
set "SHIM=F:\aaaaaVIBECODING\System Breakers\breeze_tts_server.py"
set "LOG=F:\aaaaaVIBECODING\System Breakers\breeze_shim.log"
set BREEZE_EMOTION_ENGINE=keywords
set BREEZE_EMOTION_RESTORE_TAG=normal voice
cd /d "F:\aaaaaVIBECODING\System Breakers"
REM Foreground on purpose: the window shows calls, emotion passes, generation
REM progress and completion live. (It used to redirect to a file, which is why
REM none of that was ever visible.)
python "%SHIM%"
endlocal
