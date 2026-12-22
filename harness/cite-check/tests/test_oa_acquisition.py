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
# # Offline Unit Tests for OA Acquisition, PDF Cleaning, and `pdf_dir` Ingestion
#
# Thorough mocked tests covering `pdf_cleaning.py` and the expanded OA cascade
# in `acquisition.py` without making any live network requests.

# %% Imports
import email.message
import hashlib
import importlib
import io
import json
import os
import pathlib
import tempfile
from typing import Any
import unittest
import unittest.mock
import urllib.error

import test_evidence

SERVER = test_evidence.SERVER
ACQUISITION = importlib.import_module("cite_check_engine.acquisition")
CONFIG = importlib.import_module("cite_check_engine.config")
MANUSCRIPTS = importlib.import_module("cite_check_engine.manuscripts")
PDF_CLEANING = importlib.import_module("cite_check_engine.pdf_cleaning")
PERSISTENCE = importlib.import_module("cite_check_engine.persistence")
TRANSPORT = importlib.import_module("cite_check_engine.transport")

# %% [markdown]
# ## Shared Fixtures
#
# Reusable synthetic full-text body (> 2,000 characters), JATS XML, GROBID TEI
# XML, and fake streaming HTTP response helpers.

# %% Fixture builders
LONG_BODY = (
    "We investigate the thermal stability of calibrated reference detectors "
    "across thirty independent measurement campaigns under controlled ambient "
    "conditions. Each campaign records synchronized photon counts alongside "
    "baseline dark-current drift and reports full uncertainty intervals. "
) * 12

FAKE_PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"


class _HeaderResponse(io.BytesIO):
    """Offline HTTP response stub with configurable status and headers."""

    def __init__(
        self,
        payload: bytes,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(payload)
        self.status = status
        self.headers = email.message.Message()
        self.headers["Content-Length"] = str(len(payload))
        for key, value in (headers or {}).items():
            self.headers[key] = value

    def read1(self, size: int = -1) -> bytes:
        return self.read(size)


def _extracted_pages(pages: list[str]) -> dict[str, Any]:
    """Return a valid bounded-extractor dict for mocked PDF worker tests."""
    return {
        "pages": [
            {"page": index, "text": text}
            for index, text in enumerate(pages, 1)
        ],
        "extractor": {
            "name": "pypdf",
            "version": "5.0.0",
            "policy": "manuscript-input-v1",
            "options": {"strict": True, "mode": "plain"},
        },
    }


def _sample_jats_xml() -> str:
    """Build a realistic PMC OA JATS XML document with sections and refs."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
        "<front><article-meta>"
        "<title-group><article-title>Detector Calibration Under Drift"
        "</article-title></title-group>"
        '<abstract abstract-type="graphical"><p>Graphical summary</p>'
        "</abstract>"
        "<abstract>"
        "<sec><title>Background</title>"
        "<p>Controlled calibration lowers systematic uncertainty.</p></sec>"
        "<sec><title>Results</title>"
        "<p>Sensitivity improved by twelve percent across trials.</p></sec>"
        "</abstract>"
        "</article-meta></front>"
        "<body>"
        "<sec><title>Introduction</title>"
        f"<p>{LONG_BODY}</p>"
        "<sec><title>Calibration Setup</title>"
        "<p>Two independent optical paths were sampled concurrently.</p>"
        "<list><list-item><p>Path A measured reference flux.</p></list-item>"
        "<list-item><p>Path B tracked ambient temperature.</p></list-item>"
        "</list>"
        "</sec>"
        "</sec>"
        "</body>"
        "<back><ref-list><title>References</title>"
        "<ref id='r1'><mixed-citation>Should be excluded from body prose."
        "</mixed-citation></ref>"
        "</ref-list></back>"
        "</article>"
    )


def _sample_grobid_xml() -> str:
    """Build a realistic OpenAlex GROBID TEI XML document."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<TEI xmlns="http://www.tei-c.org/ns/1.0">'
        "<teiHeader><fileDesc><titleStmt>"
        '<title level="a" type="main">GROBID Calibration Study</title>'
        "</titleStmt></fileDesc>"
        "<profileDesc><abstract><p>Abstract summary from GROBID XML.</p>"
        "</abstract></profileDesc></teiHeader>"
        "<text><body>"
        "<div><head>1. Methods</head>"
        f"<p>{LONG_BODY}</p>"
        "</div>"
        "</body>"
        "<back><listBibl><biblStruct>Excluded citation</biblStruct>"
        "</listBibl></back></text></TEI>"
    )


