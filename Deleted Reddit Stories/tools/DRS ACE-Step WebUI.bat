@echo off
setlocal
cd /d "F:\aaaaaVIBECODING\ACE-Step-1.5"
set ACESTEP_PROJECT_ROOT=F:\aaaaaVIBECODING\ACE-Step-1.5
set ACESTEP_DOWNLOAD_SOURCE=huggingface
set PYTHONUNBUFFERED=1
set "PATH=C:\Users\josep\AppData\Local\Microsoft\WinGet\Links;%PATH%"
set ACESTEP_LM_MODEL_PATH=acestep-5Hz-lm-0.6B
set ACESTEP_LM_BACKEND=pt
"F:\aaaaaVIBECODING\ACE-Step-1.5\.venv\Scripts\python.exe" "F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories\tools\wait_for_ace_base.py"
if errorlevel 1 exit /b 1
set PORT=7860
set SERVER_NAME=127.0.0.1
set CONFIG_PATH=--config_path acestep-v15-base
set INIT_LLM=--init_llm true
set INIT_SERVICE=--init_service true
set ENABLE_API=--enable-api
set OFFLOAD_TO_CPU=--offload_to_cpu true
set OFFLOAD_DIT_TO_CPU=--offload_dit_to_cpu true
call start_gradio_ui.bat
