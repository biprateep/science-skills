# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.16.0
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Offline Unit Tests for `report.py` and `compare.py`
#
# Verifies provenance collection (including secret redaction and non-git
# fallback), schema-version-1 JSON/Markdown report generation and loading,
# compatibility guards, signed metric/telemetry/category deltas, item-level
# flip tables, and regression gate exit codes with zero network calls.

# %% Imports
import datetime as dt
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

# %% Load sibling modules without sys.path mutations
_BENCHMARKS_DIR = pathlib.Path(__file__).resolve().parents[1]


def _load_module(name: str, filename: str) -> types.ModuleType:
    """Loads a benchmark module directly from disk via importlib."""
    path = _BENCHMARKS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


report = _load_module("cite_check_bench_report", "report.py")
compare = _load_module("cite_check_bench_compare", "compare.py")


# %% [markdown]
# ## Synthetic Fixture Factories
#
# Builds realistic Track A (dual operating points + tiers + subtests) and
# Track B (Stage B1 retrieval + Stage B2 entailment/SciFact/grounding) reports.


# %% Fixture builders
def _make_track_a_report(
    *,
    run_id: str = "20261210T034500Z-track_a-hallmark_v1.2-dev",
    slice_sha256: str = "a" * 64,
    dataset: str = "hallmark_v1.2",
    split: str = "dev_public",
    strict_f1: float = 0.88,
    strict_precision: float = 0.90,
    strict_recall: float = 0.86,
    strict_fpr: float = 0.04,
    cons_f1: float = 0.82,
    cons_fpr: float = 0.01,
    unresolved_rate: float = 0.01,
    elapsed_seconds: float = 20.0,
    api_requests: int = 80,
    items: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Creates a realistic schema-v1 Track A run report for testing."""
    default_items = [
        {
            "item_id": "item_001",
            "gold_label": "HALLUCINATED",
            "category": "hybrid_fabrication",
            "tier": 2,
            "engine_status": "MISMATCH",
            "pred_conservative": "HALLUCINATED",
            "pred_strict": "HALLUCINATED",
            "latency_ms": 180.0,
            "notes": ["DOI resolves to different paper"],
        },
        {
            "item_id": "item_002",
            "gold_label": "VALID",
            "category": "valid",
            "tier": None,
            "engine_status": "VERIFIED",
            "pred_conservative": "VALID",
            "pred_strict": "VALID",
            "latency_ms": 140.0,
            "notes": [],
        },
        {
            "item_id": "item_003",
            "gold_label": "HALLUCINATED",
            "category": "near_miss_title",
            "tier": 3,
            "engine_status": "FOUND",
            "pred_conservative": "VALID",
            "pred_strict": "VALID",
            "latency_ms": 210.0,
            "notes": ["missed subtle perturbation"],
        },
        {
            "item_id": "item_004",
            "gold_label": "VALID",
            "category": "valid",
            "tier": None,
            "engine_status": "MISMATCH",
            "pred_conservative": "HALLUCINATED",
            "pred_strict": "HALLUCINATED",
            "latency_ms": 195.0,
            "notes": ["false positive"],
        },
    ]
    return report.build_run_report(
        track="A",
        dataset=dataset,
        split=split,
        slice_name="dev",
        slice_sha256=slice_sha256,
        dataset_sha256="b" * 64,
        run_id=run_id,
        timestamp_utc=dt.datetime(
            2026,
            12,
            10,
            3,
            45,
            0,
            tzinfo=dt.timezone.utc,  # noqa: UP017 - Python 3.10 compatibility.
        ),
        provenance={
            "git_sha": "deadbeef1234",
            "git_dirty": False,
            "engine_version": "0.14.0",
            "python_version": "3.12.4",
            "cache_mode": "cold",
            "judge": None,
            "ads_enabled": False,
            "openalex_key_configured": True,
        },
        metrics={
            "conservative": {
                "precision": 0.94,
                "recall": 0.73,
                "recall_all_items": 0.72,
                "f1": cons_f1,
                "fpr": cons_fpr,
                "fpr_ci_95": [0.002, 0.032],
                "mcc": 0.76,
                "tier_weighted_f1": 0.80,
                "unresolved_rate": unresolved_rate,
            },
            "strict": {
                "precision": strict_precision,
                "recall": strict_recall,
                "recall_all_items": strict_recall - 0.01,
                "f1": strict_f1,
                "fpr": strict_fpr,
                "fpr_ci_low": 0.015,
                "fpr_ci_high": 0.085,
                "mcc": 0.81,
                "tier_weighted_f1": 0.86,
                "unresolved_rate": unresolved_rate,
            },
            "unresolved_rate": unresolved_rate,
            "n_total": 4,
        },
        by_category={
            "hybrid_fabrication": {
                "n": 2,
                "precision": strict_precision,
                "recall": strict_recall,
                "f1": strict_f1,
                "fpr": 0.0,
                "unresolved": 0,
            },
            "valid": {
                "n": 2,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
                "fpr": strict_fpr,
                "unresolved": 0,
            },
        },
        by_tier={
            "tier_2": {
                "n": 1,
                "precision": 1.0,
                "recall": 1.0,
                "f1": 1.0,
                "fpr": 0.0,
                "unresolved": 0,
            },
            "tier_3": {
                "n": 1,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
                "fpr": 0.0,
                "unresolved": 0,
            },
        },
        subtests={
            "doi_resolves": {"accuracy": 0.95, "total": 20, "correct": 19},
            "authors_match": {"accuracy": 0.90, "total": 20, "correct": 18},
        },
        telemetry={
            "elapsed_seconds": elapsed_seconds,
            "p50_ms": 185.0,
            "p95_ms": 210.0,
            "api_requests": api_requests,
            "api_searches": 12,
            "http_cache_hits": 4,
            "coalesced_waits": 1,
        },
        items=default_items if items is None else items,
    )


def _make_track_b_report(
    *,
    run_id: str = "20261210T040000Z-track_b-scifact-dev-full",
    slice_sha256: str = "c" * 64,
    recall_at_3: float = 0.90,
    grounding_final_rate: float = 0.98,
    error_f1: float = 0.85,
    abstract_rationalized_f1: float = 0.78,
    items: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Creates a realistic schema-v1 Track B (Stage B1 + B2) report."""
    default_items = [
        {
            "pair_id": "101:4983",
            "gold_label": "SUPPORTS",
            "category": "SUPPORTS",
            "verdict": "SUPPORTS",
            "mapped_verdict": "SUPPORTS",
            "grounded": True,
            "notes": [],
        },
        {
            "pair_id": "102:4984",
            "gold_label": "CONTRADICTS",
            "category": "CONTRADICTS",
            "verdict": "CONTRADICTS",
            "mapped_verdict": "CONTRADICTS",
            "grounded": True,
            "notes": [],
        },
        {
            "pair_id": "103:4985",
            "gold_label": "UNSUPPORTED",
            "category": "UNSUPPORTED",
            "verdict": "SUPPORTS",
            "mapped_verdict": "SUPPORTS",
            "grounded": True,
            "notes": ["false support"],
        },
    ]
    return report.build_run_report(
        track="B",
        stage="full",
        dataset="scifact",
        split="dev",
        slice_name="dev",
        slice_sha256=slice_sha256,
        dataset_sha256="d" * 64,
        run_id=run_id,
        timestamp_utc=dt.datetime(
            2026,
            12,
            10,
            4,
            0,
            0,
            tzinfo=dt.timezone.utc,  # noqa: UP017 - Python 3.10 compatibility.
        ),
        provenance={
            "git_sha": "cafebabe5678",
            "git_dirty": False,
            "engine_version": "0.14.0",
            "python_version": "3.12.4",
            "cache_mode": "offline",
            "judge": "replay",
            "ads_enabled": False,
            "openalex_key_configured": False,
        },
        metrics={
            "retrieval": {
                "rationale_sentence_recall@1": 0.65,
                "rationale_sentence_recall@3": recall_at_3,
                "rationale_set_containment@3": 0.84,
                "mrr": 0.79,
                "tag_roundtrip_accuracy": 1.0,
                "splitter_exact_alignment_rate": 0.96,
            },
            "entailment": {
                "accuracy_3way": 0.83,
                "macro_f1_3way": 0.81,
                "error_detection": {
                    "error_precision": 0.92,
                    "error_recall": 0.79,
                    "error_f1": error_f1,
                    "false_accusation_rate_on_supports": 0.05,
                    "accuracy": 0.86,
                },
                "scifact": {
                    "abstract_label_only": {
                        "precision": 0.84,
                        "recall": 0.80,
                        "f1": 0.82,
                    },
                    "abstract_rationalized": {
                        "precision": 0.80,
                        "recall": 0.76,
                        "f1": abstract_rationalized_f1,
                    },
                    "sentence_selection": {
                        "precision": 0.77,
                        "recall": 0.75,
                        "f1": 0.76,
                    },
                    "sentence_label": {
                        "precision": 0.74,
                        "recall": 0.72,
                        "f1": 0.73,
                    },
                },
                "grounding": {
                    "grounding_first_pass_rate": 0.94,
                    "grounding_final_rate": grounding_final_rate,
                    "unverifiable_refusal_rate": 0.0,
                    "invalid_output_rate": 0.0,
                    "abstention_rate": 0.0,
                },
            },
        },
        by_category={
            "SUPPORTS": {"n": 1, "precision": 0.5, "recall": 1.0, "f1": 0.67},
            "CONTRADICTS": {
                "n": 1,
                "precision": 1.0,
                "recall": 1.0,
                "f1": 1.0,
            },
            "UNSUPPORTED": {
                "n": 1,
                "precision": 0.0,
                "recall": 0.0,
                "f1": 0.0,
            },
        },
        telemetry={
            "elapsed_seconds": 6.0,
            "p50_ms": 620.0,
            "p95_ms": 940.0,
            "judge_calls": 4,
            "total_input_tokens": 2400,
            "total_output_tokens": 310,
        },
        items=default_items if items is None else items,
    )


# %% [markdown]
# ## Provenance & Report Persistence Tests
#
# Tests secret-free provenance, non-git resilience, schema v1 validation,
# directory vs. file loading, and Markdown rendering for Tracks A and B.


# %% Provenance and Report TestCase
class ProvenanceAndReportTest(unittest.TestCase):
    def test_collect_provenance_never_leaks_api_keys(self):
        fake_env = {
            "ADS_API_TOKEN": "SUPER_SECRET_ADS_TOKEN_999",
            "OPENALEX_API_KEY": "SUPER_SECRET_OPENALEX_KEY_888",
            "OPENAI_API_KEY": "sk-secret-openai-777",
            "ANTHROPIC_API_KEY": "sk-ant-secret-666",
            "GEMINI_API_KEY": "AIza-secret-555",
        }
        prov = report.collect_provenance(
            engine_version="0.14.0",
            cache_mode="cold",
            judge={
                "adapter": "openai-compat",
                "model": "gpt-4o",
                "api_key": "LEAK_CANDIDATE_123",
                "auth_token": "LEAK_TOKEN_456",
            },
            environ=fake_env,
            extra={
                "runner_mode": "batch",
                "bearer_secret": "NEVER_WRITE_ME",
            },
        )
        self.assertTrue(prov["ads_enabled"])
        self.assertTrue(prov["openalex_key_configured"])
        self.assertEqual(prov["engine_version"], "0.14.0")
        self.assertEqual(prov["cache_mode"], "cold")
        self.assertEqual(prov["judge"]["adapter"], "openai-compat")
        self.assertNotIn("api_key", prov["judge"])
        self.assertNotIn("auth_token", prov["judge"])
        self.assertNotIn("bearer_secret", prov)
        self.assertEqual(prov["runner_mode"], "batch")

        dumped = json.dumps(prov)
        for secret in (
            "SUPER_SECRET_ADS_TOKEN_999",
            "SUPER_SECRET_OPENALEX_KEY_888",
            "sk-secret-openai-777",
            "sk-ant-secret-666",
            "AIza-secret-555",
            "LEAK_CANDIDATE_123",
            "LEAK_TOKEN_456",
            "NEVER_WRITE_ME",
        ):
            self.assertNotIn(secret, dumped)

    def test_collect_provenance_handles_non_git_dir_and_git_errors(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            prov = report.collect_provenance(
                engine_version="0.14.0",
                repo_root=pathlib.Path(tmpdir),
                environ={},
            )
            self.assertIsNone(prov["git_sha"])
            self.assertIsNone(prov["git_dirty"])
            self.assertFalse(prov["ads_enabled"])
            self.assertFalse(prov["openalex_key_configured"])
            self.assertTrue(prov["python_version"])

        with unittest.mock.patch.object(
            subprocess,
            "run",
            side_effect=OSError("git binary missing"),
        ):
            prov_no_git = report.collect_provenance(
                engine_version="0.14.0",
                environ={},
            )
            self.assertIsNone(prov_no_git["git_sha"])
            self.assertIsNone(prov_no_git["git_dirty"])

    def test_collect_provenance_works_in_git_worktree(self):
        repo_root = _BENCHMARKS_DIR.parents[2]
        prov = report.collect_provenance(
            repo_root=repo_root,
            environ={},
        )
        # In the workspace worktree git should succeed cleanly or return None.
        self.assertIn("git_sha", prov)
        self.assertIn("git_dirty", prov)
        self.assertNotEqual(prov["engine_version"], "")

    def test_write_and_load_track_a_report_dir_and_file(self):
        run_data = _make_track_a_report()
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path, md_path = report.write_run_report(run_data, tmpdir)
            self.assertEqual(json_path.name, "run.json")
            self.assertEqual(md_path.name, "report.md")
            self.assertEqual(json_path.parent.name, run_data["run_id"])
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())

            loaded_from_dir = report.load_run_report(json_path.parent)
            loaded_from_file = report.load_run_report(json_path)
            self.assertEqual(loaded_from_dir["schema_version"], 1)
            self.assertEqual(loaded_from_dir, loaded_from_file)
            self.assertEqual(loaded_from_dir["track"], "A")

            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Conservative (Existence)", md_text)
            self.assertIn("Strict (Bibliographic Integrity)", md_text)
            self.assertIn("HALLMARK Atomic Subtests", md_text)
            self.assertIn("Per-Category Breakdown", md_text)
            self.assertIn("Per-Tier Breakdown", md_text)
            self.assertIn("Operational Telemetry", md_text)
            self.assertIn("Reference Comparison (Non-Gating)", md_text)
            self.assertIn("Gemini 4 Argon", md_text)
            self.assertIn("90.2%", md_text)

    def test_write_and_render_track_b_report(self):
        run_data = _make_track_b_report()
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path, md_path = report.write_run_report(run_data, tmpdir)
            loaded = report.load_run_report(json_path)
            self.assertEqual(loaded["track"], "B")
            self.assertEqual(loaded["stage"], "full")

            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Stage B1", md_text)
            self.assertIn("Stage B2", md_text)
            self.assertIn("Official SciFact Evaluator Metrics", md_text)
            self.assertIn("abstract_rationalized", md_text)
            self.assertIn("Reference Comparison (Non-Gating)", md_text)
            self.assertIn("Gemini 4 Carbon", md_text)
            self.assertIn("95.1%", md_text)

    def test_load_run_report_rejects_invalid_schema_and_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_path = pathlib.Path(tmpdir) / "does_not_exist"
            with self.assertRaises(FileNotFoundError):
                report.load_run_report(missing_path)

            bad_version_path = pathlib.Path(tmpdir) / "bad_version.json"
            bad_payload = _make_track_a_report()
            bad_payload["schema_version"] = 99
            bad_version_path.write_text(
                json.dumps(bad_payload), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                report.load_run_report(bad_version_path)

            malformed_path = pathlib.Path(tmpdir) / "malformed.json"
            malformed_path.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                report.load_run_report(malformed_path)

    def test_write_run_report_rejects_path_traversal_run_id(self):
        bad_report = _make_track_a_report(run_id="../escape")
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(ValueError):
                report.write_run_report(bad_report, tmpdir)


# %% [markdown]
# ## Regression Comparison & Flip Table Tests
#
# Tests compatibility refusal (`exit_code == 2`), signed metric/telemetry/
# category deltas, regression threshold gates (`exit_code == 1`), pass/improve
# runs (`exit_code == 0`), and item-level flip tables for Tracks A and B.


# %% Compare TestCase
class CompareRunsTest(unittest.TestCase):
    def test_refuses_mismatched_slice_dataset_split_and_track(self):
        base = _make_track_a_report(slice_sha256="1" * 64)
        cand_slice = _make_track_a_report(slice_sha256="2" * 64)
        diff_slice = compare.compare_runs(base, cand_slice)
        self.assertEqual(diff_slice["exit_code"], compare.EXIT_INCOMPATIBLE)
        self.assertFalse(diff_slice["compatible"])
        self.assertTrue(diff_slice["incompatibility_reasons"])
        md = compare.render_comparison_markdown(diff_slice)
        self.assertIn("INCOMPATIBLE (exit 2)", md)
        self.assertIn("slice_sha256 mismatch", md)

        cand_ds = _make_track_a_report(
            slice_sha256="1" * 64, dataset="citeaudit"
        )
        diff_ds = compare.compare_runs(base, cand_ds)
        self.assertEqual(diff_ds["exit_code"], compare.EXIT_INCOMPATIBLE)

        cand_track_b = _make_track_b_report(slice_sha256="1" * 64)
        diff_track = compare.compare_runs(
            base, cand_track_b, allow_slice_mismatch=True
        )
        self.assertEqual(diff_track["exit_code"], compare.EXIT_INCOMPATIBLE)

    def test_allow_slice_mismatch_proceeds_with_warning(self):
        base = _make_track_a_report(slice_sha256="1" * 64)
        cand = _make_track_a_report(slice_sha256="2" * 64, strict_f1=0.90)
        diff = compare.compare_runs(base, cand, allow_slice_mismatch=True)
        self.assertTrue(diff["compatible"])
        self.assertEqual(diff["exit_code"], compare.EXIT_PASS)
        self.assertTrue(diff["warnings"])
        md = compare.render_comparison_markdown(diff)
        self.assertIn("Warnings", md)

    def test_track_a_pass_deltas_and_item_flips(self):
        base = _make_track_a_report(
            strict_f1=0.88,
            strict_precision=0.90,
            strict_recall=0.86,
            strict_fpr=0.04,
            elapsed_seconds=20.0,
            api_requests=80,
        )
        cand_items = [
            # Unchanged TP
            {
                "item_id": "item_001",
                "gold_label": "HALLUCINATED",
                "category": "hybrid_fabrication",
                "tier": 2,
                "engine_status": "MISMATCH",
                "pred_conservative": "HALLUCINATED",
                "pred_strict": "HALLUCINATED",
                "notes": [],
            },
            # Regression: TN -> FP
            {
                "item_id": "item_002",
                "gold_label": "VALID",
                "category": "valid",
                "tier": None,
                "engine_status": "MISMATCH",
                "pred_conservative": "HALLUCINATED",
                "pred_strict": "HALLUCINATED",
                "notes": ["regressed valid paper"],
            },
            # Improvement: FN -> TP
            {
                "item_id": "item_003",
                "gold_label": "HALLUCINATED",
                "category": "near_miss_title",
                "tier": 3,
                "engine_status": "MISMATCH",
                "pred_conservative": "HALLUCINATED",
                "pred_strict": "HALLUCINATED",
                "notes": ["now caught!"],
            },
            # Improvement: FP -> TN
            {
                "item_id": "item_004",
                "gold_label": "VALID",
                "category": "valid",
                "tier": None,
                "engine_status": "VERIFIED",
                "pred_conservative": "VALID",
                "pred_strict": "VALID",
                "notes": ["fixed false positive"],
            },
        ]
        cand = _make_track_a_report(
            run_id="20261210T041500Z-track_a-hallmark_v1.2-dev",
            strict_f1=0.91,
            strict_precision=0.92,
            strict_recall=0.90,
            strict_fpr=0.03,
            elapsed_seconds=16.0,
            api_requests=60,
            items=cand_items,
        )
        diff = compare.compare_runs(base, cand)
        self.assertEqual(diff["exit_code"], compare.EXIT_PASS)
        self.assertAlmostEqual(diff["metric_deltas"]["f1"]["delta"], 0.03)
        self.assertAlmostEqual(
            diff["metric_deltas"]["precision"]["delta"], 0.02
        )
        self.assertAlmostEqual(diff["metric_deltas"]["recall"]["delta"], 0.04)
        self.assertAlmostEqual(diff["metric_deltas"]["fpr"]["delta"], -0.01)
        self.assertAlmostEqual(
            diff["telemetry_deltas"]["mean_ms_per_item"]["delta"], -1000.0
        )
        self.assertAlmostEqual(
            diff["telemetry_deltas"]["requests_per_item"]["delta"], -5.0
        )
        self.assertIn("hybrid_fabrication", diff["category_deltas"])

        flips = diff["flips"]
        self.assertEqual(flips["n_compared_items"], 4)
        self.assertEqual(flips["n_regressions"], 1)
        self.assertEqual(flips["n_improvements"], 2)
        self.assertEqual(flips["regressions"][0]["item_id"], "item_002")
        self.assertEqual(flips["regressions"][0]["transition"], "TN -> FP")
        imp_ids = [row["item_id"] for row in flips["improvements"]]
        self.assertEqual(imp_ids, ["item_003", "item_004"])

        md = compare.render_comparison_markdown(diff)
        self.assertIn("PASS (exit 0)", md)
        self.assertIn("Regressions (PASS -> FAIL) (1)", md)
        self.assertIn("Improvements (FAIL -> PASS) (2)", md)
        self.assertIn("item_002", md)
        self.assertIn("TN -> FP", md)
        self.assertIn("FN -> TP", md)

    def test_track_a_regression_gates_and_boundary_tolerance(self):
        base = _make_track_a_report(
            strict_f1=0.80,
            strict_fpr=0.04,
            unresolved_rate=0.01,
        )
        # Exact 0.01 drop must pass (floating-point boundary check).
        boundary_cand = _make_track_a_report(
            strict_f1=0.79,
            strict_fpr=0.05,
            unresolved_rate=0.03,
        )
        diff_boundary = compare.compare_runs(base, boundary_cand)
        self.assertEqual(diff_boundary["exit_code"], compare.EXIT_PASS)

        # F1 drop > 0.01 triggers exit 1.
        f1_reg = _make_track_a_report(strict_f1=0.785)
        diff_f1 = compare.compare_runs(base, f1_reg)
        self.assertEqual(diff_f1["exit_code"], compare.EXIT_REGRESSION)
        self.assertTrue(
            any(
                c["gate"] == "max_f1_drop"
                for c in diff_f1["regressions_detected"]
            )
        )

        # FPR increase > 0.01 triggers exit 1.
        fpr_reg = _make_track_a_report(strict_fpr=0.055)
        diff_fpr = compare.compare_runs(base, fpr_reg)
        self.assertEqual(diff_fpr["exit_code"], compare.EXIT_REGRESSION)
        self.assertTrue(
            any(
                c["gate"] == "max_fpr_increase"
                for c in diff_fpr["regressions_detected"]
            )
        )

        # unresolved_rate increase > 0.02 triggers exit 1.
        unres_reg = _make_track_a_report(unresolved_rate=0.035)
        diff_unres = compare.compare_runs(base, unres_reg)
        self.assertEqual(diff_unres["exit_code"], compare.EXIT_REGRESSION)
        self.assertTrue(
            any(
                c["gate"] == "max_unresolved_increase"
                for c in diff_unres["regressions_detected"]
            )
        )

        # Custom tighter threshold catches smaller drop.
        small_drop = _make_track_a_report(strict_f1=0.792)
        diff_custom = compare.compare_runs(
            base, small_drop, thresholds={"max_f1_drop": 0.005}
        )
        self.assertEqual(diff_custom["exit_code"], compare.EXIT_REGRESSION)

    def test_track_b_gates_and_pair_id_flips(self):
        base = _make_track_b_report(
            recall_at_3=0.90,
            grounding_final_rate=0.98,
            error_f1=0.85,
            abstract_rationalized_f1=0.78,
        )
        cand_items = [
            # Regression: grounded -> ungrounded
            {
                "pair_id": "101:4983",
                "gold_label": "SUPPORTS",
                "category": "SUPPORTS",
                "verdict": "SUPPORTS",
                "mapped_verdict": "SUPPORTS",
                "grounded": False,
                "notes": ["bad tag"],
            },
            # Unchanged correct
            {
                "pair_id": "102:4984",
                "gold_label": "CONTRADICTS",
                "category": "CONTRADICTS",
                "verdict": "CONTRADICTS",
                "mapped_verdict": "CONTRADICTS",
                "grounded": True,
                "notes": [],
            },
            # Improvement: WRONG_LABEL -> CORRECT
            {
                "pair_id": "103:4985",
                "gold_label": "UNSUPPORTED",
                "category": "UNSUPPORTED",
                "verdict": "UNSUPPORTED",
                "mapped_verdict": "UNSUPPORTED",
                "grounded": True,
                "notes": [],
            },
        ]
        cand = _make_track_b_report(
            run_id="20261210T043000Z-track_b-scifact-dev-full",
            recall_at_3=0.87,
            grounding_final_rate=0.95,
            error_f1=0.85,
            abstract_rationalized_f1=0.78,
            items=cand_items,
        )
        diff = compare.compare_runs(base, cand)
        self.assertEqual(diff["exit_code"], compare.EXIT_REGRESSION)
        failed_gates = {c["gate"] for c in diff["regressions_detected"]}
        self.assertIn("max_grounding_drop", failed_gates)
        self.assertIn("max_recall_at_3_drop", failed_gates)
        self.assertAlmostEqual(
            diff["metric_deltas"]["abstract_rationalized_f1"]["delta"], 0.0
        )

        flips = diff["flips"]
        self.assertEqual(flips["n_regressions"], 1)
        self.assertEqual(flips["regressions"][0]["item_id"], "101:4983")
        self.assertEqual(
            flips["regressions"][0]["transition"], "CORRECT -> UNGROUNDED"
        )
        self.assertEqual(flips["n_improvements"], 1)
        self.assertEqual(flips["improvements"][0]["item_id"], "103:4985")
        self.assertEqual(
            flips["improvements"][0]["transition"], "WRONG_LABEL -> CORRECT"
        )

        md = compare.render_comparison_markdown(diff)
        self.assertIn("REGRESSION DETECTED (exit 1)", md)
        self.assertIn("101:4983", md)
        self.assertIn("103:4985", md)

    def test_compare_runs_accepts_disk_paths(self):
        base = _make_track_a_report(run_id="run_base", strict_f1=0.85)
        cand = _make_track_a_report(run_id="run_cand", strict_f1=0.88)
        with tempfile.TemporaryDirectory() as tmpdir:
            base_json, _ = report.write_run_report(base, tmpdir)
            cand_json, _ = report.write_run_report(cand, tmpdir)
            diff = compare.compare_runs(base_json.parent, cand_json)
            self.assertEqual(diff["exit_code"], compare.EXIT_PASS)
            self.assertAlmostEqual(diff["metric_deltas"]["f1"]["delta"], 0.03)

            bad_diff = compare.compare_runs(
                pathlib.Path(tmpdir) / "missing.json", cand_json
            )
            self.assertEqual(bad_diff["exit_code"], compare.EXIT_INCOMPATIBLE)


if __name__ == "__main__":
    unittest.main()
