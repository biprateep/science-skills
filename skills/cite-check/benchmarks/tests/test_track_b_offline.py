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
# # Offline Integration Tests for Track B Runner, Judges, and CLI
#
# Exercises 100% real `cite_check_engine` (`fetch_text`, `structure`,
# `find_passages`, `record_support`, `ledger_read`) with zero engine mocking
# on `fixtures/scifact_mini_*` and `fixtures/replay_judge_mini.json`, plus
# structured retry feedback, `UNVERIFIABLE`-on-fulltext refusal, `mock` and
# `command` adapters, API-key redaction, and end-to-end CLI execution.

# %% Imports and path bootstrap
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error

_BENCH_PARENT = str(pathlib.Path(__file__).resolve().parents[2])
_MCP_DIR = str(pathlib.Path(__file__).resolve().parents[2] / "mcp")
for _path in (_MCP_DIR, _BENCH_PARENT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from cite_check_engine import config  # noqa: E402 - test bootstrap.

from benchmarks import cli  # noqa: E402 - test bootstrap.
from benchmarks import compare  # noqa: E402 - test bootstrap.
from benchmarks import datasets  # noqa: E402 - test bootstrap.
from benchmarks import judges  # noqa: E402 - test bootstrap.
from benchmarks import report  # noqa: E402 - test bootstrap.
from benchmarks import track_b  # noqa: E402 - test bootstrap.

_REPLAY_MINI = datasets.FIXTURES_DIR / "replay_judge_mini.json"


# %% [markdown]
# ## Track B Real-Engine Integration Tests
#
# Zero engine mocks: every test seeds documents via `fetch_text`, retrieves
# passages via `find_passages`, resolves tags via `structure`, and writes
# grounded verdicts via `record_support` + `ledger_read`.


# %% TestTrackBOffline
class TestTrackBOffline(unittest.TestCase):
    def test_stage_b1_retrieval_zero_llm_real_engine(self):
        orig_cache = config.CACHE_DIR
        with tempfile.TemporaryDirectory() as out_dir:
            rep = track_b.run_track_b(
                "scifact_mini",
                slice_spec="full",
                stage="retrieval",
                output_dir=out_dir,
            )
            run_json = pathlib.Path(out_dir) / rep["run_id"] / "run.json"
            run_md = pathlib.Path(out_dir) / rep["run_id"] / "report.md"
            self.assertTrue(run_json.is_file())
            self.assertTrue(run_md.is_file())
            loaded = report.load_run_report(run_json)
            self.assertEqual(loaded["schema_version"], 1)

        self.assertEqual(config.CACHE_DIR, orig_cache)
        self.assertEqual(rep["track"], "B")
        self.assertEqual(rep["stage"], "retrieval")
        ret = rep["metrics"]["retrieval"]
        self.assertEqual(ret["n_total_pairs"], 9)
        self.assertEqual(ret["n_evidence_pairs"], 7)
        self.assertAlmostEqual(ret["tag_roundtrip_accuracy"], 1.0)
        self.assertAlmostEqual(ret["splitter_exact_alignment_rate"], 1.0)
        self.assertAlmostEqual(ret["full_text_untruncated_rate"], 1.0)
        self.assertGreater(ret["rationale_sentence_recall@3"], 0.8)
        self.assertGreater(ret["mrr"], 0.8)

    def test_stage_b2_replay_judge_mini_real_record_support(self):
        adapter = judges.create_judge_adapter(
            "replay", replay_file=_REPLAY_MINI
        )
        with tempfile.TemporaryDirectory() as out_dir:
            rep = track_b.run_track_b(
                "scifact_mini",
                slice_spec="full",
                stage="full",
                judge=adapter,
                output_dir=out_dir,
            )
            md_text = (
                pathlib.Path(out_dir) / rep["run_id"] / "report.md"
            ).read_text(encoding="utf-8")
            self.assertIn("Official SciFact Evaluator Metrics", md_text)

        ent = rep["metrics"]["entailment"]
        gnd = ent["grounding"]
        self.assertAlmostEqual(gnd["grounding_first_pass_rate"], 1.0)
        self.assertAlmostEqual(gnd["grounding_final_rate"], 1.0)
        self.assertEqual(gnd["unverifiable_refusal_count"], 0)
        self.assertAlmostEqual(ent["accuracy_3way"], 1.0)
        self.assertAlmostEqual(ent["macro_f1_3way"], 1.0)
        self.assertAlmostEqual(ent["error_f1"], 1.0)
        self.assertAlmostEqual(ent["false_accusation_rate_on_supports"], 0.0)

        # Official SciFact evaluator metrics verified.
        sf = ent["scifact"]
        self.assertAlmostEqual(sf["abstract_label_only"]["f1"], 1.0)
        self.assertAlmostEqual(sf["abstract_rationalized"]["f1"], 1.0)
        self.assertGreater(sf["sentence_selection"]["f1"], 0.9)
        self.assertGreater(sf["sentence_label"]["f1"], 0.9)

        # Ledger verified via real ledger_read.
        self.assertEqual(rep["telemetry"]["ledger_entries_recorded"], 9)
        self.assertEqual(rep["telemetry"]["judge_calls"], 9)
        self.assertGreater(rep["telemetry"]["total_input_tokens"], 0)

    def test_stage_b2_feedback_retry_and_unverifiable_refusal(self):
        raw = json.loads(_REPLAY_MINI.read_text(encoding="utf-8"))
        responses = dict(raw["responses"])

        # Pair 1:1001 fails first attempt with out-of-range tag [9,9,9],
        # then succeeds on retry with valid tag [1,2,2] and [1,2,3].
        good_1001 = dict(responses["1:1001"])
        responses["1:1001"] = [
            {
                "verdict": "SUPPORTS",
                "evidence_tags": [[9, 9, 9]],
                "quotes": [],
                "note": "Initial bad tag to exercise structured retry.",
            },
            good_1001,
        ]

        # Pair 3:1006 stubbornly returns UNVERIFIABLE on fulltext -> refused by
        # real record_support on both attempts and counted as unrecorded.
        responses["3:1006"] = {
            "verdict": "UNVERIFIABLE",
            "evidence_tags": [],
            "quotes": [],
            "note": "Refusing to read fulltext even though text is seeded.",
        }

        seen_retry_feedback: list[dict[str, object]] = []
        base_adapter = judges.create_judge_adapter(
            "replay", replay_responses=responses
        )

        class _SpyAdapter:
            name = "spy-replay"

            def judge(self, prompt_payload):
                if prompt_payload.get("retry_feedback"):
                    seen_retry_feedback.append(
                        dict(prompt_payload["retry_feedback"])
                    )
                return base_adapter.judge(prompt_payload)

        rep = track_b.run_track_b(
            "scifact_mini",
            slice_spec="full",
            stage="full",
            judge=_SpyAdapter(),
        )

        # Verify retry feedback carried record_support error & invalid_tags.
        self.assertEqual(len(seen_retry_feedback), 2)
        self.assertTrue(seen_retry_feedback[0]["invalid_tags"])
        self.assertIn("full text is available", seen_retry_feedback[1]["error"])

        by_pair = {item["pair_id"]: item for item in rep["items"]}
        self.assertFalse(by_pair["1:1001"]["recorded_first_pass"])
        self.assertTrue(by_pair["1:1001"]["recorded_final"])
        self.assertEqual(by_pair["1:1001"]["attempts"], 2)

        self.assertTrue(by_pair["3:1006"]["unverifiable_refused"])
        self.assertFalse(by_pair["3:1006"]["recorded_final"])
        self.assertEqual(by_pair["3:1006"]["verdict"], "UNRECORDED")

        gnd = rep["metrics"]["entailment"]["grounding"]
        self.assertAlmostEqual(gnd["grounding_first_pass_rate"], 7.0 / 9.0)
        self.assertAlmostEqual(gnd["grounding_final_rate"], 8.0 / 9.0)
        self.assertEqual(gnd["unverifiable_refusal_count"], 1)
        self.assertEqual(rep["telemetry"]["ledger_entries_recorded"], 8)
        self.assertEqual(rep["telemetry"]["judge_calls"], 11)

    def test_mock_judge_adapter_real_engine(self):
        adapter = judges.create_judge_adapter("mock")
        rep = track_b.run_track_b(
            "scifact_mini", slice_spec="full", stage="full", judge=adapter
        )
        gnd = rep["metrics"]["entailment"]["grounding"]
        self.assertAlmostEqual(gnd["grounding_first_pass_rate"], 1.0)
        self.assertAlmostEqual(gnd["grounding_final_rate"], 1.0)
        self.assertEqual(rep["telemetry"]["ledger_entries_recorded"], 9)

    def test_command_judge_adapter_and_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp) / "fake_judge.py"
            script.write_text(
                (
                    "import json, sys\n"
                    "payload = json.load(sys.stdin)\n"
                    "sents = payload.get('sentences', [])\n"
                    "body = [s for s in sents "
                    "if not s['text'].startswith('#')]\n"
                    "tag = body[0]['tag'] if body else [1, 1, 1]\n"
                    "json.dump({\n"
                    "    'verdict': 'SUPPORTS',\n"
                    "    'evidence_tags': [tag],\n"
                    "    'quotes': [],\n"
                    "    'note': 'Command adapter verified sentence tag.',\n"
                    "    'usage': {'input_tokens': 12, 'output_tokens': 8},\n"
                    "}, sys.stdout)\n"
                ),
                encoding="utf-8",
            )
            adapter = judges.create_judge_adapter(
                "command", judge_cmd=[sys.executable, str(script)]
            )
            rep = track_b.run_track_b(
                "scifact_mini",
                slice_spec="smoke",
                size=3,
                stage="full",
                judge=adapter,
            )
            self.assertEqual(rep["metrics"]["n_total"], 3)
            self.assertAlmostEqual(
                rep["metrics"]["entailment"]["grounding"][
                    "grounding_final_rate"
                ],
                1.0,
            )

            # Verify timeout kills process group cleanly and returns error.
            slow_adapter = judges.create_judge_adapter(
                "command",
                judge_cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
                timeout_seconds=0.2,
            )
            resp = slow_adapter.judge({"pair_id": "slow:1"})
            self.assertEqual(resp.verdict, "")
            self.assertIn("timed out", resp.error or "")

    def test_http_adapters_never_leak_api_keys(self):
        fake_secret = "sk-super-secret-do-not-leak-98765"
        url_err = urllib.error.URLError(f"boom with {fake_secret} in msg")
        for kind, env_var in (
            ("openai-compat", "OPENAI_API_KEY"),
            ("anthropic", "ANTHROPIC_API_KEY"),
            ("gemini", "GEMINI_API_KEY"),
        ):
            adapter = judges.create_judge_adapter(kind, model="test-model")
            prov = judges.describe_judge_for_provenance(adapter)
            self.assertNotIn(fake_secret, json.dumps(prov))
            with unittest.mock.patch.dict(os.environ, {env_var: fake_secret}):
                with unittest.mock.patch(
                    "urllib.request.urlopen", side_effect=url_err
                ):
                    resp = adapter.judge(
                        {
                            "pair_id": "1:1001",
                            "claim": "Test claim.",
                            "wrapped_payload": (
                                "<claims>1. Test</claims>"
                                "<cited_paper>[1,2,1] Text.</cited_paper>"
                            ),
                        }
                    )
            self.assertIsNotNone(resp.error)
            self.assertNotIn(fake_secret, resp.error or "")
            self.assertIn("[REDACTED]", resp.error or "")

    def test_cli_list_slice_run_b_and_compare_end_to_end(self):
        with tempfile.TemporaryDirectory() as out_dir:
            buf_list = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_list):
                rc_list = cli.main(["list", "--json"])
            self.assertEqual(rc_list, 0)
            listed = json.loads(buf_list.getvalue())
            ids = {d["id"] for d in listed["datasets"]}
            self.assertIn("scifact_mini", ids)
            self.assertIn("hallmark_v1.2", ids)

            # Test both --dataset flag and positional syntax.
            buf_run1 = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_run1):
                rc_run1 = cli.main(
                    [
                        "run-b",
                        "--dataset",
                        "scifact_mini",
                        "--slice",
                        "full",
                        "--stage",
                        "full",
                        "--judge",
                        "replay",
                        "--replay-file",
                        str(_REPLAY_MINI),
                        "--run-id",
                        "base_b",
                        "--output-dir",
                        out_dir,
                    ]
                )
            self.assertEqual(rc_run1, 0)

            buf_run2 = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_run2):
                rc_run2 = cli.main(
                    [
                        "run-b",
                        "scifact_mini",
                        "--slice",
                        "full",
                        "--stage",
                        "full",
                        "--judge",
                        "mock",
                        "--run-id",
                        "cand_b",
                        "--output-dir",
                        out_dir,
                    ]
                )
            self.assertEqual(rc_run2, 0)

            base_json = str(pathlib.Path(out_dir) / "base_b" / "run.json")
            cand_json = str(pathlib.Path(out_dir) / "cand_b" / "run.json")

            # Identical run passes (exit 0).
            buf_ok = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_ok):
                rc_ok = cli.main(["compare", base_json, base_json])
            self.assertEqual(rc_ok, compare.EXIT_PASS)

            # Mock vs perfect replay regresses on F1 (exit 1).
            buf_reg = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_reg):
                rc_reg = cli.main(["compare", base_json, cand_json])
            self.assertEqual(rc_reg, compare.EXIT_REGRESSION)

            # Mismatched slice exits 2.
            buf_smoke = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_smoke):
                rc_smoke = cli.main(
                    [
                        "run-b",
                        "scifact_mini",
                        "--slice",
                        "smoke",
                        "--size",
                        "3",
                        "--stage",
                        "retrieval",
                        "--run-id",
                        "smoke_b",
                        "--output-dir",
                        out_dir,
                    ]
                )
            self.assertEqual(rc_smoke, 0)
            smoke_json = str(pathlib.Path(out_dir) / "smoke_b" / "run.json")
            buf_inc = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf_inc):
                rc_inc = cli.main(["compare", base_json, smoke_json])
            self.assertEqual(rc_inc, compare.EXIT_INCOMPATIBLE)

            # Verify `python -m benchmarks list` entrypoint via subprocess.
            env = dict(os.environ)
            env["PYTHONPATH"] = _BENCH_PARENT
            proc = subprocess.run(
                [sys.executable, "-m", "benchmarks", "list", "--json"],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("scifact_mini", proc.stdout)


if __name__ == "__main__":
    unittest.main()
