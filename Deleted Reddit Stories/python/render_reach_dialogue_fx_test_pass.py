"""Render and objectively verify one listening sample per DRS dialogue preset."""
from __future__ import annotations
import json
import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import dialogue_fx as dfx
import reach_reverb as reach
import audio_normalization as norm
from ffmpeg_tools import FFMPEG, FFPROBE

PROJECT = HERE.parent
SOURCE = PROJECT.parent / "voice_refs" / "split_node_joe_williams.wav"
OUT = PROJECT / "temp" / "dialogue_fx_user_listen" / "reach_factory_pass_04"
INPUT = OUT / "voice_test_8s.wav"
MANIFEST = OUT / "verification.json"
SOURCE_SECONDS = 8.0


def tail_rms_dbfs(path: Path, start_s: float) -> float:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise RuntimeError(f"Expected mono PCM16 test output: {path}")
        rate = wav.getframerate()
        wav.setpos(min(wav.getnframes(), round(start_s * rate)))
        raw = wav.readframes(wav.getnframes() - wav.tell())
    if not raw:
        return -120.0
    vals = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    rms = math.sqrt(sum(x * x for x in vals) / len(vals)) / 32768.0
    return 20.0 * math.log10(max(rms, 1e-12))


def main() -> int:
    if not SOURCE.is_file():
        raise FileNotFoundError(SOURCE)
    OUT.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(SOURCE), "-t", str(SOURCE_SECONDS),
                    "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(INPUT)],
                   check=True, capture_output=True, text=True)
    results = []
    for preset, spec in dfx.PRESETS.items():
        output = OUT / f"{preset}.wav"
        dfx.apply_preset(INPUT, output, preset, 0.5)
        peak = norm.probe_peak(output)
        tail = float(spec.get("tail", dfx.FX_TAIL_PAD_S))
        duration = dfx.duration_check(INPUT, output, expected_tail_s=tail)
        if abs(peak) > 0.2:
            raise RuntimeError(f"{preset}: peak {peak:.3f} dBFS, expected 0 dBFS")
        record = {"preset": preset, "output": str(output.resolve()),
                  "peak_dbfs": peak, "duration": duration,
                  "method": ("dry filtered voice; Reach reverb disabled" if spec.get("wet_fraction") == 0.0
                            else "Reach Faust JPVerb factory preset" if spec.get("reach_preset")
                            else "approved octave-down dry double"),
                  "reach_alias": spec.get("reach_preset"), "desc": spec["desc"],
                  "wet_fraction_override": spec.get("wet_fraction")}
        if spec.get("reach_preset"):
            settings = reach.factory_settings(spec["reach_preset"])
            if spec.get("reverb_time_override") is not None:
                settings["ReverbTime"] = float(spec["reverb_time_override"])
                settings["tail_s"] = float(spec["reverb_time_override"])
            tail_rms = tail_rms_dbfs(output, SOURCE_SECONDS)
            if float(spec.get("wet_fraction", 1.0)) > 0.0 and tail_rms < -70.0:
                raise RuntimeError(f"{preset}: reverb tail is silent/too low ({tail_rms:.1f} dBFS)")
            record.update({"reach_factory_preset": settings["source_preset"],
                           "reach_parameters": settings,
                           "tail_rms_dbfs": tail_rms})
        else:
            record["tail_rms_dbfs"] = tail_rms_dbfs(output, SOURCE_SECONDS)
        record["verified"] = True
        results.append(record)
        print(f"{preset}: {output.name} | peak={peak:.2f} dBFS | tail={duration['delta_s']:.2f}s"
              + (f" | tail RMS={record['tail_rms_dbfs']:.1f} dBFS | Reach={record.get('reach_factory_preset')}"
                 if spec.get("reach_preset") and float(spec.get("wet_fraction", 1.0)) > 0.0
                 else " | radio filter only; JPVerb off" if preset == "radio"
                 else " | dread octave double"))
    if (OUT / "cave.wav").read_bytes() != (OUT / "stairwell.wav").read_bytes():
        raise RuntimeError("cave must render byte-identically to stairwell")
    report = {"count": len(results), "all_verified": len(results) == len(dfx.PRESETS),
              "cave_identical_to_stairwell": True,
              "source": str(SOURCE), "normalization": "0 dBFS sample peak after effect",
              "Reach source": reach.REACH_SOURCE_URL, "presets": results}
    MANIFEST.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"MANIFEST {MANIFEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
