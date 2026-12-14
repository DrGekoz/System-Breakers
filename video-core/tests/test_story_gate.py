"""The one-story rule: one article per Radio episode, and every source link proven to be about it.

The failure this pins is real and shipped: ep001 of GEKZ Radio covered a China space-weapon test, a
Palantir holiday party, a cryptography story and a Bluetooth how-to in one 15-minute episode, with
all four in the description. Joe's rule (2026-12-07) is that a source link may only appear when it
has been verified to be the same story, and the script may not name anything outside that research.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_core import radio  # noqa: E402

ARTICLE = {
    "title": "Brooklyn arts space faces backlash after hosting Palantir holiday party",
    "url": "https://www.theverge.com/ai/1050956/brooklyn-art-space-palantir-party",
    "summary": ("Pioneer Works, a non-profit arts venue in Red Hook, Brooklyn, apologised after "
                "hosting Palantir's holiday party. Artists including DJ Haram spoke out, the Press "
                "Play festival was cancelled, and a security guard was arrested for assaulting a "
                "reporter covering the protest outside the venue."),
}

SAME_STORY_BODY = ("Pioneer Works has apologised for hosting Palantir's holiday party in Red Hook, "
                   "Brooklyn. Artists including DJ Haram spoke out against the venue, the Press Play "
                   "festival was cancelled and a security guard was arrested outside.")

OFF_STORY_BODY = ("The NSA has advised agencies to move to quantum-safe cryptography now. The agency "
                  "said the migration should begin immediately because stored traffic can be "
                  "decrypted later by a future quantum computer.")


def test_same_story_candidate_is_verified():
    anchors = radio.story_anchors(ARTICLE)
    row = radio.verify_candidate("https://example.com/arts/pioneer-works-palantir",
                                 "Pioneer Works apology over Palantir party", SAME_STORY_BODY, anchors)
    assert row["ok"] is True
    assert len(row["matched_anchor_terms"]) >= 2
    assert "Pioneer" in " ".join(row["matched_proper"]) or row["matched_proper"]


def test_off_story_candidate_is_rejected_with_a_reason():
    anchors = radio.story_anchors(ARTICLE)
    row = radio.verify_candidate("https://example.com/security/nsa-quantum",
                                 "NSA tells agencies to move to quantum-safe crypto", OFF_STORY_BODY, anchors)
    assert row["ok"] is False
    assert "headline terms" in row["reason"] or "named subject" in row["reason"]


def test_a_hub_is_never_coverage():
    anchors = radio.story_anchors(ARTICLE)
    for url in ("https://www.theverge.com/", "https://example.com/tag/palantir"):
        row = radio.verify_candidate(url, "Latest news", SAME_STORY_BODY, anchors)
        assert row["ok"] is False


def test_seed_is_accepted_by_definition_but_recorded():
    anchors = radio.story_anchors(ARTICLE)
    row = radio.verify_candidate(ARTICLE["url"], ARTICLE["title"], ARTICLE["summary"], anchors, is_seed=True)
    assert row["ok"] is True and row["seed"] is True


def test_research_keeps_only_same_story_sources(monkeypatch):
    hits = [
        {"url": "https://example.com/arts/pioneer-works-palantir", "title": "Pioneer Works apology"},
        {"url": "https://example.com/security/nsa-quantum", "title": "NSA quantum crypto"},
    ]
    bodies = {
        hits[0]["url"]: SAME_STORY_BODY,
        hits[1]["url"]: OFF_STORY_BODY,
        ARTICLE["url"]: "",
    }

    class StubLLM:
        def json_call(self, system, user, **kw):  # noqa: ARG002
            if "plan research" in system:
                return {"queries": ["pioneer works palantir party"]}
            return {"claims": [], "timeline": [], "numbers": [], "quotes": []}

    monkeypatch.setattr(radio, "_web_search", lambda q, limit=8: list(hits))
    monkeypatch.setattr(radio, "_extract", lambda url, limit=4000: bodies.get(url, ""))
    dossier = radio.research(ARTICLE, StubLLM(), llm_subqueries=1, gap_rounds=0)
    urls = [row["url"] for row in dossier.sources]
    assert urls == [ARTICLE["url"], hits[0]["url"]]
    assert any(row["url"] == hits[1]["url"] for row in dossier.rejected)
    assert dossier.entities  # corpus vocabulary for the off-story gate


def test_off_story_entities_flags_a_name_the_research_never_had():
    known = set(radio._terms(ARTICLE["summary"])) | set(radio._terms(ARTICLE["title"]))
    script = ("Pioneer Works apologised to the artists of Red Hook after the party. "
              "Meanwhile a company called NvidiaX said the whole thing was fine.")
    flagged = radio.off_story_entities(script, known)
    assert "NvidiaX" in flagged
    assert "Pioneer" not in flagged


def _dossier():
    d = radio.Dossier(question=ARTICLE["title"])
    d.sources = [{"id": "S1", "url": ARTICLE["url"], "title": ARTICLE["title"]},
                 {"id": "S2", "url": "https://example.com/arts/pioneer-works-palantir",
                  "title": "Pioneer Works apology"}]
    d.entities = sorted(set(radio._terms(ARTICLE["title"] + " " + ARTICLE["summary"]))
                        | {"pioneer", "works", "palantir", "brooklyn", "venue", "artists", "haram",
                           "resident", "dj", "press", "play", "festival", "guard", "protest"})
    return d


GOOD = {
    "cold_open": ("Pioneer Works in Brooklyn has apologised after it rented its hall to Palantir for "
                  "a holiday party, and the fallout has cost the venue more than a bad night."),
    "sections": [
        {"heading": "The party", "source_id": "S1",
         "paragraphs": [("The non-profit arts venue in Red Hook confirmed the booking and apologised publicly. "
                         "Palantir, the data analytics firm, used the hall for a holiday party while staff "
                         "say they only learned who was renting the space during load-in.")]},
        {"heading": "The artists", "source_id": "S2",
         "paragraphs": [("Resident DJ Haram and dozens of other artists spoke out against the venue and "
                         "asked it to explain the booking. The Press Play literary festival was cancelled "
                         "as the criticism grew, and a guard was arrested outside during the protest.")]},
    ],
    "sign_off": ("That is the story for today, and this has been GEKZ Radio."),
}


def test_decode_story_accepts_one_story_script():
    blocks, total = radio.decode_story(GOOD, _dossier(), 120)
    assert blocks[0]["kind"] == "cold_open"
    assert [b["kind"] for b in blocks[-1:]] == ["sign_off"]
    assert total > 80
    assert {b["source_id"] for b in blocks if b["kind"] == "item"} == {"S1", "S2"}


def test_decode_story_rejects_an_unknown_source_id():
    bad = json.loads(json.dumps(GOOD))
    bad["sections"][0]["source_id"] = "S9"
    with pytest.raises(ValueError, match="unknown source_id"):
        radio.decode_story(bad, _dossier(), 120)


def test_decode_story_rejects_drift_onto_another_story():
    bad = json.loads(json.dumps(GOOD))
    bad["sections"][1]["paragraphs"].append(
        "Separately, OpenAI and Anthropic both said the new cryptography vulnerabilities are not an "
        "immediate threat to their systems, according to TechCrunch.")
    with pytest.raises(ValueError, match="not in the verified research"):
        radio.decode_story(bad, _dossier(), 120)


def test_decode_story_rejects_a_repeated_paragraph():
    bad = json.loads(json.dumps(GOOD))
    bad["sections"][1]["paragraphs"].append(bad["sections"][0]["paragraphs"][0])
    with pytest.raises(ValueError, match="repeated"):
        radio.decode_story(bad, _dossier(), 120)


def test_decode_story_rejects_the_wrong_length():
    with pytest.raises(ValueError, match="spoken words"):
        radio.decode_story(GOOD, _dossier(), 900)
