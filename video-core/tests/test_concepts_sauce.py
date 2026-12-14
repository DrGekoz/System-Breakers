"""The Sauce pack: a tool lands in one band of a locked stack, and the band is the only thing
that moves between shots.

The proof here is the three-section render: three shots, the same stack, a different band lit
each time, all on identical geometry. Plus the negative case - a show with no pack keeps the
plate engine, so migrating one show cannot change another.
"""
from __future__ import annotations

import pytest

from video_core import block_shots
from video_core.concepts import ConceptShot, build, install_shot
from video_core.concepts import spine
from video_core.concepts.packs import pack_for
from video_core.concepts.packs import sauce

NARRATION = (
    "The wrapper does the fast part for you, and underneath it the framework is doing the real "
    "work, because the runtime is what actually executes the call. The ecosystem keeps it alive "
    "with funding and a registry."
)


def test_a_role_lands_in_its_band():
    assert spine.band_for("framework") == 2
    assert spine.band_for("runtime") == 3
    assert spine.band_for("wrapper") == 1
    assert spine.band_for("plugin") == 1
    assert spine.band_for("ecosystem") == 4
    assert spine.band_for("interface") == 0
    assert spine.band_for("something nobody has classified") == 2


def test_the_stack_lights_exactly_one_band_and_keeps_its_geometry():
    html = spine.stack(2, {2: "A Framework"})
    spine.assert_locked(html)
    assert html.count('data-lit=') == 1
    assert "A Framework" in html


def test_a_moved_band_is_a_hard_failure():
    html = spine.stack(2).replace("top:222px", "top:240px", 1)
    with pytest.raises(ValueError, match="moved"):
        spine.assert_locked(html)


def test_the_pack_is_only_available_for_migrated_shows():
    assert pack_for("sauce") is not None
    assert pack_for("iceberg") is None, "an unmigrated show must keep the existing engine"


def test_a_tool_shot_puts_the_tool_in_its_own_band():
    tool = sauce.SauceTool(name="A Framework", role="framework")
    spec = sauce.tool_spec(0, "What is really running", tool, duration=6.0,
                           subs=[("The wrapper does the fast part.", "wrapper")],
                           chart_cue="framework")
    html = build(spec, NARRATION, brand_label=sauce.LABEL)
    sauce.verify(spec)
    assert 'data-lit="framework"' in html
    assert "A FRAMEWORK" in html.upper()


def test_the_three_section_proof_lights_a_different_band_each_time(tmp_path):
    sections = [
        sauce.SauceTool(name="A Wrapper", role="wrapper"),
        sauce.SauceTool(name="A Framework", role="framework"),
        sauce.SauceTool(name="A Runtime", role="runtime"),
    ]
    cues = [("The wrapper does the fast part.", "wrapper"),
            ("The framework is doing the real work.", "framework"),
            ("The runtime executes the call.", "runtime")]
    specs = []
    for index, (tool, sub) in enumerate(zip(sections, cues)):
        spec = sauce.tool_spec(index, f"{tool.name} sits here", tool, duration=4.0,
                               subs=[sub], chart_cue=tool.role)
        html = build(spec, NARRATION, brand_label=sauce.LABEL)
        install_shot(tmp_path, ConceptShot(index=index, html=html, relevance=95.0,
                                           headline=spec.headline),
                     {"score": 94.0, "passed": True})
        specs.append(spec)

    lit = []
    for spec in specs:
        out, meta = block_shots.render_shot("sauce", spec.index, NARRATION[:60], spec.duration,
                                            tmp_path, total=len(specs))
        assert meta["layout"] == "directed"
        assert out.is_file() and out.stat().st_size > 0
        lit.append(spec.chart_html.split('data-lit="')[1].split('"')[0])
    assert lit == ["wrapper", "framework", "runtime"], f"lit bands were {lit}"


def test_an_unauthored_beat_still_falls_back_to_the_plate_path(tmp_path):
    assert block_shots._directed_shot(tmp_path, 7, total=9) is None
    html, meta = block_shots._shot_html("sauce", 7, "A beat nobody authored", 4.0, 9)
    assert meta["layout"] != "directed"
