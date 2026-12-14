@echo off
cd /d "%~dp0"
call "DRS Production Pipeline.bat" %*
exit /b %ERRORLEVEL%
