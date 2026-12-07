"""Word-level ASR timestamps for anchoring DRS one-shot SFX to spoken words."""
from __future__ import annotations
import json, re
from pathlib import Path


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", str(text or "").casefold())


def align_audio_files(audio_files: list[Path], cache_dir: Path,
                      model_name: str = "small.en") -> dict[str, list[dict]]:
    """Align selected paragraph clips once, cache by exact audio mtime/size.

    CPU/int8 is intentional: it avoids competing with TTS, AudioGen, or video
    rendering for the RTX GPU. Cache records are rebuilt only when audio changes.
    """
    audio_files = [Path(p).resolve() for p in audio_files]
    cache_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, list[dict]] = {}
    todo = []
    for audio in audio_files:
        if not audio.is_file():
            raise FileNotFoundError(f"missing TTS paragraph audio for word timing: {audio}")
        cache = cache_dir / f"{audio.parent.name}_{audio.stem}.json"
        stat = audio.stat()
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if (data.get("audio") == str(audio) and data.get("size") == stat.st_size
                    and data.get("mtime_ns") == stat.st_mtime_ns
                    and isinstance(data.get("words"), list) and data["words"]):
                result[str(audio)] = data["words"]
                continue
        except Exception:
            pass
        todo.append((audio, cache, stat))
    if not todo:
        return result
    from faster_whisper import WhisperModel
    print(f"[SFX ALIGN] CPU word alignment: {len(todo)} paragraph clip(s), model={model_name}", flush=True)
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    for index, (audio, cache, stat) in enumerate(todo, 1):
        segments, _ = model.transcribe(str(audio), language="en", word_timestamps=True,
                                       vad_filter=False, condition_on_previous_text=False)
        words = []
        for segment in segments:
            for word in (segment.words or []):
                text = str(word.word or "").strip()
                if text:
                    words.append({"word": text, "start": round(float(word.start), 4),
                                  "end": round(float(word.end), 4)})
        if not words:
            raise RuntimeError(f"word alignment returned no words: {audio}")
        data = {"audio": str(audio), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                "model": model_name, "words": words}
        cache.write_text(json.dumps(data, indent=2), encoding="utf-8")
        result[str(audio)] = words
        print(f"[SFX ALIGN] {index}/{len(todo)} {audio.name}: {len(words)} words", flush=True)
    del model
    return result


def find_anchor_time(words: list[dict], anchor: str) -> float | None:
    target = tokens(anchor)
    actual = [tokens(w.get("word", ""))[0] if tokens(w.get("word", "")) else ""
              for w in words]
    if not target:
        return None
    n = len(target)
    for i in range(0, len(actual) - n + 1):
        if actual[i:i+n] == target:
            return float(words[i]["start"])
    return None
