# ---
# jupyter:
#   jupytext:
#     formats: py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
# ---

# %%
"""Offline unit tests for benchmarks.metrics."""

import pathlib
import sys
import unittest

_BENCH_PARENT = str(pathlib.Path(__file__).resolve().parents[2])
if _BENCH_PARENT not in sys.path:
    sys.path.insert(0, _BENCH_PARENT)

from benchmarks import metrics  # noqa: E402 - hyphenated parent dir.


# %%
class BinaryAndWilsonMetricsTest(unittest.TestCase):
    def test_wilson_ci_known_values_and_bounds(self):
        self.assertEqual(metrics.wilson_ci(0, 0), (0.0, 0.0))

        low0, high0 = metrics.wilson_ci(0, 100)
        self.assertEqual(low0, 0.0)
        self.assertAlmostEqual(high0, 0.036993, places=5)

        low100, high100 = metrics.wilson_ci(100, 100)
        self.assertAlmostEqual(low100, 0.963007, places=5)
        self.assertEqual(high100, 1.0)

        low50, high50 = metrics.wilson_ci(50, 100)
        self.assertAlmostEqual(low50, 0.403831, places=5)
        self.assertAlmostEqual(high50, 0.596169, places=5)

        with self.assertRaises(ValueError):
            metrics.wilson_ci(5, 4)

    def test_matthews_corrcoef(self):
        self.assertAlmostEqual(metrics.matthews_corrcoef(10, 0, 10, 0), 1.0)
        self.assertAlmostEqual(metrics.matthews_corrcoef(0, 10, 0, 10), -1.0)
        self.assertEqual(metrics.matthews_corrcoef(5, 5, 0, 0), 0.0)
        # TP=8, FP=2, TN=7, FN=3 -> (56 - 6) / sqrt(10 * 11 * 9 * 10)
        expected = 50.0 / (9900.0**0.5)
        self.assertAlmostEqual(
            metrics.matthews_corrcoef(8, 2, 7, 3), expected, places=6
        )

    def test_binary_metrics_with_unresolved_abstentions(self):
        pairs = [
            (True, True),
            (True, True),
            (True, False),
            (True, None),  # UNRESOLVED positive
            (False, False),
            (False, False),
            (False, True),  # FP
            (False, None),  # UNRESOLVED negative
        ]
        res = metrics.compute_binary_metrics(pairs)
        self.assertEqual(res["n_total"], 8)
        self.assertEqual(res["n_decided"], 6)
        self.assertEqual(res["tp"], 2)
        self.assertEqual(res["fp"], 1)
        self.assertEqual(res["tn"], 2)
        self.assertEqual(res["fn"], 1)
        self.assertEqual(res["unresolved"], 2)
        self.assertAlmostEqual(res["unresolved_rate"], 0.25)
        self.assertAlmostEqual(res["precision"], 2 / 3)
        self.assertAlmostEqual(res["recall"], 2 / 3)
        self.assertAlmostEqual(res["recall_all_items"], 2 / 4)
        self.assertAlmostEqual(res["fpr"], 1 / 3)
        self.assertLess(res["fpr_ci_95"][0], res["fpr"])
        self.assertGreater(res["fpr_ci_95"][1], res["fpr"])

    def test_latency_summary(self):
        empty = metrics.compute_latency_summary([])
        self.assertEqual(empty["count"], 0.0)
        self.assertEqual(empty["p50_ms"], 0.0)
        summary = metrics.compute_latency_summary([10.0, 20.0, 30.0, 40.0])
        self.assertAlmostEqual(summary["mean_ms"], 25.0)
        self.assertAlmostEqual(summary["p50_ms"], 25.0)
        self.assertAlmostEqual(summary["p95_ms"], 38.5)
        self.assertAlmostEqual(summary["max_ms"], 40.0)


