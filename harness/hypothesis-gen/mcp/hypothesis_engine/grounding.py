"""Domain-independent literature grounding, cite-check bridge, and data EDA.

Provides four background-independent pluggable domain adapters:
- ``general``: OpenAlex + arXiv + Crossref via ``cite-check``.
- ``astro_physics``: NASA ADS via ``cite-check`` + arXiv (astro-ph/hep/gr-qc)
  + OpenAlex.
- ``data_driven``: Safe read-only tabular CSV/JSON EDA summary + OpenAlex/arXiv.
- ``biomed_chem``: OpenAlex + arXiv (q-bio/physics.chem-ph) + PubMed/DOI
  verification via ``cite-check``.

Every candidate citation is verified via the sibling ``cite-check`` subprocess
bridge before entering HypothesisCard citations so zero unverified citations
contaminate hypotheses.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import contextlib
import csv
import dataclasses
import json
import math
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree as ET

from hypothesis_engine import config
from hypothesis_engine import exceptions
from hypothesis_engine import models

_OPENALEX_WORKS_URL = "https://api.openalex.org/works"
_ARXIV_API_URL = "http://export.arxiv.org/api/query"
_ARXIV_NS = {"atom": "http://www.w3.org/2005/Atom"}
_USER_AGENT = "research-harness-hypothesis-gen/0.1 (mailto:polite@openalex.org)"
_CITE_CHECK_DIR_ENV = "CITE_CHECK_SKILL_DIR"
_DEFAULT_TIMEOUT_SECONDS = 90.0

_THROTTLE_LOCK = threading.Lock()
_LAST_REQUEST_TIME: dict[str, float] = {}
_MIN_INTERVALS: Mapping[str, float] = {
    "openalex": 0.12,
    "arxiv": 1.0,
}

DOMAIN_ADAPTER_PROFILES: dict[str, dict[str, Any]] = {
    "general": {
        "name": "general",
        "description": "General scientific literature via OpenAlex + arXiv.",
        "arxiv_categories": (),
        "supports_data_eda": False,
        "recommended_registries": ("openalex", "arxiv", "crossref"),
    },
    "astro_physics": {
        "name": "astro_physics",
        "description": (
            "Astrophysics & physics via arXiv (astro-ph/hep/gr-qc), "
            "OpenAlex, and NASA ADS via cite-check."
        ),
        "arxiv_categories": ("astro-ph", "hep-th", "hep-ph", "gr-qc"),
        "supports_data_eda": True,
        "recommended_registries": ("ads", "arxiv", "openalex"),
    },
    "data_driven": {
        "name": "data_driven",
        "description": (
            "Data-driven scientific discovery (DiscoveryBench/HypoBench) "
            "with safe read-only CSV/JSON EDA + literature grounding."
        ),
        "arxiv_categories": (),
        "supports_data_eda": True,
        "recommended_registries": ("openalex", "arxiv"),
    },
    "biomed_chem": {
        "name": "biomed_chem",
        "description": (
            "Biomedical & chemistry literature via OpenAlex, arXiv "
            "(q-bio/chem-ph), and PubMed/Crossref via cite-check."
        ),
        "arxiv_categories": ("q-bio", "physics.chem-ph"),
        "supports_data_eda": True,
        "recommended_registries": ("pubmed", "openalex", "crossref"),
    },
}


@dataclasses.dataclass(frozen=True)
class CiteCheckConfig:
    """Resolved paths for the sibling ``harness/cite-check`` subprocess bridge."""

    skill_dir: pathlib.Path
    server_path: pathlib.Path
    python_bin: pathlib.Path
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS


def locate_cite_check(
    skill_dir: pathlib.Path | str | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
) -> CiteCheckConfig | None:
    """Locates sibling ``harness/cite-check/mcp/server.py`` if present."""
    candidates: list[pathlib.Path] = []
    if skill_dir is not None:
        candidates.append(pathlib.Path(skill_dir).expanduser())
    env_dir = os.environ.get(_CITE_CHECK_DIR_ENV, "").strip()
    if env_dir:
        candidates.append(pathlib.Path(env_dir).expanduser())
    skills_root = pathlib.Path(__file__).resolve().parents[3]
    candidates.append(skills_root / "cite-check")

    for candidate in candidates:
        resolved = candidate.resolve()
        server_path = resolved / "mcp" / "server.py"
        if server_path.is_file():
            venv_py = resolved / "mcp" / ".venv" / "bin" / "python"
            python_bin = (
                venv_py if venv_py.is_file() else pathlib.Path(sys.executable)
            )
            return CiteCheckConfig(
                skill_dir=resolved,
                server_path=server_path,
                python_bin=python_bin,
                timeout_seconds=timeout_seconds,
            )
    return None


def _terminate_process_group(pid: int) -> None:
    """Sends SIGTERM then SIGKILL to a timed-out child process group."""
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
    time.sleep(0.2)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


class CiteCheckBridge:
    """Forward-compatible CLI bridge to ``harness/cite-check``."""

    def __init__(
        self,
        skill_dir: pathlib.Path | str | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        bridge_config: CiteCheckConfig | None = None,
    ) -> None:
        """Initializes the bridge to sibling ``cite-check``."""
        self.config = (
            bridge_config
            if bridge_config is not None
            else locate_cite_check(
                skill_dir=skill_dir, timeout_seconds=timeout_seconds
            )
        )

    @property
    def available(self) -> bool:
        """Whether ``harness/cite-check/mcp/server.py`` is available."""
        return self.config is not None

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Invokes one ``cite-check`` tool in CLI JSON mode."""
        if self.config is None:
            return {
                "ok": False,
                "available": False,
                "error": "cite-check toolbox not found.",
                "tool": tool_name,
            }
        payload = json.dumps(
            dict(arguments) if arguments is not None else {},
            ensure_ascii=False,
        )
        command = [
            str(self.config.python_bin),
            str(self.config.server_path),
            "call",
            tool_name,
            payload,
        ]
        eff_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.config.timeout_seconds
        )
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=eff_timeout)
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=1.0)
            return {
                "ok": False,
                "error": f"cite-check {tool_name!r} timed out.",
                "tool": tool_name,
            }
        except OSError as exc:
            return {
                "ok": False,
                "error": f"cite-check execution error: {exc}",
                "tool": tool_name,
            }
        stripped = stdout.strip()
        if stripped:
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    parsed.setdefault("ok", proc.returncode == 0)
                    return parsed
            except json.JSONDecodeError:
                pass
        return {
            "ok": False,
            "error": (stderr.strip() or stripped or "no output")[:400],
            "tool": tool_name,
        }

    def resolve_citation(
        self,
        identifier: str | Sequence[str],
    ) -> dict[str, Any]:
        """Resolves one or more DOIs/arXiv IDs/bibcodes via ``cite-check``."""
        value: str | list[str] = (
            identifier if isinstance(identifier, str) else list(identifier)
        )
        return self.call_tool("resolve_citation", {"identifier": value})


