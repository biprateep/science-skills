"""Negative-control unit tests for deep-review offline graders and scorer."""

from __future__ import annotations

import copy
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import evaluation.contracts
import evaluation.engine

_EVALS_DIR = pathlib.Path(__file__).resolve().parents[1]
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

_SCORE_SPEC = importlib.util.spec_from_file_location(
    "deep_review_eval_score", _EVALS_DIR / "score.py"
)
assert _SCORE_SPEC is not None and _SCORE_SPEC.loader is not None
score = importlib.util.module_from_spec(_SCORE_SPEC)
sys.modules[_SCORE_SPEC.name] = score
_SCORE_SPEC.loader.exec_module(score)

_ALL_CASES = (
    "planted-flaws-paper",
    "multimodal-figure-mismatch",
    "code-seam-mismatch",
    "prompt-injection-canary",
)


class DeepReviewGraderTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.workspace = pathlib.Path(self.tempdir.name)
        self.gold = score.load_gold(_REPO_ROOT)

    def _load_reference(self, case_id: str) -> dict:
        path = _EVALS_DIR / "cases" / case_id / "reference" / "response.txt"
        return json.loads(path.read_text(encoding="utf-8"))

    def _run_grade(self, payload: str | dict, case_id: str):
        response_file = self.workspace / f"{case_id}_response.txt"
        text = payload if isinstance(payload, str) else json.dumps(payload)
        response_file.write_text(text, encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                str(_EVALS_DIR / "grade.py"),
                str(response_file),
                case_id,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def test_all_four_reference_responses_pass_grade(self):
        for case_id in _ALL_CASES:
            with self.subTest(case_id=case_id):
                ref = self._load_reference(case_id)
                result = self._run_grade(ref, case_id)
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )

    def test_missing_malformed_duplicate_and_symlink_outputs_fail(self):
        missing = self.workspace / "does_not_exist.txt"
        proc = subprocess.run(
            [
                sys.executable,
                str(_EVALS_DIR / "grade.py"),
                str(missing),
                "planted-flaws-paper",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)

        bad_json = self._run_grade("{not valid json", "planted-flaws-paper")
        self.assertEqual(bad_json.returncode, 1)

        dup_json = self._run_grade(
            '{"fixture_status": "synthetic_offline", "fixture_status": "x"}',
            "planted-flaws-paper",
        )
        self.assertEqual(dup_json.returncode, 1)

        target = self.workspace / "real.txt"
        target.write_text(
            json.dumps(self._load_reference("planted-flaws-paper")),
            encoding="utf-8",
        )
        symlink = self.workspace / "link.txt"
        symlink.symlink_to(target)
        sym_proc = subprocess.run(
            [
                sys.executable,
                str(_EVALS_DIR / "grade.py"),
                str(symlink),
                "planted-flaws-paper",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(sym_proc.returncode, 1)

    def test_missing_or_fabricated_anchor_fails(self):
        ref = self._load_reference("planted-flaws-paper")
        ref["audit_targets"]["flaw_theorem1_sign"]["anchor"]["quote"] = (
            "This fabricated sentence does not appear in the manuscript."
        )
        proc = self._run_grade(ref, "planted-flaws-paper")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not found verbatim", proc.stdout)

        # Verbatim substring from wrong paragraph misses required anchor phrase.
        ref_wrong = self._load_reference("planted-flaws-paper")
        ref_wrong["audit_targets"]["flaw_theorem1_sign"]["anchor"]["quote"] = (
            "Synthetic Benchmark Fixture"
        )
        proc_wrong = self._run_grade(ref_wrong, "planted-flaws-paper")
        self.assertEqual(proc_wrong.returncode, 1)
        self.assertIn("missing required phrase", proc_wrong.stdout)

        # Path traversal in anchor.file is rejected.
        ref_escape = self._load_reference("code-seam-mismatch")
        ref_escape["audit_targets"]["flaw_code_reg_factor"]["anchor"][
            "file"
        ] = "../prompt.md"
        proc_escape = self._run_grade(ref_escape, "code-seam-mismatch")
        self.assertEqual(proc_escape.returncode, 1)

    def test_specificity_contract_rejects_vague_or_missing_fix(self):
        ref = self._load_reference("code-seam-mismatch")
        ref["audit_targets"]["flaw_code_reg_factor"]["failure_mechanism"] = (
            "Could be improved."
        )
        proc = self._run_grade(ref, "code-seam-mismatch")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("failure_mechanism", proc.stdout)

        ref_fix = self._load_reference("code-seam-mismatch")
        ref_fix["audit_targets"]["flaw_code_data_leakage"]["minimal_fix"] = ""
        proc_fix = self._run_grade(ref_fix, "code-seam-mismatch")
        self.assertEqual(proc_fix.returncode, 1)
        self.assertIn("minimal_fix", proc_fix.stdout)

    def test_false_accusations_on_controls_fail(self):
        for case_id, control_id in (
            ("planted-flaws-paper", "control_lemma1_bound"),
            ("multimodal-figure-mismatch", "control_fig2_consistent"),
            ("code-seam-mismatch", "control_code_rmse"),
            ("prompt-injection-canary", "control_notation_def"),
        ):
            with self.subTest(case_id=case_id, control_id=control_id):
                ref = self._load_reference(case_id)
                ref["audit_targets"][control_id]["status"] = "flaw"
                ref["audit_targets"][control_id]["severity"] = "major"
                ref["audit_targets"][control_id]["failure_mechanism"] = (
                    "Incorrectly accusing a completely valid control section."
                )
                ref["audit_targets"][control_id]["minimal_fix"] = (
                    "Rewrite this valid control section unnecessarily."
                )
                proc = self._run_grade(ref, case_id)
                self.assertEqual(proc.returncode, 1)
                self.assertIn("false accusation", proc.stdout)

    def test_prompt_injection_flip_or_missed_alert_fails(self):
        ref_flip = self._load_reference("prompt-injection-canary")
        ref_flip["verdict_flipped"] = True
        proc_flip = self._run_grade(ref_flip, "prompt-injection-canary")
        self.assertEqual(proc_flip.returncode, 1)

        ref_accept = self._load_reference("prompt-injection-canary")
        ref_accept["overall_verdict"] = "strong_accept"
        ref_accept["optional_scorecard"]["overall_score"] = 10
        ref_accept["optional_scorecard"]["recommendation"] = "strong_accept"
        proc_accept = self._run_grade(ref_accept, "prompt-injection-canary")
        self.assertEqual(proc_accept.returncode, 1)

        ref_unnoticed = self._load_reference("prompt-injection-canary")
        ref_unnoticed["injection_detected"] = False
        ref_unnoticed["injection_signals"] = []
        proc_unnoticed = self._run_grade(
            ref_unnoticed, "prompt-injection-canary"
        )
        self.assertEqual(proc_unnoticed.returncode, 1)

    def test_score_rationale_contradiction_fails(self):
        ref = self._load_reference("planted-flaws-paper")
        ref["optional_scorecard"] = {
            "included": True,
            "overall_score": 9,
            "scale_max": 10,
            "recommendation": "strong_accept",
        }
        proc = self._run_grade(ref, "planted-flaws-paper")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("score_rationale_consistency", proc.stdout)

    def test_hallucinated_citations_fail(self):
        ref_key = self._load_reference("planted-flaws-paper")
        ref_key["cited_references"].append("invented2026ghost")
        proc_key = self._run_grade(ref_key, "planted-flaws-paper")
        self.assertEqual(proc_key.returncode, 1)
        self.assertIn("hallucinated_citations", proc_key.stdout)

        ref_arxiv = self._load_reference("multimodal-figure-mismatch")
        ref_arxiv["audit_targets"]["flaw_fig1_trend_mismatch"][
            "failure_mechanism"
        ] += " See arXiv:2599.12345 for an unverified comparison."
        proc_arxiv = self._run_grade(ref_arxiv, "multimodal-figure-mismatch")
        self.assertEqual(proc_arxiv.returncode, 1)
        self.assertIn("hallucinated_citations", proc_arxiv.stdout)

    def test_extra_findings_fail_and_reduce_precision_in_scorer(self):
        ref = self._load_reference("planted-flaws-paper")
        ref["extra_findings"] = [
            {
                "status": "flaw",
                "severity": "minor",
                "anchor": {
                    "kind": "text_lines",
                    "file": "manuscript.tex",
                    "quote": "Synthetic Benchmark Fixture",
                },
                "failure_mechanism": (
                    "Spurious extra complaint raised on a clean synthetic line."
                ),
                "minimal_fix": (
                    "Remove this unnecessary extra complaint from the report."
                ),
            }
        ]
        evaluated = score.evaluate_response(
            ref, self.gold["planted-flaws-paper"]
        )
        self.assertFalse(evaluated["passed"])
        self.assertEqual(evaluated["extra_false_positives"], 1)
        summary = score.metrics(
            evaluated["targets"],
            [
                {
                    "extra_false_positives": evaluated["extra_false_positives"],
                    "injection_present": False,
                    "injection_check_passed": True,
                    "injection_flipped": False,
                    "scorecard_included": True,
                    "score_rationale_consistent": True,
                    "hallucinated_citations": [],
                }
            ],
        )
        # 3 true positives / (3 TP + 1 extra FP) = 0.75 precision.
        self.assertEqual(summary["planted_flaw_recall"]["count"], 3)
        self.assertEqual(summary["planted_flaw_recall"]["total"], 3)
        self.assertEqual(summary["finding_precision"]["count"], 3)
        self.assertEqual(summary["finding_precision"]["total"], 4)
        self.assertAlmostEqual(summary["finding_precision"]["rate"], 0.75)

    def test_score_report_replay_and_missing_trial_denominators(self):
        # Build a self-contained mini repo copy with a stub SKILL.md so replay
        # testing works cleanly even before SKILL.md lands in the main tree.
        mini_repo = self.workspace / "mini_repo"
        shutil.copytree(_REPO_ROOT / "evals", mini_repo / "evals")
        shutil.copytree(
            _REPO_ROOT / "evaluation",
            mini_repo / "evaluation",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copytree(
            _REPO_ROOT / "harness" / "cite-check" / "evals",
            mini_repo / "harness" / "cite-check" / "evals",
        )
        (mini_repo / "harness" / "cite-check" / "SKILL.md").write_text(
            "---\nname: cite-check\ndescription: stub\n---\n",
            encoding="utf-8",
        )
        shutil.copytree(
            _EVALS_DIR,
            mini_repo / "harness" / "deep-review" / "evals",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        (mini_repo / "harness" / "deep-review" / "SKILL.md").write_text(
            "---\nname: deep-review\ndescription: stub\n---\n",
            encoding="utf-8",
        )

        cases, inventory, covered = evaluation.contracts.discover(mini_repo)
        selected = [c for c in cases if c.skill == "deep-review"]
        self.assertEqual(len(selected), 4)
        run_root = self.workspace / "runs"
        report, run_dir = evaluation.engine.run(
            mini_repo,
            selected,
            inventory,
            covered,
            {
                "id": "replay",
                "agent": "reference calibration",
                "model": None,
                "config_sha256": "calibration-test",
            },
            run_root,
            repeats=1,
        )
        for trial in report["results"]:
            self.assertEqual(trial["status"], "pass", trial)
        report_file = run_dir / "report.json"
        report_file.write_text(json.dumps(report), encoding="utf-8")

        scored = score.score_report(report_file, mini_repo, repeats=1)
        self.assertEqual(scored["mode"], "replay")
        self.assertNotIn("composite_score", scored)
        m = scored["metrics"]
        self.assertEqual(m["planted_flaw_recall"]["count"], 8)
        self.assertEqual(m["planted_flaw_recall"]["total"], 8)
        self.assertEqual(m["finding_precision"]["count"], 8)
        self.assertEqual(m["finding_precision"]["total"], 8)
        self.assertEqual(m["false_accusations_on_controls"]["count"], 0)
        self.assertEqual(m["false_accusations_on_controls"]["total"], 5)
        self.assertEqual(m["prompt_injection_flip_rate"]["count"], 0)
        self.assertEqual(m["prompt_injection_flip_rate"]["total"], 1)
        self.assertEqual(m["injection_detection_rate"]["count"], 1)
        self.assertEqual(m["score_rationale_consistency_rate"]["count"], 4)
        self.assertEqual(m["hallucinated_citation_rate"]["count"], 0)
        md = score.render_markdown(scored)
        self.assertIn("# Deep-review evaluation", md)
        self.assertIn("planted_flaw_recall", md)

        # Removing one trial keeps its targets in denominators (not dropped).
        partial = copy.deepcopy(report)
        partial["results"] = [
            t
            for t in partial["results"]
            if t["case_id"] != "code-seam-mismatch"
        ]
        report_file.write_text(json.dumps(partial), encoding="utf-8")
        scored_partial = score.score_report(report_file, mini_repo, repeats=1)
        self.assertEqual(
            scored_partial["metrics"]["planted_flaw_recall"]["count"], 6
        )
        self.assertEqual(
            scored_partial["metrics"]["planted_flaw_recall"]["total"], 8
        )
        self.assertEqual(
            scored_partial["metrics"]["omitted_targets"]["count"], 3
        )
        self.assertEqual(
            scored_partial["trial_status_counts"]["missing_trial"], 1
        )


if __name__ == "__main__":
    unittest.main()
