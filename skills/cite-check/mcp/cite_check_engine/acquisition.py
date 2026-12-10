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
# # Source Text Acquisition, Content Snapshots, and Passage Retrieval
#
# Multi-source open-access full-text acquisition (arXiv HTML/PDF/export/GCS,
# PMC OA S3 + NCBI `idconv`, OpenAlex Content API with quota tracking,
# Unpaywall, deterministic publisher `<meta name="citation_pdf_url">` discovery,
# and local `pdf_dir` ingestion) while strictly preserving arXiv version
# pinning, immutable SHA-256 snapshots, budget accounting, and quality checks.

# %% Imports
import collections
from collections.abc import Mapping, Sequence
import hashlib
import html.parser
import json
import math
import os
import re
import threading
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from cite_check_engine import budgets as _engine_budgets
from cite_check_engine import config as _engine_config
from cite_check_engine import credentials as _engine_credentials
from cite_check_engine import identifiers as _engine_identifiers
from cite_check_engine import manuscripts as _engine_manuscripts
from cite_check_engine import models as _engine_models
from cite_check_engine import pdf_cleaning as _engine_pdf_cleaning
from cite_check_engine import persistence as _engine_persistence
from cite_check_engine import quality as _engine_quality
from cite_check_engine import registry_clients as _engine_registry_clients
from cite_check_engine import resolution as _engine_resolution
from cite_check_engine import text as _engine_text
from cite_check_engine import transport as _engine_transport

# %% [markdown]
# ## Constants and Shared Runtime State
#
# Constants for OA endpoints, minimum full-text readability thresholds, and
# thread-safe quota/diagnostic state.

# %% Constants and internal state
_MIN_FULLTEXT_CHARS = 2000
_PDF_MAGIC = b"%PDF-"
_GCS_ARXIV_BUCKET = "arxiv-dataset"
_PMC_IDCONV_URL = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
_PMC_S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
_OPENALEX_CONTENT_BASE = "https://content.openalex.org/works"
_UNPAYWALL_BASE = "https://api.unpaywall.org/v2"
_PMCID_RE = re.compile(r"\b(PMC\d+)\b", re.IGNORECASE)
_OPENALEX_ID_RE = re.compile(r"(W\d+)$", re.IGNORECASE)
_PAYWALL_MARKERS = (
    b"<html",
    b"<!doctype",
    b"<head",
    b"<body",
    b"paywall",
    b"subscribe",
    b"sign in",
    b"captcha",
    b"cloudflare",
    b"access denied",
)
_NON_LANDING_HOSTS = frozenset({
    "arxiv.org",
    "export.arxiv.org",
    "github.com",
    "openalex.org",
    "api.openalex.org",
    "ui.adsabs.harvard.edu",
    "inspirehep.net",
})

# Thread-local last failure diagnostic set by `_download_pdf` so its boolean
# signature stays backwards-compatible while callers get exact failure reasons.
_last_pdf_failure = threading.local()

# Process-wide OpenAlex Content API quota flag updated from response headers.
_openalex_quota_lock = threading.Lock()
_openalex_quota_exhausted = False


# %% [markdown]
# ## HTML Extraction and Basic Text Tidying
#
# Standard-library HTML-to-text converter and backwards-compatible tidying
# wrapper delegating to `pdf_cleaning`.


