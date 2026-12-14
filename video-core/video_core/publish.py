"""Resumable, gated release for finished GEKZ episodes."""
from __future__ import annotations

import argparse
import socket
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import time

# Google's client uses httplib2, whose default is no timeout at all: a stalled TLS
# connection hangs the whole release forever instead of retrying.
socket.setdefaulttimeout(120)

from PIL import Image, ImageChops, ImageStat
import requests

from .compose import probe_video
from .episode import Episode

CHANNEL = 'UCttvR9fM-xSqfDTVJ_sBEpg'
PLAYLISTS = {'radio': 'GEKZ Radio', 'sauce': 'The Sauce', 'iceberg': 'Iceberg Videos'}
SHOW_LABELS = {'radio': 'GEKZ Radio', 'sauce': 'The Sauce', 'iceberg': 'Iceberg Videos'}
CREDENTIALS = Path.home() / '.youtube-upload-credentials-gekz.json'


def _release_marker(ep) -> str:
    """The uniquely identifying description line a release is deduped by.

    It is visible to viewers, so it reads as channel copy rather than pipeline
    bookkeeping: "GEKZ Radio · Episode 4 · 14 December 2026".
    """
    from datetime import datetime
    try:
        d = datetime.fromisoformat(str(ep.created))
        when = f'{d.day} {d.strftime("%B %Y")}'
    except (TypeError, ValueError):
        when = str(ep.created)[:10]
    return f'{SHOW_LABELS[ep.show]} · Episode {ep.number} · {when}'


def connect():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    credentials = Credentials.from_authorized_user_file(str(CREDENTIALS))
    credentials.refresh(Request())
    yt = build('youtube', 'v3', credentials=credentials, cache_discovery=False)
    mine = yt.channels().list(mine=True, part='id,contentDetails').execute()['items']
    if len(mine) != 1 or mine[0]['id'] != CHANNEL:
        raise RuntimeError('Authenticated YouTube channel is not DrGekoz')
    return yt, mine[0]['contentDetails']['relatedPlaylists']['uploads']


def pages(method, **kw):
    seen = set()
    while True:
        batch = method(maxResults=50, **kw).execute()
        yield from batch['items']
        token = batch.get('nextPageToken')
        if not token:
            return
        if token in seen:
            raise RuntimeError('YouTube repeated a page token')
        seen.add(token)
        kw['pageToken'] = token


def _write(path, receipt):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


# --------------------------------------------------------------------------- description hygiene

# HARD RULE (Joe, 2026-12-07): no audio-engine credit line in a description, ever. ep001 shipped
# "This audio was created with Boson AI's Higgs Audio: <link>" because episode.metadata() prefixed
# it; that is gone, and this scrub runs on every release so a resumed episode or a metadata.json
# written by an older build cannot put it back on the channel.
CREDIT_PATTERNS = (
    # Anchor-free on purpose: the line is often glued to the end of a paragraph, and the anchored
    # version let it through when it did not start a line (Joe, 2026-12-07).
    re.compile(r'(?i)this audio was created with[^\n]*'),
    re.compile(r'(?i)audio (?:was )?created with (?:boson|higgs)[^\n]*'),
    re.compile(r'(?i)[^\n]*higgs audio[^\n]*'),
    re.compile(r'(?im)^[^\n]*boson\.ai[^\n]*$'),
    re.compile(r'(?im)^[^\n]*higgs audio[^\n]*$'),
    re.compile(r'(?im)^[ \t]*(?:audio|voice|narration) (?:was )?(?:created|generated|synthesised|synthesized|voiced)'
               r' (?:with|using|by)[^\n]*(?:tts|boson|higgs)[^\n]*$'),
)


def scrub_credits(text: str) -> str:
    """Strip any audio-engine credit line from a description body."""
    out = text or ''
    for pattern in CREDIT_PATTERNS:
        out = pattern.sub('', out)
    return re.sub(r'\n[ \t]*\n(?:[ \t]*\n)+', '\n\n', out).strip()


