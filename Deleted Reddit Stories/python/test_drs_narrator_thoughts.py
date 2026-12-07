import master_episode_pipeline as pipeline


def test_narrator_thoughts_are_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DRS_ENABLE_NARRATOR_THOUGHTS", raising=False)
    monkeypatch.setattr(
        pipeline, "local_llm",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM must not run")),
    )
    assert pipeline.generate_narrator_thought("A comment with a story detail", "test") == ""


def test_narrator_thoughts_remain_opt_in(monkeypatch):
    monkeypatch.setenv("DRS_ENABLE_NARRATOR_THOUGHTS", "1")
    monkeypatch.setattr(
        pipeline, "local_llm",
        lambda *args, **kwargs: "That tiny detail makes the whole story feel much more unsettling than expected.",
    )
    result = pipeline.generate_narrator_thought("A specific story detail", "test")
    assert result.endswith(".")
    assert 10 <= len(pipeline._NARRATOR_WORDS.findall(result)) <= 18


def test_narrator_thought_llm_output_is_bounded(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pipeline, "_local_llm_text",
        lambda messages, **kwargs: calls.append(kwargs) or "stub",
    )
    pipeline.local_llm("test", task="narrator_thought")
    assert calls[-1]["max_tokens"] == 64
    pipeline.local_llm("test", task="story_edit")
    assert calls[-1]["max_tokens"] == 7000