# %% HTML text extractor
class _HTMLText(html.parser.HTMLParser):
    """Strip markup and navigation blocks from HTML into plain paragraphs."""

    SKIP = {
        "script",
        "style",
        "noscript",
        "svg",
        "nav",
        "header",
        "footer",
        "button",
        "annotation",
    }
    BLOCK = {
        "p",
        "div",
        "br",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "tr",
        "figcaption",
        "blockquote",
        "table",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Track skipped subtrees and emit newlines on block boundaries."""
        del attrs  # Unused.
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        """Close skipped subtrees and emit newlines on block boundaries."""
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        """Append visible character data outside skipped subtrees."""
        if not self.skip:
            self.parts.append(data)


def _html_to_text(body: str) -> str:
    """Convert an HTML document string to newline-delimited plain text."""
    parser = _HTMLText()
    parser.feed(body)
    return "".join(parser.parts)


def _tidy_text(text: str) -> str:
    """Normalize whitespace, dehyphenate wraps, and strip trailing refs."""
    cleaned, _ = _engine_pdf_cleaning.clean_extracted_text(text)
    return cleaned


# %% [markdown]
# ## Bounded PDF Extraction and Download Diagnostics
#
# Preserve isolated timed `pypdf` extraction and raw intake facts for
# `quality.py`, while enriching PDF download diagnostics to distinguish
# `%PDF-` magic-byte failures, paywall HTML, HTTP 404, and oversized payloads.


# %% Bounded PDF extraction helpers
def _extract_pdf_pages(
    path: str,
) -> tuple[list[str], dict[str, Any]]:
    """Extract bounded PDF pages in the isolated worker and build intake."""
    raw = _engine_quality.read_bytes(path, _engine_config.MAX_PDF_BYTES)
    try:
        result = _engine_manuscripts._input_pdf_extract(raw)  # noqa: SLF001 - internal engine helper
    except ValueError as error:
        raise RuntimeError(str(error)) from error
    pages = result.get("pages")
    if (
        not isinstance(pages, list)
        or not 0 < len(pages) <= 500
        or any(
            not isinstance(page, dict)
            or type(page.get("page")) is not int
            or page["page"] != number
            or not isinstance(page.get("text"), str)
            for number, page in enumerate(pages, 1)
        )
    ):
        raise RuntimeError("invalid PDF extraction page scope")
    page_texts = [page["text"] for page in pages]
    joined = "\n".join(page_texts)
    if len(joined.encode("utf-8")) > _engine_config.MAX_SOURCE_TEXT_BYTES:
        raise _engine_quality.SourceLimitError(
            "PDF extracted text exceeds byte limit"
        )
    intake = _engine_quality.make_intake(raw, "pdf", pages)
    intake["extractor"] = result.get("extractor")
    return page_texts, intake


def _extract_pdf(path: str) -> tuple[str, dict[str, Any]]:
    """Extract a bounded PDF in the existing isolated, timed worker."""
    page_texts, intake = _extract_pdf_pages(path)
    return "\n".join(page_texts), intake


def _pdf_to_text(path: str) -> str:
    """Compatibility helper: bounded, isolated PDF extraction."""
    return _extract_pdf(path)[0]


# %% PDF download classification and atomic write
def _classify_pdf_failure(
    url: str,
    status: int,
    data: bytes | str | None,
    error: Exception | None = None,
) -> str:
    """Classify why a remote PDF fetch did not yield valid `%PDF-` bytes."""
    if isinstance(error, _engine_quality.SourceLimitError):
        return (
            f"PDF download oversized (> {_engine_config.MAX_PDF_BYTES} bytes) "
            f"at {url}"
        )
    if error is not None:
        return f"PDF download failed ({error}) at {url}"
    if status == 404:
        return f"PDF download returned HTTP 404 (not found) at {url}"
    if status in (401, 403):
        return f"PDF download blocked by paywall/auth (HTTP {status}) at {url}"
    if status == 429:
        return f"PDF download rate-limited (HTTP 429) at {url}"
    if status != 200:
        return f"PDF download returned HTTP {status} at {url}"
    if not isinstance(data, bytes):
        return f"PDF download returned non-binary payload at {url}"
    if len(data) > _engine_config.MAX_PDF_BYTES:
        return (
            f"PDF download oversized (> {_engine_config.MAX_PDF_BYTES} bytes) "
            f"at {url}"
        )
    if not data.startswith(_PDF_MAGIC):
        head = data[:1024].lower()
        if any(marker in head for marker in _PAYWALL_MARKERS):
            return (
                "PDF download returned paywall/HTML instead of %PDF- bytes "
                f"at {url}"
            )
        return (
            "PDF download missing %PDF- magic header (non-PDF payload) "
            f"at {url}"
        )
    return f"PDF download failed at {url}"


def _download_pdf_checked(
    url: str,
    dest: str,
    *,
    headers: dict[str, str] | None = None,
    label_url: str | None = None,
) -> tuple[bool, str]:
    """Download a bounded PDF and return `(ok, diagnostic_reason)`."""
    display_url = label_url or url
    req_headers = {"Accept": "application/pdf,*/*"}
    if headers:
        req_headers.update(headers)
    try:
        status, data = _engine_transport._http(  # noqa: SLF001 - internal engine helper
            url,
            binary=True,
            timeout=120,
            headers=req_headers,
            max_bytes=_engine_config.MAX_PDF_BYTES,
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        return False, _classify_pdf_failure(display_url, 0, None, error)

    if (
        status != 200
        or not isinstance(data, bytes)
        or not data.startswith(_PDF_MAGIC)
        or len(data) > _engine_config.MAX_PDF_BYTES
    ):
        return False, _classify_pdf_failure(display_url, status, data)
    _engine_persistence._atomic_write(dest, data)  # noqa: SLF001 - internal engine helper
    return True, ""


def _download_pdf(url: str, dest: str) -> bool:
    """Download a bounded PDF atomically and record any failure reason."""
    _last_pdf_failure.reason = None
    ok, reason = _download_pdf_checked(url, dest)
    if not ok:
        _last_pdf_failure.reason = reason
    return ok


def _prepare_source(
    text: str,
    *,
    pages: Sequence[str] | None = None,
    is_pdf: bool = False,
) -> tuple[str, list[str]]:
    """Run deterministic normalization and return `(cleaned_text, passes)`."""
    if pages is not None:
        return _engine_pdf_cleaning.clean_pdf_pages(pages)
    return _engine_pdf_cleaning.clean_extracted_text(text, is_pdf=is_pdf)


def _ingest_downloaded_pdf(
    pdf_path: str,
    source_label: str,
    details: dict[str, Any],
    context_label: str,
) -> tuple[str, str, str] | None:
    """Extract, clean, and quality-gate a downloaded PDF snapshot."""
    try:
        pages, intake = _extract_pdf_pages(pdf_path)
        text, normalization = _prepare_source("", pages=pages)
        if (
            len(text) > _MIN_FULLTEXT_CHARS
            and _engine_quality.assess(text, intake)["usable_for_judgment"]
        ):
            details.update(intake=intake, normalization=normalization)
            return text, "fulltext", source_label
        details["acquisition_diagnostics"].append(
            f"{context_label} PDF extraction was limited or poor"
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(str(error))
    return None


# %% [markdown]
# ## Header-Aware HTTP Helper and OpenAlex Quota Tracking
#
# Uses `transport`'s throttling, budget-controlled opener, and bounded reader
# so OpenAlex Content API calls inspect `x-ratelimit-remaining` headers while
# honoring every engine safety invariant.


# %% OpenAlex quota tracking helpers
def _reset_openalex_quota() -> None:
    """Reset the process-local OpenAlex Content API quota flag."""
    global _openalex_quota_exhausted
    with _openalex_quota_lock:
        _openalex_quota_exhausted = False


def _is_openalex_quota_exhausted() -> bool:
    """Return True if OpenAlex Content API headers reported zero quota."""
    with _openalex_quota_lock:
        return _openalex_quota_exhausted


def _update_openalex_quota(
    headers: Mapping[str, str], status: int = 200
) -> bool:
    """Inspect OpenAlex rate-limit headers and mark exhaustion when depleted."""
    global _openalex_quota_exhausted
    lowered = {key.lower(): value for key, value in headers.items()}
    rem_str = lowered.get("x-ratelimit-remaining")
    onetime_str = lowered.get("x-ratelimit-onetime-remaining")
    if rem_str is None and onetime_str is None:
        return False
    try:
        remaining = int(rem_str) if rem_str is not None else 0
        onetime = int(onetime_str) if onetime_str is not None else 0
    except (TypeError, ValueError):
        return False
    if (
        remaining <= 0
        and onetime <= 0
        and (status == 429 or rem_str is not None)
    ):
        with _openalex_quota_lock:
            _openalex_quota_exhausted = True
        return True
    return False


def _http_with_headers(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
    binary: bool = False,
    max_bytes: int | None = None,
) -> tuple[int, bytes | str, dict[str, str]]:
    """Perform one budget-bounded GET and return `(status, body, headers)`."""
    limit = _engine_config.MAX_HTTP_BYTES if max_bytes is None else max_bytes
    req_headers = _engine_transport._request_headers(headers)  # noqa: SLF001 - internal engine helper
    host = urllib.parse.urlparse(url).netloc
    _engine_transport._throttle(host)  # noqa: SLF001 - internal engine helper
    request = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with _engine_transport._budget_open(request, timeout=timeout) as resp:  # noqa: SLF001 - internal engine helper
            raw = _engine_transport._budget_read(resp, max_bytes=limit)  # noqa: SLF001 - internal engine helper
            status = resp.status
            resp_headers = {
                key.lower(): value
                for key, value in getattr(resp, "headers", {}).items()
            }
        body: bytes | str = (
            raw if binary else raw.decode("utf-8", errors="replace")
        )
        return status, body, resp_headers
    except urllib.error.HTTPError as exc:
        resp_headers = {
            key.lower(): value
            for key, value in (exc.headers.items() if exc.headers else ())
        }
        try:
            if binary:
                err_body: bytes | str = b""
            else:
                err_body = _engine_transport._budget_read(  # noqa: SLF001 - internal engine helper
                    exc, max_bytes=limit
                ).decode("utf-8", errors="replace")
        finally:
            exc.close()
        return exc.code, err_body, resp_headers
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        safe_msg = _redact_api_key(str(exc))
        raise RuntimeError(
            f"{host}: {type(exc).__name__}: {safe_msg}"
        ) from exc


# %% [markdown]
# ## Multi-Source Open-Access Acquisition Helpers
#
# Modular helpers for arXiv mirrors (with strict version pinning), PMC OA S3 +
# NCBI `idconv`, OpenAlex Content API, Unpaywall, and publisher landing-page
# `<meta name="citation_pdf_url">` discovery.


# %% arXiv GCS mirror helper (strictly pinned when version requested)
def _arxiv_gcs_prefix(arxiv_id: str) -> str:
    """Build the `arxiv-dataset` GCS object key prefix for an arXiv ID."""
    if re.match(r"^\d{4}\.", arxiv_id):
        yymm = arxiv_id[:4]
        return f"arxiv/arxiv/pdf/{yymm}/{arxiv_id}"
    slash = arxiv_id.find("/")
    if slash != -1:
        category = arxiv_id[:slash]
        rest = arxiv_id[slash + 1 :]
        yymm = rest[:4]
        return f"arxiv/{category}/pdf/{yymm}/{rest}"
    return f"arxiv/arxiv/pdf/{arxiv_id}"


def _fetch_arxiv_gcs_pdf(
    arxiv_base: str,
    pinned_version: str | None,
    dest: str,
    details: dict[str, Any],
) -> bool:
    """Fetch an arXiv PDF from the public GCS `arxiv-dataset` mirror.

    When `pinned_version` is specified, only the exact `vN` blob is requested;
    newer or unpinned blobs are never substituted.
    """
    if pinned_version:
        blob_name = f"{_arxiv_gcs_prefix(pinned_version)}.pdf"
        blob_url = (
            f"https://storage.googleapis.com/{_GCS_ARXIV_BUCKET}/{blob_name}"
        )
        ok, reason = _download_pdf_checked(blob_url, dest)
        if not ok:
            details["acquisition_diagnostics"].append(
                f"arXiv GCS mirror ({pinned_version}): {reason}"
            )
        return ok

    prefix = _arxiv_gcs_prefix(arxiv_base)
    list_url = (
        f"https://storage.googleapis.com/storage/v1/b/{_GCS_ARXIV_BUCKET}/o?"
        + urllib.parse.urlencode({"prefix": prefix})
    )
    try:
        status, body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
            list_url, cache=False, timeout=30
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(
            f"arXiv GCS mirror listing failed: {error}"
        )
        return False
    if status != 200 or not isinstance(body, str):
        details["acquisition_diagnostics"].append(
            f"arXiv GCS mirror listing returned HTTP {status}"
        )
        return False
    try:
        payload = json.loads(body)
    except ValueError:
        return False
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return False

    exact_re = re.compile(rf"^{re.escape(prefix)}v(\d+)\.pdf$", re.IGNORECASE)
    best_name = ""
    best_version = -1
    for item in items:
        name = item.get("name", "") if isinstance(item, dict) else ""
        match = exact_re.match(name)
        if match:
            ver = int(match.group(1))
            if ver > best_version:
                best_version = ver
                best_name = name
    if not best_name:
        details["acquisition_diagnostics"].append(
            f"arXiv GCS mirror has no PDF blobs for {arxiv_base}"
        )
        return False

    blob_url = f"https://storage.googleapis.com/{_GCS_ARXIV_BUCKET}/{best_name}"
    ok, reason = _download_pdf_checked(blob_url, dest)
    if not ok:
        details["acquisition_diagnostics"].append(
            f"arXiv GCS mirror: {reason}"
        )
    return ok


# %% PMC NCBI idconv and PMC OA S3 helpers
def _extract_pmcid_from_record(rec: Mapping[str, Any]) -> str | None:
    """Return an existing normalized `PMC<digits>` ID from record fields."""
    direct = rec.get("pmcid")
    if isinstance(direct, str):
        match = _PMCID_RE.search(direct)
        if match:
            return match.group(1).upper()
    candidates: list[str] = []
    if isinstance(rec.get("url"), str):
        candidates.append(rec["url"])
    for url in rec.get("pdf_urls") or []:
        if isinstance(url, str):
            candidates.append(url)
    for text in candidates:
        lowered = text.lower()
        if any(host in lowered for host in ("ncbi.nlm.nih.gov", "europepmc")):
            match = _PMCID_RE.search(text)
            if match:
                return match.group(1).upper()
    return None


def _pmc_idconv(
    identifier: str, idtype: str, details: dict[str, Any]
) -> str | None:
    """Resolve a DOI or PMID to a PMCID via NCBI's `idconv` API."""
    params: dict[str, str] = {
        "ids": identifier,
        "format": "json",
        "tool": "cite-check",
        "idtype": idtype,
    }
    mailto = (
        os.environ.get("CITE_CHECK_MAILTO", "").strip()
        or _engine_credentials._mailto()  # noqa: SLF001 - internal engine helper
    )
    if mailto:
        params["email"] = mailto
    url = f"{_PMC_IDCONV_URL}?{urllib.parse.urlencode(params)}"
    try:
        status, payload = _engine_transport._get_json(url, timeout=20)  # noqa: SLF001 - internal engine helper
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(
            f"PMC idconv lookup failed: {error}"
        )
        return None
    if status != 200 or not isinstance(payload, dict):
        return None
    records = payload.get("records")
    if not isinstance(records, list):
        return None
    for row in records:
        if not isinstance(row, dict) or row.get("status") == "error":
            continue
        pmcid = row.get("pmcid")
        if isinstance(pmcid, str):
            match = _PMCID_RE.fullmatch(pmcid.strip())
            if match:
                return match.group(1).upper()
    return None


def _pmc_s3_list_keys(
    pmcid: str, details: dict[str, Any]
) -> tuple[str, list[str]] | None:
    """List the latest version prefix and object keys for a PMCID in PMC S3."""
    query = urllib.parse.urlencode({"prefix": f"{pmcid}."})
    list_url = f"{_PMC_S3_BASE}/?{query}"
    try:
        status, xml_body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
            list_url, cache=False, timeout=30
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(
            f"PMC S3 listing failed for {pmcid}: {error}"
        )
        return None
    if status != 200 or not isinstance(xml_body, str):
        details["acquisition_diagnostics"].append(
            f"PMC S3 listing returned HTTP {status} for {pmcid}"
        )
        return None
    try:
        root = ET.fromstring(xml_body)
    except ET.ParseError:
        details["acquisition_diagnostics"].append(
            f"PMC S3 listing returned malformed XML for {pmcid}"
        )
        return None

    keys: list[str] = []
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1] if "}" in elem.tag else elem.tag
        if tag == "Key" and elem.text:
            keys.append(elem.text.strip())
    if not keys:
        details["acquisition_diagnostics"].append(
            f"PMC S3 has no Open Access files for {pmcid}"
        )
        return None

    version_re = re.compile(rf"^{re.escape(pmcid)}\.(\d+)/", re.IGNORECASE)
    versions = {
        int(match.group(1))
        for key in keys
        if (match := version_re.match(key)) is not None
    }
    if not versions:
        return None
    version_prefix = f"{pmcid}.{max(versions)}"
    scoped = [key for key in keys if key.startswith(version_prefix + "/")]
    return version_prefix, scoped


