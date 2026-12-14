

def test_truncated_verdicts_are_salvaged_without_partial_entries():
    from video_core.llm import _close_truncated
    raw = ('{"verdicts":[{"i":13,"fits":false,"why":"Agents board.","swap":null},'
           '{"i":14,"fits":true,"why":"ok","swap":null},{"i":15,"fits":fa')
    out = _close_truncated(raw)
    assert [v["i"] for v in out["verdicts"]] == [13, 14]
    assert all("fits" in v for v in out["verdicts"])


def test_a_complete_object_is_returned_unchanged_by_the_salvage():
    from video_core.llm import _close_truncated
    assert _close_truncated('{"verdicts":[{"i":1,"fits":true}]}') == {"verdicts": [{"i": 1, "fits": True}]}


def test_garbage_is_not_invented_into_json():
    from video_core.llm import _close_truncated
    assert _close_truncated("the model rambled instead of answering") is None
