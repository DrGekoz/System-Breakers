"""Engine migration must not regenerate verified or interrupted DRS narration."""
import hashlib
import json
import struct
import wave

import master_episode_pipeline as master
import tts_client
import tts_style_instructions as styles


def write_manifest(ep, text):
    row = {"text": text, "style_instruction": "calm"}
    (ep / "tts_style_manifest.json").write_text(json.dumps({
        "schema_version": styles.SCHEMA_VERSION, "prompt_version": styles.PROMPT_VERSION,
        "records": [{"segment": "story_01", "paragraph_index": 1, "sentences": [row]}],
    }), encoding="utf-8")
    return row


def write_wav(path):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        stream.writeframes(struct.pack("<2h", 32767, -32768) * 12000)


def test_mixed_engine_segment_receipt_retains_all_other_checks(tmp_path, monkeypatch):
    text = "An existing clip."
    write_manifest(tmp_path, text)
    voice = tmp_path / "voice.wav"
    audio = tmp_path / "story_01_authoritative.wav"
    write_wav(voice)
    write_wav(audio)
    monkeypatch.setattr(tts_client, "TTS_CACHE_FAMILY", "higgs-audio-v3")
    master.write_tts_style_segment_receipt(tmp_path, "story_01", audio,
                                          {"verified": True, "output_peak_dbfs": 0}, voice)
    monkeypatch.setattr(tts_client, "TTS_CACHE_FAMILY", "breeze-tts-2")
    monkeypatch.setattr(tts_client, "EXPECTED_ENGINE_PREFIX", "another-engine")
    assert master.styled_segment_receipt_matches(tmp_path, "story_01", audio, voice)
    write_manifest(tmp_path, "This text was changed.")
    assert not master.styled_segment_receipt_matches(tmp_path, "story_01", audio, voice)
    write_manifest(tmp_path, text)
    audio.write_bytes(b"corrupted")
    assert not master.styled_segment_receipt_matches(tmp_path, "story_01", audio, voice)


def test_interrupted_sentence_reuses_historical_key_without_a_receipt(tmp_path, monkeypatch):
    text = "An existing clip."
    row = write_manifest(tmp_path, text)
    voice = tmp_path / "voice.wav"
    write_wav(voice)
    stat = voice.stat()
    # A pre-fix Higgs key on disk, before the paragraph finished and got a receipt.
    payload = {"sentence": text, "source_sentence": text, "action": None, "action_timing": None,
               "action_instruction": "", "style_instruction": "calm", "combined_instruction": "calm",
               "voice": str(voice.resolve()), "voice_size": stat.st_size, "voice_mtime_ns": stat.st_mtime_ns,
               "profile": {"engine_family": "higgs-audio-v3", "delivery": "default", "cfg_scale": 3.5, "emotion": False}}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    clipdir = tmp_path / "0001_styled_sentences"
    clipdir.mkdir()
    clip = clipdir / f"s0001_{digest[:20]}.wav"
    write_wav(clip)
    prior_audio = clip.read_bytes()
    monkeypatch.setattr(tts_client, "TTS_CACHE_FAMILY", "breeze-tts-2")
    monkeypatch.setattr(tts_client, "EXPECTED_ENGINE_PREFIX", "another-engine")
    monkeypatch.setenv("DRS_TTS_FORCE_REGEN", "0")
    def unexpected_synthesis(*args, **kwargs):
        raise AssertionError("existing sentence reached the synthesis backend")
    monkeypatch.setattr(tts_client, "synthesize", unexpected_synthesis)
    out = tmp_path / "0001.wav"
    master._synthesize_styled_paragraph(text, out, voice=voice, emotion_style=None,
        sentence_rows=[row], episode_dir=tmp_path, segment="story_01", paragraph_index=1)
    assert clip.read_bytes() == prior_audio
    with wave.open(str(out), "rb") as exported, wave.open(str(clip), "rb") as source:
        assert exported.readframes(exported.getnframes()) == source.readframes(source.getnframes())
