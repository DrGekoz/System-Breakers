"""Regression tests for DRS's post-SFX voice actions and selected TTS profiles."""
from __future__ import annotations

import os
import sys
import tempfile
import json
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SB = ROOT.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(SB))
os.environ["DRS_TTS_NORMALIZE"] = "0"

import local_llm
import tts_client
import audio_normalization
import tag_voice_actions as voice_actions
import run_episode as episode_runner
from run_episode import stage_publish
from tag_voice_actions import choose_actions


def test_every_clip_normalizes_even_when_legacy_env_disables_it():
    assert os.environ["DRS_TTS_NORMALIZE"] == "0"
    assert tts_client.NORMALIZE_ENABLED is True


def test_short_valid_single_word_clip_passes_duration_gate():
    with tempfile.TemporaryDirectory() as td:
        audio = Path(td) / "one_word.wav"
        audio.write_bytes(b"non-empty test audio")
        with patch.object(tts_client, "duration", return_value=0.32):
            result = tts_client.verify_clip("No.", audio)
        assert result["duration"] == 0.32
        assert result["words"] == 1


def test_suspiciously_short_clip_still_fails_duration_gate():
    with tempfile.TemporaryDirectory() as td:
        audio = Path(td) / "tiny.wav"
        audio.write_bytes(b"non-empty test audio")
        with patch.object(tts_client, "duration", return_value=0.20):
            try:
                tts_client.verify_clip("No.", audio)
            except RuntimeError as exc:
                assert "implausibly short" in str(exc)
            else:
                raise AssertionError("0.20s clip should fail the duration gate")


def test_style_manifest_atomic_replace_retries_transient_permission_error():
    target = Path(tempfile.mkdtemp()) / "manifest.json"
    target.write_text("old", encoding="utf-8")
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(source, destination):
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError("simulated transient Windows file lock")
        return real_replace(source, destination)

    import master_episode_pipeline as master
    with patch.object(master.os, "replace", side_effect=flaky_replace), \
            patch.object(master.time, "sleep"):
        master._write_style_manifest_atomic(target, {"status": "ok"})
    assert calls["count"] == 2
    assert json.loads(target.read_text(encoding="utf-8")) == {"status": "ok"}


def test_empty_url_part_is_silence_not_fabricated_spoken_fallback():
    import master_episode_pipeline as master
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "empty_url.wav"
        with patch.object(master.subprocess, "run") as run:
            result = master._synthesize_styled_paragraph(
                "https://reddit.com/r/example/comments/abc/", out,
                voice=Path("voice.wav"), emotion_style=None, sentence_rows=[
                    {"text": "And then the room went quiet.", "style_instruction": "Speak calmly."}
                ], episode_dir=Path(td), segment="story_04", paragraph_index=17)
        assert result == out
        cmd = run.call_args.args[0]
        assert "anullsrc=r=24000:cl=mono" in cmd
        assert "You can find the original post linked in the description." not in str(cmd)


def test_intentional_silence_is_not_sent_to_dialogue_fx_normalizer():
    import master_episode_pipeline as master
    with patch("audio_normalization.probe_peak", return_value=-91.0):
        assert master._is_silent_audio(Path("quiet.wav")) is True
    with patch("audio_normalization.probe_peak", return_value=-20.0):
        assert master._is_silent_audio(Path("speech.wav")) is False
    with patch.object(master.subprocess, "run") as run:
        output = master._resample_silent_dialogue_source(Path("quiet.wav"), Path("quiet_48k.wav"))
    assert output == Path("quiet_48k.wav")
    command = run.call_args.args[0]
    assert command[command.index("-ar") + 1] == "48000"
    assert command[command.index("-ac") + 1] == "1"


def test_action_vocabulary_matches_breeze_engine():
    import breeze_emotion
    expected = {
        "chuckles": "Chuckle naturally, then speak the line.",
        "giggles": "Giggle naturally, then speak the line.",
        "crying": "Cry naturally while speaking the line.",
        "whimpers": "Whimper, then speak the line fearfully.",
        "groans": "Groan, then speak the line with effort.",
        "sighs": "Sigh, then speak the line.",
        "gasps": "Gasp, then speak the line in surprise.",
        "whispers": "Whisper the line.",
        "shouts": "Shout the line urgently.",
        "singing": "Sing the line melodically.",
        "stutters": "Stutter at the start, then speak the line.",
        "clears throat": "Clear your throat, then speak the line.",
        "coughs": "Cough, then speak the line.",
        "yawns": "Yawn, then speak the line.",
        "burps": "Burp, then speak the line.",
        "grunts": "Grunt, then speak the line with effort.",
        "scoffs": "Scoff, then speak the line dismissively.",
    }
    documented = set(expected)
    assert voice_actions.VOICE_ACTIONS == documented
    assert voice_actions.VOICE_ACTION_INSTRUCTIONS == expected
    assert tts_client.DOCUMENTED_AUDIO_TAGS == documented
    assert tts_client.VOICE_ACTION_INSTRUCTIONS == expected
    assert len(documented) == 17


