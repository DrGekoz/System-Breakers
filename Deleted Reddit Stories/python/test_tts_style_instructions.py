"""Sentence-level DRS style and action regression tests."""
from __future__ import annotations
import sys, json, hashlib
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import tts_style_instructions as styles
import tts_style_stage
import tts_client
from unittest.mock import patch


def test_full_story_context_is_verbatim_and_missing_story_fails_closed():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ep=Path(tmp)
        (ep/'story_02_transcript.txt').write_text('Full story opening. Full story conclusion.',encoding='utf-8')
        (ep/'story_02_comments_transcript.txt').write_text('First comment. Last comment.',encoding='utf-8')
        context=tts_style_stage.full_story_context(ep,'story_02_comments',{'story_title':'title'})
        assert 'Full story opening. Full story conclusion.' in context
        assert 'First comment. Last comment.' in context
        try:
            tts_style_stage.full_story_context(ep,'story_03_comments',{'story_title':'title'})
        except RuntimeError:
            pass
        else:
            raise AssertionError('missing full source was accepted')


def test_generate_plan_raises_clear_error_on_non_chat_response_shape():
    import urllib.request
    import drs_llm_config
    class FakeResponse:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps({"error": {"message": "service busy", "code": "overloaded"}}).encode()
    captured = {}
    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        return FakeResponse()
    with patch.object(drs_llm_config, "configure_drs_llm", return_value={"completion_url": "http://test/v1/chat/completions"}), \
         patch.object(drs_llm_config, "verify_loaded_model", return_value={"model": "test-model"}), \
         patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
        try:
            styles.generate_plan("One sentence.", segment="intro", episode_type="story")
        except ValueError as exc:
            assert "missing choices[0].message.content" in str(exc)
            assert "overloaded" in str(exc)
        else:
            raise AssertionError("non-chat completion response accepted")
    assert captured["url"] == "http://test/v1/chat/completions"


def test_generate_plan_uses_schema_and_retries_malformed_json():
    import urllib.request
    import drs_llm_config

    class FakeResponse:
        status = 200
        def __init__(self, content):
            self.content = content
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self):
            return json.dumps({"choices": [{"message": {"content": self.content}}]}).encode()

    valid = json.dumps({"version": styles.SCHEMA_VERSION, "sentences": [
        {"index": 1, "text": "One line.", "style": "Measured and tense.", "action": None}
    ]})
    replies = ["Here is the JSON you requested: " + valid, valid]
    sent = []
    def fake_urlopen(request, timeout=None):
        sent.append(json.loads(request.data.decode("utf-8")))
        return FakeResponse(replies.pop(0))

    with patch.object(drs_llm_config, "configure_drs_llm",
                      return_value={"completion_url": "http://test/v1/chat/completions"}), \
         patch.object(drs_llm_config, "verify_loaded_model",
                      return_value={"model": "test-model"}), \
         patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
        rows = styles.generate_plan("One line.", segment="intro", episode_type="story")

    assert len(rows) == 1 and rows[0]["text"] == "One line."
    assert len(sent) == 2
    for payload in sent:
        fmt = payload["response_format"]
        assert fmt["type"] == "json_schema"
        assert fmt["json_schema"]["strict"] is True
        schema = fmt["json_schema"]["schema"]
        assert schema["properties"]["sentences"]["minItems"] == 1
        assert schema["properties"]["sentences"]["maxItems"] == 1
    assert sent[0]["messages"][0]["role"] == "system"
    assert sent[1]["response_format"] == sent[0]["response_format"]


def test_discards_actions_not_present_in_validated_action_sidecar():
    rows = [{"index": 1, "text": "The hallway was empty.", "style": "Low intensity.",
             "action": {"tag": "sighs", "timing": "before", "instruction": "Sigh, then speak the line."}}]
    cleaned = styles._discard_unstated_actions("The hallway was empty.", rows, "")
    assert cleaned[0]["action"] is None
    preserved_rows = [dict(rows[0], text="I sighed.")]
    preserved = styles._discard_unstated_actions("I sighed. The hallway was empty.", preserved_rows, "(sighs) I sighed. The hallway was empty.")
    assert preserved[0]["action"] is None  # action tags are injected from sidecar after style validation


