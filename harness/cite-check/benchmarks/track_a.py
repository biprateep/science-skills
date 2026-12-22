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
# # Track A Runner — Reference Existence & Bibliographic Integrity
#
# Deterministic, zero-LLM benchmark runner for `cite_check_engine` on
# structured BibTeX corpora (HALLMARK v1.2) and raw reference string corpora
# (CiteAudit, PaperAudit local shards, RefChecker JSON exports). Computes dual
# Conservative and Strict operating points in one pass with exact
# `_RequestBudget` API telemetry and epistemic `UNRESOLVED` separation.

# %% Imports and path bootstrap
from collections.abc import Iterator, Mapping, Sequence
import contextlib
import datetime as dt
import importlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time
from typing import Any


def _ensure_engine_and_benchmark_paths() -> None:
    """Ensure `harness/cite-check/mcp` and `harness/cite-check` are importable."""
    bench_dir = pathlib.Path(__file__).resolve().parent
    skill_dir = bench_dir.parent
    mcp_dir = skill_dir / "mcp"
    for candidate in (str(mcp_dir), str(skill_dir)):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)


def _load_engine_module(submodule: str) -> Any:
    """Import a `cite_check_engine` submodule after path bootstrap."""
    return importlib.import_module(f"cite_check_engine.{submodule}")


_ensure_engine_and_benchmark_paths()

api: Any = _load_engine_module("api")
budgets: Any = _load_engine_module("budgets")
config: Any = _load_engine_module("config")

from benchmarks import datasets  # noqa: E402 - path bootstrap.
from benchmarks import metrics  # noqa: E402 - path bootstrap.
from benchmarks import report  # noqa: E402 - path bootstrap.
from benchmarks import slices  # noqa: E402 - path bootstrap.

# %% [markdown]
# ## Constants and Patterns
#
# Default batch sizing, budget ceilings, placeholder-author heuristics, and raw
# citation parsing regexes.

# %% Constants
DEFAULT_BATCH_SIZE: int = 25
BENCHMARK_MAX_REQUESTS: int = 50_000
BENCHMARK_MAX_SEARCHES: int = 50_000
BENCHMARK_MAX_SECONDS: float = 3600.0

_STRICT_LINT_CODES: frozenset[str] = frozenset({"future-year", "invalid-year"})
_INCOMPLETE_LINT_CODES: frozenset[str] = frozenset(
    {"missing-field", "future-year", "invalid-year", "unknown-entry-type"}
)
_PLACEHOLDER_AUTHOR_RE = re.compile(
    r"^\s*(?:author(?:s)?\s+et\s+al\.?|et\s+al\.?|anonymous|unknown(?:\s+author)?|"
    r"various(?:\s+authors)?|n/?a|tbd|placeholder)\s*$",
    re.IGNORECASE,
)
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s,;\"'<>]+)", re.IGNORECASE)
_ARXIV_RE = re.compile(
    r"\barXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)",
    re.IGNORECASE,
)
_YEAR_PAREN_RE = re.compile(r"\((\d{4})[a-z]?\)")
_YEAR_BARE_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_BIB_KEY_UNSAFE_RE = re.compile(r"[\s,{}\"=#%~\\]+")
_BIB_TYPE_CLEAN_RE = re.compile(r"[^A-Za-z]")
_BIB_FIELD_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]")
_WHITESPACE_RE = re.compile(r"\s+")


# %% [markdown]
# ## Isolated Cache & Exact `_RequestBudget` Context Managers
#
# Guarantees cold-cache isolation by default (or optional warm-cache reuse)
# while cleanly restoring `cite_check_engine.config.CACHE_DIR` and attaching
# `_RequestBudget` for exact request/search/cache-hit accounting.


# %% Cache and budget context managers
@contextlib.contextmanager
def isolated_engine_cache(
    warm_cache_dir: pathlib.Path | str | None = None,
) -> Iterator[tuple[pathlib.Path, str]]:
    """Temporarily point `cite_check_engine.config.CACHE_DIR` at a target dir.

    Args:
        warm_cache_dir: Optional persistent cache directory for warm-cache
            re-scoring. When `None`, allocates a fresh temporary directory
            (cold-cache mode) that is deleted on exit.

    Yields:
        Tuple `(cache_path, cache_mode)` where `cache_mode` is `"cold"` or
        `"warm"`.
    """
    prev_cache_dir = config.CACHE_DIR
    prev_env = os.environ.get("CITE_CHECK_CACHE")

    if warm_cache_dir is not None:
        target = pathlib.Path(warm_cache_dir).resolve()
        target.mkdir(parents=True, exist_ok=True)
        config.CACHE_DIR = str(target)
        os.environ["CITE_CHECK_CACHE"] = str(target)
        try:
            yield target, "warm"
        finally:
            config.CACHE_DIR = prev_cache_dir
            if prev_env is None:
                os.environ.pop("CITE_CHECK_CACHE", None)
            else:
                os.environ["CITE_CHECK_CACHE"] = prev_env
        return

    with tempfile.TemporaryDirectory(prefix="cite_check_track_a_") as tmp_dir:
        target = pathlib.Path(tmp_dir)
        config.CACHE_DIR = str(target)
        os.environ["CITE_CHECK_CACHE"] = str(target)
        try:
            yield target, "cold"
        finally:
            config.CACHE_DIR = prev_cache_dir
            if prev_env is None:
                os.environ.pop("CITE_CHECK_CACHE", None)
            else:
                os.environ["CITE_CHECK_CACHE"] = prev_env


def _noop_persist(usage: dict[str, Any]) -> None:
    """No-op budget persistence callback for in-memory benchmark accounting."""
    del usage  # Unused.


