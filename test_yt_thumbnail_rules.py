"""Regression tests for the shared thumbnail hard rules.

No network, no image generation: the Codex route is exercised only through
mocked subprocess calls.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yt_thumbnail_rules as R  # noqa: E402


# ---------------------------------------------------------------- phrase rules

def test_three_word_hook_passes():
    assert R.check_phrase("Bank forgot twelve million dollars", "NOBODY NOTICED") == "NOBODY NOTICED"


def test_no_text_is_allowed():
    assert R.check_phrase("Bank forgot twelve million dollars", "") == R.NO_TEXT
    assert R.check_phrase("Bank forgot twelve million dollars", "   ") == R.NO_TEXT


def test_four_words_rejected():
    with pytest.raises(R.PhraseRejected):
        R.check_phrase("Anything at all", "ONE TWO THREE FOUR")


def test_title_repeat_rejected():
    title = "The Bank That Forgot 12 Million Dollars"
    with pytest.raises(R.PhraseRejected):
        R.check_phrase(title, "FORGOT MILLION DOLLARS")


def test_additive_phrase_passes():
    title = "The Bank That Forgot 12 Million Dollars"
    assert R.check_phrase(title, "STILL MISSING") == "STILL MISSING"


def test_overlap_is_measured_on_content_words_only():
    title = "The Man Who Sold The House"
    assert R.title_overlap(title, "SOLD HOUSE") == 1.0
    assert R.title_overlap(title, "NOBODY KNEW") == 0.0


def test_derive_phrase_avoids_title_words():
    phrase = R.derive_phrase("The Bank That Forgot 12 Million Dollars",
                             "a dormant account nobody has touched since 1998",
                             "a vault door hanging open in the dark")
    for word in R.words_of(phrase):
        assert word.casefold() not in R._content_tokens("The Bank That Forgot 12 Million Dollars")


def test_derive_phrase_returns_empty_when_everything_repeats():
    title = "Vault Door Hanging Open"
    assert R.derive_phrase(title, title, title) == R.NO_TEXT


# ---------------------------------------------------------------- prompt build

def test_prompt_carries_every_hard_rule():
    prompt = R.build_prompt(show="Split Node", title="T", hook="h", subject="s", phrase="X")
    for needle in ("NEVER repeat the title", "ONE idea per thumbnail",
                   "BIGGER than instinct suggests", "1-3 words",
                   "never heard of the channel", "Contrast beats saturation"):
        assert needle in prompt


def test_prompt_states_no_text_when_phrase_empty():
    prompt = R.build_prompt(show="Split Node", title="T", hook="h", subject="s", phrase="")
    assert "TEXT:\n  None." in prompt
    assert "No words, letters, numbers" in prompt


def test_prompt_quotes_the_phrase_exactly():
    prompt = R.build_prompt(show="S", title="T", hook="h", subject="s", phrase="STILL MISSING")
    assert '"STILL MISSING"' in prompt
    assert "there is\n  no later text step" in prompt or "no later text step" in prompt


def test_prompt_instructs_each_reference_role():
    prompt = R.build_prompt(show="S", title="T", hook="h", subject="s", phrase="",
                            refs=[{"path": "C:/x/face.png", "role": "identity"},
                                  {"path": "C:/x/logo.png", "role": "logo"}])
    assert "face.png is an IDENTITY reference" in prompt
    assert "do NOT copy its background" in prompt or "Do NOT copy its background" in prompt
    assert "logo.png is the channel/product LOGO" in prompt


def test_vertical_aspect_is_requested():
    prompt = R.build_prompt(show="S", title="T", hook="h", subject="s", phrase="", aspect="9:16")
    assert "9:16 vertical portrait" in prompt


# ---------------------------------------------------------------- generation

def test_generate_uses_the_codex_route_only(tmp_path, monkeypatch):
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        # The wrapper writes its PNG into --outdir; emulate that with noise so the
        # file is genuinely above the "usable image" size floor.
        import os as _os
        outdir = Path(cmd[cmd.index("--outdir") + 1])
        from PIL import Image
        Image.frombytes("RGB", (2048, 1152), _os.urandom(2048 * 1152 * 3)).save(outdir / "thumb.png")

        class R_:
            returncode = 0
            stdout = '{"backend": "cliproxyapi"}\n'
            stderr = ""
        return R_()

    monkeypatch.setattr(R.subprocess, "run", fake_run)
    out = tmp_path / "t.png"
    R.generate("p", out, refs=[{"path": str(tmp_path / "ref.png"), "role": "identity"}])
    cmd = calls["cmd"]
    assert "--model" in cmd and "gpt-image-2.5-sunburst" in cmd
    assert cmd[cmd.index("--quality") + 1] == "max"
    assert "--opaque" in cmd
    assert out.is_file() and out.with_suffix(".jpg").is_file()


def test_generate_fails_loudly_without_a_png(tmp_path, monkeypatch):
    class R_:
        returncode = 0
        stdout = ""
        stderr = ""
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: R_())
    with pytest.raises(R.ThumbnailError):
        R.generate("p", tmp_path / "t.png")


def test_validate_rejects_wrong_size(tmp_path):
    from PIL import Image
    p = tmp_path / "small.png"
    Image.new("RGB", (640, 360), (0, 0, 0)).save(p)
    with pytest.raises(R.ThumbnailError):
        R.validate(p)


def test_normalize_produces_youtubesizes(tmp_path):
    from PIL import Image
    src = tmp_path / "raw.png"
    Image.new("RGB", (1672, 941), (30, 30, 40)).save(src)
    R.normalize(src, tmp_path / "out.png")
    with Image.open(tmp_path / "out.png") as im:
        assert im.size == (1280, 720)
    assert (tmp_path / "out.jpg").stat().st_size <= R.MAX_JPEG_BYTES
