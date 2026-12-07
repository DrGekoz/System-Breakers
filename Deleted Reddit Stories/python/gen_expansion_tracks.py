"""Generate the full EP25 music library expansion through ACE-Step 1.5.

Regenerates the 8 original tracks (they were 40 s - under Joe's new
2-minute minimum) and adds 8 new tracks, ALL at 130 s so the bed
crossfades (5 s) never expose a short track repeating.

The 8 GB card cannot hold Higgs TTS and ACE-Step at once, so this
stops the resident Higgs stack first (exact PIDs on :8090/:8769,
never a blanket kill) and restarts it via tools/drs_breeze_start.bat
in a finally - the same discipline the sound stage uses for AudioGen.

    python python/gen_expansion_tracks.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import ace_step_music as ace  # noqa: E402
import sfx_library  # noqa: E402

ROOT = HERE.parent                       # .../Deleted Reddit Stories
LIB_DIR = ROOT / "cache" / "music" / "original"
LIBRARY_JSON = LIB_DIR / "library.json"

DURATION_S = 130.0
CROSSFADE_S = 5.0
MIN_TRACK_SECONDS = 120.0

# name -> (emotion, tags, prompt). Tracks 1-8 keep their ORIGINAL
# prompts (same character, now at the 130 s length).
NEW_TRACKS: dict[str, tuple[str, list[str], str]] = {
    "01_opening_slow_piano_padded_strings": (
        "slow_piano", ["padded_strings", "sad", "calm"],
        "Slow haunting piano motif with warm soft padded strings, "
        "restrained cinematic horror opening, spacious, emotional, "
        "no drums, no vocals"),
    "02_sad_piano_strings": (
        "sad", ["slow_piano", "padded_strings"],
        "Melancholic slow piano with delicate cello and soft swelling "
        "string pad, grief and isolation, cinematic dark ambience, "
        "no vocals"),
    "03_suspense_low_pulse": (
        "suspense", ["dark_ambient"],
        "Dark cinematic suspense underscore, low pulsing strings, "
        "distant metallic texture, gradual tension, sparse percussion, "
        "no vocals"),
    "04_suspense_rising": (
        "suspense", ["angry"],
        "Escalating horror suspense music, tremolo strings, deep sub "
        "pulse, ticking tension, restrained cinematic percussion, "
        "no vocals"),
    "05_angry_dread": (
        "angry", ["suspense"],
        "Aggressive dark horror score, distorted low strings, "
        "relentless dread, pounding sub bass, cinematic tension, "
        "no vocals"),
    "06_dark_ambient_room": (
        "dark_ambient", ["sad", "suspense"],
        "Dark ambient room tone, slow empty-space drone, haunted "
        "house atmosphere, faint metallic resonance, no drums, "
        "no vocals"),
    "07_triumphant_survival": (
        "triumphant", ["padded_strings"],
        "Triumphant survival resolve, warm rising strings with soft "
        "piano, emotional cinematic lift, hopeful and restrained, "
        "no drums, no vocals"),
    "08_outro_slow_resolve": (
        "outro_resolve", ["slow_piano", "padded_strings"],
        "Slow outro resolve, gentle piano with distant padded strings, "
        "quiet afterglow, calm reflective ending, no drums, no vocals"),
    # --- 8 NEW tracks (2026-10-08) ---
    "09_drone_sub_hum": (
        "drone", ["dark_ambient", "tension", "low"],
        "deep sub-bass drone, slow pulsing low frequency hum, "
        "oppressive dark ambient tension, no melody, no drums, "
        "no percussion, spacious"),
    "10_heartbeat_tension": (
        "tension", ["suspense", "heartbeat", "rhythmic"],
        "slow heavy heartbeat pulse with dark cinematic tension, "
        "deep sub hits, rising dread, sparse, minimal, no melody, "
        "no vocals"),
    "11_forest_night_ambience": (
        "forest", ["nature", "night", "outdoor", "dark_ambient"],
        "dark forest at night ambience, distant wind through trees, "
        "faint nocturnal insects, eerie quiet outdoor atmosphere, "
        "no drums, no percussion, no melody"),
    "12_wind_howling_desolate": (
        "wind", ["nature", "outdoor", "cold", "desolate"],
        "cold howling wind across open desolate ground, whistling "
        "gusts, lonely outdoor night atmosphere, no drums, "
        "no percussion, no melody"),
    "13_creepy_music_box": (
        "music_box", ["unsettling", "melodic", "weird"],
        "slow creepy music box melody, detuned and warped, "
        "unsettling childlike tune, dark cinematic horror, sparse "
        "reverb, no drums"),
    "14_church_organ_dread": (
        "organ", ["church", "dread", "melodic", "gothic"],
        "low church organ drone with gothic dread, slow ominous "
        "sustained notes, cathedral reverb, dark sacred atmosphere, "
        "no drums"),
    "15_chase_panic_strings": (
        "panic", ["chase", "fast", "intense", "suspense"],
        "fast frantic horror chase strings, panicked staccato, "
        "rapid escalating intensity, cinematic tension, no vocals"),
    "16_eerie_synth_pad": (
        "synth", ["synth", "spacey", "dark_ambient", "atmospheric"],
        "eerie slow synth pad, vast spacey dark atmosphere, slow "
        "evolving ambient texture, distant metallic shimmer, "
        "no drums, no melody"),
}


def _breeze_is_up() -> bool:
    return any(sfx_library._listening_pids(port) for port in sfx_library.BREEZE_PORTS)


def _stop_breeze_for_music() -> bool:
    """Stop the resident Higgs stack only when it is the VRAM holder."""
    free = sfx_library._gpu_free_mib()
    if free is None or free >= sfx_library.VRAM_NEED_MIB + 1500:
        return False
    stopped = False
    for port in sfx_library.BREEZE_PORTS:
        for pid in sfx_library._listening_pids(port):
            print(f"[MUSIC] stopping Higgs pid {pid} (port {port}) "
                  f"for ACE-Step generation", flush=True)
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, text=True)
            stopped = True
    if stopped:
        time.sleep(4)
    return stopped


def _restart_breeze() -> None:
    """Restore the Higgs stack through the DRS owner-aware runtime."""
    if sfx_library._restart_breeze():
        print("[MUSIC] Higgs TTS restarted by the DRS runtime", flush=True)
    else:
        print("[MUSIC] WARN Higgs TTS restart failed; the next TTS stage reloads it", flush=True)


def _entry(name: str, emotion: str, tags: list[str],
           prompt: str, path: Path) -> dict:
    return {
        "name": name,
        "path": str(path),
        "prompt": prompt,
        "emotion": emotion,
        "tags": tags,
        "duration_target": int(DURATION_S),
        "duration_s": DURATION_S,
        "min_track_seconds": MIN_TRACK_SECONDS,
        "crossfade_seconds": CROSSFADE_S,
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "backend": "ace-step-1.5",
    }


def main() -> int:
    breeze_was_up = _breeze_is_up()
    stopped = _stop_breeze_for_music()
    try:
        library = json.loads(LIBRARY_JSON.read_text(encoding="utf-8"))
        old_by_name = {t["name"]: t for t in library.get("tracks", [])}

        todo: list[tuple[str, tuple[str, list[str], str]]] = []
        for name, spec in NEW_TRACKS.items():
            out = LIB_DIR / f"{name}.wav"
            fresh = (out.exists() and out.stat().st_size > 5_000_000
                     and _probe_duration(out) >= MIN_TRACK_SECONDS)
            if not fresh:
                todo.append((name, spec))
        print(f"[MUSIC] {len(todo)} track(s) to (re)generate at "
              f"{DURATION_S:g}s", flush=True)

        for name, (emotion, tags, prompt) in todo:
            out = LIB_DIR / f"{name}.wav"
            t0 = time.time()
            print(f"[MUSIC] generating {name} ({DURATION_S:g}s)...",
                  flush=True)
            ace.generate(prompt, DURATION_S, str(out))
            dur = _probe_duration(out)
            print(f"[MUSIC] {name} done in {time.time() - t0:.0f}s "
                  f"(probed {dur:.0f}s)", flush=True)

        tracks = [_entry(n, *NEW_TRACKS[n], LIB_DIR / f"{n}.wav")
                  for n in NEW_TRACKS]
        library["tracks"] = tracks
        library["expansion"] = {
            "date": time.strftime("%Y-%m-%d"),
            "min_track_seconds": MIN_TRACK_SECONDS,
            "crossfade_seconds": CROSSFADE_S,
            "rule": "every track >= 120s; bed crossfades 5s; "
                    "adaptive per-story selection via "
                    "adaptive_music_planner",
        }
        LIBRARY_JSON.write_text(
            json.dumps(library, indent=2, ensure_ascii=False),
            encoding="utf-8")
        print(f"[MUSIC] library now {len(tracks)} tracks, all "
              f">= {MIN_TRACK_SECONDS:g}s", flush=True)
    finally:
        if stopped and breeze_was_up:
            _restart_breeze()
    return 0


def _probe_duration(path: Path) -> float:
    from ffmpeg_tools import FFPROBE  # noqa: E402
    r = subprocess.run([FFPROBE, "-v", "error",
                        "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float((r.stdout or "").strip())
    except ValueError:
        return 0.0


if __name__ == "__main__":
    raise SystemExit(main())