@contextlib.contextmanager
def benchmark_request_budget(
    *,
    max_requests: int = BENCHMARK_MAX_REQUESTS,
    max_searches: int = BENCHMARK_MAX_SEARCHES,
    max_seconds: float = BENCHMARK_MAX_SECONDS,
) -> Iterator[Any]:
    """Attach a real `cite_check_engine.budgets._RequestBudget` controller.

    Args:
        max_requests: High upper ceiling for registry HTTP requests.
        max_searches: High upper ceiling for bibliographic searches.
        max_seconds: Cooperative run deadline in seconds.

    Yields:
        The attached `_RequestBudget` instance exposing `.usage()`.
    """
    limits: dict[str, Any] = {
        "max_requests": int(max_requests),
        "max_searches": int(max_searches),
        "max_seconds": float(max_seconds),
        "max_cost_usd": None,
    }
    controller = budgets._RequestBudget(  # noqa: SLF001 - engine API.
        limits, _noop_persist
    )
    token = budgets._request_budget.set(  # noqa: SLF001 - engine API.
        controller
    )
    try:
        yield controller
    finally:
        budgets._request_budget.reset(token)  # noqa: SLF001 - reset.


# %% [markdown]
# ## Safe BibTeX Serialization & Raw Citation Parsing
#
# Serializes `RefBenchmarkItem` records into valid BibTeX preserving exact
# item keys, and parses raw citation strings via `extract_cites` before routing
# them into `verify_bib` / `resolve_citation` / `search_citation`.


# %% BibTeX serialization helpers
def _balance_bibtex_braces(value: str) -> str:
    """Normalize whitespace and drop unbalanced braces in a BibTeX value."""
    normalized = _WHITESPACE_RE.sub(" ", value).strip()
    chars: list[str] = []
    open_positions: list[int] = []
    for ch in normalized:
        if ch == "{":
            open_positions.append(len(chars))
            chars.append(ch)
        elif ch == "}":
            if open_positions:
                open_positions.pop()
                chars.append(ch)
        else:
            chars.append(ch)
    for pos in reversed(open_positions):
        chars.pop(pos)
    return "".join(chars)


def _safe_bibtex_key(item_id: str) -> str:
    """Return a valid BibTeX entry key, preserving clean IDs verbatim."""
    cleaned = _BIB_KEY_UNSAFE_RE.sub("_", item_id.strip())
    return cleaned or "entry"


def serialize_ref_item_to_bibtex(
    item: datasets.RefBenchmarkItem,
    *,
    bib_key: str | None = None,
    fields_override: Mapping[str, str] | None = None,
) -> str:
    """Serialize one `RefBenchmarkItem` into a safely escaped BibTeX entry.

    Args:
        item: Track A benchmark item.
        bib_key: Optional sanitized entry key (defaults to `item.item_id`).
        fields_override: Optional structured field mapping used instead of
            `item.fields` (e.g. extracted from a raw citation string).

    Returns:
        Formatted BibTeX entry string parseable by `cite_check_engine`.
    """
    raw_type = (item.bibtex_type or "article").strip().lower()
    entry_type = _BIB_TYPE_CLEAN_RE.sub("", raw_type) or "article"
    key = _safe_bibtex_key(bib_key or item.item_id)
    source_fields = (
        fields_override if fields_override is not None else item.fields
    )

    lines: list[str] = [f"@{entry_type}{{{key},"]
    for raw_name, raw_val in source_fields.items():
        if raw_val is None:
            continue
        field_name = _BIB_FIELD_CLEAN_RE.sub("", str(raw_name).strip().lower())
        if not field_name:
            continue
        cleaned_val = _balance_bibtex_braces(str(raw_val))
        if not cleaned_val:
            continue
        lines.append(f"  {field_name} = {{{cleaned_val}}},")
    lines.append("}")
    return "\n".join(lines)


# %% Raw citation field extraction helpers
def _strip_trailing_punct(value: str) -> str:
    """Strip trailing bibliographic punctuation from extracted identifiers."""
    return value.strip().rstrip(".,;)]}>")