# %% [markdown]
# ## Tests for `pdf_cleaning.py`
#
# Verify cover-page removal, statistical running headers/footers, draft line
# numbers, PUA glyph normalization, ORCID stripping, paragraph-wrap recovery,
# JATS/GROBID XML extraction, and deterministic HTML `citation_pdf_url` parsing.


# %% PDF cleaning unit tests
class PdfCleaningTest(unittest.TestCase):
    def test_clean_pdf_pages_strips_cover_headers_draft_pua_orcid_and_wraps(
        self,
    ) -> None:
        cover_page = (
            "HAL Id: hal-01234567\n"
            "https://hal.science/hal-01234567\n"
            "Submitted on 10 Jan 2024\n"
            "HAL is a multi-disciplinary open access archive."
        )
        page_1 = "\n".join([
            "JOURNAL OF CALIBRATION STUDIES",
            "1",
            "Introduction",
            "2",
            "We measure detector\uf020gain stability across repeated "
            "laboratory runs with tight thermal control.",
            "3",
            "The calibration curve stays linear across four orders of "
            "magnitude in incident optical flux.",
            "4",
            "Short ending sentence here.",
            "Next paragraph begins with a fresh observation after the short "
            "wrapped terminal line above.",
            "ORCID iDs",
            "Jane Example https://orcid.org/0000-0001-2345-",
            "6789",
            "© 2024 Example Publishers. All Rights Reserved.",
        ])
        page_2 = "\n".join([
            "2 JOURNAL OF CALIBRATION STUDIES",
            "5",
            "Methods",
            "6",
            "Inline author (https://orcid.org/0000-0002-3456-789X) verified "
            "the cross-check procedure.",
            "7",
            "All measurements agree within one standard deviation.",
            "JOURNAL OF CALIBRATION STUDIES 2",
        ])

        cleaned, passes = PDF_CLEANING.clean_pdf_pages(
            [cover_page, page_1, page_2]
        )

        self.assertIn("cover-page-removed", passes)
        self.assertIn("running-headers-removed", passes)
        self.assertIn("copyright-footer-removed", passes)
        self.assertIn("draft-line-numbers-removed", passes)
        self.assertIn("pua-normalized", passes)
        self.assertIn("orcid-removed", passes)
        self.assertIn("paragraph-breaks-recovered", passes)
        self.assertNotIn("hal-01234567", cleaned)
        self.assertNotIn("JOURNAL OF CALIBRATION STUDIES", cleaned)
        self.assertNotIn("All Rights Reserved", cleaned)
        self.assertNotIn("orcid.org", cleaned)
        self.assertNotIn("\uf020", cleaned)
        self.assertIn("detector gain stability", cleaned)
        self.assertIn(
            "Short ending sentence here.\n\nNext paragraph begins", cleaned
        )
        self.assertIn("Inline author verified", cleaned)

    def test_clean_pdf_pages_strips_ssrn_and_researchgate_cover_pages(
        self,
    ) -> None:
        ssrn_cover = (
            "Electronic copy available at: https://ssrn.com/abstract=424242\n"
            "SSRN Electronic Paper Collection"
        )
        rg_cover = (
            "See discussions, stats, and author profiles for this publication "
            "at: https://www.researchgate.net/publication/999999"
        )
        body = "Main body text describing the experimental protocol clearly."
        for cover in (ssrn_cover, rg_cover):
            with self.subTest(cover=cover[:20]):
                cleaned, passes = PDF_CLEANING.clean_pdf_pages([cover, body])
                self.assertIn("cover-page-removed", passes)
                self.assertEqual(cleaned, body)

    def test_clean_extracted_text_preserves_clean_unicode_and_replacement_chars(
        self,
    ) -> None:
        clean_text = (
            "Η μέτρηση δείχνει α = −0.03 and scale 10⁻² m² without artifacts."
        )
        cleaned, passes = PDF_CLEANING.clean_extracted_text(clean_text)
        self.assertEqual(cleaned, clean_text)
        self.assertEqual(passes, ["whitespace", "line-dehyphenation"])

        corrupted = "\ufffd" * 200
        cleaned_bad, _ = PDF_CLEANING.clean_extracted_text(corrupted)
        self.assertEqual(cleaned_bad, corrupted)

    def test_clean_extracted_text_splits_page_markers(self) -> None:
        marked = (
            "## Page 1\n"
            "HAL Id: hal-09999999\n"
            "Cover page metadata\n"
            "## Page 2\n"
            "Actual paper text starts here.\n"
        )
        cleaned, passes = PDF_CLEANING.clean_extracted_text(marked)
        self.assertIn("cover-page-removed", passes)
        self.assertEqual(cleaned, "Actual paper text starts here.")

    def test_extract_jats_xml_text_produces_clean_sectioned_prose(self) -> None:
        extracted = PDF_CLEANING.extract_jats_xml_text(_sample_jats_xml())
        self.assertIn("# Detector Calibration Under Drift", extracted)
        self.assertIn("## Abstract", extracted)
        self.assertIn("Background: Controlled calibration", extracted)
        self.assertIn("Results: Sensitivity improved", extracted)
        self.assertNotIn("Graphical summary", extracted)
        self.assertIn("## Introduction", extracted)
        self.assertIn("### Calibration Setup", extracted)
        self.assertIn("- Path A measured reference flux.", extracted)
        self.assertNotIn("Should be excluded from body prose", extracted)
        self.assertNotIn("<sec>", extracted)
        self.assertEqual(PDF_CLEANING.extract_jats_xml_text("<broken"), "")

    def test_extract_grobid_xml_text_produces_clean_prose(self) -> None:
        extracted = PDF_CLEANING.extract_grobid_xml_text(_sample_grobid_xml())
        self.assertIn("# GROBID Calibration Study", extracted)
        self.assertIn("## Abstract", extracted)
        self.assertIn("## 1. Methods", extracted)
        self.assertNotIn("Excluded citation", extracted)
        # extract_jats_xml_text also dispatches TEI cleanly.
        self.assertEqual(
            PDF_CLEANING.extract_jats_xml_text(_sample_grobid_xml()), extracted
        )

    def test_extract_citation_pdf_urls_prioritizes_meta_then_link_then_anchor(
        self,
    ) -> None:
        html_doc = """
        <html>
          <head>
            <meta name="citation_pdf_url" content="/articles/1234.pdf" />
            <meta property="bepress_citation_pdf_url"
                  content="https://repo.example/papers/1234.pdf" />
            <link rel="alternate" type="application/pdf"
                  href="https://cdn.example/alt.pdf" />
          </head>
          <body>
            <a href="/supplements/supp1.pdf">Download Supplement PDF</a>
            <a href="/download/pdf/fulltext.pdf" title="Download PDF">
              Full Article PDF
            </a>
            <a href="javascript:void(0)">PDF</a>
          </body>
        </html>
        """
        urls = PDF_CLEANING.extract_citation_pdf_urls(
            html_doc, "https://journal.example/article/1234"
        )
        self.assertEqual(
            urls,
            [
                "https://journal.example/articles/1234.pdf",
                "https://repo.example/papers/1234.pdf",
                "https://cdn.example/alt.pdf",
                "https://journal.example/download/pdf/fulltext.pdf",
            ],
        )


