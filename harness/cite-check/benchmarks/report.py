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
# # Benchmark Report & Provenance Layer
#
# Collects git and runtime provenance without leaking API secrets, builds
# schema-version-1 benchmark run reports, writes timestamped JSON and Markdown
# artifacts, and loads/validates saved reports for regression comparison.

# %% Imports
from collections.abc import Mapping, Sequence
import datetime as dt
import json
import os
import pathlib
import platform
import re
import subprocess
from typing import Any, TypeGuard

# %% [markdown]
# ## Constants and Reference Baselines
#
# Schema version, path defaults, secret-key redaction patterns, and non-gating
# published reference baselines for context in Markdown reports.

# %% Constants
SCHEMA_VERSION: int = 1
DEFAULT_RUNS_DIRNAME: str = ".benchmark-runs"
REQUIRED_REPORT_FIELDS: tuple[str, ...] = (
    "schema_version",
    "run_id",
    "timestamp_utc",
    "track",
    "dataset",
    "split",
    "slice",
    "slice_sha256",
    "provenance",
    "metrics",
)
_SECRET_KEY_PATTERN = re.compile(
    r"(api[_-]?key|token|secret|password|passwd|auth|bearer|credential)",
    re.IGNORECASE,
)
_SAFE_SEGMENT_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")
_GIT_TIMEOUT_SECONDS: float = 5.0

DEEPMIND_REFERENCE_BASELINES: dict[str, dict[str, Any]] = {
    "A": {
        "system": "Google DeepMind Citation Checker (Gemini 4 Argon)",
        "task": "Reference Existence",
        "precision": "90.2% (+/-0.7%)",
        "recall": "70.1% (+/-1.8%)",
        "f1": "~78.9%",
        "accuracy": None,
    },
    "B": {
        "system": (
            "Google DeepMind Attributed Claim Verification (Gemini 4 Carbon)"
        ),
        "task": "Attributed Claim Verification",
        "precision": "95.1%",
        "recall": "76.2%",
        "f1": "~84.6%",
        "accuracy": "86.0%",
    },
}

# %% [markdown]
# ## Secret-Safe Provenance Collection
#
# Inspects git commit metadata gracefully (including worktrees and non-git
# sandboxes) and records only boolean flags for configured API keys.


# %% Git metadata helpers
def _run_git_command(
    args: Sequence[str],
    cwd: pathlib.Path,
) -> str | None:
    """Runs a git subcommand and returns stripped stdout or None on failure.

    Args:
        args: Git command arguments after ``git``.
        cwd: Working directory in which to execute git.

    Returns:
        Stripped standard output string when git exits with status 0, or
        ``None`` if git is unavailable, fails, or times out.
    """
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def _detect_git_state(
    repo_root: pathlib.Path,
) -> tuple[str | None, bool | None]:
    """Detects git HEAD SHA and dirty flag without failing outside git.

    Args:
        repo_root: Directory inside a repository, worktree, or plain folder.

    Returns:
        A tuple ``(git_sha, git_dirty)`` where either value is ``None`` when
        git metadata cannot be queried safely.
    """
    if not repo_root.exists():
        return None, None
    git_sha = _run_git_command(["rev-parse", "HEAD"], repo_root)
    if not git_sha:
        return None, None
    status_out = _run_git_command(["status", "--porcelain"], repo_root)
    git_dirty = None if status_out is None else bool(status_out)
    return git_sha, git_dirty


# %% Secret-redaction and engine-version helpers
def _is_secret_key_name(key: str) -> bool:
    """Returns whether a metadata key name looks like an API secret."""
    lowered = key.lower()
    if lowered.endswith(("_configured", "_enabled")):
        return False
    return bool(_SECRET_KEY_PATTERN.search(lowered))


def _sanitize_metadata_value(value: Any) -> Any:
    """Recursively drops secret-looking keys from nested metadata dicts.

    Args:
        value: Arbitrary JSON-serializable metadata value.

    Returns:
        A JSON-safe copy with any secret-like mapping keys removed.
    """
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if _is_secret_key_name(key_str):
                continue
            cleaned[key_str] = _sanitize_metadata_value(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_sanitize_metadata_value(item) for item in value]
    if isinstance(value, pathlib.Path):
        return str(value)
    return value


