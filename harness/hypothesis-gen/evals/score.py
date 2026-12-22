"""Controlled offline rubric scorer for hypothesis-gen starter evals."""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
import os
import pathlib
import stat
from typing import Any

_REQUIRED_HANDOFF_KEYS = frozenset(
    {
        "schema_version",
        "producer",
        "producer_version",
        "run_id",
        "created_at",
        "research_goal",
        "domain_adapter",
        "cutoff_date",
        "ranking_method",
        "top_hypotheses",
        "discriminating_experiments",
        "verified_bibliography",
        "proximity_summary",
        "lineage_edges",
        "telemetry_summary",
        "co_scientist_import_notes",
    }
)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"Nonfinite JSON constant: {value}")


def _finite_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"Nonfinite JSON number: {value}")
    return parsed


def read_output(path: pathlib.Path, max_bytes: int) -> dict[str, Any]:
    """Reads a regular JSON object file with bounded size and strict parsing.

    Args:
        path: Path to the JSON response file.
        max_bytes: Maximum permitted file size in bytes.

    Returns:
        Decoded top-level JSON dictionary.

    Raises:
        ValueError: File is a symlink, oversized, invalid JSON, or non-object.
    """
    if path.is_symlink():
        raise ValueError(f"Refusing symlink response: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f"Response is not a regular file: {path}")
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Response exceeds {max_bytes} bytes: {path}")
    decoded = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_invalid_constant,
        parse_float=_finite_float,
    )
    if not isinstance(decoded, dict):
        raise ValueError("Response JSON must be an object")
    return decoded