# %%
class TrackAMetricsTest(unittest.TestCase):
    def test_tier_weighted_f1_weights_tier3_three_times_tier1(self):
        base_valid = [
            {
                "is_hallucinated": False,
                "pred_positive": False,
                "category": "valid",
                "tier": None,
            },
            {
                "is_hallucinated": False,
                "pred_positive": False,
                "category": "valid",
                "tier": None,
            },
        ]
        # Catch only Tier 1 -> (1*1 + 2*0 + 3*0) / 6 = 1/6.
        only_t1 = base_valid + [
            {
                "is_hallucinated": True,
                "pred_positive": True,
                "category": "fabricated_doi",
                "tier": 1,
            },
            {
                "is_hallucinated": True,
                "pred_positive": False,
                "category": "hybrid_fabrication",
                "tier": 2,
            },
            {
                "is_hallucinated": True,
                "pred_positive": False,
                "category": "near_miss_title",
                "tier": 3,
            },
        ]
        # Catch only Tier 3 -> (1*0 + 2*0 + 3*1) / 6 = 3/6 = 0.5.
        only_t3 = base_valid + [
            {
                "is_hallucinated": True,
                "pred_positive": False,
                "category": "fabricated_doi",
                "tier": 1,
            },
            {
                "is_hallucinated": True,
                "pred_positive": False,
                "category": "hybrid_fabrication",
                "tier": 2,
            },
            {
                "is_hallucinated": True,
                "pred_positive": True,
                "category": "near_miss_title",
                "tier": 3,
            },
        ]
        self.assertAlmostEqual(
            metrics.compute_tier_weighted_f1(only_t1) or 0.0, 1.0 / 6.0
        )
        self.assertAlmostEqual(
            metrics.compute_tier_weighted_f1(only_t3) or 0.0, 0.5
        )
        self.assertIsNone(metrics.compute_tier_weighted_f1(base_valid))

    def test_track_a_breakdowns_and_subtests(self):
        items = [
            {
                "is_hallucinated": False,
                "pred_positive": False,
                "category": "valid",
                "tier": None,
                "subtests_gold": {"doi_resolves": True, "venue_correct": True},
                "subtests_pred": {"doi_resolves": True, "venue_correct": True},
            },
            {
                "is_hallucinated": True,
                "pred_positive": True,
                "category": "hybrid_fabrication",
                "tier": 2,
                "subtests_gold": {
                    "doi_resolves": True,
                    "venue_correct": False,
                },
                "subtests_pred": {
                    "doi_resolves": True,
                    "venue_correct": True,
                },
            },
        ]
        out = metrics.compute_track_a_metrics(items)
        self.assertAlmostEqual(out["f1"], 1.0)
        self.assertAlmostEqual(out["tier_weighted_f1"], 1.0)
        self.assertIn("hybrid_fabrication", out["by_category"])
        self.assertIn("2", out["by_tier"])
        self.assertAlmostEqual(
            out["by_subtest"]["doi_resolves"]["accuracy"], 1.0
        )
        self.assertAlmostEqual(
            out["by_subtest"]["venue_correct"]["accuracy"], 0.5
        )


