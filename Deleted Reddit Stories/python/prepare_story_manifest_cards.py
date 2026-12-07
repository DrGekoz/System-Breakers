"""Universal story-audio manifest and Reddit-card preparation.

Use this before final assembly for any Deleted Reddit Stories episode. It
consumes the episode's authoritative TTS blocks and never rewrites the source
story text. Each block's text is checked against its adjacent .txt file, then
card mappings are generated from the resulting manifest.

Since the Higgs TTS switch the story audio is built one *paragraph* per call
(master_episode_pipeline.paragraph_merged_tts -> tts_paragraphs/<name>/), so
each manifest part is one paragraph block. Episodes rendered before that switch
were chunked per sentence (tts_sentences/<name>/) and are still accepted, with
three sentences per card unit as before.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from tts_sentence_utils import split_tts_paragraphs, split_tts_sentences
import tts_client  # noqa: E402  (canonical Higgs TTS engine contract)

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE


def ff_duration(path: Path) -> float:
    return float(subprocess.check_output([FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)
    ], text=True).strip())


def tts_engine_runtime(ep: Path) -> dict:
    """Reuse persisted engine identity without probing a server during cache work."""
    for path, key in ((ep / "master_pipeline_state.json", "tts_engine"),
                      (ep / "tts_manifest.json", "tts_runtime")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            record = data.get(key) or {}
            if key == "tts_runtime":
                record = record.get("tts_engine") or {}
            if isinstance(record, dict) and record.get("engine"):
                return record
        except (OSError, ValueError, TypeError):
            pass
    import tts_client
    return {"reachable": None, "service": "Higgs TTS", "engine": "breeze-tts-2",
            "backend": None, "backend_ok": None, "endpoint": tts_client.TTS_ENDPOINT,
            "identity_source": "configured-local-fallback", "health_probe_performed": False}



def make_manifest(ep: Path) -> dict:
    story_files = sorted(ep.glob("story_*_transcript.txt"))
    if not story_files:
        raise FileNotFoundError(f"no story transcripts in {ep}")
    parts = []
    stories = {}
    for transcript in story_files:
        if "_comments_" in transcript.stem or transcript.stem.endswith("_comments_transcript"):
            continue
        try:
            story = int(transcript.stem.split("_")[1])
        except (IndexError, ValueError):
            continue
        stem = f"story_{story:02d}"
        text_all = transcript.read_text(encoding="utf-8")
        para_dir = ep / "tts_paragraphs" / stem
        # Higgs synthesises one call per paragraph
        # (master_episode_pipeline.paragraph_merged_tts -> tts_paragraphs/).
        # Episodes rendered before the Higgs switch were chunked per sentence
        # (tts_sentences/); both layouts are accepted so old episodes still
        # validate, but a new episode must resolve to the blocks its audio was
        # actually built from.
        if para_dir.is_dir() and sorted(para_dir.glob("*.wav")):
            chunk_kind = "paragraph"
            wav_dir = para_dir
            chunks = split_tts_paragraphs(text_all)
            # The SAME blocks, but without the pronunciation rewrite. This is the
            # text the cards render. split_tts_paragraphs() normalises internally,
            # so asking it for the spoken wording and putting that on a card is
            # what produced "Post from January twenty-third, two thousand and
            # eleven" on screen instead of the post's own "January 23rd, 2011".
            display_chunks = split_tts_paragraphs(text_all, spoken=False)
        else:
            chunk_kind = "sentence"
            wav_dir = ep / "tts_sentences" / stem
            chunks = split_tts_sentences(text_all)
            display_chunks = chunks
        # `*.raw.wav` is the preserved pre-pacing read that `tighten_speech()`
        # keeps beside each delivered clip for audit (DRS_TTS_KEEP_RAW=1). It is
        # NOT a second clip: a bare glob("*.wav") counts both, so a 37-paragraph
        # story reported "chunks=37 WAVs=74" and failed the whole episode at the
        # prepare stage. `*.bak.wav` / `*.tmp.wav` are migration/normalisation
        # scratch and are likewise not clips. Match delivered clips only.
        wavs = sorted(p for p in wav_dir.glob("*.wav")
                      if not p.name.endswith((".raw.wav", ".bak.wav", ".tmp.wav")))
        if len(chunks) != len(wavs):
            raise RuntimeError(f"{stem}: {chunk_kind} chunks={len(chunks)} WAVs={len(wavs)}")
        if len(display_chunks) != len(chunks):
            # A card must never lose its audio, so the spoken split wins if the
            # raw split disagrees on block count.
            print(f"[CARDS] {stem}: raw split yields {len(display_chunks)} blocks vs "
                  f"{len(chunks)} spoken - using the spoken wording for display", flush=True)
            display_chunks = chunks
        story_json = ep / f"{stem}.json"
        metadata = json.loads(story_json.read_text(encoding="utf-8")) if story_json.exists() else {}
        story_parts = []
        for index, (text, wav, shown) in enumerate(zip(chunks, wavs, display_chunks), 1):
            txt = wav.with_suffix(".txt")
            actual = txt.read_text(encoding="utf-8").strip() if txt.exists() else ""
            # What the viewer READS is the original story text; what the TTS
            # SPOKE is the rewritten sidecar. Keep both, never conflate them.
            #
            # The sidecar is authoritative for audio (it is what was actually
            # synthesised), but it is NOT what belongs on screen: the spoken text
            # has been through number/date expansion and the safety pass, so
            # ep15's first card rendered "Post from January twenty-third, two
            # thousand and eleven" instead of the post's actual "Post from
            # January 26th, 2011". Joe's rule: cards reproduce the source story
            # exactly, and only the TTS gets pronunciation rewrites.
            #
            # The transcript is used for the count (how the audio was cut) and
            # for the on-screen wording; the sidecar is used for the spoken
            # wording. A difference between them is expected, not an error -
            # ep15 previously died here after all 71 paragraphs of audio existed,
            # over a single swapped word.
            display = shown.strip() or actual or text.strip()
            spoken = actual or text.strip()
            if actual and actual != text.strip():
                print(f"[CARDS] {stem}: sentence {index} spoken text differs from the "
                      f"transcript (safety/expansion rewrite) - cards use the "
                      f"transcript, TTS used the sidecar", flush=True)
            part = {
                "kind": "story",
                "story": story,
                "sentence_index": index,
                "chunk": chunk_kind,
                # One part per TTS block, so the block index is the card unit:
                # generate_reddit_cards packs consecutive blocks into one card
                # image under its character budget. Pre-Higgs episodes were
                # chunked per sentence, where three sentences made one unit.
                "paragraph_index": index if chunk_kind == "paragraph" else (index - 1) // 3 + 1,
                "block_index": index if chunk_kind == "paragraph" else None,
                # `text` is what the cards/captions render - the source story
                # wording. `tts_text` is what was actually spoken.
                "text": display,
                "tts_text": spoken,
                "transcript_text": display,
                "text_path": str(txt.resolve()),
                "tts_path": str(wav.resolve()),
                "duration": round(ff_duration(wav), 6),
                "sha256": hashlib.sha256(display.encode("utf-8")).hexdigest(),
            }
            story_parts.append(part)
            parts.append(part)
        authoritative = ep / f"{stem}_authoritative.wav"
        if not authoritative.exists() or authoritative.stat().st_size < 10000:
            raise FileNotFoundError(authoritative)
        stories[str(story)] = {
            "title": metadata.get("title", ""),
            "author": metadata.get("author"),
            "subreddit": metadata.get("subreddit"),
            "source_url": metadata.get("source_url"),
            "audio": str(authoritative.resolve()),
            "duration": ff_duration(authoritative),
            "sentence_count": len(story_parts),
        }
    mode_meta = {}
    try:
        mode_meta = json.loads((ep / "description_meta.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    original_mode = mode_meta.get("source_mode") == "original-drgekoz"
    if original_mode:
        mode_meta["synthetic_reddit_presentation"] = False
        mode_meta["presentation_style"] = "r/nosleep-inspired story text cards only"
        (ep / "description_meta.json").write_text(json.dumps(mode_meta,indent=2,ensure_ascii=False),encoding="utf-8")
    voice = tts_client.CANONICAL_VOICE  # manifest must record the one clone DRS speaks
    manifest = {
        "episode": int("".join(x for x in ep.name if x.isdigit()) or 0),
        "source_mode": str(mode_meta.get("source_mode") or "linked-real") if original_mode else "linked-real",
        "voice_reference": str(voice.resolve()),
        "parts": parts,
        "comments": [],
        "story_audio": stories,
        "tts_runtime": {
            "sentence_utils": str((HERE / "tts_sentence_utils.py").resolve()),
            "chunking": sorted({p.get("chunk") for p in parts}),
            "tts_engine": tts_engine_runtime(ep),
        },
    }
    out = ep / "tts_manifest.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def card_presentation_mode(ep: Path, source_mode: str) -> str:
    """Resolve card chrome independently from the broader source-mode label."""
    try:
        kind = json.loads((ep / "episode_kind.json").read_text(encoding="utf-8")).get("kind")
    except (OSError, ValueError, TypeError):
        kind = ""
    if source_mode == "original-drgekoz":
        return "generated-original"
    if kind == "creepypasta_fandom_wiki":
        return "creepypasta-fandom-wiki"
    return source_mode


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, type=Path)
    ap.add_argument("--skip-cards", action="store_true")
    args = ap.parse_args(argv)
    ep = args.episode.resolve()
    manifest = make_manifest(ep)
    kinds = sorted({p.get("chunk") for p in manifest["parts"]})
    print(f"[MANIFEST] {len(manifest['parts'])} story parts (chunking: {', '.join(kinds)})")
    if not args.skip_cards:
        mode_meta = {}
        try:
            mode_meta = json.loads((ep / "description_meta.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        source_mode = str(mode_meta.get("source_mode") or "linked-real")
        # Keep source semantics intact while selecting Fandom-specific chrome.
        card_mode = card_presentation_mode(ep, source_mode)
        subprocess.run([
            sys.executable, str(HERE / "generate_reddit_cards.py"), str(ep),
            "--source-mode", card_mode,
        ], check=True)
        print("[CARDS] story cards regenerated and validated")


if __name__ == "__main__":
    main()