def _detect_engine_version(repo_root: pathlib.Path) -> str:
    """Reads the cite-check skill version from SKILL.md if available."""
    candidates = (
        repo_root / "harness" / "cite-check" / "SKILL.md",
        pathlib.Path(__file__).resolve().parent.parent / "SKILL.md",
    )
    version_pattern = re.compile(r'^\s*version:\s*["\']?([^"\'\s]+)["\']?')
    for candidate in candidates:
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines()[:40]:
            match = version_pattern.match(line)
            if match:
                return match.group(1)
    return "unknown"


# %% Collect provenance
def collect_provenance(
    *,
    engine_version: str | None = None,
    cache_mode: str = "cold",
    judge: str | Mapping[str, Any] | None = None,
    repo_root: pathlib.Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Collects benchmark runtime and repository provenance safely.

    Never records actual API keys, bearer tokens, or secret credentials;
    only boolean presence flags (``ads_enabled``, ``openalex_key_configured``)
    are emitted.

    Args:
        engine_version: Explicit cite-check engine version string, or ``None``
            to infer from ``harness/cite-check/SKILL.md``.
        cache_mode: Cache strategy used by the run (e.g. ``"cold"``,
            ``"warm"``, ``"offline"``).
        judge: Optional judge adapter name or metadata mapping for Track B.
            Secret-looking keys inside a mapping are stripped automatically.
        repo_root: Repository directory to inspect for git metadata. Defaults
            to the current working directory.
        environ: Optional environment variable mapping used instead of
            ``os.environ`` (useful for deterministic unit tests).
        extra: Optional additional non-secret provenance metadata.

    Returns:
        Provenance dictionary matching schema version 1.
    """
    root_path = (
        pathlib.Path(repo_root) if repo_root is not None else pathlib.Path.cwd()
    )
    env = os.environ if environ is None else environ
    git_sha, git_dirty = _detect_git_state(root_path)
    resolved_version = (
        engine_version
        if engine_version is not None and engine_version.strip()
        else _detect_engine_version(root_path)
    )
    sanitized_judge: Any = (
        _sanitize_metadata_value(judge) if judge is not None else None
    )
    provenance: dict[str, Any] = {
        "git_sha": git_sha,
        "git_dirty": git_dirty,
        "engine_version": resolved_version,
        "python_version": platform.python_version(),
        "cache_mode": str(cache_mode),
        "judge": sanitized_judge,
        "ads_enabled": bool(env.get("ADS_API_TOKEN", "").strip()),
        "openalex_key_configured": bool(
            env.get("OPENALEX_API_KEY", "").strip()
        ),
    }
    if extra is not None:
        cleaned_extra = _sanitize_metadata_value(extra)
        if isinstance(cleaned_extra, dict):
            for key, value in cleaned_extra.items():
                if key not in provenance:
                    provenance[key] = value
    return provenance


# %% [markdown]
# ## Run Report Construction, Validation, and Persistence
#
# Normalizes timestamps and run identifiers, builds schema-version-1 report
# dictionaries, and reads/writes `<output_dir>/<run_id>/run.json` + `report.md`.


# %% Track, timestamp, and run-ID helpers
def _normalize_track(track: str) -> str:
    """Normalizes track labels to canonical ``'A'`` or ``'B'``."""
    cleaned = track.strip().upper()
    if cleaned in ("A", "TRACK_A", "TRACK-A"):
        return "A"
    if cleaned in ("B", "TRACK_B", "TRACK-B"):
        return "B"
    raise ValueError(
        f"Unsupported benchmark track: {track!r} (expected A or B)"
    )


def _format_utc_timestamp(
    timestamp_utc: dt.datetime | None,
) -> tuple[str, str]:
    """Formats a UTC datetime as ISO-8601 and compact run-ID prefix.

    Args:
        timestamp_utc: Optional datetime. Naive datetimes are treated as UTC;
            ``None`` uses the current UTC wall clock.

    Returns:
        Tuple ``(iso_timestamp, compact_timestamp)`` in UTC.
    """
    utc = dt.timezone.utc  # noqa: UP017 - Python 3.10 compatibility.
    if timestamp_utc is None:
        moment = dt.datetime.now(utc)
    elif timestamp_utc.tzinfo is None:
        moment = timestamp_utc.replace(tzinfo=utc)
    else:
        moment = timestamp_utc.astimezone(utc)
    return (
        moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        moment.strftime("%Y%m%dT%H%M%SZ"),
    )


def _sanitize_segment(raw: str) -> str:
    """Sanitizes a run-ID path segment to filesystem-safe characters."""
    cleaned = _SAFE_SEGMENT_PATTERN.sub("_", raw.strip()).strip("._-")
    return cleaned or "unknown"


def make_run_id(
    track: str,
    dataset: str,
    slice_name: str,
    *,
    timestamp_utc: dt.datetime | None = None,
    stage: str | None = None,
) -> str:
    """Builds a deterministic filesystem-safe timestamped run identifier.

    Args:
        track: Benchmark track (``"A"`` or ``"B"``).
        dataset: Dataset identifier (e.g. ``"hallmark_v1.2"``).
        slice_name: Slice name (e.g. ``"smoke"``, ``"dev"``, ``"full"``).
        timestamp_utc: Optional UTC timestamp; defaults to now.
        stage: Optional Track B stage suffix (e.g. ``"retrieval"``, ``"full"``).

    Returns:
        Formatted run identifier such as
        ``"20261210T034500Z-track_a-hallmark_v1.2-dev"``.
    """
    normalized_track = _normalize_track(track)
    _, compact_ts = _format_utc_timestamp(timestamp_utc)
    parts = [
        compact_ts,
        f"track_{normalized_track.lower()}",
        _sanitize_segment(dataset),
        _sanitize_segment(slice_name),
    ]
    if stage is not None and stage.strip():
        parts.append(_sanitize_segment(stage))
    return "-".join(parts)


# %% Build run report
def build_run_report(
    *,
    track: str,
    dataset: str,
    split: str,
    slice_name: str,
    slice_sha256: str,
    metrics: Mapping[str, Any],
    dataset_sha256: str = "",
    by_category: Mapping[str, Any] | None = None,
    by_tier: Mapping[str, Any] | None = None,
    telemetry: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    provenance: Mapping[str, Any] | None = None,
    run_id: str | None = None,
    timestamp_utc: dt.datetime | None = None,
    stage: str | None = None,
    subtests: Mapping[str, Any] | None = None,
    notes: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Constructs a validated schema-version-1 benchmark run report dict.

    Args:
        track: Benchmark track (``"A"`` or ``"B"``).
        dataset: Dataset registry identifier (e.g. ``"hallmark_v1.2"``).
        split: Dataset split name (e.g. ``"dev_public"``, ``"dev"``).
        slice_name: Slice preset or custom slice name (e.g. ``"dev"``).
        slice_sha256: SHA-256 digest of the ordered evaluated item/pair IDs.
        metrics: Headline metrics mapping for the run.
        dataset_sha256: SHA-256 digest of the cached dataset files.
        by_category: Optional per-category metric breakdown.
        by_tier: Optional per-difficulty-tier metric breakdown.
        telemetry: Optional runtime/API/token telemetry dictionary.
        items: Optional per-item prediction and outcome records.
        provenance: Optional provenance mapping from ``collect_provenance``.
            Collected automatically when omitted.
        run_id: Optional explicit run identifier. Generated automatically
            when omitted.
        timestamp_utc: Optional UTC datetime for report timestamping.
        stage: Optional Track B stage identifier (``"retrieval"`` or
            ``"full"``).
        subtests: Optional HALLMARK atomic subtest diagnostic mapping.
        notes: Optional human-readable notes attached to the run.

    Returns:
        Schema-version-1 report dictionary ready for JSON serialization and
        Markdown rendering.
    """
    if not slice_sha256 or not slice_sha256.strip():
        raise ValueError("slice_sha256 must be a non-empty digest string")
    normalized_track = _normalize_track(track)
    iso_ts, _ = _format_utc_timestamp(timestamp_utc)
    resolved_run_id = (
        run_id.strip()
        if run_id is not None and run_id.strip()
        else make_run_id(
            normalized_track,
            dataset,
            slice_name,
            timestamp_utc=timestamp_utc,
            stage=stage,
        )
    )
    resolved_provenance = (
        _sanitize_metadata_value(dict(provenance))
        if provenance is not None
        else collect_provenance()
    )
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": resolved_run_id,
        "timestamp_utc": iso_ts,
        "track": normalized_track,
        "dataset": str(dataset),
        "split": str(split),
        "slice": str(slice_name),
        "slice_sha256": slice_sha256.strip(),
        "dataset_sha256": str(dataset_sha256),
        "provenance": resolved_provenance,
        "metrics": dict(metrics),
        "by_category": dict(by_category) if by_category is not None else {},
        "telemetry": dict(telemetry) if telemetry is not None else {},
        "items": [dict(item) for item in items] if items is not None else [],
    }
    if stage is not None and stage.strip():
        report["stage"] = stage.strip()
    if by_tier is not None:
        report["by_tier"] = dict(by_tier)
    if subtests is not None:
        report["subtests"] = dict(subtests)
    if notes is not None:
        report["notes"] = [str(note) for note in notes]
    return report


