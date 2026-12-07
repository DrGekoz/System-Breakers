"""Generate the full 60-track music library through ACE-Step 1.5.

Joe's spec (2026-10-08): enough music to cover ~2 hours at ~2:10 per
track = 60 tracks. Every prompt is detailed and specific:
  - melancholic, minor or harmonic minor tonality
  - dissonance for tension
  - SINGLE NOTES (no chords), spaced out with nice reverb
  - avoid silence (continuous texture, no dead air)
  - perfect 4/4 timing, no weird time signatures
  - ~130 s each so the 5 s bed crossfades never expose a repeat

The 8 GB card cannot hold Higgs TTS and ACE-Step at once, so this
stops the resident Higgs stack first (exact PIDs on :8090/:8769,
never a blanket kill) and restarts it via tools/drs_breeze_start.bat
in a finally - the same discipline the sound stage uses for AudioGen.

    python python/gen_library_60.py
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
from ffmpeg_tools import FFPROBE  # noqa: E402

ROOT = HERE.parent                       # .../Deleted Reddit Stories
LIB_DIR = ROOT / "cache" / "music" / "original"
LIBRARY_JSON = LIB_DIR / "library.json"
LOG = ROOT / "logs" / "gen_library_60.log"

DURATION_S = 130.0
CROSSFADE_S = 5.0
MIN_TRACK_SECONDS = 120.0

# Every prompt follows the same musical contract:
#   minor / harmonic minor, single spaced notes (no chords),
#   dissonant tension, reverb tail, continuous (no silence),
#   strict 4/4, no vocals. The category only changes the
#   instrumentation and the emotional arc.


def _p(instrument: str, mood: str, motion: str, extra: str = "") -> str:
    """One canonical prompt shape so all 60 tracks share the contract."""
    base = (
        f"{instrument}, {mood}, harmonic minor and minor tonality, "
        f"dissonant tension, single isolated notes only, no chords, "
        f"no chord pads, notes spaced far apart with long reverb tail, "
        f"continuous texture with no silence, no dead air, "
        f"strict four-four time, steady 4/4 pulse, no odd time signatures, "
        f"{motion}, slow tempo around 60 to 75 BPM, "
        f"dark cinematic horror underscore, no vocals, no drums"
    )
    if extra:
        base += ", " + extra
    return base


# name -> (emotion, tags, prompt). 60 tracks, each a distinct colour.
TRACKS: dict[str, tuple[str, list[str], str]] = {
    # ---- 1-10: piano-led single-note melancholy ----
    "01_opening_slow_piano_padded_strings": ("slow_piano", ["padded_strings", "sad", "calm"], _p(
        "lonely piano playing one note at a time", "melancholic sorrow", "a bare opening that breathes and opens into space",
        "soft distant string swells behind the notes")),
    "02_sad_piano_strings": ("sad", ["slow_piano", "padded_strings"], _p(
        "sad solo piano single notes with faint cello", "grief and isolation", "notes falling slowly like rain on glass")),
    "03_suspense_low_pulse": ("suspense", ["dark_ambient"], _p(
        "low piano single notes and a distant metallic pulse", "slow-building dread", "a pulse that tightens the longer it runs")),
    "04_suspense_rising": ("suspense", ["angry"], _p(
        "tremolo single string notes rising one at a time", "escalating panic", "each note higher than the last")),
    "05_angry_dread": ("angry", ["suspense"], _p(
        "distorted single low-string notes, grinding", "relentless dread", "a heavy pulse that never lets go")),
    "06_dark_ambient_room": ("dark_ambient", ["sad", "suspense"], _p(
        "empty-room piano single notes with metallic resonance", "haunted stillness", "a cold room that never warms")),
    "07_triumphant_survival": ("triumphant", ["padded_strings"], _p(
        "warm rising single string notes with soft piano", "emotional resolve", "hope that arrives slowly and holds")),
    "08_outro_slow_resolve": ("outro_resolve", ["slow_piano", "padded_strings"], _p(
        "gentle single piano notes with distant strings", "quiet afterglow", "a calm reflective ending that fades but never cuts")),
    "09_drone_sub_hum": ("drone", ["dark_ambient", "tension", "low"], _p(
        "deep sub-bass single low notes, slow pulsing hum", "oppressive low tension", "a sub hum that never stops", "no melody")),
    "10_heartbeat_tension": ("tension", ["suspense", "heartbeat", "rhythmic"], _p(
        "slow heavy heartbeat single low hits", "rising dread", "a pulse like a heart in a quiet room", "sparse, minimal")),

    # ---- 11-20: outdoor / nature dread ----
    "11_forest_night_ambience": ("forest", ["nature", "night", "outdoor", "dark_ambient"], _p(
        "distant wind single notes through night trees", "eerie outdoor quiet", "a forest that never sleeps", "faint nocturnal texture, no percussion")),
    "12_wind_howling_desolate": ("wind", ["nature", "outdoor", "cold", "desolate"], _p(
        "cold howling wind single whistling gusts", "lonely desolation", "gusts that rise and fall but never stop")),
    "13_creepy_music_box": ("music_box", ["unsettling", "melodic", "weird"], _p(
        "detuned warped music box playing single notes", "unsettling childlike dread", "a broken lullaby that skips and repeats")),
    "14_church_organ_dread": ("organ", ["church", "dread", "melodic", "gothic"], _p(
        "low church organ single sustained notes", "gothic dread", "cathedral reverb, a sacred space gone cold", "slow ominous holds")),
    "15_chase_panic_strings": ("panic", ["chase", "fast", "intense", "suspense"], _p(
        "frantic single staccato string notes", "panicked chase", "rapid notes escalating in intensity", "still strict 4/4, no tempo drift")),
    "16_eerie_synth_pad": ("synth", ["synth", "spacey", "dark_ambient", "atmospheric"], _p(
        "eerie single synth notes with vast spacey reverb", "slow evolving dread", "a distant metallic shimmer that never resolves")),
    "17_graveyard_bells": ("graveyard", ["gothic", "bell", "somber"], _p(
        "distant church bell single tolls with stone reverb", "graveyard solemnity", "a bell that tolls at long intervals but always returns")),
    "18_frozen_lake_piano": ("frozen", ["cold", "piano", "glacial"], _p(
        "ice-cold single piano notes with crystalline reverb", "frozen stillness", "notes that ring like cracking ice")),
    "19_rain_window_sad": ("rain", ["rain", "sad", "indoor"], _p(
        "sparse single piano notes over distant rain", "watching rain from a window", "a slow steady rain bed that never stops", "no percussion")),
    "20_thunder_distant": ("thunder", ["storm", "dread", "outdoor"], _p(
        "distant thunder single low rumbles between sparse notes", "approaching storm dread", "a low rumble that rolls but never cracks")),

    # ---- 21-30: harmonic minor tension ----
    "21_harmonic_minor_dread": ("harmonic_dread", ["harmonic_minor", "tension"], _p(
        "single violin notes in harmonic minor", "dissonant harmonic minor tension", "a raised seventh that claws at the listener")),
    "22_minor_descent": ("minor_descent", ["minor", "melancholy"], _p(
        "single cello notes descending in minor", "slow sad descent", "each note a step lower, never resolving")),
    "23_minor_ascension": ("minor_ascension", ["minor", "dread"], _p(
        "single piano notes ascending in minor", "climbing dread", "notes rising into a dissonant high register")),
    "24_dissonant_violin": ("dissonant_violin", ["dissonance", "violin", "tension"], _p(
        "single dissonant violin notes with bow pressure", "raw dissonant tension", "a bow that bites the string")),
    "25_harmonic_minor_organ": ("harmonic_organ", ["harmonic_minor", "organ", "gothic"], _p(
        "single organ notes in harmonic minor", "sacred dissonance", "a cathedral chordless drone that aches")),
    "26_minor_guitar_moan": ("minor_guitar", ["minor", "guitar", "doleful"], _p(
        "single doleful guitar notes in minor", "lonesome minor moan", "a string that bends and sighs", "slide guitar feel")),
    "27_dissonant_harp": ("dissonant_harp", ["dissonance", "harp", "eerie"], _p(
        "single eerie harp notes, slightly detuned", "eerie dissonant shimmer", "a harp whose strings are out of tune with the world")),
    "28_minor_marimba_dread": ("minor_marimba", ["minor", "marimba", "wood", "dread"], _p(
        "single wooden marimba notes in minor", "hollow dread", "dry mallet taps that echo in an empty hall")),
    "29_harmonic_minor_cello": ("harmonic_cello", ["harmonic_minor", "cello", "dark"], _p(
        "single dark cello notes in harmonic minor", "brooding dissonance", "a low voice that growls between notes")),
    "30_minor_music_box_lullaby": ("minor_lullaby", ["minor", "music_box", "lullaby", "unsettling"], _p(
        "single music box notes in minor", "a lullaby that went wrong", "childlike single notes with a sour edge")),

    # ---- 31-40: deep space / drone ----
    "31_space_drone": ("space_drone", ["space", "drone", "dark_ambient"], _p(
        "vast spacey single synth notes with endless reverb", "cosmic isolation", "a signal from nowhere that keeps calling")),
    "32_void_hum": ("void_hum", ["void", "drone", "low"], _p(
        "deep void single sub notes, slow hum", "bottomless low dread", "the lowest note the room can hold")),
    "33_abyss_piano": ("abyss_piano", ["abyss", "piano", "deep"], _p(
        "single piano notes falling into a deep abyss", "descending into nothing", "each note further away, more reverb")),
    "34_cosmic_dread": ("cosmic_dread", ["cosmic", "dread", "spacey"], _p(
        "single distant cosmic synth notes", "cosmic-scale dread", "a vast emptiness that hums")),
    "35_starless_night": ("starless", ["starless", "night", "ambient"], _p(
        "single cold ambient notes under a starless sky", "lightless night dread", "a sky with nothing in it that still breathes")),
    "36_hollow_space": ("hollow_space", ["hollow", "space", "ambient"], _p(
        "single hollow ambient notes with cavernous reverb", "hollow emptiness", "an empty room that remembers sound")),
    "37_floating_dread": ("floating", ["floating", "ambient", "dread"], _p(
        "single floating ambient notes, no ground", "weightless dread", "notes that drift and never land")),
    "38_distant_signal": ("signal", ["signal", "sci-fi", "dread"], _p(
        "single distant radio signal notes with delay", "a transmission from far away", "a beeping note that repeats but never completes")),
    "39_satellite_dead": ("satellite", ["satellite", "dead", "ambient"], _p(
        "single dead satellite beep notes in space", "cold orbital dread", "a machine that beeps into the void")),
    "40_nothing_hum": ("nothing_hum", ["nothing", "hum", "drone"], _p(
        "single sub hum notes of near-nothing", "absolute still tension", "the sound of holding your breath")),

    # ---- 41-50: gothic / sacred dread ----
    "41_cathedral_dread": ("cathedral", ["cathedral", "gothic", "dread"], _p(
        "single cathedral notes with stone reverb", "sacred gothic dread", "a vast empty church at midnight")),
    "42_candle_flicker": ("candle", ["candle", "flicker", "warm dread"], _p(
        "single warm candle-lit piano notes", "flickering warm dread", "a flame that wavers but never dies")),
    "43_monastery_night": ("monastery", ["monastery", "night", "gothic"], _p(
        "single monastery bell notes at night", "monastic night dread", "a vow that echoes off old stone")),
    "44_crypt_organ": ("crypt", ["crypt", "organ", "gothic"], _p(
        "single crypt organ notes, cold stone reverb", "underground sacred dread", "an organ in a tomb")),
    "45_rosary_dread": ("rosary", ["rosary", "gothic", "dread"], _p(
        "single rosary bead-like notes, soft mallet", "ritual dread", "a count that never finishes")),
    "46_chapel_emptiness": ("chapel", ["chapel", "empty", "gothic"], _p(
        "single chapel piano notes with emptiness", "abandoned chapel dread", "a pew of dust and echo")),
    "47_altar_dissonance": ("altar", ["altar", "dissonance", "gothic"], _p(
        "single dissonant altar notes, low strings", "sacrificial dread", "a ritual note that refuses to resolve")),
    "48_gargoyle_watch": ("gargoyle", ["gargoyle", "gothic", "watch"], _p(
        "single stone-cold gargoyle notes, distant", "a watcher on the roof", "something that has waited too long")),
    "49_vestibule_dread": ("vestibule", ["vestibule", "gothic", "entrance"], _p(
        "single vestibule notes with door-slam reverb", "threshold dread", "a doorway that never opens")),
    "50_sanctum_dark": ("sanctum", ["sanctum", "dark", "gothic"], _p(
        "single dark sanctum notes, deep reverb", "inner sanctum dread", "the quietest room in the house")),

    # ---- 51-60: mechanical / industrial dread ----
    "51_clock_ticking": ("clock", ["clock", "ticking", "mechanical"], _p(
        "single clock tick notes, steady 4/4", "mechanical time dread", "a clock that never stops ticking", "metronome-like pulse")),
    "52_factory_dread": ("factory", ["factory", "industrial", "dread"], _p(
        "single distant factory notes, metal clank reverb", "abandoned industry dread", "a machine room with no workers")),
    "53_pendulum_dread": ("pendulum", ["pendulum", "mechanical", "dread"], _p(
        "single pendulum swing notes, metronomic 4/4", "swinging dread", "a pendulum that never lands")),
    "54_gear_grind": ("gear", ["gear", "grind", "industrial"], _p(
        "single grinding gear notes, low metal", "rusty mechanical dread", "a machine that resists turning")),
    "55_pipe_drip": ("pipe", ["pipe", "drip", "industrial"], _p(
        "single water pipe drip notes in a hollow wall", "dripping dread", "a drip that never quite stops", "reverb like a tunnel")),
    "56_metal_shear": ("shear", ["metal", "shear", "industrial"], _p(
        "single metal shear notes, high and thin", "industrial dread", "a blade that sings once and stops")),
    "57_lift_groan": ("lift", ["lift", "groan", "elevator"], _p(
        "single elevator groan notes, cable tension", "stuck lift dread", "a cable that hums under load")),
    "58_boiler_hum": ("boiler", ["boiler", "hum", "industrial"], _p(
        "single boiler hum notes, deep pressure", "basement boiler dread", "pressure that never vents")),
    "59_typewriter_sad": ("typewriter", ["typewriter", "sad", "mechanical"], _p(
        "single typewriter key notes, spaced", "lonely writing dread", "a typewriter with no one at it")),
    "60_final_drone_resolve": ("final_resolve", ["drone", "resolve", "ambient"], _p(
        "single resolving drone notes, slow fade", "final quiet resolve", "an ending that lingers but never cuts")),
}


def _wav_seconds(path: Path) -> float:
    """Measured duration of a wav, 0.0 if unprobeable."""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip() or 0.0)
    except Exception:
        return 0.0


def _breeze_is_up() -> bool:
    return any(sfx_library._listening_pids(port) for port in sfx_library.BREEZE_PORTS)


def _stop_breeze_for_music() -> bool:
    """Stop the resident Higgs stack only when it is the VRAM holder."""
    free = sfx_library._gpu_free_mib()
    if free is None or free >= sfx_library.VRAM_NEED_MIB + 1500:
        return False
    stopped = []
    for port in sfx_library.BREEZE_PORTS:
        for pid in sfx_library._listening_pids(port):
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               capture_output=True, timeout=20)
                stopped.append(pid)
            except Exception:
                pass
    print(f"[music] stopped Higgs pids {stopped} (free={free} MiB)", flush=True)
    return True


def _restart_breeze() -> None:
    """Bring the Higgs stack back through the DRS owner-aware runtime."""
    if sfx_library._restart_breeze():
        print("[music] Higgs TTS restarted by the DRS runtime", flush=True)
    else:
        print("[music] Higgs TTS restart failed; the next TTS stage will reload it", flush=True)


def main() -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    log_f = open(LOG, "w", encoding="utf-8")

    def _log(msg: str) -> None:
        print(msg, flush=True)
        log_f.write(msg + "\n")
        log_f.flush()

    _log(f"[library] {len(TRACKS)} tracks at {DURATION_S:g}s each "
         f"(~{DURATION_S * len(TRACKS) / 3600:.1f} h raw)")

    breeze_stopped = False
    try:
        breeze_stopped = _stop_breeze_for_music()
        library = []
        for i, (name, (emotion, tags, prompt)) in enumerate(TRACKS.items(), 1):
            out = LIB_DIR / f"{name}.wav"
            t0 = time.time()
            try:
                ace.generate(prompt, DURATION_S, str(out),
                             seed=-1, steps=12)
                dur = _wav_seconds(out)
                if dur < MIN_TRACK_SECONDS:
                    raise RuntimeError(f"track too short ({dur}s < {MIN_TRACK_SECONDS}s)")
                library.append({"name": name, "emotion": emotion,
                                "tags": tags, "prompt": prompt,
                                "duration_s": round(dur, 3),
                                "crossfade_s": CROSSFADE_S})
                _log(f"[{i:02d}/{len(TRACKS)}] {name} {dur:.1f}s "
                     f"({time.time() - t0:.0f}s gen)")
            except Exception as exc:
                _log(f"[{i:02d}/{len(TRACKS)}] FAILED {name}: {exc}")
                continue

        LIBRARY_JSON.write_text(json.dumps(
            {"tracks": library,
             "generated_by": "gen_library_60.py",
             "duration_s": DURATION_S,
             "crossfade_s": CROSSFADE_S,
             "min_track_seconds": MIN_TRACK_SECONDS,
             "contract": ("minor/harmonic minor, single notes (no chords), "
                          "dissonant tension, long reverb, no silence, "
                          "strict 4/4, no vocals, no drums")},
            indent=2), encoding="utf-8")
        _log(f"[library] wrote {len(library)}/{len(TRACKS)} to library.json")
        return 0 if len(library) == len(TRACKS) else 1
    finally:
        if breeze_stopped and not _breeze_is_up():
            _restart_breeze()
        log_f.close()


if __name__ == "__main__":
    raise SystemExit(main())
