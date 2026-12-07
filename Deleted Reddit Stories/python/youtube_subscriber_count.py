"""Read Split Node's live subscriber count from YouTube Data API v3."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

CHANNEL_ID = "UCDDfP6EniEaIb3vJRRaUIEg"
CREDENTIALS = Path.home() / ".youtube-upload-credentials.json"


def fetch_split_node_subscribers(credentials_path: Path = CREDENTIALS) -> dict:
    """Query the exact Split Node channel; fail closed if OAuth/API data is unavailable."""
    if not credentials_path.is_file():
        raise RuntimeError(
            "Split Node YouTube OAuth credentials are missing; reauthorize with "
            "python youtube_reauth.py --channel split-node")
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError("Google YouTube API client dependencies are unavailable") from exc

    try:
        data = json.loads(credentials_path.read_text(encoding="utf-8"))
        refresh_token = data.get("refresh_token")
        if not refresh_token:
            raise RuntimeError("Split Node OAuth has no refresh token")
        credentials = Credentials(
            token=data.get("access_token") or data.get("token"),
            refresh_token=refresh_token,
            token_uri=data.get("token_uri") or "https://oauth2.googleapis.com/token",
            client_id=data.get("client_id"),
            client_secret=data.get("client_secret"),
            scopes=data.get("scopes") or ["https://www.googleapis.com/auth/youtube.readonly"],
        )
        credentials.refresh(Request())
        youtube = build("youtube", "v3", credentials=credentials,
                        cache_discovery=False)
        response = youtube.channels().list(
            part="id,snippet,statistics", id=CHANNEL_ID).execute(num_retries=0)
    except RuntimeError:
        raise
    except Exception as exc:
        # Do not echo request objects or OAuth material in a pipeline log.
        raise RuntimeError(
            "YouTube Data API subscriber lookup failed for Split Node. "
            "Reauthorize with python python/youtube_subscriber_count.py --reauth "
            "and ensure YouTube read access is granted.") from None

    items = response.get("items") or []
    if len(items) != 1 or items[0].get("id") != CHANNEL_ID:
        raise RuntimeError("YouTube Data API did not return the expected Split Node channel")
    statistics = items[0].get("statistics") or {}
    if statistics.get("hiddenSubscriberCount") or statistics.get("subscriberCount") is None:
        raise RuntimeError("Split Node subscriber count is hidden or unavailable via YouTube Data API")
    try:
        count = int(statistics["subscriberCount"])
    except (TypeError, ValueError):
        raise RuntimeError("YouTube Data API returned a non-numeric Split Node subscriber count") from None
    if count < 0:
        raise RuntimeError("YouTube Data API returned an invalid Split Node subscriber count")
    return {
        "channel_id": CHANNEL_ID,
        "channel_title": str((items[0].get("snippet") or {}).get("title") or "Split Node"),
        "subscriber_count": count,
        "source": "youtube_data_api_v3",
        "queried_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def reauthorize_split_node() -> None:
    """Run the shared inline OAuth flow for the Split Node channel."""
    import sys
    system_breakers = Path(__file__).resolve().parents[2]
    if str(system_breakers) not in sys.path:
        sys.path.insert(0, str(system_breakers))
    from youtube_reauth import ensure_youtube_creds
    credentials = ensure_youtube_creds(
        CREDENTIALS, system_breakers, label="Split Node", secrets_dir=system_breakers)
    if credentials is None:
        raise RuntimeError("Split Node OAuth reauthorization was not completed")
    print("Split Node YouTube OAuth is ready for the live subscriber lookup.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reauth", action="store_true",
                        help="run the interactive Split Node YouTube OAuth flow")
    args = parser.parse_args()
    if not args.reauth:
        parser.error("use --reauth for interactive authorization")
    reauthorize_split_node()
