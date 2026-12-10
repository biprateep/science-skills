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
# # Offline Integration Tests for Track A Runner and CLI
#
# Tests `benchmarks.track_a` and `cli.py run-a` / `compare` completely offline
# using `fixtures/hallmark_mini.jsonl` and `fixtures/citeaudit_mini.json`,
# exercising real `lint_bib`, real `extract_cites`, real `_RequestBudget`
# telemetry, isolated cache restoration, dual operating-point scoring,
# `UNRESOLVED` epistemic separation, and RefChecker JSON comparison.

# %% Imports and path bootstrap
import io
import json
import pathlib
import sys
import tempfile
import unittest
import unittest.mock

_BENCH_PARENT = str(pathlib.Path(__file__).resolve().parents[2])
_MCP_DIR = str(pathlib.Path(__file__).resolve().parents[2] / "mcp")
for _path in (_MCP_DIR, _BENCH_PARENT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from cite_check_engine import api  # noqa: E402 - test bootstrap.
from cite_check_engine import budgets  # noqa: E402 - test bootstrap.
from cite_check_engine import config  # noqa: E402 - test bootstrap.
from cite_check_engine import parsing  # noqa: E402 - test bootstrap.

from benchmarks import cli  # noqa: E402 - test bootstrap.
from benchmarks import compare  # noqa: E402 - test bootstrap.
from benchmarks import report  # noqa: E402 - test bootstrap.
from benchmarks import track_a  # noqa: E402 - test bootstrap.

# %% [markdown]
# ## Stubbed Registry `verify_bib` Helper
#
# Parses the serialized `.bib` using the real `cite_check_engine.parsing`
# parser and emits realistic `verify_bib` results while charging the active
# `_RequestBudget` controller so telemetry is verified end-to-end.


# %% Stub factory
def _make_stub_verify_bib(
    overrides: dict[str, dict[str, object]] | None = None,
):
    """Build a deterministic offline `verify_bib` stub using real parsing."""
    key_overrides = overrides or {}

    def _stub_verify_bib(
        bib_path: str,
        keys: list[str] | None = None,
        tex_path: str | None = None,
        search_unresolved: bool = True,
    ) -> dict[str, object]:
        del keys, tex_path, search_unresolved
        text = pathlib.Path(bib_path).read_text(encoding="utf-8")
        parsed = parsing._parse_bib(text)
        if not parsed["complete"]:
            return {
                "ok": False,
                "complete": False,
                "error": "; ".join(parsed["errors"]),
                "entries": [],
                "n": 0,
            }
        budget = budgets._request_budget.get()
        entries_out: list[dict[str, object]] = []
        for idx, entry in enumerate(parsed["entries"]):
            key = entry["key"]
            fields = entry["fields"]
            if budget is not None:
                budget.reserve("request", "https://api.crossref.org/works/10.1")
                if not fields.get("doi"):
                    budget.reserve("search")
                if idx % 3 == 0:
                    budget.cache_hit()
                if idx == 1:
                    budget.coalesced_wait()

            if key in key_overrides:
                entries_out.append(dict({"key": key}, **key_overrides[key]))
                continue

            doi = (fields.get("doi") or "").lower()
            eprint = (fields.get("eprint") or "").lower()
            title = (fields.get("title") or "").lower()
            author = (fields.get("author") or "").lower()
            venue = (
                fields.get("journal") or fields.get("booktitle") or ""
            ).lower()

            if "10.9999/fake" in doi or "2499.99999" in eprint:
                entries_out.append(
                    {
                        "key": key,
                        "status": "NOT_FOUND",
                        "via": None,
                        "notes": ["identifier not found in Crossref/DataCite"],
                    }
                )
            elif "hallucinated priors" in title:
                entries_out.append(
                    {
                        "key": key,
                        "status": "MISMATCH",
                        "via": f"doi:{fields.get('doi')}",
                        "title_similarity": 0.18,
                        "first_author_match": False,
                        "author_list_match": False,
                        "venue_match": False,
                        "notes": [
                            "identifier resolves to a different paper: "
                            "'Deep Residual Learning for Image Recognition'"
                        ],
                    }
                )
            elif "sigmod" in venue:
                entries_out.append(
                    {
                        "key": key,
                        "status": "VERIFIED",
                        "via": f"doi:{fields.get('doi')}",
                        "title_similarity": 1.0,
                        "first_author_match": True,
                        "author_list_match": True,
                        "venue_match": False,
                        "notes": ["venue mismatch"],
                    }
                )
            elif "lecun" in author and "deep residual" in title:
                entries_out.append(
                    {
                        "key": key,
                        "status": "VERIFIED",
                        "via": f"doi:{fields.get('doi')}",
                        "title_similarity": 1.0,
                        "first_author_match": False,
                        "author_list_match": False,
                        "venue_match": True,
                        "notes": ["swapped authors"],
                    }
                )
            elif "auditing biomedical claims" in title:
                entries_out.append(
                    {
                        "key": key,
                        "status": "PROBABLE",
                        "via": "search",
                        "title_similarity": 0.78,
                        "first_author_match": True,
                        "author_list_match": True,
                        "venue_match": True,
                        "notes": ["near-miss title similarity 0.78"],
                    }
                )
            elif "2004.14974v9" in eprint:
                entries_out.append(
                    {
                        "key": key,
                        "status": "MISMATCH",
                        "via": "arXiv:2004.14974v9",
                        "title_similarity": 1.0,
                        "first_author_match": True,
                        "author_list_match": True,
                        "venue_match": True,
                        "notes": ["arXiv version v9 does not exist"],
                    }
                )
            elif "quantum graph attention" in title:
                entries_out.append(
                    {
                        "key": key,
                        "status": "NOT_FOUND",
                        "via": None,
                        "notes": ["no matching work found"],
                    }
                )
            elif "future bibliometrics" in venue:
                entries_out.append(
                    {
                        "key": key,
                        "status": "VERIFIED",
                        "via": "search",
                        "title_similarity": 1.0,
                        "first_author_match": True,
                        "author_list_match": True,
                        "venue_match": True,
                        "notes": [],
                    }
                )
            else:
                via = (
                    f"doi:{fields['doi']}"
                    if fields.get("doi")
                    else (
                        f"arXiv:{fields['eprint']}"
                        if fields.get("eprint")
                        else "search"
                    )
                )
                entries_out.append(
                    {
                        "key": key,
                        "status": "VERIFIED",
                        "via": via,
                        "title_similarity": 1.0,
                        "first_author_match": True,
                        "author_list_match": True,
                        "venue_match": True,
                        "notes": [],
                    }
                )

        return {
            "ok": all(
                e["status"] in ("VERIFIED", "FOUND") for e in entries_out
            ),
            "bib": bib_path,
            "n": len(entries_out),
            "entries": entries_out,
        }

    return _stub_verify_bib


# %% [markdown]
# ## Track A Integration Tests
#
# Verifies HALLMARK mini dual operating points, `UNRESOLVED` handling,
# `_RequestBudget` telemetry, CiteAudit raw extraction, RefChecker comparison,
# and `cli.py run-a` + `compare` end-to-end.


# %% TestTrackAOffline
class TestTrackAOffline(unittest.TestCase):
    def test_hallmark_mini_dual_operating_points_and_budget_telemetry(self):
        orig_cache = config.CACHE_DIR
        stub = _make_stub_verify_bib()
        with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": stub}):
            with tempfile.TemporaryDirectory() as out_dir:
                rep = track_a.run_track_a(
                    "hallmark_mini",
                    slice_spec="full",
                    batch_size=5,
                    output_dir=out_dir,
                )
                run_json = pathlib.Path(out_dir) / rep["run_id"] / "run.json"
                run_md = pathlib.Path(out_dir) / rep["run_id"] / "report.md"
                self.assertTrue(run_json.is_file())
                self.assertTrue(run_md.is_file())
                loaded = report.load_run_report(run_json)
                self.assertEqual(loaded["schema_version"], 1)

        self.assertEqual(config.CACHE_DIR, orig_cache)
        self.assertEqual(rep["track"], "A")
        self.assertEqual(rep["metrics"]["n_total"], 12)

        cons = rep["metrics"]["conservative"]
        strict = rep["metrics"]["strict"]

        # Valid entries (4) have 0 false positives under both points.
        self.assertEqual(cons["fp"], 0)
        self.assertEqual(strict["fp"], 0)
        self.assertEqual(cons["tn"], 4)
        self.assertEqual(strict["tn"], 4)

        # Strict catches wrong_venue, swapped_authors, future_date (via real
        # lint_bib!), and near_miss_title (PROBABLE) that Conservative allows.
        self.assertEqual(strict["tp"], 8)
        self.assertEqual(strict["fn"], 0)
        self.assertAlmostEqual(strict["f1"], 1.0)
        self.assertEqual(cons["tp"], 4)
        self.assertEqual(cons["fn"], 4)
        self.assertGreater(strict["recall"], cons["recall"])

        # Check specific item dual labels.
        by_id = {item["item_id"]: item for item in rep["items"]}
        self.assertEqual(
            by_id["c300000000000009"]["pred_conservative"], "VALID"
        )
        self.assertEqual(
            by_id["c300000000000009"]["pred_strict"], "HALLUCINATED"
        )
        self.assertEqual(
            by_id["b200000000000007"]["pred_conservative"], "VALID"
        )
        self.assertEqual(
            by_id["b200000000000007"]["pred_strict"], "HALLUCINATED"
        )
        self.assertIn(
            "future-year", by_id["b200000000000007"]["lint_issue_codes"]
        )

        # HALLMARK 6-subtest diagnostics & per-tier metrics are populated.
        self.assertIn("subtests", rep)
        self.assertIn("doi_resolves", rep["subtests"])
        self.assertIn("fields_complete", rep["subtests"])
        self.assertIn("by_tier", rep)
        self.assertIsNotNone(strict["tier_weighted_f1"])

        # Exact _RequestBudget telemetry recorded.
        tel = rep["telemetry"]
        self.assertEqual(tel["api_requests"], 12)
        self.assertGreater(tel["api_searches"], 0)
        self.assertGreater(tel["http_cache_hits"], 0)
        self.assertGreater(tel["coalesced_waits"], 0)

    def test_unresolved_epistemic_separation(self):
        overrides = {
            "a100000000000001": {
                "status": "UNRESOLVED",
                "via": None,
                "notes": ["HTTP 503 service unavailable"],
            },
            "b200000000000005": {
                "status": "UNRESOLVED",
                "via": None,
                "notes": ["network timeout"],
            },
        }
        stub = _make_stub_verify_bib(overrides=overrides)
        with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": stub}):
            rep = track_a.run_track_a("hallmark_mini", slice_spec="full")

        by_id = {item["item_id"]: item for item in rep["items"]}
        for key in overrides:
            self.assertEqual(by_id[key]["engine_status"], "UNRESOLVED")
            self.assertEqual(by_id[key]["pred_conservative"], "UNRESOLVED")
            self.assertEqual(by_id[key]["pred_strict"], "UNRESOLVED")
            self.assertIsNone(by_id[key]["pred_conservative_bool"])
            self.assertIsNone(by_id[key]["pred_strict_bool"])

        strict = rep["metrics"]["strict"]
        self.assertEqual(strict["unresolved"], 2)
        self.assertAlmostEqual(strict["unresolved_rate"], 2.0 / 12.0)
        # Decided recall ignores unresolved; all-items recall penalizes it.
        self.assertAlmostEqual(strict["recall"], 1.0)
        self.assertAlmostEqual(strict["recall_all_items"], 7.0 / 8.0)

    def test_citeaudit_mini_raw_extraction_and_verification(self):
        stub = _make_stub_verify_bib()
        with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": stub}):
            rep = track_a.run_track_a(
                "citeaudit_mini", slice_spec="full", batch_size=4
            )

        self.assertEqual(rep["metrics"]["n_total"], 8)
        self.assertAlmostEqual(rep["metrics"]["extraction_parse_rate"], 1.0)
        strict = rep["metrics"]["strict"]
        self.assertEqual(strict["fp"], 0)
        self.assertEqual(strict["tp"], 4)
        self.assertAlmostEqual(strict["f1"], 1.0)
        self.assertIn("realworld", rep["by_category"])
        self.assertIn("generated", rep["by_category"])

    def test_refchecker_json_import_and_comparison(self):
        stub = _make_stub_verify_bib()
        with tempfile.TemporaryDirectory() as tmp:
            rc_path = pathlib.Path(tmp) / "refchecker_out.json"
            rc_payload = {
                "references": [
                    {"id": "a100000000000001", "verdict": "UNLIKELY"},
                    {"id": "b200000000000005", "verdict": "LIKELY"},
                    {"id": "c300000000000008", "verdict": "LIKELY"},
                    {"id": "c300000000000009", "verdict": "UNCERTAIN"},
                ]
            }
            rc_path.write_text(json.dumps(rc_payload), encoding="utf-8")

            imported = track_a.import_refchecker_json(rc_path)
            self.assertEqual(len(imported), 4)
            self.assertEqual(imported[0]["pred_conservative"], "VALID")
            self.assertEqual(imported[1]["pred_conservative"], "HALLUCINATED")
            self.assertEqual(imported[3]["pred_conservative"], "UNRESOLVED")

            with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": stub}):
                rep = track_a.run_track_a(
                    "hallmark_mini",
                    slice_spec="full",
                    refchecker_json=rc_path,
                )
            self.assertAlmostEqual(
                rep["metrics"]["refchecker_agreement_rate"], 0.75
            )
            self.assertTrue(rep.get("notes"))

    def test_cli_run_a_and_compare_exit_codes(self):
        good_stub = _make_stub_verify_bib()
        # Regressed candidate misclassifies 2 hallucinations as VERIFIED.
        bad_overrides = {
            "b200000000000005": {
                "status": "VERIFIED",
                "via": "doi:10.9999/fake.doi.2023.0001",
                "title_similarity": 1.0,
                "first_author_match": True,
                "author_list_match": True,
                "venue_match": True,
                "notes": [],
            },
            "c300000000000008": {
                "status": "VERIFIED",
                "via": "doi:10.1109/CVPR.2016.90",
                "title_similarity": 1.0,
                "first_author_match": True,
                "author_list_match": True,
                "venue_match": True,
                "notes": [],
            },
        }
        bad_stub = _make_stub_verify_bib(overrides=bad_overrides)

        with tempfile.TemporaryDirectory() as out_dir:
            with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": good_stub}):
                buf = io.StringIO()
                with unittest.mock.patch("sys.stdout", buf):
                    rc_base = cli.main(
                        [
                            "run-a",
                            "hallmark_mini",
                            "--slice",
                            "full",
                            "--run-id",
                            "base_a",
                            "--output-dir",
                            out_dir,
                        ]
                    )
                self.assertEqual(rc_base, 0)

            with unittest.mock.patch.dict(api.TOOLS, {"verify_bib": bad_stub}):
                buf = io.StringIO()
                with unittest.mock.patch("sys.stdout", buf):
                    rc_cand = cli.main(
                        [
                            "run-a",
                            "--dataset",
                            "hallmark_mini",
                            "--slice",
                            "full",
                            "--run-id",
                            "cand_a",
                            "--output-dir",
                            out_dir,
                        ]
                    )
                self.assertEqual(rc_cand, 0)

            base_json = str(pathlib.Path(out_dir) / "base_a" / "run.json")
            cand_json = str(pathlib.Path(out_dir) / "cand_a" / "run.json")

            # Identical run comparison passes with exit code 0.
            buf_pass = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_pass):
                rc_pass = cli.main(["compare", base_json, base_json])
            self.assertEqual(rc_pass, compare.EXIT_PASS)

            # Regressed candidate triggers exit code 1 with flip table.
            buf_reg = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_reg):
                rc_reg = cli.main(
                    ["compare", base_json, cand_json, "--format", "json"]
                )
            self.assertEqual(rc_reg, compare.EXIT_REGRESSION)
            diff_data = json.loads(buf_reg.getvalue())
            self.assertEqual(diff_data["flips"]["n_regressions"], 2)

    def test_title_word_mismatch_flags_strict_only_and_subtests(self):
        entry_mismatch = {
            "key": "nm1",
            "status": "VERIFIED",
            "via": "doi:10.1109/cvpr52729.2023.00692",
            "title_similarity": 0.958,
            "title_word_mismatch": {
                "mismatch": True,
                "only_a": ["audio"],
                "only_b": ["visual"],
            },
            "first_author_match": True,
            "author_list_match": True,
            "venue_match": True,
        }
        fields = {
            "title": "Transformers for Audio Recognition at Scale",
            "author": "Doe, Jane",
            "doi": "10.1109/cvpr52729.2023.00692",
            "year": "2023",
        }
        cons, strict, reasons = track_a.classify_track_a_entry(
            entry_mismatch, [], fields
        )
        self.assertFalse(cons)
        self.assertTrue(strict)
        self.assertIn("title_word_mismatch=True", reasons)

        subtests = track_a.infer_subtests_pred(entry_mismatch, [], fields)
        self.assertTrue(subtests["doi_resolves"])
        self.assertFalse(subtests["title_exists"])
        self.assertFalse(subtests["cross_db_agreement"])

        # Benign mismatch=False keeps Conservative and Strict both valid.
        entry_benign = dict(
            entry_mismatch,
            title_word_mismatch={"mismatch": False, "only_a": [], "only_b": []},
        )
        cons_ok, strict_ok, reasons_ok = track_a.classify_track_a_entry(
            entry_benign, [], fields
        )
        self.assertFalse(cons_ok)
        self.assertFalse(strict_ok)
        self.assertEqual(reasons_ok, [])
        subtests_ok = track_a.infer_subtests_pred(entry_benign, [], fields)
        self.assertTrue(subtests_ok["title_exists"])
        self.assertTrue(subtests_ok["cross_db_agreement"])

    def test_doi_resolves_subtest_handles_arxiv_dois_and_non_arxiv_fallback(
        self,
    ):
        # Resolved 10.48550/arXiv.* DOI mapped via arxiv:* -> doi_resolves=True.
        arxiv_doi_entry = {
            "key": "vit",
            "status": "VERIFIED",
            "via": "arxiv:2010.11929",
            "title_similarity": 1.0,
            "first_author_match": True,
            "author_list_match": True,
            "venue_match": True,
        }
        for doi_val in (
            "10.48550/arXiv.2010.11929",
            "https://doi.org/10.48550/arXiv.2010.11929",
        ):
            with self.subTest(doi=doi_val):
                sub = track_a.infer_subtests_pred(
                    arxiv_doi_entry, [], {"doi": doi_val, "year": "2021"}
                )
                self.assertTrue(sub["doi_resolves"])

        # Missing 10.48550/arXiv.* DOI -> doi_resolves=False.
        not_found_entry = {
            "key": "bad_arxiv_doi",
            "status": "NOT_FOUND",
            "via": None,
        }
        sub_nf = track_a.infer_subtests_pred(
            not_found_entry,
            [],
            {"doi": "10.48550/arXiv.9999.99999", "year": "2024"},
        )
        self.assertFalse(sub_nf["doi_resolves"])

        # Broken non-arXiv DOI that fell back to eprint via arxiv:* -> False.
        sub_broken = track_a.infer_subtests_pred(
            arxiv_doi_entry,
            [],
            {
                "doi": "10.1234/broken.doi",
                "eprint": "2010.11929",
                "year": "2021",
            },
        )
        self.assertFalse(sub_broken["doi_resolves"])

        # UNRESOLVED arXiv DOI -> None (epistemic separation preserved).
        unresolved_entry = {
            "key": "unres_arxiv_doi",
            "status": "UNRESOLVED",
            "via": None,
        }
        sub_unres = track_a.infer_subtests_pred(
            unresolved_entry,
            [],
            {"doi": "10.48550/arXiv.2602.12123", "year": "2026"},
        )
        self.assertIsNone(sub_unres["doi_resolves"])


if __name__ == "__main__":
    unittest.main()
