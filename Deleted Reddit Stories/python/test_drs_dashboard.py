"""Automated DRS production console validation; never launches episodes."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

PY = Path(__file__).resolve().parent
sys.path.insert(0, str(PY))
import drs_start_menu as dashboard
from rich.console import Console
from rich.text import Text


def _rendered(obj, width=140, height=48):
    output = Console(record=True, width=width, height=height, force_terminal=True, color_system="truecolor")
    output.print(obj)
    return output.export_text(styles=True)


def test_activity_bar_is_truthful_indeterminate_progress():
    bar = dashboard._activity_bar(20)
    assert isinstance(bar, Text)
    assert len(bar.plain) == 20
    assert "█" in bar.plain and "#" not in bar.plain


def test_progress_bar_renders_unicode_blocks_not_hashes():
    for value in (0, 2.5, 37.5, 100):
        bar = dashboard._bar(value, "cyan", 20)
        assert isinstance(bar, Text)
        rendered = bar.plain
        assert "█" in rendered or "░" in rendered
        assert "#" not in rendered
        assert f"{value:5.1f}%" in rendered


def test_dashboard_has_batch_sticky_bars_three_columns_and_real_episode_checklist(tmp_path):
    episode = tmp_path / "episode_042"
    episode.mkdir()
    (episode / "story_01.json").write_text("{}", encoding="utf-8")
    (episode / "story_01_transcript.txt").write_text("Test transcript", encoding="utf-8")
    status_path = tmp_path / "queue_status.json"
    with patch.object(dashboard, "QUEUE_STATUS", status_path), \
         patch.object(dashboard, "episode_dir", side_effect=lambda n: episode), \
         patch.object(dashboard, "_episode_checklist", return_value=[]), \
         patch.object(dashboard, "_log_tail", return_value=[]), \
         patch.object(dashboard, "console") as mocked_console:
        mocked_console.size.width = 150
        mocked_console.size.height = 52
        panel = dashboard._dashboard("QUEUE TEST", [42], [episode], ["[OK] ready"], {}, current_episode=42,
                                     telemetry={"model":"gemma4-uncensored-drs","stage":"sound","generating":True,"generation_progress":42,
                                                "llm_stream_active":True,"llm_stream_started_at":"9:01:02 AM",
                                                "llm_stream_text":"live gemma response"})
        text = _rendered(panel)
    assert "DRS PRODUCTION" in text and "BATCH TRACKER" in text
    assert "Gemma stdout" in text and "live gemma response" in text
    assert text.index("Live calls and process output") < text.index("Gemma stdout") < text.index("CHECKLIST")
    assert "SERVICE STATUS" in text and "GENERATING" in text
    assert text.count("\x1b[4") == 0  # no hidden cursor/terminal-control escape beyond rich styling


def test_thumbnail_analysis_uses_title_phrase_without_story_hook_llm(tmp_path):
    import master_episode_pipeline as pipeline
    story = tmp_path / "story_01_transcript.txt"
    story.write_text("The old door opened by itself.", encoding="utf-8")
    out = tmp_path / "thumbnail_prompt_analysis.json"
    with patch.object(pipeline, "_lm_story_window", return_value="Story body."), \
         patch.object(pipeline, "_final_story_title", return_value="The Door Opened By Itself"), \
         patch.object(pipeline, "_thumbnail_scene", return_value="An old door in a dark room."), \
         patch.object(pipeline, "local_llm") as llm:
        result = pipeline.thumbnail_analysis(story, out)
    assert result["words"] == pipeline._fallback_phrase("The Door Opened By Itself")[0]
    assert result["phrase"] == pipeline._fallback_phrase("The Door Opened By Itself")[1]
    assert result["source_quote"] == "The Door Opened By Itself"
    assert "title-derived phrase, not a story hook" in result["prompt"]
    llm.assert_not_called()


def test_drs_llm_uses_sse_stream_and_captures_each_chunk():
    import json
    import sys
    sys.path.insert(0, str(PY.parent.parent))
    import local_llm
    import drs_dashboard_telemetry as telemetry

    class Response:
        headers = {"Content-Type": "text/event-stream"}
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def __iter__(self):
            for event in ({"choices":[{"delta":{"content":"Hello "}}]},
                          {"choices":[{"delta":{"content":"world"}}]}):
                yield ("data: " + json.dumps(event) + "\n\n").encode()
            yield b"data: [DONE]\n\n"

    output = []
    def fake_print(*args, **kwargs):
        output.append(("".join(str(x) for x in args), kwargs.get("end", "\n")))

    captured = {}
    def fake_urlopen(request, timeout):
        captured.update(json.loads(request.data.decode()))
        return Response()

    env = {"DRS_LLM_ENFORCE":"1", "DRS_DASHBOARD_TELEMETRY":"1",
           "LLM_LOCAL_PROVIDER":"llamacpp", "LLM_MODEL":"gemma4-uncensored-drs",
           "LLM_BASE_URL":"http://127.0.0.1:8083/v1"}
    with patch.dict("os.environ", env, clear=False), \
         patch.object(local_llm.urllib.request, "urlopen", side_effect=fake_urlopen), \
         patch.object(telemetry, "set_model") as set_model, \
         patch.object(telemetry, "log_llm") as log_llm, \
         patch.object(telemetry, "begin_llm_stream") as begin_stream, \
         patch.object(telemetry, "update_llm_stream") as update_stream, \
         patch.object(telemetry, "finish_llm_stream") as finish_stream, \
         patch.object(local_llm, "print", side_effect=fake_print, create=True):
        result = local_llm.text([{"role":"user", "content":"test"}])
    assert result == "Hello world"
    assert captured["stream"] is True
    assert [c.args[0] for c in log_llm.call_args_list] == ["Hello world"]
    assert output == []  # streamed text is not leaked into process output
    begin_stream.assert_called_once_with()
    assert [c.args[0] for c in update_stream.call_args_list] == ["Hello ", "Hello world"]
    finish_stream.assert_called_once_with()


def test_llm_log_timestamp_and_log_safety(tmp_path):
    from drs_dashboard_telemetry import log_llm, get_state, begin_llm_stream, update_llm_stream, finish_llm_stream
    import drs_dashboard_telemetry as telemetry
    with patch.object(telemetry, "LOG_DIR", tmp_path), patch.object(telemetry, "STATE_FILE", tmp_path / "state.json"), \
         patch.object(telemetry, "LLM_STDOUT", tmp_path / "llm.log"):
        begin_llm_stream()
        update_llm_stream("response token=secret-value generated")
        live = get_state()
        assert live["llm_stream_active"] is True
        assert live["llm_stream_started_at"].endswith(("AM", "PM"))
        assert "[REDACTED]" in live["llm_stream_text"] and "secret-value" not in live["llm_stream_text"]
        finish_llm_stream()
        assert get_state()["llm_stream_active"] is False
        log_llm("response token=secret-value generated")
        line = (tmp_path / "llm.log").read_text(encoding="utf-8").strip()
        assert line.startswith("[") and "]" in line
        stamp = line.split("]", 1)[0][1:]
        assert "+" not in stamp and "T" not in stamp and ":" in stamp
        assert stamp.endswith(("AM", "PM"))
        assert "[REDACTED]" in line and "secret-value" not in line
        assert get_state()["generating"] is True


def test_multiline_llm_response_uses_one_shared_timestamp(tmp_path):
    from drs_dashboard_telemetry import log_llm
    import drs_dashboard_telemetry as telemetry
    with patch.object(telemetry, "LOG_DIR", tmp_path), \
         patch.object(telemetry, "STATE_FILE", tmp_path / "state.json"), \
         patch.object(telemetry, "LLM_STDOUT", tmp_path / "llm.log"):
        log_llm("First paragraph.\nSecond paragraph.\nThird line.")
        rows = (tmp_path / "llm.log").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 3
    stamps = [row.split("]", 1)[0] for row in rows]
    assert len(set(stamps)) == 1
    assert [row.split("] ", 1)[1] for row in rows] == [
        "First paragraph.", "Second paragraph.", "Third line."]