def test_rejected_breeze_actions_are_filtered_out():
    text = "My chest tightened. I stared at the floor. The hallway was empty."
    rejected = {"laughs", "sobs", "moans", "inhales", "exhales", "breathing heavily",
                "screams", "humming", "pause", "sniffs", "smacks lips", "clicks tongue",
                "sneezes", "hiccups", "gulps", "gags"}
    assert tts_client.UNAPPROVED_DRS_AUDIO_TAGS == rejected
    assert voice_actions.VOICE_ACTIONS.isdisjoint(rejected)
    for tag in rejected:
        assert voice_actions._valid_action_rows(text, [{"tag": tag, "before": "My chest tightened"}]) == [], tag
    assert all(tag in voice_actions.SYSTEM for tag in ("(chuckles)", "(giggles)"))
    assert all(f"({tag})" not in voice_actions.SYSTEM for tag in rejected)


def test_action_tag_placement_and_word_preservation():
    text = "I sighed. The hallway was empty."
    with patch.object(local_llm, "text", return_value='{"tags":[{"tag":"sighs","before":"I sighed"}]}') as llm:
        actions = choose_actions(text)
    sent_messages = llm.call_args.args[0]
    assert sent_messages[0]["role"] == "system"
    assert "vocal-event tags" in sent_messages[0]["content"]
    assert "Never add foreign-accent or dialect instructions to style" in sent_messages[0]["content"]
    assert "Never use square brackets" in sent_messages[0]["content"]
    assert sent_messages[1] == {"role": "user", "content": text}
    assert actions == [{"tag": "sighs", "before": "I sighed"}], actions
    import breeze_emotion
    tagged = breeze_emotion._apply_plan(text, actions, allowed=voice_actions.VOICE_ACTIONS)
    assert tagged == "(sighs) I sighed. The hallway was empty.", tagged
    voice_actions._assert_parenthesized_action_tags(tagged)


def test_mood_only_paragraph_does_not_call_voice_action_model():
    text = "My chest tightened. I stared at the floor. The hallway was empty."
    with patch.object(local_llm, "text") as llm:
        assert choose_actions(text) == []
    llm.assert_not_called()


def test_final_sentence_is_not_action_tagged():
    text = "I waited by the door. My hands began to tremble."
    with patch.object(local_llm, "text", return_value='{"tags":[{"tag":"coughs","before":"My hands began"}]}'):
        assert choose_actions(text) == []


def test_no_action_is_a_valid_llm_decision():
    text = "I opened the window. The rain had finally stopped."
    with patch.object(local_llm, "text", return_value='{"tags":[]}'):
        assert choose_actions(text) == []


def test_malformed_json_only_drops_optional_voice_actions():
    text = "My chest tightened. I stared at the floor. The hallway was empty."
    with patch.object(local_llm, "text",
                      return_value=r'{"tags":[{"tag":"sniffles","before":"My chest \q tightened"}]}'):
        assert choose_actions(text) == []
    with patch.object(local_llm, "text", return_value="not JSON"):
        assert choose_actions(text) == []


def test_precompute_voice_actions_keeps_breeze_loaded_and_idle():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        (ep / "story_01_transcript.txt").write_text("A plain sentence.", encoding="utf-8")
        (ep / "sound_design.json").write_text(json.dumps({"stories": {"1": {}}}), encoding="utf-8")
        argv = ["tag_voice_actions.py", "--episode", str(ep)]
        with patch.object(voice_actions, "_stop_breeze", side_effect=AssertionError("must not stop loaded Higgs")), \
             patch.object(voice_actions, "_restart_breeze", side_effect=AssertionError("must not restart Higgs")), \
             patch.object(voice_actions, "choose_actions", return_value=[]), \
             patch.object(sys, "argv", argv):
            voice_actions.main()
        manifest_path = ep / "voice_actions_manifest.json"
        assert manifest_path.is_file()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["schema_version"] == 3
        assert manifest["system_prompt_version"] == voice_actions.PROMPT_SCHEMA_VERSION
        record = manifest["records"][0]
        assert record["system_prompt_sha256"] == voice_actions._voice_action_system_hash("A plain sentence.")
        sidecar = ep / "voice_actions" / "story_01" / "0001.json"
        assert json.loads(sidecar.read_text(encoding="utf-8"))["system_prompt_sha256"] == record["system_prompt_sha256"]


