from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drs_self_repair as repair


class StyleAlignmentRepairTests(unittest.TestCase):
    def test_quote_split_maps_multiple_runtime_sentences_to_one_ordered_style_row(self):
        rows = [
            {"text": "He checked resale comps online.", "style_instruction": "restrained"},
            {"text": "Somebody's fake dresser. Still worth something to a stager.",
             "style_instruction": "matter-of-factly resigned"},
            {"text": "We loaded the boxes first.", "style_instruction": "steady"},
        ]
        runtime = [
            "He checked resale comps online.",
            "Somebody's fake dresser.",
            "Still worth something to a stager.",
            "We loaded the boxes first.",
        ]
        mapped = repair.map_style_rows(runtime, rows)
        self.assertEqual([r["style_instruction"] for r in mapped],
                         ["restrained", "matter-of-factly resigned",
                          "matter-of-factly resigned", "steady"])

    def test_action_from_grouped_quote_row_is_kept_only_on_tagged_chunk(self):
        rows = [{"text": "Somebody's fake dresser. Still worth something to a stager.",
                 "style_instruction": "dry", "action": "sighs",
                 "action_timing": "before", "action_instruction": "Sigh, then speak the line."}]
        mapped = repair.map_style_rows([
            "Somebody's fake dresser.", "(sighs) Still worth something to a stager."
        ], rows)
        self.assertIsNone(mapped[0].get("action"))
        self.assertEqual(mapped[1].get("action"), "sighs")
        units = repair.collapse_style_units(
            ["Somebody's fake dresser.", "(sighs) Still worth something to a stager."],
            mapped)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["source_row_index"], 0)
        self.assertEqual(units[0]["text"],
                         "Somebody's fake dresser. (sighs) Still worth something to a stager.")
        self.assertEqual(units[0]["row"].get("action"), "sighs")

    def test_dialogue_part_maps_at_cursor_and_ignores_later_paragraph_rows(self):
        rows = [
            {"text": "He checked the listing."},
            {"text": "Somebody's fake dresser. Still worth something to a stager."},
            {"text": "We both knew the price."},
        ]
        runtime = ["Somebody's fake dresser.", "Still worth something to a stager."]
        mapped = repair.map_style_rows(runtime, rows, start_row=1)
        self.assertEqual([row["_source_row_index"] for row in mapped], [1, 1])
        units = repair.collapse_style_units(runtime, mapped)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["source_row_index"], 1)
        self.assertEqual(units[0]["text"], rows[1]["text"])

    def test_fragmented_style_row_spans_fx_parts_and_finishes_exactly(self):
        rows = [{"text": "Then Alicia, fast and low, her voice not meant for me at all: Don't."}]
        cursor = {"index": 0, "pending_tokens": []}
        first = repair.map_style_rows(
            ["Then Alicia, fast and low, her voice not meant for me at all:"],
            rows, cursor_state=cursor)
        self.assertEqual(cursor["index"], 0)
        self.assertTrue(cursor["pending_tokens"])
        second = repair.map_style_rows(["Don't."], rows, cursor_state=cursor)
        self.assertEqual(cursor["index"], 1)
        self.assertEqual(first[0]["_source_row_index"], 0)
        self.assertEqual(second[0]["_source_row_index"], 0)
        repair.finish_style_alignment(cursor, rows)

    def test_punctuation_differences_do_not_break_word_order_alignment(self):
        rows = [{"text": "Only getting stranger\"."}, {"text": "Good story"}]
        cursor = {"index": 0, "pending_tokens": []}
        a = repair.map_style_rows(["Only getting stranger ."], rows, cursor_state=cursor)
        b = repair.map_style_rows(["Good story."], rows, cursor_state=cursor)
        self.assertEqual([a[0]["_source_row_index"], b[0]["_source_row_index"]], [0, 1])
        repair.finish_style_alignment(cursor, rows)

    def test_detached_period_joins_previous_sentence_without_dropping_or_duplicating_words(self):
        rows = [{"text": "Good story", "style_instruction": "plain"},
                {"text": ".", "style_instruction": "bad empty row"},
                {"text": "Feels awfully thin after everything that just happened.",
                 "style_instruction": "understated"}]
        cursor = {"index": 0, "pending_tokens": []}
        first = repair.map_style_rows(["Good story."], rows, cursor_state=cursor)
        second = repair.map_style_rows(
            ["Feels awfully thin after everything that just happened."], rows,
            cursor_state=cursor)
        self.assertEqual(first[0]["_source_row_index"], 0)
        self.assertEqual(second[0]["_source_row_index"], 1)
        self.assertEqual(second[0]["style_instruction"], "understated")
        repair.finish_style_alignment(cursor, rows)

    def test_runtime_period_fragment_is_joined_to_previous_sentence_exactly_once(self):
        rows = [
            {"text": "That single line."},
            {"text": "Good story", "style_instruction": "weighty"},
            {"text": ".", "style_instruction": "empty"},
            {"text": "feels awfully thin after everything that just happened."},
        ]
        runtime = ["That single line.", "Good story", ".",
                   "feels awfully thin after everything that just happened."]
        mapped = repair.map_style_rows(runtime, rows)
        units = repair.collapse_style_units(runtime, mapped)
        self.assertEqual([unit["text"] for unit in units], [
            "That single line.", "Good story.",
            "feels awfully thin after everything that just happened."])
        self.assertEqual(" ".join(unit["text"] for unit in units),
                         "That single line. Good story. feels awfully thin after everything that just happened.")

    def test_one_runtime_sentence_can_reconcile_multiple_style_rows_without_duplication(self):
        rows = [
            {"text": "That simple", "style_instruction": "quiet"},
            {"text": "thanks", "style_instruction": "warm"},
            {"text": "feels heavy after hearing all of that dread unfold.",
             "style_instruction": "somber"},
        ]
        runtime = ["That simple thanks feels heavy after hearing all of that dread unfold."]
        mapped = repair.map_style_rows(runtime, rows)
        units = repair.collapse_style_units(runtime, mapped)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["text"], runtime[0])
        self.assertEqual(units[0]["row"]["style_instruction"], "quiet; warm; somber")
        self.assertEqual(repair._normal_tokens(units[0]["text"]),
                         repair._normal_tokens("That simple thanks feels heavy after hearing all of that dread unfold."))

    def test_unrelated_or_reordered_runtime_sentence_fails_closed(self):
        rows = [{"text": "First line.", "style_instruction": "calm"},
                {"text": "Second line.", "style_instruction": "tense"}]
        with self.assertRaisesRegex(ValueError, "cannot align runtime sentence"):
            repair.map_style_rows(["Second line.", "Unrelated line."], rows)


