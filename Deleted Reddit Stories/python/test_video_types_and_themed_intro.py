"""Video-type taxonomy, per-type intro frames, and the themed-intro checklist gate."""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python")


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_taxonomy_has_two_top_level_types_and_submitted_subtypes():
    vt = load("video_types", "video_types.py")
    kids = vt.children("submitted_stories")
    for t in ("creepypasta", "released_files", "journal_entry", "internet_log", "urban_legend"):
        assert t in kids, t
    assert "confessions_real" in vt.VIDEO_TYPES


def test_classifier_puts_document_framing_in_released_files_not_a_stray_date():
    vt = load("video_types", "video_types.py")
    doc = ("CASE FILE 4.2 - RECOVERED FROM THE DEPARTMENT ARCHIVE. Incident report, page 3 of 11. "
           "Subject: M. Harlow. Transcript of interview follows. Do not distribute.")
    plain = ("It happened on 03/04/2019 in my home town. We were kids. Nothing else notable "
             "happened that night and nothing was ever recorded.")
    assert vt.classify({"title": "Recovered archive file"}, doc) == "released_files"
    assert vt.classify({"title": "The house on my street"}, plain) != "released_files"


def test_every_type_has_a_reality_frame_and_the_documented_one_is_released_files():
    vt = load("video_types", "video_types.py")
    for tid in vt.VIDEO_TYPES:
        assert vt.intro_for(tid).get("reality_frame"), tid
    assert vt.intro_for("released_files")["reality_frame"] == "documented"
    assert vt.intro_for("creepypasta")["reality_frame"] in ("unknown", "")


def test_released_files_uses_standard_story_visuals():
    vt = load("video_types", "video_types.py")
    spec = vt.intro_for("released_files")
    assert "standard story text card" in spec["visual"]
    assert not spec["labels"]


def test_intro_frame_brief_states_unknown_and_documented():
    m = load("packaging", "make_episode_packaging.py")
    unk = m.intro_frame_brief("creepypasta", False).casefold()
    assert "cannot verify" in unk and "real" in unk
    # the brief INSTRUCTS the model never to call them fiction; the *generated*
    # intro is what must not contain the word - enforced by _themed_intro_gate
    assert "never call it fiction" in unk
    doc = m.intro_frame_brief("released_files", False).casefold()
    assert "recovered" in doc and "not changed" in doc
    assert "confessions" in m.intro_frame_brief("", True).casefold()


def test_build_intro_accepts_a_theme_and_injects_the_frame_into_the_prompt():
    m = load("packaging2", "make_episode_packaging.py")
    seen = {}

    def fake(prompt, **kw):
        seen["prompt"] = prompt
        return ("Welcome back. We cannot verify any of this, so we will treat it as real just in case. "
                "Tonight, about 1 hour of disturbing Reddit stories. Goodness gracious do we have posts. "
                "These are haunting, chilling, unsettling, and just downright grim. Thank you for the "
                "headphones tip, please like, comment and subscribe before the end of the year. "
                "Lock your doors and pour something warm.")

    m.local_llm = fake
    try:
        m.build_intro([], "linked-real", 3600, theme="creepypasta", current_subscriber_count=12345)
    except RuntimeError:
        # The canned reply does not satisfy build_intro's strict intro validators
        # (keyword order, CTA, length). The point under test is the PROMPT: does it
        # carry this theme's reality frame? That is asserted below.
        pass
    assert "cannot verify" in seen["prompt"].casefold()
    assert "never call it fiction" in seen["prompt"].casefold()


def test_themed_intro_gate_cases():
    m = load("pipeline", "master_episode_pipeline.py")
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        cases = [
            ("creepypasta", "unknown",
             "We cannot verify any of this, so we treat it as real just in case.", True),
            ("creepypasta", "unknown", "Welcome back to the channel.", False),
            ("creepypasta", "unknown", "We cannot verify this account. We never call it fiction.", True),
            ("released_files", "documented",
             "What follows was recovered from files. We have not changed anything.", True),
            ("released_files", "documented",
             "We received these files as documents. We have not changed a single word.", True),
            ("released_files", "documented", "Here are stories we were sent.", False),
            ("", "", "Anything at all.", True),
            ("", "", "These are fictional tales.", False),
        ]
        for theme, frame, intro, want in cases:
            (ep / "narrative_config.json").write_text(
                json.dumps({"video_type": theme, "intro_reality_frame": frame, "intro": intro}),
                encoding="utf-8")
            got, _ = m._themed_intro_gate(ep)
            assert got is want, (theme, frame, intro, got, want)


def test_every_queued_story_episode_carries_a_theme_and_kinds_alternate():
    q = load("episode_queue", "episode_queue.py")
    eps = sorted(q.load())
    themes = [q.episode_theme(e) for e in eps]
    modes = [q.episode_type(e) for e in eps]
    qa = load("queue_admin", "queue_admin.py")
    kinds = [t or m for t, m in zip(themes, modes)]
    assert qa.alternation_ok(kinds), kinds
    assert len(set(kinds)) >= 3, set(kinds)
    assert all(t for e, t in zip(eps, themes) if q.episode_type(e) == "reddit_stories_submitted")


if __name__ == "__main__":
    test_taxonomy_has_two_top_level_types_and_submitted_subtypes()
    test_classifier_puts_document_framing_in_released_files_not_a_stray_date()
    test_every_type_has_a_reality_frame_and_the_documented_one_is_released_files()
    test_released_files_uses_standard_story_visuals()
    test_intro_frame_brief_states_unknown_and_documented()
    test_build_intro_accepts_a_theme_and_injects_the_frame_into_the_prompt()
    test_themed_intro_gate_cases()
    test_every_queued_story_episode_carries_a_theme_and_kinds_alternate()
    print("8 video-type / themed-intro checks passed")
