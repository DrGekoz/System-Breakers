"""End-to-end AUDIO-ONLY smoke test on 2 paragraphs (no video).

Drives the exact production stages a new episode would use, in order:

  1. sound design plan   -> sound_design_planner.build_plan      (sound_design.json)
  2. sound stage         -> sfx_library.ensure + ambience normalisation (cached assets)
  3. story TTS + FX      -> master_episode_pipeline.ensure_segment_audio
                            (Higgs TTS TTS, author sound-direction stripping,
                             per-quote dialogue FX, cross-paragraph reverb tails)
  4. cue schedule + ASR  -> sfx_mix.cue_schedule + sfx_word_alignment
  5. sfx/ambience tracks -> sfx_mix.build_track + verify_track
  6. final audio mix     -> the renderer's own mix topology (voice split ->
                            sidechained one-shot + ambience buses -> amix ->
                            limiter), written as a WAV instead of an MP4.

Music is deliberately excluded: the music pass needs the episode's music bed /
selection plan, which a throwaway test episode has no business owning. Every
other layer of the final mix is present.

The planner LLM is replaced with the deterministic fallback for this test. It must not start or load either model; the audio smoke test exercises cached SFX and Higgs TTS delivery only.

Run:  python tools/audio_e2e_test.py
      python tools/audio_e2e_test.py --paragraphs 3 --keep
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "python"
for p in (str(PY), str(ROOT.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

import master_episode_pipeline as mep  # noqa: E402
import render_episode_chunked as rec  # noqa: E402  (duck constants live here)
import sfx_library  # noqa: E402
import sfx_mix  # noqa: E402
import sfx_word_alignment  # noqa: E402
import sound_design_planner as sdp  # noqa: E402

TEST_ROOT = ROOT / "temp" / "audio_e2e_test"
EPISODE = TEST_ROOT / "episode_audio_test"
OUT_WAV = TEST_ROOT / "audio_e2e_2paragraphs.wav"

STORY_TRANSCRIPT = """\
The storm had been sitting over the house for three days straight and it had not let up once. The power went out two nights ago and nobody had come to check on the place since. I pushed open the old wooden door and stepped into the front room, and the smell of damp plaster hit me before my eyes had even adjusted to the dark. Rain hammered the roof in long, slow waves. "Hello?" I called into the room, but the only answer was water ticking somewhere behind the walls. The hall smelled of rust, damp plaster and something older underneath. I stood there a moment longer, listening for footsteps that never came, and told myself it was only the house settling.

I walked down the hallway toward the back office, and the floorboards creaked under every step I took. Somewhere in the kitchen a tap was dripping in a slow, patient rhythm that I could not tune out. My phone rang once behind me, then stopped. I sat down in the chair and it scraped hard across the boards. "Who's there?" I whispered, and the rain just kept falling on the roof above me.
"""


def _run(cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True,
                          capture_output=True, text=True, **kw)


def _duration(path: Path) -> float:
    r = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
              "-of", "default=nw=1:nk=1", str(path)])
    return float(r.stdout.strip())


def _voice_of(path: Path) -> dict:
    r = _run([FFPROBE, "-v", "error", "-show_entries",
              "stream=codec_name,sample_rate,channels,bit_rate",
              "-of", "json", str(path)])
    st = json.loads(r.stdout)["streams"][0]
    return {"codec": st.get("codec_name"), "sample_rate": int(st.get("sample_rate", 0)),
            "channels": int(st.get("channels", 0)),
            "bit_rate": int(st.get("bit_rate") or 0)}


def _loudness(path: Path) -> dict:
    """EBU R128 integrated loudness + true peak of the finished mix."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path),
                        "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    tail = r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1]
    try:
        data = json.loads(tail)
    except Exception:
        return {}
    return {"input_i_lufs": float(data.get("input_i", "nan")),
            "input_tp_dbtp": float(data.get("input_tp", "nan")),
            "input_lra": float(data.get("input_lra", "nan"))}


