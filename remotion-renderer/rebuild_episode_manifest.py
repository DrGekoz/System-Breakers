#!/usr/bin/env python3
"""Rebuild ep003's Remotion manifest from on-disk assets (no resume state).

Maps:
  - shot files  shotNN_text.png  -> narration index NN-1
  - tts/narration_NN.wav         -> duration per narration index
  - chapter cards chapter_NN_title.png -> chapter events (index NN)
  - audio/mix.wav                -> audioMix

The shot list mirrors what _build_shot_list produced: one shot per narration
segment that has an image; segments without a dedicated image carry forward
the previous image (same behavior as the render pass merging same-image clips).

Output: a manifest JSON consumable by remotion_render.py (via build_manifest
shape: shots + events + audioMix).
"""
import json
import os
import re
import sys
import wave
from pathlib import Path

EP = Path(sys.argv[1] if len(sys.argv) > 1 else
          r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
OUT = sys.argv[2] if len(sys.argv) > 2 else str(EP / "manifest_rebuilt.json")
WIDTH = int(os.environ.get("MANIFEST_WIDTH", "2560"))
HEIGHT = int(os.environ.get("MANIFEST_HEIGHT", "1440"))
FPS = 24


def wav_dur(p: Path) -> float:
    try:
        with wave.open(str(p), "rb") as w:
            return w.getnframes() / max(w.getframerate(), 1)
    except Exception:
        return 0.0


def main():
    # --- narration durations (index -> seconds) ---
    tts_dir = EP / "tts"
    n_dur = {}
    for f in sorted(tts_dir.glob("narration_*.wav")):
        m = re.match(r"narration_(\d+)\.wav$", f.name)
        if not m:
            continue
        idx = int(m.group(1))
        n_dur[idx] = wav_dur(f)

    # --- narration map (index -> text) ---
    n_text = {}
    nm = tts_dir / "narration_map.json"
    if nm.is_file():
        for k, v in json.loads(nm.read_text(encoding="utf-8")).items():
            try:
                n_text[int(k)] = v
            except ValueError:
                pass  # skip char_ keys

    # --- shots: shotNN_text.png -> index NN-1 ---
    shots = []  # each: {image, tts_path, duration, narration_idx}
    for f in sorted(EP.glob("shot*.png")):
        m = re.match(r"shot(\d+)_(.+)\.png$", f.name)
        if not m:
            continue
        seq = int(m.group(1))
        idx = seq - 1  # narration index
        dur = n_dur.get(idx, 0.0)
        if dur <= 0:
            # try chunk file
            dur = wav_dur(tts_dir / f"narration_{idx:02d}_chunk.wav") or 2.0
        shots.append({
            "seq": seq,
            "idx": idx,
            "image": str(f),
            "tts_path": str(tts_dir / f"narration_{idx:02d}.wav"),
            "duration": round(max(dur, 0.4), 3),
            "text": n_text.get(idx, ""),
        })

    # sort by seq, then fill gaps: shots whose idx is missing carry forward
    shots.sort(key=lambda s: s["seq"])
    # verify contiguous narration: for each shot, if there's a gap since prev,
    # insert carry-forward entries (previous image, own duration)
    full = []
    prev_img = None
    expected = set()
    for s in shots:
        full.append(s)
        prev_img = s["image"]
    # Insert missing narration segments (idx not covered) as carry-forward
    # shots of the previous image, EXCEPT gaps that correspond to chapter
    # boundaries (chapters have their own card, no narration shot needed).
    all_idx = sorted(n_dur.keys())
    covered = {s["idx"] for s in shots}
    missing = [i for i in all_idx if i not in covered]
    # Build the final timeline: walk all narration indices 0..max, assign image
    final = []
    cur_img = None
    for i in range(max(all_idx, default=-1) + 1):
        dur = n_dur.get(i, 0.0)
        if dur <= 0:
            continue  # no TTS clip for this index (e.g. char_ keys)
        # find a shot with idx == i
        shot = next((s for s in shots if s["idx"] == i), None)
        if shot is not None:
            cur_img = shot["image"]
            final.append({
                "image": shot["image"],
                "tts_path": shot["tts_path"],
                "duration": shot["duration"],
                "idx": i,
                "text": n_text.get(i, ""),
            })
        else:
            # carry forward previous image
            if cur_img is not None:
                final.append({
                    "image": cur_img,
                    "tts_path": str(tts_dir / f"narration_{i:02d}.wav"),
                    "duration": round(max(dur, 0.4), 3),
                    "idx": i,
                    "text": n_text.get(i, ""),
                })
    shots = final

    # --- chapter events ---
    events = []
    chap_idx = 0
    for f in sorted(EP.glob("chapter_*.png")):
        m = re.match(r"chapter_(\d+)_(.+)\.png$", f.name)
        if not m:
            continue
        chap_idx += 1
        # chapter start time: cumulative duration of shots before it.
        # The chapter card is typically the shot at the chapter's narration idx.
        cnum = int(m.group(1))
        events.append({
            "kind": "chapter",
            "chapterNum": cnum,
            "title": " ".join(m.group(2).split("_")).title(),
            "start": 0.0,  # patched below
            "end": 5.0,
            "hasArtwork": True,
            "artwork": str(f),
            "has_artwork": True,
            "artwork_path": str(f),
        })

    # chapter start times: chapters usually sit at narration indices that start
    # a chapter. Estimate: chapter N starts at the first shot whose idx is >=
    # (cnum-1) * len(shots)/nchapters. Simpler: place chapter cnum at the shot
    # boundary nearest (cnum / nchapters) of the timeline.
    nch = len(events)
    total_dur = sum(s["duration"] for s in shots)
    for i, ev in enumerate(events):
        # start at the fraction of the timeline for this chapter
        frac = (i + 0.5) / max(nch, 1)
        t = frac * total_dur
        ev["start"] = round(t, 2)
        ev["end"] = round(min(t + 6.0, total_dur), 2)

    # --- KEYWORD events (STT word-timed "boom" highlights, Joe 2026-08-23) ---
    # Pick the most salient 2-3 words per narration segment and time them with
    # faster-whisper word timings (whisper.json) so each pops EXACTLY as spoken.
    whisper = EP / "audio" / "whisper.json"
    wwords = []
    if whisper.is_file():
        wwords = json.loads(whisper.read_text(encoding="utf-8"))
    if wwords:
        STOP = {"the", "a", "an", "of", "to", "in", "on", "at", "and", "or",
                "but", "was", "were", "had", "has", "have", "he", "she", "it",
                "they", "them", "his", "her", "their", "that", "this", "with",
                "from", "for", "by", "as", "not", "no", "so", "if", "then",
                "there", "when", "what", "who", "which", "you", "your", "i",
                "we", "us", "our", "me", "my", "is", "are", "be", "been",
                "will", "would", "could", "should", "can", "do", "did", "does",
                "all", "one", "two", "some", "more", "most", "just", "also",
                "very", "really", "about", "into", "out", "up", "down", "over",
                "like", "because", "after", "before", "said", "say", "says"}
        for s in shots:
            text = s.get("text", "")
            toks = re.findall(r"[A-Za-z0-9']{4,}", text)
            # score words: longer + capitalised (proper nouns) = salient
            scored = {}
            for t in toks:
                low = t.lower()
                if low in STOP:
                    continue
                score = len(t)
                if t[0].isupper():
                    score += 3
                scored.setdefault(low, 0)
                scored[low] = max(scored[low], score)
            top = sorted(scored, key=lambda k: -scored[k])[:3]
            if not top:
                continue
            # resolve phrase times from whisper within this shot's window
            # shot start = cumulative duration of previous shots
            sstart = sum(x["duration"] for x in shots[:shots.index(s)])
            send = sstart + s["duration"]
            win = [w for w in wwords if w["start"] >= sstart - 0.3 and w["start"] <= send + 0.3]
            if not win:
                continue
            joined, starts = "", []
            for w in win:
                tok = w["word"].strip(".,!?;:").lower()
                if not tok:
                    continue
                if joined:
                    joined += " "
                starts.append((len(joined), len(joined) + len(tok), w["start"], w["end"]))
                joined += tok
            words_out = []
            for low in top:
                # find first occurrence of the word in the window
                idx = joined.find(low)
                if idx < 0:
                    continue
                for (lo, hi, st, en) in starts:
                    if lo <= idx < hi:
                        words_out.append({"text": low, "start": st, "end": en or st + 0.4})
                        break
            if words_out:
                events.append({
                    "kind": "keyword",
                    "start": round(min(w["start"] for w in words_out), 3),
                    "end": round(max(w["end"] for w in words_out) + 0.9, 3),
                    "text": " ".join(w["text"] for w in words_out),
                    "words": words_out,
                })

    manifest = {
        "width": WIDTH,
        "height": HEIGHT,
        "fps": FPS,
        "audioMix": str(EP / "audio" / "mix.wav"),
        "shots": shots,
        "events": events,
    }
    Path(OUT).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[MANIFEST] {len(shots)} shots, {len(events)} chapters, "
          f"{total_dur:.1f}s total -> {OUT}")
    print(f"[MANIFEST] first shot: {shots[0]['image'] if shots else 'none'}")
    print(f"[MANIFEST] last shot:  {shots[-1]['image'] if shots else 'none'}")


if __name__ == "__main__":
    main()