def test_publish_gate_blocks_unsafe_quote_fallback_before_side_effects():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        (ep / "story_01_transcript.txt").write_text('I heard, "Get out now."', encoding="utf-8")
        (ep / "sound_design.json").write_text(json.dumps({"stories": {
            "1": {"dialogue_coverage_fallbacks": [{"quote": "Get out now."}]}
        }}), encoding="utf-8")
        with patch.dict(os.environ, {"DRS_SOUND_DESIGN": "1"}):
            try:
                stage_publish(ep)
            except RuntimeError as exc:
                assert "unsafe dialogue quote-location fallbacks" in str(exc), exc
            else:
                raise AssertionError("publish gate accepted unresolved quote fallback")
        assert not (ep / "description.txt").exists()


def test_publish_gate_accepts_verified_no_location_default():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        (ep / "story_01_transcript.txt").write_text('I heard, "Get out now."', encoding="utf-8")
        plan = {"stories": {"1": {
            "dialogue_fx": [{"para": 1, "quote_index": 1, "quote": "Get out now.",
                             "location": None, "preset": "room", "intensity": 0.5}],
            "dialogue_coverage_fallbacks": [{"para": 1, "quote_index": 1,
                    "quote": "Get out now.", "policy": "no_location_data_default"}],
        }}}
        (ep / "sound_design.json").write_text(json.dumps(plan), encoding="utf-8")
        (ep / "critical_checklist.json").write_text(
            json.dumps({"publishable": True, "failed_gates": []}), encoding="utf-8")
        from PIL import Image
        pixels = bytes((i * 17) % 256 for i in range(1280 * 720 * 3))
        image = Image.frombytes("RGB", (1280, 720), pixels)
        png = ep / "thumbnail_codex.png"
        jpg = ep / "thumbnail_youtube.jpg"
        image.save(png, "PNG", optimize=True)
        image.save(jpg, "JPEG", quality=85, optimize=True)
        import hashlib
        (ep / "thumbnail_generation.json").write_text(json.dumps({
            "backend": "cliproxyapi", "image_model": "gpt-image-2.5-sunburst",
            "quality_requested": "max", "validated": True,
            "output": str(png), "dimensions": "1280x720",
            "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
        }), encoding="utf-8")
        (ep / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nLine\n", encoding="utf-8")
        with patch.dict(os.environ, {"DRS_SOUND_DESIGN": "1"}):
            import thumbnail_codex
            with patch.object(thumbnail_codex, "canonical_thumbnail_ok", return_value=True), \
                    patch.object(episode_runner, "run") as run:
                def fake_run(cmd, label):
                    if label == "publish-upload":
                        (ep / "youtube_upload_result.json").write_text(json.dumps({
                            "video_id": "video123", "privacy": "public", "title_verified": True,
                            "thumbnail_set": True, "caption_id": "caption123",
                        }), encoding="utf-8")
                    elif label == "publish-announce":
                        (ep / "discord_announcement_result.json").write_text(json.dumps({
                            "receipts": [{"channel": "test", "ok": True, "message_id": "message123"}]
                        }), encoding="utf-8")
                run.side_effect = fake_run
                stage_publish(ep)
        assert run.call_count == 3, run.call_args_list


def test_publish_gate_blocks_missing_thumbnail_before_description_or_upload():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        (ep / "critical_checklist.json").write_text(
            json.dumps({"publishable": True, "failed_gates": []}), encoding="utf-8")
        calls = []
        def fake_run(cmd, label):
            calls.append(label)
        with patch.dict(os.environ, {"DRS_SOUND_DESIGN": "0"}), \
                patch.object(episode_runner, "run", side_effect=fake_run):
            try:
                stage_publish(ep)
            except RuntimeError as exc:
                assert "thumbnail" in str(exc).lower(), exc
            else:
                raise AssertionError("publish must fail closed without a valid Sunburst thumbnail")
        assert "publish-description" not in calls
        assert "publish-upload" not in calls


def test_selected_segment_profiles():
    assert tts_client.register_for("story_01") == "dramatic"
    assert tts_client._resolve_delivery("dramatic") == ("story", None, 3.5)
    for name in ("intro", "outro", "story_01_comments", "personal_thought_01",
                 "transition_01", "synctoon_intro"):
        style = tts_client.register_for(name)
        assert style == "default", (name, style)
        assert tts_client._resolve_delivery(style) == ("default", None, 3.5)


def test_connective_tts_is_default_cfg35_without_direction_or_auto_emotion():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "connective.wav"
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = list(cmd)
            text_arg = next(x for x in cmd if x.startswith("text=<"))
            captured["text"] = Path(text_arg[len("text=<"):]).read_text(encoding="utf-8")
            out_arg = cmd[cmd.index("-o") + 1]
            Path(out_arg).write_bytes(b"0" * 12000)
            class Result:
                returncode = 0
                stderr = ""
            return Result()

        with patch.object(tts_client.subprocess, "run", side_effect=fake_run), \
                patch.object(audio_normalization, "normalize_peak_0db",
                             return_value={"verified": True, "output_peak_dbfs": 0.0}) as normalize, \
                patch.object(tts_client, "verify_clip", return_value={"verified": True}):
            tts_client.synthesize("A brief transition.", out, voice=tts_client.DEFAULT_VOICE,
                                  delivery="default", emotion=False, cfg_scale=3.5,
                                  instruction=None, neutral_default=True,
                                  cache_contract="drs-synctoon-default-cfg35-v1",
                                  force=True, min_bytes=1000)
        normalize.assert_called_once_with(out, out)
        cmd = captured["cmd"]
        assert Path(cmd[0]).is_absolute(), cmd[0]
        assert captured["text"] == "A brief transition."
        assert not any(x.startswith("emotion_style=") for x in cmd)
        assert not any(x.startswith("instruction=") for x in cmd)
        assert "emotion=0" in cmd
        assert "cfg_scale=3.5" in cmd


def test_connective_tts_cache_without_matching_profile_receipt_is_regenerated():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "intro.wav"
        out.write_bytes(b"old accented audio" * 1000)
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            text_arg = next(x for x in cmd if x.startswith("text=<"))
            out_arg = cmd[cmd.index("-o") + 1]
            Path(out_arg).write_bytes(b"new neutral audio" * 1000)
            class Result:
                returncode = 0
                stderr = ""
            return Result()

        with patch.object(tts_client.subprocess, "run", side_effect=fake_run), \
                patch.object(audio_normalization, "normalize_peak_0db",
                             return_value={"verified": True, "output_peak_dbfs": 0.0}), \
                patch.object(tts_client, "verify_clip", return_value={"verified": True}):
            tts_client.synthesize("A neutral intro.", out, voice=tts_client.DEFAULT_VOICE,
                                  delivery="default", emotion=False, cfg_scale=3.5,
                                  neutral_default=True,
                                  cache_contract="drs-synctoon-default-cfg35-v1",
                                  min_bytes=1000)
        assert len(calls) == 1, "an old WAV without the new profile receipt must not be reused"
        receipt = out.with_suffix(out.suffix + ".drs_tts.json")
        assert receipt.is_file()
        record = json.loads(receipt.read_text(encoding="utf-8"))
        assert record["contract"] == "drs-synctoon-default-cfg35-v1"
        assert record["cfg_scale"] == 3.5
        assert record["emotion"] is False


if __name__ == "__main__":
    for test in (test_every_clip_normalizes_even_when_legacy_env_disables_it,
                 test_action_vocabulary_matches_breeze_engine,
                 test_rejected_breeze_actions_are_filtered_out,
                 test_action_tag_placement_and_word_preservation,
                 test_final_sentence_is_not_action_tagged,
                 test_no_action_is_a_valid_llm_decision,
                 test_malformed_json_only_drops_optional_voice_actions,
                 test_precompute_voice_actions_keeps_breeze_loaded_and_idle,
                 test_publish_gate_blocks_unsafe_quote_fallback_before_side_effects,
                 test_publish_gate_accepts_verified_no_location_default,
                 test_publish_gate_blocks_missing_thumbnail_before_description_or_upload,
                 test_selected_segment_profiles,
                 test_connective_tts_is_default_cfg35_without_direction_or_auto_emotion,
                 test_connective_tts_cache_without_matching_profile_receipt_is_regenerated):
        test()
        print(f"PASS {test.__name__}")
