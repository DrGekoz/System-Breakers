"""Harvest Freesound SFX for every concept in python/sfx_concepts.py.

Freesound is the sanctioned source: the API is documented, rate-limited politely,
and every sound carries a machine-readable licence. Pixabay's audio API returns
403 for our key and its HTML is Cloudflare-gated, so Freesound is the route.

Auth: the API key is read from (in order) $FREESOUND_API_KEY, then a
FREESOUND_API_KEY= line in the project .env. Never hard-coded, never printed.

Downloads use the sanctioned /apiv2/sounds/<id>/download/ endpoint (token auth).
If a sound's uploader disabled downloads, it falls back to the HQ preview and
says so in the manifest, so nothing is silently mislabelled.

    python tools/freesound_harvest.py --check-key
    python tools/freesound_harvest.py --per 3 --licence cc0
    python tools/freesound_harvest.py --only "door open,creak" --per 3

Resumable: a concept that already holds `per` files is skipped.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJ / "python"))

import sfx_concepts  # noqa: E402

API = "https://freesound.org/apiv2"
OUT_ROOT = PROJ / "cache/sfx_library/freesound"
LOG = PROJ / "temp/freesound_harvest.log"
ENV_FILE = PROJ / ".env"
UA = "DRS-sfx-harvest/1.0"

LICENCE_FILTERS = {
    "cc0": 'license:"Creative Commons 0"',
    "cc0+by": 'license:("Creative Commons 0" OR "Attribution")',
    "any": "",
}
ATTRIBUTION_REQUIRED = ("attribution", "by-nc", "by-sa", "sampling")


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def api_key() -> str:
    key = os.environ.get("FREESOUND_API_KEY", "").strip()
    if key:
        return key
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line.startswith("FREESOUND_API_KEY"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _env_value(*names: str) -> str:
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    if ENV_FILE.exists():
        wanted = {n.casefold() for n in names}
        for raw in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if "=" in line and line.split("=", 1)[0].strip().casefold() in wanted:
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


TOKEN_CACHE = PROJ / "temp/freesound_token.json"


def access_token() -> str:
    """A Bearer token: cached, else exchanged from the OAuth2 client credentials.

    Freesound documents OAuth2 for API access. The client-credentials grant is the
    server-to-server flow (no user context) and is what a batch downloader should
    use. A ready-made token in FREESOUND_API_KEY is accepted as-is.
    """
    direct = api_key()
    if direct:
        return direct
    cid = _env_value("FREESOUND_CLIENT_ID")
    secret = _env_value("FREESOUND_CLIENT_SECRET")
    if not (cid and secret):
        return ""
    if TOKEN_CACHE.exists():
        try:
            cached = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            if cached.get("expires_at", 0) > time.time() + 60:
                return str(cached.get("access_token") or "")
        except Exception:
            pass
    r = subprocess.run([
        "curl", "-s", "-m", "60", "-X", "POST",
        f"{API}/oauth2/access_token/",
        "-d", f"client_id={cid}",
        "-d", f"client_secret={secret}",
        "-d", "grant_type=client_credentials",
    ], capture_output=True, text=True)
    try:
        data = json.loads(r.stdout or "{}")
    except Exception:
        data = {}
    token = str(data.get("access_token") or "")
    if not token:
        log(f"token exchange failed: {str(r.stdout)[:200]}")
        return ""
    TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_CACHE.write_text(json.dumps({
        "access_token": token,
        "expires_at": time.time() + float(data.get("expires_in") or 3600) - 120,
    }), encoding="utf-8")
    return token


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.casefold()).strip("_")


def _curl(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(["curl", "-s", "-m", "60", "-w", "\n%{http_code}"] + args,
                       capture_output=True, text=True)
    body = r.stdout or ""
    code = 0
    if "\n" in body:
        body, _, tail = body.rpartition("\n")
        try:
            code = int(tail.strip())
        except ValueError:
            code = 0
    return code, body


def _headers(key: str) -> list[str]:
    return ["-H", f"Authorization: Bearer {key}", "-H", f"User-Agent: {UA}"]


def api_get(key: str, path: str, params: dict | None = None) -> tuple[int, dict]:
    url = f"{API}{path}"
    if params:
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{url}?{qs}"
    code, body = _curl(_headers(key) + [url])
    try:
        return code, json.loads(body)
    except Exception:
        return code, {}


def search(key: str, query: str, licence: str, want: int) -> tuple[int, list[dict]]:
    params = {
        "query": query.replace(" ", "%20"),
        "fields": "id,name,previews,duration,license,username,download",
        "page_size": str(max(3, min(15, want * 3))),
        "sort": "score",
    }
    filt = LICENCE_FILTERS.get(licence, LICENCE_FILTERS["cc0"])
    if filt:
        params["filter"] = filt.replace(" ", "%20").replace('"', "%22")
    code, data = api_get(key, "/search/text/", params)
    results = data.get("results") or []
    if not results and licence != "any":
        return search(key, query, "any", want)
    return code, results


def download(key: str, sound: dict, dest: Path) -> dict | None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    sid = sound["id"]
    code, _ = _curl(_headers(key) + ["-L", "-o", str(tmp), f"{API}/sounds/{sid}/download/"])
    method = "api_download"
    if code != 200 or not tmp.exists() or tmp.stat().st_size < 3000:
        tmp.unlink(missing_ok=True)
        preview = (sound.get("previews") or {}).get("preview-hq-mp3")
        if not preview:
            return None
        code, _ = _curl(["-L", "-o", str(tmp), preview])
        method = "preview_fallback"
        if code != 200 or not tmp.exists() or tmp.stat().st_size < 3000:
            tmp.unlink(missing_ok=True)
            return None
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "format=duration,format_name", "-of", "json", str(tmp)],
                           capture_output=True, text=True)
    try:
        fmt = json.loads(probe.stdout or "{}").get("format", {})
    except Exception:
        fmt = {}
    if not fmt.get("format_name"):
        tmp.unlink(missing_ok=True)
        return None
    tmp.replace(dest)
    licence = str(sound.get("license") or "")
    return {
        "path": str(dest),
        "freesound_id": sid,
        "name": str(sound.get("name") or "")[:120],
        "user": sound.get("username"),
        "license": licence,
        "needs_attribution": any(tok in licence.casefold() for tok in ATTRIBUTION_REQUIRED),
        "seconds": round(float(fmt.get("duration") or 0.0), 3),
        "bytes": dest.stat().st_size,
        "method": method,
        "page": f"https://freesound.org/s/{sid}/",
    }


def harvest_concept(key: str, name: str, query: str, licence: str, per: int,
                    min_seconds: float) -> dict:
    out_dir = OUT_ROOT / name
    have = sorted(out_dir.glob("*.mp3")) if out_dir.exists() else []
    if len(have) >= per:
        return {"ok": True, "skipped": True, "files": [str(p) for p in have[:per]]}
    code, results = search(key, query, licence, per)
    if code == 429:
        time.sleep(10)
        code, results = search(key, query, licence, per)
    if code in (401, 403):
        return {"ok": False, "error": f"auth {code} - check FREESOUND_API_KEY"}
    if not results:
        return {"ok": False, "error": f"no results for '{query}' (http {code})"}
    files: list[dict] = []
    for sound in results:
        if len(files) >= per:
            break
        if float(sound.get("duration") or 0) < min_seconds:
            continue
        dest = out_dir / f"{slugify(name)}_{len(files) + 1:02d}.mp3"
        got = download(key, sound, dest)
        if got:
            files.append(got)
            log(f"  {name}: {dest.name} {got['seconds']}s [{got['license']}] {got['method']}")
        time.sleep(0.35)
    return {"ok": len(files) >= 1, "query": query, "licence": licence,
            "files": files, "found": len(files)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=3)
    ap.add_argument("--licence", default="cc0", choices=sorted(LICENCE_FILTERS))
    ap.add_argument("--only", default="", help="comma-separated concept names")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-seconds", type=float, default=0.15)
    ap.add_argument("--check-key", action="store_true")
    args = ap.parse_args()

    key = access_token()
    if not key:
        print("NO CREDENTIALS. Add either to the environment or to "
              f"{ENV_FILE}:\n"
              "  FREESOUND_CLIENT_ID=...        (from https://freesound.org/apiv2/apply/)\n"
              "  FREESOUND_CLIENT_SECRET=...    (same page)\n"
              "or FREESOUND_API_KEY=<an existing bearer token>.\n"
              "Nothing else runs without them.")
        return 2
    if args.check_key:
        code, data = api_get(key, "/search/text/", {"query": "door", "fields": "id", "page_size": "3"})
        print(f"key check: http={code} results={len(data.get('results') or [])}")
        return 0 if code == 200 else 1

    pairs = [(n, sfx_concepts.query_for(n)) for n in sfx_concepts.NAMES]
    if args.only:
        wanted = {w.strip().casefold() for w in args.only.split(",") if w.strip()}
        pairs = [p for p in pairs if p[0].casefold() in wanted]
    if args.limit:
        pairs = pairs[:args.limit]

    log(f"freesound harvest start: {len(pairs)} concepts, per={args.per}, licence={args.licence}")
    results: dict = {}
    manifest_path = OUT_ROOT / "manifest.json"
    if manifest_path.exists():
        try:
            results.update(json.loads(manifest_path.read_text(encoding="utf-8")).get("concepts", {}))
        except Exception:
            pass

    stop = False
    for name, query in pairs:
        if stop:
            break
        try:
            res = harvest_concept(key, name, query, args.licence, args.per, args.min_seconds)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        results[name] = res
        if res.get("skipped"):
            continue
        log(f"{name}: {'ok' if res.get('ok') else 'MISS'} "
            f"{len(res.get('files') or [])} file(s)"
            + ("" if res.get("ok") else f" ({res.get('error', 'no file')})"))
        if isinstance(res.get("error"), str) and "auth" in res["error"]:
            stop = True
        OUT_ROOT.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(_manifest(results, args), indent=2,
                                            ensure_ascii=False), encoding="utf-8")
        time.sleep(0.6)

    ok = sum(1 for r in results.values() if r.get("ok"))
    files = sum(len(r.get("files") or []) for r in results.values())
    attributed = sum(1 for r in results.values()
                     for f in (r.get("files") or []) if f.get("needs_attribution"))
    log(f"harvest done: {ok}/{len(results)} concepts ok, {files} files, "
        f"{attributed} needing attribution")
    return 0


def _manifest(results: dict, args) -> dict:
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "freesound.org API",
        "licence_policy": args.licence,
        "per_concept": args.per,
        "concepts_total": len(results),
        "concepts_ok": sum(1 for r in results.values() if r.get("ok")),
        "files_total": sum(len(r.get("files") or []) for r in results.values()),
        "concepts": results,
    }


if __name__ == "__main__":
    raise SystemExit(main())
