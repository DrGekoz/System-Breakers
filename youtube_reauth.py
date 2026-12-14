#!/usr/bin/env python3
"""Shared YouTube re-auth helper for the upload pipelines
(Split Node / System Breakers, Split Node Shorts, The Crayon Diet).

ensure_youtube_creds() returns a working google Credentials object for
uploads, doing EVERYTHING inline so a failed upload never stops the run:

  1. loads the creds file and refreshes the token if possible
  2. if that fails (invalid_grant / expired / missing), it runs an
     INTERACTIVE paste-back OAuth flow right here:
       - prints the authorization URL
       - waits for the code you paste back into the terminal (input())
         OR into oauth_code.txt next to the script (agent/cron fallback)
       - exchanges it, saves the creds file, returns fresh creds
  3. the pipeline then carries on and retries the upload.

No extra dependencies: uses only `requests` + the `google-auth` libs the
pipelines already have (google_auth_oauthlib is NOT required).
"""
import json
import argparse
import webbrowser
from datetime import datetime, timezone
import time
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlparse, parse_qs

try:
    import requests
    _HAS_REQUESTS = True
except Exception:  # pragma: no cover
    _HAS_REQUESTS = False

TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
REDIRECT_URI = "http://localhost/"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

CHANNEL_CONFIG = {
    "split-node": {"label":"Split Node", "credentials":Path.home()/".youtube-upload-credentials.json", "secrets_dir":Path(__file__).resolve().parent},
    "crayon-diet": {"label":"Crayon Diet", "credentials":Path.home()/".youtube-upload-credentials.json.crayondiet.bak", "secrets_dir":Path(__file__).resolve().parent/"Crayon Diet"},
    "consciousness-protocol": {"label":"Consciousness Protocol", "credentials":Path.home()/".youtube-upload-credentials.json.consciousnessprotocol", "secrets_dir":Path(__file__).resolve().parent/"Consciousness Protocol"},
    "deep-space-social-club": {"label":"Deep Space Social Club", "credentials":Path.home()/".youtube-upload-credentials.json.dssc", "secrets_dir":Path(__file__).resolve().parent/"Deep Space Social Club"},
    "gekz-radio": {"label":"GEKZ Radio", "credentials":Path.home()/".youtube-upload-credentials-gekz.json", "secrets_dir":Path("F:/aaaaaVIBECODING/GEKZ-Radio/secrets")},
}

def channel_config(channel):
    if channel not in CHANNEL_CONFIG: raise ValueError("unknown_channel")
    return CHANNEL_CONFIG[channel]

def build_auth_url(channel):
    cfg=channel_config(channel); secret=_find_secret(cfg["secrets_dir"])
    if not secret: raise FileNotFoundError("client_secret_not_found")
    s=json.loads(secret.read_text(encoding="utf-8"))["installed"]
    return f"{AUTH_URI}?client_id={quote(s['client_id'])}&redirect_uri={quote(REDIRECT_URI)}&response_type=code&scope={quote(' '.join(SCOPES))}&access_type=offline&prompt=consent"

def exchange_code(channel, code):
    cfg=channel_config(channel); secret=_find_secret(cfg["secrets_dir"])
    if not secret: raise FileNotFoundError("client_secret_not_found")
    s=json.loads(secret.read_text(encoding="utf-8"))["installed"]
    code=parse_qs(urlparse(code).query).get("code",[code])[0]
    r=requests.post(TOKEN_URI,data={"code":code,"client_id":s["client_id"],"client_secret":s["client_secret"],"redirect_uri":REDIRECT_URI,"grant_type":"authorization_code"},timeout=30)
    if r.status_code!=200: raise RuntimeError(f"token_exchange_http_{r.status_code}")
    tok=r.json(); expiry=_iso_expiry(tok.get("expires_in")); data={"access_token":tok.get("access_token"),"token":tok.get("access_token"),"refresh_token":tok.get("refresh_token"),"client_id":s["client_id"],"client_secret":s["client_secret"],"token_uri":TOKEN_URI,"scopes":SCOPES,"token_expiry":expiry,"expiry":expiry}
    cfg["credentials"].write_text(json.dumps(data,indent=2),encoding="utf-8")
    return verify_channel(channel)

