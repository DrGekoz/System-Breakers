@echo off
setlocal
cd /d "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories\tools"
echo Starting the official ACE-Step Gradio UI and REST API on port 7860.
echo Deleted Reddit Stories will use this same model server.
call "DRS ACE-Step WebUI.bat"
exit /b %ERRORLEVEL%
