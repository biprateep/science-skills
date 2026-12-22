"""Thin read-only topical literature discovery adapter for Deep Review.

Powers ScholarPeer's Literature Expander, Sub-Domain Historian, and Baseline
Scout with mechanical temporal cutoffs (``publication_date <= cutoff_date``),
citation-count sorting, abstract reconstruction, and 1-hop OpenAlex citation
graph expansion.

Citation existence, retraction checks, BibTeX exports, and claim-support
grounding belong strictly to ``cite-check`` (see ``cite_bridge.py``). Every
candidate paper recommended in a review must be verified via
:func:`verify_suggestions` (which delegates to ``cite_bridge.resolve_citation``)
before entering the final ledger.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import os
import re
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree as ET

from deep_review_engine import cite_bridge

_OPENALEX_WORKS_URL = "https://api.openalex.org/works"
_ARXIV_API_URL = "http://export.arxiv.org/api/query"
_S2_SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
_ARXIV_NS = {"atom": "http://www.w3.org/2005/Atom"}
_CUTOFF_RE = re.compile(r"^\d{4}(?:-\d{2}-\d{2})?$")
_USER_AGENT = "research-harness-deep-review/0.1 (mailto:polite@openalex.org)"

_THROTTLE_LOCK = threading.Lock()
_LAST_REQUEST_TIME: dict[str, float] = {}
_MIN_INTERVALS: Mapping[str, float] = {
    "openalex": 0.12,
    "arxiv": 1.0,
    "semanticscholar": 0.5,
}


def normalize_cutoff_date(cutoff_date: str | None) -> str | None:
    """Validates and normalizes a ``YYYY`` or ``YYYY-MM-DD`` cutoff string.

    Args:
      cutoff_date: Optional upper bound on publication date.

    Returns:
      Canonical ``YYYY-MM-DD`` cutoff string, or ``None`` if unset.
    """
    if cutoff_date is None or not cutoff_date.strip():
        return None
    cleaned = cutoff_date.strip()
    if not _CUTOFF_RE.match(cleaned):
        raise ValueError(
            f"cutoff_date must be YYYY or YYYY-MM-DD, got {cutoff_date!r}"
        )
    if len(cleaned) == 4:
        return f"{cleaned}-12-31"
    return cleaned


def _within_cutoff(
    pub_date: str | None,
    year: int | None,
    cutoff_date: str | None,
) -> bool:
    """Returns True when a paper's date does not exceed ``cutoff_date``."""
    if cutoff_date is None:
        return True
    cutoff_year = int(cutoff_date[:4])
    if pub_date and re.match(r"^\d{4}-\d{2}-\d{2}", pub_date):
        return pub_date[:10] <= cutoff_date
    if year is not None:
        return year <= cutoff_year
    return False


def decode_inverted_index(
    inverted_index: Mapping[str, Sequence[int]] | None,
) -> str:
    """Reconstructs plain-text abstract from OpenAlex's inverted index.

    Args:
      inverted_index: Mapping of word tokens to 0-based word positions.

    Returns:
      Reconstructed space-joined abstract string (empty if absent).
    """
    if not inverted_index:
        return ""
    positioned: list[tuple[int, str]] = []
    for word, slots in inverted_index.items():
        if not isinstance(slots, Sequence) or isinstance(slots, str):
            continue
        for pos in slots:
            if isinstance(pos, int) and pos >= 0:
                positioned.append((pos, str(word)))
    positioned.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in positioned)


def _polite_wait(provider: str) -> None:
    """Enforces a minimal per-provider request interval across threads."""
    interval = _MIN_INTERVALS.get(provider, 0.2)
    with _THROTTLE_LOCK:
        now = time.monotonic()
        last = _LAST_REQUEST_TIME.get(provider, 0.0)
        wait_s = interval - (now - last)
        if wait_s > 0.0:
            time.sleep(wait_s)
        _LAST_REQUEST_TIME[provider] = time.monotonic()