def build_plan(ep: Path) -> dict:
    """Production plan build, pinned to the deterministic fallback."""
    print("[1/6] sound design plan (deterministic fallback - no LLM boot)", flush=True)
    original = sdp._llm_story_plan

    def _offline(*_a, **_kw):
        raise RuntimeError("LLM skipped: audio E2E test runs the deterministic planner")

    sdp._llm_story_plan = _offline
    try:
        plan = sdp.build_plan(ep, force=True)
    finally:
        sdp._llm_story_plan = original
    plan = sdp.load_plan(ep) or plan
    req = int((plan.get("generator") or {}).get("prompt_version") or 0)
    if req != sdp.PROMPT_VERSION:
        raise RuntimeError(f"plan prompt_version {req} != code {sdp.PROMPT_VERSION}")
    return plan


def run_sound_stage(ep: Path, plan: dict) -> dict:
    print("[2/6] sound stage: resolve every cue through the SFX cache", flush=True)
    cues = sfx_mix.collect_cues(plan)
    for cue in cues:
        hit = sfx_library.find(cue["prompt"], cue["kind"], cue["seconds"])
        extra = (f"  repeat every {cue['repeat_s']:g}s"
                 if cue.get("repeat_s") else "")
        print(f"      {'HIT ' if hit else 'MISS'} {cue['kind']:8s} "
              f"{cue['prompt']!r} {cue['seconds']:.1f}s{extra}", flush=True)
    # The real production path: cache-first, AudioGen for misses (it stops
    # Higgs TTS, generates, and restarts Higgs TTS). Nothing is faked here.
    results = sfx_library.ensure(cues, tag=ep.name)
    failed = [r for r in results if r.get("error") or not r.get("path")]
    if failed:
        raise RuntimeError(f"sound stage failed: {failed}")
    generated = [r for r in results if not r.get("cached")]
    normalisation = (sfx_mix.normalize_ambience_cache()
                     if any(c["kind"] == "ambience" for c in cues) else None)
    summary = {"cues": len(cues), "cache_hits": len(results) - len(generated),
               "generated": len(generated),
               "generated_prompts": [r["prompt"] for r in generated],
               "ambience_normalisation": normalisation}
    print(f"      {summary['cache_hits']} cached, {summary['generated']} generated",
          flush=True)
    return {"summary": summary, "cues": cues}


def run_tts(ep: Path) -> tuple[Path, float]:
    print("[3/6] story TTS + dialogue FX + reverb tails (Higgs TTS)", flush=True)
    transcript = ep / "story_01_transcript.txt"
    audio = ep / "story_01_authoritative.wav"
    t0 = time.time()
    ok = mep.ensure_segment_audio(ep, {"name": "story_01", "transcript": str(transcript),
                                      "audio": str(audio)})
    if not ok or not audio.exists():
        raise RuntimeError("story TTS did not produce the merged authoritative WAV")
    dur = _duration(audio)
    print(f"      {audio.name}: {dur:.2f}s in {time.time() - t0:.1f}s", flush=True)
    return audio, dur


