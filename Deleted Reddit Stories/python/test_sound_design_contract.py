"""Regression tests for quote-scoped room FX and word-anchored SFX."""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SB_ROOT = ROOT.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SB_ROOT))

import dialogue_fx as dfx
import render_episode_chunked as renderer
import sfx_mix
import sfx_word_alignment as alignment
import sound_design_planner as planner
import sound_stage


class PlannerRetryTests(unittest.TestCase):
    def test_coverage_fallback_summary_is_deterministic(self):
        plan = {"stories": {
            "1": {"dialogue_coverage_fallbacks": [{"quote": "line 1"}, {"quote": "line 2"}]},
            "2": {"dialogue_coverage_fallbacks": []},
        }}
        self.assertEqual(planner.dialogue_coverage_fallbacks(plan, [1, 2]),
                         [{"story": 1, "count": 2, "safe_no_location_defaults": False}])

    def test_single_word_markdown_emphasis_keeps_spoken_word(self):
        import tts_sentence_utils as tsu
        candidates = planner._collect_candidates(['He said, "*you* should leave."'])
        you_span = next(row for row in candidates if row["raw"] == "*you*")
        self.assertEqual(you_span["decision"], "keep")
        self.assertEqual(you_span["source"], "deterministic-single-word-emphasis")
        raw = 'He told me *you* should leave.'
        spoken, _ = tsu.normalize_tts_text(raw, spoken=True)
        display, _ = tsu.normalize_tts_text(raw, spoken=False)
        self.assertEqual(spoken, "He told me you should leave.")
        self.assertEqual(display, raw)
        footsteps = next(row for row in planner._collect_candidates(["*footsteps*"])
                         if row["raw"] == "*footsteps*")
        self.assertEqual(footsteps["decision"], "sound")

    def test_sound_stage_reuses_safe_no_location_defaults_but_replans_unsafe_ones(self):
        paragraphs = ["She whispered, \"Get out now.\""]
        record = {
            "text_sha256_16": planner._sha16("\\n\\n".join(paragraphs)),
            "dialogue_fx": [{"para": 1, "quote_index": 1, "quote": "Get out now.",
                             "location": None, "preset": "room", "intensity": 0.5}],
            "dialogue_coverage_fallbacks": [{"para": 1, "quote_index": 1,
                    "quote": "Get out now.", "policy": "no_location_data_default"}],
        }
        plan = {"generator": {"prompt_version": planner.PROMPT_VERSION},
                "stories": {"1": record}}
        with tempfile.TemporaryDirectory() as td, patch.object(
                planner, "_story_paragraphs", return_value=paragraphs):
            ep = Path(td)
            self.assertTrue(planner.dialogue_coverage_fallbacks_valid_record(record))
            self.assertFalse(sound_stage._plan_is_stale(plan, ep, [1]))
            record["dialogue_coverage_fallbacks"][0]["policy"] = "invented_location"
            self.assertFalse(planner.dialogue_coverage_fallbacks_valid_record(record))
            self.assertTrue(sound_stage._plan_is_stale(plan, ep, [1]))

    def test_loading_model_retries_but_refused_listener_falls_back_immediately(self):
        import urllib.error
        self.assertTrue(planner._is_transient(urllib.error.HTTPError(
            "http://127.0.0.1/v1/chat/completions", 503, "Loading model", {}, None)))
        self.assertFalse(planner._is_transient(urllib.error.URLError(
            OSError(10061, "No connection could be made because the target machine actively refused it"))))

    def test_omitted_quote_is_completed_without_inventing_location(self):
        paragraphs = ['She whispered …."Don\'t let them take me."']
        candidates = []
        validated = planner._validate_story_plan(
            {"ambience": [], "sfx": [], "meta": [], "dialogue": []},
            paragraphs, candidates)
        fallback = planner._complete_missing_quote_coverage(validated, paragraphs, candidates)
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["quote"], "Don't let them take me.")
        self.assertEqual(fallback[0]["policy"], "no_location_data_default")
        self.assertEqual(planner._missing_dialogue_assignments(validated["dialogue"], paragraphs), [])
        self.assertTrue(planner.dialogue_coverage_fallbacks_valid_record({
            "dialogue_fx": validated["dialogue"],
            "dialogue_coverage_fallbacks": fallback,
        }))

    def test_parse_failure_still_runs_bounded_quote_location_pass(self):
        paragraphs = ['He said, "Leave now."']
        def fake_fill(messages, **_kwargs):
            return '{"dialogue":[{"id":1,"location":"room","preset":"room","intensity":0.6}]}'
        with tempfile.TemporaryDirectory() as td, \
                patch.object(planner, "_story_paragraphs", return_value=paragraphs), \
                patch.object(planner, "_story_title", return_value="Test story"), \
                patch.object(planner, "_collect_candidates", return_value=[]), \
                patch.object(planner, "_llm_story_plan", side_effect=ValueError("unparseable planner JSON")), \
                patch.dict(sys.modules, {"local_llm": types.SimpleNamespace(text=fake_fill)}):
            record = planner.build_story_plan(Path(td), 1)
        self.assertFalse(record["llm"]["ok"])
        self.assertTrue(record["dialogue_quote_fill_ok"])
        self.assertNotIn("dialogue_coverage_fallbacks", record)
        self.assertIsNone(record["dialogue_fx"][0]["location"])
        self.assertEqual(record["dialogue_fx"][0]["preset"], "room")

    def test_missing_quote_fill_uses_bounded_llm_rows(self):
        import local_llm
        paragraphs = ['She whispered, "Can you hear me?"']
        missing = [{"para": 1, "quote_index": 1, "quote": "Can you hear me?"}]
        reply = '{"dialogue":[{"id":1,"location":"room","preset":"room","intensity":0.7}]}'
        with patch.object(local_llm, "text", return_value=reply):
            rows = planner._llm_complete_missing_quote_rows(26, "Test", paragraphs, missing)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["para"], rows[0]["quote_index"], rows[0]["quote"]),
                         (1, 1, "Can you hear me?"))
        self.assertEqual(rows[0]["preset"], "room")

    def test_quote_fill_batches_keep_full_context_local_and_bounded(self):
        import local_llm
        para1 = 'FIRST_TARGET_PARAGRAPH ' + ' '.join(f'"A{i}."' for i in range(1, 9))
        para2 = 'SECOND_TARGET_PARAGRAPH ' + ' '.join(f'"B{i}."' for i in range(1, 4))
        paragraphs = [para1, para2, 'UNRELATED_PARAGRAPH MUST NOT BE SENT']
        missing = ([{"para": 1, "quote_index": i, "quote": f"A{i}."} for i in range(1, 9)]
                   + [{"para": 2, "quote_index": i, "quote": f"B{i}."} for i in range(1, 4)])
        prompts = []
        def fake_llm(messages, **kwargs):
            prompt = messages[1]["content"]
            prompts.append(prompt)
            self.assertEqual(kwargs["max_tokens"], 6000)
            ids = [int(line.split()[1].rstrip(":")) for line in prompt.splitlines()
                   if line.startswith("id ")]
            return json.dumps({"dialogue": [
                {"id": i, "location": "NO LOCATION DATA", "preset": "room", "intensity": 0.5}
                for i in ids]})
        with patch.object(local_llm, "text", side_effect=fake_llm):
            rows = planner._llm_complete_missing_quote_rows(27, "Test", paragraphs, missing)
        self.assertEqual(len(rows), 11)
        self.assertEqual(len(prompts), 2)
        self.assertIn(para1, prompts[0]); self.assertNotIn(para2, prompts[0])
        self.assertIn("Adjacent context is only for identifying the same speaker", prompts[0])
        self.assertIn(para2, prompts[1]); self.assertIn(para1, prompts[1])
        self.assertNotIn("UNRELATED_PARAGRAPH", "".join(prompts))

    def test_unresolved_rows_retry_singly_before_using_defaults(self):
        import local_llm
        paragraph = ' '.join(f'"Q{i}."' for i in range(1, 10))
        paragraphs = [paragraph]
        validated = planner._validate_story_plan({"dialogue": []}, paragraphs, [])
        calls = []
        def fake_llm(messages, **_kwargs):
            prompt = messages[1]["content"]
            ids = [int(line.split()[1].rstrip(":")) for line in prompt.splitlines()
                   if line.startswith("id ")]
            calls.append(ids)
            if len(calls) == 1:
                ids = ids[:-1]  # simulate one omitted JSON row in the first batch
            return json.dumps({"dialogue": [
                {"id": i, "location": "NO LOCATION DATA", "preset": "room", "intensity": 0.5}
                for i in ids]})
        with patch.object(local_llm, "text", side_effect=fake_llm):
            fallbacks = planner._complete_missing_quote_coverage(
                validated, paragraphs, [], story=27, title="Test", llm_fill=True,
                force_all_quotes=True)
        self.assertEqual(fallbacks, [])
        self.assertEqual(len(validated["dialogue"]), 9)
        self.assertEqual([len(batch) for batch in calls], [8, 1, 1])

    def test_empty_quote_marks_are_not_required_dialogue_fx(self):
        paragraphs = ['He said " " and closed the transcript.']
        candidates = []
        deterministic = planner._validate_story_plan(
            planner._deterministic_story_plan(paragraphs, candidates),
            paragraphs, candidates)
        self.assertEqual(deterministic["dialogue"], [])
        self.assertEqual(planner._missing_dialogue_assignments(deterministic["dialogue"], paragraphs), [])


