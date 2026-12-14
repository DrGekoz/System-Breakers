"""The concept engine: one schema, one validator, one shell, many shots.

These tests pin the rules that stop a thin shot reaching the channel: a shot needs a headline,
a real primitive with its data, and cue words that exist in the narration it will sit over. They
also prove the engine is deterministic and that three authored shots actually render.
"""
from __future__ import annotations

import pytest

from video_core import block_shots
from video_core.concepts import ConceptShot, build, install_shot, primitives
from video_core.concepts.schema import Beat, ShotSpec, validate

NARRATION_A = (
    "Microsoft released its monthly batch of security fixes on Tuesday, and the item in "
    "question is a patch for Internet Information Services, which is a web server that many "
    "applications sit behind."
)
NARRATION_B = (
    "The flaw was rated 9.8 out of ten, which is about as severe as this scale gets, and the "
    "exploit was public within hours."
)
NARRATION_C = (
    "The researcher who found it is based in Melbourne, and the find was reported to the vendor "
    "before any of this became public."
)


def _gauge_shot(index=0) -> ShotSpec:
    return ShotSpec(index=index, headline="A flaw in IIS", kicker="Release watch",
                    head_word="flaw", subs=[("Rated 9.8 out of ten.", "rated")],
                    chart="gauge", chart_args={"value": "9.8", "label": "Severity", "percent": 0.98},
                    chart_cue="ten", duration=6.0)


def test_a_complete_shot_validates_with_nothing_to_say():
    assert validate(_gauge_shot(), NARRATION_B) == []


def test_placeholder_copy_is_refused():
    spec = _gauge_shot()
    spec.headline = "Placeholder headline"
    issues = validate(spec, NARRATION_B)
    assert any("placeholder copy" in issue for issue in issues), issues


def test_a_cue_word_that_is_not_in_the_narration_is_refused():
    spec = _gauge_shot()
    spec.subs = [("Something else entirely.", "blockchain")]
    issues = validate(spec, NARRATION_B)
    assert any("blockchain" in issue and "absent" in issue for issue in issues), issues


def test_a_shot_without_a_primitive_is_refused():
    spec = _gauge_shot()
    spec.chart = ""
    assert any("no chart primitive" in issue for issue in validate(spec, NARRATION_B))


def test_an_unknown_primitive_names_the_known_ones():
    spec = _gauge_shot()
    spec.chart = "hologram"
    issues = validate(spec, NARRATION_B)
    assert any("unknown chart primitive" in issue and "gauge" in issue for issue in issues), issues


def test_a_primitive_missing_its_data_is_refused():
    spec = _gauge_shot()
    spec.chart_args = {"value": "9.8"}
    assert any("missing label" in issue for issue in validate(spec, NARRATION_B))


def test_a_stem_cue_matches_the_spoken_word():
    spec = _gauge_shot()
    spec.subs = [("One application of many.", "application")]
    spec.chart_cue = "services"
    assert validate(spec, NARRATION_A) == []


def test_a_cue_that_is_a_fragment_of_a_word_does_not_count():
    # "appli" is not a word the narrator says, so the entrance would never fire.
    spec = _gauge_shot()
    spec.subs = [("One application of many.", "appli")]
    assert any("absent" in issue for issue in validate(spec, NARRATION_B))


def test_building_the_same_spec_twice_gives_the_same_bytes():
    first = build(_gauge_shot(), NARRATION_B)
    second = build(_gauge_shot(), NARRATION_B)
    assert first == second
    assert 'id="headline"' in first and "window.__framevelo" in first


def test_every_primitive_renders_from_its_own_data():
    args = {
        "gauge": {"value": "9.8", "label": "Severity"},
        "bars": {"rows": [("One", 5, "aqua", ""), ("Two", 9, "amber", "")]},
        "timeline": {"steps": [("Before", False, ""), ("After", True, "")]},
        "fork": {"left": ("Stay", ""), "right": ("Go", "")},
        "flow": {"steps": [("One", "", False), ("Two", "", True)]},
        "versus": {"left": ("A", ["x"], "aqua"), "right": ("B", ["y"], "amber")},
        "elim": {"nots": ["No"], "reality": "Yes"},
        "matrix": {"columns": ["v1"], "rows": [("One", [True])]},
        "stat": {"value": "9.8", "label": "Severity"},
        "attribution": {"name": "A Person", "org": "An Org", "role": "Researcher", "loc": "Melbourne"},
        "one_of": {"total": "100", "highlight": "this one", "note": ""},
        "before_after": {"before": ("Then", ""), "after": ("Now", "")},
        "gap": {"track_a": ("A", "aqua"), "track_b": ("B", "amber")},
        "definition": {"term": "IIS", "body": "A web server."},
        "ubiquity": {"count": "millions", "label": "of them", "note": ""},
        "two_advisory": {"first": ("1", "A", "open"), "second": ("2", "B", "closed"), "note": ""},
    }
    assert sorted(args) == primitives.names(), "every registered primitive needs a fixture here"
    for name, data in args.items():
        html = primitives.render(name, data)
        assert html.strip(), f"primitive {name} rendered nothing"


def test_three_authored_shots_render_through_the_seam(tmp_path):
    specs = [
        (_gauge_shot(0), NARRATION_B),
        (ShotSpec(index=1, headline="Built into Windows", kicker="Release watch",
                  head_word="built", subs=[("One emergency batch.", "batch")],
                  chart="bars", chart_args={"rows": [("Routine", 4, "aqua", ""), ("Out-of-band", 9, "amber", "")]},
                  chart_cue="patch", duration=5.0), NARRATION_A),
        (ShotSpec(index=2, headline="Found in Melbourne", kicker="Attribution",
                  head_word="melbourne", subs=[("Reported before it was public.", "reported")],
                  chart="attribution", chart_args={"name": "A Person", "org": "An Org",
                                                   "role": "Researcher", "loc": "Melbourne"},
                  chart_cue="researcher", duration=5.0), NARRATION_C),
    ]
    for spec, narration in specs:
        html = build(spec, narration)
        install_shot(tmp_path, ConceptShot(index=spec.index, html=html, relevance=95.0,
                                           headline=spec.headline),
                     {"score": 94.0, "passed": True})
    for spec, narration in specs:
        out, meta = block_shots.render_shot("sauce", spec.index, narration[:80], spec.duration,
                                            tmp_path, total=len(specs))
        assert meta["layout"] == "directed"
        assert out.is_file() and out.stat().st_size > 0
        assert (meta.get("probe") or {}).get("frames") == round(spec.duration * 30)
