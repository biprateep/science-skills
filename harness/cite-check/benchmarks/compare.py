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
# # Benchmark Regression Comparison Layer
#
# Compares a baseline and candidate schema-version-1 benchmark run report,
# enforces slice/dataset/track compatibility, computes signed metric and
# telemetry deltas, builds item-level PASS/FAIL flip tables, evaluates
# regression gates, and renders Markdown diff reports.

# %% Imports
from collections.abc import Mapping, Sequence
import json
import pathlib
from typing import Any

# %% [markdown]
# ## Constants and Default Regression Gates
#
# Standard exit codes (`0` pass, `1` regression, `2` incompatible) and default
# specification regression thresholds.

# %% Constants
SCHEMA_VERSION: int = 1
EXIT_PASS: int = 0
EXIT_REGRESSION: int = 1
EXIT_INCOMPATIBLE: int = 2
_FLOAT_TOL: float = 1e-12

DEFAULT_THRESHOLDS: dict[str, float] = {
    "max_f1_drop": 0.01,
    "max_fpr_increase": 0.01,
    "max_unresolved_increase": 0.02,
    "max_grounding_drop": 0.01,
    "max_recall_at_3_drop": 0.02,
}

_REQUIRED_REPORT_FIELDS: tuple[str, ...] = (
    "schema_version",
    "run_id",
    "track",
    "dataset",
    "slice_sha256",
    "metrics",
)

# %% [markdown]
# ## Report Coercion and Compatibility Guards
#
# Accepts loaded report mappings or filesystem paths and checks whether two
# benchmark runs can be compared apples-to-apples.


# %% Coercion and normalization helpers
def _is_number(value: Any) -> bool:
    """Returns True for int/float scalars excluding booleans."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_track(track: str) -> str:
    """Normalizes track strings to canonical ``'A'`` or ``'B'``."""
    cleaned = track.strip().upper()
    if cleaned in ("A", "TRACK_A", "TRACK-A"):
        return "A"
    if cleaned in ("B", "TRACK_B", "TRACK-B"):
        return "B"
    return cleaned


def _coerce_report(
    source: Mapping[str, Any] | pathlib.Path | str,
    label: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Coerces a mapping or report path into a validated schema-v1 dict.

    Args:
        source: Report mapping, run directory path, or ``run.json`` path.
        label: Role label (``"baseline"`` or ``"candidate"``) for errors.

    Returns:
        Tuple ``(report_dict, error_message)``. When invalid, ``report_dict``
        is ``None`` and ``error_message`` describes the failure.
    """
    if isinstance(source, Mapping):
        data = dict(source)
    else:
        target = pathlib.Path(source)
        json_path = target / "run.json" if target.is_dir() else target
        if not json_path.exists():
            return None, f"{label} report not found: {json_path}"
        try:
            parsed = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return None, f"Failed to load {label} report {json_path}: {error}"
        if not isinstance(parsed, dict):
            return None, f"{label} report root must be a JSON object"
        data = parsed

    if data.get("schema_version") != SCHEMA_VERSION:
        return (
            None,
            f"{label} report has unsupported schema_version="
            f"{data.get('schema_version')!r} (expected {SCHEMA_VERSION})",
        )
    missing = [field for field in _REQUIRED_REPORT_FIELDS if field not in data]
    if missing:
        return (
            None,
            f"{label} report missing required fields: {', '.join(missing)}",
        )
    if not isinstance(data.get("metrics"), Mapping):
        return None, f"{label} report 'metrics' field must be a mapping"
    return data, None


def _check_compatibility(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    allow_slice_mismatch: bool,
) -> tuple[list[str], list[str]]:
    """Checks track, dataset, split, and slice_sha256 compatibility.

    Args:
        baseline: Baseline report mapping.
        candidate: Candidate report mapping.
        allow_slice_mismatch: Whether to downgrade dataset/split/slice_sha256
            mismatches from fatal incompatibility errors to warnings. Track
            mismatches (A vs. B) are always incompatible.

    Returns:
        Tuple ``(incompatibility_reasons, warnings)``.
    """
    errors: list[str] = []
    warnings: list[str] = []

    base_track = _normalize_track(str(baseline.get("track", "")))
    cand_track = _normalize_track(str(candidate.get("track", "")))
    if base_track != cand_track:
        errors.append(
            f"Track mismatch: baseline={base_track!r} vs "
            f"candidate={cand_track!r}"
        )

    checks = (
        ("dataset", baseline.get("dataset"), candidate.get("dataset")),
        ("split", baseline.get("split"), candidate.get("split")),
        (
            "slice_sha256",
            baseline.get("slice_sha256"),
            candidate.get("slice_sha256"),
        ),
    )
    for field_name, base_val, cand_val in checks:
        if base_val != cand_val:
            msg = (
                f"{field_name} mismatch: baseline={base_val!r} vs "
                f"candidate={cand_val!r}"
            )
            if allow_slice_mismatch:
                warnings.append(msg)
            else:
                errors.append(msg)
    return errors, warnings


# %% [markdown]
# ## Metric Extraction and Delta Calculation
#
# Flattens Track A dual operating points, Track B retrieval/SciFact/grounding
# structures, operational telemetry, and per-category breakdowns into signed
# ``candidate - baseline`` deltas.


