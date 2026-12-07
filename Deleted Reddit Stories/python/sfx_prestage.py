"""Pre-seed the SFX content cache with a curated horror starter pack.

AudioGen generates every cue the EP25+ sound-design planner wants,
but the FIRST production episode starts with an empty cache, so the
whole soundscape pays cold-generation time (~4x realtime per cue).

This pre-seeds the cache with the specific, common horror sounds -
knocks, taps on wood/glass, creaks, footsteps, hinges, drips, etc.
- so a fresh episode's plan mostly resolves as cache HITS.

Cues are generated via the SAME path the sound stage uses
(sfx_library.ensure -> audiocraft-venv AudioGen), so they land in
the content cache with the correct keys and are reused verbatim.

One GPU process at a time: stops the resident Higgs stack for the
duration (exact PIDs on :8090/:8769) and restarts it on the way out.

    python python/sfx_prestage.py
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sfx_library  # noqa: E402

ROOT = HERE.parent

# (prompt, kind, seconds) - durations bucket to sfx_library's
# SFX_BUCKETS (3/5/8/12/20/30 s), ambience to the 30 s bed.
PACK: list[tuple[str, str, float]] = [
    # --- knocks & taps (the horror-channel bread and butter) ---
    ("three slow knocks on a wooden door", "sfx", 5.0),
    ("single hard knock on a hollow door", "sfx", 3.0),
    ("fingernails tapping on glass", "sfx", 5.0),
    ("knuckles tapping on a window pane", "sfx", 5.0),
    ("gentle tapping on wood", "sfx", 5.0),
    ("rapid knocking on a wall", "sfx", 5.0),
    ("someone knocking from inside a closet", "sfx", 8.0),
    # --- creaks, wood, structure ---
    ("old wooden floorboard creaking", "sfx", 5.0),
    ("stairs creaking under slow footsteps", "sfx", 8.0),
    ("bare footsteps on hardwood", "sfx", 5.0),
    ("heavy footsteps on carpet", "sfx", 5.0),
    ("old wooden door slowly creaking open", "sfx", 8.0),
    ("door slamming shut hard", "sfx", 3.0),
    ("rusty door hinge squeaking", "sfx", 5.0),
    ("wooden chair scraping on floor", "sfx", 3.0),
    # --- eerie small sounds ---
    ("water dripping into a puddle", "sfx", 5.0),
    ("clock ticking quietly in silence", "sfx", 8.0),
    ("metal pipe ticking as it cools", "sfx", 5.0),
    ("glass lightly rattling in a window", "sfx", 5.0),
    ("paper sliding across a table", "sfx", 3.0),
    ("a match striking and lighting", "sfx", 3.0),
    ("keys jingling softly", "sfx", 3.0),
    ("lock clicking open", "sfx", 3.0),
    # --- creatures & bodies ---
    ("heavy slow breathing in the dark", "sfx", 8.0),
    ("whispered unintelligible voice", "sfx", 5.0),
    ("soft fabric rustling nearby", "sfx", 5.0),
    ("insects buzzing around a light", "sfx", 5.0),
    ("a crow cawing once in the distance", "sfx", 3.0),
    ("slow heartbeat thumping", "sfx", 8.0),
    # --- impacts & scares ---
    ("loud thunder crack close by", "sfx", 3.0),
    ("tree branch scraping a window", "sfx", 5.0),
    ("something heavy dragging across floorboards", "sfx", 8.0),
    ("car door closing on a quiet night", "sfx", 3.0),
    ("squeaky bicycle bell ringing once", "sfx", 3.0),
    ("telephone ringing once in an empty room", "sfx", 5.0),
    # --- ambiences (30 s beds, looped by the renderer) ---
    ("quiet room tone with faint electrical hum", "ambience", 30.0),
    ("empty house at night, distant creaks", "ambience", 30.0),
    ("wind whistling outside a window", "ambience", 30.0),
    ("heavy rain on a roof", "ambience", 30.0),
    ("deep forest at night, distant owls", "ambience", 30.0),
    ("empty church interior, low rumble", "ambience", 30.0),
]


def _breeze_is_up() -> bool:
    return any(sfx_library._listening_pids(port) for port in sfx_library.BREEZE_PORTS)


def _stop_breeze() -> bool:
    free = sfx_library._gpu_free_mib()
    if free is None or free >= sfx_library.VRAM_NEED_MIB + 1500:
        return False
    stopped = False
    for port in sfx_library.BREEZE_PORTS:
        for pid in sfx_library._listening_pids(port):
            print(f"[SEED] stopping Higgs pid {pid} (port {port}) "
                  f"for AudioGen", flush=True)
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, text=True)
            stopped = True
    if stopped:
        time.sleep(4)
    return stopped


def _restart_breeze() -> None:
    """Restore the Higgs stack through the DRS owner-aware runtime."""
    if sfx_library._restart_breeze():
        print("[SEED] Higgs TTS restarted by the DRS runtime", flush=True)
    else:
        print("[SEED] WARN Higgs TTS restart failed; the next TTS stage reloads it", flush=True)


def main() -> int:
    # Resolve against the cache first: everything already present
    # is skipped without a GPU call.
    cues = [{"prompt": p, "kind": k, "seconds": s}
            for p, k, s in PACK]
    missing = []
    for cue in cues:
        if not sfx_library.find(cue["prompt"], cue["kind"],
                                  cue["seconds"]):
            missing.append(cue)
    print(f"[SEED] pack {len(cues)} cues, "
          f"{len(cues) - len(missing)} cached, "
          f"{len(missing)} to generate", flush=True)
    if not missing:
        print("[SEED] cache already complete")
        return 0

    breeze_was_up = _breeze_is_up()
    stopped = _stop_breeze()
    try:
        results = sfx_library.ensure(missing, tag="prestage")
        ok = sum(1 for r in results if r.get("path"))
        failed = [r for r in results if r.get("error")]
        print(f"[SEED] resolved {ok}/{len(missing)}", flush=True)
        for r in failed:
            print(f"[SEED] FAILED {r['prompt']!r}: {r['error']}",
                  flush=True)
        return 0 if not failed else 1
    finally:
        if stopped and breeze_was_up:
            _restart_breeze()


if __name__ == "__main__":
    raise SystemExit(main())