def build_cue_timeline(ep: Path, plan: dict) -> dict:
    print("[4/6] cue schedule + fresh ASR word timings", flush=True)
    para_dir = ep / "tts_paragraphs" / "story_01"
    wavs = sorted(para_dir.glob("[0-9][0-9][0-9][0-9].wav"))
    if not wavs:
        raise RuntimeError(f"no per-paragraph WAVs under {para_dir}")

    items, cursor = [], 0.0
    for wav in wavs:
        dur = _duration(wav)
        items.append({"kind": "story_card", "story": 1, "para": int(wav.stem),
                      "audio": str(wav.resolve()), "start": cursor,
                      "duration": dur, "word_timings": []})
        cursor += dur
    total = cursor

    wanted = {(1, int(cue.get("para") or 0))
              for cue in (plan["stories"]["1"].get("sfx") or [])
              if cue.get("anchor_mode") != "paragraph_start"}
    align_paths = [Path(i["audio"]) for i in items if (1, i["para"]) in wanted]
    if align_paths:
        timings = sfx_word_alignment.align_audio_files(
            align_paths, ep / "render_chunks" / "sfx_word_alignment")
        for item in items:
            item["word_timings"] = timings.get(str(Path(item["audio"]).resolve()), [])

    problems: list = []
    cues = sfx_mix.cue_schedule(plan, items, problems_out=problems)
    skipped = [p for p in problems if p.get("kind") == "action_anchor_skipped"]
    fatal = [p for p in problems if p.get("kind") in ("cache_miss", "anchor_missing",
                                                      "no_paragraph", "too_short")]
    if fatal:
        raise RuntimeError(f"cue problems: {json.dumps(fatal[:6], indent=2)}")
    work = ep / "render_chunks"
    work.mkdir(parents=True, exist_ok=True)
    sfx_mix.write_schedule(work / "sfx_schedule.json", cues, total, skipped=skipped)
    for cue in cues:
        print(f"      {cue['type']:8s} @ {cue['start_s']:7.2f}s  {cue['prompt']!r}"
              + (f"  anchor={cue.get('anchor')!r}@{cue.get('anchor_word_time_s')}s"
                 if cue["type"] == "sfx" else ""), flush=True)
    if skipped:
        for p in skipped:
            print(f"      SKIP     {p.get('prompt')!r}: {p.get('detail')}", flush=True)
    return {"items": items, "total_s": total, "cues": cues, "problems": problems,
            "skipped": skipped}


def build_tracks(ep: Path, timeline: dict) -> dict:
    print("[5/6] one-shot + ambience tracks, then verify each cue is audible", flush=True)
    work = ep / "render_chunks"
    work.mkdir(parents=True, exist_ok=True)
    shot = [c for c in timeline["cues"] if c["type"] == "sfx"]
    beds = [c for c in timeline["cues"] if c["type"] == "ambience"]
    sfx_track = sfx_mix.build_track(shot, timeline["total_s"], work / "sfx_track.wav")
    amb_track = sfx_mix.build_track(beds, timeline["total_s"], work / "ambience_track.wav")
    reports = []
    if sfx_track:
        reports.append(("one_shot", sfx_track, shot, sfx_mix.verify_track(sfx_track, shot)))
    if amb_track:
        reports.append(("ambience", amb_track, beds, sfx_mix.verify_track(amb_track, beds)))
    for name, path, cues, rep in reports:
        print(f"      {name}: {path.name} {_duration(path):.2f}s | "
              f"audible {len(rep.get('checked', []))}/{len(cues)}"
              + (f" | MISSING {rep.get('missing')}" if rep.get("missing") else ""),
              flush=True)
        if not rep.get("ok"):
            raise RuntimeError(f"{name} track failed verification: {rep.get('missing')}")
    evidence = {"ok": all(r[3].get("ok") for r in reports),
                "one_shot_track": str(sfx_track) if sfx_track else None,
                "ambience_track": str(amb_track) if amb_track else None,
                "checked": [x for r in reports for x in r[3].get("checked", [])],
                "missing": [x for r in reports for x in r[3].get("missing", [])],
                "levels_db": {"ambience": float(sfx_mix.AMBIENCE_DB),
                              "ambience_ducked": float(sfx_mix.AMBIENCE_DUCK_DB),
                              "one_shot": float(sfx_mix.SFX_DB)},
                "cues": len(timeline["cues"])}
    # Hit-point analysis: where did each placed hit actually land relative to
    # the word it belongs to? Read from the built track, so it covers the real
    # trim, gain, fades and delay that were applied.
    hits = None
    if sfx_track:
        hits = sfx_mix.analyse_hit_points(sfx_track, shot)
        hit_by_prompt = {h["prompt"]: h for h in hits["hits"] + hits["off_target"]}
        for cue in shot:
            h = hit_by_prompt.get(cue["prompt"]) or {}
            print(f"      hit  {cue['prompt'][:44]:44s} "
                  f"anchor={cue.get('anchor')!r} "
                  f"offset={h.get('hit_offset_ms')}ms "
                  f"lead_trim={cue.get('lead_trim_s')}s", flush=True)
        print(f"      hit-point analysis: {hits['checked']}/{len(shot)} within "
              f"{hits['tolerance_ms']}ms"
              + (f" | OFF TARGET {hits['off_target']}" if hits["off_target"] else ""),
              flush=True)
        evidence["hit_points"] = hits
        if not hits["ok"]:
            raise RuntimeError(f"hit-point analysis failed: {hits['off_target']}")
    (work / "sfx_evidence.json").write_text(
        json.dumps({**evidence, "problems": timeline["problems"]}, indent=2),
        encoding="utf-8")
    # Same artifact the production renderer writes: the APPLIED cue timeline
    # (trims, repeats, levels) rather than the pre-build plan.
    sfx_mix.write_schedule(work / "sfx_schedule.json", shot, timeline["total_s"],
                           skipped=[p for p in timeline["problems"]
                                    if p.get("kind") == "action_anchor_skipped"])
    return {"evidence": evidence, "sfx_track": sfx_track, "ambience_track": amb_track,
            "hit_points": hits}