class BoundedSelfRepairTests(unittest.TestCase):
    def test_only_allowlisted_recoverable_failures_are_classified(self):
        self.assertEqual(repair.classify_failure(
            "RuntimeError: no ordered style record for sentence 2", "segments"),
            "style_manifest")
        self.assertEqual(repair.classify_failure(
            "Higgs request timed out while waiting for completion", "segments"),
            "transient_tts")
        self.assertIsNone(repair.classify_failure(
            "FileNotFoundError: missing arbitrary script", "segments"))
        self.assertIsNone(repair.classify_failure(
            "no ordered style record", "publish"))

    def test_repair_budget_is_bounded_per_episode_stage_segment_and_signature(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            self.assertTrue(repair.claim_repair_attempt(
                ep, "segments", "story_01", "style_manifest"))
            self.assertFalse(repair.claim_repair_attempt(
                ep, "segments", "story_01", "style_manifest"))
            self.assertTrue(repair.claim_repair_attempt(
                ep, "segments", "story_02", "style_manifest"))

    def test_incident_report_redacts_credentials_and_records_no_source_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            error = RuntimeError("request failed api_key=secret-value")
            report = repair.write_incident(ep, "segments", "story_01", error,
                                           "transient_tts", "retry_once", "recovered")
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "recovered")
            self.assertIn("[REDACTED]", data["error"])
            self.assertNotIn("secret-value", report.read_text(encoding="utf-8"))


class StageRecoveryTests(unittest.TestCase):
    def test_style_failure_runs_one_targeted_repair_then_retries_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            runs = iter([RuntimeError("no ordered style record for segment story_01 paragraph 13: mismatch"), "complete"])
            def run_stage():
                calls.append("stage")
                result = next(runs)
                if isinstance(result, Exception):
                    raise result
                return result
            def repair_style(target):
                calls.append(("repair", target))
                return "paragraph repaired"
            result = repair.run_with_recovery(Path(temp), "segments", run_stage,
                                              repair_style=repair_style)
            self.assertEqual(result, "complete")
            self.assertEqual(calls, ["stage", ("repair", ("story_01", 13)), "stage"])
            incidents = [json.loads(line) for line in
                         (Path(temp) / "self_repair" / "incidents.jsonl").read_text().splitlines()]
            self.assertEqual(incidents[-1]["status"], "recovered")

    def test_transient_tts_failure_retries_once_without_replanning_style(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            runs = iter([TimeoutError("Higgs request timed out"), "complete"])
            def run_stage():
                calls.append("stage")
                result = next(runs)
                if isinstance(result, Exception):
                    raise result
                return result
            def forbidden_repair(_target):
                self.fail("transient failures must not call the LLM style planner")
            result = repair.run_with_recovery(Path(temp), "segments", run_stage,
                                              repair_style=forbidden_repair,
                                              sleep_fn=lambda _seconds: None)
            self.assertEqual(result, "complete")
            self.assertEqual(calls, ["stage", "stage"])

    def test_unknown_failure_is_logged_and_not_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def run_stage():
                calls.append(1)
                raise RuntimeError("unexpected code defect")
            with self.assertRaisesRegex(RuntimeError, "unexpected code defect"):
                repair.run_with_recovery(Path(temp), "segments", run_stage)
            self.assertEqual(len(calls), 1)
            incidents = [json.loads(line) for line in
                         (Path(temp) / "self_repair" / "incidents.jsonl").read_text().splitlines()]
            self.assertEqual(incidents[-1]["status"], "unclassified_stop")


    def test_episode_stage_repair_cap_stops_without_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def fail():
                calls.append("run")
                raise RuntimeError("no ordered style record for segment story_01 paragraph 13")
            with self.assertRaisesRegex(RuntimeError, "no ordered style record"):
                repair.run_with_recovery(Path(temp), "segments", fail,
                                         repair_style=lambda _target: None,
                                         max_repairs_per_stage=0)
            self.assertEqual(calls, ["run"])
            incidents = [json.loads(line) for line in
                         (Path(temp) / "self_repair" / "incidents.jsonl").read_text().splitlines()]
            self.assertEqual(incidents[-1]["status"], "stage_repair_cap_reached")


if __name__ == "__main__":
    unittest.main()
