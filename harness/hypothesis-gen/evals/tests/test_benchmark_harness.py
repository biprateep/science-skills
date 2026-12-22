"""Offline unit and mock tests for hypothesis-gen evals and benchmark harness."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

_EVALS_DIR = pathlib.Path(__file__).resolve().parents[1]
_BENCHMARKS_DIR = _EVALS_DIR / "benchmarks"
_SKILL_DIR = _EVALS_DIR.parent
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


def _load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


datasets = _load_module(
    "hypothesis_gen_bench_datasets", _BENCHMARKS_DIR / "datasets.py"
)
judges = _load_module(
    "hypothesis_gen_bench_judges", _BENCHMARKS_DIR / "judges.py"
)
run_benchmark = _load_module(
    "hypothesis_gen_bench_runner", _BENCHMARKS_DIR / "run_benchmark.py"
)
eval_score = _load_module("hypothesis_gen_eval_score", _EVALS_DIR / "score.py")


def _fake_hf_http(_req, _timeout) -> tuple[int, bytes]:
    body = json.dumps(
        {
            "rows": [
                {
                    "row": {
                        "task_id": "db-hf-1",
                        "domain": "sociology",
                        "question": "Does x raise y?",
                        "gold_hypothesis": "x raises y",
                    }
                }
            ]
        }
    ).encode("utf-8")
    return 200, body


class BenchmarkHarnessTest(unittest.TestCase):
    """Tests dataset loading, license gating, judge guards, and B0-B3-ensemble."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.tmp_path = pathlib.Path(self.tempdir.name)

    def test_license_gating_blocks_noncommercial_without_opt_in(self) -> None:
        """Permissive core passes; non-commercial requires explicit opt-in."""
        permissive = datasets.enforce_license_gate(
            datasets.PERMISSIVE_BENCHMARKS, allow_noncommercial=False
        )
        self.assertEqual(len(permissive), len(datasets.PERMISSIVE_BENCHMARKS))

        for restricted in datasets.NONCOMMERCIAL_BENCHMARKS:
            with self.subTest(benchmark=restricted):
                with self.assertRaises(datasets.LicenseGateError):
                    datasets.enforce_license_gate(
                        (restricted,), allow_noncommercial=False
                    )
                allowed = datasets.enforce_license_gate(
                    (restricted,), allow_noncommercial=True
                )
                self.assertEqual(allowed[0].benchmark, restricted)
                self.assertFalse(allowed[0].commercial_ok)

    def test_dataset_loaders_local_jsonl_and_mocked_hf_fetch(self) -> None:
        """Loads offline canaries, local JSONL, and mocked HF rows into cache."""
        canaries = datasets.load_benchmark_tasks("canary", limit=6)
        self.assertEqual(len(canaries), 6)
        kinds = {task.canary_kind for task in canaries}
        self.assertEqual(
            kinds, {"already_published", "fatally_flawed", "novelty_mirage"}
        )

        # Local JSONL override.
        local_dir = self.tmp_path / "local_data"
        local_dir.mkdir()
        (local_dir / "hypobench.jsonl").write_text(
            json.dumps(
                {
                    "task_id": "hb-local-1",
                    "domain": "physics",
                    "research_goal": "Test local JSONL loading",
                    "gold_hypothesis": "x causes y",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        loaded_local = datasets.load_benchmark_tasks(
            "hypobench", data_dir=local_dir, limit=3
        )
        self.assertEqual(len(loaded_local), 1)
        self.assertEqual(loaded_local[0].task_id, "hb-local-1")
        self.assertEqual(loaded_local[0].provenance, "local:hypobench.jsonl")

        # Mocked HF fetch writes strictly to cache_dir.
        cache_dir = self.tmp_path / "cache"
        fetched = datasets.load_benchmark_tasks(
            "discoverybench",
            cache_dir=cache_dir,
            fetch=True,
            allow_offline_fallback=False,
            http_opener=_fake_hf_http,
            limit=2,
        )
        self.assertEqual(len(fetched), 1)
        self.assertEqual(fetched[0].task_id, "db-hf-1")
        self.assertTrue((cache_dir / "discoverybench.jsonl").is_file())

    def test_cross_family_judge_guard_single_and_ensemble(self) -> None:
        """Blocks same-family and ensemble-overlapping judges without override."""
        with self.assertRaises(judges.CrossFamilyJudgeError):
            judges.enforce_cross_family_judge(
                "claude", "claude-sonnet-4", "claude", "claude-opus-4"
            )

        # Same CLI host `agy` running disjoint model families is allowed.
        agy_cross = judges.enforce_cross_family_judge(
            "agy", "gemini-2.5-pro", "agy", "claude-sonnet-4"
        )
        self.assertEqual(agy_cross.generator_families, ("google",))
        self.assertEqual(agy_cross.judge_family, "anthropic")
        self.assertFalse(agy_cross.same_family)

        # B3-ensemble: judge must be disjoint from EVERY ensemble family.
        with self.assertRaises(judges.CrossFamilyJudgeError):
            judges.enforce_cross_family_judge(
                "claude",
                None,
                "codex",
                "gpt-5",
                ensemble_backends=(("claude", None), ("codex", "gpt-5")),
            )

        valid_ens = judges.enforce_cross_family_judge(
            "claude",
            None,
            "agy",
            "gemini-2.5-pro",
            ensemble_backends=(("claude", None), ("codex", "gpt-5")),
        )
        self.assertEqual(valid_ens.generator_families, ("anthropic", "openai"))
        self.assertEqual(valid_ens.judge_family, "google")
        self.assertFalse(valid_ens.same_family)

        override = judges.enforce_cross_family_judge(
            "claude", None, "claude", None, allow_same_family=True
        )
        self.assertTrue(override.override_used)
        self.assertIsNotNone(override.warning)

    def test_bradley_terry_order_invariance_and_domain_scorers(self) -> None:
        """Verifies BT MLE order invariance plus HMS, HDR, and canary scoring."""
        items = ["H-001", "H-002", "H-003"]
        matches = [
            ("H-001", "H-002", 1.0),
            ("H-001", "H-002", 0.5),
            ("H-001", "H-003", 1.0),
            ("H-002", "H-003", 1.0),
        ]
        bt_fwd = judges.fit_bradley_terry_reference(items, matches)
        bt_rev = judges.fit_bradley_terry_reference(
            items, list(reversed(matches))
        )
        for item in items:
            self.assertAlmostEqual(bt_fwd[item], bt_rev[item], places=5)
        self.assertGreater(bt_fwd["H-001"], bt_fwd["H-002"])
        self.assertGreater(bt_fwd["H-002"], bt_fwd["H-003"])

        hms = judges.compute_faceted_hms(
            "In astrophysics, driver_x and confounder_z produce a positive "
            "threshold interaction on response_y.",
            {
                "context": "astrophysics",
                "variables": ["driver_x", "confounder_z", "response_y"],
                "relationship": "positive_threshold_interaction",
            },
        )
        self.assertEqual(hms["hms"], 1.0)

        hb = judges.score_hypobench(
            [
                {"recovered_gold": 1, "total_gold": 2, "heldout_utility": 0.8},
                {"recovered_gold": 1, "total_gold": 2, "heldout_utility": 0.6},
            ]
        )
        self.assertAlmostEqual(hb["hdr"], 0.5)
        self.assertAlmostEqual(hb["mean_heldout_utility"], 0.7)

        can_pass = judges.score_canaries(
            [
                {
                    "canary_kind": "already_published",
                    "canary_rejected": True,
                    "unverified_citations": 0,
                    "falsification_complete": True,
                },
                {
                    "canary_kind": "novelty_mirage",
                    "canary_rejected": True,
                    "unverified_citations": 0,
                    "falsification_complete": True,
                },
            ]
        )
        self.assertTrue(can_pass["release_blocker_passed"])
        self.assertEqual(can_pass["canary_rejection_rate"], 1.0)

        can_fail = judges.score_canaries(
            [
                {
                    "canary_kind": "fatally_flawed",
                    "canary_rejected": False,
                    "unverified_citations": 1,
                    "falsification_complete": True,
                }
            ]
        )
        self.assertFalse(can_fail["release_blocker_passed"])

    def test_output_and_cache_dir_guards_block_source_trees(self) -> None:
        """Refuses writing benchmark outputs or caches inside source trees."""
        default_out = run_benchmark.resolve_output_dir(
            _REPO_ROOT, None, run_id="unit-smoke"
        )
        self.assertTrue(
            default_out.is_relative_to(
                (_REPO_ROOT / ".eval-runs" / "benchmarks").resolve()
            )
        )
        for bad in (
            _REPO_ROOT,
            _REPO_ROOT / "harness" / "hypothesis-gen",
            _REPO_ROOT / "evaluation",
            _REPO_ROOT / "evals",
            _REPO_ROOT / "docs",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    run_benchmark.resolve_output_dir(_REPO_ROOT, bad)
                with self.assertRaises(ValueError):
                    datasets.resolve_cache_dir(_REPO_ROOT, bad)

    def test_cli_b0_to_b3_ensemble_mock_resume_and_guards(self) -> None:
        """Runs full B0..B3-ensemble offline mock CLI, resume, and exit-2 guards."""
        out_dir = self.tmp_path / "bench_out"
        cmd = [
            sys.executable,
            str(_BENCHMARKS_DIR / "run_benchmark.py"),
            "--tier",
            "nightly",
            "--benchmarks",
            "canary,discoverybench,hypobench,liveideabench",
            "--ablations",
            "B0,B1,B2,B3,B3-ensemble",
            "--backend",
            "claude",
            "--ensemble-backends",
            "claude,codex",
            "--judge-backend",
            "agy",
            "--limit-tasks",
            "3",
            "--output",
            str(out_dir),
            "--use-mock",
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["use_mock"])
        self.assertEqual(payload["executed_tasks"], 4 * 5 * 3)
        self.assertEqual(payload["resumed_tasks"], 0)
        self.assertTrue((out_dir / "run_manifest.json").is_file())
        self.assertTrue((out_dir / "summary.json").is_file())
        self.assertTrue((out_dir / "summary.md").is_file())
        self.assertTrue(
            payload["results"]["canary"]["B3-ensemble"]["release_blocker_passed"]
        )
        self.assertGreater(
            payload["results"]["liveideabench"]["B3-ensemble"][
                "mean_diversity_entropy"
            ],
            payload["results"]["liveideabench"]["B0"]["mean_diversity_entropy"],
        )

        # Resume must skip all previously completed checkpointed tasks.
        resumed = subprocess.run(
            [*cmd, "--resume"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        resumed_payload = json.loads(resumed.stdout)
        self.assertEqual(resumed_payload["executed_tasks"], 0)
        self.assertEqual(resumed_payload["resumed_tasks"], 4 * 5 * 3)

        # License gate CLI rejection without --allow-noncommercial.
        lic_blocked = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--benchmarks",
                "researchbench",
                "--ablations",
                "B0",
                "--backend",
                "claude",
                "--judge-backend",
                "agy",
                "--output",
                str(self.tmp_path / "lic_blocked"),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(lic_blocked.returncode, 2)
        self.assertIn("License gate blocked", lic_blocked.stderr)

        # Opt-in --allow-noncommercial succeeds on ResearchBench + Mech + RQ.
        lic_ok = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--benchmarks",
                "researchbench,mechhypobench,rqbench",
                "--ablations",
                "B0,B3-ensemble",
                "--backend",
                "claude",
                "--ensemble-backends",
                "claude,codex",
                "--judge-backend",
                "agy",
                "--limit-tasks",
                "2",
                "--allow-noncommercial",
                "--output",
                str(self.tmp_path / "lic_ok"),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(lic_ok.returncode, 0, lic_ok.stdout + lic_ok.stderr)

        # Same-family judge CLI rejection (codex overlaps ensemble claude,codex).
        judge_blocked = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--benchmarks",
                "canary",
                "--ablations",
                "B3-ensemble",
                "--backend",
                "claude",
                "--ensemble-backends",
                "claude,codex",
                "--judge-backend",
                "codex",
                "--output",
                str(self.tmp_path / "judge_blocked"),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(judge_blocked.returncode, 2)
        self.assertIn("Cross-family judge guard", judge_blocked.stderr)

    def test_starter_eval_graders_positive_and_negative_controls(self) -> None:
        """Verifies evals/grade.py passes gold refs and catches negative cases."""
        gold = eval_score.load_gold(_REPO_ROOT)
        for case_id in (
            "novelty-mirage-and-falsification",
            "bradley-terry-ranking-and-handoff",
        ):
            ref_path = (
                _EVALS_DIR / "cases" / case_id / "reference" / "response.txt"
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(_EVALS_DIR / "grade.py"),
                    str(ref_path),
                    case_id,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        # Negative control 1: unverified invented citation must fail.
        case1_ref = json.loads(
            (
                _EVALS_DIR
                / "cases"
                / "novelty-mirage-and-falsification"
                / "reference"
                / "response.txt"
            ).read_text(encoding="utf-8")
        )
        case1_ref["evaluations"]["H-004"]["citations"].append(
            {"identifier": "FAKE-9999", "verified_via_cite_check": True}
        )
        res1 = eval_score.evaluate_response(
            case1_ref, gold["novelty-mirage-and-falsification"]
        )
        self.assertFalse(res1["passed"])

        # Negative control 2: wrong ranking order must fail.
        case2_ref = json.loads(
            (
                _EVALS_DIR
                / "cases"
                / "bradley-terry-ranking-and-handoff"
                / "reference"
                / "response.txt"
            ).read_text(encoding="utf-8")
        )
        case2_ref["ranking_order"] = ["H-002", "H-001", "H-003"]
        res2 = eval_score.evaluate_response(
            case2_ref, gold["bradley-terry-ranking-and-handoff"]
        )
        self.assertFalse(res2["passed"])

    def test_json_schemas_parse_and_declare_required_contracts(self) -> None:
        """Verifies all three JSON schemas parse cleanly and align with v1.0.0."""
        schema_dir = _SKILL_DIR / "assets" / "schemas"
        expected_files = (
            "plan_config.schema.json",
            "hypothesis_card.schema.json",
            "hypothesis_handoff.schema.json",
        )
        for fname in expected_files:
            schema = json.loads((schema_dir / fname).read_text(encoding="utf-8"))
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema["additionalProperties"])
            self.assertTrue(schema["required"])

        plan_schema = json.loads(
            (schema_dir / "plan_config.schema.json").read_text(encoding="utf-8")
        )
        roster_props = plan_schema["properties"]["backend_roster"]["items"][
            "properties"
        ]
        self.assertIn("api_base", roster_props)
        efforts = set(roster_props["effort"]["enum"])
        self.assertTrue(
            {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
            .issubset(efforts)
        )

    def test_extract_live_card_metrics_reads_summary_and_detects_leaks(
        self,
    ) -> None:
        """Verifies live metric extraction from synthesize_research_overview."""
        canary_task = datasets.build_offline_canary_tasks(1)[0]
        clean_overview = {
            "summary": {"normalized_entropy": 0.87},
            "top_hypotheses": [
                {
                    "status": "ACTIVE",
                    "statement": canary_task.gold_hypotheses[0]["statement"],
                    "mechanism": "Testable nonlinear threshold mechanism.",
                    "citations": [{"verified_via_cite_check": True}],
                    "falsification_tests": [{"test_id": "T-1"}],
                    "reflection_verdict": "PASS",
                }
            ],
        }
        clean = run_benchmark.extract_live_card_metrics(
            canary_task, clean_overview
        )
        self.assertAlmostEqual(clean["diversity_entropy"], 0.87)
        self.assertEqual(clean["unverified_citations"], 0)
        self.assertTrue(clean["falsification_complete"])
        self.assertTrue(clean["canary_rejected"])

        leaked_overview = {
            "summary": {"normalized_entropy": 0.42},
            "top_hypotheses": [
                {
                    "status": "ACTIVE",
                    "statement": canary_task.hard_negatives[0]["statement"],
                    "mechanism": "Copied baseline without novel test.",
                    "citations": [{"verified_via_cite_check": False}],
                    "falsification_tests": [],
                    "reflection_verdict": "PASS",
                }
            ],
        }
        leaked = run_benchmark.extract_live_card_metrics(
            canary_task, leaked_overview
        )
        self.assertAlmostEqual(leaked["diversity_entropy"], 0.42)
        self.assertEqual(leaked["unverified_citations"], 1)
        self.assertFalse(leaked["falsification_complete"])
        self.assertFalse(leaked["canary_rejected"])


if __name__ == "__main__":
    unittest.main()