def _upload(req, path, state, max_stalls=40):
    # A dead TCP connection otherwise blocks forever: httplib2 defaults to no timeout, so a
    # stalled upload never raises and never retries. 120 s is long enough for an 8 MB chunk
    # and short enough to fail over.
    import socket
    socket.setdefaulttimeout(120)
    if state.get('session_uri'):
        req.resumable_uri = state['session_uri']
        # On resume query YouTube for the actual committed range before reading the file.
        req._in_error_state = True
    stalls = 0
    while True:
        try:
            progress, data = req.next_chunk(num_retries=3)
            stalls = 0
        except Exception as exc:
            # YouTube closes the connection after ~160 MB on this link. Exiting the process
            # meant every drop needed a manual resume; instead re-query the committed range
            # and keep going in the same process.
            stalls += 1
            if req.resumable_uri:
                state['session_uri'] = req.resumable_uri
                _write(path, state)
            if stalls > max_stalls:
                raise RuntimeError('Resumable upload interrupted; re-run to resume the saved session') from None
            wait = min(60, 5 * stalls)
            print(f'[publish] upload stalled ({type(exc).__name__}); resuming in {wait}s '
                  f'(stall {stalls}/{max_stalls})', flush=True)
            time.sleep(wait)
            req._in_error_state = True
            continue
        if data:
            state['video_id'] = data['id']
            state.pop('session_uri', None)
            _write(path, state)
            return data['id']
        state['session_uri'] = req.resumable_uri
        _write(path, state)
        if progress is not None:
            print(f'YouTube acknowledged {progress.resumable_progress:,}/{progress.total_size:,} bytes', flush=True)
    raise RuntimeError('Upload chunk limit hit')


