#!/usr/bin/env bash
# Full RAW-TTS re-render of eps 021-023: every visual phase (warning, story
# titles, Synctoon segments, story cards, all render chunks) + final assembly,
# then publish. Sequential - ONE GPU process at a time (Joe's rule).
set -u
cd "/f/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories" || exit 1
PY="C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe"

echo "=== raw-TTS re-render 021-023 started $(date) ==="
for n in 021 022 023; do
  EP="episodes/episode_$n"
  if [ ! -f "$EP/titles.json" ]; then
    echo "ep$n: $EP/titles.json missing - skipping"
    continue
  fi
  echo "===== ep$n SEGMENTS start $(date) ====="
  "$PY" python/run_episode.py --episode "$EP" --only segments
  rc=$?
  echo "===== ep$n SEGMENTS rc=$rc $(date) ====="
  if [ "$rc" -ne 0 ]; then
    echo "ep$n SEGMENTS FAILED rc=$rc - skipping publish for this episode"
    continue
  fi
  echo "===== ep$n PUBLISH start $(date) ====="
  "$PY" python/run_episode.py --episode "$EP" --only publish
  echo "===== ep$n PUBLISH rc=$? $(date) ====="
done
echo "=== ALL DONE $(date) ==="