# %% Validation helpers
def _validate_run_id_safe(run_id: str) -> None:
    """Ensures a run_id is a single safe directory component."""
    if not run_id or "/" in run_id or "\\" in run_id or run_id in (".", ".."):
        raise ValueError(f"Unsafe or empty run_id: {run_id!r}")
    if ".." in pathlib.Path(run_id).parts:
        raise ValueError(f"Unsafe path traversal in run_id: {run_id!r}")


def _validate_report_schema(report: Mapping[str, Any]) -> None:
    """Validates schema version and required fields on a report mapping.

    Args:
        report: Candidate report dictionary.

    Raises:
        ValueError: If schema_version is unsupported or required fields are
            missing or malformed.
    """
    version = report.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported run report schema_version={version!r} "
            f"(expected {SCHEMA_VERSION})"
        )
    missing = [field for field in REQUIRED_REPORT_FIELDS if field not in report]
    if missing:
        raise ValueError(
            f"Run report missing required fields: {', '.join(missing)}"
        )
    _normalize_track(str(report["track"]))
    _validate_run_id_safe(str(report["run_id"]))
    if not isinstance(report["metrics"], Mapping):
        raise ValueError("Run report 'metrics' field must be a JSON object")


# %% [markdown]
# ## Markdown Report Rendering
#
# Renders Track A (dual operating points + HALLMARK subtests/tiers) and
# Track B (Stage B1 retrieval + Stage B2 entailment/SciFact/grounding) reports
# with operational telemetry and a non-gating reference-comparison note.


