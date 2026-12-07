#!/usr/bin/env bash
# Post-driver finisher for the raw-TTS re-render:
#   1. wait for the 021-023 driver to finish (one GPU process at a time),
#   2. publish ep022 (its upload hung mid-transfer and was killed - retry with a
#      stall watchdog, because the uploader's read timeout does not fire while
#      the socket still trickles),
#   3. finish ep021 (segments --resume skips its already-verified
#      intro/outro/transitions, then publish).
set -u
cd "/f/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories" || exit 1
PY="C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe"
LOG="logs/raw_rerender_21_23.log"

publish() {
  ep="$1"; name="$2"; plog="logs/publish_${name}.log"
  for try in 1 2 3 4 5 6; do
    echo "===== $name PUBLISH try $try $(date) ====="
    "$PY" python/run_episode.py --episode "$ep" --only publish > "$plog" 2>&1 &
    pid=$!
    last=0; stall=0
    while kill -0 "$pid" 2>/dev/null; do
      sleep 60
      sz=$(stat -c %s "$plog" 2>/dev/null || echo 0)
      if [ "$sz" = "$last" ]; then stall=$((stall+1)); else stall=0; last=$sz; fi
      if [ "$stall" -ge 6 ]; then
        echo "  [watchdog] no progress for 6 min - restarting upload"
        kill "$pid" 2>/dev/null; sleep 5
        break
      fi
    done
    wait "$pid" 2>/dev/null
    if [ -f "$ep/youtube_upload_result.json" ]; then
      echo "===== $name PUBLISH OK $(date) ====="; return 0
    fi
    echo "  try $try did not produce youtube_upload_result.json"
    sleep 20
  done
  echo "===== $name PUBLISH FAILED after retries $(date) ====="; return 1
}

echo "=== waiting for 021-023 driver to finish $(date) ==="
while ! grep -q "=== ALL DONE" "$LOG" 2>/dev/null; do sleep 60; done
echo "=== driver finished $(date) ==="

publish "episodes/episode_022" "ep022" || true

echo "===== ep021 SEGMENTS start $(date) ====="
"$PY" python/run_episode.py --episode "episodes/episode_021" --only segments
rc=$?
echo "===== ep021 SEGMENTS rc=$rc $(date) ====="
if [ "$rc" -eq 0 ]; then publish "episodes/episode_021" "ep021" || true; fi
echo "=== finisher DONE $(date) ==="
