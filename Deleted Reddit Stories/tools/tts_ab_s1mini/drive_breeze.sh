#!/usr/bin/env bash
# Resilient Breeze line runner: renders any missing line_*.wav one at a time,
# restarting the detached TTS stack whenever it dies (the backend has been
# dropping out under sustained load on this box).
set -u
BASE="F:/aaaaaVIBECODING/System Breakers"
DRS="$BASE/Deleted Reddit Stories"
OUT="$DRS/cache/tts_engine_ab_s1mini/breeze"
cd "$DRS" || exit 1
LOG="$DRS/cache/tts_engine_ab_s1mini/breeze_lines.log"
mkdir -p "$OUT"

healthy() {
  curl -s -m 4 http://127.0.0.1:8768/health >/dev/null 2>&1 &&
  curl -s -m 4 http://127.0.0.1:8769/health >/dev/null 2>&1
}

start_stack() {
  echo "[stack] starting backend + shim"
  powershell -NoProfile -Command "Start-Process -FilePath 'F:\aaaaaVIBECODING\System Breakers\_breeze_backend_run.bat' -WindowStyle Minimized"
  for i in $(seq 1 40); do
    sleep 3
    curl -s -m 3 http://127.0.0.1:8768/health >/dev/null 2>&1 && break
  done
  powershell -NoProfile -Command "Start-Process -FilePath 'F:\aaaaaVIBECODING\System Breakers\_ab_shim.bat' -WindowStyle Minimized"
  for i in $(seq 1 20); do
    sleep 2
    curl -s -m 3 http://127.0.0.1:8769/health >/dev/null 2>&1 && break
  done
  sleep 2
  healthy && echo "[stack] up" || echo "[stack] FAILED to come up"
}

for id in 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 20; do
  if [ -f "$OUT/line_$id.wav" ] && [ "$(stat -c%s "$OUT/line_$id.wav")" -gt 10000 ]; then
    echo "[$id] done already"
    continue
  fi
  for attempt in 1 2 3; do
    if ! healthy; then start_stack; fi
    if python "tools/tts_ab_s1mini/one_line_breeze.py" "$id" >> "$LOG" 2>&1; then
      echo "[$id] ok"
      break
    fi
    echo "[$id] attempt $attempt failed - restarting stack"
    curl -s -m 3 -X POST http://127.0.0.1:8769/shutdown >/dev/null 2>&1 || true
    powershell -NoProfile -Command "Get-Process breeze-server -ErrorAction SilentlyContinue | Stop-Process -Force; Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { \$_.CommandLine -like '*breeze_tts_server*' } | ForEach-Object { Stop-Process -Id \$_.ProcessId -Force }" >/dev/null 2>&1
    sleep 3
    start_stack
    sleep 2
  done
done
echo "[done] $(ls "$OUT"/line_*.wav | wc -l) lines present"
