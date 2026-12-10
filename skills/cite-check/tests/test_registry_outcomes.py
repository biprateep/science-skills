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
"""Finding 7: registry failure is distinct from definitive absence."""

import email.message
import importlib
import io
import pathlib
import tempfile
import unittest
import unittest.mock
import urllib.error

import test_evidence

SERVER = test_evidence.SERVER
CONFIG = importlib.import_module("cite_check_engine.config")
BUDGETS = importlib.import_module("cite_check_engine.budgets")
TRANSPORT = importlib.import_module("cite_check_engine.transport")
REGISTRY = importlib.import_module("cite_check_engine.registry_clients")
RESOLUTION = importlib.import_module("cite_check_engine.resolution")
DISCOVERY = importlib.import_module("cite_check_engine.discovery")


# %%
class RegistryOutcomesTest(unittest.TestCase):
    def test_http_failures_and_malformed_responses(self):
        cases = [
            (503, None, "unavailable"),
            (429, None, "rate-limited"),
            (200, {}, "malformed-response"),
        ]
        for status, payload, outcome in cases:
            with (
                unittest.mock.patch.object(
                    SERVER, "_get_json", return_value=(status, payload)
                ),
                unittest.mock.patch.object(
                    SERVER, "_ads_token", return_value=""
                ),
            ):
                result = SERVER.resolve_citation("10.1234/example")
                self.assertTrue(result["lookup_error"])
                self.assertEqual(result["outcome"], outcome)

    def test_definitive_absence(self):
        with (
            unittest.mock.patch.object(
                SERVER, "_get_json", return_value=(404, None)
            ),
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
        ):
            result = SERVER.resolve_citation("10.1234/example")
            self.assertEqual(result["outcome"], "not-found")
            self.assertNotIn("lookup_error", result)

    def test_fallback_succeeds_after_primary_outage(self):
        record = SERVER._record(
            registry="datacite", doi="10.1234/example", title="Example"
        )
        with (
            unittest.mock.patch.object(
                SERVER, "_crossref_work", side_effect=RuntimeError("down")
            ),
            unittest.mock.patch.object(
                SERVER, "_datacite_doi", return_value=record
            ),
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            self.assertTrue(
                SERVER.resolve_citation("10.1234/example")["resolved"]
            )

    def test_outage_does_not_accuse_bibliography_of_fabrication(self):
        with tempfile.TemporaryDirectory() as directory:
            bib = pathlib.Path(directory) / "references.bib"
            bib.write_text("@article{k,doi={10.1234/example},title={Example}}")
            with (
                unittest.mock.patch.object(
                    SERVER, "_get_json", return_value=(503, None)
                ),
                unittest.mock.patch.object(
                    SERVER, "_ads_token", return_value=""
                ),
            ):
                report = SERVER.verify_bib(str(bib), search_unresolved=False)
            self.assertEqual(report["entries"][0]["status"], "UNRESOLVED")

    def test_arxiv_errors_are_not_empty_successful_feeds(self):
        for status, body in [(503, "down"), (200, "<html>wrong</html>")]:
            with (
                unittest.mock.patch.object(
                    SERVER, "_http", return_value=(status, body)
                ),
                unittest.mock.patch.object(
                    SERVER, "_ads_token", return_value=""
                ),
            ):
                self.assertTrue(
                    SERVER.resolve_citation("1706.03762")["lookup_error"]
                )

    def test_nested_crossref_payloads_are_typed_failures(self):
        payloads = (
            {"DOI": "10.1234/example", "title": 1},
            {"DOI": "10.1234/example", "title": "not an array"},
            {"DOI": "10.1234/example", "title": ["Example"], "author": ["bad"]},
            {
                "DOI": "10.1234/example",
                "title": ["Example"],
                "issued": {"date-parts": [["invalid"]]},
            },
            {"DOI": 123, "title": ["Example"]},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                with unittest.mock.patch.object(
                    SERVER,
                    "_get_json",
                    return_value=(200, {"message": payload}),
                ):
                    with self.assertRaises(
                        SERVER.RegistryLookupError
                    ) as raised:
                        SERVER._crossref_work("10.1234/example")
                self.assertEqual(raised.exception.outcome, "malformed-response")

    def test_nested_datacite_payloads_are_typed_failures(self):
        cases = (
            {"titles": ["wrong"]},
            {"creators": ["wrong"]},
            {"descriptions": ["wrong"]},
            {"titles": "wrong"},
            {"doi": 123},
            {"types": []},
            {"types": {"resourceTypeGeneral": []}},
            {"publicationYear": {"bad": 2026}},
        )
        for fields in cases:
            attributes = {
                "doi": "10.1234/example",
                "titles": [{"title": "Example"}],
            }
            attributes.update(fields)
            payload = {"data": {"attributes": attributes}}
            with self.subTest(fields=fields):
                with unittest.mock.patch.object(
                    SERVER, "_get_json", return_value=(200, payload)
                ):
                    with self.assertRaises(
                        SERVER.RegistryLookupError
                    ) as raised:
                        SERVER._datacite_doi("10.1234/example")
                self.assertEqual(raised.exception.outcome, "malformed-response")

    def test_malformed_arxiv_entries_are_not_absence_or_crashes(self):
        entries = (
            "<id>http://arxiv.org/abs/1706.03762v1</id>",
            "<id>invalid</id><title>Example</title>",
            "<id>http://arxiv.org/abs/not-an-id</id><title>Example</title>",
            "<id>http://arxiv.org/abs/1706.03762v1</id><title>Error</title>",
        )
        for entry in entries:
            body = (
                '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                + entry
                + "</entry></feed>"
            )
            with self.subTest(entry=entry):
                with (
                    unittest.mock.patch.object(
                        SERVER, "_http", return_value=(200, body)
                    ),
                    unittest.mock.patch.object(
                        SERVER, "_ads_token", return_value=""
                    ),
                ):
                    result = SERVER.resolve_citation("1706.03762")
                self.assertTrue(result["lookup_error"])
                self.assertEqual(result["outcome"], "malformed-response")

    def test_valid_empty_arxiv_feed_is_definitive_absence(self):
        body = '<feed xmlns="http://www.w3.org/2005/Atom" />'
        with (
            unittest.mock.patch.object(
                SERVER, "_http", return_value=(200, body)
            ),
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
        ):
            result = SERVER.resolve_citation("1706.03762")
        self.assertEqual(result["outcome"], "not-found")
        self.assertNotIn("lookup_error", result)

    def test_secondary_registry_survives_malformed_primary(self):
        def response(url):
            if "crossref" in url:
                return 200, {"message": {"DOI": "10.1234/example", "title": 1}}
            return 200, {
                "data": {
                    "attributes": {
                        "doi": "10.1234/example",
                        "titles": [{"title": "Example"}],
                    }
                }
            }

        with (
            unittest.mock.patch.object(
                SERVER, "_get_json", side_effect=response
            ),
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            self.assertTrue(
                SERVER.resolve_citation("10.1234/example")["resolved"]
            )


# %%
class SearchOutcomeHonestyTest(unittest.TestCase):
    """Search adapters raise RegistryLookupError on non-200/malformed data."""

    def test_core_search_adapters_raise_on_http_and_malformed_errors(self):
        adapters = (
            ("crossref", REGISTRY._crossref_search),
            ("openalex", REGISTRY._openalex_search),
            ("inspire", REGISTRY._inspire_search),
        )
        cases = (
            (429, None, "rate-limited"),
            (503, None, "unavailable"),
            (404, None, "unavailable"),
            (401, None, "authentication-required"),
            (200, None, "malformed-response"),
            (200, {}, "malformed-response"),
        )
        for name, fn in adapters:
            for status, payload, expected in cases:
                with self.subTest(registry=name, status=status, body=payload):
                    with unittest.mock.patch.object(
                        TRANSPORT, "_get_json", return_value=(status, payload)
                    ):
                        with self.assertRaises(
                            REGISTRY.RegistryLookupError
                        ) as raised:
                            fn(title="Example paper title")
                    self.assertEqual(raised.exception.outcome, expected)

    def test_core_search_adapters_return_empty_on_valid_http_200(self):
        empty_payloads = (
            ("crossref", REGISTRY._crossref_search, {"message": {"items": []}}),
            ("openalex", REGISTRY._openalex_search, {"results": []}),
            ("inspire", REGISTRY._inspire_search, {"hits": {"hits": []}}),
        )
        for name, fn, payload in empty_payloads:
            with self.subTest(registry=name):
                with unittest.mock.patch.object(
                    TRANSPORT, "_get_json", return_value=(200, payload)
                ):
                    self.assertEqual(fn(title="Nonexistent Work"), [])

    def test_search_citation_reports_per_registry_ok_error_and_skipped(self):
        empty_atom = '<feed xmlns="http://www.w3.org/2005/Atom" />'

        def fake_get_json(url, **_kw):
            if "api.crossref.org" in url:
                return 200, {"message": {"items": []}}
            if "api.openalex.org" in url:
                return 200, {"results": []}
            if "inspirehep.net" in url:
                return 200, {"hits": {"hits": []}}
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(200, empty_atom)
            ),
        ):
            clean = DISCOVERY.search_citation(title="Clean Zero Hit Title")
        self.assertEqual(clean["candidates"], [])
        self.assertEqual(clean["errors"], {})
        self.assertEqual(clean["registry_errors"], {})
        self.assertEqual(
            clean["registries_checked"],
            {
                "ads": "skipped",
                "arxiv": "ok",
                "crossref": "ok",
                "openalex": "ok",
                "inspire": "ok",
            },
        )

    def test_search_citation_records_core_registry_failures_distinctly(self):
        empty_atom = '<feed xmlns="http://www.w3.org/2005/Atom" />'

        def fake_get_json(url, **_kw):
            if "api.crossref.org" in url:
                return 503, None
            if "api.openalex.org" in url:
                return 429, None
            if "inspirehep.net" in url:
                return 200, {"hits": {"hits": []}}
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(200, empty_atom)
            ),
        ):
            failed = DISCOVERY.search_citation(title="Failing Core Registries")
        self.assertEqual(failed["registries_checked"]["crossref"], "error")
        self.assertEqual(failed["registries_checked"]["openalex"], "error")
        self.assertEqual(failed["registries_checked"]["inspire"], "ok")
        self.assertEqual(failed["registries_checked"]["arxiv"], "ok")
        self.assertEqual(failed["registries_checked"]["ads"], "skipped")
        self.assertEqual(
            failed["registry_errors"]["crossref"]["outcome"], "unavailable"
        )
        self.assertEqual(
            failed["registry_errors"]["openalex"]["outcome"], "rate-limited"
        )
        self.assertIn("crossref", failed["errors"])
        self.assertIn("openalex", failed["errors"])


