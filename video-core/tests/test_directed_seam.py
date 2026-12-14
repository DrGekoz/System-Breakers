"""The directed seam: an authored shot must reach the renderer, and a thin one must not.

The seam existed but was written per episode rather than per shot, so a single authored page
would have been used as the picture for every beat. These tests pin the per-shot contract and
the two gates that decide whether an authored shot may render at all.
"""
from __future__ import annotations

import json

import pytest

from video_core import block_shots
from video_core.concepts import ConceptShot, install_shot

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><style>
  html,body{{margin:0;width:1920px;height:1080px;overflow:hidden;background:#07070A}}
  #root{{position:absolute;inset:0;color:#F5F3EE;font-family:sans-serif}}
  #headline{{position:absolute;left:120px;top:420px;font-size:96px}}
</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="1"
     data-width="1920" data-height="1080" data-fps="30">
  <div id="headline">{text}</div>
</div>
<script>
// Seekable without gsap, which keeps this test offline: the renderer only needs a seek(t).
window.__framevelo = {{
  duration: 1, fps: 30,
  seek(t) {{
    var el = document.getElementById('headline');
    el.style.transform = 'translateX(' + (t * 700).toFixed(2) + 'px)';
    el.style.opacity = (0.2 + 0.8 * Math.min(1, t)).toFixed(3);
  }}
}};
</script>
</body></html>"""


def _shot(index=0, relevance=94.0, text="Authored shot") -> ConceptShot:
    return ConceptShot(index=index, html=PAGE.format(text=text), relevance=relevance,
                       blocks=[{"name": "data-chart", "relevance": relevance}],
                       headline=text)


def _verdict(score=92.0, passed=True, notes=""):
    return {"score": score, "passed": passed, "notes": notes}


def test_authored_shot_renders_through_the_directed_seam(tmp_path):
    install_shot(tmp_path, _shot(), _verdict())
    out, meta = block_shots.render_shot("sauce", 0, "Authored shot", 1.0, tmp_path, total=1)
    assert meta["layout"] == "directed", "the plate picker must be skipped for an authored shot"
    assert meta["relevance"] == 94.0
    assert out.is_file() and out.stat().st_size > 0
    probe = meta.get("probe") or {}
    assert probe.get("frames") == 30, f"expected 30 frames, probe said {probe}"


def test_every_beat_reads_its_own_authored_page(tmp_path):
    install_shot(tmp_path, _shot(index=0, text="First beat"), _verdict())
    install_shot(tmp_path, _shot(index=1, text="Second beat"), _verdict())
    first, _ = block_shots.directed_paths(tmp_path, 0)
    second, _ = block_shots.directed_paths(tmp_path, 1)
    assert first != second
    assert "First beat" in first.read_text(encoding="utf-8")
    assert "Second beat" in second.read_text(encoding="utf-8")


def test_an_episode_wide_pair_is_ignored_for_multi_shot_builds(tmp_path):
    (tmp_path / "index.html").write_text(PAGE.format(text="Once for the whole episode"),
                                         encoding="utf-8")
    (tmp_path / "directed.json").write_text(json.dumps({"relevance": 99, "verified": {"passed": True}}),
                                            encoding="utf-8")
    assert block_shots._directed_shot(tmp_path, 0, total=12) is None


def test_a_thin_authored_shot_never_reaches_the_renderer(tmp_path):
    with pytest.raises(block_shots.DirectedShotRejected, match="below the 90 floor"):
        install_shot(tmp_path, _shot(relevance=88.0), _verdict(score=88.0))
    assert block_shots._directed_shot(tmp_path, 0, total=1) is None


def test_a_shot_the_second_pass_rejected_never_reaches_the_renderer(tmp_path):
    with pytest.raises(block_shots.DirectedShotRejected, match="verification failed"):
        install_shot(tmp_path, _shot(), _verdict(score=91.0, passed=False, notes="says nothing"))


def test_second_pass_disagreement_is_a_rejection_not_a_correction(tmp_path):
    with pytest.raises(block_shots.DirectedShotRejected, match="apart"):
        install_shot(tmp_path, _shot(relevance=97.0), _verdict(score=90.5))


def test_an_unverified_record_on_disk_is_refused(tmp_path):
    page, meta_path = block_shots.directed_paths(tmp_path, 0)
    page.parent.mkdir(parents=True)
    page.write_text(PAGE.format(text="Smuggled in"), encoding="utf-8")
    meta_path.write_text(json.dumps({"relevance": 99, "verified": {"passed": False}}),
                         encoding="utf-8")
    with pytest.raises(block_shots.DirectedShotRejected, match="not verified"):
        block_shots._directed_shot(tmp_path, 0, total=1)


def test_a_beat_without_an_authored_shot_keeps_the_existing_path(tmp_path):
    html, meta = block_shots._shot_html("sauce", 3, "A beat with no authored shot", 4.0, 12)
    assert meta["layout"] != "directed"
    assert "data-composition-src" in html