def _http_get_text(
    url: str,
    provider: str,
    headers: Mapping[str, str] | None = None,
    timeout_seconds: float = 15.0,
) -> str:
    """Executes a rate-limited stdlib HTTP GET and returns UTF-8 text."""
    _polite_wait(provider)
    req_headers = {"User-Agent": _USER_AGENT}
    if headers is not None:
        req_headers.update(headers)
    request = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(request, timeout=timeout_seconds) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _extract_openalex_record(item: Mapping[str, Any]) -> dict[str, Any]:
    """Normalizes one OpenAlex work JSON record into a discovery summary."""
    raw_id = str(item.get("id") or "")
    openalex_id = raw_id.rsplit("/", 1)[-1] if "/" in raw_id else raw_id
    doi_raw = str(item.get("doi") or "")
    doi = re.sub(r"^https?://doi\.org/", "", doi_raw, flags=re.IGNORECASE)
    authors = [
        str(auth.get("author", {}).get("display_name") or "").strip()
        for auth in item.get("authorships", ())
        if isinstance(auth, Mapping)
    ]
    venue = ""
    primary_loc = item.get("primary_location")
    if isinstance(primary_loc, Mapping):
        source = primary_loc.get("source")
        if isinstance(source, Mapping):
            venue = str(source.get("display_name") or "").strip()
    return {
        "source": "openalex",
        "openalex_id": openalex_id,
        "identifier": f"doi:{doi}" if doi else openalex_id,
        "doi": doi or None,
        "title": str(item.get("display_name") or item.get("title") or ""),
        "authors": [name for name in authors if name][:8],
        "year": item.get("publication_year"),
        "publication_date": item.get("publication_date"),
        "venue": venue,
        "cited_by_count": int(item.get("cited_by_count") or 0),
        "abstract": decode_inverted_index(item.get("abstract_inverted_index")),
        "referenced_works": [
            str(ref).rsplit("/", 1)[-1]
            for ref in item.get("referenced_works", ())[:20]
        ],
        "verified_via_cite_check": False,
    }


