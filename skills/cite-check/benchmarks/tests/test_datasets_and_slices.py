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
"""Offline unit tests for benchmarks.datasets and benchmarks.slices."""

import dataclasses
import gzip
import hashlib
import io
import json
import os
import pathlib
import random
import sys
import tarfile
import tempfile
import unittest
import unittest.mock

_BENCH_PARENT = str(pathlib.Path(__file__).resolve().parents[2])
if _BENCH_PARENT not in sys.path:
    sys.path.insert(0, _BENCH_PARENT)

from benchmarks import datasets  # noqa: E402 - hyphenated parent dir.
from benchmarks import slices  # noqa: E402 - hyphenated parent dir.


# %%
class _FakeHTTPResponse:
    """Minimal context-managed byte stream mocking urllib.request.urlopen."""

    def __init__(self, payload: bytes):
        self._stream = io.BytesIO(payload)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stream.close()


# %%
class DatasetRegistryAndFixturesTest(unittest.TestCase):
    def test_registry_contains_all_expected_datasets(self):
        expected = {
            "hallmark_v1.2",
            "citeaudit",
            "scifact",
            "scifact_open",
            "healthver",
            "paperaudit_local",
        }
        self.assertEqual(set(datasets.DATASET_REGISTRY), expected)
        for dataset_id, spec in datasets.DATASET_REGISTRY.items():
            self.assertEqual(spec.id, dataset_id)
            self.assertIn(spec.track, {"A", "B"})
            self.assertTrue(spec.license)
            self.assertTrue(spec.citation_arxiv.startswith("arXiv:"))
            if spec.archive_format != "local":
                self.assertTrue(spec.urls)
                for url in spec.urls:
                    self.assertTrue(url.startswith("https://"))

    def test_load_hallmark_mini_fixture(self):
        items = datasets.load_track_a_dataset("hallmark_mini")
        self.assertEqual(len(items), 12)
        valid_items = [it for it in items if not it.is_hallucinated]
        halluc_items = [it for it in items if it.is_hallucinated]
        self.assertEqual(len(valid_items), 4)
        self.assertEqual(len(halluc_items), 8)
        self.assertEqual({it.tier for it in halluc_items}, {1, 2, 3})
        self.assertTrue(all(it.category == "valid" for it in valid_items))
        self.assertEqual(items[0].item_id, "a100000000000001")
        self.assertIn("doi_resolves", items[0].subtests)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            items[0].category = "mutated"  # type: ignore[misc]

    def test_load_citeaudit_mini_fixture_and_splits(self):
        all_items = datasets.load_track_a_dataset("citeaudit_mini")
        real_items = datasets.load_track_a_dataset(
            "citeaudit_mini", split="realworld"
        )
        gen_items = datasets.load_track_a_dataset(
            "citeaudit_mini", split="generated"
        )
        self.assertEqual(len(all_items), 8)
        self.assertEqual(len(real_items), 4)
        self.assertEqual(len(gen_items), 4)
        self.assertEqual(sum(1 for it in all_items if it.is_hallucinated), 4)
        self.assertTrue(all(it.raw_citation for it in all_items))
        self.assertTrue(all(it.tier is None for it in all_items))

    def test_load_scifact_mini_and_replay_fixture_alignment(self):
        items = datasets.load_track_b_dataset("scifact_mini")
        # 8 claims where claim 3 cites two docs (1003 SUPPORT, 1006 NEI) -> 9.
        self.assertEqual(len(items), 9)
        by_pair = {it.pair_id: it for it in items}
        self.assertEqual(by_pair["1:1001"].gold_label, "SUPPORTS")
        self.assertEqual(by_pair["1:1001"].gold_rationales, ((1, 2),))
        self.assertEqual(by_pair["2:1002"].gold_label, "CONTRADICTS")
        self.assertEqual(by_pair["3:1003"].gold_label, "SUPPORTS")
        self.assertEqual(by_pair["3:1006"].gold_label, "UNSUPPORTED")
        self.assertEqual(by_pair["3:1006"].gold_rationales, ())
        self.assertEqual(by_pair["7:1005"].gold_label, "UNSUPPORTED")

        replay_path = datasets.FIXTURES_DIR / "replay_judge_mini.json"
        replay = json.loads(replay_path.read_text(encoding="utf-8"))
        self.assertEqual(replay["schema_version"], 1)
        self.assertEqual(set(replay["responses"]), set(by_pair))
        for pair_id, resp in replay["responses"].items():
            self.assertIn(
                resp["verdict"],
                {
                    "SUPPORTS",
                    "PARTIAL",
                    "UNSUPPORTED",
                    "CONTRADICTS",
                    "UNVERIFIABLE",
                },
            )
            self.assertGreaterEqual(len(resp["note"]), 15)
            item = by_pair[pair_id]
            for quote in resp["quotes"]:
                self.assertIn(quote, item.doc_sentences)

    def test_fixture_cache_status_and_sha256(self):
        for fid in datasets.FIXTURE_DATASET_IDS:
            status = datasets.get_dataset_cache_status(fid)
            self.assertTrue(status["cached"])
            self.assertEqual(len(status["dataset_sha256"]), 64)