def final_mix(voice: Path, tracks: dict, dest: Path) -> Path:
    """The renderer's mix topology, audio-only (no music input).

    The voice is split once per consumer - one sidechain key per ducked bus plus
    the dry branch. Only the keys that actually exist are created: an unused
    `asplit` output makes FFmpeg fail the whole graph with EINVAL ("Filter
    'asplit' has output 0 (mc) unconnected"), which is exactly what happened
    before music was excluded here.
    """
    print("[6/6] final mix: voice + sidechained one-shot + sidechained ambience", flush=True)
    inputs = ["-i", str(voice)]
    # The dry voice branch is an amix input like every other bus (the renderer
    # carries it as "[am]" alongside the music/one-shot/ambience branches), so
    # it must be listed in mix_labels as well as produced by the split.
    parts, mix_labels, keys, next_input = [], ["[am]"], [], 1

    if tracks["sfx_track"]:
        inputs += ["-i", str(tracks["sfx_track"])]
        keys.append("[sc]")
        parts.append(
            f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:"
            f"channel_layouts=stereo[sfx0];"
            f"[sfx0][sc]sidechaincompress=threshold={rec.SFX_DUCK_THRESHOLD}:"
            f"ratio={rec.SFX_DUCK_RATIO}:attack={rec.SFX_DUCK_ATTACK}:"
            f"release={rec.SFX_DUCK_RELEASE}:level_sc=1:link=maximum[sfx]")
        mix_labels.append("[sfx]")
        next_input += 1
    if tracks["ambience_track"]:
        inputs += ["-i", str(tracks["ambience_track"])]
        keys.append("[ac]")
        parts.append(
            f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:"
            f"channel_layouts=stereo[amb0];"
            f"[amb0][ac]sidechaincompress=threshold={rec.AMBIENCE_DUCK_THRESHOLD}:"
            f"ratio={rec.AMBIENCE_DUCK_RATIO}:attack={rec.AMBIENCE_DUCK_ATTACK}:"
            f"release={rec.AMBIENCE_DUCK_RELEASE}:level_sc=1:link=maximum[amb]")
        mix_labels.append("[amb]")

    split_labels = "".join(keys + ["[am]"])
    parts.insert(0, f"[0:a]asplit={len(keys) + 1}{split_labels}")
    weights = " ".join(["0.5"] * len(mix_labels))
    parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:"
                 f"dropout_transition=5:weights={weights}:normalize=0,"
                 "alimiter=limit=0dB[a]")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run([FFMPEG, "-y", "-v", "error", *inputs, "-filter_complex", ";".join(parts),
          "-map", "[a]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(dest)])
    if not dest.exists() or dest.stat().st_size < 20000:
        raise RuntimeError(f"final mix not written: {dest}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="2-paragraph audio-only E2E test")
    ap.add_argument("--clean", action="store_true",
                    help="wipe the previous run directory first (best-effort; a "
                         "locked file never aborts the run)")
    ap.add_argument("--episode", default=str(EPISODE))
    ap.add_argument("--paragraphs", type=int, default=2)
    args = ap.parse_args()

    episode = Path(args.episode).resolve()
    if "episodes" in episode.parts:
        raise SystemExit("refusing to write inside the real episodes/ tree")
    if args.clean and TEST_ROOT.exists():
        # Windows can still hold handles from the previous run's ffmpeg/whisper
        # processes; a failed wipe must not stop the test (every stage rewrites
        # its own artefacts, and TTS resumes from what is valid on disk).
        shutil.rmtree(TEST_ROOT, ignore_errors=True)
    episode.mkdir(parents=True, exist_ok=True)

    paragraphs = [p for p in STORY_TRANSCRIPT.strip().split("\n\n") if p.strip()]
    if args.paragraphs != len(paragraphs):
        paragraphs = paragraphs[: args.paragraphs]
    text = "\n\n".join(paragraphs) + "\n"
    (episode / "story_01_transcript.txt").write_text(text, encoding="utf-8")
    (episode / "story_01.json").write_text(
        json.dumps({"title": "The Rain Kept Falling", "source": "audio_e2e_test"},
                   indent=2), encoding="utf-8")

    print(f"episode under test : {episode}")
    print(f"paragraphs         : {len(paragraphs)}")
    for i, p in enumerate(paragraphs, 1):
        print(f"  [{i}] {p}")
    print(flush=True)

    started = time.time()
    plan = build_plan(episode)
    stage = run_sound_stage(episode, plan)
    voice, voice_dur = run_tts(episode)
    timeline = build_cue_timeline(episode, plan)
    tracks = build_tracks(episode, timeline)
    out = final_mix(voice, tracks, OUT_WAV)

    dur = _duration(out)
    stream = _voice_of(out)
    loud = _loudness(out)
    bank = (plan["stories"]["1"].get("dialogue_fx") or [])
    report = {
        "test": "audio_e2e_2paragraphs",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "episode_dir": str(episode),
        "output_wav": str(out),
        "paragraphs": len(paragraphs),
        "voice_track": str(voice),
        "voice_duration_s": round(voice_dur, 3),
        "mix_duration_s": round(dur, 3),
        "stream": stream,
        "loudness": loud,
        "sound_stage": stage["summary"],
        "cue_count": len(timeline["cues"]),
        "cues": [{k: c.get(k) for k in ("type", "prompt", "start_s", "end_s",
                                        "anchor", "anchor_word_time_s", "level_db")}
                 for c in timeline["cues"]],
        "skipped_action_cues": timeline["skipped"],
        "dialogue_fx": [{"para": d.get("para"), "quote_index": d.get("quote_index"),
                         "preset": d.get("preset"),
                         "location_resolution": d.get("location_resolution")}
                        for d in bank],
        "detected_actions_including_capped": [
            {"para": a["para"], "rule": a["rule"], "anchor": a["anchor"],
             "prompt": a["prompt"]} for a in sdp.detect_story_actions(paragraphs)],
        "layers_present": {
            "dry_narration": True,
            "dialogue_fx_quoted_only": bool(bank),
            "one_shot_sfx_track": bool(tracks["sfx_track"]),
            "ambience_loop_track": bool(tracks["ambience_track"]),
            "music": False,
        },
        "sfx_evidence": tracks["evidence"],
        "total_seconds": round(time.time() - started, 1),
    }
    (TEST_ROOT / "audio_e2e_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")

    print()
    print("=" * 72)
    print(f"OUTPUT AUDIO : {out}")
    print(f"report json  : {TEST_ROOT / 'audio_e2e_report.json'}")
    print(f"duration     : {dur:.2f}s   stream: {stream['codec']} "
          f"{stream['sample_rate']}Hz {stream['channels']}ch")
    if loud:
        print(f"loudness     : {loud.get('input_i_lufs'):.2f} LUFS, "
              f"{loud.get('input_tp_dbtp'):.2f} dBTP")
    print(f"layers       : narration + {len(bank)} dialogue FX + "
          f"{len([c for c in timeline['cues'] if c['type'] == 'sfx'])} one-shot SFX + "
          f"{len([c for c in timeline['cues'] if c['type'] == 'ambience'])} ambience bed(s)")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