def _within_cutoff(
    pub_date: str | None,
    year: int | None,
    cutoff_date: str | None,
) -> bool:
    """Returns True if a paper's date does not exceed ``cutoff_date``."""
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
    """Reconstructs plain-text abstract from OpenAlex inverted index."""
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
    """Enforces polite per-provider request intervals across threads."""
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
    timeout_seconds: float = 15.0,
) -> str:
    """Executes a rate-limited stdlib HTTP GET returning UTF-8 text."""
    _polite_wait(provider)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as resp:
        return resp.read().decode("utf-8", errors="replace")


def search_openalex(
    query: str | None = None,
    *,
    cutoff_date: str | None = None,
    seed_openalex_id: str | None = None,
    max_results: int = 8,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Searches OpenAlex ``/works`` with mechanical temporal cutoff filtering."""
    cutoff = models.validate_cutoff_date(cutoff_date)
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
        raw_id = str(item.get("id") or "")
        openalex_id = raw_id.rsplit("/", 1)[-1] if "/" in raw_id else raw_id
        doi_raw = str(item.get("doi") or "")
        doi = re.sub(r"^https?://doi\.org/", "", doi_raw, flags=re.IGNORECASE)
        authors = [
            str(auth.get("author", {}).get("display_name") or "").strip()
            for auth in item.get("authorships", ())
            if isinstance(auth, Mapping)
        ]
        primary_loc = item.get("primary_location")
        venue = ""
        if isinstance(primary_loc, Mapping):
            source = primary_loc.get("source")
            if isinstance(source, Mapping):
                venue = str(source.get("display_name") or "").strip()
        record = {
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
            "abstract": decode_inverted_index(
                item.get("abstract_inverted_index")
            ),
            "verified_via_cite_check": False,
        }
        if _within_cutoff(record["publication_date"], record["year"], cutoff):
            results.append(record)
    return results


def search_arxiv(
    query: str,
    *,
    cutoff_date: str | None = None,
    categories: Sequence[str] = (),
    max_results: int = 8,
    timeout_seconds: float = 15.0,
) -> list[dict[str, Any]]:
    """Searches arXiv Atom API with optional category filter and cutoff."""
    cutoff = models.validate_cutoff_date(cutoff_date)
    limit = max(1, min(int(max_results), 30))
    search_expr = f"all:{query.strip()}"
    if categories:
        cat_expr = " OR ".join(f"cat:{cat}*" for cat in categories)
        search_expr = f"({search_expr}) AND ({cat_expr})"
    params = {
        "search_query": search_expr,
        "start": "0",
        "max_results": str(limit),
    }
    url = f"{_ARXIV_API_URL}?{urllib.parse.urlencode(params)}"
    xml_text = _http_get_text(url, "arxiv", timeout_seconds=timeout_seconds)
    root = ET.fromstring(xml_text)
    results: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ARXIV_NS):
        raw_id = (entry.findtext("atom:id", "", _ARXIV_NS) or "").strip()
        arxiv_id = raw_id.rsplit("/", 1)[-1] if "/" in raw_id else raw_id
        arxiv_id = re.sub(r"v\d+$", "", arxiv_id)
        title = re.sub(
            r"\s+",
            " ",
            (entry.findtext("atom:title", "", _ARXIV_NS) or "").strip(),
        )
        summary = re.sub(
            r"\s+",
            " ",
            (entry.findtext("atom:summary", "", _ARXIV_NS) or "").strip(),
        )
        published = (
            entry.findtext("atom:published", "", _ARXIV_NS) or ""
        ).strip()
        pub_date = published[:10] if len(published) >= 10 else None
        year = int(pub_date[:4]) if pub_date and pub_date[:4].isdigit() else None
        authors = [
            (author.findtext("atom:name", "", _ARXIV_NS) or "").strip()
            for author in entry.findall("atom:author", _ARXIV_NS)
        ]
        record = {
            "source": "arxiv",
            "identifier": f"arXiv:{arxiv_id}" if arxiv_id else raw_id,
            "arxiv_id": arxiv_id or None,
            "title": title,
            "authors": [name for name in authors if name][:8],
            "year": year,
            "publication_date": pub_date,
            "venue": "arXiv",
            "abstract": summary,
            "verified_via_cite_check": False,
        }
        if _within_cutoff(pub_date, year, cutoff):
            results.append(record)
    return results


def verify_citations_via_bridge(
    candidates: Sequence[Mapping[str, Any]],
    *,
    bridge: CiteCheckBridge | None = None,
    cutoff_date: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Verifies candidate citations via ``cite-check`` and enforces cutoff.

    Zero unverified citations are returned in the verified list.

    Args:
      candidates: Candidate paper/citation dictionaries.
      bridge: Optional :class:`CiteCheckBridge` (auto-located if omitted).
      cutoff_date: Optional upper publication cutoff ``YYYY`` or ``YYYY-MM-DD``.

    Returns:
      Tuple ``(verified_citations, rejected_citations)``.
    """
    cutoff = models.validate_cutoff_date(cutoff_date)
    active_bridge = bridge if bridge is not None else CiteCheckBridge()
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for item in candidates:
        record = dict(item)
        identifier = str(record.get("identifier") or "").strip()
        if not identifier:
            record["rejection_reason"] = "missing_identifier"
            rejected.append(record)
            continue
        if not _within_cutoff(
            record.get("publication_date"), record.get("year"), cutoff
        ):
            record["rejection_reason"] = "after_cutoff_date"
            rejected.append(record)
            continue
        if record.get("verified_via_cite_check") is True:
            verified.append(record)
            continue
        if not active_bridge.available:
            record["rejection_reason"] = "cite_check_unavailable"
            rejected.append(record)
            continue
        response = active_bridge.resolve_citation(identifier)
        if not response.get("ok"):
            record["rejection_reason"] = str(
                response.get("error") or "cite_check_unresolved"
            )
            rejected.append(record)
            continue
        # Handle both single and list resolution payloads permissively.
        resolved_status = str(response.get("status") or "").lower()
        if resolved_status in ("not_found", "retracted", "error"):
            record["rejection_reason"] = f"cite_check_{resolved_status}"
            rejected.append(record)
            continue
        record["verified_via_cite_check"] = True
        if response.get("title") and not record.get("title"):
            record["title"] = str(response["title"])
        if response.get("year") and not record.get("year"):
            record["year"] = response["year"]
        verified.append(record)
    return verified, rejected


def summarize_tabular_dataset(
    dataset_path: pathlib.Path | str,
    *,
    max_rows: int = 5000,
) -> dict[str, Any]:
    """Computes a safe, read-only statistical EDA summary for CSV/JSON data.

    Designed for data-driven discovery benchmarks (e.g., DiscoveryBench and
    HypoBench) without executing arbitrary code on user data.

    Args:
      dataset_path: Path to a ``.csv``, ``.tsv``, ``.json``, or ``.jsonl`` file.
      max_rows: Maximum rows scanned to bound memory/latency.

    Returns:
      Dictionary with row count, column types, missing rates, numeric summary
      statistics (mean, std, min, max), top categorical levels, and top numeric
      Pearson correlations.

    Raises:
      exceptions.GroundingError: If the file cannot be parsed safely.
    """
    path = pathlib.Path(dataset_path).expanduser().resolve()
    if not path.is_file():
        raise exceptions.GroundingError(
            f"Dataset file not found: {path}",
            details={"dataset_path": str(path)},
        )

    rows: list[dict[str, Any]] = []
    suffix = path.suffix.lower()
    try:
        if suffix in (".csv", ".tsv"):
            delimiter = "\t" if suffix == ".tsv" else ","
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                reader = csv.DictReader(handle, delimiter=delimiter)
                for idx, row in enumerate(reader):
                    if idx >= max_rows:
                        break
                    rows.append(dict(row))
        elif suffix == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                rows = [
                    dict(item)
                    for item in raw[:max_rows]
                    if isinstance(item, Mapping)
                ]
            elif isinstance(raw, Mapping):
                rows = [dict(raw)]
        elif suffix == ".jsonl":
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for idx, line in enumerate(handle):
                    if idx >= max_rows:
                        break
                    stripped = line.strip()
                    if stripped:
                        item = json.loads(stripped)
                        if isinstance(item, Mapping):
                            rows.append(dict(item))
        else:
            raise exceptions.GroundingError(
                f"Unsupported dataset format {suffix!r}; expected CSV/TSV/JSON.",
                details={"dataset_path": str(path)},
            )
    except (OSError, json.JSONDecodeError, csv.Error) as exc:
        raise exceptions.GroundingError(
            f"Failed to read dataset {path}: {exc}",
            details={"dataset_path": str(path)},
        ) from exc

    columns: list[str] = []
    seen_cols: set[str] = set()
    for row in rows:
        for col in row:
            if col is not None and col not in seen_cols:
                seen_cols.add(col)
                columns.append(col)

    col_summaries: dict[str, dict[str, Any]] = {}
    numeric_series: dict[str, list[float | None]] = {}
    num_rows = len(rows)

    for col in columns:
        nums: list[float] = []
        series: list[float | None] = []
        cats: dict[str, int] = {}
        missing = 0
        for row in rows:
            val = row.get(col)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing += 1
                series.append(None)
                continue
            try:
                parsed = float(val)
                if math.isfinite(parsed):
                    nums.append(parsed)
                    series.append(parsed)
                    continue
            except (TypeError, ValueError):
                pass
            series.append(None)
            text_val = str(val).strip()
            cats[text_val] = cats.get(text_val, 0) + 1

        non_missing = num_rows - missing
        if non_missing > 0 and len(nums) >= 0.8 * non_missing:
            mean_val = sum(nums) / len(nums)
            var = sum((val - mean_val) ** 2 for val in nums) / len(nums)
            col_summaries[col] = {
                "kind": "numeric",
                "count": len(nums),
                "missing": missing,
                "mean": round(mean_val, 6),
                "std": round(math.sqrt(var), 6),
                "min": round(min(nums), 6),
                "max": round(max(nums), 6),
            }
            numeric_series[col] = series
        else:
            top_vals = sorted(
                cats.items(), key=lambda pair: (-pair[1], pair[0])
            )[:5]
            col_summaries[col] = {
                "kind": "categorical",
                "count": non_missing,
                "missing": missing,
                "unique_count": len(cats),
                "top_values": [
                    {"value": label, "count": cnt} for label, cnt in top_vals
                ],
            }

    correlations: list[dict[str, Any]] = []
    num_cols = sorted(numeric_series)
    for idx_a, col_a in enumerate(num_cols):
        for col_b in num_cols[idx_a + 1 :]:
            paired_a: list[float] = []
            paired_b: list[float] = []
            for val_a, val_b in zip(
                numeric_series[col_a], numeric_series[col_b]
            ):
                if val_a is not None and val_b is not None:
                    paired_a.append(val_a)
                    paired_b.append(val_b)
            if len(paired_a) < 3:
                continue
            mean_a = sum(paired_a) / len(paired_a)
            mean_b = sum(paired_b) / len(paired_b)
            cov = sum(
                (xa - mean_a) * (xb - mean_b)
                for xa, xb in zip(paired_a, paired_b)
            )
            std_a = math.sqrt(sum((xa - mean_a) ** 2 for xa in paired_a))
            std_b = math.sqrt(sum((xb - mean_b) ** 2 for xb in paired_b))
            if std_a > 0.0 and std_b > 0.0:
                corr = cov / (std_a * std_b)
                correlations.append(
                    {
                        "column_a": col_a,
                        "column_b": col_b,
                        "pearson_r": round(corr, 4),
                        "n_paired": len(paired_a),
                    }
                )
    correlations.sort(
        key=lambda item: (-abs(float(item["pearson_r"])), item["column_a"])
    )

    return {
        "dataset_path": str(path),
        "format": suffix.lstrip("."),
        "rows_scanned": num_rows,
        "column_count": len(columns),
        "columns": col_summaries,
        "top_correlations": correlations[:10],
    }


def run_grounding_pipeline(
    *,
    queries: Sequence[str],
    domain_adapter: str = config.DEFAULT_DOMAIN_ADAPTER,
    cutoff_date: str | None = None,
    max_results_per_query: int = 8,
    seed_openalex_ids: Sequence[str] = (),
    verify_citations: bool = True,
    dataset_paths: Sequence[str] = (),
    offline: bool = False,
    mock_papers: Sequence[Mapping[str, Any]] | None = None,
    bridge: CiteCheckBridge | None = None,
) -> dict[str, Any]:
    """Runs background-independent literature grounding and optional data EDA."""
    adapter = config.validate_domain_adapter(domain_adapter)
    profile = DOMAIN_ADAPTER_PROFILES[adapter]
    cutoff = models.validate_cutoff_date(cutoff_date)
    raw_papers: list[dict[str, Any]] = []
    warnings: list[str] = []

    if mock_papers is not None:
        for paper in mock_papers:
            rec = dict(paper)
            if _within_cutoff(
                rec.get("publication_date"), rec.get("year"), cutoff
            ):
                raw_papers.append(rec)
    elif not offline:
        for query in queries:
            if not query.strip():
                continue
            try:
                raw_papers.extend(
                    search_openalex(
                        query,
                        cutoff_date=cutoff,
                        max_results=max_results_per_query,
                    )
                )
            except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
                warnings.append(f"OpenAlex search failed for {query!r}: {exc}")
            try:
                raw_papers.extend(
                    search_arxiv(
                        query,
                        cutoff_date=cutoff,
                        categories=profile["arxiv_categories"],
                        max_results=max_results_per_query,
                    )
                )
            except (urllib.error.URLError, OSError, ET.ParseError) as exc:
                warnings.append(f"arXiv search failed for {query!r}: {exc}")
        for seed_id in seed_openalex_ids:
            try:
                raw_papers.extend(
                    search_openalex(
                        seed_openalex_id=seed_id,
                        cutoff_date=cutoff,
                        max_results=max_results_per_query,
                    )
                )
            except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
                warnings.append(f"OpenAlex citation hop failed for {seed_id}: {exc}")

    # Deduplicate raw papers by canonical identifier.
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for paper in raw_papers:
        ident = str(paper.get("identifier") or "").strip().lower()
        if ident and ident in seen_ids:
            continue
        if ident:
            seen_ids.add(ident)
        deduped.append(paper)

    if verify_citations:
        verified, rejected = verify_citations_via_bridge(
            deduped, bridge=bridge, cutoff_date=cutoff
        )
    else:
        verified = [
            paper
            for paper in deduped
            if paper.get("verified_via_cite_check") is True
        ]
        rejected = [
            paper
            for paper in deduped
            if paper.get("verified_via_cite_check") is not True
        ]

    data_summaries: list[dict[str, Any]] = []
    for ds_path in dataset_paths:
        if ds_path and str(ds_path).strip():
            data_summaries.append(summarize_tabular_dataset(ds_path))

    return {
        "domain_adapter": adapter,
        "adapter_profile": profile,
        "cutoff_date": cutoff,
        "offline": offline,
        "papers": deduped,
        "verified_citations": verified,
        "rejected_citations": rejected,
        "data_summary": data_summaries,
        "warnings": warnings,
    }
