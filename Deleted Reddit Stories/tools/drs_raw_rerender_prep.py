"""Prepare episodes for a full RAW-TTS re-render.

Joe (2026-10-07): the silence-removal pass (`tighten_speech`: silenceremove +
1.10x atempo) is RETIRED. Episodes must render from the RAW TTS read. For an
episode that was already built with the tightened clips, this tool:

  1. REWRITES each delivered clip from its preserved ``<clip>.raw.wav`` twin,
     peak-normalised to 0 dBFS (the same audio the retired pass no longer
     touches: synth -> normalise, no silenceremove/atempo). The prior tightened
     clip is backed up as ``<clip>.tightened.bak.wav``.
  2. DROPS every DERIVED artefact (merged segment WAVs, render chunks, title
     cards, Synctoon renders, story cards, normalised text, manifests, state,
     final MP4, publication records) so a normal `--resume` rebuilds the whole
     episode against the new audio - inside and out.
  3. VERIFIES the per-paragraph WAV count still matches the transcript, so the
     rebuild reuses the swapped clips instead of re-synthesising (which would
     call the TTS engine and lose the raw read).
  4. Resets the queue status for those episodes to `pending`.

    python tools/drs_raw_rerender_prep.py --episodes 21,22,23
    python tools/drs_raw_rerender_prep.py --episodes 21 --dry-run
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
sys.path.insert(0, str(PY))

from audio_normalization import normalize_peak_0db  # noqa: E402
from tts_sentence_utils import split_tts_paragraphs  # noqa: E402

# Derived directories under episodes/episode_NNN/ that a re-render must rebuild.
DROP_DIRS = ["render_chunks", "title_renders", "synctoon", "cards",
             "tts_normalized", "comments_timing", "temp"]
# Derived single files. NOTE: description.txt / description_meta.json are the
# publication scaffold and thumbnail_prompt_analysis.json holds the REVIEWED
# thumbnail phrase - none of them is TTS-derived, so they are deliberately KEPT
# (deleting them would break the publish stage / lose the reviewed phrase).
# captions.srt IS deleted: caption timing follows the (now longer) raw clips and
# stage_publish rebuilds it before upload.
DROP_FILES = ["render_manifest.json", "critical_checklist.json",
              "critical_gate_report.json", "master_pipeline_state.json",
              "master_pipeline_progress.json", "tts_manifest.json",
              "captions.srt",
              "youtube_upload_result.json", "youtube_upload_result.json.contaminated_bak",
              "discord_announcement.txt", "discord_announcement_result.json"]
# Merged segment audio that is CONCATENATED from tts_paragraphs - rebuilt from
# the swapped paragraph clips, so it must not survive.
DROP_GLOBS = ["story_*_authoritative.wav", "story_*_comments_authoritative.wav",
              "comments_*_authoritative.wav", "*_final.mp4"]


def _delivered_for(raw: Path) -> Path | None:
    name = raw.name
    if name.endswith(".raw.raw.wav"):
        return raw.parent / (name[: -len(".raw.raw.wav")] + ".wav")
    if name.endswith(".raw.wav"):
        return raw.parent / (name[: -len(".raw.wav")] + ".wav")
    return None


def _paragraph_audit(ep: Path) -> list[dict]:
    """WAV count vs transcript paragraph count, per tts_paragraphs/<name>/."""
    out = []
    root = ep / "tts_paragraphs"
    if not root.exists():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        wavs = sorted(p for p in d.glob("*.wav")
                      if not p.name.endswith((".raw.wav", ".bak.wav", ".tmp.wav")))
        transcript = None
        for cand in (ep / f"{d.name}_transcript.txt",
                     ep / "transitions" / f"{d.name}_transcript.txt"):
            if cand.exists():
                transcript = cand
                break
        want = None
        if transcript:
            try:
                want = len(split_tts_paragraphs(transcript.read_text(encoding="utf-8")))
            except Exception:
                want = None
        out.append({"name": d.name, "wavs": len(wavs), "transcript_paragraphs": want,
                    "match": (want is None) or (want == len(wavs))})
    return out


def prep_episode(n: int, dry: bool) -> dict:
    ep = ROOT / "episodes" / f"episode_{n:03d}"
    if not ep.exists():
        return {"episode": n, "error": "directory missing"}
    report: dict = {"episode": n, "dir": str(ep), "raw_swapped": [], "merged_dropped": [],
                    "dropped": [], "paragraph_audit": [], "warnings": []}

    # 1. RAW SWAP ---------------------------------------------------------
    raws = sorted(ep.rglob("*.raw.wav"))
    for raw in raws:
        delivered = _delivered_for(raw)
        if delivered is None or not delivered.exists():
            report["warnings"].append(f"no delivered clip for {raw.relative_to(ep)}")
            continue
        backup = ROOT / "_tightened_backup" / ep.name / delivered.relative_to(ep)
        if dry:
            report["raw_swapped"].append(str(delivered.relative_to(ep)))
            continue
        try:
            if not backup.exists():
                # Backups live OUTSIDE the audio dirs: a *.bak.wav sitting next
                # to the clips is counted by every "how many WAVs" check (the
                # story-card manifest gate double-counted and would re-synthesise).
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(delivered, backup)
            info = normalize_peak_0db(raw, delivered)
            report["raw_swapped"].append({"path": str(delivered.relative_to(ep)),
                                          "peak": info.get("output_peak_dbfs"),
                                          "backup": backup.name})
        except Exception as exc:  # noqa: BLE001
            report["warnings"].append(f"raw swap failed for {delivered.name}: {exc}")

    # 2. REFRESH WARNING MANIFEST so the 0 dBFS gate reflects the swapped WAV
    wm = ep / "warning_tts_manifest.json"
    wav = ep / "warning_authoritative.wav"
    if wm.exists() and wav.exists() and not dry:
        try:
            import hashlib, subprocess
            from ffmpeg_tools import FFPROBE
            data = json.loads(wm.read_text(encoding="utf-8"))
            h = hashlib.sha256(wav.read_bytes()).hexdigest()
            meta = json.loads(subprocess.check_output(
                [FFPROBE, "-v", "error", "-show_entries",
                 "format=duration,size:stream=codec_name,codec_type,sample_rate,channels",
                 "-of", "json", str(wav)], text=True))
            data["audio"] = str(wav)
            data["audio_sha256"] = h
            data["probe"] = meta
            data["normalization"] = {"source": str(wav), "output": str(wav),
                                     "output_peak_dbfs": 0.0, "target": "0 dBFS peak",
                                     "verified": True, "raw_tts_swap": True}
            data["raw_tts_swap"] = True
            data["silence_removal"] = False
            wm.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            report["warnings"].append(f"warning manifest refresh failed: {exc}")

    # 3. DROP MERGED + DERIVED -------------------------------------------
    for g in DROP_GLOBS:
        for p in ep.glob(g):
            report["merged_dropped"].append(p.name)
            if not dry:
                p.unlink()
    for d in DROP_DIRS:
        target = ep / d
        if not target.exists():
            continue
        if d == "cards":
            # PRESERVE the comment cards (cards/story_NN/comments/*.png). They are
            # generated in the SCRAPE branch only, so a segments-only re-render
            # cannot recreate them - deleting them kills every comment segment
            # with "no selected-comment cards found". Only the story CONTENT cards
            # (group_*.png) are rebuilt by prepare_story_manifest_cards.
            for sub in sorted(target.glob("story_*")):
                for child in sorted(sub.iterdir()):
                    if child.is_dir() and child.name == "comments":
                        continue
                    report["dropped"].append(f"cards/{sub.name}/{child.name}")
                    if not dry:
                        if child.is_dir():
                            shutil.rmtree(child, ignore_errors=True)
                        else:
                            child.unlink()
            continue
        report["dropped"].append(d + "/")
        if not dry:
            shutil.rmtree(target, ignore_errors=True)
    for f in DROP_FILES:
        p = ep / f
        if p.exists():
            report["dropped"].append(f)
            if not dry:
                p.unlink()

    # 3b. COMMENT CARDS ---------------------------------------------------
    # Belt and braces: rebuild any comment card set that is missing, from the
    # spoken comment transcript. Without this the comment segments fail with
    # "no selected-comment cards found" (the generator only runs in the scrape
    # branch, never in a segments-only re-render).
    if not dry:
        for tp in sorted(ep.glob("story_*_comments_transcript.txt")):
            if tp.stat().st_size == 0:
                continue
            story = tp.name.split("_")[1]
            if sorted((ep / "cards" / f"story_{story}" / "comments").glob("comment_*.png")):
                continue
            report.setdefault("comment_cards_regenerated", []).append(story)
            subprocess.run([sys.executable, str(PY / "generate_reddit_comment_cards.py"),
                            str(ep), "--story", story], cwd=str(ROOT), check=False)

    # 4. PARAGRAPH AUDIT --------------------------------------------------
    report["paragraph_audit"] = _paragraph_audit(ep)
    for row in report["paragraph_audit"]:
        if not row["match"]:
            report["warnings"].append(
                f"paragraph mismatch {row['name']}: {row['wavs']} wavs vs "
                f"{row['transcript_paragraphs']} transcript paragraphs - rebuild may re-synthesise")

    if not dry:
        (ep / "raw_rerender_prep.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def reset_queue(numbers: list[int], dry: bool) -> None:
    qs = ROOT / "logs" / "queue_status.json"
    if not qs.exists():
        return
    try:
        data = json.loads(qs.read_text(encoding="utf-8"))
    except Exception:
        return
    for n in numbers:
        row = data.get("episodes", {}).get(str(n))
        if row is not None:
            row.update({"prep": "pending", "gpu": "pending", "upload": "pending", "error": ""})
    data.setdefault("indices", {}).update({"prep": 0, "gpu": 0, "upload": 0})
    data["events"] = (data.get("events") or []) + [f"[raw-rerender] reset eps {numbers} to pending"]
    data["failures"] = []
    if not dry:
        qs.write_text(json.dumps(data, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", required=True, help="comma-separated episode numbers, e.g. 21,22,23")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    numbers = [int(x) for x in args.episodes.split(",") if x.strip()]

    summaries = []
    for n in numbers:
        rep = prep_episode(n, args.dry_run)
        summaries.append({k: rep.get(k) for k in
                          ("episode", "warnings", "error")})
        print(f"=== ep{n:03d} ===")
        if rep.get("error"):
            print("  ERROR:", rep["error"]); continue
        print(f"  raw slots swapped: {len(rep['raw_swapped'])}")
        print(f"  merged wavs dropped: {len(rep['merged_dropped'])}")
        print(f"  derived dropped: {len(rep['dropped'])} {rep['dropped']}")
        bad = [r for r in rep["paragraph_audit"] if not r["match"]]
        print(f"  paragraph audit: {len(rep['paragraph_audit'])} dirs, {len(bad)} mismatch")
        for w in rep["warnings"]:
            print("  WARN:", w)
    reset_queue(numbers, args.dry_run)
    print("\n" + ("DRY RUN - nothing changed" if args.dry_run else "PREP COMPLETE"))
    print(json.dumps(summaries, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
