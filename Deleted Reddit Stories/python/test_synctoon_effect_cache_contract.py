import json
from pathlib import Path

import synctoon_effect_cache_contract as contract


def _write_receipt(output: Path, *, cues=0):
    output.write_bytes(b"verified test output" * 10_000)
    cache_meta=json.loads(contract.CACHE_MANIFEST.read_text(encoding="utf-8"))
    receipt={
        "schema":"drs-synctoon-ffmpeg-cached-effects/1",
        "verified":True,
        "backend":"ffmpeg_cached_loop",
        "cache":str(contract.CACHE_FILE.resolve()),
        "output":str(output.resolve()),
        "output_sha256":contract._sha256(output),
        "cache_sha256":cache_meta["sha256"],
        "loop_seconds":30,
        "loop_fps":30,
        "full_decode":True,
        "keyword_cue_count":cues,
        "audio_streams":[{"codec_name":"aac","sample_rate":"48000","channels":2}],
        "video":{"codec_name":"hevc","width":2560,"height":1440,"avg_frame_rate":"30/1"},
    }
    Path(str(output)+".effects.json").write_text(json.dumps(receipt),encoding="utf-8")


def test_current_effect_receipt_requires_exact_cache_and_expected_intro_cues(tmp_path):
    output=tmp_path/"segment.mp4"
    _write_receipt(output,cues=4)
    assert contract.current_effect_receipt(output,expected_keyword_cues=4)
    assert not contract.current_effect_receipt(output,expected_keyword_cues=0)


def test_tampered_output_invalidates_effect_receipt(tmp_path):
    output=tmp_path/"segment.mp4"
    _write_receipt(output,cues=0)
    assert contract.current_effect_receipt(output,expected_keyword_cues=0)
    output.write_bytes(output.read_bytes()+b"changed")
    assert not contract.current_effect_receipt(output,expected_keyword_cues=0)


def test_cache_manifest_and_artifact_are_present():
    assert contract.CACHE_FILE.is_file()
    manifest=json.loads(contract.CACHE_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["verified"] is True
    assert manifest["sha256"]==contract._sha256(contract.CACHE_FILE)
