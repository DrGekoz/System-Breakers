import os,sys,unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import sfx_mix

class SemanticFallbackTests(unittest.TestCase):
    def test_explicit_opt_out_uses_exact_only(self):
        with patch.object(sfx_mix.sfx_library,"find",return_value=None) as find,patch.dict(os.environ,{"DRS_CLAP_SFX":"0"}):
            self.assertIsNone(sfx_mix._resolve_sound("distant knock","sfx",4))
            find.assert_called_once()

    def test_measured_hit_lateness_becomes_pre_roll_and_moves_clip_earlier(self):
        cues=[{"prompt":"door slam","start_s":4.0,"pre_roll_s":0.0,"anchor_word_time_s":2.5,"anchor_target_s":4.0}]
        report={"off_target":[{"prompt":"door slam","anchor_target_s":4.0,"hit_offset_ms":155}]}
        changed=sfx_mix.correct_hit_prerolls(cues,report)
        self.assertEqual(changed,[cues[0]])
        self.assertAlmostEqual(cues[0]["pre_roll_s"],0.155,places=3)
        self.assertAlmostEqual(cues[0]["start_s"],3.845,places=3)

    def test_measured_preroll_is_bounded_by_available_lead_in(self):
        cues=[{"prompt":"door slam","start_s":0.0,"pre_roll_s":0.0,"anchor_word_time_s":0.1,"anchor_target_s":0.0}]
        report={"off_target":[{"prompt":"door slam","anchor_target_s":0.0,"hit_offset_ms":250}]}
        self.assertEqual(sfx_mix.correct_hit_prerolls(cues,report),[])
        self.assertEqual(cues[0]["start_s"],0.0)

    def test_boundary_allows_only_tiny_cross_segment_preroll_for_slow_attack(self):
        cues=[{"prompt":"shouting","start_s":493.593,"pre_roll_s":0.0,"anchor_word_time_s":0.0,"anchor_target_s":493.593}]
        report={"off_target":[{"prompt":"shouting","anchor_target_s":493.593,"hit_offset_ms":147}]}
        changed=sfx_mix.correct_hit_prerolls(cues,report)
        self.assertEqual(changed,[cues[0]])
        self.assertAlmostEqual(cues[0]["pre_roll_s"],0.05,places=3)
        self.assertAlmostEqual(cues[0]["start_s"],493.543,places=3)

    def test_weak_nonmatching_labels_fail_closed(self):
        ranked=[{"score":.34,"semantic_overlap":0.0,"path":"C:/approved/heartbeat.wav"}]
        with patch.object(sfx_mix.sfx_library,"find",return_value=None),patch.dict(os.environ,{"DRS_CLAP_SFX":"1"}),patch("clap_sfx_match.match",return_value=ranked),patch.object(sfx_mix.sfx_library,"is_approved_source_path",return_value=True):
            self.assertIsNone(sfx_mix._resolve_sound("phone vibration","sfx",3))

    def test_lexically_grounded_candidate_can_beat_higher_unrelated_score(self):
        ranked=[{"score":.43,"semantic_overlap":0.0,"path":"C:/approved/unrelated.wav","key":"unrelated"},
                {"score":.31,"semantic_overlap":.5,"path":"C:/approved/wood_creak.wav","key":"grounded","prompt":"wood creak"}]
        with patch.object(sfx_mix.sfx_library,"find",return_value=None),patch.dict(os.environ,{"DRS_CLAP_SFX":"1"}),patch("clap_sfx_match.match",return_value=ranked),patch.object(sfx_mix.sfx_library,"is_approved_source_path",return_value=True):
            resolved=sfx_mix._resolve_sound("wooden creak","sfx",3)
        self.assertEqual(resolved["key"],"grounded")

    def test_clap_can_override_exact_hit_when_enabled(self):
        hit={"key":"old","path":"old.wav","kind":"sfx"}
        candidate={"key":"new","path":"C:/approved/sfx.wav","prompt":"door slam","kind":"sfx","score":.8}
        with tempfile.TemporaryDirectory() as temp:
            manifest=Path(temp)/"clap_sfx_manifest.json"
            manifest.write_text(json.dumps({"model":{"fake":"identity"}}),encoding="utf-8")
            with patch.object(sfx_mix.sfx_library,"CACHE_DIR",Path(temp)),patch.object(sfx_mix.sfx_library,"find",return_value=hit),patch.dict(os.environ,{},clear=False),patch("clap_sfx_match.match",return_value=[candidate]) as semantic,patch.object(sfx_mix.sfx_library,"is_approved_source_path",return_value=True):
                os.environ.pop("DRS_CLAP_SFX",None)
                resolved=sfx_mix._resolve_sound("door slam","sfx",3)
        semantic.assert_called_once()
        self.assertEqual(resolved["key"],"new")
        self.assertTrue(resolved["clap_match"]["exact_cache_overridden"])

    def test_low_confidence_clap_keeps_exact_hit(self):
        hit={"key":"old","path":"old.wav","kind":"sfx"}
        with patch.object(sfx_mix.sfx_library,"find",return_value=hit),patch.dict(os.environ,{"DRS_CLAP_SFX":"1","DRS_CLAP_MIN_SCORE":"0.25"}),patch("clap_sfx_match.match",return_value=[{"score":.19,"path":"C:/approved/weak.wav"}]):
            self.assertEqual(sfx_mix._resolve_sound("ambiguous","sfx",3),hit)

    def test_semantic_candidate_must_pass_approved_root(self):
        with patch.object(sfx_mix.sfx_library,"find",return_value=None),patch.dict(os.environ,{"DRS_CLAP_SFX":"1"}),patch("clap_sfx_match.match",return_value=[{"score":.8,"path":"C:/outside.wav"}]):
            with self.assertRaisesRegex(RuntimeError,"escaped approved source root"):
                sfx_mix._resolve_sound("unusual prompt","sfx",3)

if __name__=="__main__":unittest.main()