# %% Metric extraction helpers
def _flatten_numeric(
    mapping: Mapping[str, Any],
    *,
    prefix: str = "",
    skip_keys: frozenset[str] = frozenset(),
) -> dict[str, float]:
    """Recursively extracts scalar numeric metrics into dotted float keys."""
    flat: dict[str, float] = {}
    for key, value in mapping.items():
        key_str = str(key)
        if not prefix and key_str in skip_keys:
            continue
        full_key = f"{prefix}.{key_str}" if prefix else key_str
        if _is_number(value):
            flat[full_key] = float(value)
        elif isinstance(value, Mapping):
            nested = _flatten_numeric(value, prefix=full_key)
            flat.update(nested)
    return flat


def _extract_canonical_metrics(report: Mapping[str, Any]) -> dict[str, float]:
    """Extracts canonical flat numeric metrics for Track A or Track B."""
    track = _normalize_track(str(report.get("track", "")))
    raw_metrics = report.get("metrics", {})
    if not isinstance(raw_metrics, Mapping):
        return {}
    flat = _flatten_numeric(
        raw_metrics,
        skip_keys=frozenset({"by_tier", "subtests", "confusion_matrix"}),
    )

    if track == "A":
        _promote_track_a_aliases(raw_metrics, flat)
    else:
        _promote_track_b_aliases(raw_metrics, flat)
    return flat


def _promote_track_a_aliases(
    raw_metrics: Mapping[str, Any],
    flat: dict[str, float],
) -> None:
    """Normalizes Track A dual operating-point metrics into canonical keys."""
    op_root = raw_metrics.get("operating_points")
    container: Mapping[str, Any] = (
        op_root if isinstance(op_root, Mapping) else raw_metrics
    )
    for op_name in ("conservative", "strict"):
        op_block = container.get(op_name)
        if isinstance(op_block, Mapping):
            for key, val in op_block.items():
                if _is_number(val):
                    flat.setdefault(f"{op_name}.{key}", float(val))
            if "all_items_recall" in op_block and _is_number(
                op_block["all_items_recall"]
            ):
                flat.setdefault(
                    f"{op_name}.recall_all_items",
                    float(op_block["all_items_recall"]),
                )

    primary = (
        container.get("strict")
        if isinstance(container.get("strict"), Mapping)
        else container.get("conservative")
    )
    if isinstance(primary, Mapping):
        for key in (
            "precision",
            "recall",
            "recall_all_items",
            "f1",
            "fpr",
            "mcc",
            "tier_weighted_f1",
            "unresolved_rate",
        ):
            if key not in flat and _is_number(primary.get(key)):
                flat[key] = float(primary[key])
        if "recall_all_items" not in flat and _is_number(
            primary.get("all_items_recall")
        ):
            flat["recall_all_items"] = float(primary["all_items_recall"])


def _promote_track_b_aliases(
    raw_metrics: Mapping[str, Any],
    flat: dict[str, float],
) -> None:
    """Promotes nested Track B retrieval, SciFact, and grounding aliases."""
    nested_sections = (
        "retrieval",
        "stage_b1",
        "entailment",
        "stage_b2",
        "error_detection",
        "grounding",
        "classification",
    )
    for section in nested_sections:
        block = raw_metrics.get(section)
        if not isinstance(block, Mapping):
            continue
        for key, val in block.items():
            if _is_number(val):
                flat.setdefault(str(key), float(val))
        for sub_name in ("error_detection", "grounding", "classification"):
            sub_block = block.get(sub_name)
            if isinstance(sub_block, Mapping):
                for key, val in sub_block.items():
                    if _is_number(val):
                        flat.setdefault(str(key), float(val))

    scifact = raw_metrics.get("scifact")
    if scifact is None and isinstance(raw_metrics.get("entailment"), Mapping):
        scifact = raw_metrics["entailment"].get("scifact")
    if scifact is None and isinstance(raw_metrics.get("stage_b2"), Mapping):
        scifact = raw_metrics["stage_b2"].get("scifact")
    if isinstance(scifact, Mapping):
        for sf_name, sf_val in scifact.items():
            if isinstance(sf_val, Mapping):
                for stat in ("precision", "recall", "f1"):
                    if _is_number(sf_val.get(stat)):
                        flat.setdefault(
                            f"{sf_name}_{stat}", float(sf_val[stat])
                        )


def _extract_telemetry(report: Mapping[str, Any]) -> dict[str, float]:
    """Extracts operational telemetry and derives per-item averages."""
    raw = report.get("telemetry", {})
    telemetry: dict[str, float] = {}
    if isinstance(raw, Mapping):
        for key, value in raw.items():
            if _is_number(value):
                telemetry[str(key)] = float(value)

    items = report.get("items")
    n_items = len(items) if isinstance(items, Sequence) else 0
    if n_items == 0 and isinstance(report.get("metrics"), Mapping):
        raw_n = report["metrics"].get("n_total")
        if _is_number(raw_n):
            n_items = int(raw_n)

    if n_items > 0:
        if (
            "mean_ms_per_item" not in telemetry
            and "elapsed_seconds" in telemetry
        ):
            telemetry["mean_ms_per_item"] = (
                telemetry["elapsed_seconds"] * 1000.0 / n_items
            )
        if "requests_per_item" not in telemetry and "api_requests" in telemetry:
            telemetry["requests_per_item"] = telemetry["api_requests"] / n_items
    return telemetry


