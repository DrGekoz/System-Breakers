from types import SimpleNamespace

import pytest
from PIL import Image
from video_core import publish


def test_resume_queries_committed_range_and_keeps_receipt(tmp_path):
    state={'session_uri':'https://upload.test/session'}
    class Request:
        resumable_uri=None
        _in_error_state=False
        def next_chunk(self, *, num_retries):
            assert self._in_error_state and self.resumable_uri == state['session_uri']
            return None, {'id':'video456'}
    file=tmp_path/'publish-receipt.json'
    assert publish._upload(Request(),file,state)=='video456'
    assert state == {'video_id':'video456'}
    assert 'video456' in file.read_text()


def test_failed_upload_retains_session(tmp_path):
    class Request:
        resumable_uri='https://upload.test/session'
        def next_chunk(self, **kwargs):
            raise TimeoutError()
    state={}
    with pytest.raises(RuntimeError,match='interrupted'):
        publish._upload(Request(),tmp_path/'receipt.json',state,max_stalls=1)
    assert state == {'session_uri':Request.resumable_uri}


def test_upload_retries_a_stalled_chunk_then_continues(tmp_path):
    """A dropped connection mid-upload must resume, not exit the process."""
    class Progress:
        resumable_progress = 8
        total_size = 16
    class Request:
        resumable_uri = 'https://upload.test/session'
        calls = 0
        def next_chunk(self, **kwargs):
            Request.calls += 1
            if Request.calls == 1:
                raise TimeoutError()
            return Progress(), {'id': 'NEWVIDEO'}
    state = {}
    assert publish._upload(Request(), tmp_path/'receipt.json', state) == 'NEWVIDEO'
    assert Request.calls == 2
    assert 'session_uri' not in state


def test_exact_thumbnail_readback_rejects_other_image(tmp_path, monkeypatch):
    ref=tmp_path/'thumb.jpg'
    Image.new('RGB',(1280,720),'orange').save(ref)
    got=tmp_path/'live.jpg'
    Image.new('RGB',(480,270),'navy').save(got)
    monkeypatch.setattr(publish.requests,'get',lambda *a,**k:SimpleNamespace(content=got.read_bytes(),raise_for_status=lambda:None))
    assert not publish._thumb_matches('https://example.test',ref)
    Image.new('RGB',(480,270),'orange').save(got)
    assert publish._thumb_matches('https://example.test',ref)


def test_google_uploader_seeks_to_partial_308_acknowledgement():
    from io import BytesIO
    from googleapiclient.http import HttpRequest, MediaIoBaseUpload
    from httplib2 import Response

    data = b'0123456789'
    media = MediaIoBaseUpload(BytesIO(data), 'video/mp4', chunksize=5, resumable=True)
    req = HttpRequest(None, lambda _r, c: c, 'https://api.test/start', method='POST', resumable=media)
    class Http:
        def __init__(self):
            self.ranges=[]
        def request(self, uri, method, body=None, headers=None):
            if uri.endswith('/start'):
                return Response({'status':'200','location':'https://api.test/session'}), b''
            sent = headers['Content-Range']
            self.ranges.append((sent,body.read()))
            if len(self.ranges)==1:
                return Response({'status':'308','range':'bytes=0-2'}), b''
            return Response({'status':'200'}), b'finished'
    http = Http()
    progress, _ = req.next_chunk(http=http)
    assert progress.resumable_progress==3
    _, result = req.next_chunk(http=http)
    assert result==b'finished'
    assert http.ranges == [('bytes 0-4/10',b'01234'),('bytes 3-7/10',b'34567')]


def test_media_refuses_legacy_motion_master(tmp_path, monkeypatch):
    monkeypatch.delenv('SHOT_ENGINE_FORCE_LEGACY', raising=False)
    ep = SimpleNamespace(number=1, show='radio', root=tmp_path,
                         video=str(tmp_path/'video_motion_deadbeef.mp4'),
                         thumbnail=str(tmp_path/'thumb.jpg'), duration_sec=900)
    with pytest.raises(RuntimeError, match='unverified non-shotlib master'):
        publish._media(ep)