def test_sidecar_actions_are_injected_instead_of_model_inferred():
    import tts_style_stage
    sentence = "By the time I arrived, it was late."
    rows = [{"index": 1, "text": sentence, "style": "Calm and measured.", "action": None}]
    result = tts_style_stage._reconcile_actions(sentence, "(sighs) " + sentence, rows)
    assert result[0]["action"] == "sighs"
    assert result[0]["action_timing"] == "before"
    assert result[0]["action_instruction"] == styles.ACTION_TO_INSTRUCTION["sighs"]
    spaced = "First sentence.\n\nSecond sentence."
    spaced_rows = [{"index": 1, "text": "First sentence.", "style": "Neutral.", "action": None},
                   {"index": 2, "text": "Second sentence.", "style": "Neutral.", "action": None}]
    spaced_context = "First sentence.  (sighs)\nSecond sentence."
    mapped = tts_style_stage._reconcile_actions(spaced, spaced_context, spaced_rows)
    assert mapped[0]["action"] is None and mapped[1]["action"] == "sighs"


def test_only_the_tagged_sentence_gets_direction_mode():
    paragraph = 'I heard the door open. He is dead!'
    spans = styles.split_sentences(paragraph)
    assert len(spans) == 2, spans
    data = {"version": 1, "sentences": [
        {"index": 1, "text": spans[0], "style": "Quietly observant, measured pace.", "action": None},
        {"index": 2, "text": spans[1], "style": "Urgent, strained, with rising intensity.", "action": None},
    ]}
    rows = styles.validate_plan(paragraph, data)
    assert [r["text"] for r in rows] == spans
    assert rows[1]["action"] is None


def test_rejects_missing_sentence_and_action_not_in_source():
    paragraph = "The window moved. I stayed still."
    try:
        styles.validate_plan(paragraph, {"version": 1, "sentences": [
            {"index": 1, "text": "The window moved.", "style": "Softly.", "action": None}]})
    except ValueError:
        pass
    else:
        raise AssertionError("missing sentence was accepted")
    paragraph = "He was coughing while he spoke."
    spans = styles.split_sentences(paragraph)
    valid = {"version": 1, "sentences": [{"index": 1, "text": spans[0], "style": "Strained and urgent.", "action": {"tag": "coughs", "timing": "during", "instruction": "Speak the line while coughing."}}]}
    result = styles.validate_plan(paragraph, valid)
    assert result[0]["action_timing"] == "during"
    assert "while coughing" in result[0]["action_instruction"]
    accent_action = {"version": 1, "sentences": [{"index": 1, "text": spans[0],
        "style": "Tense and controlled.", "action": {"tag": "coughs", "timing": "during",
        "instruction": "Speak while coughing in a British accent."}}]}
    try:
        styles.validate_plan(paragraph, accent_action)
    except ValueError:
        pass
    else:
        raise AssertionError("accent/dialect direction in action prompt was accepted")
    accent_style = {"version": 1, "sentences": [{"index": 1, "text": spans[0],
        "style": "Use a British cadence.", "action": None}]}
    try:
        styles.validate_plan(paragraph, accent_style)
    except ValueError:
        pass
    else:
        raise AssertionError("accent-like style without the word accent was accepted")
    bad = {"version": 1, "sentences": [{"index": 1, "text": "He spoke.", "style": "Softly.", "action": {"tag": "coughs", "timing": "during", "instruction": "Speak while coughing."}}]}
    try:
        styles.validate_plan("He spoke.", bad)
    except ValueError:
        pass
    else:
        raise AssertionError("action not grounded in source was accepted")


def test_prompt_distinguishes_non_action_style_from_physical_action():
    prompt = styles.prompt_for('“He is dead!” he said while coughing.', segment="story",
                               episode_type="creepypasta", story_context="A tense discovery.")
    assert "speak the line while coughing" in prompt.lower()
    assert "snort" not in prompt.lower()
    assert len(styles.ACTION_ALLOWLIST) == 17
    assert set(styles.ACTION_ALLOWLIST) == set(tts_client.DOCUMENTED_AUDIO_TAGS)