def _compute_delta_map(
    baseline_map: Mapping[str, float],
    candidate_map: Mapping[str, float],
) -> dict[str, dict[str, float]]:
    """Computes signed ``candidate - baseline`` deltas for shared keys."""
    deltas: dict[str, dict[str, float]] = {}
    for key in sorted(set(baseline_map) & set(candidate_map)):
        base_val = float(baseline_map[key])
        cand_val = float(candidate_map[key])
        deltas[key] = {
            "baseline": base_val,
            "candidate": cand_val,
            "delta": cand_val - base_val,
        }
    return deltas


def _compute_grouped_deltas(
    baseline_groups: Mapping[str, Any] | None,
    candidate_groups: Mapping[str, Any] | None,
) -> dict[str, dict[str, dict[str, float]]]:
    """Computes per-category or per-tier numeric metric deltas."""
    if not isinstance(baseline_groups, Mapping) or not isinstance(
        candidate_groups, Mapping
    ):
        return {}
    grouped: dict[str, dict[str, dict[str, float]]] = {}
    all_groups = sorted(
        set(str(k) for k in baseline_groups)
        | set(str(k) for k in candidate_groups)
    )
    for group in all_groups:
        base_entry = baseline_groups.get(group)
        cand_entry = candidate_groups.get(group)
        if not isinstance(base_entry, Mapping) or not isinstance(
            cand_entry, Mapping
        ):
            continue
        base_flat = _flatten_numeric(base_entry)
        cand_flat = _flatten_numeric(cand_entry)
        delta_map = _compute_delta_map(base_flat, cand_flat)
        if delta_map:
            grouped[group] = delta_map
    return grouped


# %% [markdown]
# ## Item-Level Flip Audit
#
# Classifies each evaluated item as PASS or FAIL (with detailed confusion
# outcome) and lists exact `PASS -> FAIL` regressions and `FAIL -> PASS`
# improvements keyed by `item_id` / `pair_id`.


# %% Item outcome classification
def _item_key(item: Mapping[str, Any]) -> str | None:
    """Returns canonical identifier (item_id or pair_id) for an item record."""
    for field in ("item_id", "pair_id", "id"):
        val = item.get(field)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