# %%
class TransportCooldownTest(unittest.TestCase):
    """Cross-thread 429 cooldown respects host interval and monotonic time."""

    def test_retry_delay_honors_host_minimum_interval(self):
        self.assertEqual(
            TRANSPORT._retry_delay(None, 1, host="export.arxiv.org"), 3.0
        )
        self.assertEqual(
            TRANSPORT._retry_delay("1", 1, host="export.arxiv.org"), 3.0
        )
        self.assertEqual(
            TRANSPORT._retry_delay("7", 1, host="export.arxiv.org"), 7.0
        )
        self.assertEqual(
            TRANSPORT._retry_delay(None, 1, host="api.crossref.org"), 2.0
        )

    def test_429_sets_monotonic_cooldown_for_subsequent_requests(self):
        clock = [100.0]
        sleeps: list[float] = []

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        headers = email.message.Message()
        headers["Retry-After"] = "5"
        opener = unittest.mock.Mock()
        opener.open.side_effect = urllib.error.HTTPError(
            "https://export.arxiv.org/api/query?id_list=2602.12123",
            429,
            "Too Many Requests",
            headers,
            io.BytesIO(b"rate limited"),
        )
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            unittest.mock.patch.object(CONFIG, "CACHE_DIR", tmpdir),
            unittest.mock.patch.object(CONFIG, "_host_last", {}),
            unittest.mock.patch.object(
                TRANSPORT.time, "monotonic", side_effect=lambda: clock[0]
            ),
            unittest.mock.patch.object(
                BUDGETS, "_budget_sleep", side_effect=fake_sleep
            ),
            unittest.mock.patch.object(
                TRANSPORT.urllib.request, "build_opener", return_value=opener
            ),
        ):
            status, _ = TRANSPORT._http_request(
                "https://export.arxiv.org/api/query?id_list=2602.12123",
                cache=False,
                retries=1,
            )
            self.assertEqual(status, 429)
            # _host_last must advance to 100.0 + 5.0 - 3.0 = 102.0 so another
            # thread calling _throttle at t=100.5 sleeps 4.5s until t=105.0.
            self.assertEqual(CONFIG._host_last["export.arxiv.org"], 102.0)
            clock[0] = 100.5
            TRANSPORT._throttle("export.arxiv.org")
            self.assertEqual(sleeps, [4.5])
            self.assertEqual(clock[0], 105.0)
            self.assertEqual(CONFIG._host_last["export.arxiv.org"], 105.0)