# %% [markdown]
# ## Tests for Expanded OA Acquisition Cascade and `pdf_dir`
#
# All network layers are mocked; `urllib.request.build_opener` is guarded so
# any unintended external HTTP attempt fails immediately.


# %% Base offline acquisition fixture
class AcquisitionFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.cache = self.root / "cache"
        ACQUISITION._reset_openalex_quota()
        self.addCleanup(ACQUISITION._reset_openalex_quota)

        for owner, name, options in (
            (CONFIG, "CACHE_DIR", {"new": str(self.cache)}),
            (CONFIG, "_host_last", {"new": {}}),
            (SERVER, "_user_agent", {"return_value": "offline-oa-fixture"}),
            (TRANSPORT, "_throttle", {}),
            (
                TRANSPORT.urllib.request,
                "build_opener",
                {
                    "side_effect": AssertionError(
                        "unexpected real HTTP acquisition"
                    )
                },
            ),
        ):
            patch: Any = unittest.mock.patch.object(owner, name, **options)
            patch.start()
            self.addCleanup(patch.stop)


# %% arXiv export + GCS mirror + strict version pinning tests
class ArxivMirrorsAndPinningTest(AcquisitionFixture):
    def test_arxiv_falls_back_to_export_domain_pdf(self) -> None:
        rec = SERVER._record(
            registry="arxiv", arxiv="2101.00001", title="Export test"
        )
        seen_urls: list[str] = []

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            seen_urls.append(url)
            if url == "https://export.arxiv.org/pdf/2101.00001.pdf":
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            text, basis, source = ACQUISITION._obtain_text(
                rec, "arXiv:2101.00001", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "arxiv-export-pdf")
        self.assertIn("thermal stability", text)
        self.assertIn("https://export.arxiv.org/pdf/2101.00001.pdf", seen_urls)

    def test_arxiv_unpinned_uses_gcs_mirror_highest_version(self) -> None:
        rec = SERVER._record(
            registry="arxiv", arxiv="2101.00002", title="GCS mirror test"
        )
        gcs_listing = json.dumps({
            "items": [
                {"name": "arxiv/arxiv/pdf/2101/2101.00002v1.pdf"},
                {"name": "arxiv/arxiv/pdf/2101/2101.00002v3.pdf"},
                {"name": "arxiv/arxiv/pdf/2101/2101.000020v9.pdf"},
            ]
        })
        requested: list[str] = []

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            requested.append(url)
            if "storage/v1/b/arxiv-dataset/o" in url:
                return 200, gcs_listing
            if url.endswith("arxiv/arxiv/pdf/2101/2101.00002v3.pdf"):
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            _, basis, source = ACQUISITION._obtain_text(
                rec, "arXiv:2101.00002", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "arxiv-gcs-pdf")
        self.assertTrue(
            any(u.endswith("2101.00002v3.pdf") for u in requested)
        )
        self.assertFalse(
            any("2101.000020v9.pdf" in u for u in requested)
        )

    def test_arxiv_pinned_version_never_serves_newer_gcs_blob_or_oa(
        self,
    ) -> None:
        rec = SERVER._record(
            registry="arxiv",
            arxiv="2101.00003",
            doi="10.1234/newer-journal",
            title="Pinned version test",
            abstract="Latest abstract must not be served.",
            url="https://journal.example/article",
            pdf_urls=["https://journal.example/latest.pdf"],
        )
        rec["arxiv_version"] = "2101.00003v1"
        requested: list[str] = []

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            requested.append(url)
            # Newer v2 exists, but v1 is 404.
            if "2101.00003v2" in url:
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
        ):
            details: dict[str, Any] = {}
            text, basis, source = ACQUISITION._obtain_text(
                rec, "arXiv:2101.00003@2101.00003v1", details=details
            )

        self.assertEqual((text, basis), ("", "none"))
        self.assertEqual(source, "arxiv:2101.00003v1 unavailable")
        self.assertTrue(all("2101.00003v1" in url for url in requested))
        self.assertFalse(any("storage/v1/b/" in url for url in requested))
        self.assertFalse(any("pmc-oa-opendata" in url for url in requested))
        self.assertFalse(any("journal.example" in url for url in requested))

    def test_arxiv_pinned_version_accepts_exact_v1_gcs_blob(self) -> None:
        rec = SERVER._record(
            registry="arxiv", arxiv="2101.00004", title="Pinned GCS hit"
        )
        rec["arxiv_version"] = "2101.00004v1"

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            if url == (
                "https://storage.googleapis.com/arxiv-dataset/"
                "arxiv/arxiv/pdf/2101/2101.00004v1.pdf"
            ):
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            _, basis, source = ACQUISITION._obtain_text(
                rec, "arXiv:2101.00004@2101.00004v1", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "arxiv-gcs-pdf")

    def test_arxiv_pinned_version_with_doi_does_not_poison_record_cache(
        self,
    ) -> None:
        canonical = SERVER._record(
            registry="crossref",
            doi="10.1234/versioned-doi",
            arxiv="2101.00005",
            title="Latest published title",
            abstract="Latest abstract.",
        )
        PERSISTENCE._record_cache_put(canonical)

        pinned = dict(
            canonical,
            title="Historical v1 title",
            arxiv_version="2101.00005v1",
            abstract="",
            pdf_urls=[],
        )
        oa_stub = SERVER._record(
            registry="openalex",
            doi="10.1234/versioned-doi",
            openalex="W55555",
            title="Latest OpenAlex title",
        )
        with (
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=oa_stub
            ) as oa_mock,
            unittest.mock.patch.object(
                PERSISTENCE, "_record_cache_put"
            ) as put_mock,
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(404, "")
            ),
            unittest.mock.patch.object(
                ACQUISITION, "_download_pdf", return_value=False
            ),
        ):
            details: dict[str, Any] = {}
            text, basis, source = ACQUISITION._obtain_text(
                pinned,
                "doi:10.1234/versioned-doi@2101.00005v1",
                details=details,
            )

        self.assertEqual((text, basis), ("", "none"))
        self.assertEqual(source, "arxiv:2101.00005v1 unavailable")
        oa_mock.assert_not_called()
        put_mock.assert_not_called()
        cached = PERSISTENCE._record_cache_get("doi:10.1234/versioned-doi")
        self.assertIsNotNone(cached)
        self.assertNotIn("arxiv_version", cached)
        self.assertEqual(cached["title"], "Latest published title")


