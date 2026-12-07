"""Validate current DRS Synctoon effect-pass receipts against the shared loop cache."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

CACHE_ROOT = Path(r"F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/characters/geko/effects_cache")
CACHE_FILE = CACHE_ROOT / "synctoon_effect_loop_30s_hevc_alpha.mkv"
CACHE_MANIFEST = CACHE_ROOT / "manifest.json"

def _sha256(path: Path) -> str:
    digest=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()

def current_effect_receipt(output: str | Path, *, expected_keyword_cues: int | None = None) -> bool:
    out=Path(output)
    receipt_path=Path(str(out)+".effects.json")
    try:
        receipt=json.loads(receipt_path.read_text(encoding="utf-8"))
        cache_meta=json.loads(CACHE_MANIFEST.read_text(encoding="utf-8"))
        if not out.is_file() or out.stat().st_size<100_000 or not CACHE_FILE.is_file(): return False
        if receipt.get("schema")!="drs-synctoon-ffmpeg-cached-effects/1" or not receipt.get("verified") or receipt.get("backend")!="ffmpeg_cached_loop": return False
        if Path(receipt.get("output","")).resolve()!=out.resolve() or receipt.get("output_sha256")!=_sha256(out): return False
        if Path(receipt.get("cache","")).resolve()!=CACHE_FILE.resolve(): return False
        cache_sha=_sha256(CACHE_FILE)
        if receipt.get("cache_sha256")!=cache_sha or cache_meta.get("sha256")!=cache_sha: return False
        if int(receipt.get("loop_seconds",0))!=30 or int(receipt.get("loop_fps",0))!=30: return False
        video=receipt.get("video") or {}
        if (video.get("codec_name"),video.get("width"),video.get("height"),video.get("avg_frame_rate")) != ("hevc",2560,1440,"30/1"): return False
        if not receipt.get("full_decode") or not receipt.get("audio_streams"): return False
        if expected_keyword_cues is not None and int(receipt.get("keyword_cue_count",-1))!=expected_keyword_cues: return False
        return True
    except (OSError,ValueError,TypeError,KeyError):
        return False
