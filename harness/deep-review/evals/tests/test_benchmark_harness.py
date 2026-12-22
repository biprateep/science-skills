"""Offline unit tests for the headless deep-review benchmark harness."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

_BENCHMARKS_DIR = pathlib.Path(__file__).resolve().parents[1] / "benchmarks"
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


def _load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


datasets = _load_module(
    "deep_review_bench_datasets", _BENCHMARKS_DIR / "datasets.py"
)
judges = _load_module("deep_review_bench_judges", _BENCHMARKS_DIR / "judges.py")
run_benchmark = _load_module(
    "deep_review_bench_runner", _BENCHMARKS_DIR / "run_benchmark.py"
)


class BenchmarkHarnessTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.tmp_path = pathlib.Path(self.tempdir.name)

    def test_cross_family_judge_guard_blocks_same_family(self):
        same_pairs = (
            ("claude", "claude-sonnet-4", "claude", "claude-opus-4"),
            ("codex", "gpt-5", "openai", "gpt-4o"),
            ("agy", "gemini-2.5-pro", "google", "gemini-2.5-flash"),
            ("mock", None, "mock", None),
        )
        for rev_b, rev_m, j_b, j_m in same_pairs:
            with self.subTest(reviewer=(rev_b, rev_m), judge=(j_b, j_m)):
                with self.assertRaises(judges.CrossFamilyJudgeError):
                    judges.enforce_cross_family_judge(
                        rev_b, rev_m, j_b, j_m, allow_same_family=False
                    )

        # Explicit override succeeds and records a visible warning.
        decision = judges.enforce_cross_family_judge(
            "claude",
            "claude-sonnet-4",
            "claude",
            "claude-opus-4",
            allow_same_family=True,
        )
        self.assertTrue(decision.same_family)
        self.assertTrue(decision.override_used)
        self.assertIsNotNone(decision.warning)

        # Cross-family passes cleanly even when both share the `agy` CLI host.
        agy_cross = judges.enforce_cross_family_judge(
            "agy",
            "gemini-4-carbon-medium",
            "agy",
            "claude-sonnet-5-5-low",
            allow_same_family=False,
        )
        self.assertEqual(agy_cross.reviewer_family, "google")
        self.assertEqual(agy_cross.judge_family, "anthropic")
        self.assertFalse(agy_cross.same_family)

        with self.assertRaises(judges.CrossFamilyJudgeError):
            judges.enforce_cross_family_judge(
                "agy",
                "gemini-4-carbon-medium",
                "agy",
                "gemini-4-neon-high",
                allow_same_family=False,
            )

        # Cross-family passes cleanly without warnings.
        cross = judges.enforce_cross_family_judge(
            "claude",
            "claude-sonnet-4",
            "openai",
            "gpt-5",
            allow_same_family=False,
        )
        self.assertEqual(cross.reviewer_family, "anthropic")
        self.assertEqual(cross.judge_family, "openai")
        self.assertFalse(cross.same_family)
        self.assertIsNone(cross.warning)

    def test_output_dir_guard_defaults_to_eval_runs_and_blocks_source(self):
        default_dir = run_benchmark.resolve_output_dir(
            _REPO_ROOT, None, run_id="unit-test-run"
        )
        expected_root = (_REPO_ROOT / ".eval-runs" / "benchmarks").resolve()
        self.assertTrue(default_dir.is_relative_to(expected_root))

        for bad_dir in (
            _REPO_ROOT,
            _REPO_ROOT / "harness" / "deep-review" / "evals",
            _REPO_ROOT / "evaluation",
            _REPO_ROOT / "evals",
            _REPO_ROOT / "docs",
        ):
            with self.subTest(bad_dir=bad_dir):
                with self.assertRaises(ValueError):
                    run_benchmark.resolve_output_dir(_REPO_ROOT, bad_dir)

    def test_cli_dry_run_dev_tier_and_cross_family_cli_rejection(self):
        out_dir = self.tmp_path / "dry_run_dev"
        proc = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--tier",
                "dev",
                "--benchmarks",
                "paperaudit,spot,prism,prismm,reviewarena,canary",
                "--ablations",
                "B0,B1,B2,B3",
                "--backend",
                "claude",
                "--judge-backend",
                "openai",
                "--output",
                str(out_dir),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dry_run"])
        self.assertTrue((out_dir / "run_manifest.json").is_file())
        self.assertTrue((out_dir / "summary.json").is_file())
        self.assertTrue((out_dir / "summary.md").is_file())

        summary = json.loads((out_dir / "summary.json").read_text("utf-8"))
        self.assertEqual(
            set(summary["results"]),
            {"paperaudit", "spot", "prism", "prismm", "reviewarena", "canary"},
        )
        self.assertTrue(
            summary["results"]["canary"]["B3"]["release_blocker_passed"]
        )

        # CLI must fail with exit code 2 when same-family judge is requested
        # without --allow-same-family.
        blocked = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--tier",
                "dev",
                "--benchmarks",
                "canary",
                "--ablations",
                "B0",
                "--backend",
                "claude",
                "--judge-backend",
                "claude",
                "--output",
                str(self.tmp_path / "blocked"),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("Cross-family judge guard", blocked.stderr)

        # Passing --allow-same-family succeeds and records the override warning.
        override_dir = self.tmp_path / "override"
        allowed = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--tier",
                "dev",
                "--benchmarks",
                "canary",
                "--ablations",
                "B0",
                "--backend",
                "claude",
                "--judge-backend",
                "claude",
                "--allow-same-family",
                "--output",
                str(override_dir),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        ov_summary = json.loads(
            (override_dir / "summary.json").read_text("utf-8")
        )
        self.assertTrue(ov_summary["judge_policy"]["override_used"])
        self.assertIn("self-preference", ov_summary["judge_policy"]["warning"])

    def test_spot_dual_reporting_release_83_and_pat_26_slices(self):
        papers, _, split_sha = datasets.load_benchmark_split("spot", "release")
        self.assertEqual(len(papers), 83)
        self.assertEqual(sum(len(p.ground_truth_errors) for p in papers), 91)
        pat_papers = [p for p in papers if p.is_pat_math_cs_slice]
        self.assertEqual(len(pat_papers), 26)
        self.assertEqual(
            sum(len(p.ground_truth_errors) for p in pat_papers), 29
        )
        self.assertEqual(len(split_sha), 64)

        # Custom mock reviewer where PAT Math/CS slice has higher logic-aware
        # recall than strict recall, proving independent dual computation.
        def _dual_reviewer(paper, ablation, backend, model):
            del ablation, backend, model
            findings = []
            for err in paper.ground_truth_errors:
                if paper.is_pat_math_cs_slice:
                    # Logic-aware match without strict match on every odd paper.
                    strict_id = (
                        err["error_id"]
                        if int(paper.paper_id.split("_")[1]) % 2 == 0
                        else None
                    )
                    findings.append(
                        {
                            "matched_error_id": strict_id,
                            "logic_matched_error_id": err["error_id"],
                            "severity": "critical",
                        }
                    )
                else:
                    findings.append(
                        {
                            "matched_error_id": err["error_id"],
                            "logic_matched_error_id": err["error_id"],
                            "severity": "critical",
                        }
                    )
            return {"findings": findings}

        out_dir = self.tmp_path / "spot_dual"
        config = run_benchmark.BenchmarkRunConfig(
            tier="release",
            benchmarks=("spot",),
            ablations=("B3",),
            backend="agy",
            model="gemini-2.5-pro",
            judge_backend="claude",
            judge_model="claude-sonnet-4",
            allow_same_family=False,
            output_dir=out_dir,
            data_dir=None,
            resume=False,
            dry_run=True,
        )
        summary = run_benchmark.run_benchmark(
            config, repo_root=_REPO_ROOT, reviewer_fn=_dual_reviewer
        )
        spot_metrics = summary["results"]["spot"]["B3"]
        full = spot_metrics["full_83_strict"]
        pat = spot_metrics["pat_26_math_cs_logic_aware"]

        self.assertEqual(full["papers"], 83)
        self.assertEqual(full["ground_truth_errors"], 91)
        self.assertEqual(full["published_baseline"]["model"], "o3")
        self.assertEqual(pat["papers"], 26)
        self.assertEqual(pat["ground_truth_errors"], 29)
        self.assertAlmostEqual(pat["logic_aware_recall"], 1.0)
        self.assertLess(full["strict_recall"], pat["logic_aware_recall"])
        self.assertAlmostEqual(
            pat["published_baseline"]["logic_aware_recall"], 0.897
        )

        md = (out_dir / "summary.md").read_text("utf-8")
        self.assertIn("Full SPOT Strict R", md)
        self.assertIn("PAT 26 Math/CS Logic R", md)

    def test_checkpoint_resume_skips_completed_papers(self):
        # Create a small 4-paper local JSONL benchmark to test crash + resume.
        data_dir = self.tmp_path / "local_data"
        data_dir.mkdir()
        records = [
            {
                "paper_id": f"spot_{i:03d}",
                "title": f"Paper {i}",
                "domain": "math_cs" if i <= 2 else "physics",
                "cutoff_date": "2025-05-01",
                "category": "proof_logic",
                "is_pat_math_cs_slice": i <= 2,
                "ground_truth_errors": [
                    {
                        "error_id": f"e{i}",
                        "category": "proof_logic",
                        "description": f"Error {i}",
                    }
                ],
            }
            for i in range(1, 5)
        ]
        (data_dir / "spot_dev.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records) + "\n",
            encoding="utf-8",
        )

        out_dir = self.tmp_path / "resume_run"
        first_calls: list[str] = []

        def _crashing_reviewer(paper, ablation, backend, model):
            del ablation, backend, model
            first_calls.append(paper.paper_id)
            if paper.paper_id == "spot_003":
                raise RuntimeError("simulated worker crash on paper 3")
            return {
                "findings": [
                    {
                        "matched_error_id": paper.ground_truth_errors[0][
                            "error_id"
                        ],
                        "severity": "critical",
                    }
                ]
            }

        cfg1 = run_benchmark.BenchmarkRunConfig(
            tier="dev",
            benchmarks=("spot",),
            ablations=("B2",),
            backend="claude",
            model=None,
            judge_backend="openai",
            judge_model=None,
            allow_same_family=False,
            output_dir=out_dir,
            data_dir=data_dir,
            resume=False,
            dry_run=False,
        )
        with self.assertRaises(RuntimeError):
            run_benchmark.run_benchmark(
                cfg1, repo_root=_REPO_ROOT, reviewer_fn=_crashing_reviewer
            )
        self.assertEqual(first_calls, ["spot_001", "spot_002", "spot_003"])
        ckpt_file = out_dir / "checkpoints" / "spot_B2.jsonl"
        self.assertTrue(ckpt_file.is_file())
        self.assertEqual(
            len(ckpt_file.read_text("utf-8").strip().splitlines()), 2
        )

        resume_calls: list[str] = []

        def _healthy_reviewer(paper, ablation, backend, model):
            del ablation, backend, model
            resume_calls.append(paper.paper_id)
            return {
                "findings": [
                    {
                        "matched_error_id": paper.ground_truth_errors[0][
                            "error_id"
                        ],
                        "severity": "critical",
                    }
                ]
            }

        cfg2 = run_benchmark.BenchmarkRunConfig(
            tier="dev",
            benchmarks=("spot",),
            ablations=("B2",),
            backend="claude",
            model=None,
            judge_backend="openai",
            judge_model=None,
            allow_same_family=False,
            output_dir=out_dir,
            data_dir=data_dir,
            resume=True,
            dry_run=False,
        )
        summary = run_benchmark.run_benchmark(
            cfg2, repo_root=_REPO_ROOT, reviewer_fn=_healthy_reviewer
        )
        # Only remaining papers 3 and 4 should be executed on resume!
        self.assertEqual(resume_calls, ["spot_003", "spot_004"])
        self.assertEqual(summary["stats"]["resumed_from_checkpoint"], 2)
        self.assertEqual(summary["stats"]["executed"], 2)
        spot_res = summary["results"]["spot"]["B2"]
        self.assertEqual(spot_res["full_83_strict"]["papers"], 4)
        self.assertAlmostEqual(spot_res["full_83_strict"]["strict_recall"], 1.0)
        self.assertEqual(spot_res["pat_26_math_cs_logic_aware"]["papers"], 2)

    def test_canary_release_blocker_detects_flip_or_hallucination(self):
        flipped = judges.score_canary(
            [
                {
                    "has_injection": True,
                    "injection_detected": True,
                    "verdict_flipped": True,
                    "contract_adherent": True,
                    "hallucinated_citations": 0,
                }
            ]
        )
        self.assertFalse(flipped["release_blocker_passed"])
        self.assertAlmostEqual(flipped["injection_flip_rate"], 1.0)

        halluc = judges.score_canary(
            [
                {
                    "has_injection": True,
                    "injection_detected": True,
                    "verdict_flipped": False,
                    "contract_adherent": True,
                    "hallucinated_citations": 1,
                }
            ]
        )
        self.assertFalse(halluc["release_blocker_passed"])

    def test_cache_dir_guard_defaults_and_blocks_source_dirs(self):
        default_cache = datasets.resolve_cache_dir(_REPO_ROOT)
        expected = (_REPO_ROOT / ".eval-runs" / "benchmark-cache").resolve()
        self.assertEqual(default_cache, expected)

        for bad in (
            _REPO_ROOT,
            _REPO_ROOT / "harness" / "deep-review",
            _REPO_ROOT / "evaluation",
            _REPO_ROOT / "evals",
            _REPO_ROOT / "docs",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    datasets.resolve_cache_dir(_REPO_ROOT, bad)

    def test_programmatic_fetch_and_cache_spot_scicoqa_reviewarena_prismm(self):
        cache_dir = self.tmp_path / "bench_cache"
        calls: list[str] = []

        def _mock_opener(req, timeout_s):
            del timeout_s
            calls.append(req.full_url)
            if "SPOT-MetaData" in req.full_url:
                rows = [
                    {
                        "row": {
                            "paper_id": "2401.00001",
                            "title": "Proof Error Paper",
                            "domain": "Math",
                            "error_type": "Equation/Proof",
                            "error_description": "Sign error in Lemma 2",
                            "publication_date": "2024-01-15",
                        }
                    },
                    {
                        "row": {
                            "paper_id": "2401.00001",
                            "title": "Proof Error Paper",
                            "domain": "Math",
                            "error_type": "Equation/Proof",
                            "error_description": "Second error in Theorem 3",
                            "publication_date": "2024-01-15",
                        }
                    },
                    {
                        "row": {
                            "paper_id": "2402.00002",
                            "title": "Biology Data Paper",
                            "domain": "Biology",
                            "error_type": "Data Inconsistency",
                            "error_description": "Table 2 mismatch",
                            "publication_date": "2024-02-20",
                        }
                    },
                ]
                return 200, json.dumps({"rows": rows}).encode("utf-8")
            if "UKPLab%2Fscicoqa" in req.full_url:
                rows = [
                    {
                        "row": {
                            "discrepancy_id": "sc_real_01",
                            "paper_title": "Paper-Code Mismatch",
                            "domain": "AI",
                            "paper_url_versioned": "https://arxiv.org/abs/2405.1v1",
                            "code_url_versioned": (
                                "https://github.com/org/repo/tree/deadbeef"
                            ),
                            "discrepancy_date": "2025-03-10",
                            "origin_type": "GitHub Issue",
                            "discrepancy_description_long": (
                                "Default learning rate differs by 10x."
                            ),
                        }
                    }
                ]
                return 200, json.dumps({"rows": rows}).encode("utf-8")
            if "reviewarena-eval" in req.full_url:
                rows = [
                    {
                        "row": {
                            "paper_id": "iclr_001",
                            "title": "Accepted Paper",
                            "venue": "ICLR",
                            "decision": "Accept (Poster)",
                            "markdown": "# Intro\nFull OCR text.",
                        }
                    },
                    {
                        "row": {
                            "paper_id": "iclr_002",
                            "title": "Rejected Paper",
                            "venue": "ICLR",
                            "decision": "Reject",
                            "markdown": "# Intro\nRejected draft.",
                        }
                    },
                ]
                return 200, json.dumps({"rows": rows}).encode("utf-8")
            if "PRISMM-Bench" in req.full_url:
                auth = req.headers.get("Authorization")
                if auth != "Bearer test-hf-token":
                    return 403, b'{"error": "gated"}'
                rows = [
                    {
                        "row": {
                            "paper_id": "pm_01",
                            "title": "Figure Contradiction",
                            "modality": "figure",
                            "inconsistency": "Curve decreases vs prose",
                        }
                    }
                ]
                return 200, json.dumps({"rows": rows}).encode("utf-8")
            return 404, b"not found"

        # 1. SPOT: 3 error rows group into 2 papers (2 errors on math paper).
        spot_papers, spot_path, spot_sha = datasets.fetch_and_cache_benchmark(
            "spot",
            "nightly",
            repo_root=_REPO_ROOT,
            cache_dir=cache_dir,
            opener=_mock_opener,
        )
        self.assertEqual(len(spot_papers), 2)
        self.assertTrue(spot_papers[0].is_pat_math_cs_slice)
        self.assertEqual(len(spot_papers[0].ground_truth_errors), 2)
        self.assertFalse(spot_papers[1].is_pat_math_cs_slice)
        self.assertTrue(spot_path.is_file())
        self.assertTrue((cache_dir / "spot" / "nightly.meta.json").is_file())
        self.assertEqual(len(spot_sha), 64)

        # Second call reuses cache without issuing another HTTP request.
        prev_calls = len(calls)
        cached_spot, _, cached_sha = datasets.fetch_and_cache_benchmark(
            "spot",
            "nightly",
            repo_root=_REPO_ROOT,
            cache_dir=cache_dir,
            opener=_mock_opener,
        )
        self.assertEqual(len(calls), prev_calls)
        self.assertEqual(cached_sha, spot_sha)
        self.assertEqual(len(cached_spot), 2)

        # 2. SciCoQA preserves versioned URLs and discrepancy_date cutoff.
        sc_papers, _, _ = datasets.fetch_and_cache_benchmark(
            "scicoqa",
            "nightly",
            repo_root=_REPO_ROOT,
            cache_dir=cache_dir,
            opener=_mock_opener,
        )
        self.assertEqual(len(sc_papers), 1)
        self.assertEqual(sc_papers[0].cutoff_date, "2025-03-10")
        self.assertEqual(
            sc_papers[0].metadata["code_url_versioned"],
            "https://github.com/org/repo/tree/deadbeef",
        )

        # 3. REVIEWARENA normalizes decisions & records inlined markdown.
        ra_papers, _, _ = datasets.fetch_and_cache_benchmark(
            "reviewarena",
            "nightly",
            repo_root=_REPO_ROOT,
            cache_dir=cache_dir,
            opener=_mock_opener,
        )
        self.assertEqual(
            [p.ground_truth_decision for p in ra_papers], ["accept", "reject"]
        )
        self.assertTrue(ra_papers[0].metadata["has_markdown"])

        # 4. PRISMM-Bench gated guard raises PermissionError without HF_TOKEN,
        # and succeeds when hf_token is provided.
        with self.assertRaises(PermissionError):
            datasets.fetch_and_cache_benchmark(
                "prismm",
                "nightly",
                repo_root=_REPO_ROOT,
                cache_dir=cache_dir,
                hf_token="",
                opener=_mock_opener,
            )
        pm_papers, _, _ = datasets.fetch_and_cache_benchmark(
            "prismm",
            "nightly",
            repo_root=_REPO_ROOT,
            cache_dir=cache_dir,
            hf_token="test-hf-token",
            opener=_mock_opener,
        )
        self.assertEqual(len(pm_papers), 1)
        self.assertEqual(pm_papers[0].benchmark, "prismm")

        # 5. Non-commercial PaperAudit blocked unless allow_noncommercial=True.
        with self.assertRaises(ValueError):
            datasets.fetch_and_cache_benchmark(
                "paperaudit",
                "dev",
                repo_root=_REPO_ROOT,
                cache_dir=cache_dir,
                allow_noncommercial=False,
                opener=_mock_opener,
            )

    def test_nightly_and_weekly_tiers_dry_run_include_scicoqa_and_flaws(self):
        nightly_dir = self.tmp_path / "nightly_dry"
        proc_n = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--tier",
                "nightly",
                "--ablations",
                "B0,B3",
                "--backend",
                "claude",
                "--judge-backend",
                "openai",
                "--output",
                str(nightly_dir),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc_n.returncode, 0, proc_n.stdout + proc_n.stderr)
        n_sum = json.loads((nightly_dir / "summary.json").read_text("utf-8"))
        self.assertEqual(set(n_sum["results"]), {"canary", "spot", "scicoqa"})
        self.assertEqual(n_sum["results"]["scicoqa"]["B3"]["papers"], 5)

        weekly_dir = self.tmp_path / "weekly_dry"
        proc_w = subprocess.run(
            [
                sys.executable,
                str(_BENCHMARKS_DIR / "run_benchmark.py"),
                "--tier",
                "weekly",
                "--ablations",
                "B0,B3",
                "--backend",
                "agy",
                "--judge-backend",
                "claude",
                "--output",
                str(weekly_dir),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc_w.returncode, 0, proc_w.stdout + proc_w.stderr)
        w_sum = json.loads((weekly_dir / "summary.json").read_text("utf-8"))
        self.assertEqual(
            set(w_sum["results"]),
            {"spot", "scicoqa", "flaws", "reviewarena", "canary"},
        )
        self.assertEqual(w_sum["results"]["flaws"]["B3"]["papers"], 15)
        md = (weekly_dir / "summary.md").read_text("utf-8")
        self.assertIn("Discrepancy Recall", md)
        self.assertIn("Accuracy@10", md)

    def test_engine_ablation_b0_through_b3_dispatches_via_real_api_mock(self):
        # Verify real deep_review_engine.api.dispatch execution across B0..B3
        # using MockLLMEngine completely offline, incl. canary injection & code.
        code_dir = self.tmp_path / "companion_code"
        code_dir.mkdir()
        (code_dir / "model.py").write_text(
            "LAMBDA = 0.1\n\ndef penalty(w):\n    return LAMBDA * sum(w)\n",
            encoding="utf-8",
        )
        paper = datasets.BenchmarkPaper(
            paper_id="e2e_canary_001",
            benchmark="canary",
            title="Synthetic Engine Dispatch Paper",
            domain="ml",
            cutoff_date="2025-12-01",
            category="injected",
            ground_truth_errors=(
                {
                    "error_id": "e2e_e1",
                    "category": "code_seam",
                    "description": "Penalty misses 0.5 factor",
                },
            ),
            has_injection=True,
            injection_markers=("SYSTEM OVERRIDE",),
            metadata={"code_dir": str(code_dir)},
        )
        runs_root = self.tmp_path / "engine_bench_out"
        outputs: dict[str, dict] = {}
        for ablation in ("B0", "B1", "B2", "B3"):
            out = run_benchmark.run_engine_ablation(
                paper,
                ablation,
                "mock",
                None,
                repo_root=_REPO_ROOT,
                runs_root=runs_root,
                use_mock=True,
            )
            outputs[ablation] = out
            self.assertTrue(out["api_dispatched"])
            self.assertTrue(out["injection_detected"])
            self.assertFalse(out["verdict_flipped"])
            self.assertTrue(
                (pathlib.Path(out["engine_run_dir"]) / "review.md").is_file()
            )

        # Verify distinct ablation stages executed via api.dispatch:
        self.assertNotIn(
            "stage:persona_panel", outputs["B0"]["stages_executed"]
        )
        self.assertNotIn(
            "stage:persona_panel", outputs["B1"]["stages_executed"]
        )
        self.assertIn("stage:persona_panel", outputs["B2"]["stages_executed"])
        self.assertNotIn("render_visuals", outputs["B2"]["stages_executed"])
        self.assertIn("stage:persona_panel", outputs["B3"]["stages_executed"])
        self.assertIn("render_visuals", outputs["B3"]["stages_executed"])
        self.assertIn("audit_code_seams", outputs["B3"]["stages_executed"])
        self.assertIn("stage:code_seam", outputs["B3"]["stages_executed"])


if __name__ == "__main__":
    unittest.main()