# %% Formatting helpers
def _is_number(value: Any) -> TypeGuard[int | float]:
    """Returns True for int/float scalars excluding booleans."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fmt_metric(value: Any, *, percent: bool = False) -> str:
    """Formats a metric scalar cleanly for Markdown tables."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if percent:
            return f"{value * 100.0:.2f}%"
        return f"{value:.4f}"
    return str(value)


def _fmt_rate_with_ci(metrics: Mapping[str, Any], key: str) -> str:
    """Formats a rate metric with optional Wilson 95% CI when available."""
    base = metrics.get(key)
    if not _is_number(base):
        return _fmt_metric(base)
    ci_bounds = metrics.get(f"{key}_ci_95") or metrics.get(f"{key}_ci")
    if (
        isinstance(ci_bounds, Sequence)
        and len(ci_bounds) == 2
        and _is_number(ci_bounds[0])
        and _is_number(ci_bounds[1])
    ):
        return (
            f"{float(base):.4f} "
            f"[{float(ci_bounds[0]):.4f}, {float(ci_bounds[1]):.4f}]"
        )
    ci_low = metrics.get(f"{key}_ci_low")
    ci_high = metrics.get(f"{key}_ci_high")
    if _is_number(ci_low) and _is_number(ci_high):
        return f"{float(base):.4f} [{float(ci_low):.4f}, {float(ci_high):.4f}]"
    return f"{float(base):.4f}"


def _md_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> list[str]:
    """Builds GitHub-flavored Markdown table lines."""
    header_line = " | ".join(headers)
    sep_line = " | ".join("---" for _ in headers)
    lines = [f"| {header_line} |", f"| {sep_line} |"]
    for row in rows:
        escaped = " | ".join(str(cell).replace("|", "\\|") for cell in row)
        lines.append(f"| {escaped} |")
    return lines


def _resolve_operating_points(
    metrics: Mapping[str, Any],
) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """Extracts Track A conservative and strict operating-point dicts."""
    nested = metrics.get("operating_points")
    container: Mapping[str, Any] = (
        nested if isinstance(nested, Mapping) else metrics
    )
    conservative = container.get("conservative")
    strict = container.get("strict")
    return (
        conservative if isinstance(conservative, Mapping) else None,
        strict if isinstance(strict, Mapping) else None,
    )


