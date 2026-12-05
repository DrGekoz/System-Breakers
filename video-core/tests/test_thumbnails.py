"""Thumbnail tests: the shared rules module does the drawing, not PIL.

Hermetic only: no network, no image generation. ``yt_thumbnail_rules.make`` is
monkeypatched so the wiring can be asserted without invoking Codex.
"""

from __future__ import annotations

import json

import pytest

from video_core import thumbnails
from video_core.thumbnails import R as rules

HOOK = ("I Built a Linux Server in My Basement. Then the power died and every VM "
        "went dark in front of my family.")
TITLE = "I Built a Linux Server in My Basement."

REFS = [{
    "file": "angry__hoodie.png",
    "path": "F:/refs/angry__hoodie.png",
    "expression": "angry",
    "outfit": "hoodie",
    "pose": "straight",
    "use_when": "Furious - for outages, sabotage and betrayal.",
}]


class FakeLLM:
    def __init__(self, payload: dict | None = None, words: str = "NONE") -> None:
        self.payload = payload or {}
        self.words = words
        self.prompts: list[str] = []

    def json_call(self, system, user, temperature=0.6, max_tokens=None):
        self.prompts.append(user)
        return dict(self.payload)

    def chat(self, system, user, temperature=None, max_tokens=None):
        return self.words


@pytest.fixture()
def ref_file(tmp_path):
    """A stand-in for the approved reference photo (only existence is checked)."""
    path = tmp_path / "angry__hoodie.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return path


# ---------------------------------------------------------------------------
# phrase rules
# ---------------------------------------------------------------------------

def test_phrase_repeating_the_title_is_rejected():
    with pytest.raises(rules.PhraseRejected):
        rules.check_phrase(TITLE, "LINUX SERVER")


def test_phrase_longer_than_three_words_is_rejected():
    with pytest.raises(rules.PhraseRejected):
        rules.check_phrase("A different title entirely", "ONE TWO THREE FOUR")


def test_no_text_is_a_valid_answer():
    assert rules.check_phrase(TITLE, "") == ""


# ---------------------------------------------------------------------------
# select_creative
# ---------------------------------------------------------------------------

def test_select_creative_returns_ref_words_subject_and_background():
    llm = FakeLLM({"ref": "angry__hoodie.png", "text": "NOT AGAIN",
                   "subject": "A basement server rack going dark, one red LED left"})
    choice = thumbnails.select_creative(llm, "radio", HOOK, REFS)
    assert choice["ref"] == "angry__hoodie.png"
    assert choice["subject"].startswith("A basement server rack")
    assert set(choice) >= {"ref", "text", "subject", "background"}
    assert "broadcast news graphic" in choice["background"]
    # the 2-5 word instruction is gone; the ask is 0-3 words or NONE
    assert "0 to 3 words" in llm.prompts[0]
    assert "2 to 5" not in llm.prompts[0]


def test_select_creative_never_lets_the_words_repeat_the_title():
    llm = FakeLLM({"ref": "angry__hoodie.png", "text": "LINUX SERVER",
                   "subject": "A basement server bursting into flames"})
    choice = thumbnails.select_creative(llm, "radio", HOOK, REFS)
    assert choice["text"] != "LINUX SERVER"
    assert len(rules.words_of(choice["text"])) <= 3
    assert rules.title_overlap(TITLE, choice["text"]) < 0.5


def test_select_creative_none_means_no_on_image_text():
    llm = FakeLLM({"ref": "angry__hoodie.png", "text": "NONE",
                   "subject": "A server rack going dark"})
    assert thumbnails.select_creative(llm, "radio", HOOK, REFS)["text"] == ""


def test_select_creative_falls_back_to_the_first_ref_when_the_model_invents_one():
    llm = FakeLLM({"ref": "not_a_real_file.png", "text": "NONE", "subject": ""})
    choice = thumbnails.select_creative(llm, "radio", HOOK, REFS)
    assert choice["ref"] == "angry__hoodie.png"
    assert choice["subject"]  # derived from the hook, never empty


# ---------------------------------------------------------------------------
# make_thumbnail wiring
# ---------------------------------------------------------------------------