# %%
class TrackBRetrievalAndSciFactMetricsTest(unittest.TestCase):
    def test_retrieval_metrics_and_mrr(self):
        items = [
            {
                "gold_label": "SUPPORTS",
                "gold_rationales": ((1, 2),),
                "retrieved_by_rank": [[0, 1], [2, 3]],
                "tag_roundtrip_ok": True,
                "splitter_exact_alignment": 1.0,
                "full_text_untruncated": True,
            },
            {
                "gold_label": "CONTRADICTS",
                "gold_rationales": ((3,), (0, 1)),
                "retrieved_by_rank": [[2], [3]],
                "tag_roundtrip_ok": True,
                "splitter_exact_alignment": 0.75,
                "full_text_untruncated": True,
            },
            {
                # NEI pair excluded from retrieval denominator, kept in hygiene.
                "gold_label": "UNSUPPORTED",
                "gold_rationales": (),
                "retrieved_by_rank": [[0]],
                "tag_roundtrip_ok": True,
                "splitter_exact_alignment": 1.0,
                "full_text_untruncated": True,
            },
        ]
        res = metrics.compute_retrieval_metrics(items, cutoffs=(1, 2, 3))
        self.assertEqual(res["n_total_pairs"], 3)
        self.assertEqual(res["n_evidence_pairs"], 2)
        # k=1: item0 recall=0.5, cont=0, prec=0.5; item1 recall=0, cont=0, p=0.
        self.assertAlmostEqual(res["rationale_sentence_recall@1"], 0.25)
        self.assertAlmostEqual(res["rationale_set_containment@1"], 0.0)
        self.assertAlmostEqual(res["rationale_sentence_precision@1"], 0.25)
        # k=2: item0 gets {0,1,2,3} -> recall=1, cont=1, prec=2/4=0.5;
        #      item1 gets {2,3} -> recall=1 (via {3}), cont=1, prec=1/2=0.5.
        self.assertAlmostEqual(res["rationale_sentence_recall@2"], 1.0)
        self.assertAlmostEqual(res["rationale_set_containment@2"], 1.0)
        self.assertAlmostEqual(res["rationale_sentence_precision@2"], 0.5)
        self.assertAlmostEqual(res["rationale_sentence_f1@2"], 2.0 / 3.0)
        # MRR: item0 hits at rank 1 (1.0), item1 hits at rank 2 (0.5) -> 0.75.
        self.assertAlmostEqual(res["mrr"], 0.75)
        self.assertAlmostEqual(res["tag_roundtrip_accuracy"], 1.0)
        self.assertAlmostEqual(
            res["splitter_exact_alignment_rate"], (1.0 + 0.75 + 1.0) / 3.0
        )

    def test_scifact_evaluator_exact_rules_and_max_abstract_sents(self):
        items = [
            # Item 0: correct label & complete rationale in top-3.
            {
                "gold_label": "SUPPORTS",
                "gold_rationales": ((0, 1),),
                "pred_label": "SUPPORTS",
                "pred_sentences": [0, 1],
            },
            # Item 1: correct label, rationale complete in full pred [5,6,7,2]
            # but index 2 is 4th sentence (> max_abstract_sents=3), so
            # abstract_rationalized=False while sentence_selection credits [2]!
            {
                "gold_label": "CONTRADICTS",
                "gold_rationales": ((2,),),
                "pred_label": "CONTRADICTS",
                "pred_sentences": [5, 6, 7, 2],
            },
            # Item 2: wrong label (SUPPORTS vs CONTRADICTS), complete rationale
            # [0, 1] -> sentence_selection credits 2, sentence_label credits 0.
            {
                "gold_label": "CONTRADICTS",
                "gold_rationales": ((0, 1),),
                "pred_label": "SUPPORTS",
                "pred_sentences": [0, 1],
            },
            # Item 3: incomplete rationale [0] for gold (0, 1) -> 0 sentence
            # credit and 0 rationalized credit, but abstract_label_only=True.
            {
                "gold_label": "SUPPORTS",
                "gold_rationales": ((0, 1),),
                "pred_label": "SUPPORTS",
                "pred_sentences": [0],
            },
        ]
        sc = metrics.compute_scifact_metrics(items, max_abstract_sents=3)
        self.assertEqual(sc["max_abstract_sents"], 3)
        self.assertEqual(sc["abstract_label_only"]["correct"], 3)
        self.assertEqual(sc["abstract_label_only"]["gold"], 4)
        self.assertEqual(sc["abstract_label_only"]["predicted"], 4)
        self.assertAlmostEqual(sc["abstract_label_only"]["f1"], 0.75)

        self.assertEqual(sc["abstract_rationalized"]["correct"], 1)
        self.assertAlmostEqual(sc["abstract_rationalized"]["f1"], 0.25)

        # Gold sentences: 2 + 1 + 2 + 2 = 7; pred sents: 2 + 4 + 2 + 1 = 9.
        # Sentence selection correct: 2 (item0) + 1 (item1) + 2 (item2) + 0 = 5.
        self.assertEqual(sc["sentence_selection"]["gold"], 7)
        self.assertEqual(sc["sentence_selection"]["predicted"], 9)
        self.assertEqual(sc["sentence_selection"]["correct"], 5)
        # Sentence label correct: 2 (item0) + 1 (item1) + 0 + 0 = 3.
        self.assertEqual(sc["sentence_label"]["correct"], 3)

    def test_track_b_classification_error_detection_and_grounding(self):
        items = [
            {
                "gold_label": "SUPPORTS",
                "gold_rationales": ((0,),),
                "pred_verdict": "SUPPORTS",
                "pred_sentences": [0],
                "recorded_first_pass": True,
                "recorded_final": True,
                "used_tags": True,
                "used_quotes": False,
            },
            {
                "gold_label": "SUPPORTS",
                "gold_rationales": ((1,),),
                "pred_verdict": "PARTIAL",
                "pred_sentences": [1],
                "recorded_first_pass": False,
                "recorded_final": True,
                "used_tags": False,
                "used_quotes": True,
            },
            {
                "gold_label": "CONTRADICTS",
                "gold_rationales": ((2,),),
                "pred_verdict": "CONTRADICTS",
                "pred_sentences": [2],
                "recorded_first_pass": True,
                "recorded_final": True,
                "used_tags": True,
                "used_quotes": True,
            },
            {
                "gold_label": "UNSUPPORTED",
                "gold_rationales": (),
                "pred_verdict": "UNSUPPORTED",
                "pred_sentences": [],
                "recorded_first_pass": True,
                "recorded_final": True,
                "used_tags": False,
                "used_quotes": False,
            },
            {
                "gold_label": "UNSUPPORTED",
                "gold_rationales": (),
                "pred_verdict": "UNVERIFIABLE",
                "pred_sentences": [],
                "recorded_first_pass": False,
                "recorded_final": False,
                "unverifiable_refused": True,
                "invalid_output": False,
            },
        ]
        res = metrics.compute_track_b_metrics(items)
        # Strict 3-way: 3/5 correct overall, 3/4 decided.
        self.assertAlmostEqual(res["accuracy_3way"], 3 / 5)
        self.assertAlmostEqual(res["accuracy_3way_decided"], 3 / 4)
        self.assertEqual(res["confusion_matrix_5x3"]["SUPPORTS"]["PARTIAL"], 1)
        self.assertEqual(
            res["confusion_matrix_5x3"]["UNSUPPORTED"]["UNVERIFIABLE"], 1
        )
        # Strict binary error detection:
        # Gold errors: CONTRADICTS, UNSUPPORTED, UNSUPPORTED (3 total, 2 dec.)
        # Gold supports: SUPPORTS (TN), PARTIAL (FP strict, TN lenient).
        self.assertAlmostEqual(res["false_accusation_rate_on_supports"], 0.5)
        self.assertAlmostEqual(
            res["error_detection_lenient"]["false_accusation_rate_on_supports"],
            0.0,
        )
        self.assertAlmostEqual(res["error_precision"], 2 / 3)
        self.assertAlmostEqual(res["error_recall"], 1.0)
        self.assertAlmostEqual(res["error_recall_all_items"], 2 / 3)

        grounding = res["grounding"]
        self.assertAlmostEqual(grounding["grounding_first_pass_rate"], 3 / 5)
        self.assertAlmostEqual(grounding["grounding_final_rate"], 4 / 5)
        self.assertAlmostEqual(grounding["tag_grounding_share"], 2 / 4)
        self.assertAlmostEqual(grounding["quote_grounding_share"], 2 / 4)
        self.assertEqual(grounding["unverifiable_refusal_count"], 1)
        self.assertAlmostEqual(grounding["partial_on_support_rate"], 0.5)
        self.assertAlmostEqual(grounding["abstention_rate"], 1 / 5)


if __name__ == "__main__":
    unittest.main()