def parse_raw_citation_fields(
    raw_citation: str,
    candidate: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Extract structured bibliographic fields from a raw citation string.

    Combines deterministic identifier extraction from `extract_cites`'s
    `bibliography_candidates` output with conservative regex parsing for DOI,
    arXiv ID, year, author, title, and venue.

    Args:
        raw_citation: Raw bibliographic reference text.
        candidate: Optional `bibliography_candidates` dict from `extract_cites`.

    Returns:
        Dictionary of BibTeX-compatible fields (`doi`, `eprint`,
        `archiveprefix`, `author`, `year`, `title`, `journal`).
    """
    fields: dict[str, str] = {}
    text = _WHITESPACE_RE.sub(" ", raw_citation).strip()

    raw_ids = candidate.get("ids") if isinstance(candidate, Mapping) else None
    cand_ids: Mapping[str, Any] = (
        raw_ids if isinstance(raw_ids, Mapping) else {}
    )
    if cand_ids.get("doi"):
        fields["doi"] = _strip_trailing_punct(str(cand_ids["doi"]))
    if cand_ids.get("arxiv"):
        fields["eprint"] = _strip_trailing_punct(str(cand_ids["arxiv"]))
        fields["archiveprefix"] = "arXiv"
    if cand_ids.get("bibcode"):
        fields["bibcode"] = _strip_trailing_punct(str(cand_ids["bibcode"]))

    if "doi" not in fields:
        doi_match = _DOI_RE.search(text)
        if doi_match is not None:
            doi_val = _strip_trailing_punct(doi_match.group(1))
            if not doi_val.lower().startswith("10.48550/arxiv."):
                fields["doi"] = doi_val
            elif "eprint" not in fields:
                arxiv_tail = doi_val.split("arXiv.", 1)[-1]
                fields["eprint"] = arxiv_tail
                fields["archiveprefix"] = "arXiv"

    if "eprint" not in fields:
        arxiv_match = _ARXIV_RE.search(text)
        if arxiv_match is not None:
            fields["eprint"] = _strip_trailing_punct(arxiv_match.group(1))
            fields["archiveprefix"] = "arXiv"

    year_match = _YEAR_PAREN_RE.search(text)
    if year_match is not None:
        fields["year"] = year_match.group(1)
        author_part = text[: year_match.start()].strip().rstrip(".,;:")
        if author_part:
            fields["author"] = author_part
        rest = text[year_match.end() :].strip().lstrip(".,;:")
    else:
        bare_year = _YEAR_BARE_RE.search(text)
        if bare_year is not None:
            fields["year"] = bare_year.group(1)
        rest = text

    # Remove trailing URLs / DOIs / arXiv tags before splitting title & venue.
    cleaned_rest = re.sub(r"https?://\S+", "", rest).strip()
    cleaned_rest = _ARXIV_RE.sub("", cleaned_rest).strip()
    cleaned_rest = _DOI_RE.sub("", cleaned_rest).strip()
    segments = [
        seg.strip() for seg in re.split(r"\.\s+", cleaned_rest) if seg.strip()
    ]
    if segments:
        if "author" not in fields and len(segments) >= 2:
            fields["author"] = segments[0]
            fields["title"] = segments[1].rstrip(".")
            if len(segments) >= 3:
                fields["journal"] = segments[2].rstrip(".")
        else:
            fields["title"] = segments[0].rstrip(".")
            if len(segments) >= 2:
                fields["journal"] = segments[1].rstrip(".")
    return fields


# %% [markdown]
# ## Dual Operating Points & HALLMARK 6-Subtest Mapping
#
# Maps `verify_bib` and `lint_bib` outputs simultaneously into Conservative
# (RefChecker-aligned existence) and Strict (HALLMARK-aligned bibliographic
# integrity) predictions while preserving epistemic `UNRESOLVED` separation.


# %% Dual operating point classifier and subtest mapper
_ARXIV_DOI_RE = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|doi:)?10\.48550/arxiv\.",
    re.IGNORECASE,
)


def _has_placeholder_author(fields: Mapping[str, str]) -> bool:
    """Return True if the BibTeX `author` field is a known placeholder."""
    author = str(fields.get("author") or "").strip()
    if not author:
        return False
    return bool(_PLACEHOLDER_AUTHOR_RE.match(author))


def _has_title_word_mismatch(verify_entry: Mapping[str, Any]) -> bool:
    """Return True when `verify_entry` reports a symmetric title mismatch."""
    twm = verify_entry.get("title_word_mismatch")
    if isinstance(twm, Mapping):
        return twm.get("mismatch") is True
    return twm is True


def _is_arxiv_doi(doi: str) -> bool:
    """Return True when a DOI string is a DataCite `10.48550/arXiv.*` DOI."""
    return bool(_ARXIV_DOI_RE.match(doi.strip()))


def classify_track_a_entry(
    verify_entry: Mapping[str, Any],
    lint_issues: Sequence[Mapping[str, Any]],
    fields: Mapping[str, str],
) -> tuple[bool | None, bool | None, list[str]]:
    """Classify one Track A entry at Conservative and Strict operating points.

    Epistemic invariant: `UNRESOLVED` always yields `(None, None)` and is
    never scored as `HALLUCINATED`.

    Args:
        verify_entry: Single entry dictionary from `verify_bib` (or fallback).
        lint_issues: `lint_bib` advisory issues belonging to this entry.
        fields: Structured BibTeX fields for this entry.

    Returns:
        Tuple `(pred_conservative, pred_strict, strict_reasons)` where each
        prediction is `True` (`HALLUCINATED`), `False` (`VALID`), or `None`
        (`UNRESOLVED`).
    """
    status = str(verify_entry.get("status") or "UNRESOLVED").strip().upper()
    strict_reasons: list[str] = []

    if status == "UNRESOLVED":
        return None, None, strict_reasons
    if status in ("NOT_FOUND", "MISMATCH"):
        return True, True, [f"engine_status={status}"]
    if status == "PROBABLE":
        return False, True, ["engine_status=PROBABLE"]

    # VERIFIED or FOUND: exists at Conservative operating point.
    pred_conservative = False
    pred_strict = False

    if _has_title_word_mismatch(verify_entry):
        pred_strict = True
        strict_reasons.append("title_word_mismatch=True")

    if verify_entry.get("author_list_match") is False:
        pred_strict = True
        strict_reasons.append("author_list_match=False")
    elif verify_entry.get("first_author_match") is False:
        pred_strict = True
        strict_reasons.append("first_author_match=False")

    if verify_entry.get("venue_match") is False:
        pred_strict = True
        strict_reasons.append("venue_match=False")

    year_bib = verify_entry.get("year_bib")
    year_reg = verify_entry.get("year_registry")
    if (
        isinstance(year_bib, int)
        and isinstance(year_reg, int)
        and abs(year_bib - year_reg) > 2
    ):
        pred_strict = True
        strict_reasons.append(f"year_mismatch={year_bib}_vs_{year_reg}")

    lint_codes = {
        str(issue.get("code") or "")
        for issue in lint_issues
        if isinstance(issue, Mapping)
    }
    if lint_codes & _STRICT_LINT_CODES:
        pred_strict = True
        strict_reasons.append(
            f"lint_codes={sorted(lint_codes & _STRICT_LINT_CODES)}"
        )

    if _has_placeholder_author(fields):
        pred_strict = True
        strict_reasons.append("placeholder_author")

    return pred_conservative, pred_strict, strict_reasons


def infer_subtests_pred(
    verify_entry: Mapping[str, Any],
    lint_issues: Sequence[Mapping[str, Any]],
    fields: Mapping[str, str],
) -> dict[str, bool | None]:
    """Map `cite_check_engine` signals onto HALLMARK's 6 atomic subtests.

    Args:
        verify_entry: Single entry result from `verify_bib`.
        lint_issues: `lint_bib` issues for this entry.
        fields: Structured BibTeX fields for this entry.

    Returns:
        Mapping of the 6 HALLMARK subtest names (`doi_resolves`,
        `title_exists`, `authors_match`, `venue_correct`, `fields_complete`,
        `cross_db_agreement`) to `bool | None`.
    """
    status = str(verify_entry.get("status") or "UNRESOLVED").strip().upper()
    via = str(verify_entry.get("via") or "")
    via_low = via.lower()
    raw_doi = str(fields.get("doi") or "").strip()
    has_doi = bool(raw_doi)
    resolved_via_doi = via_low.startswith("doi:") or (
        _is_arxiv_doi(raw_doi) and via_low.startswith("arxiv:")
    )

    lint_codes = {
        str(issue.get("code") or "")
        for issue in lint_issues
        if isinstance(issue, Mapping)
    }
    fields_complete = not bool(
        lint_codes & _INCOMPLETE_LINT_CODES
    ) and not _has_placeholder_author(fields)

    if status == "UNRESOLVED":
        return {
            "doi_resolves": None,
            "title_exists": None,
            "authors_match": None,
            "venue_correct": None,
            "fields_complete": fields_complete,
            "cross_db_agreement": None,
        }

    doi_resolves: bool | None
    if has_doi:
        if resolved_via_doi and status in (
            "VERIFIED",
            "MISMATCH",
            "PROBABLE",
        ):
            doi_resolves = True
        elif status == "NOT_FOUND":
            doi_resolves = False
        else:
            doi_resolves = resolved_via_doi
    else:
        doi_resolves = None

    title_sim = verify_entry.get("title_similarity")
    if _has_title_word_mismatch(verify_entry):
        title_exists: bool | None = False
    elif status in ("VERIFIED", "FOUND"):
        title_exists = True
    elif status in ("NOT_FOUND", "MISMATCH"):
        title_exists = False
    elif isinstance(title_sim, (int, float)):
        title_exists = float(title_sim) >= 0.85
    else:
        title_exists = None

    if isinstance(verify_entry.get("author_list_match"), bool):
        authors_match: bool | None = bool(verify_entry["author_list_match"])
    elif isinstance(verify_entry.get("first_author_match"), bool):
        authors_match = bool(verify_entry["first_author_match"])
    elif status in ("NOT_FOUND", "MISMATCH"):
        authors_match = False
    else:
        authors_match = None

    if isinstance(verify_entry.get("venue_match"), bool):
        venue_correct: bool | None = bool(verify_entry["venue_match"])
    elif status in ("NOT_FOUND", "MISMATCH"):
        venue_correct = False
    else:
        venue_correct = None

    if status in ("VERIFIED", "FOUND"):
        cross_db: bool | None = (
            title_exists is not False
            and authors_match is not False
            and venue_correct is not False
        )
    else:
        cross_db = False

    return {
        "doi_resolves": doi_resolves,
        "title_exists": title_exists,
        "authors_match": authors_match,
        "venue_correct": venue_correct,
        "fields_complete": fields_complete,
        "cross_db_agreement": cross_db,
    }


# %% [markdown]
# ## Batch Execution for Structured BibTeX and Raw Citation Strings
#
# Runs `verify_bib` + `lint_bib` on BibTeX chunks and exercises `extract_cites`
# before `verify_bib` / `resolve_citation` / `search_citation` on raw strings.


# %% Batch execution helpers
def _run_structured_batch(
    batch: Sequence[datasets.RefBenchmarkItem],
    work_dir: pathlib.Path,
    batch_index: int,
    *,
    fields_by_id: Mapping[str, dict[str, str]] | None = None,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    float,
]:
    """Run `verify_bib` + offline `lint_bib` on a chunk of Track A items."""
    bib_keys: dict[str, str] = {}
    used_keys: set[str] = set()
    bib_entries: list[str] = []

    for idx, item in enumerate(batch):
        candidate_key = _safe_bibtex_key(item.item_id)
        if candidate_key in used_keys:
            candidate_key = f"{candidate_key}_{idx}"
        used_keys.add(candidate_key)
        bib_keys[candidate_key] = item.item_id
        override = (
            fields_by_id.get(item.item_id) if fields_by_id is not None else None
        )
        bib_entries.append(
            serialize_ref_item_to_bibtex(
                item, bib_key=candidate_key, fields_override=override
            )
        )

    bib_path = work_dir / f"batch_{batch_index:04d}.bib"
    bib_path.write_text("\n\n".join(bib_entries) + "\n", encoding="utf-8")

    started = time.perf_counter()
    verify_res = api.TOOLS["verify_bib"](str(bib_path), search_unresolved=True)
    lint_res = api.TOOLS["lint_bib"](str(bib_path), verify=False)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    verify_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(verify_res, Mapping) and isinstance(
        verify_res.get("entries"), list
    ):
        for entry in verify_res["entries"]:
            if isinstance(entry, Mapping):
                key = str(entry.get("key") or "")
                item_id = bib_keys.get(key, key)
                verify_by_id[item_id] = dict(entry)
    else:
        err_msg = (
            str(verify_res.get("error"))
            if isinstance(verify_res, Mapping) and verify_res.get("error")
            else "verify_bib returned unexpected payload"
        )
        for item in batch:
            verify_by_id[item.item_id] = {
                "key": item.item_id,
                "status": "UNRESOLVED",
                "via": None,
                "notes": [err_msg],
            }

    lint_by_id: dict[str, list[dict[str, Any]]] = {
        item.item_id: [] for item in batch
    }
    if isinstance(lint_res, Mapping) and isinstance(
        lint_res.get("issues"), list
    ):
        for issue in lint_res["issues"]:
            if isinstance(issue, Mapping):
                key = str(issue.get("key") or "")
                item_id = bib_keys.get(key, key)
                lint_by_id.setdefault(item_id, []).append(dict(issue))

    return verify_by_id, lint_by_id, elapsed_ms


def _fallback_verify_raw_item(
    item: datasets.RefBenchmarkItem,
    extracted_fields: Mapping[str, str],
) -> dict[str, Any]:
    """Fallback to `resolve_citation` / `search_citation` for unparsed items."""
    raw = (item.raw_citation or "").strip()
    identifier = extracted_fields.get("doi") or (
        f"arXiv:{extracted_fields['eprint']}"
        if extracted_fields.get("eprint")
        else ""
    )
    if identifier:
        resolved = api.TOOLS["resolve_citation"](identifier)
        if isinstance(resolved, Mapping):
            if resolved.get("resolved"):
                return {
                    "key": item.item_id,
                    "status": "VERIFIED",
                    "via": str(resolved.get("id") or identifier),
                    "notes": ["resolved via resolve_citation fallback"],
                }
            if resolved.get("lookup_error"):
                return {
                    "key": item.item_id,
                    "status": "UNRESOLVED",
                    "via": None,
                    "notes": [str(resolved.get("reason") or "lookup failed")],
                }
            return {
                "key": item.item_id,
                "status": "NOT_FOUND",
                "via": None,
                "notes": [str(resolved.get("reason") or "not found")],
            }

    if raw:
        search_res = api.TOOLS["search_citation"](query=raw[:200])
        if isinstance(search_res, Mapping):
            hits = search_res.get("results") or []
            if hits:
                return {
                    "key": item.item_id,
                    "status": "PROBABLE",
                    "via": "search",
                    "notes": ["matched via search_citation fallback"],
                }
            if search_res.get("error"):
                return {
                    "key": item.item_id,
                    "status": "UNRESOLVED",
                    "via": None,
                    "notes": [str(search_res["error"])],
                }
            return {
                "key": item.item_id,
                "status": "NOT_FOUND",
                "via": None,
                "notes": ["no search_citation hits"],
            }

    return {
        "key": item.item_id,
        "status": "UNRESOLVED",
        "via": None,
        "notes": ["empty raw citation string"],
    }


def _run_raw_batch(
    batch: Sequence[datasets.RefBenchmarkItem],
    work_dir: pathlib.Path,
    batch_index: int,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    dict[str, dict[str, str]],
    dict[str, bool],
    float,
]:
    """Extract raw citations via `extract_cites` and verify them."""
    md_lines: list[str] = ["# Benchmark Manuscript", "", "# References", ""]
    for idx, item in enumerate(batch, start=1):
        single_line = _WHITESPACE_RE.sub(" ", item.raw_citation or "").strip()
        md_lines.append(f"{idx}. {single_line}")
        md_lines.append("")

    md_path = work_dir / f"raw_batch_{batch_index:04d}.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    started = time.perf_counter()
    extract_res = api.TOOLS["extract_cites"](str(md_path))
    extract_ms = (time.perf_counter() - started) * 1000.0

    candidates = (
        extract_res.get("bibliography_candidates", [])
        if isinstance(extract_res, Mapping)
        else []
    )
    cand_by_label: dict[str, Mapping[str, Any]] = {}
    for cand in candidates:
        if isinstance(cand, Mapping) and cand.get("label") is not None:
            cand_by_label[str(cand["label"]).strip()] = cand

    fields_by_id: dict[str, dict[str, str]] = {}
    parsed_flags: dict[str, bool] = {}
    bib_ready: list[datasets.RefBenchmarkItem] = []
    fallback_items: list[datasets.RefBenchmarkItem] = []

    for idx, item in enumerate(batch, start=1):
        matched_cand = cand_by_label.get(str(idx))
        if matched_cand is None and idx - 1 < len(candidates):
            maybe = candidates[idx - 1]
            if isinstance(maybe, Mapping):
                matched_cand = maybe
        parsed_ok = matched_cand is not None
        parsed_flags[item.item_id] = parsed_ok
        extracted = parse_raw_citation_fields(
            item.raw_citation or "", candidate=matched_cand
        )
        fields_by_id[item.item_id] = extracted
        if (
            extracted.get("doi")
            or extracted.get("eprint")
            or extracted.get("title")
        ):
            bib_ready.append(item)
        else:
            fallback_items.append(item)

    verify_by_id: dict[str, dict[str, Any]] = {}
    lint_by_id: dict[str, list[dict[str, Any]]] = {
        item.item_id: [] for item in batch
    }
    verify_ms = 0.0
    if bib_ready:
        v_map, l_map, verify_ms = _run_structured_batch(
            bib_ready, work_dir, batch_index, fields_by_id=fields_by_id
        )
        verify_by_id.update(v_map)
        lint_by_id.update(l_map)

    if fallback_items:
        fb_start = time.perf_counter()
        for item in fallback_items:
            verify_by_id[item.item_id] = _fallback_verify_raw_item(
                item, fields_by_id[item.item_id]
            )
        verify_ms += (time.perf_counter() - fb_start) * 1000.0

    return (
        verify_by_id,
        lint_by_id,
        fields_by_id,
        parsed_flags,
        extract_ms + verify_ms,
    )


# %% [markdown]
# ## Main Track A Runner (`run_track_a`) & RefChecker Comparator
#
# Orchestrates dataset loading, deterministic slicing, chunked verification,
# dual operating-point scoring, report assembly, and optional RefChecker JSON
# import/comparison.


# %% Formatting helpers for report compatibility
def _bool_to_label(value: bool | None) -> str:
    """Format a Track A binary-or-abstention prediction as a canonical label."""
    if value is None:
        return "UNRESOLVED"
    return "HALLUCINATED" if value else "VALID"


def _strip_group_breakdowns(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Return scalar Track A summary metrics without nested group dicts."""
    return {
        key: val
        for key, val in summary.items()
        if key not in ("by_category", "by_tier", "by_subtest")
    }


def _merge_dual_group_breakdown(
    conservative_groups: Mapping[str, Mapping[str, Any]],
    strict_groups: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Combine Conservative and Strict group dicts for `report.py`/`compare`."""
    merged: dict[str, dict[str, Any]] = {}
    for group in sorted(set(conservative_groups) | set(strict_groups)):
        cons = dict(conservative_groups.get(group, {}))
        strict = dict(strict_groups.get(group, {}))
        if "n_total" in cons:
            cons["n"] = cons["n_total"]
        if "n_total" in strict:
            strict["n"] = strict["n_total"]
        total = strict.get("n_total", cons.get("n_total", 0))
        merged[group] = {
            "total": total,
            "conservative": cons,
            "strict": strict,
        }
    return merged


def _format_subtests_for_report(
    raw_subtests: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Attach `total` and `correct` aliases expected by `report.py`."""
    formatted: dict[str, dict[str, Any]] = {}
    for name, stats in sorted(raw_subtests.items()):
        n_compared = int(stats.get("n_compared", 0))
        n_correct = int(stats.get("n_correct", 0))
        formatted[name] = {
            "accuracy": float(stats.get("accuracy", 0.0)),
            "n_compared": n_compared,
            "n_correct": n_correct,
            "total": n_compared,
            "correct": n_correct,
        }
    return formatted


# %% run_track_a
def run_track_a(
    dataset_id: str,
    *,
    split: str | None = None,
    slice_spec: str = "dev",
    size: int | None = None,
    seed: int = slices.DEFAULT_SEED,
    batch_size: int = DEFAULT_BATCH_SIZE,
    cache_dir: pathlib.Path | str | None = None,
    input_dir: pathlib.Path | str | None = None,
    warm_cache_dir: pathlib.Path | str | None = None,
    output_dir: pathlib.Path | str | None = None,
    run_id: str | None = None,
    slices_dir: pathlib.Path | str | None = None,
    refchecker_json: pathlib.Path | str | None = None,
    timestamp_utc: dt.datetime | None = None,
) -> dict[str, Any]:
    """Run Track A reference-existence & bibliographic-integrity benchmark.

    Executes `cite_check_engine` with zero LLM calls, isolated caching, exact
    `_RequestBudget` telemetry, and simultaneous Conservative + Strict scoring.

    Args:
        dataset_id: Track A dataset or fixture ID (`"hallmark_v1.2"`,
            `"citeaudit"`, `"paperaudit_local"`, `"hallmark_mini"`,
            `"citeaudit_mini"`).
        split: Optional dataset split name.
        slice_spec: Slice name (`"smoke"`, `"dev"`, `"full"`), integer string,
            or path to a `.json` slice manifest.
        size: Optional explicit sample size override.
        seed: Deterministic sampling seed.
        batch_size: Entries serialized per `verify_bib` chunk (default `25`).
        cache_dir: Optional benchmark dataset cache directory.
        input_dir: Local shard directory for `paperaudit_local`.
        warm_cache_dir: Optional persistent engine cache dir (`None` = cold).
        output_dir: Optional parent directory to write `<run_id>/run.json` and
            `report.md`. When `None`, returns the report without writing disk.
        run_id: Optional explicit run identifier.
        slices_dir: Optional pinned slice manifest directory.
        refchecker_json: Optional RefChecker `--json` export path to compute
            cross-system agreement notes.
        timestamp_utc: Optional UTC timestamp for deterministic report naming.

    Returns:
        Schema-version-1 Track A benchmark report dictionary.
    """
    if batch_size < 1:
        raise ValueError(f"batch_size must be positive: {batch_size=}")

    all_items = datasets.load_track_a_dataset(
        dataset_id,
        split=split,
        cache_dir=cache_dir,
        input_dir=input_dir,
    )
    resolved_split = (
        split
        or (all_items[0].split if all_items else None)
        or (
            datasets.DATASET_REGISTRY[dataset_id].default_split
            if dataset_id in datasets.DATASET_REGISTRY
            else "default"
        )
    )
    selected_items, manifest = slices.select_slice(
        all_items,
        slice_spec,
        dataset=dataset_id,
        split=resolved_split,
        seed=seed,
        size=size,
        slices_dir=slices_dir,
    )

    try:
        dataset_sha256 = datasets.get_dataset_sha256(
            dataset_id, split=resolved_split, cache_dir=cache_dir
        )
    except (FileNotFoundError, ValueError):
        dataset_sha256 = ""

    item_records: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    raw_total = 0
    raw_parsed = 0
    wall_start = time.perf_counter()

    with isolated_engine_cache(warm_cache_dir) as (_cache_path, cache_mode):
        with benchmark_request_budget() as budget_controller:
            with tempfile.TemporaryDirectory(
                prefix="cite_check_track_a_bib_"
            ) as work_tmp:
                work_dir = pathlib.Path(work_tmp)
                for chunk_idx, offset in enumerate(
                    range(0, len(selected_items), batch_size)
                ):
                    chunk = selected_items[offset : offset + batch_size]
                    structured_chunk = [
                        item for item in chunk if item.raw_citation is None
                    ]
                    raw_chunk = [
                        item for item in chunk if item.raw_citation is not None
                    ]

                    verify_by_id: dict[str, dict[str, Any]] = {}
                    lint_by_id: dict[str, list[dict[str, Any]]] = {}
                    fields_by_id: dict[str, dict[str, str]] = {}
                    parsed_flags: dict[str, bool] = {}
                    chunk_ms = 0.0

                    if structured_chunk:
                        v_map, l_map, s_ms = _run_structured_batch(
                            structured_chunk, work_dir, chunk_idx * 2
                        )
                        verify_by_id.update(v_map)
                        lint_by_id.update(l_map)
                        for item in structured_chunk:
                            fields_by_id[item.item_id] = dict(item.fields)
                        chunk_ms += s_ms

                    if raw_chunk:
                        v_map, l_map, f_map, p_map, r_ms = _run_raw_batch(
                            raw_chunk, work_dir, chunk_idx * 2 + 1
                        )
                        verify_by_id.update(v_map)
                        lint_by_id.update(l_map)
                        fields_by_id.update(f_map)
                        parsed_flags.update(p_map)
                        raw_total += len(raw_chunk)
                        raw_parsed += sum(1 for ok in p_map.values() if ok)
                        chunk_ms += r_ms

                    per_item_ms = chunk_ms / len(chunk) if chunk else 0.0
                    for item in chunk:
                        v_entry = verify_by_id.get(
                            item.item_id,
                            {
                                "key": item.item_id,
                                "status": "UNRESOLVED",
                                "via": None,
                                "notes": ["missing from verify_bib output"],
                            },
                        )
                        l_issues = lint_by_id.get(item.item_id, [])
                        eff_fields = fields_by_id.get(item.item_id, item.fields)
                        pred_cons, pred_strict, strict_reasons = (
                            classify_track_a_entry(
                                v_entry, l_issues, eff_fields
                            )
                        )
                        subtests_pred = infer_subtests_pred(
                            v_entry, l_issues, eff_fields
                        )
                        notes = [
                            str(note)
                            for note in (v_entry.get("notes") or [])
                            if note
                        ]
                        notes.extend(strict_reasons)
                        lint_codes = [
                            str(issue.get("code") or "")
                            for issue in l_issues
                            if isinstance(issue, Mapping) and issue.get("code")
                        ]
                        latencies_ms.append(per_item_ms)
                        rec: dict[str, Any] = {
                            "item_id": item.item_id,
                            "gold_label": (
                                "HALLUCINATED"
                                if item.is_hallucinated
                                else "VALID"
                            ),
                            "is_hallucinated": item.is_hallucinated,
                            "category": item.category,
                            "tier": item.tier,
                            "engine_status": str(
                                v_entry.get("status") or "UNRESOLVED"
                            ),
                            "pred_conservative": _bool_to_label(pred_cons),
                            "pred_strict": _bool_to_label(pred_strict),
                            "pred_conservative_bool": pred_cons,
                            "pred_strict_bool": pred_strict,
                            "via": v_entry.get("via"),
                            "title_similarity": v_entry.get("title_similarity"),
                            "title_word_mismatch": v_entry.get(
                                "title_word_mismatch"
                            ),
                            "first_author_match": v_entry.get(
                                "first_author_match"
                            ),
                            "author_list_match": v_entry.get(
                                "author_list_match"
                            ),
                            "venue_match": v_entry.get("venue_match"),
                            "year_bib": v_entry.get("year_bib"),
                            "year_registry": v_entry.get("year_registry"),
                            "lint_issue_codes": lint_codes,
                            "subtests_gold": dict(item.subtests),
                            "subtests_pred": subtests_pred,
                            "latency_ms": round(per_item_ms, 3),
                            "notes": notes,
                        }
                        if item.raw_citation is not None:
                            rec["extraction_parsed"] = parsed_flags.get(
                                item.item_id, False
                            )
                        item_records.append(rec)

            budget_usage = budget_controller.usage()

    elapsed_seconds = max(0.0, time.perf_counter() - wall_start)
    latency_summary = metrics.compute_latency_summary(latencies_ms)

    cons_full = metrics.compute_track_a_metrics(
        item_records, pred_key="pred_conservative_bool"
    )
    strict_full = metrics.compute_track_a_metrics(
        item_records, pred_key="pred_strict_bool"
    )
    subtests_formatted = _format_subtests_for_report(
        strict_full.get("by_subtest", {})
    )

    headline_metrics: dict[str, Any] = {
        "conservative": _strip_group_breakdowns(cons_full),
        "strict": _strip_group_breakdowns(strict_full),
        "unresolved_rate": strict_full["unresolved_rate"],
        "n_total": len(item_records),
    }
    if raw_total > 0:
        headline_metrics["extraction_parse_rate"] = metrics.safe_div(
            raw_parsed, raw_total
        )

    by_category = _merge_dual_group_breakdown(
        cons_full.get("by_category", {}),
        strict_full.get("by_category", {}),
    )
    by_tier = _merge_dual_group_breakdown(
        cons_full.get("by_tier", {}),
        strict_full.get("by_tier", {}),
    )
    if set(by_tier) == {"none"}:
        by_tier_out: dict[str, Any] | None = None
    else:
        by_tier_out = by_tier

    api_requests = int(budget_usage.get("requests", 0))
    telemetry: dict[str, Any] = {
        "elapsed_seconds": round(elapsed_seconds, 4),
        "budget_elapsed_seconds": round(
            float(budget_usage.get("elapsed_seconds", elapsed_seconds)), 4
        ),
        "mean_ms_per_item": round(latency_summary["mean_ms"], 3),
        "p50_ms": round(latency_summary["p50_ms"], 3),
        "p95_ms": round(latency_summary["p95_ms"], 3),
        "max_ms": round(latency_summary["max_ms"], 3),
        "api_requests": api_requests,
        "api_searches": int(budget_usage.get("searches", 0)),
        "http_cache_hits": int(budget_usage.get("http_cache_hits", 0)),
        "coalesced_waits": int(budget_usage.get("coalesced_waits", 0)),
        "requests_per_item": round(
            metrics.safe_div(api_requests, len(item_records)), 4
        ),
    }

    provenance = report.collect_provenance(
        engine_version=config.VERSION,
        cache_mode=cache_mode,
        judge=None,
        extra={"batch_size": batch_size},
    )

    run_notes: list[str] = []
    if refchecker_json is not None:
        rc_cmp = compare_with_refchecker_export(item_records, refchecker_json)
        headline_metrics["refchecker_agreement_rate"] = rc_cmp["agreement_rate"]
        run_notes.append(
            f"RefChecker export comparison ({rc_cmp['n_matched']} matched): "
            f"agreement={rc_cmp['agreement_rate']:.4f}, "
            f"cite_check_flagged={rc_cmp['cite_check_flagged']}, "
            f"refchecker_flagged={rc_cmp['refchecker_flagged']}"
        )

    run_report = report.build_run_report(
        track="A",
        dataset=dataset_id,
        split=resolved_split,
        slice_name=manifest.slice_name,
        slice_sha256=manifest.slice_sha256,
        dataset_sha256=dataset_sha256,
        metrics=headline_metrics,
        by_category=by_category,
        by_tier=by_tier_out,
        telemetry=telemetry,
        items=item_records,
        provenance=provenance,
        run_id=run_id,
        timestamp_utc=timestamp_utc,
        subtests=subtests_formatted if subtests_formatted else None,
        notes=run_notes if run_notes else None,
    )

    if output_dir is not None:
        report.write_run_report(run_report, output_dir)
    return run_report


# %% RefChecker JSON comparator helper
def import_refchecker_json(path: pathlib.Path | str) -> list[dict[str, Any]]:
    """Import a RefChecker `--json` export into normalized verdict records.

    Maps RefChecker verdicts (`LIKELY`, `UNCERTAIN`, `UNLIKELY`) onto
    Track A binary-or-abstention predictions (`HALLUCINATED`, `UNRESOLVED`,
    `VALID`) for cross-system comparison.

    Args:
        path: Path to a RefChecker JSON or JSONL export file.

    Returns:
        List of normalized dictionaries with `item_id`, `raw_citation`,
        `refchecker_verdict`, and `pred_conservative`.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If the JSON payload cannot be parsed.
    """
    target = pathlib.Path(path)
    if not target.exists():
        raise FileNotFoundError(f"RefChecker export not found: {target}")
    raw_text = target.read_text(encoding="utf-8").strip()
    if not raw_text:
        return []

    records_raw: list[Any]
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        records_raw = [
            json.loads(line) for line in raw_text.splitlines() if line.strip()
        ]
    else:
        if isinstance(parsed, list):
            records_raw = parsed
        elif isinstance(parsed, Mapping):
            for key in ("references", "results", "records", "data"):
                val = parsed.get(key)
                if isinstance(val, list):
                    records_raw = val
                    break
            else:
                records_raw = [parsed]
        else:
            raise ValueError(f"Unsupported RefChecker JSON root in {target}")

    imported: list[dict[str, Any]] = []
    for idx, rec in enumerate(records_raw):
        if not isinstance(rec, Mapping):
            continue
        item_id = str(
            rec.get("item_id")
            or rec.get("id")
            or rec.get("bibtex_key")
            or f"refchecker_{idx:05d}"
        )
        verdict_raw = (
            str(
                rec.get("verdict")
                or rec.get("status")
                or rec.get("label")
                or ""
            )
            .strip()
            .upper()
        )
        if verdict_raw in ("LIKELY", "PHANTOM", "HALLUCINATED", "FABRICATED"):
            pred = "HALLUCINATED"
        elif verdict_raw in ("UNLIKELY", "VALID", "REAL", "VERIFIED"):
            pred = "VALID"
        else:
            pred = "UNRESOLVED"
        raw_cite = str(
            rec.get("citation")
            or rec.get("raw_citation")
            or rec.get("reference")
            or rec.get("title")
            or ""
        ).strip()
        imported.append(
            {
                "item_id": item_id,
                "raw_citation": raw_cite,
                "refchecker_verdict": verdict_raw or "UNCERTAIN",
                "pred_conservative": pred,
            }
        )
    return imported


def compare_with_refchecker_export(
    cite_check_items: Sequence[Mapping[str, Any]],
    refchecker_path: pathlib.Path | str,
) -> dict[str, Any]:
    """Compare `cite-check` Conservative verdicts against a RefChecker export.

    Args:
        cite_check_items: Track A `items` sequence from a `run_track_a` report.
        refchecker_path: Path to RefChecker `--json` export.

    Returns:
        Dictionary summarizing matched item count, agreement rate, and per-tool
        flagged counts.
    """
    rc_records = import_refchecker_json(refchecker_path)
    rc_by_id = {rec["item_id"]: rec for rec in rc_records}

    matched = 0
    agreed = 0
    cc_flagged = 0
    rc_flagged = 0
    for item in cite_check_items:
        item_id = str(item.get("item_id") or "")
        rc_entry = rc_by_id.get(item_id)
        if rc_entry is None:
            continue
        matched += 1
        cc_pred = str(item.get("pred_conservative") or "UNRESOLVED")
        rc_pred = str(rc_entry["pred_conservative"])
        if cc_pred == rc_pred:
            agreed += 1
        if cc_pred == "HALLUCINATED":
            cc_flagged += 1
        if rc_pred == "HALLUCINATED":
            rc_flagged += 1

    return {
        "n_refchecker_records": len(rc_records),
        "n_matched": matched,
        "n_agreed": agreed,
        "agreement_rate": metrics.safe_div(agreed, matched),
        "cite_check_flagged": cc_flagged,
        "refchecker_flagged": rc_flagged,
    }
