#!/usr/bin/env python3
"""Exchange a YouTube OAuth code for the GEKZ channel and write the credentials file."""
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CODE = sys.argv[1]
CRED_PATH = r"C:\Users\josep\.youtube-upload-credentials-gekz.json"
CS_PATH = r"F:\aaaaaVIBECODING\System Breakers\client_secret_874421706318-sl7gg802bovuib9h2q95hq9lvlb661oi.apps.googleusercontent.com.json"

cs = json.load(open(CS_PATH))["installed"]
client_id = cs["client_id"]
client_secret = cs["client_secret"]

payload = urllib.parse.urlencode({
    "client_id": client_id,
    "client_secret": client_secret,
    "code": CODE,
    "grant_type": "authorization_code",
    "redirect_uri": "http://localhost",
}).encode()

req = urllib.request.Request(
    "https://oauth2.googleapis.com/token",
    data=payload,
    headers={"Content-Type": "application/x-www-form-urlencoded"},
)
with urllib.request.urlopen(req, timeout=30) as r:
    tok = json.loads(r.read())

if "refresh_token" not in tok:
    print("ERROR: no refresh_token returned (code may be used/expired). Re-authorize.", file=sys.stderr)
    sys.exit(2)

now = datetime.now(timezone.utc)
data = {
    "access_token": tok["access_token"],
    "refresh_token": tok["refresh_token"],
    "client_id": client_id,
    "client_secret": client_secret,
    "token_expiry": (now + timedelta(seconds=tok.get("expires_in", 3600))).isoformat(),
    "token_uri": "https://oauth2.googleapis.com/token",
    "scopes": tok.get("scope", "").split(),
}
with open(CRED_PATH, "w") as f:
    json.dump(data, f, indent=2)
print(f"OK. Credentials written to {CRED_PATH}")