def verify_channel(channel):
    cfg=channel_config(channel); p=cfg["credentials"]
    if not p.is_file(): return {"ok":False,"status":"not_configured"}
    try:
        c=ensure_youtube_creds(p,cfg["secrets_dir"],cfg["label"],cfg["secrets_dir"])
        if not c: return {"ok":False,"status":"reauth_required"}
        r=requests.get("https://www.googleapis.com/youtube/v3/channels",params={"part":"snippet,contentDetails","mine":"true"},headers={"Authorization":f"Bearer {c.token}"},timeout=30)
        if r.status_code!=200: return {"ok":False,"status":"api_error"}
        item=(r.json().get("items") or [{}])[0]
        return {"ok":bool(item),"status":"connected" if item else "no_channel","channel_name":item.get("snippet",{}).get("title"),"channel_id":item.get("id")}
    except Exception as exc: return {"ok":False,"status":"error","error_type":type(exc).__name__}

def channel_stats(channel):
    cfg=channel_config(channel); p=cfg["credentials"]
    if not p.is_file(): return {"ok":False,"status":"not_configured"}
    try:
        c=ensure_youtube_creds(p,cfg["secrets_dir"],cfg["label"],cfg["secrets_dir"])
        if not c:return {"ok":False,"status":"reauth_required"}
        r=requests.get("https://www.googleapis.com/youtube/v3/channels",params={"part":"snippet,statistics,contentDetails","mine":"true"},headers={"Authorization":f"Bearer {c.token}"},timeout=30)
        if r.status_code!=200:return {"ok":False,"status":"api_error"}
        item=(r.json().get("items") or [{}])[0]; st=item.get("statistics",{}); shorts=0
        uploads=item.get("contentDetails",{}).get("relatedPlaylists",{}).get("uploads")
        video_items=[]
        if uploads:
            pr=requests.get("https://www.googleapis.com/youtube/v3/playlistItems",params={"part":"contentDetails","playlistId":uploads,"maxResults":50},headers={"Authorization":f"Bearer {c.token}"},timeout=30)
            vids=[x.get("contentDetails",{}).get("videoId") for x in pr.json().get("items",[]) if x.get("contentDetails",{}).get("videoId")]
            if vids:
                vr=requests.get("https://www.googleapis.com/youtube/v3/videos",params={"part":"snippet,contentDetails,statistics,status,topicDetails,liveStreamingDetails","id":','.join(vids)},headers={"Authorization":f"Bearer {c.token}"},timeout=30)
                video_items=[]
                for v in vr.json().get("items",[]):
                    sn=v.get("snippet",{}); stv=v.get("statistics",{}); cd=v.get("contentDetails",{}); video_items.append({"id":v.get("id"),"title":sn.get("title",""),"published_at":sn.get("publishedAt",""),"description":sn.get("description",""),"category_id":sn.get("categoryId",""),"duration":cd.get("duration",""),"definition":cd.get("definition",""),"caption":cd.get("caption",""),"views":int(stv.get("viewCount",0)),"likes":int(stv.get("likeCount",0)),"comments":int(stv.get("commentCount",0)),"tags":sn.get("tags",[]),"live_broadcast":sn.get("liveBroadcastContent","none")})
                    shorts=sum(1 for v in video_items if '#shorts' in v.get("title","").lower() or '#shorts' in v.get("description","").lower())
        total=int(st.get("videoCount",0)); result={"ok":bool(item),"channel_name":item.get("snippet",{}).get("title"),"channel_id":item.get("id"),"subscribers":int(st.get("subscriberCount",0)),"views":int(st.get("viewCount",0)),"videos":total,"episodes":max(0,total-shorts),"shorts":shorts,"uploads_playlist":uploads,"video_items":video_items}
        result["analytics"]=analytics_reports(c.token,item.get("id"))
        return result
    except Exception as exc:return {"ok":False,"status":"error","error_type":type(exc).__name__}
