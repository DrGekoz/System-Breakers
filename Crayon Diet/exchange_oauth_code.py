#!/usr/bin/env python3
"""Exchange OAuth code for YouTube tokens and write credentials file."""
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CODE = sys.argv[1]
CRED_PATH = r"C:\Users\josep\.youtube-upload-credentials.json"
CS_PATH = r"F:\aaaaaVIBECODING\System Breakers\Crayon Diet\client_secret_389662843343-5bairlltb7fplk4a6g24ev0iim4nl0km.apps.googleusercontent.com.json"

cs = json.load(open(CS_PATH))["installed"]
client_id = cs["client_id"]
client_secret = cs["client_secret"]

payload = urllib.parse.urlencode({
    "client_id": client_id,
    "client_secret": client_secret,
    "code": CODE,
    "grant_type": "authorization_code",
    "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
}).encode()

req = urllib.request.Request(
    "https://oauth2.googleapis.com/token",
    data=payload,
    headers={"Content-Type": "application/x-www-form-urlencoded"},
)
with urllib.request.urlopen(req, timeout=30) as r:
    tok = json.loads(r.read())

print("Token exchange OK. Scopes:", tok.get("scope", "")[:80])
print("Has refresh_token:", bool(tok.get("refresh_token")))
print("Has access_token:", bool(tok.get("access_token")))

# Write in google-auth format (what _get_youtube_creds expects)
now = datetime.now(timezone.utc)
data = {
    "access_token": tok["access_token"],
    "refresh_token": tok.get("refresh_token", ""),
    "client_id": client_id,
    "client_secret": client_secret,
    "token_expiry": (now + timedelta(seconds=tok.get("expires_in", 3600))).isoformat(),
    "token_uri": "https://oauth2.googleapis.com/token",
    "scopes": tok.get("scope", "").split(),
    # Legacy keys the schedule server also reads
    "token": tok["access_token"],
    "expiry": (now + timedelta(seconds=tok.get("expires_in", 3600))).isoformat(),
}
with open(CRED_PATH, "w") as f:
    json.dump(data, f, indent=2)
print(f"Credentials written to {CRED_PATH}")