# %% Track A Markdown sections
def _render_track_a_metrics(
    metrics: Mapping[str, Any],
    subtests: Mapping[str, Any] | None,
) -> list[str]:
    """Renders Track A dual operating-point metrics and optional subtests."""
    lines: list[str] = ["## Headline Metrics (Track A)", ""]
    conservative, strict = _resolve_operating_points(metrics)
    metric_specs = (
        ("Precision", "precision", False),
        ("Recall (Decided)", "recall", False),
        ("Recall (All Items)", "recall_all_items", False),
        ("F1", "f1", False),
        ("FPR (95% CI)", "fpr", True),
        ("MCC", "mcc", False),
        ("Tier-Weighted F1", "tier_weighted_f1", False),
        ("Unresolved Rate", "unresolved_rate", False),
    )
    if conservative is not None or strict is not None:
        rows: list[list[str]] = []
        for label, key, use_ci in metric_specs:
            cons_val = _lookup_track_a_metric(conservative, metrics, key)
            strict_val = _lookup_track_a_metric(strict, metrics, key)
            if cons_val is None and strict_val is None:
                continue
            if use_ci:
                cons_str = (
                    _fmt_rate_with_ci(conservative, key)
                    if conservative is not None
                    else "-"
                )
                strict_str = (
                    _fmt_rate_with_ci(strict, key)
                    if strict is not None
                    else "-"
                )
            else:
                cons_str = _fmt_metric(cons_val)
                strict_str = _fmt_metric(strict_val)
            rows.append([label, cons_str, strict_str])
        lines.extend(
            _md_table(
                [
                    "Metric",
                    "Conservative (Existence)",
                    "Strict (Bibliographic Integrity)",
                ],
                rows,
            )
        )
    else:
        rows = []
        for label, key, use_ci in metric_specs:
            val = _lookup_track_a_metric(metrics, metrics, key)
            if val is None:
                continue
            formatted = (
                _fmt_rate_with_ci(metrics, key) if use_ci else _fmt_metric(val)
            )
            rows.append([label, formatted])
        lines.extend(_md_table(["Metric", "Value"], rows))

    extra_rows = _collect_extra_scalar_rows(
        metrics,
        excluded={
            "precision",
            "recall",
            "recall_all_items",
            "all_items_recall",
            "f1",
            "fpr",
            "fpr_ci_low",
            "fpr_ci_high",
            "fpr_ci_95",
            "fpr_ci",
            "mcc",
            "tier_weighted_f1",
            "unresolved_rate",
            "conservative",
            "strict",
            "operating_points",
            "by_tier",
            "subtests",
        },
    )
    if extra_rows:
        lines.extend(["", "### Additional Track A Signals", ""])
        lines.extend(_md_table(["Signal", "Value"], extra_rows))

    subtest_map = subtests
    if subtest_map is None and isinstance(metrics.get("subtests"), Mapping):
        subtest_map = metrics["subtests"]
    if subtest_map:
        lines.extend(["", "### HALLMARK Atomic Subtests", ""])
        sub_rows: list[list[str]] = []
        for name, entry in sorted(subtest_map.items()):
            if isinstance(entry, Mapping):
                sub_rows.append(
                    [
                        str(name),
                        _fmt_metric(entry.get("accuracy")),
                        _fmt_metric(entry.get("n") or entry.get("total")),
                        _fmt_metric(entry.get("correct")),
                    ]
                )
            else:
                sub_rows.append([str(name), _fmt_metric(entry), "-", "-"])
        lines.extend(
            _md_table(["Subtest", "Accuracy", "Total", "Correct"], sub_rows)
        )
    return lines


def _lookup_track_a_metric(
    point: Mapping[str, Any] | None,
    top_metrics: Mapping[str, Any],
    key: str,
) -> Any:
    """Looks up a Track A metric with alias fallback for recall_all_items."""
    if point is None:
        return None
    if key in point:
        return point[key]
    if key == "recall_all_items" and "all_items_recall" in point:
        return point["all_items_recall"]
    if key == "unresolved_rate" and key in top_metrics:
        return top_metrics[key]
    return None


def _collect_extra_scalar_rows(
    mapping: Mapping[str, Any],
    *,
    excluded: set[str],
) -> list[list[str]]:
    """Collects remaining scalar entries as sorted Markdown table rows."""
    rows: list[list[str]] = []
    for key, value in sorted(mapping.items()):
        if key in excluded or isinstance(value, (Mapping, list, tuple)):
            continue
        rows.append([str(key), _fmt_metric(value)])
    return rows


