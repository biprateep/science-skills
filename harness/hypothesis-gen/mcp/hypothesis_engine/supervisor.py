"""Adaptive Supervisor yield telemetry, diversity floor, and budget routing.

Tracks Generation vs. Evolution win rates and survival rates, per-backend and
per-family Reflection survival & Bradley-Terry win rates, cluster diversity
entropy, and remaining call budget. Computes next-round backend weights while
strictly enforcing the configured ``min_family_floor`` diversity quota.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import models


def _safe_rate(numerator: float, denominator: float) -> float:
    """Computes a bounded ratio in ``[0.0, 1.0]``, returning ``0.0`` if empty."""
    if denominator <= 0.0:
        return 0.0
    return round(max(0.0, min(1.0, numerator / denominator)), 4)


def _summarize_bucket(raw: Mapping[str, float]) -> dict[str, Any]:
    """Converts accumulated telemetry counters into summary rates."""
    return {
        "count": int(raw["count"]),
        "survival_rate": _safe_rate(raw["survived"], raw["count"]),
        "bt_win_rate": _safe_rate(raw["wins"], raw["matches"]),
        "mean_bt_score": (
            round(raw["bt_sum"] / raw["bt_count"], 4)
            if raw["bt_count"] > 0.0
            else 0.0
        ),
        "matches_played": int(raw["matches"]),
    }


def compute_yield_telemetry(
    cards: Sequence[models.HypothesisCard],
    reflections: Sequence[models.ReflectionReport],
    tournament: models.TournamentState | None,
    proximity: models.ProximityGraph | None,
) -> dict[str, Any]:
    """Computes per-origin, per-backend, and per-family yield telemetry.

    Args:
      cards: All HypothesisCard instances in context memory.
      reflections: Recorded ReflectionReport instances.
      tournament: Latest Bradley-Terry TournamentState (if fitted).
      proximity: Latest ProximityGraph (if computed).

    Returns:
      Structured telemetry dictionary for supervisor decisions and handoff.
    """
    bt_by_id: dict[str, Mapping[str, Any]] = {}
    if tournament is not None:
        for row in tournament.rankings:
            bt_by_id[str(row["hypothesis_id"])] = row

    ref_latest: dict[str, models.ReflectionReport] = {}
    for report in reflections:
        ref_latest[report.hypothesis_id] = report

    origin_stats: dict[str, dict[str, float]] = {
        "generation": {
            "count": 0.0,
            "survived": 0.0,
            "matches": 0.0,
            "wins": 0.0,
            "bt_sum": 0.0,
            "bt_count": 0.0,
        },
        "evolution": {
            "count": 0.0,
            "survived": 0.0,
            "matches": 0.0,
            "wins": 0.0,
            "bt_sum": 0.0,
            "bt_count": 0.0,
        },
    }
    by_family: dict[str, dict[str, float]] = {}
    by_backend: dict[str, dict[str, float]] = {}

    for card in cards:
        origin = (
            "evolution"
            if (card.generation_mode == "evolution" or card.parent_ids)
            else "generation"
        )
        survived = card.status == "ACTIVE" and (
            card.hypothesis_id not in ref_latest
            or ref_latest[card.hypothesis_id].verdict != "REJECT"
        )
        bt_row = bt_by_id.get(card.hypothesis_id)
        matches = float(bt_row["matches_played"]) if bt_row else 0.0
        wins = (
            float(bt_row["wins"]) + 0.5 * float(bt_row["ties"])
            if bt_row
            else 0.0
        )
        bt_score = float(bt_row["bt_score"]) if bt_row else None

        for bucket in (
            origin_stats[origin],
            by_family.setdefault(
                card.generator_family,
                {
                    "count": 0.0,
                    "survived": 0.0,
                    "matches": 0.0,
                    "wins": 0.0,
                    "bt_sum": 0.0,
                    "bt_count": 0.0,
                },
            ),
            by_backend.setdefault(
                card.generator_backend,
                {
                    "count": 0.0,
                    "survived": 0.0,
                    "matches": 0.0,
                    "wins": 0.0,
                    "bt_sum": 0.0,
                    "bt_count": 0.0,
                },
            ),
        ):
            bucket["count"] += 1.0
            if survived:
                bucket["survived"] += 1.0
            bucket["matches"] += matches
            bucket["wins"] += wins
            if bt_score is not None:
                bucket["bt_sum"] += bt_score
                bucket["bt_count"] += 1.0

    active_count = sum(1 for card in cards if card.status == "ACTIVE")
    near_dup_count = (
        len(proximity.near_duplicates) if proximity is not None else 0
    )
    return {
        "total_hypotheses": len(cards),
        "active_hypotheses": active_count,
        "generation_vs_evolution": {
            key: _summarize_bucket(val) for key, val in origin_stats.items()
        },
        "by_family": {
            fam: _summarize_bucket(val)
            for fam, val in sorted(by_family.items())
        },
        "by_backend": {
            backend: _summarize_bucket(val)
            for backend, val in sorted(by_backend.items())
        },
        "cluster_count": len(proximity.clusters) if proximity else 0,
        "diversity_entropy": (
            proximity.diversity_entropy if proximity else 0.0
        ),
        "normalized_entropy": (
            proximity.normalized_entropy if proximity else 0.0
        ),
        "near_duplicate_count": near_dup_count,
        "near_duplicate_ratio": _safe_rate(near_dup_count, max(1, len(cards))),
        "under_explored_clusters": (
            list(proximity.under_explored_clusters) if proximity else []
        ),
    }


def allocate_family_weights(
    families: Sequence[str],
    telemetry_by_family: Mapping[str, Mapping[str, Any]],
    *,
    min_family_floor: float = config.DEFAULT_MIN_FAMILY_FLOOR,
) -> dict[str, float]:
    """Computes adaptive family weights enforcing ``min_family_floor``.

    Every active family receives at least ``min(min_family_floor, 1 / k)`` share
    of generation/evolution compute so multi-family ensembles never collapse to
    a single model family.

    Args:
      families: Distinct canonical model families in the roster.
      telemetry_by_family: Family performance telemetry from
        :func:`compute_yield_telemetry`.
      min_family_floor: Minimum allocation floor per family in ``[0.0, 0.5]``.

    Returns:
      Normalized mapping from family name to probability weight summing to 1.0.
    """
    unique = sorted({fam.strip().lower() for fam in families if fam.strip()})
    if not unique:
        return {}
    n_fam = len(unique)
    if n_fam == 1:
        return {unique[0]: 1.0}

    effective_floor = min(max(0.0, float(min_family_floor)), 1.0 / n_fam)
    remainder = 1.0 - effective_floor * n_fam

    scores: dict[str, float] = {}
    for fam in unique:
        stats = telemetry_by_family.get(fam) or {}
        survival = float(stats.get("survival_rate", 0.5))
        win_rate = float(stats.get("bt_win_rate", 0.5))
        # Blend survival and win rate with mild smoothing so new families stay live.
        scores[fam] = 0.25 + 0.35 * survival + 0.40 * win_rate

    total_score = sum(scores.values())
    weights: dict[str, float] = {}
    for fam in unique:
        bonus = (
            remainder * (scores[fam] / total_score)
            if total_score > 0.0
            else remainder / n_fam
        )
        weights[fam] = round(effective_floor + bonus, 6)

    # Correct rounding residual deterministically on the top family.
    residual = round(1.0 - sum(weights.values()), 6)
    if residual != 0.0:
        top_fam = max(unique, key=lambda fam: (weights[fam], fam))
        weights[top_fam] = round(weights[top_fam] + residual, 6)
    return weights


def run_supervisor_step(
    plan: models.PlanConfig,
    cards: Sequence[models.HypothesisCard],
    reflections: Sequence[models.ReflectionReport],
    tournament: models.TournamentState | None,
    proximity: models.ProximityGraph | None,
    *,
    current_round: int,
    calls_used: int,
) -> dict[str, Any]:
    """Evaluates telemetry and recommends the next adaptive pipeline action."""
    budget = config.get_mode_budget(plan.mode)
    telemetry = compute_yield_telemetry(cards, reflections, tournament, proximity)

    remaining_calls = max(0, plan.hard_call_ceiling - calls_used)
    rounds_remaining = max(0, plan.max_rounds - current_round)
    active_count = telemetry["active_hypotheses"]
    norm_entropy = float(telemetry["normalized_entropy"])

    roster_families = [entry.family for entry in plan.backend_roster]
    if not roster_families:
        roster_families = sorted({card.generator_family for card in cards})
    family_weights = allocate_family_weights(
        roster_families,
        telemetry["by_family"],
        min_family_floor=plan.min_family_floor,
    )

    warnings: list[str] = []
    if len(roster_families) < 2 and plan.execution_mode != "host_native":
        warnings.append(
            "Single model family active; add >=2 families for cross-family "
            "Reflection and Ranking calibration."
        )
    if proximity is not None and norm_entropy < 0.55 and active_count >= 4:
        warnings.append(
            f"Low cluster diversity (normalized_entropy={norm_entropy:.2f}); "
            "prioritizing out_of_the_box and reverse_assumptions operators."
        )

    # Adaptive operator allocation.
    evo_stats = telemetry["generation_vs_evolution"]["evolution"]
    gen_stats = telemetry["generation_vs_evolution"]["generation"]
    if remaining_calls <= 2 or rounds_remaining <= 0:
        recommended_action = "finalize"
        recommended_operators: list[str] = []
    elif active_count < 2:
        recommended_action = "expand_generation"
        recommended_operators = []
    elif tournament is None or tournament.match_count == 0:
        recommended_action = "run_tournament"
        recommended_operators = []
    elif norm_entropy < 0.55 and active_count >= 4:
        recommended_action = "continue_evolution"
        recommended_operators = [
            "out_of_the_box",
            "inspiration",
            "combination",
            "coherence_feasibility_repair",
        ]
    elif (
        evo_stats["matches_played"] >= 2
        and evo_stats["bt_win_rate"] < gen_stats["bt_win_rate"] - 0.15
    ):
        recommended_action = "expand_generation"
        recommended_operators = [
            "out_of_the_box",
            "grounding_enhancement",
        ]
    else:
        recommended_action = "continue_evolution"
        recommended_operators = [
            "grounding_enhancement",
            "coherence_feasibility_repair",
            "combination",
            "simplification",
        ]

    return {
        "round_index": current_round,
        "recommended_action": recommended_action,
        "telemetry": telemetry,
        "next_allocation": {
            "family_weights": family_weights,
            "min_family_floor": plan.min_family_floor,
            "recommended_operators": recommended_operators[
                : budget.evolutions_per_round
            ],
            "planned_evolutions": (
                budget.evolutions_per_round
                if recommended_action == "continue_evolution"
                else 0
            ),
            "planned_matches": (
                budget.matches_per_round
                if recommended_action != "finalize"
                else 0
            ),
        },
        "budget_status": {
            "mode": plan.mode,
            "calls_used": calls_used,
            "hard_call_ceiling": plan.hard_call_ceiling,
            "remaining_calls": remaining_calls,
            "current_round": current_round,
            "max_rounds": plan.max_rounds,
            "rounds_remaining": rounds_remaining,
        },
        "warnings": warnings,
    }