# %% PMC idconv + PMC OA S3 tests
class PmcOaAcquisitionTest(AcquisitionFixture):
    def test_pmc_idconv_and_s3_jats_xml_fulltext(self) -> None:
        rec = SERVER._record(
            registry="crossref",
            doi="10.1038/s41586-020-2649-2",
            title="Detector Calibration Under Drift",
            url="https://doi.org/10.1038/s41586-020-2649-2",
        )
        s3_listing = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<Contents><Key>PMC7654321.1/PMC7654321.1.xml</Key></Contents>"
            "<Contents><Key>PMC7654321.2/PMC7654321.2.xml</Key></Contents>"
            "<Contents><Key>PMC7654321.2/PMC7654321.2.pdf</Key></Contents>"
            "</ListBucketResult>"
        )

        def fake_get_json(url: str, **_kwargs: Any) -> tuple[int, Any]:
            if "tools/idconv/api/v1/articles/" in url:
                return 200, {
                    "records": [
                        {
                            "doi": "10.1038/s41586-020-2649-2",
                            "pmcid": "PMC7654321",
                            "pmid": "32939066",
                        }
                    ]
                }
            return 404, None

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            if url == (
                "https://pmc-oa-opendata.s3.amazonaws.com/"
                "?prefix=PMC7654321."
            ):
                return 200, s3_listing
            if url == (
                "https://pmc-oa-opendata.s3.amazonaws.com/"
                "PMC7654321.2/PMC7654321.2.xml"
            ):
                return 200, _sample_jats_xml()
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
        ):
            details: dict[str, Any] = {}
            text, basis, source = ACQUISITION._obtain_text(
                rec, "doi:10.1038/s41586-020-2649-2", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "pmc-s3-xml:PMC7654321")
        self.assertIn("# Detector Calibration Under Drift", text)
        self.assertIn("## Introduction", text)
        self.assertNotIn("Should be excluded from body prose", text)

    def test_pmc_s3_falls_back_from_missing_xml_to_txt_and_pdf(self) -> None:
        rec = SERVER._record(
            registry="crossref",
            doi="10.1000/pmc-pdf-only",
            title="PDF Only PMC Paper",
            url="https://doi.org/10.1000/pmc-pdf-only",
        )
        rec["pmcid"] = "PMC111222"
        s3_listing = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<ListBucketResult>"
            "<Contents><Key>PMC111222.1/PMC111222.1.pdf</Key></Contents>"
            "</ListBucketResult>"
        )

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            if "prefix=PMC111222." in url:
                return 200, s3_listing
            if url.endswith("PMC111222.1/PMC111222.1.pdf"):
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            _, basis, source = ACQUISITION._obtain_text(
                rec, "doi:10.1000/pmc-pdf-only", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "pmc-s3-pdf:PMC111222")