def _normalize_track_a_label(value: Any) -> str | None:
    """Normalizes a Track A binary label to HALLUCINATED, VALID, or None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "HALLUCINATED" if value else "VALID"
    upper = str(value).strip().upper()
    if upper in ("HALLUCINATED", "FAKE", "PHANTOM", "FLAGGED", "TRUE"):
        return "HALLUCINATED"
    if upper in ("VALID", "REAL", "CLEAN", "FALSE"):
        return "VALID"
    if upper in ("UNRESOLVED", "ABSTAINED", "UNCERTAIN", ""):
        return "UNRESOLVED"
    return upper


def _evaluate_track_a_item(
    item: Mapping[str, Any],
    *,
    operating_point: str = "strict",
) -> tuple[bool, str, str]:
    """Evaluates a Track A item into ``(passed, outcome_code, verdict_str)``."""
    gold = _normalize_track_a_label(
        item.get("gold_label", item.get("is_hallucinated"))
    )
    pred_field = (
        "pred_strict" if operating_point == "strict" else "pred_conservative"
    )
    raw_pred = item.get(pred_field)
    if raw_pred is None:
        raw_pred = item.get(
            "pred_conservative"
            if operating_point == "strict"
            else "pred_strict",
            item.get("pred_label"),
        )
    pred = _normalize_track_a_label(raw_pred)
    status = str(item.get("engine_status") or pred or "UNKNOWN")

    if isinstance(item.get("passed"), bool):
        passed = bool(item["passed"])
        return passed, ("PASS" if passed else "FAIL"), status

    if pred is None or pred == "UNRESOLVED" or status.upper() == "UNRESOLVED":
        return False, "UNRESOLVED", status
    if gold == "HALLUCINATED" and pred == "HALLUCINATED":
        return True, "TP", pred
    if gold == "VALID" and pred == "VALID":
        return True, "TN", pred
    if gold == "VALID" and pred == "HALLUCINATED":
        return False, "FP", pred
    if gold == "HALLUCINATED" and pred == "VALID":
        return False, "FN", pred
    passed = gold is not None and gold == pred
    return passed, ("PASS" if passed else "FAIL"), str(pred)


def _normalize_track_b_label(value: Any) -> str | None:
    """Normalizes a Track B verdict to SUPPORTS, CONTRADICTS, or UNSUPPORTED."""
    if value is None:
        return None
    upper = str(value).strip().upper()
    if upper in ("SUPPORT", "SUPPORTS"):
        return "SUPPORTS"
    if upper in ("CONTRADICT", "CONTRADICTS", "REFUTE", "REFUTES"):
        return "CONTRADICTS"
    if upper in (
        "UNSUPPORTED",
        "NEI",
        "NOT_ENOUGH_INFO",
        "NEUTRAL",
        "PARTIAL",
    ):
        return "UNSUPPORTED"
    if upper in ("UNVERIFIABLE", "ABSTAINED", ""):
        return "UNVERIFIABLE"
    return upper


def _evaluate_track_b_item(item: Mapping[str, Any]) -> tuple[bool, str, str]:
    """Evaluates a Track B item into ``(passed, outcome_code, verdict_str)``."""
    raw_verdict = (
        item.get("mapped_verdict")
        or item.get("pred_label")
        or item.get("verdict")
    )
    if isinstance(item.get("passed"), bool):
        passed = bool(item["passed"])
        verdict_text = str(raw_verdict or ("PASS" if passed else "FAIL"))
        return passed, ("PASS" if passed else "FAIL"), verdict_text

    gold = _normalize_track_b_label(item.get("gold_label"))
    if raw_verdict is not None:
        pred = _normalize_track_b_label(raw_verdict)
        grounded = item.get("grounded", item.get("recorded"))
        verdict_text = str(item.get("verdict") or raw_verdict)
        if pred == "UNVERIFIABLE":
            return False, "ABSTAINED", verdict_text
        if grounded is False:
            return False, "UNGROUNDED", verdict_text
        if gold is not None and pred == gold:
            return True, "CORRECT", verdict_text
        return False, "WRONG_LABEL", verdict_text

    # Stage B1 retrieval-only item fallback.
    contained = item.get(
        "rationale_contained_at_3",
        item.get("rationale_hit_at_3", item.get("retrieval_hit")),
    )
    if isinstance(contained, bool):
        return (
            contained,
            ("RETRIEVAL_HIT" if contained else "RETRIEVAL_MISS"),
            ("HIT@3" if contained else "MISS@3"),
        )
    recall_3 = item.get("rationale_sentence_recall@3", item.get("recall_at_3"))
    if _is_number(recall_3):
        hit = float(recall_3) >= 1.0 - _FLOAT_TOL
        return (
            hit,
            ("RETRIEVAL_HIT" if hit else "RETRIEVAL_MISS"),
            f"R@3={float(recall_3):.2f}",
        )
    return True, "UNSCORED", "UNSCORED"


def _compute_item_flips(
    track: str,
    baseline_items: Sequence[Mapping[str, Any]],
    candidate_items: Sequence[Mapping[str, Any]],
    *,
    operating_point: str = "strict",
) -> dict[str, Any]:
    """Builds PASS->FAIL regression and FAIL->PASS improvement flip tables."""
    base_by_id: dict[str, Mapping[str, Any]] = {}
    for item in baseline_items:
        key = _item_key(item)
        if key is not None:
            base_by_id[key] = item

    cand_by_id: dict[str, Mapping[str, Any]] = {}
    for item in candidate_items:
        key = _item_key(item)
        if key is not None:
            cand_by_id[key] = item

    shared_ids = sorted(set(base_by_id) & set(cand_by_id))
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    unchanged_pass = 0
    unchanged_fail = 0

    for item_id in shared_ids:
        base_item = base_by_id[item_id]
        cand_item = cand_by_id[item_id]
        if track == "A":
            base_ok, base_code, base_verdict = _evaluate_track_a_item(
                base_item, operating_point=operating_point
            )
            cand_ok, cand_code, cand_verdict = _evaluate_track_a_item(
                cand_item, operating_point=operating_point
            )
        else:
            base_ok, base_code, base_verdict = _evaluate_track_b_item(base_item)
            cand_ok, cand_code, cand_verdict = _evaluate_track_b_item(cand_item)

        if base_ok and cand_ok:
            unchanged_pass += 1
            continue
        if not base_ok and not cand_ok:
            unchanged_fail += 1
            continue

        record: dict[str, Any] = {
            "item_id": item_id,
            "category": str(
                cand_item.get("category")
                or base_item.get("category")
                or cand_item.get("gold_label")
                or base_item.get("gold_label")
                or "unknown"
            ),
            "gold_label": str(
                cand_item.get("gold_label", base_item.get("gold_label", ""))
            ),
            "baseline_verdict": base_verdict,
            "candidate_verdict": cand_verdict,
            "baseline_status": str(
                base_item.get("engine_status", base_verdict)
            ),
            "candidate_status": str(
                cand_item.get("engine_status", cand_verdict)
            ),
            "baseline_outcome": base_code,
            "candidate_outcome": cand_code,
            "transition": f"{base_code} -> {cand_code}",
            "baseline_notes": base_item.get("notes", []),
            "candidate_notes": cand_item.get("notes", []),
        }
        if base_ok and not cand_ok:
            regressions.append(record)
        else:
            improvements.append(record)

    return {
        "operating_point": operating_point if track == "A" else None,
        "n_compared_items": len(shared_ids),
        "n_regressions": len(regressions),
        "n_improvements": len(improvements),
        "n_unchanged_pass": unchanged_pass,
        "n_unchanged_fail": unchanged_fail,
        "regressions": regressions,
        "improvements": improvements,
    }


# %% [markdown]
# ## Regression Gate Evaluation
#
# Evaluates configurable regression thresholds against computed metric and
# telemetry deltas, returning structured pass/fail check records.


# %% Threshold gate evaluation
def _append_drop_gate(
    checks: list[dict[str, Any]],
    deltas: Mapping[str, Mapping[str, float]],
    *,
    gate_name: str,
    metric_keys: Sequence[str],
    max_drop: float,
) -> None:
    """Checks higher-is-better metrics against a maximum allowed drop."""
    for metric_key in metric_keys:
        if metric_key not in deltas:
            continue
        entry = deltas[metric_key]
        drop = -entry["delta"]
        passed = drop <= max_drop + _FLOAT_TOL
        message = (
            f"{metric_key} within limit (delta={entry['delta']:+.4f}, "
            f"max_drop={max_drop:.4f})"
            if passed
            else f"{metric_key} dropped by {drop:.4f} (limit {max_drop:.4f})"
        )
        checks.append(
            {
                "gate": gate_name,
                "metric": metric_key,
                "direction": "higher_is_better",
                "baseline": entry["baseline"],
                "candidate": entry["candidate"],
                "delta": entry["delta"],
                "threshold": max_drop,
                "passed": passed,
                "message": message,
            }
        )


def _append_increase_gate(
    checks: list[dict[str, Any]],
    deltas: Mapping[str, Mapping[str, float]],
    *,
    gate_name: str,
    metric_keys: Sequence[str],
    max_increase: float,
) -> None:
    """Checks lower-is-better metrics against a maximum allowed increase."""
    for metric_key in metric_keys:
        if metric_key not in deltas:
            continue
        entry = deltas[metric_key]
        increase = entry["delta"]
        passed = increase <= max_increase + _FLOAT_TOL
        message = (
            f"{metric_key} within limit (delta={entry['delta']:+.4f}, "
            f"max_increase={max_increase:.4f})"
            if passed
            else f"{metric_key} increased by {increase:.4f} "
            f"(limit {max_increase:.4f})"
        )
        checks.append(
            {
                "gate": gate_name,
                "metric": metric_key,
                "direction": "lower_is_better",
                "baseline": entry["baseline"],
                "candidate": entry["candidate"],
                "delta": entry["delta"],
                "threshold": max_increase,
                "passed": passed,
                "message": message,
            }
        )


def _evaluate_gates(
    track: str,
    metric_deltas: Mapping[str, Mapping[str, float]],
    telemetry_deltas: Mapping[str, Mapping[str, float]],
    thresholds: Mapping[str, float],
) -> list[dict[str, Any]]:
    """Evaluates all configured regression gates for the given track."""
    checks: list[dict[str, Any]] = []

    if track == "A":
        f1_keys = (
            ("strict.f1", "conservative.f1")
            if (
                "strict.f1" in metric_deltas
                or "conservative.f1" in metric_deltas
            )
            else ("f1",)
        )
        fpr_keys = (
            ("strict.fpr", "conservative.fpr")
            if (
                "strict.fpr" in metric_deltas
                or "conservative.fpr" in metric_deltas
            )
            else ("fpr",)
        )
        if "max_f1_drop" in thresholds:
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_f1_drop",
                metric_keys=f1_keys,
                max_drop=thresholds["max_f1_drop"],
            )
        if "max_fpr_increase" in thresholds:
            _append_increase_gate(
                checks,
                metric_deltas,
                gate_name="max_fpr_increase",
                metric_keys=fpr_keys,
                max_increase=thresholds["max_fpr_increase"],
            )
        if "max_unresolved_increase" in thresholds:
            _append_increase_gate(
                checks,
                metric_deltas,
                gate_name="max_unresolved_increase",
                metric_keys=("unresolved_rate",),
                max_increase=thresholds["max_unresolved_increase"],
            )
        if "max_tier_weighted_f1_drop" in thresholds:
            tw_keys = (
                ("strict.tier_weighted_f1", "conservative.tier_weighted_f1")
                if "strict.tier_weighted_f1" in metric_deltas
                else ("tier_weighted_f1",)
            )
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_tier_weighted_f1_drop",
                metric_keys=tw_keys,
                max_drop=thresholds["max_tier_weighted_f1_drop"],
            )
    else:
        if "max_f1_drop" in thresholds:
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_f1_drop",
                metric_keys=(
                    "error_f1",
                    "macro_f1_3way",
                    "abstract_rationalized_f1",
                ),
                max_drop=thresholds["max_f1_drop"],
            )
        if "max_fpr_increase" in thresholds:
            _append_increase_gate(
                checks,
                metric_deltas,
                gate_name="max_fpr_increase",
                metric_keys=("false_accusation_rate_on_supports",),
                max_increase=thresholds["max_fpr_increase"],
            )
        if "max_unresolved_increase" in thresholds:
            _append_increase_gate(
                checks,
                metric_deltas,
                gate_name="max_unresolved_increase",
                metric_keys=("abstention_rate", "unverifiable_refusal_rate"),
                max_increase=thresholds["max_unresolved_increase"],
            )
        if "max_grounding_drop" in thresholds:
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_grounding_drop",
                metric_keys=("grounding_final_rate",),
                max_drop=thresholds["max_grounding_drop"],
            )
        if "max_recall_at_3_drop" in thresholds:
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_recall_at_3_drop",
                metric_keys=("rationale_sentence_recall@3", "recall@3"),
                max_drop=thresholds["max_recall_at_3_drop"],
            )
        if "max_containment_at_3_drop" in thresholds:
            _append_drop_gate(
                checks,
                metric_deltas,
                gate_name="max_containment_at_3_drop",
                metric_keys=("rationale_set_containment@3",),
                max_drop=thresholds["max_containment_at_3_drop"],
            )

    if "max_precision_drop" in thresholds:
        prec_keys = ("strict.precision", "precision", "error_precision")
        for key in prec_keys:
            if key in metric_deltas:
                _append_drop_gate(
                    checks,
                    metric_deltas,
                    gate_name="max_precision_drop",
                    metric_keys=(key,),
                    max_drop=thresholds["max_precision_drop"],
                )
                break
    if "max_recall_drop" in thresholds:
        rec_keys = ("strict.recall", "recall", "error_recall")
        for key in rec_keys:
            if key in metric_deltas:
                _append_drop_gate(
                    checks,
                    metric_deltas,
                    gate_name="max_recall_drop",
                    metric_keys=(key,),
                    max_drop=thresholds["max_recall_drop"],
                )
                break
    if "max_latency_p50_increase_ms" in thresholds:
        _append_increase_gate(
            checks,
            telemetry_deltas,
            gate_name="max_latency_p50_increase_ms",
            metric_keys=("p50_ms",),
            max_increase=thresholds["max_latency_p50_increase_ms"],
        )
    return checks


# %% [markdown]
# ## Public Comparison Entry Point
#
# Combines compatibility validation, signed metric/category/telemetry deltas,
# item-level flip tables, and regression gate verdicts into one diff payload.


# %% compare_runs
def compare_runs(
    baseline: Mapping[str, Any] | pathlib.Path | str,
    candidate: Mapping[str, Any] | pathlib.Path | str,
    *,
    allow_slice_mismatch: bool = False,
    thresholds: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Compares a baseline run report against a candidate run report.

    Args:
        baseline: Baseline report mapping, run directory, or ``run.json`` path.
        candidate: Candidate report mapping, run directory, or ``run.json``
            path.
        allow_slice_mismatch: When ``False`` (default), refuses runs whose
            ``slice_sha256``, ``dataset``, or ``split`` differ by returning
            ``exit_code == 2``. Track mismatches (A vs. B) are always refused.
        thresholds: Optional threshold overrides merged on top of
            ``DEFAULT_THRESHOLDS``.

    Returns:
        Structured comparison dictionary containing ``exit_code`` (``0`` pass,
        ``1`` regression detected, ``2`` incompatible/invalid), ``compatible``,
        ``status``, ``metric_deltas``, ``telemetry_deltas``,
        ``category_deltas``, ``tier_deltas``, ``flips``, ``gate_checks``,
        ``regressions_detected``, ``incompatibility_reasons``, and
        ``warnings``.
    """
    base_report, base_err = _coerce_report(baseline, "baseline")
    cand_report, cand_err = _coerce_report(candidate, "candidate")
    load_errors = [err for err in (base_err, cand_err) if err is not None]
    if load_errors or base_report is None or cand_report is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "compatible": False,
            "status": "incompatible",
            "exit_code": EXIT_INCOMPATIBLE,
            "incompatibility_reasons": load_errors,
            "warnings": [],
            "baseline": None,
            "candidate": None,
            "metric_deltas": {},
            "telemetry_deltas": {},
            "category_deltas": {},
            "tier_deltas": {},
            "flips": {},
            "thresholds": dict(DEFAULT_THRESHOLDS),
            "gate_checks": [],
            "regressions_detected": [],
        }

    incompat_reasons, warnings = _check_compatibility(
        base_report, cand_report, allow_slice_mismatch=allow_slice_mismatch
    )
    resolved_thresholds = dict(DEFAULT_THRESHOLDS)
    if thresholds is not None:
        for key, value in thresholds.items():
            resolved_thresholds[str(key)] = float(value)

    base_summary = _summarize_run(base_report)
    cand_summary = _summarize_run(cand_report)

    if incompat_reasons:
        return {
            "schema_version": SCHEMA_VERSION,
            "compatible": False,
            "status": "incompatible",
            "exit_code": EXIT_INCOMPATIBLE,
            "incompatibility_reasons": incompat_reasons,
            "warnings": warnings,
            "baseline": base_summary,
            "candidate": cand_summary,
            "metric_deltas": {},
            "telemetry_deltas": {},
            "category_deltas": {},
            "tier_deltas": {},
            "flips": {},
            "thresholds": resolved_thresholds,
            "gate_checks": [],
            "regressions_detected": [],
        }

    track = _normalize_track(str(base_report["track"]))
    metric_deltas = _compute_delta_map(
        _extract_canonical_metrics(base_report),
        _extract_canonical_metrics(cand_report),
    )
    telemetry_deltas = _compute_delta_map(
        _extract_telemetry(base_report),
        _extract_telemetry(cand_report),
    )
    category_deltas = _compute_grouped_deltas(
        base_report.get("by_category"), cand_report.get("by_category")
    )
    tier_deltas = _compute_grouped_deltas(
        base_report.get("by_tier") or base_report["metrics"].get("by_tier"),
        cand_report.get("by_tier") or cand_report["metrics"].get("by_tier"),
    )

    base_items = base_report.get("items", [])
    cand_items = cand_report.get("items", [])
    flips = _compute_item_flips(
        track,
        base_items if isinstance(base_items, Sequence) else [],
        cand_items if isinstance(cand_items, Sequence) else [],
        operating_point="strict",
    )
    if track == "A" and _has_both_operating_points(base_items, cand_items):
        flips["conservative"] = _compute_item_flips(
            track,
            base_items if isinstance(base_items, Sequence) else [],
            cand_items if isinstance(cand_items, Sequence) else [],
            operating_point="conservative",
        )

    gate_checks = _evaluate_gates(
        track, metric_deltas, telemetry_deltas, resolved_thresholds
    )
    regressions_detected = [
        check for check in gate_checks if not check["passed"]
    ]
    exit_code = EXIT_REGRESSION if regressions_detected else EXIT_PASS
    status = "regression" if regressions_detected else "pass"

    return {
        "schema_version": SCHEMA_VERSION,
        "compatible": True,
        "status": status,
        "exit_code": exit_code,
        "track": track,
        "incompatibility_reasons": [],
        "warnings": warnings,
        "baseline": base_summary,
        "candidate": cand_summary,
        "metric_deltas": metric_deltas,
        "telemetry_deltas": telemetry_deltas,
        "category_deltas": category_deltas,
        "tier_deltas": tier_deltas,
        "flips": flips,
        "thresholds": resolved_thresholds,
        "gate_checks": gate_checks,
        "regressions_detected": regressions_detected,
    }