class DialogueBoundaryTests(unittest.TestCase):
    def test_fx_is_only_on_quote_marks_and_indexed_by_occurrence(self):
        text = 'She said, "Same words." I looked away. Then, "Same words."'
        runs = dfx.split_dialogue_runs(text)
        self.assertEqual([kind for kind, _ in runs],
                         ["narration", "dialogue", "narration", "dialogue"])
        self.assertEqual(runs[0][1], "She said,")
        self.assertEqual(runs[1][1], '"Same words."')
        self.assertEqual(runs[2][1], "I looked away. Then,")
        self.assertEqual(runs[3][1], '"Same words."')
        plan = dfx.plan_paragraph(text, fx=None, quote_fx=[
            {"quote_index": 1, "quote": "Same words.", "preset": "radio", "intensity": 0.5},
            {"quote_index": 2, "quote": "Same words.", "preset": "cave", "intensity": 0.5},
        ])
        dialogue = [p for p in plan.parts if p["kind"] == "dialogue"]
        narration = [p for p in plan.parts if p["kind"] == "narration"]
        self.assertEqual([p["quote_index"] for p in dialogue], [1, 2])
        self.assertEqual([p["fx"]["preset"] for p in dialogue], ["radio", "cave"])
        self.assertTrue(all(not p.get("fx") for p in narration))
        incomplete = dfx.plan_paragraph(text, fx=None, quote_fx=[
            {"quote_index": 1, "quote": "Same words.", "preset": "room", "intensity": 0.5}
        ])
        incomplete_dialogue = [p for p in incomplete.parts if p["kind"] == "dialogue"]
        self.assertEqual([p["quote_index"] for p in incomplete_dialogue], [1, 2])
        self.assertEqual([p["fx"]["preset"] for p in incomplete_dialogue], ["room", "room"])
        self.assertEqual(incomplete_dialogue[1]["fx"]["intensity"], 0.5)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            dfx.plan_paragraph(text, fx=None, quote_fx=[
                {"quote_index": 1, "quote": "wrong text", "preset": "room", "intensity": 0.5},
                {"quote_index": 2, "quote": "Same words.", "preset": "room", "intensity": 0.5}
            ])

    def test_planner_requires_exact_per_quote_occurrence(self):
        paragraph = 'He asked, "Same words." Later, "Same words."'
        raw = {"ambience": [], "sfx": [], "dialogue": [
            {"para": 1, "quote_index": 1, "quote": "Same words.", "location": "radio", "preset": "radio", "intensity": 0.5},
            {"para": 1, "quote_index": 2, "quote": "Same words.", "location": "cave", "preset": "cave", "intensity": 0.5},
        ]}
        validated = planner._validate_story_plan(raw, [paragraph], [])
        self.assertEqual(planner._missing_dialogue_assignments(validated["dialogue"], [paragraph]), [])
        incomplete = planner._validate_story_plan({**raw, "dialogue": raw["dialogue"][:1]},
                                                  [paragraph], [])
        missing = planner._missing_dialogue_assignments(incomplete["dialogue"], [paragraph])
        invalid = planner._validate_story_plan({"dialogue": [
            {"para": 1, "quote_index": 1, "quote": "Same words.",
             "preset": "far_room", "intensity": 0.5}]}, [paragraph], [])
        self.assertFalse(any(d.get("preset") == "far_room" for d in invalid["dialogue"]))

    def test_no_location_data_carries_latest_real_location_not_source_fx(self):
        paragraphs = [
            'In the basement, he whispered, "Where are we?"',
            'She replied, "I cannot tell."',
            'The ghost in the mirror said, "Look behind you."',
            'The next speaker said, "It is still here."',
        ]
        raw = {"dialogue": [
            {"para": 1, "quote_index": 1, "quote": "Where are we?", "location": "basement", "preset": "basement"},
            {"para": 2, "quote_index": 1, "quote": "I cannot tell.", "location": "NO LOCATION DATA", "preset": "NO LOCATION DATA"},
            {"para": 3, "quote_index": 1, "quote": "Look behind you.", "location": "NO LOCATION DATA", "preset": "mirror"},
            {"para": 4, "quote_index": 1, "quote": "It is still here.", "location": "NO LOCATION DATA", "preset": "NO LOCATION DATA"},
        ]}
        rows = planner._validate_story_plan(raw, paragraphs, [])['dialogue']
        # A preset without exact text evidence is not trusted. Unknown speakers
        # must not inherit another character's setting; the source-only mirror
        # cue remains source-grounded and spatially isolated.
        self.assertEqual([row['preset'] for row in rows],
                         ['room', 'room', 'mirror', 'room'])
        self.assertEqual(rows[0]['location_resolution'], 'default_room_no_prior_location')
        self.assertEqual(rows[1]['location_resolution'], 'default_room_no_prior_location')
        self.assertEqual(rows[2]['location_resolution'], 'source_effect_no_location')
        self.assertEqual(rows[3]['location_resolution'], 'default_room_no_prior_location')
        first_missing = planner._validate_story_plan({"dialogue": [
            {"para": 1, "quote_index": 1, "quote": "Where are we?",
             "location": "NO LOCATION DATA", "preset": "NO LOCATION DATA"}]},
            paragraphs[:1], [])['dialogue'][0]
        self.assertEqual(first_missing['preset'], 'room')
        self.assertEqual(first_missing['location_resolution'], 'default_room_no_prior_location')

    def test_llm_receives_full_paragraph_and_quote_fill_is_bounded(self):
        paragraph = 'The room fell silent. She said, "Go now."'
        captured = {}
        def fake_plan(messages, **_kwargs):
            captured["initial_system"] = messages[0]["content"]
            captured["initial"] = messages[1]["content"]
            return '{"ambience":[],"sfx":[],"meta":[],"dialogue":[]}'
        with patch.dict(sys.modules, {"local_llm": types.SimpleNamespace(text=fake_plan)}):
            planner._llm_story_plan(1, "Test", [paragraph], [])
        self.assertIn("sound designer", captured["initial_system"].lower())
        self.assertIn(f"[1] {paragraph}", captured["initial"])
        self.assertIn('"dialogue":[]', captured["initial"])

        def fake_fill(messages, **_kwargs):
            captured["fill_system"] = messages[0]["content"]
            captured["fill"] = messages[1]["content"]
            return ('{"dialogue":[{"id":1,"location":"room","preset":"room",'
                    '"location_evidence":"The room fell silent","speaker":"She",'
                    '"intensity":0.5}]}')
        missing = [{"para": 1, "quote_index": 1, "quote": "Go now."}]
        with patch.dict(sys.modules, {"local_llm": types.SimpleNamespace(text=fake_fill)}):
            rows = planner._llm_complete_missing_quote_rows(1, "Test", [paragraph], missing)
        self.assertEqual(len(rows), 1)
        self.assertIn("dialogue", captured["fill_system"].lower())
        self.assertIn(f"[1] {paragraph}", captured["fill"])
        self.assertIn("NO LOCATION DATA", captured["fill"])
        self.assertIn("quote_index 1", captured["fill"])

    def test_validator_preserves_nonlocal_quote_indices(self):
        paragraphs = ["previous paragraph", "multiple quote runs"]
        rows = [{"para": 2, "quote_index": i, "quote": quote,
                 "location": "NO LOCATION DATA", "preset": "room"}
                for i, quote in ((2, "first"), (3, "second"), (4, "third"))]
        raw = {"ambience": [], "sfx": [], "meta": [], "dialogue": rows}
        with patch.object(planner, "_dialogue_occurrences",
                          return_value=[[], [(2, "first"), (3, "second"), (4, "third")]]):
            validated = planner._validate_story_plan(raw, paragraphs, [])
        self.assertEqual([(row["quote_index"], row["quote"]) for row in validated["dialogue"]],
                         [(2, "first"), (3, "second"), (4, "third")])

    def test_deterministic_quote_fallback_uses_valid_neutral_preset(self):
        paragraphs = ['Narrator said, "Stay there."']
        raw = planner._deterministic_story_plan(paragraphs, [])
        self.assertEqual(raw["dialogue"][0]["preset"], "room")
        validated = planner._validate_story_plan(raw, paragraphs, [])
        self.assertEqual(planner._missing_dialogue_assignments(
            validated["dialogue"], paragraphs), [])
        self.assertEqual(validated["dialogue"][0]["location_resolution"],
                         "default_room_no_prior_location")

    def test_quote_location_is_evidence_gated_and_tracked_per_speaker(self):
        paragraphs = [
            'Alice stood in the basement and said, "Stay here."',
            'Alice whispered, "I heard it again."',
            'Bob answered, "I am not staying."',
        ]
        raw = {"dialogue": [
            {"para": 1, "quote_index": 1, "quote": "Stay here.",
             "location": "basement", "preset": "basement",
             "location_evidence": "in the basement", "speaker": "Alice"},
            {"para": 2, "quote_index": 1, "quote": "I heard it again.",
             "location": "NO LOCATION DATA", "preset": "NO LOCATION DATA",
             "speaker": "Alice"},
            {"para": 3, "quote_index": 1, "quote": "I am not staying.",
             "location": "NO LOCATION DATA", "preset": "NO LOCATION DATA",
             "speaker": "Bob"},
        ]}
        rows = planner._validate_story_plan(raw, paragraphs, [])['dialogue']
        self.assertEqual([row['preset'] for row in rows], ['basement', 'basement', 'room'])
        self.assertEqual(rows[1]['location_resolution'], 'same_speaker_location')
        self.assertEqual(rows[2]['location_resolution'], 'default_room_no_prior_location')

    def test_unproven_location_evidence_is_rejected(self):
        paragraph = 'He said, "Leave now."'
        raw = {"dialogue": [{"para": 1, "quote_index": 1, "quote": "Leave now.",
                             "location": "basement", "preset": "basement",
                             "location_evidence": "in the attic", "speaker": "He"}]}
        row = planner._validate_story_plan(raw, [paragraph], [])['dialogue'][0]
        self.assertEqual(row['preset'], 'room')
        self.assertIsNone(row['location'])

    def test_reach_factory_overrides_and_preset_specific_changes(self):
        import reach_reverb
        room = reach_reverb.factory_settings("room")
        self.assertIn("Party next door", room["source_preset"])
        self.assertAlmostEqual(dfx.PRESETS["room"]["tail"], 1.0, places=3)
        self.assertAlmostEqual(dfx.PRESETS["room"]["reverb_time_override"], 1.0 / 3.0, places=3)
        self.assertEqual(dfx.PRESETS["room"]["post"], "")
        self.assertEqual(dfx.PRESETS["cave"]["reach_preset"], dfx.PRESETS["stairwell"]["reach_preset"])
        self.assertEqual(reach_reverb.factory_settings(dfx.PRESETS["cave"]["reach_preset"]),
                         reach_reverb.factory_settings(dfx.PRESETS["stairwell"]["reach_preset"]))
        for key in ("reach_preset", "tail", "post"):
            self.assertEqual(dfx.PRESETS["cave"][key], dfx.PRESETS["stairwell"][key])
        self.assertEqual(dfx.PRESETS["car"]["tail"], 0.25)
        self.assertEqual(dfx.PRESETS["outside"]["wet_fraction"], 0.05)
        self.assertNotIn("radio", reach_reverb.FACTORY_PRESETS)
        self.assertEqual(dfx.PRESETS["radio"]["wet_fraction"], 0.0)
        self.assertEqual(dfx.PRESETS["radio"]["post"], "highpass=f=520,lowpass=f=3100")
        self.assertNotIn("far_room", dfx.PRESETS)
        self.assertNotIn("far_room", reach_reverb.FACTORY_PRESETS)
        self.assertIn("ghost", dfx.PRESETS["mirror"]["desc"])
        self.assertIn("demons", dfx.PRESETS["dread"]["desc"])
        self.assertEqual(dfx.PRESETS["dread"]["wet_mix"], 0.50)
        self.assertEqual(dfx.PRESETS["dread"]["post"], "rubberband=pitch=0.5:tempo=1.0")

    def test_every_non_dread_alias_loads_a_real_reach_factory_preset(self):
        import reach_reverb
        aliases = {name: spec["reach_preset"] for name, spec in dfx.PRESETS.items()
                   if spec.get("reach_preset")}
        self.assertEqual(set(aliases), set(dfx.PRESETS) - {"dread", "radio"})
        for name, alias in aliases.items():
            with self.subTest(preset=name):
                values = reach_reverb.factory_settings(alias)
                self.assertTrue((reach_reverb.PROJECT / values["preset_file"]).is_file())
                self.assertGreater(values["ReverbTime"], 0)
                if dfx.PRESETS[name].get("wet_fraction") == 0.0:
                    self.assertEqual(dfx.PRESETS[name]["tail"], 0.0)
                elif name != "car":
                    expected = max(1.0, dfx.PRESETS[name].get(
                        "reverb_time_override", values["ReverbTime"]))
                    self.assertAlmostEqual(dfx.PRESETS[name]["tail"], expected, places=2)