# %% OpenAlex Content API (quota tracking) + Unpaywall tests
class OpenAlexContentAndUnpaywallTest(AcquisitionFixture):
    def test_openalex_content_api_grobid_xml_and_quota_exhaustion(self) -> None:
        rec = SERVER._record(
            registry="openalex",
            doi="10.1000/oa-content",
            openalex="W99887766",
            title="OpenAlex Content Paper",
            url="https://openalex.org/W99887766",
        )
        calls: list[str] = []

        def fake_open(req: urllib.request.Request, timeout: float = 60) -> Any:
            del timeout
            calls.append(req.full_url)
            if ".pdf" in req.full_url:
                return _HeaderResponse(
                    b"not found",
                    status=404,
                    headers={"X-RateLimit-Remaining": "10"},
                )
            if ".grobid-xml" in req.full_url:
                return _HeaderResponse(
                    _sample_grobid_xml().encode("utf-8"),
                    status=200,
                    headers={
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Onetime-Remaining": "0",
                    },
                )
            return _HeaderResponse(b"", status=404)

        with (
            unittest.mock.patch.dict(
                os.environ,
                {"OPENALEX_API_KEY": "secret-oa-key", "CITE_CHECK_MAILTO": ""},
            ),
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", return_value=(404, None)
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_budget_open", side_effect=fake_open
            ),
        ):
            details: dict[str, Any] = {}
            text, basis, source = ACQUISITION._obtain_text(
                rec, "doi:10.1000/oa-content", details=details
            )
            self.assertEqual(basis, "fulltext")
            self.assertEqual(source, "openalex-content-xml:W99887766")
            self.assertIn("GROBID Calibration Study", text)
            self.assertTrue(ACQUISITION._is_openalex_quota_exhausted())
            # Secret API key must never leak into diagnostics or source.
            joined_diag = " ".join(details["acquisition_diagnostics"])
            self.assertNotIn("secret-oa-key", joined_diag)
            self.assertNotIn("secret-oa-key", source or "")

            # Subsequent call stops cleanly without another Content API hit.
            count_before = len(calls)
            details_second: dict[str, Any] = {}
            result_second = ACQUISITION._openalex_content_fetch(
                "W11223344", "doi:10.1000/second", details_second
            )
            self.assertIsNone(result_second)
            self.assertEqual(len(calls), count_before)
            self.assertTrue(
                any(
                    "quota exhausted" in note
                    for note in details_second["acquisition_diagnostics"]
                )
            )

    def test_openalex_content_api_redacts_api_key_on_transport_errors(
        self,
    ) -> None:
        secret = "oa-super-secret+token/99"
        encoded = "oa-super-secret%2Btoken%2F99"

        def fail_http(url: str, **_kwargs: Any) -> Any:
            raise RuntimeError(f"connection reset for {url} ({secret})")

        with (
            unittest.mock.patch.dict(
                os.environ,
                {"OPENALEX_API_KEY": secret, "CITE_CHECK_MAILTO": ""},
            ),
            unittest.mock.patch.object(
                ACQUISITION, "_http_with_headers", side_effect=fail_http
            ),
        ):
            details: dict[str, Any] = {}
            result = ACQUISITION._openalex_content_fetch(
                "W77889900", "doi:10.1000/redact", details
            )

        self.assertIsNone(result)
        joined = " ".join(details["acquisition_diagnostics"])
        self.assertIn("REDACTED", joined)
        self.assertNotIn(secret, joined)
        self.assertNotIn(encoded, joined)

    def test_unpaywall_fallback_downloads_oa_pdf_when_mailto_set(self) -> None:
        rec = SERVER._record(
            registry="crossref",
            doi="10.1000/unpaywall-hit",
            title="Unpaywall Paper",
            url="https://doi.org/10.1000/unpaywall-hit",
        )

        def fake_get_json(url: str, **_kwargs: Any) -> tuple[int, Any]:
            if "api.unpaywall.org/v2/" in url:
                self.assertIn("email=researcher%40example.edu", url)
                return 200, {
                    "best_oa_location": {
                        "url_for_pdf": "https://repo.example/upw-paper.pdf",
                        "url_for_landing_page": "https://repo.example/upw",
                    },
                    "oa_locations": [],
                }
            return 404, None

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            if url == "https://repo.example/upw-paper.pdf":
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.dict(
                os.environ,
                {
                    "CITE_CHECK_MAILTO": "researcher@example.edu",
                    "OPENALEX_API_KEY": "",
                },
            ),
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            _, basis, source = ACQUISITION._obtain_text(
                rec, "doi:10.1000/unpaywall-hit", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(source, "unpaywall:https://repo.example/upw-paper.pdf")


# %% Publisher landing-page citation_pdf_url + diagnostics tests
class LandingPageAndDiagnosticsTest(AcquisitionFixture):
    def test_publisher_landing_page_citation_pdf_url_fallback(self) -> None:
        rec = SERVER._record(
            registry="crossref",
            doi="10.1000/landing-hit",
            title="Landing Page Paper",
            url="https://journal.example/articles/landing-hit",
        )
        landing_html = (
            "<html><head>"
            '<meta name="citation_pdf_url" '
            'content="/articles/landing-hit.pdf">'
            "</head><body>Article landing page</body></html>"
        )

        def fake_http(url: str, **kwargs: Any) -> tuple[int, Any]:
            if url == "https://journal.example/articles/landing-hit":
                return 200, landing_html
            if url == "https://journal.example/articles/landing-hit.pdf":
                return 200, FAKE_PDF_BYTES
            return 404, b"" if kwargs.get("binary") else ""

        with (
            unittest.mock.patch.dict(
                os.environ, {"CITE_CHECK_MAILTO": "", "OPENALEX_API_KEY": ""}
            ),
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", return_value=(404, None)
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", side_effect=fake_http
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ),
        ):
            details: dict[str, Any] = {}
            _, basis, source = ACQUISITION._obtain_text(
                rec, "doi:10.1000/landing-hit", details=details
            )

        self.assertEqual(basis, "fulltext")
        self.assertEqual(
            source,
            "landing-pdf:https://journal.example/articles/landing-hit.pdf",
        )

    def test_pdf_download_diagnostics_classify_paywall_404_magic_oversize(
        self,
    ) -> None:
        dest = str(self.root / "out.pdf")
        cases = [
            (
                "paywall HTML",
                (200, b"<!DOCTYPE html><html>Please subscribe</html>"),
                "paywall/HTML",
            ),
            (
                "non-PDF binary",
                (200, b"\x89PNG\r\n\x1a\nnot a pdf"),
                "missing %PDF- magic header",
            ),
            ("HTTP 404", (404, b""), "HTTP 404"),
            ("HTTP 403", (403, b""), "paywall/auth (HTTP 403)"),
        ]
        for label, response, expected in cases:
            with self.subTest(case=label):
                with unittest.mock.patch.object(
                    TRANSPORT, "_http", return_value=response
                ):
                    ok, reason = ACQUISITION._download_pdf_checked(
                        "https://publisher.example/p.pdf", dest
                    )
                self.assertFalse(ok)
                self.assertIn(expected, reason)

        with unittest.mock.patch.object(
            TRANSPORT,
            "_http",
            side_effect=ACQUISITION._engine_quality.SourceLimitError(
                "HTTP body exceeds byte limit"
            ),
        ):
            ok, reason = ACQUISITION._download_pdf_checked(
                "https://publisher.example/big.pdf", dest
            )
        self.assertFalse(ok)
        self.assertIn("oversized", reason)