def _summarize_run(report: Mapping[str, Any]) -> dict[str, Any]:
    """Extracts concise identifying metadata for comparison headers."""
    prov = report.get("provenance", {})
    prov_map = prov if isinstance(prov, Mapping) else {}
    return {
        "run_id": report.get("run_id"),
        "timestamp_utc": report.get("timestamp_utc"),
        "track": _normalize_track(str(report.get("track", ""))),
        "stage": report.get("stage"),
        "dataset": report.get("dataset"),
        "split": report.get("split"),
        "slice": report.get("slice"),
        "slice_sha256": report.get("slice_sha256"),
        "engine_version": prov_map.get("engine_version"),
        "git_sha": prov_map.get("git_sha"),
        "cache_mode": prov_map.get("cache_mode"),
        "judge": prov_map.get("judge"),
    }


def _has_both_operating_points(
    base_items: Any,
    cand_items: Any,
) -> bool:
    """Checks whether items carry both conservative and strict predictions."""
    for collection in (base_items, cand_items):
        if not isinstance(collection, Sequence):
            continue
        for item in collection:
            if (
                isinstance(item, Mapping)
                and "pred_conservative" in item
                and "pred_strict" in item
            ):
                return True
    return False


# %% [markdown]
# ## Markdown Comparison Renderer
#
# Formats compatibility errors, gate verdicts, signed metric/telemetry/category
# delta tables, and item-level flip tables for terminal or PR review output.