class WordTimedMixTests(unittest.TestCase):
    def test_anchor_resolves_from_word_timestamp_not_fraction(self):
        words = [
            {"word": "the", "start": 0.11, "end": 0.25},
            {"word": "door", "start": 0.27, "end": 0.55},
            {"word": "opened", "start": 0.58, "end": 0.93},
        ]
        self.assertAlmostEqual(alignment.find_anchor_time(words, "door opened"), 0.27, places=3)
        plan = {"stories": {"1": {"ambience": [], "sfx": [
            {"para": 1, "prompt": "test thump", "source": "llm", "anchor": "door opened",
             "anchor_mode": "word", "seconds": 2.0, "offset_frac": 0.99, "level_db": -2.0}
        ]}}}
        timeline = [{"kind": "story_card", "story": 1, "para": 1, "start": 10.0,
                     "duration": 5.0, "word_timings": words}]
        with patch.object(sfx_mix.sfx_library, "find", return_value={"path": "wav/test.wav"}), \
             patch.object(sfx_mix, "_approved_path_for_kind", return_value=True):
            cue = sfx_mix.cue_schedule(plan, timeline)[0]
        self.assertEqual(cue["start_s"], 10.27)
        self.assertEqual(cue["anchor_word_time_s"], 0.27)
        self.assertEqual(cue["level_db"], sfx_mix.SFX_DB)

    def test_current_sfx_level_and_300ms_edges(self):
        self.assertEqual(sfx_mix.SFX_DB, 0.0)
        self.assertAlmostEqual(sfx_mix.SHOT_EDGE_FADE_S, 0.3, places=6)
        self.assertEqual(sfx_mix._one_shot_gain_db(0.0, -25.0), 25.0)
        self.assertEqual(sfx_mix._one_shot_gain_db(0.0, -2.0), 2.0)
        self.assertEqual(sfx_mix.AMBIENCE_DB, 0.0)
        self.assertEqual(sfx_mix.AMBIENCE_DUCK_DB, -12.0)
        self.assertEqual(sfx_mix.AMBIENCE_TARGET_LUFS, -24.0)
        self.assertEqual(renderer.MUSIC_DB, "-13")
        self.assertAlmostEqual(renderer.DUCK_RATIO, 1.052632, places=6)
        self.assertAlmostEqual(renderer.AMBIENCE_DUCK_RATIO, 1.052632, places=6)
        self.assertAlmostEqual(renderer.SFX_DUCK_RATIO, 1.052632, places=6)


