@echo off
set "DRS_SYNCTOON_EFFECT_BACKEND=ffmpeg_cache"
set "DRS_PROGRAMMATIC_RESUME_CACHE=1"
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories"
set "PY=C:\Users\josep\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
"%PY%" -u python\master_episode_pipeline.py --episode episodes\ADHOC_01 --resume --assemble >> logs\ADHOC_01_assembly_resume.log 2>&1
echo EXITCODE=%ERRORLEVEL%>>logs\ADHOC_01_assembly_resume.log