# %% Markdown formatting helpers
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


def _fmt_float(value: float) -> str:
    """Formats a scalar metric float with 4 decimal places."""
    return f"{value:.4f}"


def _fmt_signed(value: float) -> str:
    """Formats a signed delta with explicit ``+``/``-`` sign."""
    return f"{value:+.4f}"


def _render_flip_table(
    title: str,
    records: Sequence[Mapping[str, Any]],
    *,
    max_rows: int,
) -> list[str]:
    """Renders an item-level flip table (regressions or improvements)."""
    lines = [f"### {title} ({len(records)})", ""]
    if not records:
        lines.append("_None._")
        return lines
    rows: list[list[str]] = []
    for entry in records[:max_rows]:
        rows.append(
            [
                f"`{entry['item_id']}`",
                str(entry.get("category", "")),
                str(entry.get("gold_label", "")),
                str(
                    entry.get("baseline_status", entry.get("baseline_verdict"))
                ),
                str(
                    entry.get(
                        "candidate_status", entry.get("candidate_verdict")
                    )
                ),
                str(entry.get("transition", "")),
            ]
        )
    lines.extend(
        _md_table(
            [
                "Item ID",
                "Category",
                "Gold",
                "Baseline",
                "Candidate",
                "Transition",
            ],
            rows,
        )
    )
    if len(records) > max_rows:
        omitted = len(records) - max_rows
        lines.append("")
        lines.append(f"_... and {omitted} additional items omitted._")
    return lines


