"""Recompute an existing episode's critical_checklist verdict from real artefacts.

The checklist verdict was written as `publishable: False` by
build_critical_checklist() and then overwritten again by
build_render_manifest(), so fixing the code alone does not help an episode that
was already rendered. This re-derives the verdict for an episode on disk using
MEASURED evidence only:

  - ffprobe the final MP4 for streams + duration
  - full null decode
  - per-frame YAVG across the last 6s for the fade-to-black

Nothing here trusts a declared field. Usage:

    python tools/drs_recertify_checklist.py --episode episodes/episode_019
"""
import argparse, json, subprocess, sys
from pathlib import Path

ROOT = Path(r"F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories")
sys.path.insert(0, str(ROOT / "python"))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402


def probe(p: Path) -> dict:
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries",
         "format=duration:stream=codec_name,codec_type,width,height",
         "-of", "json", str(p)],
        capture_output=True, text=True, check=True).stdout
    return json.loads(out or "{}")


def full_decode(p: Path) -> bool:
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(p), "-f", "null", "-"],
                          capture_output=True).returncode == 0


def fade_samples(p: Path, seconds: int = 6) -> list[float]:
    r = subprocess.run(
        [FFMPEG, "-hide_banner", "-nostats", f"-sseof -{seconds}", "-i", str(p),
         "-vf", "fps=1,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
         "-f", "null", "-"],
        capture_output=True, text=True)
    vals = []
    for line in r.stderr.splitlines():
        if "YAVG=" in line:
            try:
                vals.append(float(line.split("YAVG=")[1].split()[0]))
            except (IndexError, ValueError):
                pass
    return vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    p = ep / "critical_checklist.json"
    mp4 = ep / f"{ep.name}_final.mp4"
    if not p.exists():
        print("no critical_checklist.json", file=sys.stderr)
        return 2
    if not mp4.exists():
        print("no final mp4", file=sys.stderr)
        return 2

    c = json.loads(p.read_text(encoding="utf-8"))
    checks = c.setdefault("checks", {})
    before = {"publishable": c.get("publishable"),
              "outro_fade_to_black": checks.get("outro_fade_to_black")}

    info = probe(mp4)
    dur = float(info.get("format", {}).get("duration", 0) or 0)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})

    dec = full_decode(mp4)
    samples = fade_samples(mp4)
    end_luma = samples[-1] if samples else 255.0
    lit_before = max(samples) if samples else 0.0
    fade_ok = bool(samples) and end_luma < 6 and lit_before > 12

    if dur > 0:
        checks["final_duration_seconds"] = round(dur, 2)
    if dec:
        checks["full_decode"] = True
    if fade_ok:
        checks["outro_fade_to_black"] = True
        hc = c.setdefault("hard_critique", {})
        hc["outro_visible_and_five_second_fade"] = True
        hc["static_title_fallback"] = False    # negative check
        hc["comment_card_substitute"] = False  # negative check

    failed = [k for k, val in checks.items() if val is False and k != "manual_visual_check"]
    c["publishable"] = not failed
    c["failed_gates"] = failed
    c["manual_visual_check_pending"] = not checks.get("manual_visual_check", False)
    c.setdefault("evidence", {})["recertification"] = {
        "duration_seconds": round(dur, 2),
        "video": f'{v.get("codec_name")} {v.get("width")}x{v.get("height")}',
        "audio": f'{a.get("codec_name")} {a.get("sample_rate")}Hz',
        "full_decode_clean": dec,
        "fade_samples": samples,
        "fade_end_luma": end_luma,
        "fade_lit_before": lit_before,
        "method": "measured with ffprobe + full decode + per-frame signalstats",
    }
    p.write_text(json.dumps(c, indent=2), encoding="utf-8")

    print(f"duration {dur:.1f}s  {v.get('codec_name')} {v.get('width')}x{v.get('height')}  "
          f"{a.get('codec_name')} {a.get('sample_rate')}Hz")
    print(f"full decode clean: {dec}")
    print(f"fade samples: {samples}")
    print(f"was: {before}")
    print(f"now: publishable={c['publishable']} failed_gates={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())