def test_release_refuses_changed_master_without_replace(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    (tmp_path/'metadata.json').write_text(json.dumps({'description':'d','title':'t','tags':[]}))
    (tmp_path/'publish-receipt.json').write_text(json.dumps({
        'marker':'GEKZ release: radio/2026-12-06', 'media_sha256':'a'*64, 'video_id':'old'}))
    ep = NS(root=tmp_path, show='radio', number=3, created='2026-12-06T00:00:00', video='v', thumbnail='t')
    monkeypatch.setattr(publish, 'Episode', NS(load=lambda _r: ep))
    monkeypatch.setattr(publish, '_media', lambda _e: (tmp_path/'v.mp4', tmp_path/'t.jpg', tmp_path/'c.srt'))
    monkeypatch.setattr(publish, '_digest_cached', lambda _v, _r: 'b'*64)
    monkeypatch.setattr(publish, 'connect', lambda: (None, None))
    with pytest.raises(RuntimeError, match='master changed after release'):
        publish.release(tmp_path)


def test_release_replace_marks_superseded_before_upload(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    (tmp_path/'metadata.json').write_text(json.dumps({'description':'d','title':'t','tags':[]}))
    (tmp_path/'publish-receipt.json').write_text(json.dumps({
        'marker':'GEKZ release: radio/2026-12-06', 'media_sha256':'a'*64,
        'video_id':'old', 'thumbnail_verified':True, 'playlist_id':'PL1'}))
    (tmp_path/'v.mp4').write_bytes(b'x')
    ep = NS(root=tmp_path, show='radio', number=3, created='2026-12-06T00:00:00', video='v', thumbnail='t')
    monkeypatch.setattr(publish, 'Episode', NS(load=lambda _r: ep))
    monkeypatch.setattr(publish, '_media', lambda _e: (tmp_path/'v.mp4', tmp_path/'t.jpg', tmp_path/'c.srt'))
    monkeypatch.setattr(publish, '_digest_cached', lambda _v, _r: 'b'*64)
    monkeypatch.setattr(publish, 'connect', lambda: (None, None))
    with pytest.raises(Exception):
        publish.release(tmp_path, replace=True)
    state = json.loads((tmp_path/'publish-receipt.json').read_text())
    assert state['superseded_video_id'] == 'old'
    assert state['media_sha256'] == 'b'*64
    assert 'thumbnail_verified' not in state


def test_correlation_separates_identical_from_unrelated_audio():
    import array
    import math
    a = array.array('h', [int(1500 * math.sin(i / 5)) for i in range(8000)])
    b = array.array('h', [int(1500 * math.sin(i / 7)) for i in range(8000)])
    assert publish._correlation(a, a) > 0.99
    assert abs(publish._correlation(a, b)) < 0.2


def test_pcm16_rejects_a_video_with_no_audio(tmp_path):
    import pytest
    silent = tmp_path / 'silent.mp4'
    import subprocess
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=32x32:d=1',
                    '-c:v','libx264','-pix_fmt','yuv420p',str(silent)], check=True)
    with pytest.raises(subprocess.CalledProcessError):
        publish._pcm16(silent, 0.0, 0.5)


def test_scrub_credits_removes_any_audio_engine_credit():
    """Joe, 2026-12-07: no credit line in a description, ever - including on a resumed episode."""
    text = (
        "This audio was created with Boson AI\u2019s Higgs Audio: https://www.boson.ai/higgs-audio\n\n"
        "The real story starts here.\n\n"
        "Audio generated using Higgs Audio v3 TTS\n"
        "Sources:\n- https://example.com/a"
    )
    out = publish.scrub_credits(text)
    assert 'boson' not in out.lower()
    assert 'higgs' not in out.lower()
    assert out.startswith('The real story starts here.')
    assert out.endswith('https://example.com/a')
    assert '\n\n\n' not in out


def test_scrub_credits_leaves_a_clean_description_untouched():
    text = 'Hook line.\n\nBody paragraph.\n\nSources:\n- https://example.com/a'
    assert publish.scrub_credits(text) == text


def test_duration_gate_accepts_a_long_master_that_matches_its_narration():
    """Sauce ep001: 1,723 words voice at ~125 wpm (827.5 s) and the old 8-11 min band
    refused a correct master. The narration on disk is the authority, not a wpm guess."""
    assert publish._duration_error('sauce', 827.457, 827.44) is None


def test_duration_gate_still_rejects_a_truncated_or_looped_master():
    # half the narration mixed in
    assert 'narration' in publish._duration_error('sauce', 400.0, 827.44)
    # the legacy two-asset loop: far longer than the narration
    assert 'narration' in publish._duration_error('iceberg', 3600.0, 1464.0)


def test_duration_gate_falls_back_to_the_show_band_without_a_narration_file():
    assert publish._duration_error('radio', 900.0, 0.0) is None
    assert 'expected' in publish._duration_error('radio', 9000.0, 0.0)


def test_a_receipt_without_a_marker_is_adopted_not_a_crash():
    """The media gate writes publish-receipt.json before YouTube identity exists."""
    state = {'media_verified': {'size': 1, 'mtime': 2}}
    publish._claim_marker(state, 'GEKZ release: sauce/2026-12-09')
    assert state['marker'] == 'GEKZ release: sauce/2026-12-09'


def test_a_receipt_for_a_different_release_is_refused():
    with pytest.raises(RuntimeError):
        publish._claim_marker({'marker': 'GEKZ release: sauce/2026-12-06'}, 'GEKZ release: sauce/2026-12-09')
