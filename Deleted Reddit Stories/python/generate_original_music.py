"""Generate the original Deleted Reddit Stories ACE-Step 1.5 music library."""
from __future__ import annotations
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ace_step_music

TRACKS = [
    ("opening_slow_piano_padded_strings", "Slow haunting piano motif with warm soft padded strings, restrained cinematic horror opening, spacious, emotional, no drums, no vocals", "slow_piano", ["padded_strings", "sad", "calm"]),
    ("sad_piano_strings", "Melancholic slow piano with delicate cello and soft swelling string pad, grief and isolation, cinematic dark ambience, no vocals", "sad", ["slow_piano", "padded_strings"]),
    ("suspense_low_pulse", "Dark cinematic suspense underscore, low pulsing strings, distant metallic texture, gradual tension, sparse percussion, no vocals", "suspense", ["dark_ambient"]),
    ("suspense_rising", "Escalating horror suspense music, tremolo strings, deep sub pulse, ticking tension, restrained cinematic percussion, no vocals", "suspense", ["angry"]),
    ("angry_dread", "Aggressive dark horror score, distorted low strings, pounding cinematic percussion, menace and panic, no vocals", "angry", ["suspense"]),
    ("dark_ambient_room", "Slow dark ambient horror atmosphere, bowed textures, distant piano notes, empty room dread, minimal movement, no vocals", "dark_ambient", ["sad", "suspense"]),
    ("triumphant_survival", "Cautious cinematic triumph after surviving horror, hopeful piano, warm padded strings, restrained resolution, no vocals", "triumphant", ["padded_strings"]),
    ("outro_slow_resolve", "Slow reflective piano with gentle padded strings, mysterious but resolved horror outro, soft emotional ending, no vocals", "outro_resolve", ["slow_piano", "padded_strings"]),
]


def main():
    out = ROOT / "cache" / "music" / "original"
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "version": 2,
        "backend": "ace-step-1.5",
        "original_text_prompts_only": True,
        "legacy_audio_allowed": False,
        "tracks": [],
    }
    for i, (name, prompt, emotion, tags) in enumerate(TRACKS, 1):
        path = out / f"{i:02d}_{name}.wav"
        if not path.exists() or path.stat().st_size < 10_000:
            ok = ace_step_music.generate(
                prompt, 30, str(path), model="acestep-v15-base",
                seed=9000 + i, steps=8, timeout=1800,
            )
            if not ok:
                raise SystemExit(f"ACE-Step failed for {name}")
        meta["tracks"].append({
            "name": name, "path": str(path), "prompt": prompt,
            "emotion": emotion, "tags": tags, "duration_target": 30,
        })
    (out / "library.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps({"generated": len(meta["tracks"]), "backend": meta["backend"], "directory": str(out)}, indent=2))


if __name__ == "__main__":
    main()