def _pmc_s3_fetch(
    pmcid: str, cid: str, details: dict[str, Any]
) -> tuple[str, str, str] | None:
    """Fetch clean JATS XML, plain TXT, or PDF from PMC OA S3."""
    listed = _pmc_s3_list_keys(pmcid, details)
    if listed is None:
        return None
    version_prefix, available = listed
    available_set = set(available)

    xml_key = f"{version_prefix}/{version_prefix}.xml"
    if xml_key in available_set:
        try:
            status, body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
                f"{_PMC_S3_BASE}/{xml_key}", cache=False, timeout=60
            )
        except _engine_budgets.BudgetExhaustedError:
            raise
        except RuntimeError as error:
            details["acquisition_diagnostics"].append(
                f"PMC S3 XML fetch failed for {pmcid}: {error}"
            )
            status, body = 0, ""
        if status == 200 and isinstance(body, str):
            extracted = _engine_pdf_cleaning.extract_jats_xml_text(body)
            text, normalization = _prepare_source(extracted)
            intake = _engine_quality.make_intake(
                body.encode("utf-8"), "remote-text"
            )
            if (
                len(text) > _MIN_FULLTEXT_CHARS
                and _engine_quality.assess(text, intake)["usable_for_judgment"]
            ):
                details.update(intake=intake, normalization=normalization)
                return text, "fulltext", f"pmc-s3-xml:{pmcid}"
            details["acquisition_diagnostics"].append(
                f"PMC S3 JATS XML text was limited or poor for {pmcid}"
            )

    txt_key = f"{version_prefix}/{version_prefix}.txt"
    if txt_key in available_set:
        try:
            status, body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
                f"{_PMC_S3_BASE}/{txt_key}", cache=False, timeout=60
            )
        except _engine_budgets.BudgetExhaustedError:
            raise
        except RuntimeError as error:
            details["acquisition_diagnostics"].append(
                f"PMC S3 TXT fetch failed for {pmcid}: {error}"
            )
            status, body = 0, ""
        if status == 200 and isinstance(body, str):
            text, normalization = _prepare_source(body)
            intake = _engine_quality.make_intake(
                body.encode("utf-8"), "remote-text"
            )
            if (
                len(text) > _MIN_FULLTEXT_CHARS
                and _engine_quality.assess(text, intake)["usable_for_judgment"]
            ):
                details.update(intake=intake, normalization=normalization)
                return text, "fulltext", f"pmc-s3-txt:{pmcid}"
            details["acquisition_diagnostics"].append(
                f"PMC S3 TXT extraction was limited or poor for {pmcid}"
            )

    pdf_key = f"{version_prefix}/{version_prefix}.pdf"
    if pdf_key in available_set:
        pdf = _engine_persistence._cache_file(  # noqa: SLF001 - internal engine helper
            "pdf",
            _engine_identifiers._cache_key(cid) + ".pdf",  # noqa: SLF001 - internal engine helper
        )
        ok, reason = _download_pdf_checked(f"{_PMC_S3_BASE}/{pdf_key}", pdf)
        if ok:
            ingested = _ingest_downloaded_pdf(
                pdf, f"pmc-s3-pdf:{pmcid}", details, "PMC S3"
            )
            if ingested is not None:
                return ingested
        else:
            details["acquisition_diagnostics"].append(reason)
    return None