class PlanMixMigrationTests(unittest.TestCase):
    def test_old_plan_mix_metadata_migrates_without_llm_replanning(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_101"
            ep.mkdir()
            plan_path = ep / "sound_design.json"
            old = {
                "episode": ep.name,
                "generator": {"prompt_version": planner.PROMPT_VERSION, "created": "old"},
                "sfx_db_default": -8,
                "workflow_contract": {"ambience_mix": {"file_lufs": -24,
                                                           "base_db": -10,
                                                           "ducked_db_under_voice": -12}},
                "stories": {"1": {"ambience": [{"prompt": "quiet room", "level_db": -10,
                                                   "duck_db_under_voice": -12}],
                                   "sfx": [{"prompt": "knock", "level_db": -8}],
                                   "meta_spans": [], "text_sha256_16": "unchanged",
                                   "llm": {"ok": True}}}}
            plan_path.write_text(json.dumps(old), encoding="utf-8")
            migrated = planner.build_plan(ep, stories=[1])
            saved = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["workflow_contract"]["ambience_mix"]["normalization_peak_dbfs"], 0)
        self.assertEqual(saved["workflow_contract"]["ambience_mix"]["base_db"], -11)
        self.assertEqual(saved["workflow_contract"]["ambience_mix"]["ducked_db_under_voice"], -12)
        self.assertEqual(saved["workflow_contract"]["audio_layers"]["normalize_peak_dbfs"], 0)
        self.assertEqual(saved["workflow_contract"]["audio_layers"]["one_shot_sfx_db"], -9)
        self.assertEqual(saved["workflow_contract"]["audio_layers"]["one_shot_sfx_ducked_db"], -10)
        self.assertEqual(saved["workflow_contract"]["music_mix"]["ducked_db_under_voice"], -14)
        self.assertEqual(saved["stories"]["1"]["ambience"][0]["level_db"], 0.0)
        self.assertEqual(saved["stories"]["1"]["ambience"][0]["duck_db_under_voice"], -12.0)
        self.assertEqual(saved["stories"]["1"]["ambience"][0]["normalization_peak_dbfs"], 0)
        self.assertEqual(saved["stories"]["1"]["sfx"][0]["final_layer_db"], -9)
        self.assertEqual(saved["stories"]["1"]["sfx"][0]["duck_db_under_voice"], -10)
        self.assertNotIn("normalization_lufs", saved["stories"]["1"]["ambience"][0])
        self.assertEqual(saved["stories"]["1"]["sfx"][0]["level_db"], 0.0)
        self.assertEqual(saved["stories"]["1"]["text_sha256_16"], "unchanged")
        self.assertEqual(migrated["stories"]["1"]["llm"]["ok"], True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
