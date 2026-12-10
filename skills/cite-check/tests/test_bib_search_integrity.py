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
"""Offline tests for bibliography search integrity, multi-venue, and NOT_FOUND.

Verifies:
- Multi-venue matching (`venue` + `venues`), `author_list_match` (with
  `reg_truncated`), and `title_word_mismatch` consistently across `_compare`,
  `_search_entry`, and `_match_prefetched_title_entries`.
- OpenAlex prefetch-to-search fallthrough when the BibTeX entry claims a
  published venue while prefetch only sees preprint/empty venues.
- Clean healthy zero-hit multi-registry search -> `NOT_FOUND` strictly when
  both core registries (`crossref` and `openalex`) succeed with zero errors,
  preserving `UNRESOLVED` on any registry error, budget exhaustion, skipped
  search, or titleless entry.
"""

import importlib
import pathlib
import sys
import tempfile
from typing import Any
import unittest
import unittest.mock

_TESTS_DIR = pathlib.Path(__file__).resolve().parent
_MCP_DIR = _TESTS_DIR.parent / "mcp"
for _path in (str(_MCP_DIR), str(_TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

BIBLIOGRAPHY = importlib.import_module("cite_check_engine.bibliography")
BUDGETS = importlib.import_module("cite_check_engine.budgets")
CONFIG = importlib.import_module("cite_check_engine.config")
CREDENTIALS = importlib.import_module("cite_check_engine.credentials")
DISCOVERY = importlib.import_module("cite_check_engine.discovery")
REGISTRY = importlib.import_module("cite_check_engine.registry_clients")
RESOLUTION = importlib.import_module("cite_check_engine.resolution")
TRANSPORT = importlib.import_module("cite_check_engine.transport")


# %%
def _oa_work(
    oa_id: str,
    title: str,
    authors: list[str],
    *,
    year: int = 2021,
    doi: str | None = None,
    primary_venue: str = "",
    location_venues: list[str] | None = None,
) -> dict[str, Any]:
    """Build a minimal OpenAlex work JSON object for offline tests."""
    raw_venues = (
        location_venues
        if location_venues is not None
        else ([primary_venue] if primary_venue else [])
    )
    locations = [{"source": {"display_name": name}} for name in raw_venues]
    return {
        "id": f"https://openalex.org/{oa_id}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "publication_year": year,
        "type": "article",
        "cited_by_count": 50,
        "authorships": [
            {"author": {"display_name": name}} for name in authors
        ],
        "primary_location": (
            {"source": {"display_name": primary_venue}} if primary_venue else {}
        ),
        "locations": locations,
    }


def _cr_work(
    doi: str,
    title: str,
    authors: list[dict[str, str]],
    *,
    year: int = 2021,
    venue: str = "",
) -> dict[str, Any]:
    """Build a minimal Crossref work JSON object for offline tests."""
    return {
        "DOI": doi,
        "title": [title],
        "author": authors,
        "issued": {"date-parts": [[year]]},
        "container-title": [venue] if venue else [],
        "type": "journal-article",
    }


def _arxiv_atom(
    arxiv_id: str,
    title: str,
    authors: list[str],
    *,
    published: str = "2020-10-22T00:00:00Z",
    comment: str = "",
    journal_ref: str = "",
) -> str:
    """Build a minimal arXiv Atom XML response for offline tests."""
    author_xml = "".join(
        f"<author><name>{name}</name></author>" for name in authors
    )
    comment_xml = (
        f"<arxiv:comment>{comment}</arxiv:comment>" if comment else ""
    )
    jref_xml = (
        f"<arxiv:journal_ref>{journal_ref}</arxiv:journal_ref>"
        if journal_ref
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:arxiv="http://arxiv.org/schemas/atom">'
        "<entry>"
        f"<id>http://arxiv.org/abs/{arxiv_id}v1</id>"
        f"<title>{title}</title>"
        f"<published>{published}</published>"
        f"<summary>Abstract for {title}.</summary>"
        f"{author_xml}{comment_xml}{jref_xml}"
        "</entry>"
        "</feed>"
    )


# %%
class TestBibCompareAndSearchMetadata(unittest.TestCase):
    """Check multi-venue, author-list, and title-word-mismatch signals."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        cache_patch = unittest.mock.patch.object(
            CONFIG, "CACHE_DIR", str(self.root / "cache")
        )
        ads_patch = unittest.mock.patch.object(
            CREDENTIALS, "_ads_token", return_value=None
        )
        cache_patch.start()
        ads_patch.start()
        self.addCleanup(cache_patch.stop)
        self.addCleanup(ads_patch.stop)

    def test_compare_uses_multi_venue_and_emits_title_word_mismatch(
        self,
    ) -> None:
        entry = {
            "key": "vit2021",
            "fields": {
                "title": (
                    "An Image is Worth 16x16 Words: "
                    "Transformers for Image Recognition at Scale"
                ),
                "author": "Alexey Dosovitskiy and Lucas Beyer",
                "booktitle": "ICLR",
                "year": "2021",
            },
            "provenance": None,
        }
        pub_published = {
            "id": "arXiv:2010.11929",
            "ids": {"arxiv": "2010.11929"},
            "title": (
                "An Image is Worth 16x16 Words: "
                "Transformers for Image Recognition at Scale"
            ),
            "authors": ["Alexey Dosovitskiy", "Lucas Beyer"],
            "n_authors": 2,
            "year": 2020,
            "venue": "arXiv",
            "venues": ["ICLR 2021", "arXiv"],
        }
        res_ok = BIBLIOGRAPHY._compare(entry, pub_published, "arxiv:2010.11929")
        self.assertEqual(res_ok["status"], "VERIFIED")
        self.assertTrue(res_ok["venue_match"])
        self.assertTrue(res_ok["author_list_match"])
        self.assertFalse(res_ok["title_word_mismatch"]["mismatch"])

        pub_preprint_only = dict(
            pub_published, venue="arXiv", venues=["arXiv"]
        )
        res_preprint = BIBLIOGRAPHY._compare(
            entry, pub_preprint_only, "arxiv:2010.11929"
        )
        self.assertEqual(res_preprint["status"], "VERIFIED")
        self.assertFalse(res_preprint["venue_match"])

        entry_near_miss = {
            "key": "nm2023",
            "fields": {
                "title": (
                    "An Image is Worth 16x16 Words: "
                    "Transformers for Image Synthesis at Scale"
                ),
                "author": "Alexey Dosovitskiy and Lucas Beyer",
                "booktitle": "ICLR",
                "year": "2021",
            },
            "provenance": None,
        }
        res_nm = BIBLIOGRAPHY._compare(
            entry_near_miss, pub_published, "arxiv:2010.11929"
        )
        # Existence status stays VERIFIED; title_word_mismatch flags the diff.
        self.assertEqual(res_nm["status"], "VERIFIED")
        self.assertGreaterEqual(res_nm["title_similarity"], 0.9)
        self.assertTrue(res_nm["title_word_mismatch"]["mismatch"])
        self.assertIn("synthesi", res_nm["title_word_mismatch"]["only_a"])
        self.assertIn("recognition", res_nm["title_word_mismatch"]["only_b"])

    def test_search_entry_populates_author_venue_and_title_word_mismatch(
        self,
    ) -> None:
        bib_entry = {
            "key": "partial2022",
            "fields": {
                "title": (
                    "Contrastive Representation Learning for "
                    "Structured Graph Dynamics"
                ),
                "author": "Jane Doe",
                "booktitle": "Journal of Nonexistent Methods",
                "year": "2022",
            },
            "provenance": None,
        }
        candidate = {
            "id": "doi:10.1234/graph.2022",
            "ids": {"doi": "10.1234/graph.2022"},
            "title": (
                "Contrastive Representation Learning for "
                "Structured Graph Modeling"
            ),
            "authors": ["Jane Doe", "John Smith", "Ada Lovelace"],
            "n_authors": 3,
            "year": 2022,
            "venue": "ICML",
            "venues": ["ICML 2022", "arXiv"],
            "title_similarity": 0.91,
            "first_author_match": True,
            "confidence": "high",
        }
        with unittest.mock.patch.object(
            DISCOVERY,
            "search_citation",
            return_value={"candidates": [candidate]},
        ):
            res = BIBLIOGRAPHY._search_entry(bib_entry)

        self.assertEqual(res["status"], "FOUND")
        self.assertTrue(res["first_author_match"])
        self.assertFalse(res["author_list_match"])
        self.assertFalse(res["venue_match"])
        self.assertTrue(res["title_word_mismatch"]["mismatch"])

        # Medium-confidence PROBABLE path also surfaces all three signals.
        med_candidate = dict(
            candidate,
            confidence="medium",
            title_similarity=0.82,
            authors=["Jane Doe"],
            n_authors=1,
            venue="arXiv",
            venues=["ICML 2022", "arXiv"],
        )
        icml_entry = {
            "key": "med2022",
            "fields": {
                "title": (
                    "Contrastive Representation Learning for "
                    "Structured Graph Modeling"
                ),
                "author": "Jane Doe",
                "booktitle": "ICML",
                "year": "2022",
            },
            "provenance": None,
        }
        with unittest.mock.patch.object(
            DISCOVERY,
            "search_citation",
            return_value={"candidates": [med_candidate]},
        ):
            med = BIBLIOGRAPHY._search_entry(icml_entry)

        self.assertEqual(med["status"], "PROBABLE")
        self.assertTrue(med["author_list_match"])
        self.assertTrue(med["venue_match"])
        self.assertFalse(med["title_word_mismatch"]["mismatch"])

    def test_search_entry_respects_reg_truncated_for_large_author_lists(
        self,
    ) -> None:
        bib_authors = " and ".join(f"Author{i}, First" for i in range(15))
        reg_authors = [f"First Author{i}" for i in range(12)]
        entry = {
            "key": "bigcollab",
            "fields": {
                "title": "Large Collaboration Paper on Precision Cosmology",
                "author": bib_authors,
                "journal": "Physical Review D",
                "year": "2021",
            },
            "provenance": None,
        }
        candidate = {
            "id": "doi:10.1103/PhysRevD.104.012345",
            "ids": {"doi": "10.1103/PhysRevD.104.012345"},
            "title": "Large Collaboration Paper on Precision Cosmology",
            "authors": reg_authors,
            "n_authors": 15,
            "year": 2021,
            "venue": "Phys. Rev. D",
            "venues": ["Physical Review D"],
            "title_similarity": 1.0,
            "first_author_match": True,
            "confidence": "high",
        }
        with unittest.mock.patch.object(
            DISCOVERY,
            "search_citation",
            return_value={"candidates": [candidate]},
        ):
            res = BIBLIOGRAPHY._search_entry(entry)

        self.assertEqual(res["status"], "FOUND")
        self.assertTrue(res["author_list_match"])
        self.assertTrue(res["venue_match"])
        self.assertFalse(res["title_word_mismatch"]["mismatch"])


# %%
class TestPrefetchPreprintFallthrough(unittest.TestCase):
    """Verify OpenAlex title prefetch multi-venue checks and fallthrough."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        cache_patch = unittest.mock.patch.object(
            CONFIG, "CACHE_DIR", str(self.root / "cache")
        )
        ads_patch = unittest.mock.patch.object(
            CREDENTIALS, "_ads_token", return_value=None
        )
        cache_patch.start()
        ads_patch.start()
        self.addCleanup(cache_patch.stop)
        self.addCleanup(ads_patch.stop)

    def test_prefetch_falls_through_on_preprint_only_venue_and_recovers(
        self,
    ) -> None:
        bib = self.root / "prefetch_fallthrough.bib"
        bib.write_text(
            "@inproceedings{vit,\n"
            "  title = {An Image is Worth 16x16 Words},\n"
            "  author = {Alexey Dosovitskiy and Lucas Beyer},\n"
            "  booktitle = {ICLR},\n"
            "  year = {2021}\n"
            "}\n"
            "@inproceedings{preprint_halluc,\n"
            "  title = {Unpublished Preprint Claiming Top Venue},\n"
            "  author = {Jane Doe and John Smith},\n"
            "  booktitle = {WWW},\n"
            "  year = {2021}\n"
            "}\n"
            "@inproceedings{oa_multivenue,\n"
            "  title = {Multi Venue Paper Already Known to OpenAlex},\n"
            "  author = {Ada Lovelace},\n"
            "  booktitle = {NeurIPS},\n"
            "  year = {2021}\n"
            "}\n",
            encoding="utf-8",
        )
        oa_works = [
            _oa_work(
                "W1",
                "An Image is Worth 16x16 Words",
                ["Alexey Dosovitskiy", "Lucas Beyer"],
                year=2020,
                doi="10.48550/arxiv.2010.11929",
                primary_venue="arXiv (Cornell University)",
                location_venues=["arXiv (Cornell University)"],
            ),
            _oa_work(
                "W2",
                "Unpublished Preprint Claiming Top Venue",
                ["Jane Doe", "John Smith"],
                year=2021,
                doi="10.48550/arxiv.2101.11716",
                primary_venue="arXiv (Cornell University)",
                location_venues=["arXiv (Cornell University)"],
            ),
            _oa_work(
                "W3",
                "Multi Venue Paper Already Known to OpenAlex",
                ["Ada Lovelace"],
                year=2021,
                doi="10.1234/neurips.2021.1",
                primary_venue="arXiv (Cornell University)",
                location_venues=[
                    "arXiv (Cornell University)",
                    "Advances in Neural Information Processing Systems 34",
                ],
            ),
        ]
        cr_items = [
            _cr_work(
                "10.1234/neurips.2021.1",
                "Multi Venue Paper Already Known to OpenAlex",
                [{"family": "Lovelace", "given": "Ada"}],
                year=2021,
                venue="Advances in Neural Information Processing Systems",
            )
        ]

        search_calls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "api.openalex.org/works?" in url:
                if "per-page=200" in url:
                    return 200, {"results": oa_works}
                if "An+Image" in url or "An%20Image" in url or "Image" in url:
                    return 200, {"results": [oa_works[0]]}
                return 200, {"results": [oa_works[1]]}
            if "api.crossref.org/works?" in url:
                if "filter=doi:" in url or "filter=doi%3A" in url:
                    return 200, {"message": {"items": cr_items}}
                return 200, {"message": {"items": []}}
            if "inspirehep.net" in url:
                return 200, {"hits": {"hits": []}}
            raise AssertionError(f"Unexpected JSON URL: {url}")

        def fake_http(url: str, **_kw: Any) -> tuple[int, str]:
            if "export.arxiv.org/api/query" in url:
                search_calls.append(url)
                if "Image" in url:
                    return 200, _arxiv_atom(
                        "2010.11929",
                        "An Image is Worth 16x16 Words",
                        ["Alexey Dosovitskiy", "Lucas Beyer"],
                        comment="Published as a conference paper at ICLR 2021",
                    )
                return 200, _arxiv_atom(
                    "2101.11716",
                    "Unpublished Preprint Claiming Top Venue",
                    ["Jane Doe", "John Smith"],
                    comment="12 pages, 4 figures",
                )
            raise AssertionError(f"Unexpected HTTP URL: {url}")

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        by_key = {row["key"]: row for row in report["entries"]}
        # oa_multivenue stayed in prefetch with venue_match=True.
        self.assertEqual(by_key["oa_multivenue"]["status"], "FOUND")
        self.assertTrue(by_key["oa_multivenue"]["venue_match"])
        self.assertTrue(by_key["oa_multivenue"]["author_list_match"])
        self.assertFalse(
            by_key["oa_multivenue"]["title_word_mismatch"]["mismatch"]
        )
        # vit fell through to search and got arXiv comment -> venue_match=True.
        self.assertEqual(by_key["vit"]["status"], "FOUND")
        self.assertTrue(by_key["vit"]["venue_match"])
        self.assertTrue(by_key["vit"]["author_list_match"])
        # preprint_halluc fell through to search and stayed arXiv-only -> False!
        self.assertEqual(by_key["preprint_halluc"]["status"], "FOUND")
        self.assertFalse(by_key["preprint_halluc"]["venue_match"])
        # Only the two preprint-only entries triggered arXiv search.
        self.assertEqual(len(search_calls), 2)

    def test_prefetch_does_not_fall_through_when_published_venue_differs(
        self,
    ) -> None:
        bib = self.root / "wrong_published_venue.bib"
        bib.write_text(
            "@inproceedings{wrongv,\n"
            "  title = {Published Paper With Different Venue},\n"
            "  author = {Ada Lovelace},\n"
            "  booktitle = {ICML},\n"
            "  year = {2022}\n"
            "}\n"
            "@inproceedings{goodv,\n"
            "  title = {Published Paper With Matching Venue},\n"
            "  author = {Alan Turing},\n"
            "  booktitle = {NeurIPS},\n"
            "  year = {2022}\n"
            "}\n",
            encoding="utf-8",
        )
        oa_works = [
            _oa_work(
                "W100",
                "Published Paper With Different Venue",
                ["Ada Lovelace"],
                year=2022,
                primary_venue="NeurIPS",
                location_venues=["NeurIPS"],
            ),
            _oa_work(
                "W101",
                "Published Paper With Matching Venue",
                ["Alan Turing"],
                year=2022,
                primary_venue=(
                    "Advances in Neural Information Processing Systems"
                ),
                location_venues=[
                    "Advances in Neural Information Processing Systems"
                ],
            ),
        ]

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "api.openalex.org/works?" in url:
                return 200, {"results": oa_works}
            raise AssertionError(f"Unexpected call: {url}")

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                DISCOVERY,
                "search_citation",
                side_effect=AssertionError("Should stay in prefetch"),
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        by_key = {row["key"]: row for row in report["entries"]}
        self.assertEqual(by_key["wrongv"]["status"], "FOUND")
        self.assertFalse(by_key["wrongv"]["venue_match"])
        self.assertEqual(by_key["goodv"]["status"], "FOUND")
        self.assertTrue(by_key["goodv"]["venue_match"])


# %%
class TestCleanZeroHitNotFoundContract(unittest.TestCase):
    """Verify clean zero-hit search -> NOT_FOUND and error -> UNRESOLVED."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        cache_patch = unittest.mock.patch.object(
            CONFIG, "CACHE_DIR", str(self.root / "cache")
        )
        ads_patch = unittest.mock.patch.object(
            CREDENTIALS, "_ads_token", return_value=None
        )
        cache_patch.start()
        ads_patch.start()
        self.addCleanup(cache_patch.stop)
        self.addCleanup(ads_patch.stop)

    def _write_single_bib(self, content: str, name: str = "refs.bib") -> str:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return str(path)

    def test_clean_healthy_zero_hit_search_returns_not_found(self) -> None:
        bib = self._write_single_bib(
            "@article{fake2023,\n"
            "  title = {Zorbulon Quasi-Tachyonic Redshift Manifolds},\n"
            "  author = {Blergh, Q.},\n"
            "  journal = {Journal of Imaginary Results},\n"
            "  year = {2023}\n"
            "}\n"
        )
        empty_atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        )

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "api.crossref.org" in url:
                return 200, {"message": {"items": []}}
            if "api.openalex.org" in url:
                return 200, {"results": []}
            if "inspirehep.net" in url:
                return 200, {"hits": {"hits": []}}
            raise AssertionError(f"Unexpected JSON URL: {url}")

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(200, empty_atom)
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(bib, search_unresolved=True)

        row = report["entries"][0]
        self.assertEqual(row["status"], "NOT_FOUND")
        self.assertEqual(row["search_outcome"], "no-match")
        self.assertEqual(row["registries_checked"]["crossref"], "ok")
        self.assertEqual(row["registries_checked"]["openalex"], "ok")
        self.assertEqual(row["registries_checked"]["ads"], "skipped")

    def test_clean_healthy_low_similarity_only_returns_not_found(self) -> None:
        bib = self._write_single_bib(
            "@article{chimeric2024,\n"
            "  title = {Quantum Holographic Avocado Optimizers for Graphs},\n"
            "  author = {Doe, Jane},\n"
            "  year = {2024}\n"
            "}\n"
        )
        unrelated_oa = _oa_work(
            "W999",
            "Classical Thermodynamics of Ideal Gases in Cylinders",
            ["Other, Author"],
            year=1999,
            primary_venue="Physics Reports",
        )
        empty_atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        )

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "api.crossref.org" in url:
                return 200, {"message": {"items": []}}
            if "api.openalex.org/autocomplete/works" in url:
                return 200, {"results": []}
            if "api.openalex.org" in url:
                return 200, {"results": [unrelated_oa]}
            if "inspirehep.net" in url:
                return 200, {"hits": {"hits": []}}
            raise AssertionError(f"Unexpected JSON URL: {url}")

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(200, empty_atom)
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(bib, search_unresolved=True)

        row = report["entries"][0]
        self.assertEqual(row["status"], "NOT_FOUND")
        self.assertEqual(row["search_outcome"], "no-match")

    def test_any_registry_error_preserves_unresolved(self) -> None:
        bib = self._write_single_bib(
            "@article{flaky2024,\n"
            "  title = {Unverified Title During Partial Registry Outage},\n"
            "  author = {Doe, Jane},\n"
            "  year = {2024}\n"
            "}\n"
        )
        empty_atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        )

        for failing in ("crossref", "openalex", "arxiv", "inspire"):
            with self.subTest(failing_registry=failing):

                def fake_get_json(
                    url: str, _fail: str = failing, **_kw: Any
                ) -> tuple[int, dict[str, Any]]:
                    if "api.crossref.org" in url:
                        if _fail == "crossref":
                            return 503, {}
                        return 200, {"message": {"items": []}}
                    if "api.openalex.org" in url:
                        if _fail == "openalex":
                            return 429, {}
                        return 200, {"results": []}
                    if "inspirehep.net" in url:
                        if _fail == "inspire":
                            return 500, {}
                        return 200, {"hits": {"hits": []}}
                    raise AssertionError(f"Unexpected JSON URL: {url}")

                def fake_http(
                    url: str, _fail: str = failing, **_kw: Any
                ) -> tuple[int, str]:
                    if "export.arxiv.org" in url:
                        if _fail == "arxiv":
                            return 429, "Rate limited"
                        return 200, empty_atom
                    raise AssertionError(f"Unexpected HTTP URL: {url}")

                with (
                    unittest.mock.patch.object(
                        TRANSPORT, "_get_json", side_effect=fake_get_json
                    ),
                    unittest.mock.patch.object(
                        TRANSPORT, "_http", side_effect=fake_http
                    ),
                ):
                    report = BIBLIOGRAPHY.verify_bib(
                        bib, search_unresolved=True
                    )

                row = report["entries"][0]
                self.assertEqual(row["status"], "UNRESOLVED")
                self.assertIn(failing, row["registry_errors"])

    def test_budget_exhaustion_preserves_unresolved(self) -> None:
        bib = self._write_single_bib(
            "@article{budget2024,\n"
            "  title = {Title Whose Search Exhausts Budget},\n"
            "  author = {Doe, Jane},\n"
            "  year = {2024}\n"
            "}\n"
        )
        limits = {
            "max_requests": 10,
            "max_searches": 1,
            "max_seconds": 30.0,
            "max_cost_usd": None,
        }
        controller = BUDGETS._RequestBudget(limits, lambda _u: None)
        token = BUDGETS._request_budget.set(controller)
        self.addCleanup(BUDGETS._request_budget.reset, token)
        empty_atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        )
        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", return_value=(200, {"results": []})
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(200, empty_atom)
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(bib, search_unresolved=True)

        row = report["entries"][0]
        self.assertEqual(row["status"], "UNRESOLVED")

    def test_search_skipped_titleless_and_legacy_mock_stay_unresolved(
        self,
    ) -> None:
        bib = self._write_single_bib(
            "@article{noid2024,\n"
            "  title = {No Identifier Skipped Search},\n"
            "  author = {Doe, Jane},\n"
            "  year = {2024}\n"
            "}\n"
            "@article{notitle2024,\n"
            "  author = {Doe, Jane},\n"
            "  journal = {ApJ},\n"
            "  volume = {999},\n"
            "  pages = {1},\n"
            "  year = {2024}\n"
            "}\n"
        )
        # 1. search_unresolved=False -> UNRESOLVED.
        skipped = BIBLIOGRAPHY.verify_bib(bib, search_unresolved=False)
        for row in skipped["entries"]:
            self.assertEqual(row["status"], "UNRESOLVED")

        # 2. Titleless non-match -> UNRESOLVED even with healthy Crossref 200.
        with unittest.mock.patch.object(
            REGISTRY, "crossref_bibliographic_search", return_value=[]
        ):
            titleless_only = BIBLIOGRAPHY.verify_bib(
                bib, keys=["notitle2024"], search_unresolved=True
            )
        self.assertEqual(titleless_only["entries"][0]["status"], "UNRESOLVED")

        # 3. Minimal mock lacking registries_checked -> fail-closed UNRESOLVED.
        with unittest.mock.patch.object(
            DISCOVERY, "search_citation", return_value={"candidates": []}
        ):
            mocked = BIBLIOGRAPHY.verify_bib(
                bib, keys=["noid2024"], search_unresolved=True
            )
        self.assertEqual(mocked["entries"][0]["status"], "UNRESOLVED")


# %%
if __name__ == "__main__":
    unittest.main()