def _narration_seconds(ep) -> float:
    """Measured narration length for this episode, 0.0 when it is not on disk."""
    path = ep.root / 'shotlib' / 'shots' / 'narration.wav'
    if not path.is_file():
        return 0.0
    try:
        out = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=nw=1:nk=1', str(path)],
            capture_output=True, text=True, check=True, timeout=120).stdout.strip()
        return float(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _claim_marker(state, marker):
    """Bind a receipt to this release.

    The media gate writes the receipt before any YouTube identity exists, so a receipt
    on disk can legitimately have no marker yet. Adopt it; only a *different* recorded
    release in this directory is refused.
    """
    if state.setdefault('marker', marker) != marker:
        raise RuntimeError('Different release recorded in this episode directory')
    return state


def _duration_error(show, video_seconds, narration_seconds):
    """None when the master's length is explained by its own narration.

    The per-show minute band was only ever a proxy for "did the render use the whole
    narration". It refused a correct Sauce master (827.5 s for a 1,723-word script
    that voices at ~125 wpm) because the band assumed ~160 wpm. Measure the narration
    that is actually on disk instead, and keep the band as the fallback when it is not.
    """
    if narration_seconds > 0:
        slack = max(2.0, narration_seconds * 0.01)
        if abs(video_seconds - narration_seconds) > slack:
            return (f'master is {video_seconds:.1f}s but its narration is '
                    f'{narration_seconds:.1f}s (allowed +/-{slack:.1f}s). Not uploaded.')
        return None
    low, high = {'radio': (12, 18), 'sauce': (8, 11), 'iceberg': (18, 25)}.get(show, (0, 24 * 60))
    if not low * 60 <= video_seconds <= high * 60:
        return (f'{show} rendered {video_seconds:.1f}s; expected {low}-{high} minutes. '
                'Not uploaded.')
    return None


def _provenance(ep, video):
    """A verified non-shotlib master may publish.

    The legacy refusal below exists to stop a two-asset loop reaching the channel. A
    concept-generator master is a full render, but it does not live under shotlib/, so it
    must carry its own verification record: `video-provenance.json` written by the
    episode's pixel/audio gate, naming this exact file and its results.
    """
    path = ep.root / 'video-provenance.json'
    if not path.is_file():
        return None
    try:
        prov = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise RuntimeError('video-provenance.json is unreadable') from None
    st = video.stat()
    master = prov.get('master') or {}
    if master.get('size') != st.st_size or master.get('mtime') != int(st.st_mtime):
        raise RuntimeError('video-provenance.json does not describe the master on disk')
    v = prov.get('verified') or {}
    if not v.get('shots') or v.get('flat_frames') != 0 or float(v.get('audio_correlation_min') or 0) < 0.35:
        raise RuntimeError('concept-master verification record is incomplete '
                           '(shots / flat_frames / audio_correlation_min)')
    return prov


def _media(ep):
    if ep.number < 1 or ep.show not in PLAYLISTS:
        raise RuntimeError('Only numbered production episodes may be published')
    video, thumb = Path(ep.video), Path(ep.thumbnail)
    srt = ep.root / 'captions.srt'
    # HARD RULE (Joe, 2026-12-06): a legacy motion master is a two-asset loop and is
    # never publishable. The legacy path is opt-in only, so if the recorded master is
    # not a shot-library render the release stops here instead of looping on YouTube.
    prov = _provenance(ep, video)
    if (not os.environ.get('SHOT_ENGINE_FORCE_LEGACY')
            and not any(part.lower() == 'shotlib' for part in video.parts)
            and not prov):
        raise RuntimeError(
            f'Refusing to publish an unverified non-shotlib master ({video.name}). '
            'Re-render through the shot library, or run the episode pixel/audio gate so '
            'video-provenance.json exists (SHOT_ENGINE_FORCE_LEGACY=1 only if intended)')
    for path in (video, thumb, srt):
        if not path.is_file() or not path.is_relative_to(ep.root):
            raise RuntimeError('Missing episode artifact or artifact outside this episode')
    receipt_path = ep.root / 'publish-receipt.json'
    try:
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        receipt = {}
    st = video.stat()
    stamp = {'size': st.st_size, 'mtime': int(st.st_mtime)}
    with Image.open(thumb) as im:
        if im.format != 'JPEG' or im.size != (1280,720) or thumb.stat().st_size >= 2_000_000:
            raise RuntimeError('Thumbnail format gate failed')
        im.verify()
    if not re.search(r'\d{2}:\d{2}:\d{2},\d{3} --> ', srt.read_text(encoding='utf-8')):
        raise RuntimeError('Captions are empty')
    if receipt.get('media_verified') == stamp:
        # The decode gate costs minutes on this drive; while the file is unchanged its
        # result cannot change either.
        print('[publish] media gate reused (master unchanged)', flush=True)
        return video, thumb, srt
    v = probe_video(video)
    # 1080p30 is the native finish now (Joe, 2026-12-10): no 4K. Custom-coded visuals
    # at 1080p30 -> memeified -> upload. 4K is removed from these pipelines.
    if ((v['width'], v['height']) != (1920, 1080)
            or v['video_codec'] != 'hevc' or v['audio_codec'] != 'aac'
            or abs(v['duration_sec'] - ep.duration_sec) > .09):
        raise RuntimeError(
            f"Video format/timing gate failed ({v['width']}x{v['height']} {v['video_codec']}/"
            f"{v['audio_codec']} {v['duration_sec']:.2f}s vs {ep.duration_sec:.2f}s")
    band_error = _duration_error(ep.show, v['duration_sec'], _narration_seconds(ep))
    if band_error:
        raise RuntimeError(band_error)
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(video),'-f','null','-'],check=True)
    narration = ep.root / 'shotlib' / 'shots' / 'narration.wav'
    if narration.is_file():
        corr = narration_correlation(video, narration)
        if corr < 0.35:
            raise RuntimeError(
                f'Master audio does not contain the narration (correlation {corr:.2f}); '
                'the mix dropped the voice and this episode is not publishable')
    receipt['media_verified'] = stamp
    _write(receipt_path, receipt)
    return video, thumb, srt


def _thumb_matches(url, expected):
    try:
        r = requests.get(url, params={'check':time.time_ns()}, timeout=20)
        r.raise_for_status()
        with Image.open(BytesIO(r.content)) as a, Image.open(expected) as b:
            def fit(im):
                if im.width / im.height < 1.7:
                    margin = (im.height - round(im.width * 9 / 16)) // 2
                    im = im.crop((0, margin, im.width, im.height - margin))
                return im.convert('RGB').resize((80,45), Image.Resampling.LANCZOS)
            return max(ImageStat.Stat(ImageChops.difference(fit(a),fit(b))).mean) < 12
    except (OSError, requests.RequestException):
        return False