# %% Bulk local pdf_dir ingestion tests
class LocalPdfDirIngestionTest(AcquisitionFixture):
    def test_fetch_text_pdf_dir_matches_sanitized_id_and_records_cleaning(
        self,
    ) -> None:
        pdf_dir = self.root / "paywalled"
        pdf_dir.mkdir()
        local_pdf = pdf_dir / "10.1234_paywalled-study.pdf"
        local_pdf.write_bytes(FAKE_PDF_BYTES)

        rec = SERVER._record(
            registry="crossref",
            doi="10.1234/paywalled-study",
            title="Paywalled Stability Study",
            abstract="Short abstract.",
        )
        dirty_pages = [
            "HAL Id: hal-00112233\nHAL cover page",
            (
                "RUNNING HEADER\n"
                + LONG_BODY
                + "\nORCID iDs\nhttps://orcid.org/0000-0001-2345-6789"
            ),
            "RUNNING HEADER\nAdditional calibrated observations in run two.",
        ]

        with (
            unittest.mock.patch.object(
                SERVER, "_full_record", return_value=rec
            ),
            unittest.mock.patch.object(
                SERVER, "_with_pin", side_effect=lambda value, *_: value
            ),
            unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages(dirty_pages),
            ),
        ):
            result = SERVER.fetch_text(
                "doi:10.1234/paywalled-study", pdf_dir=str(pdf_dir)
            )

        self.assertNotIn("error", result)
        self.assertEqual(result["basis"], "fulltext")
        self.assertEqual(result["source"], "local:10.1234_paywalled-study.pdf")
        self.assertIn("cover-page-removed", result["normalization"])
        self.assertIn("running-headers-removed", result["normalization"])
        self.assertIn("orcid-removed", result["normalization"])
        saved = pathlib.Path(result["path"]).read_text(encoding="utf-8")
        self.assertNotIn("hal-00112233", saved)
        self.assertNotIn("RUNNING HEADER", saved)
        self.assertNotIn("orcid.org", saved)
        self.assertEqual(
            result["text_sha256"],
            hashlib.sha256(saved.encode("utf-8")).hexdigest(),
        )

    def test_fetch_text_pdf_dir_title_match_and_incremental_upgrade(
        self,
    ) -> None:
        pdf_dir = self.root / "local_pdfs"
        pdf_dir.mkdir()
        rec = SERVER._record(
            registry="crossref",
            doi="10.1234/incremental-paper",
            title="Calibrated Detector Stability Under Thermal Drift",
            abstract="Only abstract was initially available.",
        )

        with (
            unittest.mock.patch.object(
                SERVER, "_full_record", return_value=rec
            ),
            unittest.mock.patch.object(
                SERVER, "_with_pin", side_effect=lambda value, *_: value
            ),
            unittest.mock.patch.object(
                SERVER, "_openalex_get", return_value=None
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", return_value=(404, None)
            ),
        ):
            # Initial fetch with empty pdf_dir caches abstract.
            first = SERVER.fetch_text(
                "doi:10.1234/incremental-paper", pdf_dir=str(pdf_dir)
            )
            self.assertEqual(first["basis"], "abstract")

            # Now user drops a title-matched PDF into pdf_dir.
            dropped = (
                pdf_dir
                / "Calibrated_Detector_Stability_Under_Thermal_Drift.pdf"
            )
            dropped.write_bytes(FAKE_PDF_BYTES)

            with unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ) as extract_mock:
                upgraded = SERVER.fetch_text(
                    "doi:10.1234/incremental-paper", pdf_dir=str(pdf_dir)
                )
                self.assertEqual(upgraded["basis"], "fulltext")
                self.assertEqual(
                    upgraded["source"],
                    "local:Calibrated_Detector_Stability_Under_Thermal_Drift.pdf",
                )
                self.assertEqual(extract_mock.call_count, 1)

                # Re-running with the same PDF bytes reuses the cached snapshot.
                reused = SERVER.fetch_text(
                    "doi:10.1234/incremental-paper", pdf_dir=str(pdf_dir)
                )
                self.assertEqual(reused["text_sha256"], upgraded["text_sha256"])
                self.assertEqual(extract_mock.call_count, 1)

    def test_fetch_text_pdf_dir_respects_arxiv_version_pinning(self) -> None:
        pdf_dir = self.root / "pinned_pdfs"
        pdf_dir.mkdir()
        # Unversioned PDF must NOT satisfy a pinned v1 request.
        (pdf_dir / "1706.03762.pdf").write_bytes(FAKE_PDF_BYTES)
        rec = SERVER._record(
            registry="arxiv",
            arxiv="1706.03762",
            title="Attention Is All You Need",
        )
        pinned_rec = dict(rec, arxiv_version="1706.03762v1")

        with (
            unittest.mock.patch.object(
                SERVER, "_full_record", return_value=rec
            ),
            unittest.mock.patch.object(
                SERVER, "_with_pin", return_value=pinned_rec
            ),
            unittest.mock.patch.object(
                TRANSPORT, "_http", return_value=(404, "")
            ),
            unittest.mock.patch.object(
                ACQUISITION, "_download_pdf", return_value=False
            ),
        ):
            missing = SERVER.fetch_text(
                "arXiv:1706.03762v1", pdf_dir=str(pdf_dir)
            )
            self.assertEqual(missing["basis"], "none")

            # Adding exact v1 filename succeeds.
            (pdf_dir / "1706.03762v1.pdf").write_bytes(FAKE_PDF_BYTES)
            with unittest.mock.patch.object(
                MANUSCRIPTS,
                "_input_pdf_extract",
                return_value=_extracted_pages([LONG_BODY]),
            ):
                matched = SERVER.fetch_text(
                    "arXiv:1706.03762v1", pdf_dir=str(pdf_dir)
                )
            self.assertEqual(matched["basis"], "fulltext")
            self.assertEqual(matched["source"], "local:1706.03762v1.pdf")

    def test_fetch_text_rejects_missing_pdf_dir(self) -> None:
        result = SERVER.fetch_text(
            "doi:10.1234/anything", pdf_dir=str(self.root / "does-not-exist")
        )
        self.assertIn("error", result)
        self.assertIn("not found", result["error"])


if __name__ == "__main__":
    unittest.main()