def analytics_reports(token,channel_id):
    """Fetch supported Analytics reports; each report fails independently."""
    today=datetime.now(timezone.utc).date(); start=today.replace(year=max(2000,today.year-1)).isoformat(); end=today.isoformat()
    reports=[]
    def query(kind,metrics,dimensions,extra=None):
        params={"ids":f"channel=={channel_id}","startDate":start,"endDate":end,"metrics":metrics,"dimensions":dimensions,"sort":"-views" if dimensions!="day" else "day"}
        if extra: params.update(extra)
        try:
            r=requests.get("https://youtubeanalytics.googleapis.com/v2/reports",params=params,headers={"Authorization":f"Bearer {token}"},timeout=30)
            if r.status_code!=200:return {"ok":False,"status":"unavailable","http_status":r.status_code,"error":r.text[:500],"rows":[]}
            o=r.json(); return {"ok":True,"status":"available","kind":kind,"headers":o.get("columnHeaders",[]),"rows":o.get("rows",[]),"start_date":start,"end_date":end}
        except Exception as exc:return {"ok":False,"status":"error","error_type":type(exc).__name__,"rows":[]}
    reports.append(query("daily","views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,subscribersLost,likes,comments,shares","day"))
    reports.append(query("video","views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments,shares","video",{"maxResults":"200"}))
    reports.append(query("traffic_source","views,estimatedMinutesWatched,subscribersGained","insightTrafficSourceType"))
    reports.append(query("device","views,estimatedMinutesWatched,averageViewDuration","deviceType"))
    reports.append(query("country","views,estimatedMinutesWatched,subscribersGained","country"))
    return {"ok":any(x.get("ok") for x in reports),"status":"available" if any(x.get("ok") for x in reports) else "unavailable","reports":reports}

def channel_status(channel, verify=False):
    cfg=channel_config(channel); return verify_channel(channel) if verify else {"ok":cfg["credentials"].is_file(),"status":"configured" if cfg["credentials"].is_file() else "not_configured"}

def list_playlists(channel):
    """Return the authenticated channel's playlists, without exposing tokens."""
    cfg=channel_config(channel)
    if not cfg["credentials"].is_file(): return {"ok":False,"status":"not_configured","playlists":[]}
    try:
        c=ensure_youtube_creds(cfg["credentials"],cfg["secrets_dir"],cfg["label"],cfg["secrets_dir"])
        if not c: return {"ok":False,"status":"reauth_required","playlists":[]}
        items=[]; page=None
        for _ in range(10):
            params={"part":"snippet","mine":"true","maxResults":50}
            if page: params["pageToken"]=page
            r=requests.get("https://www.googleapis.com/youtube/v3/playlists",params=params,headers={"Authorization":f"Bearer {c.token}"},timeout=30)
            if r.status_code != 200: return {"ok":False,"status":f"api_error_{r.status_code}","playlists":[]}
            obj=r.json(); items.extend({"id":x.get("id"),"title":x.get("snippet",{}).get("title","") ,"source":"youtube-oauth","manual":False} for x in obj.get("items",[]))
            page=obj.get("nextPageToken")
            if not page: break
        return {"ok":True,"status":"connected","playlists":items}
    except Exception as exc: return {"ok":False,"status":"error","error_type":type(exc).__name__,"playlists":[]}


def _find_secret(project_dir) -> Path | None:
    """Choose the client secret belonging to this pipeline, not the first
    alphabetic file when multiple channel secrets share a folder."""
    candidates = sorted(Path(project_dir).glob("client_secret_*.json"))
    wanted = {
        "Consciousness Protocol": "consciousness-protocol",
        "Split Node": "split-node",
        "Crayon Diet": "crayondiet",
        "Deep Space Social Club": "deep-space-social-club",
    }
    # Prefer the secret whose installed project_id matches the directory.
    for p in candidates:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            cfg = data.get("installed", data.get("web", {}))
            if cfg.get("project_id") == wanted.get("Consciousness Protocol"):
                return p
        except Exception:
            continue
    return candidates[0] if candidates else None
    return None


