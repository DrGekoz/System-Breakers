#!/usr/bin/env python3
"""Shared Pixabay music backend with a master cross-pipeline cache."""
import os, re, subprocess, shutil
from difflib import SequenceMatcher
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# All five pipeline copies share the System Breakers master cache.
ROOT = _HERE.parent if _HERE.name in {"Crayon Diet", "Crayon Lore", "Shorts", "Consciousness Protocol"} else _HERE
CACHE_DIR = Path(os.environ.get("PIXABAY_MUSIC_CACHE", str(ROOT / "pixabay music")))
CACHE_DIR.mkdir(parents=True, exist_ok=True)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
API_KEY = os.environ.get("PIXABAY_API_KEY", "") or "57211604-2ec14519d34efc663b45c3497"

def _fetch(url):
    r = subprocess.run(["curl","-s","-L",url,"-H",f"User-Agent: {UA}","--compressed","--max-time","30"], capture_output=True, text=True)
    return r.stdout

def available():
    try:
        return bool(_fetch("https://pixabay.com/music/search/ambient/"))
    except Exception:
        return False

def _clean(q):
    q = re.sub(r"[^a-z0-9 ]+", " ", (q or "").lower())
    return re.sub(r"\s+", " ", q).strip() or "cinematic"

def _slug(q):
    return re.sub(r"[^a-z0-9]+", "-", _clean(q)).strip("-")[:120]

def _similar(a, b):
    a, b = _clean(a), _clean(b)
    return max(SequenceMatcher(None, a, b).ratio(), SequenceMatcher(None, _slug(a), _slug(b)).ratio())

def _cached_match(query, threshold=0.90):
    best = None
    for p in CACHE_DIR.glob("*.mp3"):
        score = _similar(query, p.stem)
        if score >= threshold and (best is None or score > best[0]):
            best = (score, p)
    return best

FORBIDDEN_VOCAL_RE = re.compile(r"\b(vocal|vocals|voice|lyrics|singer|singing|choir|rap|spoken|words)\b", re.I)

def _instrumental_ok(track):
    text=" ".join(str(track.get(k,"")) for k in ("title","tags","description","query"))
    return not FORBIDDEN_VOCAL_RE.search(text)

def search_tracks(query, limit=8):
    q = _slug(query + " instrumental no vocals")
    tracks, seen = [], set()
    try:
        html = _fetch(f"https://pixabay.com/music/search/{q}/")
        for m in re.finditer(r'href="/music/([a-z0-9-]+)/"', html):
            slug = m.group(1)
            if slug in seen or slug in {"search","trending","categories"}: continue
            seen.add(slug)
            title = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
            candidate={"title":title,"tags":[q],"query":query}
            if not _instrumental_ok(candidate): continue
            tracks.append({"title": title, "url": f"https://pixabay.com/music/{slug}/", "duration": 0.0, "tags": [q], "query": query})
            if len(tracks) >= limit: break
    except Exception as e:
        print(f"  [PIXABAY] search failed: {e}")
    return tracks

def _extract_download_url(html):
    m = re.search(r'(https://cdn\.pixabay\.com/download/audio/[^"\'?\s]+\.mp3)', html)
    return m.group(1) if m else ""

def download_track(track_url, out_path):
    try:
        dl = _extract_download_url(_fetch(track_url))
        if not dl: return False
        r = subprocess.run(["curl","-s","-L","-o",str(out_path),dl,"-H",f"User-Agent: {UA}","--compressed","--max-time","120"], capture_output=True, text=True)
        return r.returncode == 0 and os.path.isfile(out_path) and os.path.getsize(out_path) > 1000
    except Exception as e:
        print(f"  [PIXABAY] download failed: {e}")
        return False

def _duration(path):
    try:
        r = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(path)], capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip() or 0)
    except Exception: return 0.0

def _trim_to(path, target, out):
    d = _duration(path)
    if d <= 0: return False
    args = ["ffmpeg","-y","-v","error"]
    if d < target: args += ["-stream_loop", str(int(target // d)+1)]
    args += ["-i",str(path),"-af",f"atrim=0:{target:.2f},afade=t=in:st=0:d=1,afade=t=out:st={max(target-2,0):.2f}:d=2","-c:a","pcm_s16le","-ar","24000","-ac","1",str(out)]
    r = subprocess.run(args, capture_output=True, text=True, timeout=240)
    return r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1000

def generate_via_http(query, duration_sec, out_path, story_context=""):
    """Use a cached track when its filename is >=90% similar to the LLM term."""
    query = _clean(query or story_context or "cinematic")
    match = _cached_match(query)
    raw = None
    if match:
        raw = match[1]
        print(f"  [PIXABAY] cache hit {match[0]*100:.1f}%: {raw.name}")
    else:
        tracks = search_tracks(query, 8) or search_tracks("cinematic", 8)
        for t in tracks:
            candidate = CACHE_DIR / (_slug(query) + ".mp3")
            if download_track(t["url"], candidate) and _duration(candidate) >= 20:
                raw = candidate
                print(f"  [PIXABAY] downloaded + cached as: {candidate.name}")
                break
            try: candidate.unlink()
            except OSError: pass
    if not raw: return False
    return _trim_to(raw, float(duration_sec), out_path)
