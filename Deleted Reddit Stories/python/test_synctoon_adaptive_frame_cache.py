import concurrent.futures
import json
import os
import sys
import threading
import time
from pathlib import Path

from PIL import Image

SYNCTOON_CORE = Path(__file__).resolve().parents[2] / "synctoon" / "core"
if str(SYNCTOON_CORE) not in sys.path:
    sys.path.insert(0, str(SYNCTOON_CORE))

from utils.geko_frame_cache import AdaptiveGekoFrameCache, FRAME_RENDERER_VERSION
from synctoon_frame_cache_contract import adaptive_cache_receipt_current


def test_cache_miss_then_hit_reuses_identical_rgba_png(tmp_path):
    cache = AdaptiveGekoFrameCache(tmp_path / "geko" / "frame_cache", (8, 8))
    identity = {"body": "explain", "eyes_asset": "eyes_happy_M.png", "mouth_asset": "happy/A_h.png",
                "mustache_lift_px": 0, "canvas": "transparent", "output_size": [8, 8]}
    renders = []

    def render():
        renders.append(1)
        return Image.new("RGBA", (8, 8), (1, 2, 3, 0))

    label, first_path, status1 = cache.get_or_create(identity, render)
    label2, second_path, status2 = cache.get_or_create(identity, render)
    assert label == label2
    assert first_path == second_path
    assert status1 == "miss"
    assert status2 == "hit"
    assert len(renders) == 1
    with Image.open(second_path) as image:
        image.load()
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (1, 2, 3, 0)


def test_cache_invalidates_corrupt_png_and_changed_identity(tmp_path):
    cache = AdaptiveGekoFrameCache(tmp_path / "cache", (4, 4))
    identity = {"body": "neutral", "lift": 0, "renderer": FRAME_RENDERER_VERSION}
    calls = []
    render = lambda: (calls.append(1) or Image.new("RGBA", (4, 4), (4, 5, 6, 0)))
    label, path, status = cache.get_or_create(identity, render)
    assert status == "miss"
    path.write_bytes(b"broken png")
    _, _, status = cache.get_or_create(identity, render)
    assert status == "miss"
    changed = dict(identity, lift=3)
    label_changed, _, status = cache.get_or_create(changed, render)
    assert status == "miss"
    assert label_changed != label
    assert len(calls) == 3


def test_concurrent_requests_for_same_frame_render_once(tmp_path):
    cache = AdaptiveGekoFrameCache(tmp_path / "cache", (16, 16), lock_timeout=10)
    identity = {"body": "thinking", "eyes_asset": "eyes_worried_R.png"}
    lock = threading.Lock()
    calls = []

    def render():
        with lock:
            calls.append(1)
        time.sleep(0.08)
        return Image.new("RGBA", (16, 16), (10, 20, 30, 0))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: cache.get_or_create(identity, render), range(8)))
    assert len(calls) == 1
    assert len({p for _, p, _ in results}) == 1
    assert sum(status == "miss" for _, _, status in results) == 1
    assert sum(status == "hit" for _, _, status in results) == 7


def test_segment_receipt_requires_exact_index_map_and_existing_shared_files(tmp_path):
    segment = tmp_path / "episode_028" / "synctoon" / "intro"
    state = segment / "synctoon_state"
    local_frames = state / "video_frames"
    cache_root = tmp_path / "geko" / "frame_cache"
    state.mkdir(parents=True)
    local_frames.mkdir(parents=True)
    identity = {"body": "explain", "eye": "eyes_happy_M.png"}
    cache = AdaptiveGekoFrameCache(cache_root, (4, 4))
    label, cached, _ = cache.get_or_create(identity, lambda: Image.new("RGBA", (4, 4), (0, 0, 0, 0)))
    local = local_frames / f"{label}.png"
    link_method = cache.link_into_segment(cached, local)
    frame_map = {"0": label, "1": label}
    (state / "frameCreationInfo.json").write_text(json.dumps({"frame_key": frame_map}), encoding="utf-8")
    (segment / "segment_checklist.json").write_text(json.dumps({"frame_cache": {"verified": True,
        "renderer_version": FRAME_RENDERER_VERSION}}), encoding="utf-8")
    (segment / "segment_timing.json").write_text(json.dumps({"schema": "drs-synctoon-stage-timing/1", "status": "complete",
        "stage_seconds": {name: 1.0 for name in ("synctoon_alignment_and_frame_generation", "frame_map_and_numbered_png_staging",
        "ffmpeg_transparent_qtrle_encode", "ffmpeg_background_audio_composite", "ffmpeg_cached_effect_pass")}}), encoding="utf-8")
    receipt = {"schema": "drs-synctoon-adaptive-frame-cache/1", "verified": True,
        "renderer_version": FRAME_RENDERER_VERSION, "cache_root": str(cache_root), "frame_count": 2,
        "unique_cached_frames": 1, "frame_index_to_cache_key": frame_map,
        "entries": {label: {"cache_png": str(cached), "segment_png": str(local),
                            "segment_link_method": link_method, "timeline_uses": 2}}}
    (state / "frame_cache_manifest.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert adaptive_cache_receipt_current(segment, cache_root, FRAME_RENDERER_VERSION)
    receipt["frame_index_to_cache_key"] = {"0": label}
    (state / "frame_cache_manifest.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert not adaptive_cache_receipt_current(segment, cache_root, FRAME_RENDERER_VERSION)