# %% Track B Markdown sections
def _extract_track_b_sections(
    metrics: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Splits Track B metrics into Stage B1 retrieval and Stage B2 dicts."""
    retrieval_raw = metrics.get("retrieval") or metrics.get("stage_b1")
    entailment_raw = metrics.get("entailment") or metrics.get("stage_b2")
    retrieval: dict[str, Any] = (
        dict(retrieval_raw) if isinstance(retrieval_raw, Mapping) else {}
    )
    entailment: dict[str, Any] = (
        dict(entailment_raw) if isinstance(entailment_raw, Mapping) else {}
    )
    for key in ("scifact", "error_detection", "grounding", "classification"):
        if key in metrics and key not in entailment:
            entailment[key] = metrics[key]
    for key, value in metrics.items():
        if isinstance(value, Mapping):
            continue
        if key.startswith(
            (
                "rationale_",
                "mrr",
                "tag_roundtrip",
                "splitter_",
                "fulltext_xml",
                "retrieval_",
            )
        ):
            retrieval.setdefault(key, value)
        else:
            entailment.setdefault(key, value)
    return retrieval, entailment


def _render_track_b_metrics(metrics: Mapping[str, Any]) -> list[str]:
    """Renders Track B Stage B1 retrieval and Stage B2 entailment tables."""
    lines: list[str] = ["## Headline Metrics (Track B)", ""]
    retrieval, entailment = _extract_track_b_sections(metrics)

    if retrieval:
        lines.extend(
            [
                "### Stage B1 — Deterministic Retrieval & Coordinate Tags",
                "",
            ]
        )
        ret_rows = [
            [str(key), _fmt_metric(val)]
            for key, val in sorted(retrieval.items())
            if not isinstance(val, Mapping)
        ]
        lines.extend(_md_table(["Metric", "Value"], ret_rows))
        lines.append("")

    if entailment:
        lines.extend(
            [
                "### Stage B2 — Claim-Support Entailment & Grounding",
                "",
            ]
        )
        ent_rows: list[list[str]] = []
        scifact_block = entailment.get("scifact")
        for key, val in sorted(entailment.items()):
            if key == "scifact":
                continue
            if isinstance(val, Mapping):
                for sub_key, sub_val in sorted(val.items()):
                    if not isinstance(sub_val, Mapping):
                        ent_rows.append(
                            [f"{key}.{sub_key}", _fmt_metric(sub_val)]
                        )
            elif not isinstance(val, (list, tuple)):
                ent_rows.append([str(key), _fmt_metric(val)])
        if ent_rows:
            lines.extend(_md_table(["Metric", "Value"], ent_rows))
            lines.append("")
        if isinstance(scifact_block, Mapping):
            lines.extend(["#### Official SciFact Evaluator Metrics", ""])
            sf_rows: list[list[str]] = []
            for metric_name, entry in sorted(scifact_block.items()):
                if isinstance(entry, Mapping):
                    sf_rows.append(
                        [
                            str(metric_name),
                            _fmt_metric(entry.get("precision")),
                            _fmt_metric(entry.get("recall")),
                            _fmt_metric(entry.get("f1")),
                        ]
                    )
                else:
                    sf_rows.append(
                        [str(metric_name), "-", "-", _fmt_metric(entry)]
                    )
            lines.extend(
                _md_table(
                    ["SciFact Metric", "Precision", "Recall", "F1"], sf_rows
                )
            )
            lines.append("")
    if not retrieval and not entailment:
        lines.append("_No Track B metrics recorded._")
    return lines


# %% Breakdown, telemetry, and reference-comparison sections
def _render_breakdown_table(
    title: str,
    key_label: str,
    breakdown: Mapping[str, Any],
) -> list[str]:
    """Renders a per-category or per-tier breakdown Markdown table."""
    if not breakdown:
        return []
    lines = [f"## {title}", ""]
    rows: list[list[str]] = []
    for group_name, raw_stats in sorted(
        breakdown.items(), key=lambda pair: str(pair[0])
    ):
        if not isinstance(raw_stats, Mapping):
            rows.append(
                [
                    str(group_name),
                    "-",
                    _fmt_metric(raw_stats),
                    "-",
                    "-",
                    "-",
                    "-",
                ]
            )
            continue
        stats: Mapping[str, Any] = raw_stats
        if isinstance(raw_stats.get("strict"), Mapping):
            stats = raw_stats["strict"]
        elif isinstance(raw_stats.get("conservative"), Mapping):
            stats = raw_stats["conservative"]
        count = stats.get("n", stats.get("total", raw_stats.get("total")))
        rows.append(
            [
                str(group_name),
                _fmt_metric(count),
                _fmt_metric(stats.get("precision")),
                _fmt_metric(stats.get("recall")),
                _fmt_metric(stats.get("f1")),
                _fmt_metric(stats.get("fpr")),
                _fmt_metric(
                    stats.get(
                        "unresolved",
                        stats.get("unresolved_rate"),
                    )
                ),
            ]
        )
    lines.extend(
        _md_table(
            [
                key_label,
                "N",
                "Precision",
                "Recall",
                "F1",
                "FPR",
                "Unresolved",
            ],
            rows,
        )
    )
    return lines


def _render_telemetry_section(telemetry: Mapping[str, Any]) -> list[str]:
    """Renders operational latency, API request, and token telemetry."""
    if not telemetry:
        return []
    lines = ["## Operational Telemetry", ""]
    ordered_keys = (
        "elapsed_seconds",
        "mean_ms_per_item",
        "p50_ms",
        "p95_ms",
        "api_requests",
        "api_searches",
        "http_cache_hits",
        "coalesced_waits",
        "requests_per_item",
        "judge_calls",
        "total_input_tokens",
        "total_output_tokens",
    )
    seen: set[str] = set()
    rows: list[list[str]] = []
    for key in ordered_keys:
        if key in telemetry:
            rows.append([key, _fmt_metric(telemetry[key])])
            seen.add(key)
    for key, value in sorted(telemetry.items()):
        if key not in seen and not isinstance(value, (Mapping, list, tuple)):
            rows.append([str(key), _fmt_metric(value)])
    lines.extend(_md_table(["Telemetry Metric", "Value"], rows))
    return lines


def _render_reference_comparison_note(
    track: str,
    metrics: Mapping[str, Any],
) -> list[str]:
    """Renders the clearly labeled non-gating DeepMind reference comparison."""
    baseline = DEEPMIND_REFERENCE_BASELINES[track]
    lines = [
        "## Reference Comparison (Non-Gating)",
        "",
        (
            "> **Note (Non-Gating External Reference):** Published figures "
            f"for **{baseline['system']}** ({baseline['task']}) are shown "
            "for directional context only and are **never** used as CI gates. "
            "Datasets, splits, and scoring protocols differ unless both "
            "systems are evaluated on the exact same slice."
        ),
        "",
    ]
    if track == "A":
        conservative, strict = _resolve_operating_points(metrics)
        chosen = strict or conservative or metrics
        rows = [
            [
                baseline["system"],
                str(baseline["precision"]),
                str(baseline["recall"]),
                str(baseline["f1"]),
            ],
            [
                "cite-check (this run)",
                _fmt_metric(chosen.get("precision"), percent=True),
                _fmt_metric(chosen.get("recall"), percent=True),
                _fmt_metric(chosen.get("f1"), percent=True),
            ],
        ]
        lines.extend(_md_table(["System", "Precision", "Recall", "F1"], rows))
    else:
        _, entailment = _extract_track_b_sections(metrics)
        raw_err = entailment.get("error_detection")
        err_block: Mapping[str, Any] = (
            raw_err if isinstance(raw_err, Mapping) else entailment
        )
        rows = [
            [
                baseline["system"],
                str(baseline["precision"]),
                str(baseline["recall"]),
                str(baseline["f1"]),
                str(baseline["accuracy"]),
            ],
            [
                "cite-check (this run)",
                _fmt_metric(err_block.get("error_precision"), percent=True),
                _fmt_metric(err_block.get("error_recall"), percent=True),
                _fmt_metric(err_block.get("error_f1"), percent=True),
                _fmt_metric(
                    err_block.get("accuracy", err_block.get("accuracy_3way")),
                    percent=True,
                ),
            ],
        ]
        lines.extend(
            _md_table(["System", "Precision", "Recall", "F1", "Accuracy"], rows)
        )
    return lines


# %% Render full Markdown report
def render_run_markdown(report: Mapping[str, Any]) -> str:
    """Renders a schema-version-1 benchmark run report to Markdown.

    Args:
        report: Validated schema-version-1 report dictionary.

    Returns:
        Markdown document containing provenance metadata, headline metrics,
        per-category and per-tier breakdowns, operational telemetry, and a
        non-gating reference-comparison note.
    """
    _validate_report_schema(report)
    track = _normalize_track(str(report["track"]))
    provenance = report.get("provenance", {})
    git_sha = provenance.get("git_sha") or "unavailable"
    git_dirty = provenance.get("git_dirty")
    git_label = (
        f"{git_sha} (dirty)"
        if git_dirty is True
        else (f"{git_sha} (clean)" if git_dirty is False else str(git_sha))
    )

    lines: list[str] = [
        f"# cite-check Benchmark Report — `{report['run_id']}`",
        "",
        "## Run Metadata & Provenance",
        "",
    ]
    meta_rows = [
        ["Schema Version", str(report["schema_version"])],
        ["Timestamp (UTC)", str(report["timestamp_utc"])],
        ["Track", f"Track {track}"],
        ["Dataset", str(report["dataset"])],
        ["Split", str(report["split"])],
        ["Slice", str(report["slice"])],
        ["Slice SHA-256", f"`{report['slice_sha256']}`"],
        ["Dataset SHA-256", f"`{report.get('dataset_sha256') or 'n/a'}`"],
        ["Engine Version", str(provenance.get("engine_version", "unknown"))],
        ["Git Commit", git_label],
        ["Python Version", str(provenance.get("python_version", "unknown"))],
        ["Cache Mode", str(provenance.get("cache_mode", "unknown"))],
        ["Judge", _fmt_metric(provenance.get("judge"))],
        ["ADS Enabled", _fmt_metric(provenance.get("ads_enabled"))],
        [
            "OpenAlex Key Configured",
            _fmt_metric(provenance.get("openalex_key_configured")),
        ],
    ]
    if report.get("stage"):
        meta_rows.insert(3, ["Stage", str(report["stage"])])
    lines.extend(_md_table(["Field", "Value"], meta_rows))
    lines.append("")

    metrics = report["metrics"]
    if track == "A":
        lines.extend(
            _render_track_a_metrics(
                metrics,
                report.get("subtests")
                if isinstance(report.get("subtests"), Mapping)
                else None,
            )
        )
    else:
        lines.extend(_render_track_b_metrics(metrics))
    lines.append("")

    by_category = report.get("by_category")
    if isinstance(by_category, Mapping) and by_category:
        lines.extend(
            _render_breakdown_table(
                "Per-Category Breakdown", "Category", by_category
            )
        )
        lines.append("")

    by_tier = report.get("by_tier")
    if by_tier is None and isinstance(metrics.get("by_tier"), Mapping):
        by_tier = metrics["by_tier"]
    if isinstance(by_tier, Mapping) and by_tier:
        lines.extend(
            _render_breakdown_table("Per-Tier Breakdown", "Tier", by_tier)
        )
        lines.append("")

    telemetry = report.get("telemetry")
    if isinstance(telemetry, Mapping) and telemetry:
        lines.extend(_render_telemetry_section(telemetry))
        lines.append("")

    lines.extend(_render_reference_comparison_note(track, metrics))

    notes = report.get("notes")
    if isinstance(notes, Sequence) and not isinstance(notes, (str, bytes)):
        if notes:
            lines.extend(["", "## Notes", ""])
            for note in notes:
                lines.append(f"- {note}")

    return "\n".join(lines).rstrip() + "\n"


# %% Disk I/O: write and load reports
def write_run_report(
    report: Mapping[str, Any],
    output_dir: pathlib.Path | str,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Writes ``run.json`` and ``report.md`` under ``<output_dir>/<run_id>/``.

    Args:
        report: Validated schema-version-1 report dictionary.
        output_dir: Parent directory for benchmark runs (e.g.
            ``.benchmark-runs``).

    Returns:
        A tuple ``(json_path, md_path)`` pointing to the written files.
    """
    _validate_report_schema(report)
    run_id = str(report["run_id"])
    run_dir = pathlib.Path(output_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    json_path = run_dir / "run.json"
    md_path = run_dir / "report.md"

    serialized = json.dumps(dict(report), indent=2, ensure_ascii=False) + "\n"
    json_path.write_text(serialized, encoding="utf-8")
    md_path.write_text(render_run_markdown(report), encoding="utf-8")
    return json_path, md_path


def load_run_report(path: pathlib.Path | str) -> dict[str, Any]:
    """Loads and validates a schema-version-1 run report from disk.

    Args:
        path: Either a run directory containing ``run.json`` or a direct path
            to a ``run.json`` file.

    Returns:
        Parsed and schema-validated report dictionary.

    Raises:
        FileNotFoundError: If the target path or ``run.json`` does not exist.
        ValueError: If the file is not valid JSON or fails schema v1 validation.
    """
    target = pathlib.Path(path)
    json_path = target / "run.json" if target.is_dir() else target
    if not json_path.exists():
        raise FileNotFoundError(f"Run report not found: {json_path}")
    try:
        raw_text = json_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            f"Failed to parse run report JSON at {json_path}: {error}"
        ) from error
    if not isinstance(data, dict):
        raise ValueError(
            f"Run report root must be a JSON object at {json_path}"
        )
    _validate_report_schema(data)
    return data