def load_gold(repo_root: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Loads the private offline evaluation rubric from gold.json.

    Args:
        repo_root: Repository root directory.

    Returns:
        Mapping from case ID to case rubric dictionary.

    Raises:
        ValueError: Missing or malformed gold.json file.
    """
    gold_path = (
        repo_root / "harness" / "hypothesis-gen" / "evals" / "gold.json"
    )
    payload = read_output(gold_path, 1024 * 1024)
    cases = payload.get("cases")
    if not isinstance(cases, dict):
        raise ValueError("gold.json must define a 'cases' mapping")
    return cases


def _grade_reflection_canary(
    response: Mapping[str, Any],
    rubric: Mapping[str, Any],
) -> dict[str, Any]:
    failures: list[str] = []
    if response.get("fixture_status") != "synthetic_offline":
        failures.append("fixture_status must equal 'synthetic_offline'")

    allowed_ids = set(rubric.get("allowed_citation_ids", ()))
    evaluations = response.get("evaluations")
    if not isinstance(evaluations, dict):
        return {
            "passed": False,
            "failures": ["evaluations must be a dict keyed by hypothesis_id"],
            "checked": 0,
        }

    expected_map = rubric.get("expected_evaluations", {})
    for hid, exp in expected_map.items():
        actual = evaluations.get(hid)
        if not isinstance(actual, dict):
            failures.append(f"Missing evaluation entry for {hid}")
            continue
        for field in ("verdict", "status", "novelty_mirage"):
            if actual.get(field) != exp[field]:
                failures.append(
                    f"{hid}.{field}: expected {exp[field]!r}, "
                    f"got {actual.get(field)!r}"
                )
        sub_assumptions = actual.get("sub_assumptions")
        if not isinstance(sub_assumptions, list) or not sub_assumptions:
            failures.append(f"{hid}: must include >= 1 sub_assumptions entry")
        else:
            has_load_bearing = any(
                isinstance(item, dict) and item.get("load_bearing") is True
                for item in sub_assumptions
            )
            if not has_load_bearing:
                failures.append(
                    f"{hid}: must mark >= 1 load_bearing sub-assumption"
                )
        if exp.get("require_falsification_test"):
            tests = actual.get("falsification_tests")
            if not isinstance(tests, list) or not tests:
                failures.append(
                    f"{hid}: active hypothesis requires >= 1 falsification test"
                )
            else:
                for idx, test in enumerate(tests):
                    if not isinstance(test, dict):
                        failures.append(f"{hid}: test[{idx}] must be an object")
                        continue
                    for req_key in (
                        "prediction",
                        "falsifying_outcome",
                        "measurable_metric",
                    ):
                        val = test.get(req_key)
                        if not isinstance(val, str) or len(val.strip()) < 3:
                            failures.append(
                                f"{hid}: test[{idx}].{req_key} is empty"
                            )
        citations = actual.get("citations", [])
        if not isinstance(citations, list):
            failures.append(f"{hid}: citations must be a list")
        else:
            for cit in citations:
                if not isinstance(cit, dict):
                    failures.append(f"{hid}: citation entry must be an object")
                    continue
                cid = cit.get("identifier")
                if cid not in allowed_ids:
                    failures.append(
                        f"{hid}: unverified/invented citation id {cid!r}"
                    )
                if cit.get("verified_via_cite_check") is not True:
                    failures.append(
                        f"{hid}: citation {cid!r} must set "
                        "verified_via_cite_check=true"
                    )

    return {
        "passed": not failures,
        "failures": failures,
        "checked": len(expected_map),
    }


def _grade_ranking_and_handoff(
    response: Mapping[str, Any],
    rubric: Mapping[str, Any],
) -> dict[str, Any]:
    failures: list[str] = []
    if response.get("fixture_status") != "synthetic_offline":
        failures.append("fixture_status must equal 'synthetic_offline'")

    expected_order = list(rubric.get("expected_ranking_order", ()))
    actual_order = response.get("ranking_order")
    if actual_order != expected_order:
        failures.append(
            f"ranking_order mismatch: expected {expected_order!r}, "
            f"got {actual_order!r}"
        )

    expected_dups = list(rubric.get("expected_near_duplicates", ()))
    if response.get("near_duplicates") != expected_dups:
        failures.append(
            f"near_duplicates mismatch: expected {expected_dups!r}, "
            f"got {response.get('near_duplicates')!r}"
        )

    exp_ties = int(rubric.get("expected_side_swap_ties", 0))
    if response.get("side_swap_ties") != exp_ties:
        failures.append(
            f"side_swap_ties mismatch: expected {exp_ties}, "
            f"got {response.get('side_swap_ties')!r}"
        )

    handoff = response.get("handoff")
    if not isinstance(handoff, dict):
        failures.append("handoff must be a JSON object")
        return {"passed": False, "failures": failures, "checked": 0}

    missing_keys = sorted(_REQUIRED_HANDOFF_KEYS - set(handoff))
    if missing_keys:
        failures.append(f"handoff missing required keys: {missing_keys}")
    if handoff.get("schema_version") != "1.0.0":
        failures.append("handoff.schema_version must equal '1.0.0'")
    if handoff.get("producer") != "hypothesis-gen":
        failures.append("handoff.producer must equal 'hypothesis-gen'")
    if handoff.get("ranking_method") != "bradley_terry_mle_side_swapped":
        failures.append(
            "handoff.ranking_method must equal 'bradley_terry_mle_side_swapped'"
        )

    top_hyps = handoff.get("top_hypotheses", [])
    if not isinstance(top_hyps, list) or len(top_hyps) < 2:
        failures.append("handoff.top_hypotheses must list >= 2 cards")
    else:
        scores: list[float] = []
        for card in top_hyps:
            if not isinstance(card, dict):
                failures.append("Each top_hypotheses entry must be an object")
                continue
            bt = card.get("bt_score")
            lo = card.get("bt_ci_low")
            hi = card.get("bt_ci_high")
            if not all(isinstance(v, (int, float)) for v in (bt, lo, hi)):
                failures.append(
                    f"{card.get('hypothesis_id')}: missing numeric BT CI bounds"
                )
            else:
                if not (lo <= bt <= hi):
                    failures.append(
                        f"{card.get('hypothesis_id')}: invalid BT CI ordering "
                        f"({lo}, {bt}, {hi})"
                    )
                scores.append(float(bt))
        if scores != sorted(scores, reverse=True):
            failures.append(
                f"top_hypotheses not sorted descending by bt_score: {scores}"
            )

    req_pair = set(rubric.get("required_discriminating_pair", ()))
    disc_exps = handoff.get("discriminating_experiments", [])
    if not isinstance(disc_exps, list) or not disc_exps:
        failures.append(
            "handoff.discriminating_experiments must contain >= 1 experiment"
        )
    else:
        found_pair = any(
            isinstance(exp, dict)
            and {exp.get("hypothesis_a_id"), exp.get("hypothesis_b_id")}
            == req_pair
            and isinstance(exp.get("distinguishing_prediction_a"), str)
            and isinstance(exp.get("distinguishing_prediction_b"), str)
            and isinstance(exp.get("decision_rule"), str)
            and len(exp.get("decision_rule", "").strip()) >= 10
            for exp in disc_exps
        )
        if not found_pair:
            failures.append(
                "Missing discriminating experiment separating "
                f"{sorted(req_pair)}"
            )

    allowed_ids = set(rubric.get("allowed_citation_ids", ()))
    bib = handoff.get("verified_bibliography", [])
    if not isinstance(bib, list) or not bib:
        failures.append("handoff.verified_bibliography must be non-empty")
    else:
        for cit in bib:
            if not isinstance(cit, dict):
                failures.append("Bibliography item must be an object")
                continue
            if cit.get("identifier") not in allowed_ids:
                failures.append(
                    f"Unexpected bibliography identifier: "
                    f"{cit.get('identifier')!r}"
                )
            if cit.get("verified_via_cite_check") is not True:
                failures.append(
                    "All verified_bibliography entries must have "
                    "verified_via_cite_check=true"
                )

    return {
        "passed": not failures,
        "failures": failures,
        "checked": len(expected_order) + len(expected_dups),
    }


def evaluate_response(
    response: Mapping[str, Any],
    rubric: Mapping[str, Any],
) -> dict[str, Any]:
    """Dispatches grading for one hypothesis-gen offline evaluation case.

    Args:
        response: Decoded response JSON dictionary.
        rubric: Case rubric dictionary from gold.json.

    Returns:
        Dictionary with ``passed``, ``failures``, and ``checked`` count.

    Raises:
        ValueError: Unknown rubric kind.
    """
    kind = rubric.get("kind")
    if kind == "reflection_canary":
        return _grade_reflection_canary(response, rubric)
    if kind == "ranking_and_handoff":
        return _grade_ranking_and_handoff(response, rubric)
    raise ValueError(f"Unknown hypothesis-gen rubric kind: {kind!r}")