# %% render_comparison_markdown
def render_comparison_markdown(
    diff: Mapping[str, Any],
    *,
    max_flip_rows: int = 50,
) -> str:
    """Renders a ``compare_runs`` diff payload to GitHub-flavored Markdown.

    Args:
        diff: Comparison dictionary returned by ``compare_runs``.
        max_flip_rows: Maximum number of rows shown per flip table before
            summarizing remaining items.

    Returns:
        Human-readable Markdown comparison report.
    """
    exit_code = int(diff.get("exit_code", EXIT_INCOMPATIBLE))
    if not diff.get("compatible", False) or exit_code == EXIT_INCOMPATIBLE:
        lines = [
            "# cite-check Benchmark Comparison — INCOMPATIBLE (exit 2)",
            "",
            "Runs cannot be compared due to the following incompatibility "
            "errors:",
            "",
        ]
        for reason in diff.get("incompatibility_reasons", []):
            lines.append(f"- {reason}")
        lines.extend(
            [
                "",
                "Pass `--allow-slice-mismatch` only when intentionally "
                "comparing runs from different splits or slices on the same "
                "track.",
            ]
        )
        return "\n".join(lines).rstrip() + "\n"

    status_banner = (
        "REGRESSION DETECTED (exit 1)"
        if exit_code == EXIT_REGRESSION
        else "PASS (exit 0)"
    )
    base = diff.get("baseline") or {}
    cand = diff.get("candidate") or {}
    lines = [
        f"# cite-check Benchmark Comparison — {status_banner}",
        "",
        "## Run Pair",
        "",
    ]
    pair_rows = [
        ["Run ID", f"`{base.get('run_id')}`", f"`{cand.get('run_id')}`"],
        ["Track", str(base.get("track")), str(cand.get("track"))],
        ["Dataset", str(base.get("dataset")), str(cand.get("dataset"))],
        ["Split", str(base.get("split")), str(cand.get("split"))],
        ["Slice", str(base.get("slice")), str(cand.get("slice"))],
        [
            "Slice SHA-256",
            f"`{base.get('slice_sha256')}`",
            f"`{cand.get('slice_sha256')}`",
        ],
        [
            "Engine Version",
            str(base.get("engine_version") or "unknown"),
            str(cand.get("engine_version") or "unknown"),
        ],
        [
            "Git SHA",
            str(base.get("git_sha") or "unavailable"),
            str(cand.get("git_sha") or "unavailable"),
        ],
    ]
    lines.extend(_md_table(["Field", "Baseline", "Candidate"], pair_rows))
    lines.append("")

    warnings = diff.get("warnings", [])
    if warnings:
        lines.append("> **Warnings (`--allow-slice-mismatch` enabled):**")
        for warning in warnings:
            lines.append(f"> - {warning}")
        lines.append("")

    gate_checks = diff.get("gate_checks", [])
    if gate_checks:
        lines.extend(["## Regression Gate Checks", ""])
        gate_rows = [
            [
                str(check["gate"]),
                str(check["metric"]),
                _fmt_float(check["baseline"]),
                _fmt_float(check["candidate"]),
                _fmt_signed(check["delta"]),
                _fmt_float(check["threshold"]),
                "PASS" if check["passed"] else "FAIL",
            ]
            for check in gate_checks
        ]
        lines.extend(
            _md_table(
                [
                    "Gate",
                    "Metric",
                    "Baseline",
                    "Candidate",
                    "Delta",
                    "Limit",
                    "Result",
                ],
                gate_rows,
            )
        )
        lines.append("")

    metric_deltas = diff.get("metric_deltas", {})
    if metric_deltas:
        lines.extend(["## Headline Metric Deltas", ""])
        m_rows = [
            [
                key,
                _fmt_float(entry["baseline"]),
                _fmt_float(entry["candidate"]),
                _fmt_signed(entry["delta"]),
            ]
            for key, entry in sorted(metric_deltas.items())
        ]
        lines.extend(
            _md_table(["Metric", "Baseline", "Candidate", "Delta"], m_rows)
        )
        lines.append("")

    telemetry_deltas = diff.get("telemetry_deltas", {})
    if telemetry_deltas:
        lines.extend(["## Operational Telemetry Deltas", ""])
        t_rows = [
            [
                key,
                _fmt_float(entry["baseline"]),
                _fmt_float(entry["candidate"]),
                _fmt_signed(entry["delta"]),
            ]
            for key, entry in sorted(telemetry_deltas.items())
        ]
        lines.extend(
            _md_table(["Telemetry", "Baseline", "Candidate", "Delta"], t_rows)
        )
        lines.append("")

    category_deltas = diff.get("category_deltas", {})
    if category_deltas:
        lines.extend(["## Per-Category Deltas", ""])
        cat_rows: list[list[str]] = []
        for category, cat_map in sorted(category_deltas.items()):
            for metric_name, entry in sorted(cat_map.items()):
                cat_rows.append(
                    [
                        category,
                        metric_name,
                        _fmt_float(entry["baseline"]),
                        _fmt_float(entry["candidate"]),
                        _fmt_signed(entry["delta"]),
                    ]
                )
        lines.extend(
            _md_table(
                ["Category", "Metric", "Baseline", "Candidate", "Delta"],
                cat_rows,
            )
        )
        lines.append("")

    flips = diff.get("flips", {})
    if flips:
        lines.extend(
            [
                "## Item-Level Flip Audit",
                "",
                (
                    f"Compared **{flips.get('n_compared_items', 0)}** items: "
                    f"**{flips.get('n_regressions', 0)}** regressions "
                    f"(PASS -> FAIL), "
                    f"**{flips.get('n_improvements', 0)}** improvements "
                    f"(FAIL -> PASS), "
                    f"{flips.get('n_unchanged_pass', 0)} unchanged PASS, "
                    f"{flips.get('n_unchanged_fail', 0)} unchanged FAIL."
                ),
                "",
            ]
        )
        lines.extend(
            _render_flip_table(
                "Regressions (PASS -> FAIL)",
                flips.get("regressions", []),
                max_rows=max_flip_rows,
            )
        )
        lines.append("")
        lines.extend(
            _render_flip_table(
                "Improvements (FAIL -> PASS)",
                flips.get("improvements", []),
                max_rows=max_flip_rows,
            )
        )

    return "\n".join(lines).rstrip() + "\n"
