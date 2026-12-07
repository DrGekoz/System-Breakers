"""Transcribe the fish-speech reference clip (CPU int8) -> prompt text."""
import json
import sys
from pathlib import Path

from faster_whisper import WhisperModel

clip = Path(sys.argv[1] if len(sys.argv) > 1 else
            r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/cache/tts_engine_ab_s1mini/ref_25s.wav")
out = clip.parent / "ref_prompt_text.txt"

model = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")
segments, info = model.transcribe(str(clip), language="en", vad_filter=False, beam_size=5)
text = " ".join(s.text.strip() for s in segments).strip()
out.write_text(text + "\n", encoding="utf-8")
print(json.dumps({"clip": str(clip), "seconds": round(info.duration, 2), "text": text}, indent=2))
