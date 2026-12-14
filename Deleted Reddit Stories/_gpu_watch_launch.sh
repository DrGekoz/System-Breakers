#!/usr/bin/env bash
# Wait for the GPU to free up (VRChat etc.), then launch the ep032 resume run.
cd "F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories" || exit 1
unset PYTHONPATH
for i in $(seq 1 720); do
  free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | tr -d ' \r')
  running=$(wmic process where "name='python.exe' and commandline like '%run_queue%'" get processid 2>/dev/null | tr -d '\r' | grep -cE "^[0-9]+")
  echo "$(date +%H:%M:%S) free=${free}MiB running=${running}"
  if [ "$running" -eq 0 ] && [ -n "$free" ] && [ "$free" -ge 4300 ]; then
    rm -f logs/queue.lock
    echo "[WATCHDOG] GPU free ${free}MiB - launching ep032 resume at $(date +%H:%M:%S)"
    PYTHONPATH= ./_run_ep32_upload.bat 32 noforce upload > logs/ep032_run3.log 2>&1
    echo "[WATCHDOG] run exited rc=$? at $(date +%H:%M:%S)"
    exit 0
  fi
  sleep 30
done
echo "[WATCHDOG] gave up waiting"