def test_make_thumbnail_is_wired_to_the_shared_rules_module(tmp_path, monkeypatch, ref_file):
    calls: list[dict] = []

    def fake_make(**kwargs):
        calls.append(kwargs)
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return {"path": str(out), "phrase": kwargs.get("phrase") or "",
                "model": rules.MODEL, "quality": rules.QUALITY, "seconds": 1.0}

    monkeypatch.setattr(thumbnails, "load_refs", lambda: [dict(REFS[0], path=str(ref_file))])
    monkeypatch.setattr(thumbnails.R, "make", fake_make)

    creative = {"ref": "angry__hoodie.png", "text": "NOT AGAIN",
                "subject": "A basement server rack going dark"}
    out = thumbnails.make_thumbnail(FakeLLM(), "radio", HOOK, tmp_path / "thumbs",
                                    "ep-007", creative=creative)

    assert len(calls) == 1, "exactly one image call per thumbnail"
    call = calls[0]
    assert call["show"] == "radio"
    assert call["title"] == TITLE
    assert HOOK.split(".")[0] in call["hook"]
    assert call["subject"] == "A basement server rack going dark"
    assert call["aspect"] == "16:9"
    assert call["max_words"] == 3
    assert call["phrase"] == "NOT AGAIN"
    assert callable(call["llm_call"])
    assert "broadcast news graphic" in call["extra_style"]
    assert call["out_path"].name == "ep-007_thumb.png"
    assert not call.get("wordmark"), "no extra branding sneaked in"

    (ref,) = call["refs"]
    assert ref["role"] == "identity"
    assert ref["path"].endswith("angry__hoodie.png")
    assert "host" in ref["note"].lower()

    assert out.name == "ep-007_thumb.png"

    sidecar = json.loads((tmp_path / "thumbs" / "ep-007_thumb.json").read_text(encoding="utf-8"))
    assert sidecar["ref"]["file"] == "angry__hoodie.png"
    assert sidecar["subject"] == "A basement server rack going dark"
    assert sidecar["phrase"] == "NOT AGAIN"
    assert sidecar["prompt"].endswith("ep-007_thumb_prompt.txt")
    assert sidecar["choice"]["text"] == "NOT AGAIN"


def test_make_thumbnail_passes_no_phrase_when_the_director_says_none(tmp_path, monkeypatch,
                                                                    ref_file):
    seen: dict = {}

    def fake_make(**kwargs):
        seen.update(kwargs)
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return {"path": str(out)}

    monkeypatch.setattr(thumbnails, "load_refs", lambda: [dict(REFS[0], path=str(ref_file))])
    monkeypatch.setattr(thumbnails.R, "make", fake_make)

    creative = {"ref": "angry__hoodie.png", "text": "", "subject": "A dying server rack"}
    thumbnails.make_thumbnail(FakeLLM(), "radio", HOOK, tmp_path, "ep-008", creative=creative)

    assert seen["phrase"] is None, "no words decided -> let the rules choose (they may say NONE)"


def test_make_thumbnail_accepts_a_legacy_cached_plan_without_subject(tmp_path, monkeypatch,
                                                                     ref_file):
    seen: dict = {}

    def fake_make(**kwargs):
        seen.update(kwargs)
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return {"path": str(out)}

    monkeypatch.setattr(thumbnails, "load_refs", lambda: [dict(REFS[0], path=str(ref_file))])
    monkeypatch.setattr(thumbnails.R, "make", fake_make)

    legacy = {"ref": "angry__hoodie.png", "text": "NEW DROP", "background": "dark slabs"}
    path = thumbnails.make_thumbnail(FakeLLM(), "radio", HOOK, tmp_path, "ep-009",
                                     creative=legacy)
    assert path.name == "ep-009_thumb.png"
    assert seen["subject"], "a subject is always present"
    assert len(rules.words_of(seen["phrase"] or "")) <= 3


def test_make_thumbnail_requires_approved_refs(tmp_path, monkeypatch):
    monkeypatch.setattr(thumbnails, "load_refs", lambda: [])
    with pytest.raises(RuntimeError, match="no thumbnail references"):
        thumbnails.make_thumbnail(FakeLLM(), "radio", HOOK, tmp_path, "ep-010")


# ---------------------------------------------------------------------------
# the PIL path is gone
# ---------------------------------------------------------------------------

def test_compose_thumbnail_is_retired_with_a_loud_error(tmp_path):
    with pytest.raises(RuntimeError, match="rendered whole by the image model"):
        thumbnails.compose_thumbnail(None, None, "TEXT", "radio", tmp_path / "x.jpg")


def test_no_pil_composition_helpers_remain():
    for gone in ("cut_out", "generate_background", "_font", "_wrap"):
        assert not hasattr(thumbnails, gone), f"{gone} was PIL composition and must be gone"
