import sys
import warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dialogue_fx as dfx

def test_unmatched_sound_plan_quote_is_warned_and_skipped():
    text = "The classifier rendered this phrase as plain narration."
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        plan = dfx.plan_paragraph(
            text, fx=dfx.DEFAULT_FX,
            quote_fx=[{"quote_index": 1, "quote": "not present", "preset": "hall"}],
            indexed_runs=[("narration", text, None)])
    assert len(plan.parts) == 1
    assert plan.parts[0]["kind"] == "narration"
    assert any("Ignoring ungrounded Dialogue-FX quote_index 1" in str(w.message)
               for w in caught)