def _verify_video(yt, vid, marker):
    rows = yt.videos().list(part='snippet,status',id=vid).execute()['items']
    if len(rows) != 1 or rows[0]['snippet']['channelId'] != CHANNEL or marker not in rows[0]['snippet']['description']:
        raise RuntimeError('Video ID did not read back on the expected channel with its release marker')
    return rows[0]


def _digest(video: Path) -> str:
    h = sha256()
    with video.open('rb') as f:
        for chunk in iter(lambda: f.read(2**20), b''):
            h.update(chunk)
    return h.hexdigest()


def _digest_cached(video: Path, receipt: Path) -> str:
    """Hash the master, reusing the recorded digest while size and mtime are unchanged.

    The F: drive reads at a few MB/s, so re-hashing 1.2 GB on every retry added ~6 minutes
    to each upload attempt for no new information.
    """
    import os as _os
    st = video.stat()
    stamp = {'size': st.st_size, 'mtime': int(st.st_mtime)}
    state = {}
    if receipt.exists():
        try:
            state = json.loads(receipt.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            state = {}
    if state.get('media_sha256') and state.get('media_stat') == stamp:
        print('[publish] reusing the recorded media digest', flush=True)
        return state['media_sha256']
    print('[publish] hashing the master...', flush=True)
    digest = _digest(video)
    return digest


def _pcm16(path: Path, start: float, seconds: float = 12.0, rate: int = 8000):
    import array
    r = subprocess.run(
        ['ffmpeg', '-v', 'error', '-nostdin', '-ss', f'{start:.3f}', '-t', f'{seconds}',
         '-i', str(path), '-ac', '1', '-ar', str(rate), '-f', 's16le', '-'],
        capture_output=True, check=True)
    a = array.array('h')
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    return a


def _correlation(a, b) -> float:
    n = min(len(a), len(b))
    if n < 2000:
        return 0.0
    a, b = a[:n], b[:n]
    ma = sum(a) / n
    mb = sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = sum((x - ma) ** 2 for x in a) ** .5
    db = sum((y - mb) ** 2 for y in b) ** .5
    return num / (da * db) if da and db else 0.0


def narration_correlation(video: Path, narration: Path) -> float:
    """How much of the spoken narration survives in the master's audio track.

    ep001 shipped with music and SFX but no voice at all, because the mix used the
    narration only as a sidechain key. A master whose audio does not track the
    narration is never publishable.
    """
    duration = probe_video(video).get('duration_sec') or 0.0
    if duration <= 0:
        return 0.0
    best = 0.0
    for part in (0.2, 0.55, 0.8):
        start = max(0.0, duration * part)
        best = max(best, _correlation(_pcm16(video, start), _pcm16(narration, start)))
    return best


def release(root, *, public=False, replace=False):
    from googleapiclient.http import MediaFileUpload
    ep = Episode.load(root)
    video, thumb, srt = _media(ep)
    print('[publish] media gate passed', flush=True)
    digest = _digest_cached(video, ep.root / 'publish-receipt.json')
    yt, uploads = connect()
    print('[publish] YouTube channel verified', flush=True)
    meta = json.loads((ep.root / 'metadata.json').read_text(encoding='utf-8'))
    # The marker belongs to the release, not to today's code: an episode published under an
    # older marker format keeps it, so re-reading its own receipt never looks like a different
    # release. Only a genuine second release generates a fresh marker.
    prior: dict = {}
    receipt_path = ep.root / 'publish-receipt.json'
    if receipt_path.exists():
        try:
            prior = json.loads(receipt_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            prior = {}
    marker = (prior.get('marker') if isinstance(prior, dict) else None) or _release_marker(ep)
    body = scrub_credits(meta['description'])
    if not body:
        raise RuntimeError('description is empty after the credit scrub; rewrite metadata before releasing')
    description = body + '\n\n' + marker
    if len(description) > 5000:
        raise RuntimeError('YouTube description exceeds its limit')
    path = ep.root / 'publish-receipt.json'
    s: dict = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    _claim_marker(s, marker)
    # A rebuilt master must never be silently left unpublished (the 2026-12-06 ep001
    # release shipped the looped legacy file after a shot-library rebuild landed).
    previous = s.get('media_sha256')
    if previous and previous != digest and not replace:
        raise RuntimeError(
            f'The master changed after release (recorded {previous[:12]}..., on disk '
            f'{digest[:12]}...). Re-run with --replace to publish this master and swap '
            'the old video.')
    vid = s.get('video_id')
    if replace and vid:
        # A replacement is a new upload: never reuse the old id, and never inherit the
        # old video's thumbnail/playlist verification.
        st = video.stat()
        s = {'marker': marker, 'media_sha256': digest,
             'media_stat': {'size': st.st_size, 'mtime': int(st.st_mtime)},
             'superseded_video_id': vid}
        _write(path, s)
        vid = None
    superseded = s.get('superseded_video_id')
    if not vid:
        matches = [p['contentDetails']['videoId'] for p in pages(yt.playlistItems().list, part='snippet,contentDetails',playlistId=uploads)
                   if marker in p['snippet'].get('description','')]
        if len(matches) > 1 and not replace:
            # A replace run is expected to see the video it is superseding; only a plain
            # release treats more than one marker as an error.
            raise RuntimeError('Duplicate release markers already exist on YouTube')
        if matches and not replace:
            vid = s['video_id'] = matches[0]
            s.pop('session_uri', None)
            _write(path, s)
    if not vid:
        # Persist exact media identity so a retry cannot append a different file.
        if s.setdefault('media_sha256',digest) != digest:
            raise RuntimeError('Saved upload session belongs to a different MP4')
        if 'media_stat' not in s:
            st = video.stat()
            s['media_stat'] = {'size': st.st_size, 'mtime': int(st.st_mtime)}
        tags = meta.get('tags') or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(',') if t.strip()]
        req = yt.videos().insert(part='snippet,status',body={
            'snippet':{'title':meta['title'][:100],'description':description,'categoryId':'28','tags':tags},
            'status':{'privacyStatus':'unlisted','selfDeclaredMadeForKids':False,
                      'embeddable':True,'publicStatsViewable':True}},
            media_body=MediaFileUpload(str(video),mimetype='video/mp4',chunksize=8*2**20,resumable=True))
        vid = _upload(req,path,s)
    info = _verify_video(yt,vid,marker)
    if info['status']['privacyStatus'] == 'public':
        # captions are never uploaded any more, so a caption_id cannot be part of
        # the gate: thumbnail + playlist are the requirements that still matter.
        if not all(s.get(k) for k in ('thumbnail_verified','playlist_id')):
            raise RuntimeError('Existing public video will not be retrofitted')
        s.update(privacy='public',watch_url='https://www.youtube.com/watch?v='+vid)
        _write(path,s)
        return s
    if not s.get('thumbnail_verified'):
        yt.thumbnails().set(videoId=vid,media_body=MediaFileUpload(str(thumb),mimetype='image/jpeg')).execute()
        for _ in range(15):
            info = _verify_video(yt,vid,marker)
            thumbs = info['snippet'].get('thumbnails',{})
            if any(_thumb_matches(thumbs[key]['url'],thumb) for key in ('maxres','standard','high') if key in thumbs):
                s['thumbnail_verified'] = True
                _write(path,s)
                break
            time.sleep(8)
        else:
            raise RuntimeError('Custom thumbnail not yet visible on YouTube; video remains unlisted')
    wanted = PLAYLISTS[ep.show]
    def matching():
        return [x for x in pages(yt.playlists().list,part='snippet',mine=True) if x['snippet']['title'] == wanted]
    playlists = matching()
    if not playlists:
        created = yt.playlists().insert(part='snippet,status',body={'snippet':{'title':wanted},'status':{'privacyStatus':'public'}}).execute()
        # playlists().list is eventually consistent: a playlist created a moment
        # ago can still be absent from the listing, which used to abort a release
        # after the upload had already been paid for. Trust the insert response and
        # use the listing only to detect a genuine duplicate.
        playlists = [{'id': created['id'], 'snippet': {'title': wanted}}]
        for _ in range(10):
            time.sleep(3)
            found = matching()
            if found:
                playlists = found
                break
    if len(playlists) != 1:
        raise RuntimeError('Expected exactly one matching YouTube playlist')
    pl = playlists[0]['id']
    def membership():
        return yt.playlistItems().list(part='id',playlistId=pl,videoId=vid).execute()['items']
    if not membership():
        yt.playlistItems().insert(part='snippet',body={'snippet':{'playlistId':pl,'resourceId':{'kind':'youtube#video','videoId':vid}}}).execute()
    if len(membership()) != 1:
        raise RuntimeError('Playlist membership not verified')
    s['playlist_id'] = pl
    # HARD RULE (Joe, 2026-12-05): no caption track is ever uploaded to YouTube,
    # on any show or channel. YouTube's own auto-captions are the only captions.
    # The SRT (captions.srt in the episode root) stays a local artefact only.
    print('[publish] captions skipped by policy: YouTube auto-captions are used', flush=True)
    s['captions_skipped_by_policy'] = True
    _write(path,s)
    if public and info['status']['privacyStatus'] != 'public':
        yt.videos().update(part='status',body={'id':vid,'status':{'privacyStatus':'public','selfDeclaredMadeForKids':False,'embeddable':True,'publicStatsViewable':True}}).execute()
        # videos().list lags behind the update call, so poll instead of trusting a
        # single immediate read (which aborted the release after a successful flip).
        for _ in range(15):
            time.sleep(4)
            actual = _verify_video(yt,vid,marker)
            if actual['status']['privacyStatus'] == 'public':
                break
        else:
            raise RuntimeError('Public status was not verified')
    actual = _verify_video(yt,vid,marker)
    if public and actual['status']['privacyStatus'] != 'public':
        raise RuntimeError('Public status was not verified')
    if not actual['status'].get('embeddable', True):
        # part='status' is a full replacement, not a patch: the 2026-12-07 DRS release
        # shipped non-embeddable because the public flip sent only privacyStatus, and the
        # Sauce ep001 upload hit the same thing. Repair it rather than leave a video that
        # every oEmbed/embed check reports as forbidden.
        yt.videos().update(part='status',body={'id':vid,'status':{
            'privacyStatus':actual['status']['privacyStatus'],
            'selfDeclaredMadeForKids':actual['status'].get('selfDeclaredMadeForKids',False),
            'embeddable':True,'publicStatsViewable':True}}).execute()
        for _ in range(10):
            time.sleep(3)
            if _verify_video(yt,vid,marker)['status'].get('embeddable'):
                break
        else:
            raise RuntimeError('embeddable could not be set on the published video')
        actual = _verify_video(yt,vid,marker)
    s['embeddable'] = actual['status'].get('embeddable')
    _write(path,s)
    if superseded:
        # The replacement is live, verified and in the playlist; only now remove the
        # superseded upload so a failed replacement can never lose the old video.
        try:
            yt.videos().delete(id=superseded).execute()
        except Exception as exc:  # a 404 means it is already gone
            if '404' not in str(exc):
                raise
        for _ in range(20):
            remaining = yt.videos().list(part='id', id=superseded).execute().get('items') or []
            if not remaining:
                break
            time.sleep(3)
        else:
            raise RuntimeError(f'Replacement {vid} is live but old video {superseded} still exists')
        s.setdefault('replaced_video_ids', []).append(superseded)
        s.pop('superseded_video_id', None)
        print(f'[publish] replaced {superseded} with {vid} and confirmed the delete', flush=True)
    s.update(privacy=actual['status']['privacyStatus'], watch_url='https://www.youtube.com/watch?v='+vid)
    _write(path,s)
    return s


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('episode',type=Path)
    parser.add_argument('--public',action='store_true')
    parser.add_argument('--replace',action='store_true',
                        help='upload the current master as a new video, verify it, then delete the superseded upload')
    args=parser.parse_args()
    result=release(args.episode.resolve(),public=args.public,replace=args.replace)
    print(json.dumps({k:v for k,v in result.items() if k != 'session_uri'},indent=2))