def _iso_expiry(expires_in):
    try:
        return (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()
    except Exception:
        return None


def _load_creds(data):
    """Build a google.oauth2 Credentials object from the creds dict."""
    from google.oauth2.credentials import Credentials
    expiry_raw = data.get("token_expiry") or data.get("expiry")
    expiry = None
    if expiry_raw:
        try:
            e = expiry_raw.replace("Z", "+00:00") if isinstance(expiry_raw, str) else expiry_raw
            expiry = datetime.fromisoformat(e)
            if expiry.tzinfo is not None:
                expiry = expiry.astimezone(timezone.utc).replace(tzinfo=None)
        except Exception:
            expiry = None
    return Credentials(
        token=data.get("access_token", data.get("token", "")),
        refresh_token=data.get("refresh_token"),
        client_id=data.get("client_id"),
        client_secret=data.get("client_secret"),
        token_uri=data.get("token_uri", TOKEN_URI),
        scopes=data.get("scopes", SCOPES),
        expiry=expiry,
    )


def _read_code(code_file: Path):
    """Get the auth code: try the terminal paste-back first, then poll
    oauth_code.txt (for agent/cron runs where stdin is not a terminal)."""
    try:
        inp = input("Paste authorization code here: ").strip()
        if inp:
            # Google may return the full localhost redirect URL, not just code.
            if "code=" in inp:
                parsed = parse_qs(urlparse(inp).query).get("code", [None])[0]
                if parsed:
                    return parsed
            return inp
    except (EOFError, KeyboardInterrupt, OSError):
        pass
    # If a code is already staged in the file, use it immediately (do NOT
    # delete-first - that would throw away a pre-written code and force a wait).
    if code_file.is_file():
        _staged = code_file.read_text().strip()
        if _staged:
            try:
                code_file.unlink()
            except Exception:
                pass
            return _staged
    print(f"  (no terminal input - waiting for the code in {code_file})", flush=True)
    deadline = time.time() + 3600
    while time.time() < deadline:
        if code_file.is_file():
            code = code_file.read_text().strip()
            if code:
                try:
                    code_file.unlink()
                except Exception:
                    pass
                return code
        time.sleep(2)
    return None


def _reauth(creds_path: Path, secret_dir: Path, label: str):
    """Interactive paste-back OAuth. Returns a Credentials object or None."""
    secret = _find_secret(secret_dir)
    if secret is None:
        print(f"\n  [YOUTUBE:{label}] No client_secret_*.json found in {secret_dir}")
        print("  Get one here: https://console.cloud.google.com/apis/credentials")
        print("  (APIs & Services -> Credentials -> + CREATE CREDENTIALS -> OAuth client ID")
        print("   -> Application type = Desktop app -> DOWNLOAD the .json)")
        print("  Also add the channel email as a TEST USER on the OAuth consent screen.")
        deadline = time.time() + 3600
        while time.time() < deadline:
            secret = _find_secret(secret_dir)
            if secret is not None:
                print(f"  [YOUTUBE:{label}] Found secret: {secret.name}")
                break
            time.sleep(3)
        else:
            print(f"  [YOUTUBE:{label}] Timed out waiting for the secret - upload skipped")
            return None

    if not _HAS_REQUESTS:
        print(f"  [YOUTUBE:{label}] requests library not available - cannot authorize inline")
        return None

    secrets = json.loads(Path(secret).read_text(encoding="utf-8"))
    client_id = secrets["installed"]["client_id"]
    client_secret = secrets["installed"]["client_secret"]
    auth_url = (f"{AUTH_URI}?client_id={quote(client_id)}&redirect_uri={quote(REDIRECT_URI)}"
                f"&response_type=code&scope={quote(' '.join(SCOPES))}"
                f"&access_type=offline&prompt=consent")

    file_wait = os.environ.get("YOUTUBE_REAUTH_WAIT_FOR_FILE", "").strip().casefold() in {"1", "true", "yes"}
    code_file = Path(os.environ.get("YOUTUBE_REAUTH_CODE_FILE", str(secret_dir / "oauth_code.txt")))
    url_file = Path(os.environ.get("YOUTUBE_REAUTH_URL_FILE", str(secret_dir / "oauth_url.txt")))
    if file_wait:
        code_file.parent.mkdir(parents=True, exist_ok=True)
        # A code from a previous PKCE challenge cannot authorize this request.
        try:
            code_file.unlink()
        except FileNotFoundError:
            pass
    try:
        url_file.write_text(auth_url)
    except Exception:
        pass

    print("\n" + "=" * 70)
    print(f"  [YOUTUBE:{label}] Authorization required. Open this link in a browser:")
    print("=" * 70)
    print(auth_url)
    print("=" * 70)
    if file_wait:
        print(f"  Complete consent, then save the FULL localhost redirect URL to: {code_file}")
        print("  This process waits for that file; do not paste the authorization code into chat.")
    else:
        print("  Sign in, approve access, then paste the FULL localhost redirect URL below.")
        print("  It normally starts with http://localhost/?code=...&scope=...")
    print("=" * 70)
    try:
        webbrowser.open(auth_url)
    except Exception:
        pass
    callback = _read_code(code_file)
    if not callback:
        print(f"  [YOUTUBE:{label}] No callback URL received - authorization cancelled")
        return None
    parsed = urlparse(callback)
    if parsed.scheme != "http" or parsed.hostname != "localhost":
        print(f"  [YOUTUBE:{label}] Expected a URL beginning with http://localhost/")
        return None
    params = parse_qs(parsed.query)
    if params.get("error"):
        print(f"  [YOUTUBE:{label}] Authorization denied: {params['error'][0]}")
        return None
    code = (params.get("code") or [""])[0]
    if not code:
        print(f"  [YOUTUBE:{label}] Callback URL did not contain an authorization code")
        return None

    r = requests.post(TOKEN_URI, data={
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    }, timeout=30)
    if r.status_code != 200:
        print(f"  [YOUTUBE:{label}] Token exchange failed (HTTP {r.status_code})")
        return None
    tok = r.json()

    data = {
        "access_token": tok.get("access_token"),
        "token": tok.get("access_token"),
        "refresh_token": tok.get("refresh_token"),
        "client_id": client_id,
        "client_secret": client_secret,
        "token_uri": TOKEN_URI,
        "scopes": SCOPES,
        "token_expiry": _iso_expiry(tok.get("expires_in")),
        "expiry": _iso_expiry(tok.get("expires_in")),
    }
    creds_path.write_text(json.dumps(data, indent=2))
    print(f"  [OK] YouTube credentials saved to {creds_path} ({label})")
    return _load_creds(data)


def main():
    parser = argparse.ArgumentParser(description="Start interactive YouTube OAuth reauthorization")
    parser.add_argument("--channel", default="split-node", choices=sorted(CHANNEL_CONFIG))
    args = parser.parse_args()
    cfg = channel_config(args.channel)
    credentials = _reauth(cfg["credentials"], cfg["secrets_dir"], cfg["label"])
    if credentials is None:
        return 1
    print(f"[OK] {cfg['label']} OAuth credentials saved and exchanged successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def ensure_youtube_creds(creds_path, project_dir=None, label="YouTube", secrets_dir=None):
    """Load + refresh creds; if that fails, re-authorize inline and return
    fresh creds. Returns a google Credentials object or None."""
    creds_path = Path(creds_path)
    project_dir = Path(project_dir) if project_dir else creds_path.parent
    secret_dir = Path(secrets_dir) if secrets_dir else project_dir

    if creds_path.is_file():
        try:
            data = json.loads(creds_path.read_text())
            if data.get("refresh_token"):
                creds = _load_creds(data)
                if creds.valid:
                    return creds
                try:
                    from google.auth.transport.requests import Request as AuthRefresh
                    creds.refresh(AuthRefresh())
                    data["access_token"] = creds.token
                    data["token"] = creds.token
                    data["token_expiry"] = creds.expiry.isoformat() if creds.expiry else None
                    data["expiry"] = data["token_expiry"]
                    creds_path.write_text(json.dumps(data, indent=2))
                    print(f"  [OK] YouTube token refreshed ({label})")
                    return creds
                except Exception as e:
                    print(f"  [YOUTUBE:{label}] Token refresh failed ({e}) - re-authorizing inline...")
            else:
                print(f"  [YOUTUBE:{label}] No refresh_token stored - re-authorizing inline...")
        except Exception as e:
            print(f"  [YOUTUBE:{label}] Credential load failed ({e}) - re-authorizing inline...")
    else:
        print(f"  [YOUTUBE:{label}] No credentials file yet - authorizing inline...")

    if globals().get("CONTROL_PLANE_NONINTERACTIVE"):
        return None
    return _reauth(creds_path, secret_dir, label)
