#!/usr/bin/env bash
# ep021 failed its first segments pass ("no selected-comment cards found" - the
# comment cards had been deleted by the cleanup). The active driver skipped it
# and moved on to ep022/ep023. Wait for that driver to finish, then complete
# ep021: its intro/outro/transitions are already state=verified, so --resume
# continues from story_01_comments, then publish.
set -u
cd "/f/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories" || exit 1
PY="C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe"
LOG="logs/raw_rerender_21_23.log"

echo "=== waiting for 21-23 driver to finish $(date) ==="
while ! grep -q "=== ALL DONE" "$LOG" 2>/dev/null; do sleep 60; done
echo "=== driver finished, completing ep021 $(date) ==="

EP="episodes/episode_021"
echo "===== ep021 SEGMENTS start $(date) ====="
"$PY" python/run_episode.py --episode "$EP" --only segments
rc=$?
echo "===== ep021 SEGMENTS rc=$rc $(date) ====="
if [ "$rc" -ne 0 ]; then echo "ep021 SEGMENTS FAILED rc=$rc"; exit "$rc"; fi
echo "===== ep021 PUBLISH start $(date) ====="
"$PY" python/run_episode.py --episode "$EP" --only publish
echo "===== ep021 PUBLISH rc=$? $(date) ====="
echo "=== ep021 DONE $(date) ==="