def test_styled_synctoon_action_uses_tag_and_style_without_default_mode_rejection():
    import master_episode_pipeline as master
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        voice = base / "voice.wav"
        voice.write_bytes(b"reference")
        output = base / "intro.wav"
        sentence = "He was coughing while he spoke."
        rows = [{"text": sentence, "style_instruction": "Strained but controlled.",
                 "action": "coughs", "action_instruction": "Speak the line while coughing."}]
        manifest_path = base / "tts_style_manifest.json"
        manifest_path.write_text(json.dumps({"records": [{"segment": "intro",
            "paragraph_index": 1, "paragraph_sha256": hashlib.sha256(sentence.encode()).hexdigest(),
            "sentences": rows}]}), encoding="utf-8")
        calls = []

        def fake_synthesize(text, path, **kwargs):
            calls.append((text, kwargs))
            Path(path).write_bytes(b"w" * 12000)
            return Path(path)

        def fake_ffmpeg(command, **kwargs):
            Path(command[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(command[-1]).write_bytes(b"w" * 12000)
            class Result:
                returncode = 0
            return Result()

        with patch.object(master.tts_client, "synthesize", side_effect=fake_synthesize), \
             patch.object(master.tts_client, "verify_clip", return_value={"verified": True}), \
             patch.object(master.subprocess, "run", side_effect=fake_ffmpeg):
            master._synthesize_styled_paragraph(
                f"(coughs) {sentence}", output, voice=voice, emotion_style="default",
                sentence_rows=rows, neutral_default=True, episode_dir=base,
                segment="intro", paragraph_index=1)
        assert len(calls) == 1
        sent_text, kwargs = calls[0]
        assert sent_text.startswith("(coughs) ")
        assert kwargs["cfg_scale"] == 3.5 and kwargs["emotion"] is False
        assert kwargs["neutral_default"] is False
        assert kwargs["delivery"] is None and kwargs["emotion_style"] is None
        assert kwargs["instruction"] == "Speak the line while coughing. Strained but controlled."
        assert "accent" not in kwargs["instruction"].casefold()
        assert "dialect" not in kwargs["instruction"].casefold()
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        cached_row = saved["records"][0]["sentences"][0]
        assert cached_row["tts_cache_fingerprint"]
        assert Path(cached_row["tts_cache_path"]).is_file()
        assert cached_row["tts_cfg_scale"] == 3.5


def test_styled_cache_records_actual_runtime_sentence_after_quote_split():
    import master_episode_pipeline as master
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        voice = base / "voice.wav"
        voice.write_bytes(b"reference")
        output = base / "comments.wav"
        paragraph = 'That single line—"Good story"—feels awfully thin after everything that just happened.'
        source = [
            {"text": 'That single line—"Good story"—.', "style_instruction": "Dry"},
            {"text": "feels awfully thin after everything that just happened.", "style_instruction": "Tense"},
        ]
        manifest_path = base / "tts_style_manifest.json"
        manifest_path.write_text(json.dumps({"records": [{"segment": "story_02_comments",
            "paragraph_index": 1, "paragraph_sha256": hashlib.sha256(paragraph.encode()).hexdigest(),
            "sentences": source}]}), encoding="utf-8")

        def fake_synthesize(text, path, **kwargs):
            Path(path).write_bytes(b"w" * 12000)
            return Path(path)

        def fake_ffmpeg(command, **kwargs):
            Path(command[-1]).write_bytes(b"w" * 12000)
            class Result:
                returncode = 0
            return Result()

        with patch.object(master.tts_client, "synthesize", side_effect=fake_synthesize), \
             patch.object(master.tts_client, "verify_clip", return_value={"verified": True}), \
             patch.object(master.subprocess, "run", side_effect=fake_ffmpeg):
            master._synthesize_styled_paragraph(paragraph, output, voice=voice,
                emotion_style=None, sentence_rows=source, episode_dir=base,
                segment="story_02_comments", paragraph_index=1)

        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert saved["records"][0]["status"] == "sentence_audio_rendered"
        assert len(list((base / "comments_styled_sentences").glob("s*.wav"))) == 2
        original_rows = saved["records"][0]["sentences"]
        assert [row["text"] for row in original_rows] == [row["text"] for row in source]
        assert all(row.get("tts_cache_runtime_text") for row in original_rows)
        assert all(row.get("tts_cache_fingerprint") for row in original_rows)


def test_text_only_narrative_stage_materializes_transcripts_before_style_planning():
    import tempfile
    import prepare_narrative_assets as narrative
    import tts_style_stage
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        config = {"intro": "The house was silent.", "outro": "Until morning.",
                  "personal_thoughts": "That ending lingered with me.",
                  "transitions": ["Then the next message arrived.", "The screen went dark."]}
        paths = narrative.write_transcripts(ep, config)
        (ep / "story_01_transcript.txt").write_text("A story sentence.", encoding="utf-8")
        (ep / "story_01_comments_transcript.txt").write_text("A useful comment.", encoding="utf-8")
        (ep / "story_02_comments_transcript.txt").write_text("   ", encoding="utf-8")
        found = dict(tts_style_stage.transcript_segments(ep))
        assert {"intro", "outro", "personal_thought_01", "transition_01", "transition_02",
                "story_01", "story_01_comments"} <= set(found)
        assert "story_02_comments" not in found
        assert found["intro"].read_text(encoding="utf-8").strip() == config["intro"]
        assert len(paths) == 5
        (ep / "narrative_config.json").write_text(json.dumps(config), encoding="utf-8")
        with patch.object(narrative.tts_client, "synthesize",
                          side_effect=AssertionError("text-only mode must not call Higgs")):
            narrative.main(["--episode", str(ep), "--text-only"])


def test_narrative_tts_consumes_style_manifest_and_writes_normalized_receipt():
    import tempfile
    import prepare_narrative_assets as narrative
    import master_episode_pipeline as master
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        sentence = "The hall was silent."
        transcript = ep / "intro_transcript.txt"
        transcript.write_text(sentence, encoding="utf-8")
        voice = ep / "voice.wav"
        voice.write_bytes(b"reference")
        row = {"index": 1, "text": sentence, "style": "Measured and suspenseful.",
               "style_instruction": "Measured and suspenseful.", "action": None,
               "action_timing": None, "action_instruction": None}
        record = {"schema_version": styles.SCHEMA_VERSION,
                  "prompt_version": styles.PROMPT_VERSION, "segment": "intro",
                  "paragraph_index": 1,
                  "paragraph_sha256": hashlib.sha256(sentence.encode()).hexdigest(),
                  "context_sha256": hashlib.sha256(sentence.encode()).hexdigest(),
                  "episode_type": "standard", "model": "gemma-4-e4b-uncensored-hauhaucs-aggressive",
                  "sentences": [row]}
        (ep / "tts_style_manifest.json").write_text(json.dumps({
            "schema_version": styles.SCHEMA_VERSION,
            "prompt_version": styles.PROMPT_VERSION,
            "episode": ep.name, "episode_type": "standard", "model": "gemma-test",
            "paragraph_count": 1, "sentence_count": 1, "records": [record]},
            ensure_ascii=False), encoding="utf-8")
        captured = {}

        def fake_styled(text, output, **kwargs):
            captured["text"] = text
            captured.update(kwargs)
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_bytes(b"styled-sentence" * 1000)
            return Path(output)

        def fake_ffmpeg(command, **kwargs):
            Path(command[-1]).write_bytes(b"assembled-raw-audio" * 1000)
            class Result:
                returncode = 0
                stdout = b"1.0\n"
            return Result()

        def fake_normalize(source, target):
            Path(target).write_bytes(Path(source).read_bytes())
            return {"verified": True, "output_peak_dbfs": 0.0}

        audio = ep / "intro_authoritative.wav"
        with patch.object(master, "_synthesize_styled_paragraph", side_effect=fake_styled), \
             patch.object(master.subprocess, "run", side_effect=fake_ffmpeg), \
             patch("audio_normalization.normalize_peak_0db", side_effect=fake_normalize), \
             patch.object(narrative.tts_client, "verify_clip", return_value={"verified": True}), \
             patch.object(narrative.tts_client, "synthesize",
                          side_effect=AssertionError("narrative TTS must use styled sentence renderer")):
            narrative.tts("intro", sentence, transcript, audio, voice, False)
        assert captured["text"] == sentence
        assert captured["segment"] == "intro" and captured["paragraph_index"] == 1
        assert captured["sentence_rows"][0]["style_instruction"] == "Measured and suspenseful."
        assert captured.get("neutral_default", False) is False
        receipt = json.loads((ep / "tts_style_receipts" / "intro.json").read_text(encoding="utf-8"))
        assert receipt["normalization"]["verified"] is True
        assert receipt["normalization"]["output_peak_dbfs"] == 0.0


if __name__ == "__main__":
    test_generate_plan_raises_clear_error_on_non_chat_response_shape()
    test_generate_plan_uses_schema_and_retries_malformed_json()
    test_discards_actions_not_present_in_validated_action_sidecar()
    test_sidecar_actions_are_injected_instead_of_model_inferred()
    test_only_the_tagged_sentence_gets_direction_mode()
    test_rejects_missing_sentence_and_action_not_in_source()
    test_prompt_distinguishes_non_action_style_from_physical_action()
    test_styled_synctoon_action_uses_tag_and_style_without_default_mode_rejection()
    test_text_only_narrative_stage_materializes_transcripts_before_style_planning()
    test_narrative_tts_consumes_style_manifest_and_writes_normalized_receipt()
    print("PASS: DRS sentence-level style/action contract")
