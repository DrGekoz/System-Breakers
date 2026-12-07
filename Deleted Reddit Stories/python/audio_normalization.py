"""Peak-normalize spoken section audio to 0 dBFS.

This is intentionally peak normalization, not LUFS normalization: the requested
contract for warning, intro, outro, comments, and transitions is 0 dBFS peak.
"""
from __future__ import annotations
import json, re, subprocess, sys, os, time, uuid
from pathlib import Path

# Absolute ffmpeg/ffprobe paths - a bare name resolves through PATH, which a
# detached or service launch does not have (that was the ep16 WinError 2).
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

def probe_peak(path: str | Path) -> float:
    r=subprocess.run([FFMPEG,"-hide_banner","-i",str(path),"-af","volumedetect","-f","null","NUL"],capture_output=True,text=True)
    m=re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB",r.stderr)
    if not m: raise RuntimeError(f"Could not measure peak for {path}: {r.stderr[-500:]}")
    return float(m.group(1))

def normalize_peak_0db(src: str | Path, dst: str | Path) -> dict:
    src,dst=Path(src),Path(dst); dst.parent.mkdir(parents=True,exist_ok=True)
    peak=probe_peak(src)
    gain=-peak
    # Use a unique sibling temp file: parallel/interrupted runs must never
    # share a fixed .tmp.wav pathname. Preserve atomic replacement semantics.
    tmp=dst.with_name(f".{dst.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp.wav")
    try:
        subprocess.run([FFMPEG,"-y","-v","error","-i",str(src),"-af",f"volume={gain:.6f}dB","-ar","48000","-c:a","pcm_s16le",str(tmp)],check=True)
        measured=probe_peak(tmp)
        if measured < -0.2 or measured > 0.1: raise RuntimeError(f"0 dBFS normalization failed: measured {measured} dB")
        # Windows may transiently deny replacement when a scanner/player has
        # the destination open. Retry only the atomic commit; never skip the
        # measurement or normalization contract.
        for attempt in range(8):
            try:
                os.replace(tmp,dst)
                break
            except PermissionError:
                if attempt == 7: raise
                time.sleep(0.25 * (attempt + 1))
        return {"source":str(src.resolve()),"output":str(dst.resolve()),"source_peak_dbfs":peak,"gain_db":gain,"output_peak_dbfs":measured,"target":"0 dBFS peak","verified":True}
    finally:
        try: tmp.unlink(missing_ok=True)
        except OSError: pass

def main():
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument('source'); ap.add_argument('output'); ap.add_argument('--manifest')
    a=ap.parse_args(); result=normalize_peak_0db(a.source,a.output); print(json.dumps(result,indent=2))
    if a.manifest: Path(a.manifest).write_text(json.dumps(result,indent=2),encoding='utf-8')
if __name__=='__main__': main()