# %%
class MultiVenueAndArxivFallbackTest(unittest.TestCase):
    """Multi-venue extraction, arXiv fallback, and venue-only enrichment."""

    def test_openalex_extracts_venues_and_prefers_published_over_preprint(self):
        work = {
            "id": "https://openalex.org/W12345",
            "display_name": "Vision Transformer Study",
            "publication_year": 2021,
            "ids": {"doi": "https://doi.org/10.48550/arxiv.2010.11929"},
            "primary_location": {
                "source": {
                    "display_name": "arXiv (Cornell University)",
                    "type": "repository",
                },
                "landing_page_url": "https://arxiv.org/abs/2010.11929",
            },
            "locations": [
                {
                    "source": {
                        "display_name": "arXiv (Cornell University)",
                        "type": "repository",
                    }
                },
                {
                    "source": {
                        "display_name": (
                            "International Conference on Learning "
                            "Representations"
                        ),
                        "type": "conference",
                    },
                    "is_published": True,
                },
            ],
            "authorships": [{"author": {"display_name": "Alex Dosovitskiy"}}],
        }
        rec = REGISTRY._oa_record(work)
        self.assertEqual(
            rec["venue"],
            "International Conference on Learning Representations",
        )
        self.assertEqual(
            rec["venues"],
            [
                "International Conference on Learning Representations",
                "arXiv (Cornell University)",
            ],
        )
        self.assertEqual(rec["arxiv"], "2010.11929")
        self.assertIsNone(rec["doi"])

    def test_arxiv_comment_parses_acceptance_and_rejects_preprint_noise(self):
        def atom(comment: str, journal_ref: str = "") -> str:
            jref = (
                f"<arxiv:journal_ref>{journal_ref}</arxiv:journal_ref>"
                if journal_ref
                else ""
            )
            return (
                '<feed xmlns="http://www.w3.org/2005/Atom" '
                'xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>'
                "<id>http://arxiv.org/abs/2010.11929v2</id>"
                "<title>Test Paper</title>"
                "<author><name>Jane Doe</name></author>"
                "<published>2020-10-22T00:00:00Z</published>"
                f"<arxiv:comment>{comment}</arxiv:comment>{jref}"
                "</entry></feed>"
            )

        positives = (
            ("Published as a conference paper at ICLR 2021", "ICLR 2021"),
            (
                "Accepted at NeurIPS 2021 (Spotlight). Code at https://ex.org",
                "NeurIPS 2021",
            ),
            ("CVPR 2022, 12 pages, 4 figures", "CVPR 2022"),
            (
                "To appear in Proceedings of ICML 2023",
                "Proceedings of ICML 2023",
            ),
            (
                "Accepted for publication in Nature Machine Intelligence",
                "Nature Machine Intelligence",
            ),
        )
        for comment, expected in positives:
            with self.subTest(comment=comment):
                rec = REGISTRY._arxiv_parse(atom(comment))[0]
                self.assertIn(expected, rec["venues"])
                self.assertIn("arXiv", rec["venues"])

        negatives = (
            "Submitted to ICLR 2026",
            "Preprint. Under review at NeurIPS 2025.",
            "Accepted at ICLR 2021 Workshop on Robust ML",
            "12 pages, 5 figures, 3 tables",
            "Withdrawn from ICML 2022",
        )
        for comment in negatives:
            with self.subTest(comment=comment):
                rec = REGISTRY._arxiv_parse(atom(comment))[0]
                self.assertEqual(rec["venues"], ["arXiv"])
                self.assertEqual(rec["venue"], "arXiv")

    def test_merge_records_merges_venues_and_prefers_published(self):
        arxiv_rec = REGISTRY._record(
            registry="arxiv",
            arxiv="2105.05233",
            title="Diffusion Study",
            venue="arXiv",
            venues=["arXiv"],
        )
        oa_rec = REGISTRY._record(
            registry="openalex",
            arxiv="2105.05233",
            title="Diffusion Study",
            venue="Advances in Neural Information Processing Systems",
            venues=[
                "Advances in Neural Information Processing Systems",
                "arXiv (Cornell University)",
            ],
        )
        merged = RESOLUTION._merge_records(arxiv_rec, oa_rec)
        self.assertEqual(
            merged["venue"], "Advances in Neural Information Processing Systems"
        )
        self.assertEqual(
            merged["venues"],
            [
                "Advances in Neural Information Processing Systems",
                "arXiv",
                "arXiv (Cornell University)",
            ],
        )
        pub = RESOLUTION._public(merged, "arXiv:2105.05233", "arxiv")
        self.assertEqual(pub["venues"], merged["venues"])

        plain = REGISTRY._record(
            registry="crossref", doi="10.1234/plain", title="Plain"
        )
        self.assertNotIn(
            "venues", RESOLUTION._public(plain, "doi:10.1234/plain", "doi")
        )

    def test_unversioned_arxiv_429_falls_back_to_datacite_and_openalex(self):
        dc_rec = REGISTRY._record(
            registry="datacite",
            doi="10.48550/arXiv.2602.12123",
            title="Recent Preprint",
            authors=["Doe, Jane"],
            year=2026,
            venue="arXiv",
        )
        oa_rec = REGISTRY._record(
            registry="openalex",
            arxiv="2105.05233",
            title="Published Study",
            authors=["Dhariwal, Prafulla"],
            year=2021,
            venue="NeurIPS",
            venues=["NeurIPS", "arXiv (Cornell University)"],
        )
        err = REGISTRY.RegistryLookupError("arxiv", "rate-limited", 429)
        with (
            unittest.mock.patch.object(
                REGISTRY, "_arxiv_lookup", side_effect=err
            ),
            unittest.mock.patch.object(
                REGISTRY,
                "openalex_prefetch_arxiv",
                return_value={"2105.05233": oa_rec},
            ),
            unittest.mock.patch.object(
                REGISTRY, "_datacite_doi", return_value=dc_rec
            ) as dc_mock,
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            batch = SERVER.resolve_citation(
                ["10.48550/arXiv.2602.12123", "arXiv:2105.05233"]
            )
        self.assertTrue(batch["resolved"], batch)
        r_dc, r_oa = batch["results"]
        self.assertEqual(r_dc["id"], "arXiv:2602.12123")
        self.assertEqual(r_dc["title"], "Recent Preprint")
        self.assertEqual(r_oa["id"], "arXiv:2105.05233")
        self.assertEqual(r_oa["venue"], "NeurIPS")
        self.assertEqual(
            r_oa["venues"], ["NeurIPS", "arXiv (Cornell University)"]
        )
        dc_mock.assert_called_once_with("10.48550/arXiv.2602.12123")

    def test_versioned_arxiv_never_uses_429_fallback(self):
        oa_rec = REGISTRY._record(
            registry="openalex",
            arxiv="1706.03762",
            title="Latest Version",
            year=2017,
            venue="NeurIPS",
        )
        err = REGISTRY.RegistryLookupError("arxiv", "rate-limited", 429)
        with (
            unittest.mock.patch.object(
                REGISTRY, "_arxiv_lookup", side_effect=err
            ),
            unittest.mock.patch.object(
                REGISTRY,
                "openalex_prefetch_arxiv",
                return_value={"1706.03762": oa_rec},
            ) as oa_mock,
            unittest.mock.patch.object(
                REGISTRY, "_datacite_doi", return_value=oa_rec
            ) as dc_mock,
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            pinned = SERVER.resolve_citation("1706.03762v1")
            self.assertFalse(pinned["resolved"])
            self.assertTrue(pinned["lookup_error"])
            self.assertEqual(pinned["outcome"], "rate-limited")
            oa_mock.assert_not_called()
            dc_mock.assert_not_called()

            mixed = SERVER.resolve_citation(["1706.03762", "1706.03762v1"])
            unpinned_res, pinned_res = mixed["results"]
            self.assertTrue(unpinned_res["resolved"])
            self.assertFalse(pinned_res["resolved"])
            self.assertTrue(pinned_res["lookup_error"])

    def test_arxiv_429_preserves_lookup_error_when_fallbacks_miss(self):
        err = REGISTRY.RegistryLookupError("arxiv", "rate-limited", 429)
        with (
            unittest.mock.patch.object(
                REGISTRY, "_arxiv_lookup", side_effect=err
            ),
            unittest.mock.patch.object(
                REGISTRY, "openalex_prefetch_arxiv", return_value={}
            ),
            unittest.mock.patch.object(
                REGISTRY, "_datacite_doi", return_value=None
            ),
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
        ):
            res = SERVER.resolve_citation("2602.12123")
        self.assertFalse(res["resolved"])
        self.assertTrue(res["lookup_error"])
        self.assertEqual(res["outcome"], "rate-limited")

    def test_unversioned_arxiv_enriches_venues_without_mutating_identity(self):
        arxiv_rec = REGISTRY._record(
            registry="arxiv",
            arxiv="2105.05233",
            title="Diffusion Models Beat GANs on Image Synthesis",
            authors=["Prafulla Dhariwal", "Alex Nichol"],
            year=2021,
            venue="arXiv",
            venues=["arXiv"],
        )
        oa_hit = REGISTRY._record(
            registry="openalex",
            arxiv="2105.05233",
            doi="10.9999/should-not-overwrite",
            title="Different Title",
            authors=["Other Author"],
            year=2022,
            venue="Advances in Neural Information Processing Systems",
            venues=[
                "Advances in Neural Information Processing Systems",
                "arXiv (Cornell University)",
            ],
        )
        with (
            unittest.mock.patch.object(
                REGISTRY,
                "_arxiv_lookup",
                return_value={"2105.05233": arxiv_rec},
            ),
            unittest.mock.patch.object(
                REGISTRY,
                "openalex_prefetch_arxiv",
                return_value={"2105.05233": oa_hit},
            ) as oa_mock,
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            res = SERVER.resolve_citation("arXiv:2105.05233")
        oa_mock.assert_called_once_with(["2105.05233"])
        self.assertTrue(res["resolved"])
        self.assertEqual(res["id"], "arXiv:2105.05233")
        self.assertNotIn("doi", res["ids"])
        self.assertEqual(res["year"], 2021)
        self.assertEqual(
            res["title"], "Diffusion Models Beat GANs on Image Synthesis"
        )
        self.assertEqual(
            res["venue"], "Advances in Neural Information Processing Systems"
        )
        self.assertIn(
            "Advances in Neural Information Processing Systems", res["venues"]
        )
        self.assertIn("arXiv", res["venues"])

    def test_enrichment_skipped_when_arxiv_record_has_published_venue(self):
        arxiv_rec = REGISTRY._record(
            registry="arxiv",
            arxiv="2010.11929",
            title="An Image is Worth 16x16 Words",
            year=2020,
            venue="arXiv",
            venues=["ICLR 2021", "arXiv"],
        )
        with (
            unittest.mock.patch.object(
                REGISTRY,
                "_arxiv_lookup",
                return_value={"2010.11929": arxiv_rec},
            ),
            unittest.mock.patch.object(
                REGISTRY, "openalex_prefetch_arxiv"
            ) as oa_mock,
            unittest.mock.patch.object(SERVER, "_ads_token", return_value=""),
            unittest.mock.patch.object(SERVER, "_record_cache_put"),
            unittest.mock.patch.object(SERVER, "_alias_put"),
        ):
            res = SERVER.resolve_citation("arXiv:2010.11929")
        oa_mock.assert_not_called()
        self.assertEqual(res["venues"], ["ICLR 2021", "arXiv"])

    def test_openalex_prefetch_arxiv_batches_arxiv_dois_and_keys_by_id(self):
        work = {
            "id": "https://openalex.org/W9999",
            "display_name": "Batched arXiv Work",
            "publication_year": 2021,
            "ids": {"doi": "https://doi.org/10.48550/arxiv.2105.05233"},
            "primary_location": {
                "source": {
                    "display_name": "arXiv (Cornell University)",
                    "type": "repository",
                }
            },
            "locations": [
                {
                    "source": {"display_name": "NeurIPS", "type": "conference"},
                    "is_published": True,
                }
            ],
            "authorships": [{"author": {"display_name": "Prafulla Dhariwal"}}],
        }
        with unittest.mock.patch.object(
            TRANSPORT,
            "_get_json",
            return_value=(200, {"results": [work]}),
        ) as req:
            found = REGISTRY.openalex_prefetch_arxiv(
                ["arXiv:2105.05233", "10.48550/arXiv.2105.05233"]
            )
        req.assert_called_once()
        self.assertIn("10.48550%2Farxiv.2105.05233", req.call_args.args[0])
        self.assertIn("2105.05233", found)
        self.assertEqual(found["2105.05233"]["venue"], "NeurIPS")
        self.assertEqual(
            found["2105.05233"]["venues"],
            ["NeurIPS", "arXiv (Cornell University)"],
        )

    def test_host_429_circuit_breaker_fast_fails_and_recovers(self) -> None:
        """Repeated 429 exhaustions open a host circuit and clear on 200."""
        host = "circuit-test.example.org"
        url = f"https://{host}/works?q=test"
        calls = {"count": 0, "mode": "429"}

        class _FakeResp:
            status = 200

            def __init__(self) -> None:
                self._buf = io.BytesIO(b'{"ok": true}')

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, n: int = -1) -> bytes:
                return self._buf.read(n)

        def _fake_open(req, timeout=30):
            calls["count"] += 1
            if calls["mode"] == "429":
                raise urllib.error.HTTPError(
                    req.full_url, 429, "Too Many Requests", {}, None
                )
            return _FakeResp()

        with (
            unittest.mock.patch.object(
                CONFIG, "_HOST_429_CIRCUIT_THRESHOLD", 2
            ),
            unittest.mock.patch.object(
                CONFIG, "_HOST_429_CIRCUIT_OPEN_SECONDS", 60.0
            ),
            unittest.mock.patch.object(TRANSPORT, "_throttle", lambda _h: None),
            unittest.mock.patch.object(
                BUDGETS, "_budget_sleep", lambda _d: None
            ),
            unittest.mock.patch.object(TRANSPORT, "_budget_open", _fake_open),
        ):
            try:
                TRANSPORT._record_host_success(host)
                st1, _ = TRANSPORT._http_request(url, cache=False, retries=1)
                st2, _ = TRANSPORT._http_request(url, cache=False, retries=1)
                self.assertEqual((st1, st2), (429, 429))
                self.assertEqual(calls["count"], 2)
                self.assertTrue(TRANSPORT._host_circuit_open(host))

                # Circuit open: fast-fails with zero network call.
                st3, body3 = TRANSPORT._http_request(
                    url, cache=False, retries=3
                )
                self.assertEqual((st3, body3), (429, ""))
                self.assertEqual(calls["count"], 2)

                # Half-open probe after window expires: 1 attempt on 429,
                # resets cleanly on 200.
                CONFIG._host_circuit_until[host] = 0.0
                calls["mode"] = "200"
                st4, body4 = TRANSPORT._http_request(
                    url, cache=False, retries=3
                )
                self.assertEqual(st4, 200)
                self.assertIn("ok", body4)
                self.assertEqual(calls["count"], 3)
                self.assertFalse(TRANSPORT._host_circuit_open(host))
                self.assertFalse(TRANSPORT._host_is_half_open(host))
            finally:
                TRANSPORT._record_host_success(host)


# %%
if __name__ == "__main__":
    unittest.main()