def search_openalex(
    query: str | None = None,
    cutoff_date: str | None = None,
    sort: str = "relevance",
    seed_openalex_id: str | None = None,
    max_results: int = 10,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Queries OpenAlex ``/works`` with server-side cutoff & citation options.

    Args:
      query: Free-text topic search query, or ``None`` when expanding citations.
      cutoff_date: Optional ``YYYY`` or ``YYYY-MM-DD`` publication ceiling.
      sort: ``"relevance"``, ``"citations"``, or ``"recent"``.
      seed_openalex_id: Optional OpenAlex work ID (e.g., ``"W2741809807"``) for
        1-hop ``cites:<id>`` expansion.
      max_results: Maximum works to return (clamped to 1..50).
      timeout_seconds: HTTP timeout in seconds.

    Returns:
      List of normalized work dictionaries filtered to ``<= cutoff_date``.
    """
    cutoff = normalize_cutoff_date(cutoff_date)
    per_page = max(1, min(int(max_results), 50))
    params: dict[str, str] = {"per-page": str(per_page)}
    filters: list[str] = []
    if query and query.strip():
        params["search"] = query.strip()
    if seed_openalex_id and seed_openalex_id.strip():
        clean_id = seed_openalex_id.strip().rsplit("/", 1)[-1]
        filters.append(f"cites:{clean_id}")
    if cutoff is not None:
        filters.append(f"to_publication_date:{cutoff}")
    if filters:
        params["filter"] = ",".join(filters)
    sort_map = {
        "citations": "cited_by_count:desc",
        "recent": "publication_date:desc",
    }
    if sort in sort_map:
        params["sort"] = sort_map[sort]
    mailto = os.environ.get("CITE_CHECK_MAILTO", "").strip()
    if mailto:
        params["mailto"] = mailto

    url = f"{_OPENALEX_WORKS_URL}?{urllib.parse.urlencode(params)}"
    payload = json.loads(
        _http_get_text(url, "openalex", timeout_seconds=timeout_seconds)
    )
    results: list[dict[str, Any]] = []
    for item in payload.get("results", ()):
        if not isinstance(item, Mapping):
            continue
        record = _extract_openalex_record(item)
        if _within_cutoff(record["publication_date"], record["year"], cutoff):
            results.append(record)
    return results


def search_arxiv(
    query: str,
    cutoff_date: str | None = None,
    max_results: int = 10,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Queries arXiv ``all:`` full-text/topic search with cutoff filtering.

    Args:
      query: Topic or keyword query string.
      cutoff_date: Optional ``YYYY`` or ``YYYY-MM-DD`` publication ceiling.
      max_results: Maximum entries to return (clamped to 1..30).
      timeout_seconds: HTTP timeout in seconds.

    Returns:
      List of normalized arXiv work dictionaries filtered to ``<= cutoff_date``.
    """
    cutoff = normalize_cutoff_date(cutoff_date)
    limit = max(1, min(int(max_results), 30))
    params = urllib.parse.urlencode(
        {
            "search_query": f"all:{query.strip()}",
            "start": "0",
            "max_results": str(limit),
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
    )
    xml_text = _http_get_text(
        f"{_ARXIV_API_URL}?{params}",
        "arxiv",
        timeout_seconds=timeout_seconds,
    )
    root = ET.fromstring(xml_text)
    records: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ARXIV_NS):
        raw_id = (entry.findtext("atom:id", "", _ARXIV_NS) or "").strip()
        arxiv_id = raw_id.rsplit("/abs/", 1)[-1] if "/abs/" in raw_id else ""
        published = (
            entry.findtext("atom:published", "", _ARXIV_NS) or ""
        ).strip()
        pub_date = published[:10] if len(published) >= 10 else None
        year = (
            int(pub_date[:4]) if pub_date and pub_date[:4].isdigit() else None
        )
        if not _within_cutoff(pub_date, year, cutoff):
            continue
        title = " ".join(
            (entry.findtext("atom:title", "", _ARXIV_NS) or "").split()
        )
        abstract = " ".join(
            (entry.findtext("atom:summary", "", _ARXIV_NS) or "").split()
        )
        authors = [
            (author.findtext("atom:name", "", _ARXIV_NS) or "").strip()
            for author in entry.findall("atom:author", _ARXIV_NS)
        ]
        records.append(
            {
                "source": "arxiv",
                "arxiv_id": arxiv_id,
                "identifier": f"arXiv:{arxiv_id}" if arxiv_id else raw_id,
                "doi": None,
                "title": title,
                "authors": [name for name in authors if name][:8],
                "year": year,
                "publication_date": pub_date,
                "venue": "arXiv",
                "cited_by_count": None,
                "abstract": abstract,
                "verified_via_cite_check": False,
            }
        )
    return records


def search_semantic_scholar(
    query: str,
    cutoff_date: str | None = None,
    max_results: int = 10,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Queries Semantic Scholar API when ``SEMANTIC_SCHOLAR_API_KEY`` is set.

    Args:
      query: Topic search query.
      cutoff_date: Optional ``YYYY`` or ``YYYY-MM-DD`` publication ceiling.
      max_results: Maximum entries to return (clamped to 1..30).
      timeout_seconds: HTTP timeout in seconds.

    Returns:
      List of normalized Semantic Scholar records, or empty list if no key.
    """
    api_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
    if not api_key:
        return []
    cutoff = normalize_cutoff_date(cutoff_date)
    limit = max(1, min(int(max_results), 30))
    params: dict[str, str] = {
        "query": query.strip(),
        "limit": str(limit),
        "fields": (
            "title,authors,year,publicationDate,venue,citationCount,"
            "abstract,externalIds"
        ),
    }
    if cutoff is not None:
        params["year"] = f"-{cutoff[:4]}"
    url = f"{_S2_SEARCH_URL}?{urllib.parse.urlencode(params)}"
    payload = json.loads(
        _http_get_text(
            url,
            "semanticscholar",
            headers={"x-api-key": api_key},
            timeout_seconds=timeout_seconds,
        )
    )
    records: list[dict[str, Any]] = []
    for item in payload.get("data", ()):
        if not isinstance(item, Mapping):
            continue
        pub_date = item.get("publicationDate")
        year = item.get("year")
        if not _within_cutoff(pub_date, year, cutoff):
            continue
        ext_ids = item.get("externalIds") or {}
        doi = ext_ids.get("DOI") if isinstance(ext_ids, Mapping) else None
        arxiv_id = (
            ext_ids.get("ArXiv") if isinstance(ext_ids, Mapping) else None
        )
        identifier = (
            f"doi:{doi}"
            if doi
            else (
                f"arXiv:{arxiv_id}"
                if arxiv_id
                else f"s2:{item.get('paperId', '')}"
            )
        )
        authors = [
            str(author.get("name") or "").strip()
            for author in item.get("authors", ())
            if isinstance(author, Mapping)
        ]
        records.append(
            {
                "source": "semanticscholar",
                "identifier": identifier,
                "doi": doi,
                "arxiv_id": arxiv_id,
                "title": str(item.get("title") or ""),
                "authors": [name for name in authors if name][:8],
                "year": year,
                "publication_date": pub_date,
                "venue": str(item.get("venue") or ""),
                "cited_by_count": item.get("citationCount"),
                "abstract": str(item.get("abstract") or ""),
                "verified_via_cite_check": False,
            }
        )
    return records


def verify_suggestions(
    identifiers: Sequence[str],
    bridge: cite_bridge.CiteCheckBridge | None = None,
) -> dict[str, Any]:
    """Verifies candidate recommended papers via ``cite-check`` before citing.

    Args:
      identifiers: Candidate DOI, arXiv ID, or GitHub URLs to verify.
      bridge: Optional pre-initialized :class:`cite_bridge.CiteCheckBridge`.

    Returns:
      Dictionary containing ``ok``, ``verified`` records, ``unresolved`` IDs,
      and raw ``cite-check`` bridge output.
    """
    active_bridge = (
        bridge if bridge is not None else cite_bridge.CiteCheckBridge()
    )
    clean_ids = [item.strip() for item in identifiers if item and item.strip()]
    if not clean_ids:
        return {"ok": True, "verified": [], "unresolved": [], "raw": {}}
    if not active_bridge.available:
        return {
            "ok": False,
            "verified": [],
            "unresolved": clean_ids,
            "error": "cite-check bridge unavailable; cannot verify suggestions",
            "unverified_gap": (
                "[UNVERIFIED — REQUIRES CITE-CHECK VERIFICATION]"
            ),
        }
    response = active_bridge.resolve_citation(clean_ids)
    verified: list[dict[str, Any]] = []
    unresolved: list[str] = []
    raw_items = response.get("results") or response.get("items")
    if isinstance(raw_items, list):
        for entry in raw_items:
            if (
                isinstance(entry, Mapping)
                and entry.get("resolved") is not False
            ):
                verified.append(dict(entry))
            elif isinstance(entry, Mapping):
                unresolved.append(str(entry.get("identifier") or "unknown"))
    elif response.get("ok") and response.get("resolved") is not False:
        verified.append(dict(response))
    else:
        unresolved.extend(clean_ids)
    return {
        "ok": bool(verified) and not unresolved,
        "verified": verified,
        "unresolved": unresolved,
        "raw": response,
    }


def run_topical_search(
    mode: str,
    queries: Sequence[str] | None = None,
    cutoff_date: str | None = None,
    seed_ids: Sequence[str] | None = None,
    max_results: int = 10,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """Executes cutoff-enforced topical, baseline, history, or 1-hop discovery.

    Args:
      mode: ``"topical"``, ``"baselines"``, ``"history"``, or
        ``"expand_citations"``.
      queries: Free-text topic queries (required unless ``expand_citations``).
      cutoff_date: Optional ``YYYY`` or ``YYYY-MM-DD`` ceiling.
      seed_ids: Optional OpenAlex work IDs for ``expand_citations``.
      max_results: Per-query maximum results.
      timeout_seconds: Per-request HTTP timeout in seconds.

    Returns:
      Structured result dictionary with deduplicated ``works``, ``warnings``,
      and an explicit ``unverified_gap`` flag if all providers were unreachable.
    """
    normalized_mode = mode.strip().lower()
    if normalized_mode not in {
        "topical",
        "baselines",
        "history",
        "expand_citations",
    }:
        raise ValueError(f"Unsupported search mode: {mode!r}")
    cutoff = normalize_cutoff_date(cutoff_date)
    sort_by = (
        "recent"
        if normalized_mode == "baselines"
        else ("citations" if normalized_mode == "history" else "relevance")
    )

    works: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_keys: set[str] = set()

    def _add_records(batch: Sequence[dict[str, Any]]) -> None:
        for record in batch:
            dedup = (
                str(record.get("doi") or "").lower()
                or str(record.get("arxiv_id") or "").lower()
                or str(record.get("title") or "").strip().lower()
            )
            if not dedup or dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            works.append(record)

    if normalized_mode == "expand_citations":
        for seed in seed_ids or ():
            try:
                _add_records(
                    search_openalex(
                        cutoff_date=cutoff,
                        sort="citations",
                        seed_openalex_id=seed,
                        max_results=max_results,
                        timeout_seconds=timeout_seconds,
                    )
                )
            except (urllib.error.URLError, OSError, ValueError) as error:
                warnings.append(f"openalex expand {seed}: {error}")
    else:
        for query in queries or ():
            if not query or not query.strip():
                continue
            for provider_name, fetcher in (
                (
                    "openalex",
                    lambda q=query: search_openalex(
                        query=q,
                        cutoff_date=cutoff,
                        sort=sort_by,
                        max_results=max_results,
                        timeout_seconds=timeout_seconds,
                    ),
                ),
                (
                    "arxiv",
                    lambda q=query: search_arxiv(
                        query=q,
                        cutoff_date=cutoff,
                        max_results=max_results,
                        timeout_seconds=timeout_seconds,
                    ),
                ),
                (
                    "semanticscholar",
                    lambda q=query: search_semantic_scholar(
                        query=q,
                        cutoff_date=cutoff,
                        max_results=max_results,
                        timeout_seconds=timeout_seconds,
                    ),
                ),
            ):
                try:
                    _add_records(fetcher())
                except (
                    urllib.error.URLError,
                    OSError,
                    ValueError,
                    ET.ParseError,
                ) as error:
                    warnings.append(f"{provider_name} ({query!r}): {error}")

    offline_gap = None
    if not works and warnings:
        offline_gap = (
            "[UNVERIFIED — REQUIRES LITERATURE CHECK: external search "
            "providers unreachable]"
        )
    return {
        "ok": bool(works) or not warnings,
        "mode": normalized_mode,
        "cutoff_date": cutoff,
        "count": len(works),
        "works": works,
        "warnings": warnings,
        "unverified_gap": offline_gap,
    }
