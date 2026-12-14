"""Namespacing tests: id attributes, literal references, CSS selectors, and the two corruption
edge cases (hex-colour prefix and a DOM id equal to the composition id)."""

from __future__ import annotations

from video_core.timeline_assembly import namespace_ids


def test_id_attribute_namespaced() -> None:
    text = '<div id="e0"></div>'
    out, n = namespace_ids(text, "s_")
    assert n == 1
    assert 'id="s_e0"' in out
    assert 'id="e0"' not in out


def test_hex_colour_literal_survives_hex_prefix_id() -> None:
    # A short id like `e8` is a prefix of a 6-digit hex colour `#e8eef7`.
    # Namespacing must not corrupt the colour into `#s_e8eef7`.
    text = '<div id="e8"></div><style>.x{color:#e8eef7}</style>'
    out, n = namespace_ids(text, "s_")
    assert n == 1
    assert 'id="s_e8"' in out
    assert "#e8eef7" in out
    assert "s_e8eef7" not in out


def test_composition_id_never_renamed_when_equal_to_dom_id() -> None:
    # A DOM id equal to the composition id must not drag the composition id along:
    # `data-composition-id="same"` contains the substring `id="same"`, which a bare
    # str.replace would rewrite and break the renderer's seek key.
    text = '<div id="same" data-composition-id="same"></div>'
    out, n = namespace_ids(text, "s_")
    assert n == 1
    assert 'id="s_same"' in out
    assert 'data-composition-id="same"' in out
    assert 'data-composition-id="s_same"' not in out


def test_plan_id_literal_rewritten_in_script() -> None:
    text = (
        '<div id="e0"></div>'
        "<script>const PLAN=[{\"id\":\"e0\"}];document.getElementById(PLAN[0].id)</script>"
    )
    out, _ = namespace_ids(text, "s_")
    assert 'id="s_e0"' in out
    assert '"id":"s_e0"' in out


def test_getelementbyid_rewritten() -> None:
    text = '<div id="e1"></div><script>document.getElementById("e1")</script>'
    out, _ = namespace_ids(text, "s_")
    assert 'getElementById("s_e1")' in out


def test_css_selector_rewritten_but_not_hex_colour() -> None:
    text = '<div id="e2"></div><style>#e2{opacity:0}.x{background:#e2e2e2}</style>'
    out, _ = namespace_ids(text, "s_")
    assert "#s_e2{" in out
    assert "#e2e2e2" in out  # unrelated hex colour untouched