# %% OpenAlex Content API and Unpaywall helpers
_API_KEY_PARAM_RE = re.compile(r"(api_key=)[^&\s\"']+", re.IGNORECASE)


def _redact_api_key(message: str, api_key: str = "") -> str:
    """Scrub `api_key` query values and literal secrets from error strings."""
    redacted = _API_KEY_PARAM_RE.sub(r"\1REDACTED", message)
    if api_key:
        redacted = redacted.replace(api_key, "REDACTED")
        encoded = urllib.parse.quote(api_key, safe="")
        if encoded and encoded != api_key:
            redacted = redacted.replace(encoded, "REDACTED")
    return redacted


def _normalize_openalex_work_id(raw_id: str | None) -> str | None:
    """Extract a canonical `W<digits>` OpenAlex work ID."""
    if not raw_id:
        return None
    match = _OPENALEX_ID_RE.search(raw_id.strip())
    return match.group(1).upper() if match else None


def _openalex_content_fetch(
    raw_work_id: str | None, cid: str, details: dict[str, Any]
) -> tuple[str, str, str] | None:
    """Fetch `.pdf` or `.grobid-xml` from OpenAlex Content API."""
    work_id = _normalize_openalex_work_id(raw_work_id)
    if not work_id:
        return None
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if not api_key:
        return None
    details.setdefault("acquisition_diagnostics", [])
    if _is_openalex_quota_exhausted():
        details["acquisition_diagnostics"].append(
            "OpenAlex Content API skipped: daily quota exhausted"
        )
        return None

    params: dict[str, str] = {"api_key": api_key}
    mailto = (
        os.environ.get("CITE_CHECK_MAILTO", "").strip()
        or _engine_credentials._mailto()  # noqa: SLF001 - internal engine helper
    )
    if mailto:
        params["mailto"] = mailto
    query = urllib.parse.urlencode(params)

    pdf_base = f"{_OPENALEX_CONTENT_BASE}/{work_id}.pdf"
    try:
        status, data, resp_headers = _http_with_headers(
            f"{pdf_base}?{query}",
            headers={"Accept": "application/pdf,*/*"},
            timeout=120,
            binary=True,
            max_bytes=_engine_config.MAX_PDF_BYTES,
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        safe_error = _redact_api_key(str(error), api_key)
        details["acquisition_diagnostics"].append(
            f"OpenAlex Content API PDF failed ({safe_error}) for {work_id}"
        )
        status, data, resp_headers = 0, b"", {}
    if _update_openalex_quota(resp_headers, status):
        details["acquisition_diagnostics"].append(
            "OpenAlex Content API quota exhausted (x-ratelimit-remaining=0)"
        )
    if (
        status == 200
        and isinstance(data, bytes)
        and data.startswith(_PDF_MAGIC)
        and len(data) <= _engine_config.MAX_PDF_BYTES
    ):
        pdf = _engine_persistence._cache_file(  # noqa: SLF001 - internal engine helper
            "pdf",
            _engine_identifiers._cache_key(cid) + ".pdf",  # noqa: SLF001 - internal engine helper
        )
        _engine_persistence._atomic_write(pdf, data)  # noqa: SLF001 - internal engine helper
        ingested = _ingest_downloaded_pdf(
            pdf, f"openalex-content-pdf:{work_id}", details, "OpenAlex Content"
        )
        if ingested is not None:
            return ingested
    elif status != 0:
        details["acquisition_diagnostics"].append(
            _classify_pdf_failure(pdf_base, status, data)
        )

    if _is_openalex_quota_exhausted():
        return None

    xml_base = f"{_OPENALEX_CONTENT_BASE}/{work_id}.grobid-xml"
    try:
        status, body, resp_headers = _http_with_headers(
            f"{xml_base}?{query}",
            headers={"Accept": "application/xml,text/xml,*/*"},
            timeout=60,
            binary=False,
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        safe_error = _redact_api_key(str(error), api_key)
        details["acquisition_diagnostics"].append(
            f"OpenAlex Content API XML failed ({safe_error}) for {work_id}"
        )
        return None
    if _update_openalex_quota(resp_headers, status):
        details["acquisition_diagnostics"].append(
            "OpenAlex Content API quota exhausted (x-ratelimit-remaining=0)"
        )
    if status == 200 and isinstance(body, str):
        extracted = _engine_pdf_cleaning.extract_grobid_xml_text(body)
        text, normalization = _prepare_source(extracted)
        intake = _engine_quality.make_intake(
            body.encode("utf-8"), "remote-text"
        )
        if (
            len(text) > _MIN_FULLTEXT_CHARS
            and _engine_quality.assess(text, intake)["usable_for_judgment"]
        ):
            details.update(intake=intake, normalization=normalization)
            return text, "fulltext", f"openalex-content-xml:{work_id}"
        details["acquisition_diagnostics"].append(
            f"OpenAlex Content GROBID XML text was poor for {work_id}"
        )
    return None


def _unpaywall_lookup(
    doi: str, details: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Query Unpaywall for OA PDF and landing URLs when credentials are set."""
    env_mailto = os.environ.get("CITE_CHECK_MAILTO", "").strip()
    env_oa_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if not env_mailto and not env_oa_key:
        return [], []
    email = env_mailto or _engine_credentials._mailto()  # noqa: SLF001 - internal engine helper
    if not email:
        details["acquisition_diagnostics"].append(
            "Unpaywall skipped: set CITE_CHECK_MAILTO for Unpaywall email param"
        )
        return [], []

    encoded_doi = urllib.parse.quote(doi, safe="")
    url = (
        f"{_UNPAYWALL_BASE}/{encoded_doi}?"
        + urllib.parse.urlencode({"email": email})
    )
    try:
        status, payload = _engine_transport._get_json(url, timeout=20)  # noqa: SLF001 - internal engine helper
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(
            f"Unpaywall lookup failed: {error}"
        )
        return [], []
    if status != 200 or not isinstance(payload, dict):
        return [], []

    pdf_urls: list[str] = []
    landing_urls: list[str] = []
    locations: list[Any] = []
    if isinstance(payload.get("best_oa_location"), dict):
        locations.append(payload["best_oa_location"])
    if isinstance(payload.get("oa_locations"), list):
        locations.extend(payload["oa_locations"])
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        pdf_link = loc.get("url_for_pdf")
        if isinstance(pdf_link, str) and pdf_link.strip():
            pdf_urls.append(pdf_link.strip())
        landing_link = loc.get("url_for_landing_page")
        if isinstance(landing_link, str) and landing_link.strip():
            landing_urls.append(landing_link.strip())
    return list(dict.fromkeys(pdf_urls)), list(dict.fromkeys(landing_urls))


# %% Publisher landing-page deterministic PDF discovery
def _landing_page_pdf_fetch(
    landing_urls: Sequence[str],
    tried_pdfs: set[str],
    cid: str,
    details: dict[str, Any],
) -> tuple[str, str, str] | None:
    """Discover PDF URLs via `<meta name="citation_pdf_url">` and fetch."""
    pdf_dest = _engine_persistence._cache_file(  # noqa: SLF001 - internal engine helper
        "pdf",
        _engine_identifiers._cache_key(cid) + ".pdf",  # noqa: SLF001 - internal engine helper
    )
    attempted_pages = 0
    for landing_url in dict.fromkeys(landing_urls):
        if attempted_pages >= 2:
            break
        parsed = urllib.parse.urlparse(landing_url)
        if parsed.scheme.lower() not in ("http", "https"):
            continue
        if (parsed.hostname or "").lower() in _NON_LANDING_HOSTS:
            continue
        attempted_pages += 1
        try:
            status, body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
                landing_url,
                cache=False,
                timeout=30,
                headers={"Accept": "text/html,application/xhtml+xml,*/*"},
            )
        except _engine_budgets.BudgetExhaustedError:
            raise
        except RuntimeError as error:
            details["acquisition_diagnostics"].append(
                f"Landing-page fetch failed for {landing_url}: {error}"
            )
            continue
        if status != 200 or not isinstance(body, str):
            details["acquisition_diagnostics"].append(
                f"Landing-page fetch returned HTTP {status} for {landing_url}"
            )
            continue

        discovered = _engine_pdf_cleaning.extract_citation_pdf_urls(
            body, landing_url
        )
        for pdf_url in discovered[:3]:
            if pdf_url in tried_pdfs:
                continue
            tried_pdfs.add(pdf_url)
            ok, reason = _download_pdf_checked(pdf_url, pdf_dest)
            if ok:
                ingested = _ingest_downloaded_pdf(
                    pdf_dest,
                    f"landing-pdf:{pdf_url}",
                    details,
                    "Landing-page",
                )
                if ingested is not None:
                    return ingested
            else:
                details["acquisition_diagnostics"].append(reason)
    return None


# %% [markdown]
# ## Full OA Acquisition Cascade and GitHub Support Text
#
# Coordinates the complete OA cascade while preserving arXiv version pinning
# and GitHub pinned-commit README fetching.


# %% arXiv acquisition cascade
def _obtain_arxiv_text(
    rec: Mapping[str, Any], cid: str, details: dict[str, Any]
) -> tuple[str, str, str] | None:
    """Try arXiv HTML, arXiv PDF, `export.arxiv.org`, and GCS mirror."""
    pinned_version = rec.get("arxiv_version")
    arxiv_base = rec["arxiv"]
    arxiv_id = pinned_version or arxiv_base

    try:
        status, body = _engine_transport._http(  # noqa: SLF001 - internal engine helper
            f"https://arxiv.org/html/{arxiv_id}", cache=False, timeout=60
        )
    except _engine_budgets.BudgetExhaustedError:
        raise
    except RuntimeError as error:
        details["acquisition_diagnostics"].append(str(error))
        status, body = 0, ""

    if status == 200 and isinstance(body, str) and "ltx_document" in body:
        text, normalization = _prepare_source(_html_to_text(body))
        intake = _engine_quality.make_intake(
            body.encode("utf-8"), "remote-text"
        )
        if (
            len(text) > _MIN_FULLTEXT_CHARS
            and _engine_quality.assess(text, intake)["usable_for_judgment"]
        ):
            details.update(intake=intake, normalization=normalization)
            return text, "fulltext", "arxiv-html"
        details["acquisition_diagnostics"].append(
            "arXiv HTML text was limited or poor"
        )

    pdf = _engine_persistence._cache_file(  # noqa: SLF001 - internal engine helper
        "pdf",
        _engine_identifiers._cache_key(cid) + ".pdf",  # noqa: SLF001 - internal engine helper
    )
    _last_pdf_failure.reason = None
    if _download_pdf(f"https://arxiv.org/pdf/{arxiv_id}", pdf):
        ingested = _ingest_downloaded_pdf(pdf, "arxiv-pdf", details, "arXiv")
        if ingested is not None:
            return ingested
    else:
        details["acquisition_diagnostics"].append(
            getattr(_last_pdf_failure, "reason", None)
            or (
                "arXiv PDF download unavailable, incomplete, oversized or "
                "invalid"
            )
        )

    export_url = f"https://export.arxiv.org/pdf/{arxiv_id}.pdf"
    ok, reason = _download_pdf_checked(export_url, pdf)
    if ok:
        ingested = _ingest_downloaded_pdf(
            pdf, "arxiv-export-pdf", details, "arXiv export"
        )
        if ingested is not None:
            return ingested
    else:
        details["acquisition_diagnostics"].append(reason)

    if _fetch_arxiv_gcs_pdf(arxiv_base, pinned_version, pdf, details):
        ingested = _ingest_downloaded_pdf(
            pdf, "arxiv-gcs-pdf", details, "arXiv GCS"
        )
        if ingested is not None:
            return ingested

    return None


# %% Main remote acquisition orchestrator
def _obtain_text(
    rec: Mapping[str, Any],
    cid: str,
    details: dict[str, Any] | None = None,
) -> tuple[str, str, str | None]:
    """Acquire full text via the OA cascade, falling back to abstract or none.

    Cascade order: GitHub README -> arXiv (HTML, PDF, export, GCS; strictly
    pinned when `arxiv_version` is set) -> known PMC S3 -> registry `pdf_urls`
    -> PMC `idconv` + S3 -> OpenAlex Content API -> Unpaywall -> publisher
    landing-page `<meta name="citation_pdf_url">` -> abstract -> none.
    """
    details = details if details is not None else {}
    details.setdefault("acquisition_diagnostics", [])
    if rec.get("github"):
        text, basis, source = _github_text(rec)
        details["intake"] = _engine_quality.make_intake(
            text.encode("utf-8"),
            "remote-text" if basis == "readme" else "abstract",
        )
        return text, basis, source

    if (
        rec.get("doi")
        and not rec.get("arxiv_version")
        and (
            not rec.get("arxiv")
            or not rec.get("abstract")
            or not rec.get("pdf_urls")
        )
    ):
        try:
            oa = _engine_registry_clients._openalex_get(  # noqa: SLF001 - internal engine helper
                "https://doi.org/" + rec["doi"]
            )
        except _engine_budgets.BudgetExhaustedError:
            raise
        except RuntimeError:
            oa = None
        if oa:
            rec = _engine_resolution._merge_records(rec, oa)  # noqa: SLF001 - internal engine helper
            _engine_persistence._record_cache_put(rec)  # noqa: SLF001 - internal engine helper

    if rec.get("arxiv"):
        arxiv_hit = _obtain_arxiv_text(rec, cid, details)
        if arxiv_hit is not None:
            return arxiv_hit

    if rec.get("arxiv_version"):
        return "", "none", f"arxiv:{rec['arxiv_version']} unavailable"

    tried_pmc = False
    direct_pmcid = _extract_pmcid_from_record(rec)
    if direct_pmcid:
        tried_pmc = True
        pmc_hit = _pmc_s3_fetch(direct_pmcid, cid, details)
        if pmc_hit is not None:
            return pmc_hit

    pdf = _engine_persistence._cache_file(  # noqa: SLF001 - internal engine helper
        "pdf",
        _engine_identifiers._cache_key(cid) + ".pdf",  # noqa: SLF001 - internal engine helper
    )
    tried_pdfs: set[str] = set()
    for url in rec.get("pdf_urls") or []:
        tried_pdfs.add(url)
        _last_pdf_failure.reason = None
        if _download_pdf(url, pdf):
            ingested = _ingest_downloaded_pdf(pdf, url, details, "Open")
            if ingested is not None:
                return ingested
        else:
            details["acquisition_diagnostics"].append(
                getattr(_last_pdf_failure, "reason", None)
                or (
                    "Open PDF download unavailable, incomplete, oversized or "
                    "invalid"
                )
            )

    can_probe_doi_oa = bool(
        rec.get("url")
        or rec.get("openalex")
        or rec.get("pmcid")
        or rec.get("pmid")
        or not rec.get("pdf_urls")
    )

    if not tried_pmc:
        pmcid: str | None = None
        if rec.get("pmid"):
            pmcid = _pmc_idconv(str(rec["pmid"]), "pmid", details)
        elif rec.get("doi") and can_probe_doi_oa:
            pmcid = _pmc_idconv(str(rec["doi"]), "doi", details)
        if pmcid:
            pmc_hit = _pmc_s3_fetch(pmcid, cid, details)
            if pmc_hit is not None:
                return pmc_hit

    if rec.get("openalex"):
        oa_content_hit = _openalex_content_fetch(
            rec.get("openalex"), cid, details
        )
        if oa_content_hit is not None:
            return oa_content_hit

    landing_urls: list[str] = []
    if isinstance(rec.get("url"), str) and rec["url"].strip():
        landing_urls.append(rec["url"].strip())

    if rec.get("doi") and can_probe_doi_oa:
        upw_pdfs, upw_landings = _unpaywall_lookup(str(rec["doi"]), details)
        for url in upw_pdfs:
            if url in tried_pdfs:
                continue
            tried_pdfs.add(url)
            ok, reason = _download_pdf_checked(url, pdf)
            if ok:
                ingested = _ingest_downloaded_pdf(
                    pdf, f"unpaywall:{url}", details, "Unpaywall"
                )
                if ingested is not None:
                    return ingested
            else:
                details["acquisition_diagnostics"].append(reason)
        landing_urls.extend(upw_landings)

    if landing_urls:
        landing_hit = _landing_page_pdf_fetch(
            landing_urls, tried_pdfs, cid, details
        )
        if landing_hit is not None:
            return landing_hit

    if rec.get("abstract"):
        abstract_text = rec.get("title", "") + "\n\n" + rec["abstract"]
        details["intake"] = _engine_quality.make_intake(
            abstract_text.encode("utf-8"), "abstract"
        )
        source = ",".join(rec.get("registries") or [rec["registry"]])
        return abstract_text, "abstract", source
    return "", "none", None


# %% GitHub repository text helper
def _github_text(rec: Mapping[str, Any]) -> tuple[str, str, str | None]:
    """Fetch a repository's README, description, and CITATION.cff abstract."""
    repo = rec.get("repo") or {}
    full = repo.get("full_name") or rec["github"]
    head = "\n\n".join(
        part
        for part in dict.fromkeys([
            rec.get("title", ""),
            repo.get("description") or "",
            rec.get("abstract") or "",
        ])
        if part
    )
    query = (
        "?" + urllib.parse.urlencode({"ref": rec["pinned_sha"]})
        if rec.get("pinned_sha")
        else ""
    )
    status, body = _engine_registry_clients._gh_api(  # noqa: SLF001 - internal engine helper
        f"/repos/{full}/readme{query}",
        accept="application/vnd.github.html+json",
    )
    readme = _tidy_text(_html_to_text(body)) if status == 200 else ""
    if len(readme) > 200:
        ref_label = rec.get("pinned_sha", "HEAD")
        return (
            head + "\n\n" + readme,
            "readme",
            f"github-readme:{full}@{ref_label}",
        )
    if head.strip():
        return head, "abstract", f"github:{full}"
    return "", "none", None


# %% [markdown]
# ## Local `pdf_dir` Matching for Paywalled-PDF Ingestion
#
# Matches `<key>.pdf` / sanitized-ID `.pdf` (and high-similarity title-matched
# `.pdf` for unpinned works) in a caller-supplied directory.


# %% Local PDF directory matcher
def _stem_variants(raw_value: str) -> set[str]:
    """Generate lowercase filename stem variants for an identifier or key."""
    cleaned = raw_value.strip()
    if not cleaned:
        return set()
    variants = {
        cleaned.lower(),
        _engine_identifiers._slug(cleaned).lower(),  # noqa: SLF001 - internal engine helper
        re.sub(r"[^A-Za-z0-9]+", "_", cleaned).strip("_").lower(),
        re.sub(r"[^A-Za-z0-9]+", "-", cleaned).strip("-").lower(),
    }
    if ":" in cleaned:
        _, suffix = cleaned.split(":", 1)
        if suffix.strip():
            variants.update(_stem_variants(suffix))
    return {item for item in variants if item}


def _find_local_pdf_in_dir(
    pdf_dir: str,
    identifier: str,
    rec: Mapping[str, Any],
    cid: str,
) -> str | None:
    """Locate a matching local PDF in `pdf_dir` by ID/key or high title match.

    Strictly honors `arxiv_version` pinning: when a specific arXiv version is
    requested, only filenames carrying that exact version stem are accepted.
    """
    entries: list[tuple[str, str]] = []
    for name in sorted(os.listdir(pdf_dir)):
        if not name.lower().endswith(".pdf"):
            continue
        full_path = os.path.join(pdf_dir, name)
        if os.path.isfile(full_path):
            entries.append((name[:-4], full_path))
    if not entries:
        return None

    pinned_version = rec.get("arxiv_version")
    candidate_stems: set[str] = set()
    if pinned_version:
        for val in (
            pinned_version,
            f"arXiv:{pinned_version}",
            cid,
        ):
            candidate_stems.update(_stem_variants(str(val)))
    else:
        raw_values = [
            identifier,
            cid,
            _engine_identifiers._canonical(rec),  # noqa: SLF001 - internal engine helper
            rec.get("key"),
            rec.get("doi"),
            rec.get("arxiv"),
            rec.get("bibcode"),
            rec.get("openalex"),
            rec.get("inspire"),
            rec.get("pmcid"),
            rec.get("pmid"),
        ]
        for val in raw_values:
            if isinstance(val, str) and val.strip():
                candidate_stems.update(_stem_variants(val))

    for stem, full_path in entries:
        if stem.lower() in candidate_stems or (
            _engine_identifiers._slug(stem).lower() in candidate_stems  # noqa: SLF001 - internal engine helper
        ):
            return full_path

    if pinned_version:
        return None

    title = rec.get("title")
    if isinstance(title, str) and len(title.split()) >= 3:
        best_path: str | None = None
        best_score = 0.0
        for stem, full_path in entries:
            if len(stem) < 15:
                continue
            as_title = re.sub(r"[_\-]+", " ", stem).strip()
            score = _engine_text._title_sim(as_title, title)  # noqa: SLF001 - internal engine helper
            if score >= 0.85 and score > best_score:
                best_score = score
                best_path = full_path
        if best_path is not None:
            return best_path
    return None


def _file_sha256(path: str) -> str | None:
    """Compute bounded SHA-256 hex digest of a local PDF file."""
    try:
        raw = _engine_quality.read_bytes(path, _engine_config.MAX_PDF_BYTES)
    except (OSError, _engine_quality.SourceLimitError):
        return None
    return hashlib.sha256(raw).hexdigest()


# %% [markdown]
# ## Public Tools: `fetch_text`, `find_passages`, and Snapshot Identity
#
# Preserves all existing public signatures and snapshot immutability while
# adding optional `pdf_dir: str = ""` support to `fetch_text`.


# %% fetch_text public entrypoint
def fetch_text(
    identifier: str,
    pdf_path: str | None = None,
    text_path: str | None = None,
    refresh: bool = False,
    max_chars: int = 0,
    version: str | None = None,
    pdf_dir: str = "",
) -> dict[str, Any]:
    """Acquire and cache immutable source text for claim-support checking.

    Tries local copies (`text_path`, `pdf_path`, or a matched file in
    `pdf_dir`), then the open-access cascade (arXiv HTML/PDF/export/GCS,
    PMC OA S3, registry PDF URLs, OpenAlex Content API, Unpaywall, publisher
    landing-page `citation_pdf_url`), falling back to abstract or none.
    GitHub repositories yield their README, description, and CITATION.cff
    abstract (`basis="readme"`).

    Args:
        identifier: Citation identifier (DOI, arXiv ID, bibcode, OpenAlex,
            INSPIRE, or GitHub `owner/repo`).
        pdf_path: Optional path to a local PDF copy of the work.
        text_path: Optional path to a local UTF-8 text copy of the work.
        refresh: When True, bypass any cached snapshot and re-acquire.
        max_chars: Nonnegative character count to inline in `text` (0 omits).
        version: Optional version pin (arXiv `vN` or GitHub ref/commit SHA).
        pdf_dir: Optional directory containing local PDFs named by citation
            key, sanitized identifier, or paper title for paywalled fallback.

    Returns:
        Snapshot metadata dictionary with `basis`, `source`, `chars`, `path`,
        `quality`, `text_sha256`, `abstract`, and optional `text` or `error`.
    """
    if type(max_chars) is not int or max_chars < 0:
        return {"error": "max_chars must be a nonnegative integer"}
    if not isinstance(pdf_dir, str):
        return {"error": "pdf_dir must be a string"}

    resolved_pdf_dir = ""
    if pdf_dir.strip():
        resolved_pdf_dir = os.path.abspath(os.path.expanduser(pdf_dir.strip()))
        if not os.path.isdir(resolved_pdf_dir):
            return {"error": f"{resolved_pdf_dir} not found"}

    rec = _engine_resolution._full_record(identifier)  # noqa: SLF001 - internal engine helper
    if rec is None:
        resolved = _engine_resolution.resolve_citation(identifier)
        reason = resolved.get("reason") or resolved.get("error")
        return {"error": f"cannot resolve {identifier}: {reason}"}
    try:
        rec = _engine_resolution._with_pin(rec, identifier, version)  # noqa: SLF001 - internal engine helper
    except (RuntimeError, ValueError) as exc:
        return {"error": str(exc)}

    cid = _engine_identifiers._text_identity(rec)  # noqa: SLF001 - internal engine helper
    tp, mp = _engine_persistence._text_paths(cid)  # noqa: SLF001 - internal engine helper
    meta = (
        None
        if (refresh or pdf_path or text_path)
        else _engine_persistence._load_text_meta(cid)  # noqa: SLF001 - internal engine helper
    )
    if meta and meta.get("basis") == "none":
        meta = None

    matched_dir_pdf: str | None = None
    if resolved_pdf_dir and not pdf_path and not text_path:
        matched_dir_pdf = _find_local_pdf_in_dir(
            resolved_pdf_dir, identifier, rec, cid
        )
        if matched_dir_pdf is not None:
            cached_sha = (
                (meta.get("intake") or {}).get("input_sha256")
                if isinstance(meta, dict)
                else None
            )
            current_sha = _file_sha256(matched_dir_pdf)
            if (
                meta is None
                or meta.get("basis") != "fulltext"
                or (current_sha is not None and cached_sha != current_sha)
            ):
                pdf_path = matched_dir_pdf
                meta = None

    if meta is None:
        details: dict[str, Any] = {}
        if resolved_pdf_dir and not pdf_path and not text_path:
            details.setdefault("acquisition_diagnostics", []).append(
                f"no matching PDF found in pdf_dir: {resolved_pdf_dir}"
            )
        try:
            if text_path or pdf_path:
                src = os.path.abspath(text_path or pdf_path or "")
                if not os.path.exists(src):
                    return {"error": f"{src} not found"}
                if text_path:
                    raw = _engine_quality.read_bytes(
                        src, _engine_config.MAX_SOURCE_TEXT_BYTES
                    )
                    text = raw.decode("utf-8", errors="replace")
                    intake = _engine_quality.make_intake(raw, "local-text")
                    text, normalization = _prepare_source(text)
                else:
                    pages, intake = _extract_pdf_pages(src)
                    text, normalization = _prepare_source("", pages=pages)
                basis = "fulltext"
                source: str | None = f"local:{os.path.basename(src)}"
                details.update(intake=intake, normalization=normalization)
            else:
                text, basis, source = _obtain_text(rec, cid, details=details)
            if (
                len(text.encode("utf-8"))
                > _engine_config.MAX_SOURCE_TEXT_BYTES
            ):
                raise _engine_quality.SourceLimitError(
                    "extracted source text exceeds byte limit"
                )
        except _engine_budgets.BudgetExhaustedError:
            raise
        except (RuntimeError, OSError, ValueError) as exc:
            return {"error": str(exc), "source_published": False}

        meta = {
            "id": _engine_identifiers._canonical(rec),  # noqa: SLF001 - internal engine helper
            "cache_id": cid,
            "requested_version": rec.get("requested_version")
            or rec.get("arxiv_version"),
            "basis": basis,
            "source": source,
            "chars": len(text),
            "fetched": _engine_persistence._now_iso(),  # noqa: SLF001 - internal engine helper
            "title": rec.get("title", ""),
            "extraction_version": _engine_config.TEXT_EXTRACTION_VERSION,
            "version": rec.get("pinned_sha") or rec.get("arxiv_version"),
        }
        meta.update(details)
        meta["quality"] = _engine_quality.current(meta, text)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        snapshot = os.path.join(os.path.dirname(tp), digest + ".txt")
        meta["text_sha256"] = digest
        with _engine_persistence._file_lock(tp):  # noqa: SLF001 - internal engine helper
            # Immutable snapshot first; metadata is the single commit point.
            _engine_persistence._atomic_write(snapshot, text)  # noqa: SLF001 - internal engine helper
            _engine_persistence._atomic_write(mp, json.dumps(meta))  # noqa: SLF001 - internal engine helper
        meta["path"] = snapshot

    try:
        current_text = _engine_quality.read_text(meta["path"])
    except (OSError, _engine_quality.SourceLimitError) as error:
        return {"error": str(error), "source_published": False}

    expected_digest = meta.get("text_sha256")
    if (
        expected_digest
        and hashlib.sha256(current_text.encode("utf-8")).hexdigest()
        != expected_digest
    ):
        return {"error": "source artifact changed during acquisition"}

    out = dict(meta)
    out["chars"] = len(current_text)
    out["quality"] = _engine_quality.current(meta, current_text)
    out["preview_truncated"] = False
    out["abstract"] = (
        "" if rec.get("arxiv_version") else (rec.get("abstract") or "")[:2500]
    )
    if max_chars and out["basis"] != "none":
        out["text"] = current_text[:max_chars]
        out["preview_truncated"] = len(out["text"]) < out["chars"]
    if out["basis"] == "none":
        out["note"] = (
            "no text obtainable — pass pdf_path= with your copy of the paper, "
            "or judge UNVERIFIABLE"
        )
    elif out["basis"] == "abstract":
        out["note"] = (
            "description only (the repository has no README)"
            if rec.get("github")
            else "abstract only (paywalled, no open-access copy found) — pass "
            "pdf_path= for a full-text check"
        )
    elif out["basis"] == "readme":
        out["note"] = (
            "repository README, description and CITATION.cff abstract — the "
            "code itself is not read; a claim about what the code does that "
            "its documentation does not state is UNVERIFIABLE"
        )
    return out


# %% Sentence splitting and passage retrieval
def _sentences(text: str) -> list[str]:
    """Split normalized source text into candidate sentences for retrieval."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        cleaned_para = re.sub(r"\s+", " ", para).strip()
        if len(cleaned_para) >= 20:
            out.extend(_engine_text._split_sentences(cleaned_para))  # noqa: SLF001 - internal engine helper
    return [sentence for sentence in out if len(sentence) >= 25]


def find_passages(
    identifier: str,
    claims: list[str] | str,
    k: int = 6,
    window: int = 2,
    version: str | None = None,
) -> dict[str, Any]:
    """Retrieve top-k sentence windows per claim plus abstract for judging.

    Args:
        identifier: Citation identifier to retrieve passages from.
        claims: Single claim string or list of claim strings.
        k: Maximum number of non-overlapping passages per claim.
        window: Number of consecutive sentences per passage window.
        version: Optional version pin (arXiv `vN` or GitHub ref/commit SHA).

    Returns:
        Dictionary with `id`, `basis`, `source`, `n_sentences`, `abstract`,
        `quality`, `retrieval_is_partial`, and `results`.
    """
    if (
        not isinstance(k, int)
        or isinstance(k, bool)
        or k < 1
        or not isinstance(window, int)
        or isinstance(window, bool)
        or window < 1
    ):
        return {"error": "k and window must be positive integers"}
    if not isinstance(claims, (list, str)) or not claims:
        return {"error": "claims must be a nonempty string or list of strings"}
    if isinstance(claims, str):
        claims = [claims]
    if any(not isinstance(claim, str) or not claim.strip() for claim in claims):
        return {"error": "claims must contain nonempty strings"}

    meta = fetch_text(identifier, version=version)
    if meta.get("error"):
        return meta
    text = ""
    if meta["basis"] != "none":
        text = _engine_quality.read_text(meta["path"])
    sents = _sentences(text)
    base: dict[str, Any] = {
        "id": meta["id"],
        "basis": meta["basis"],
        "source": meta.get("source"),
        "n_sentences": len(sents),
        "abstract": meta["abstract"],
        "quality": meta["quality"],
        "retrieval_is_partial": True,
    }
    if not sents:
        return dict(
            base,
            results=[{"claim": claim, "passages": []} for claim in claims],
            note=meta.get("note") or "no sentences to search",
        )
    words = [set(_engine_text._content_words(sentence)) for sentence in sents]  # noqa: SLF001 - internal engine helper
    num_sents = len(sents)
    df: collections.Counter[str] = collections.Counter()
    for word_set in words:
        df.update(word_set)

    def idf(word: str) -> float:
        return math.log((num_sents + 1) / (df.get(word, 0) + 1)) + 1

    results: list[dict[str, Any]] = []
    for claim in claims:
        claim_words = _engine_text._content_words(claim)  # noqa: SLF001 - internal engine helper
        claim_set = set(claim_words)
        bigrams = set(zip(claim_words, claim_words[1:]))
        scored: list[tuple[float, int]] = []
        for idx in range(num_sents):
            win: set[str] = set()
            for part in words[idx : idx + window]:
                win.update(part)
            score = sum(idf(word) for word in claim_set if word in win)
            if score and bigrams:
                window_text = " ".join(
                    _engine_text._content_words(  # noqa: SLF001 - internal engine helper
                        " ".join(sents[idx : idx + window])
                    )
                )
                score += 2 * sum(
                    1 for first, second in bigrams
                    if f"{first} {second}" in window_text
                )
            scored.append((score, idx))
        scored.sort(reverse=True)
        chosen: list[dict[str, Any]] = []
        used: set[int] = set()
        for score, idx in scored:
            if score <= 0 or len(chosen) >= k:
                break
            if any(pos in used for pos in range(idx, idx + window)):
                continue
            used.update(range(idx, idx + window))
            chosen.append({
                "score": round(score, 2),
                "at": idx,
                "text": " ".join(sents[idx : idx + window]),
            })
        results.append({"claim": claim, "passages": chosen})
    return dict(base, results=results)


# %% Snapshot identity lookup
def _current_source_identity(
    identifier: str,
) -> _engine_models.SourceSnapshot | None:
    """Return the current bound `SourceSnapshot` for a cached identifier."""
    meta = _engine_persistence._load_text_meta(identifier)  # noqa: SLF001 - internal engine helper
    if meta is None:
        return None
    try:
        return _engine_identifiers._source_identity(  # noqa: SLF001 - internal engine helper
            meta, _engine_quality.read_text(meta["path"])
        )
    except (OSError, _engine_quality.SourceLimitError):
        return None