# %%
class DatasetLoadersAndStreamingTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = pathlib.Path(self.tmpdir.name)

    def test_load_healthver_jsonl_and_sentence_matching(self):
        hv_path = self.root / "dev.jsonl"
        rows = [
            {
                "claim_id": 10,
                "claim": "Vitamin D reduces ICU stays.",
                "abstract_id": 500,
                "title": "Vitamin D Trial",
                "abstract": [
                    "Background sentence.",
                    "Patients receiving vitamin D had shorter ICU stays.",
                    "No adverse events occurred.",
                ],
                "verdict": "SUPPORTS",
                "evidence": [
                    "Patients receiving vitamin D  had shorter ICU stays."
                ],
            },
            {
                "claim_id": 11,
                "claim": "Antibiotics cure viral influenza.",
                "abstract_id": 501,
                "title": "Flu Review",
                "abstract": [
                    "Influenza is viral.",
                    "Antibiotics show no efficacy against influenza.",
                ],
                "verdict": "REFUTES",
                "evidence": [1],
            },
            {
                "claim_id": 12,
                "claim": "Sleep alters blood type.",
                "abstract_id": 502,
                "title": "Sleep Study",
                "abstract": ["Sleep improves mood."],
                "verdict": "NEUTRAL",
                "evidence": [],
            },
        ]
        hv_path.write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
        )
        items = datasets.load_healthver_jsonl(hv_path, split="val")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].gold_label, "SUPPORTS")
        self.assertEqual(items[0].gold_rationales, ((1,),))
        self.assertEqual(items[1].gold_label, "CONTRADICTS")
        self.assertEqual(items[1].gold_rationales, ((1,),))
        self.assertEqual(items[2].gold_label, "UNSUPPORTED")
        self.assertEqual(items[2].gold_rationales, ())

    def test_load_paperaudit_local_track_a_and_track_b(self):
        shard_dir = self.root / "paperaudit"
        shard_dir.mkdir()
        shard_payload = {
            "errors": [
                {
                    "error_type": "reference_background_fabrication",
                    "section_location": "Related Work",
                    "error_location": "Doe et al. (2024) Fake Paper.",
                    "evidence": [
                        {"block_index": 3, "quote": "No such study exists."}
                    ],
                },
                {
                    "error_type": "claim_distortion",
                    "section_location": "Results",
                    "error_location": "Accuracy doubled across all tasks.",
                    "evidence": [
                        {
                            "block_index": 8,
                            "quote": "Accuracy increased by only 2 percent.",
                        }
                    ],
                },
                {
                    "error_type": "protocol_flaws",
                    "section_location": "Methods",
                    "error_location": "Missing control group.",
                    "evidence": [],
                },
            ]
        }
        (shard_dir / "paper_01.json").write_text(
            json.dumps(shard_payload), encoding="utf-8"
        )

        ref_items = datasets.load_track_a_dataset(
            "paperaudit_local", input_dir=shard_dir
        )
        self.assertEqual(len(ref_items), 1)
        self.assertTrue(ref_items[0].is_hallucinated)
        self.assertEqual(
            ref_items[0].category, "reference_background_fabrication"
        )

        claim_items = datasets.load_track_b_dataset(
            "paperaudit_local", input_dir=shard_dir
        )
        self.assertEqual(len(claim_items), 2)
        labels = {it.gold_fine_label: it.gold_label for it in claim_items}
        self.assertEqual(labels["claim_distortion"], "CONTRADICTS")
        self.assertEqual(
            labels["reference_background_fabrication"], "UNSUPPORTED"
        )

    def test_load_refchecker_export(self):
        export_path = self.root / "refchecker.json"
        export_path.write_text(
            json.dumps(
                {
                    "references": [
                        {"citation": "Fake A (2025).", "verdict": "LIKELY"},
                        {"citation": "Real B (2021).", "verdict": "UNLIKELY"},
                        {"citation": "Maybe C (2022).", "verdict": "UNCERTAIN"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        items = datasets.load_refchecker_export(export_path)
        self.assertEqual(len(items), 2)
        self.assertTrue(items[0].is_hallucinated)
        self.assertFalse(items[1].is_hallucinated)

    def test_scifact_open_streaming_and_byte_index(self):
        corpus_path = self.root / "corpus.jsonl"
        corpus_gz_path = self.root / "corpus.jsonl.gz"
        claims_path = self.root / "claims.jsonl"

        docs = [
            {
                "doc_id": idx,
                "title": f"Paper {idx}",
                "abstract": [f"First sent of {idx}.", f"Second sent of {idx}."],
            }
            for idx in range(1, 51)
        ]
        corpus_text = "\n".join(json.dumps(d) for d in docs) + "\n"
        corpus_path.write_text(corpus_text, encoding="utf-8")
        with gzip.open(corpus_gz_path, "wt", encoding="utf-8") as gz:
            gz.write(corpus_text)

        claims = [
            {
                "id": 900,
                "claim": "Paper 42 second sentence holds.",
                "evidence": {"42": [{"sentences": [1], "label": "SUPPORT"}]},
                "cited_doc_ids": [42, 7],
            }
        ]
        claims_path.write_text(
            "\n".join(json.dumps(c) for c in claims) + "\n", encoding="utf-8"
        )

        index = datasets.build_corpus_byte_index(corpus_path)
        self.assertEqual(len(index), 50)
        doc_42 = datasets.read_corpus_doc_at_offset(corpus_path, index["42"])
        self.assertEqual(doc_42["title"], "Paper 42")

        streamed = datasets.stream_corpus_for_doc_ids(
            corpus_gz_path, {"7", "42"}
        )
        self.assertEqual(set(streamed), {"7", "42"})

        items = datasets.load_scifact_open(corpus_gz_path, claims_path)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].pair_id, "900:42")
        self.assertEqual(items[0].gold_label, "SUPPORTS")
        self.assertEqual(items[1].pair_id, "900:7")
        self.assertEqual(items[1].gold_label, "UNSUPPORTED")


# %%
class SafeFetchAndTarSecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = pathlib.Path(self.tmpdir.name)

    def _make_tar_gz(
        self,
        archive_path: pathlib.Path,
        entries: list[tuple[str, bytes, str]],
    ) -> bytes:
        with tarfile.open(archive_path, "w:gz") as tar:
            for name, data, kind in entries:
                info = tarfile.TarInfo(name=name)
                if kind == "file":
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                elif kind == "symlink":
                    info.type = tarfile.SYMTYPE
                    info.linkname = data.decode("utf-8")
                    tar.addfile(info)
                elif kind == "hardlink":
                    info.type = tarfile.LNKTYPE
                    info.linkname = data.decode("utf-8")
                    tar.addfile(info)
        return archive_path.read_bytes()

    def test_safe_extract_tar_blocks_traversal_and_links(self):
        evil_cases = [
            ("../escape.txt", b"bad", "file"),
            ("/abs/path.txt", b"bad", "file"),
            ("nested/../../escape.txt", b"bad", "file"),
            ("sym_link", b"/etc/passwd", "symlink"),
            ("hard_link", b"other.txt", "hardlink"),
        ]
        for idx, entry in enumerate(evil_cases):
            archive = self.root / f"evil_{idx}.tar.gz"
            self._make_tar_gz(archive, [entry])
            out_dir = self.root / f"out_{idx}"
            with self.assertRaises(ValueError):
                datasets.safe_extract_tar(archive, out_dir)

    def test_fetch_dataset_caches_verifies_and_extracts_without_network(self):
        cache_dir = self.root / "cache"
        tar_path = self.root / "scifact_mock.tar.gz"
        corpus_bytes = (
            datasets.FIXTURES_DIR / "scifact_mini_corpus.jsonl"
        ).read_bytes()
        claims_bytes = (
            datasets.FIXTURES_DIR / "scifact_mini_claims.jsonl"
        ).read_bytes()
        tar_bytes = self._make_tar_gz(
            tar_path,
            [
                ("data/corpus.jsonl", corpus_bytes, "file"),
                ("data/claims_dev.jsonl", claims_bytes, "file"),
            ],
        )

        call_count = 0

        def fake_urlopen(request, timeout=60.0):
            nonlocal call_count
            del request, timeout
            call_count += 1
            return _FakeHTTPResponse(tar_bytes)

        with unittest.mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            first = datasets.fetch_dataset("scifact", cache_dir=cache_dir)
            second = datasets.fetch_dataset("scifact", cache_dir=cache_dir)
            forced = datasets.fetch_dataset(
                "scifact", cache_dir=cache_dir, force=True
            )

        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertFalse(forced["cached"])
        self.assertEqual(call_count, 2)
        self.assertEqual(
            first["files"]["data.tar.gz"],
            hashlib.sha256(tar_bytes).hexdigest(),
        )
        status = datasets.get_dataset_cache_status(
            "scifact", cache_dir=cache_dir
        )
        self.assertTrue(status["cached"])
        loaded = datasets.load_track_b_dataset(
            "scifact", split="dev", cache_dir=cache_dir
        )
        self.assertEqual(len(loaded), 9)

    def test_fetch_local_only_dataset_raises_value_error(self):
        with self.assertRaises(ValueError):
            datasets.fetch_dataset("paperaudit_local", cache_dir=self.root)

    def test_cache_env_override(self):
        custom = self.root / "env_cache"
        with unittest.mock.patch.dict(
            os.environ, {datasets.CACHE_ENV_VAR: str(custom)}
        ):
            self.assertEqual(datasets.default_cache_dir(), custom.resolve())


# %%
class StratifiedSlicesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = pathlib.Path(self.tmpdir.name)

    def test_stratified_sample_is_deterministic_and_covers_strata(self):
        items = datasets.load_track_a_dataset("hallmark_mini")
        rng_state_before = random.getstate()
        sample_a = slices.stratified_sample(
            items, size=8, seed=slices.DEFAULT_SEED
        )
        sample_b = slices.stratified_sample(
            items, size=8, seed=slices.DEFAULT_SEED
        )
        rng_state_after = random.getstate()

        self.assertEqual(rng_state_before, rng_state_after)
        self.assertEqual(sample_a, sample_b)
        self.assertEqual(len(sample_a), 8)
        self.assertTrue(any(not it.is_hallucinated for it in sample_a))
        self.assertTrue(any(it.is_hallucinated for it in sample_a))

    def test_manifest_save_load_validate_and_tamper_detection(self):
        items = datasets.load_track_b_dataset("scifact_mini")
        selected, manifest = slices.select_slice(
            items, "smoke", size=6, seed=slices.DEFAULT_SEED
        )
        self.assertEqual(len(selected), 6)
        self.assertEqual(
            manifest.slice_sha256,
            slices.compute_slice_sha256([it.pair_id for it in selected]),
        )
        self.assertEqual(slices.validate_slice_manifest(manifest, items), [])

        manifest_path = self.root / "scifact_mini_dev_6.json"
        slices.save_slice_manifest(manifest, manifest_path)
        reloaded = slices.load_slice_manifest(manifest_path)
        self.assertEqual(reloaded, manifest)

        reapplied, reloaded_manifest = slices.select_slice(
            items, str(manifest_path)
        )
        self.assertEqual(reapplied, selected)
        self.assertEqual(reloaded_manifest.slice_sha256, manifest.slice_sha256)

        # Tamper with item_ids order -> sha256 verification must fail.
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw["item_ids"] = list(reversed(raw["item_ids"]))
        tampered = self.root / "tampered.json"
        tampered.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(ValueError):
            slices.load_slice_manifest(tampered)

    def test_pinned_manifest_autodiscovery_for_dev_slice(self):
        items = datasets.load_track_a_dataset("hallmark_mini")
        slices_dir = self.root / "slices"
        slices_dir.mkdir()
        pinned_items = [items[0], items[4], items[7], items[10]]
        pinned = slices.build_slice_manifest(
            pinned_items,
            dataset="hallmark_mini",
            split="mini",
            slice_name="dev",
            seed=slices.DEFAULT_SEED,
            total_source_items=len(items),
        )
        slices.save_slice_manifest(
            pinned, slices_dir / "hallmark_mini_dev_4.json"
        )

        selected, manifest = slices.select_slice(
            items, "dev", slices_dir=slices_dir
        )
        self.assertEqual([it.item_id for it in selected], list(pinned.item_ids))
        self.assertEqual(manifest.slice_sha256, pinned.slice_sha256)

    def test_full_slice_and_missing_id_rejection(self):
        items = datasets.load_track_a_dataset("citeaudit_mini")
        full_items, full_manifest = slices.select_slice(items, "full")
        self.assertEqual(len(full_items), 8)
        self.assertEqual(full_manifest.slice_name, "full")

        subset = items[:4]
        with self.assertRaises(ValueError):
            slices.apply_slice_manifest(subset, full_manifest, strict=True)
        lenient = slices.apply_slice_manifest(
            subset, full_manifest, strict=False
        )
        self.assertEqual(len(lenient), 4)


if __name__ == "__main__":
    unittest.main()
