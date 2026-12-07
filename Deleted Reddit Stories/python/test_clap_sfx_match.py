import sys, unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
import clap_sfx_match as clap

class ClapSfxMatcherTests(unittest.TestCase):
    def test_normalize_and_cosine_order(self):
        rows=clap.rank_vectors(np.array([1.,0.]),np.array([[0.,1.],[0.8,0.6],[1.,0.]]),[
            {"key":"side","kind":"sfx","duration_s":2,"onset_s":0},
            {"key":"near","kind":"sfx","duration_s":2,"onset_s":0},
            {"key":"exact","kind":"sfx","duration_s":2,"onset_s":0}],kind="sfx")
        self.assertEqual([x["key"] for x in rows],["exact","near","side"])
        self.assertAlmostEqual(rows[0]["score"],1.0)

    def test_kind_pool_separation(self):
        rows=clap.rank_vectors([1.,0.],[[1.,0.],[.9,.1]],[
            {"key":"bed","kind":"ambience"},{"key":"hit","kind":"sfx"}],kind="sfx")
        self.assertEqual([x["key"] for x in rows],["hit"])

    def test_uncertain_source_can_be_considered_for_one_shots_not_ambience(self):
        meta=[{"key":"certain","kind":"sfx"},{"key":"unsure","kind":"uncertain","class_proposal":"uncertain"}]
        rows=clap.rank_vectors([1.,0.],[[.99,(1-.99**2)**.5],[1.,0.]],meta,kind="sfx")
        self.assertEqual([x["key"] for x in rows],["certain","unsure"])
        self.assertEqual(rows[1]["uncertainty_penalty"],0.05)
        ambience=clap.rank_vectors([1.,0.],[[1.,0.]],[meta[1]],kind="ambience")
        self.assertEqual(ambience,[])
        meta=[{"key":"z","kind":"sfx","duration_s":3,"onset_s":.1},
              {"key":"a","kind":"sfx","duration_s":1,"onset_s":.2},
              {"key":"b","kind":"sfx","duration_s":1,"onset_s":.1}]
        rows=clap.rank_vectors([1.,0.],[[1.,0.]]*3,meta,kind="sfx",requested_seconds=1)
        self.assertEqual([x["key"] for x in rows],["b","a","z"])

    def test_token_and_duration_rerank_can_correct_clap_near_miss(self):
        rows=clap.rank_vectors([1.,0.],[[1.,0.],[.95,(1-.95**2)**.5]],[
            {"key":"quiet","kind":"sfx","prompt":"silence","path":"/explosion_quiet.wav","duration_s":1},
            {"key":"door","kind":"sfx","prompt":"door slam","path":"/door_slam.wav","duration_s":3}],kind="sfx",requested_seconds=3,query_text="door slam")
        self.assertEqual(rows[0]["key"],"door")
        self.assertGreater(rows[0]["score"],0.9)
        self.assertEqual(rows[0]["semantic_overlap"],1.0)

    def test_zero_or_nonfinite_embeddings_rejected(self):
        for bad in ([[0.,0.]],[[float("nan"),1.] ]):
            with self.subTest(bad=bad),self.assertRaises(ValueError):clap.normalize_rows(np.asarray(bad))

    def test_manifest_and_vector_row_mismatch_rejected(self):
        with self.assertRaises(ValueError):clap.rank_vectors([1.,0.],[[1.,0.] ],[],kind="sfx")

    def test_limit_and_duration_evidence(self):
        rows=clap.rank_vectors([1.,0.],[[1.,0.],[1.,0.],[1.,0.]],[
            {"key":"far","kind":"sfx","duration_s":8},
            {"key":"near","kind":"sfx","duration_s":4},
            {"key":"closest","kind":"sfx","duration_s":5}],kind="sfx",requested_seconds=5,limit=2)
        self.assertEqual([x["key"] for x in rows],["closest","near"])
        self.assertEqual(rows[0]["duration_distance_s"],0)

if __name__=="__main__":unittest.main()
