"""Narrative transcript preparation and style-manifest-driven Higgs rendering.

This module has a text-only mode that materializes intro/outro/transition and
personal-thought transcripts before Gemma plans styles. Actual TTS is fail-closed
on a fresh exact-sentence style manifest, uses the default Higgs request at CFG
3.5 with no accent or identity directions, and records normalized audio receipts.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

import tts_client
from tts_sentence_utils import normalize_tts_text, split_tts_paragraphs, split_tts_sentences

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

DEFAULT_WARNING = "Warning: This episode contains disturbing horror, graphic descriptions, and themes involving violence and death. Viewer discretion is advised."
DEFAULT_OUTRO = ("That's all the stories for this episode. Leave a like if you enjoyed them, "
                 "comment what you thought about these stories, and subscribe for more Deleted Reddit Stories. "
                 "If you'd like to support our work, please check the pinned comment! "
                 "Thanks for watching, and I'll see you in the next episode.")


def _write_text_if_changed(path: Path, text: str) -> None:
    path = Path(path)
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def ff_duration(path: Path) -> float:
    return float(subprocess.check_output([FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)
    ], text=True).strip())


def write_transcripts(ep: Path, cfg: dict, force: bool = False) -> list[dict]:
    """Persist narrative text, preserving transcript sources for verified prepared audio."""
    ep = Path(ep)
    from narrative_tts_reuse import validate_prepared_narrative_tts
    records = []
    items = [("intro", cfg.get("intro", "")), ("outro", cfg.get("outro", ""))]
    thoughts = cfg.get("personal_thoughts", cfg.get("personal_thought"))
    if isinstance(thoughts, str) and thoughts.strip():
        items.append(("personal_thought_01", thoughts))
    elif isinstance(thoughts, list):
        for index, value in enumerate(thoughts, 1):
            if str(value).strip():
                items.append((f"personal_thought_{index:02d}", str(value)))
    for stem, text in items:
        text = str(text or "").strip()
        if not text:
            continue
        transcript = ep / f"{stem}_transcript.txt"
        audio = ep / f"{stem}_authoritative.wav"
        if transcript.is_file() and not force:
            ready, _ = validate_prepared_narrative_tts(ep, stem, transcript, audio)
            if ready:
                text = transcript.read_text(encoding="utf-8").strip()
                if os.environ.get("DRS_VERBOSE_NARRATIVE_JSON", "0").casefold() in {"1", "true", "yes", "on"}:
                    print(f"[NARRATIVE] retaining receipt-verified source transcript for {stem}", flush=True)
        _write_text_if_changed(transcript, text)
        spoken, _ = normalize_tts_text(text)
        spoken_path = transcript.with_name(transcript.stem + "_spoken.txt")
        if not spoken_path.is_file() or force:
            _write_text_if_changed(spoken_path, spoken)
        records.append({"name": stem, "text": text, "transcript": transcript,
                        "spoken": spoken_path})
    transitions = []
    trans_dir = ep / "transitions"
    trans_dir.mkdir(exist_ok=True)
    for index, item in enumerate(cfg.get("transitions", []), 1):
        text = str(item if isinstance(item, str) else item.get("text", "")).strip()
        if not text:
            continue
        stem = f"transition_{index:02d}"
        transcript = trans_dir / f"{stem}_transcript.txt"
        audio = trans_dir / f"{stem}_authoritative.wav"
        if transcript.is_file() and not force:
            ready, _ = validate_prepared_narrative_tts(ep, stem, transcript, audio)
            if ready:
                text = transcript.read_text(encoding="utf-8").strip()
                if os.environ.get("DRS_VERBOSE_NARRATIVE_JSON", "0").casefold() in {"1", "true", "yes", "on"}:
                    print(f"[NARRATIVE] retaining receipt-verified source transcript for {stem}", flush=True)
        _write_text_if_changed(transcript, text)
        spoken, _ = normalize_tts_text(text)
        spoken_path = transcript.with_name(transcript.stem + "_spoken.txt")
        if not spoken_path.is_file() or force:
            _write_text_if_changed(spoken_path, spoken)
        transitions.append({"name": stem, "text": text, "transcript": transcript,
                            "spoken": spoken_path})
    return records + transitions


def tts(stem: str, text: str, transcript: Path, output: Path, voice: Path, force: bool) -> None:
    """Render a complete narrative segment from its validated sentence plan."""
    from tts_style_stage import verify_manifest, paragraphs_for, sdp
    from narrative_tts_reuse import validate_prepared_narrative_tts
    import master_episode_pipeline as master

    _write_text_if_changed(transcript, text.strip())
    spoken_path = transcript.with_name(transcript.stem + "_spoken.txt")
    ep = transcript.parent.parent if transcript.parent.name == "transitions" else transcript.parent
    if not force:
        reusable, reason = validate_prepared_narrative_tts(ep, stem, transcript, output)
        if reusable:
            if os.environ.get("DRS_VERBOSE_NARRATIVE_JSON", "0").casefold() in {"1", "true", "yes", "on"}:
                print(f"[NARRATIVE TTS] reuse prepared {stem}; checksum/text/profile receipts verified", flush=True)
            return
        print(f"[NARRATIVE TTS] {stem} needs preparation: {reason}", flush=True)
    verify_manifest(ep)
    manifest = json.loads((ep / "tts_style_manifest.json").read_text(encoding="utf-8"))
    style_rows = {int(row["paragraph_index"]): row for row in manifest.get("records", [])
                  if row.get("segment") == stem}
    paragraphs = [(index, paragraph) for index, paragraph in enumerate(
        paragraphs_for(ep, stem, transcript, sdp.load_plan(ep), cache_only=True), 1) if paragraph]
    if not paragraphs:
        raise RuntimeError(f"no spoken paragraphs remain for styled segment {stem}")
    if set(style_rows) != {index for index, _ in paragraphs}:
        raise RuntimeError(f"sentence-style manifest does not exactly cover {stem} paragraphs")
    for index, paragraph in paragraphs:
        record = style_rows[index]
        if record.get("paragraph_sha256") != hashlib.sha256(paragraph.encode("utf-8")).hexdigest():
            raise RuntimeError(f"stale sentence-style paragraph for {stem} paragraph {index}")
        if [row.get("text") for row in record.get("sentences", [])] != split_tts_sentences(paragraph):
            raise RuntimeError(f"sentence-style text mismatch for {stem} paragraph {index}")
    spoken = "\n\n".join(paragraph for _, paragraph in paragraphs)
    _write_text_if_changed(spoken_path, spoken)

    fingerprint, _, profile = master.tts_style_segment_fingerprint(ep, stem, voice)
    cache_manifest = output.with_suffix(".tts.json")
    receipt_path = ep / "tts_style_receipts" / f"{stem}.json"
    if output.exists() and output.stat().st_size > 10000 and not force:
        try:
            prior = json.loads(cache_manifest.read_text(encoding="utf-8"))
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            normalization = prior.get("normalization") or {}
            receipt_norm = receipt.get("normalization") or {}
            if (prior.get("fingerprint") == fingerprint
                    and receipt.get("fingerprint") == fingerprint
                    and receipt.get("audio_sha256") == hashlib.sha256(output.read_bytes()).hexdigest()
                    and normalization.get("verified") is True
                    and receipt_norm.get("verified") is True
                    and abs(float(normalization.get("output_peak_dbfs", -999))) <= 0.1):
                tts_client.verify_clip(spoken, output)
                return
        except Exception:
            pass

    paragraph_dir = output.parent / f"{output.stem}_styled_paragraphs"
    paragraph_dir.mkdir(parents=True, exist_ok=True)
    paragraph_wavs = []
    for index, paragraph in paragraphs:
        wav = paragraph_dir / f"p{index:04d}.wav"
        master._synthesize_styled_paragraph(
            paragraph, wav, voice=voice, emotion_style=None,
            sentence_rows=style_rows[index].get("sentences") or [],
            timeout=900, force=force, episode_dir=ep, segment=stem,
            paragraph_index=index)
        paragraph_wavs.append(wav)
    sequence = []
    if len(paragraph_wavs) > 1:
        gap = paragraph_dir / "paragraph_gap_240ms.wav"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
                        "anullsrc=r=24000:cl=mono", "-t", "0.24", "-c:a", "pcm_s16le", str(gap)],
                       check=True, capture_output=True, text=True)
        for index, wav in enumerate(paragraph_wavs):
            if index:
                sequence.append(gap)
            sequence.append(wav)
    else:
        sequence = paragraph_wavs
    listing = paragraph_dir / "concat.txt"
    listing.write_text("\n".join("file '" + str(path).replace("'", "'\\''") + "'"
                                  for path in sequence), encoding="utf-8")
    raw = output.with_name(output.stem + ".styled_raw.wav")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-ar", "48000", "-ac", "1",
                    "-c:a", "pcm_s16le", str(raw)],
                   check=True, capture_output=True, text=True, timeout=900)
    from audio_normalization import normalize_peak_0db
    normalization = normalize_peak_0db(raw, output)
    raw.unlink(missing_ok=True)
    if not normalization.get("verified") or abs(float(normalization.get("output_peak_dbfs", -999))) > 0.1:
        raise RuntimeError(f"narrative TTS failed verified 0 dBFS peak normalization: {output}")
    tts_client.verify_clip(spoken, output)
    master.write_tts_style_segment_receipt(ep, stem, output, normalization, voice)
    # Paragraph synthesis records sentence-cache fingerprints in the style
    # manifest. Recompute only after those rows are finalized so the TTS and
    # style receipts bind to the same canonical prepared-style fingerprint.
    fingerprint, _, profile = master.tts_style_segment_fingerprint(ep, stem, voice)
    cache_manifest.write_text(json.dumps({
        "fingerprint": fingerprint,
        "text_sha256": hashlib.sha256(spoken.encode("utf-8")).hexdigest(),
        "voice": str(voice.resolve()), "normalization": normalization,
        "tts_profile": profile,
    }, indent=2, ensure_ascii=False), encoding="utf-8")


def load_config(ep: Path, config: Path | None) -> dict:
    path = config or (ep / "narrative_config.json")
    if path and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    stories = []
    for p in sorted(ep.glob("story_*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            stories.append(d.get("title", "").strip())
        except Exception:
            pass
    intro = (f"These are {len(stories)} connected Reddit horror stories from the same author. "
             "The updates grow darker with every new message. This is Deleted Reddit Stories.")
    return {"intro": intro, "outro": DEFAULT_OUTRO,
            "transitions": []}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--force-tts", action="store_true")
    ap.add_argument("--text-only", action="store_true",
                    help="write exact transcript/spoken files for style planning; never start Higgs")
    args = ap.parse_args(argv)
    ep = args.episode.resolve()
    cfg = load_config(ep, args.config)
    # The canonical recommendation was selected and verified during packaging;
    # preserve that exact copy only for eligible Reddit episodes.
    fandom_episode = str(cfg.get("video_type") or cfg.get("content_mode") or "").casefold() == "creepypasta_fandom_wiki"
    if not fandom_episode:
        try:
            fandom_episode = json.loads((ep/"episode_kind.json").read_text(encoding="utf-8")).get("kind") == "creepypasta_fandom_wiki"
        except Exception:
            fandom_episode = False
    if not fandom_episode and not (ep/"youtube_upload_result.json").exists():
        rec=cfg.get("recommendation") or {}
        title=str(rec.get("title") or "").strip()
        url=str(rec.get("url") or "").strip()
        if title and url:
            cfg["outro"]=("Thank you for listening to these stories. If one stayed with you, please leave a like and tell me in the comments what you thought. "
                "If you would like more unsettling stories, subscribe and join us next time. And if you are in the mood for another strange collection, look for “"+title+".” "
                "That episode is linked in the pinned comment. Take care of yourself, be kind to one another, and I will see you in the next one.")
    # Persist the spoken intro/outro configuration and warning policy.
    # Pin the persisted narrative voice to the canonical clone so a stale config
    # can never make the intro/outro/transitions speak with another reference.
    cfg["voice"] = str(tts_client.CANONICAL_VOICE)
    config_path = ep / "narrative_config.json"
    config_text = json.dumps(cfg, indent=2, ensure_ascii=False)
    _write_text_if_changed(config_path, config_text)
    transcript_records = write_transcripts(ep, cfg, force=args.force_tts)
    if args.text_only:
        names = ", ".join(row["name"] for row in transcript_records) or "none"
        print(f"[TEXT ONLY] Narrative transcripts ready for style planning: {names}", flush=True)
        return
    voice = tts_client.assert_canonical_voice(cfg.get("voice") or tts_client.CANONICAL_VOICE).resolve()
    if not voice.exists():
        raise FileNotFoundError(voice)
    records = {}
    transition_records = []
    for item in transcript_records:
        stem = item["name"]
        transcript = Path(item["transcript"])
        text = item["text"]
        output_dir = ep / "transitions" if stem.startswith("transition_") else ep
        audio = output_dir / f"{stem}_authoritative.wav"
        tts(stem, text, transcript, audio, voice, args.force_tts)
        record = {"name": stem, "text": text,
                  "transcript": str(transcript.resolve()),
                  "spoken": str(Path(item["spoken"]).resolve()),
                  "audio": str(audio.resolve()), "duration": ff_duration(audio),
                  "tts_profile": {"delivery": "default", "cfg_scale": 3.5,
                                  "emotion": False, "sentence_style_manifest": True,
                                  "accent_or_dialect_instruction": False}}
        if stem.startswith("transition_"):
            transition_records.append(record)
        else:
            records[stem] = record
    records["transitions"] = transition_records
    _write_text_if_changed(ep / "narrative_assets.json", json.dumps(records, indent=2, ensure_ascii=False))
    if os.environ.get("DRS_VERBOSE_NARRATIVE_JSON", "0").casefold() in {"1", "true", "yes", "on"}:
        print(json.dumps(records, indent=2, ensure_ascii=False), flush=True)
    else:
        names = [str(row["name"]) for row in records.values() if isinstance(row, dict)]
        transition_count = len(transition_records)
        durations = [float(row.get("duration") or 0) for row in records.values() if isinstance(row, dict)]
        print(f"[NARRATIVE] assets verified: {len(names)} main + {transition_count} transitions; "
              f"{sum(durations):.1f}s audio total; manifest=narrative_assets.json", flush=True)


if __name__ == "__main__":
    main()
