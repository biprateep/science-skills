"""Deterministic Bradley-Terry MLE ranking, side-swap debiasing, and scheduler.

Implements Hunter (2004) MM iterations with weak symmetric anchor
regularization for order-invariant Bradley-Terry maximum-likelihood estimation,
bootstrap 95% confidence intervals, logistic Elo display parity, mandatory
A/B + B/A side-swap reconciliation, and cross-family proximity-weighted match
scheduling.

Sources:
- Hunter, D. R. (2004), "MM algorithms for generalized Bradley-Terry models",
  Annals of Statistics 32(1):384-406, doi:10.1214/aos/1079120141.
- Gottweis et al. (2026), "Accelerating scientific discovery with
  Co-Scientist", Nature 655(8122):487-496, doi:10.1038/s41586-026-10644-y.
- "Exploring Pairwise Comparisons for LLM-Based Peer Review", NeurIPS 2025 /
  arXiv:2506.11343.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
import random
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import exceptions
from hypothesis_engine import models

ELO_BASE = 1200.0
ELO_SCALE = 400.0 / math.log(10.0)


def bt_to_elo(theta: float) -> float:
    """Converts a zero-centered Bradley-Terry log-strength to Elo display."""
    return ELO_BASE + ELO_SCALE * theta


def _directional_score_for_u(
    match: models.MatchOutcome,
    u_id: str,
) -> float:
    """Maps one directional MatchOutcome to u's win score in {0.0, 0.5, 1.0}."""
    if match.winner == "TIE":
        return 0.5
    if match.hypothesis_a_id == u_id:
        return 1.0 if match.winner == "A" else 0.0
    return 1.0 if match.winner == "B" else 0.0


def reconcile_side_swapped_matches(
    matches: Sequence[models.MatchOutcome],
) -> tuple[list[dict[str, Any]], int]:
    """Reconciles directional A/B + B/A matches into debiased pairwise records.

    When both ``(u, v)`` and ``(v, u)`` observations exist for the same
    ``(round_index, pair_key)``, discordant outcomes (e.g., position bias where
    slot A wins in both directions) reconcile strictly to a ``0.5`` tie.

    Args:
      matches: Sequence of directional :class:`models.MatchOutcome` records.

    Returns:
      Tuple ``(reconciled_pairs, discordant_swap_count)`` sorted canonically so
      downstream Bradley-Terry fitting and bootstrapping are 100% invariant to
      input match order.
    """
    grouped: dict[tuple[str, str, int, str], list[models.MatchOutcome]] = {}
    for match in matches:
        u_id, v_id = sorted((match.hypothesis_a_id, match.hypothesis_b_id))
        key = (u_id, v_id, match.round_index, match.pair_key)
        grouped.setdefault(key, []).append(match)

    reconciled: list[dict[str, Any]] = []
    discordant_count = 0
    for key in sorted(grouped):
        u_id, v_id, round_index, pair_key = key
        bucket = grouped[key]
        ab_scores: list[float] = []
        ba_scores: list[float] = []
        for match in bucket:
            score = _directional_score_for_u(match, u_id)
            if match.hypothesis_a_id == u_id:
                ab_scores.append(score)
            else:
                ba_scores.append(score)

        paired = bool(ab_scores and ba_scores)
        if paired:
            mean_ab = sum(ab_scores) / len(ab_scores)
            mean_ba = sum(ba_scores) / len(ba_scores)
            discordant = (mean_ab == 1.0 and mean_ba == 0.0) or (
                mean_ab == 0.0 and mean_ba == 1.0
            )
            if discordant:
                discordant_count += 1
                u_score = 0.5
            else:
                u_score = 0.5 * (mean_ab + mean_ba)
        else:
            all_scores = ab_scores + ba_scores
            u_score = sum(all_scores) / len(all_scores)

        reconciled.append(
            {
                "pair_key": pair_key,
                "round_index": round_index,
                "hypothesis_u_id": u_id,
                "hypothesis_v_id": v_id,
                "u_score": round(u_score, 6),
                "v_score": round(1.0 - u_score, 6),
                "paired_side_swap": paired,
                "raw_match_count": len(bucket),
                "discordant_swap": paired
                and (
                    (ab_scores and ba_scores)
                    and abs(
                        (sum(ab_scores) / len(ab_scores))
                        - (sum(ba_scores) / len(ba_scores))
                    )
                    == 1.0
                ),
            }
        )
    return reconciled, discordant_count


def _mm_solve_bt(
    player_ids: Sequence[str],
    reconciled_pairs: Sequence[Mapping[str, Any]],
    *,
    prior_strength: float,
    max_iter: int,
    tol: float,
) -> tuple[dict[str, float], bool, int]:
    """Runs synchronous order-invariant Hunter (2004) MM iterations.

    Adds a symmetric virtual anchor prior of strength ``prior_strength`` per
    player so every component is connected and MLE/MAP log-strengths are finite
    and unique even for undefeated or winless hypotheses.

    Returns:
      Tuple ``(theta_by_id, converged, iterations)`` with zero-mean ``theta``.
    """
    players = sorted(player_ids)
    n_players = len(players)
    if n_players == 0:
        return {}, True, 0
    if n_players == 1:
        return {players[0]: 0.0}, True, 0

    index_of = {pid: idx for idx, pid in enumerate(players)}
    wins = [0.0] * n_players
    pair_totals: dict[tuple[int, int], float] = {}

    for rec in reconciled_pairs:
        u_id = str(rec["hypothesis_u_id"])
        v_id = str(rec["hypothesis_v_id"])
        if u_id not in index_of or v_id not in index_of:
            continue
        idx_u = index_of[u_id]
        idx_v = index_of[v_id]
        u_score = float(rec["u_score"])
        v_score = float(rec["v_score"])
        wins[idx_u] += u_score
        wins[idx_v] += v_score
        edge = (idx_u, idx_v) if idx_u < idx_v else (idx_v, idx_u)
        pair_totals[edge] = pair_totals.get(edge, 0.0) + (u_score + v_score)

    neighbors: list[list[tuple[int, float]]] = [[] for _ in range(n_players)]
    for (idx_a, idx_b), total in sorted(pair_totals.items()):
        neighbors[idx_a].append((idx_b, total))
        neighbors[idx_b].append((idx_a, total))

    gamma = [1.0] * n_players
    alpha = max(1e-9, float(prior_strength))
    converged = False
    iterations = 0

    for step in range(1, max_iter + 1):
        iterations = step
        next_gamma = [1.0] * n_players
        max_delta = 0.0
        for idx in range(n_players):
            denom = alpha / (gamma[idx] + 1.0)
            for opp_idx, n_ij in neighbors[idx]:
                denom += n_ij / (gamma[idx] + gamma[opp_idx])
            numer = wins[idx] + 0.5 * alpha
            next_gamma[idx] = numer / denom if denom > 0.0 else 1.0
        # Hunter (2004) Eq. 6: re-center geometric mean to eliminate global
        # scale drift while keeping updates strictly symmetric/order-invariant.
        mean_log = sum(math.log(val) for val in next_gamma) / float(n_players)
        scale = math.exp(mean_log)
        next_gamma = [val / scale for val in next_gamma]
        for idx in range(n_players):
            delta = abs(math.log(next_gamma[idx]) - math.log(gamma[idx]))
            if delta > max_delta:
                max_delta = delta
        gamma = next_gamma
        if max_delta < tol:
            converged = True
            break

    raw_theta = [math.log(val) for val in gamma]
    mean_theta = sum(raw_theta) / float(n_players)
    theta_by_id = {
        pid: raw_theta[idx] - mean_theta for idx, pid in enumerate(players)
    }
    return theta_by_id, converged, iterations


def _percentile(sorted_vals: Sequence[float], fraction: float) -> float:
    """Computes linear-interpolated percentile over a sorted sequence."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = fraction * (len(sorted_vals) - 1)
    low_idx = int(math.floor(pos))
    high_idx = int(math.ceil(pos))
    if low_idx == high_idx:
        return float(sorted_vals[low_idx])
    weight = pos - low_idx
    return float(
        sorted_vals[low_idx] * (1.0 - weight) + sorted_vals[high_idx] * weight
    )


def fit_bradley_terry_mle(
    player_ids: Sequence[str],
    matches: Sequence[models.MatchOutcome],
    *,
    n_bootstrap: int = 200,
    seed: int = 42,
    prior_strength: float = config.DEFAULT_BT_PRIOR_STRENGTH,
    max_iter: int = 500,
    tol: float = 1e-8,
) -> models.TournamentState:
    """Fits order-invariant Bradley-Terry MLE scores and bootstrap 95% CIs.

    Args:
      player_ids: All hypothesis IDs participating in the tournament.
      matches: Directional pairwise :class:`models.MatchOutcome` records.
      n_bootstrap: Number of bootstrap resamples for 95% CIs (``0`` disables).
      seed: Deterministic RNG seed for bootstrap resampling.
      prior_strength: Symmetric anchor regularization weight (>0).
      max_iter: Maximum MM iterations.
      tol: Convergence tolerance on max log-strength change.

    Returns:
      Populated :class:`models.TournamentState` with sorted rankings and CIs.

    Raises:
      exceptions.RankingError: On invalid numeric parameters.
    """
    if prior_strength <= 0.0:
        raise exceptions.RankingError("prior_strength must be positive.")
    if n_bootstrap < 0:
        raise exceptions.RankingError("n_bootstrap must be non-negative.")

    all_ids = set(player_ids)
    for match in matches:
        all_ids.add(match.hypothesis_a_id)
        all_ids.add(match.hypothesis_b_id)
    sorted_ids = sorted(all_ids)

    reconciled, discordant_count = reconcile_side_swapped_matches(matches)
    theta_map, converged, iterations = _mm_solve_bt(
        sorted_ids,
        reconciled,
        prior_strength=prior_strength,
        max_iter=max_iter,
        tol=tol,
    )

    # Accumulate win/loss/tie counts per hypothesis from reconciled pairs.
    stats: dict[str, dict[str, float]] = {
        pid: {"wins": 0.0, "losses": 0.0, "ties": 0.0, "matches": 0.0}
        for pid in sorted_ids
    }
    for rec in reconciled:
        u_id = rec["hypothesis_u_id"]
        v_id = rec["hypothesis_v_id"]
        u_score = float(rec["u_score"])
        stats[u_id]["matches"] += 1.0
        stats[v_id]["matches"] += 1.0
        if abs(u_score - 0.5) < 1e-6:
            stats[u_id]["ties"] += 1.0
            stats[v_id]["ties"] += 1.0
        elif u_score > 0.5:
            stats[u_id]["wins"] += u_score
            stats[v_id]["losses"] += u_score
            stats[v_id]["wins"] += 1.0 - u_score
            stats[u_id]["losses"] += 1.0 - u_score
        else:
            stats[v_id]["wins"] += 1.0 - u_score
            stats[u_id]["losses"] += 1.0 - u_score
            stats[u_id]["wins"] += u_score
            stats[v_id]["losses"] += u_score

    # Bootstrap CIs over canonically sorted reconciled pairs.
    boot_samples: dict[str, list[float]] = {pid: [] for pid in sorted_ids}
    if n_bootstrap > 0 and reconciled:
        rng = random.Random(seed)
        num_pairs = len(reconciled)
        for _ in range(n_bootstrap):
            sample = [
                reconciled[rng.randrange(num_pairs)] for _ in range(num_pairs)
            ]
            boot_theta, _, _ = _mm_solve_bt(
                sorted_ids,
                sample,
                prior_strength=prior_strength,
                max_iter=max_iter,
                tol=tol,
            )
            for pid in sorted_ids:
                boot_samples[pid].append(boot_theta[pid])

    rankings: list[dict[str, Any]] = []
    for pid in sorted_ids:
        theta = theta_map.get(pid, 0.0)
        samples = sorted(boot_samples[pid])
        if samples:
            ci_low = _percentile(samples, 0.025)
            ci_high = _percentile(samples, 0.975)
        else:
            ci_low = theta
            ci_high = theta
        rec_stats = stats[pid]
        played = rec_stats["matches"]
        win_rate = (
            (rec_stats["wins"] + 0.5 * rec_stats["ties"]) / played
            if played > 0.0
            else 0.0
        )
        rankings.append(
            {
                "hypothesis_id": pid,
                "bt_score": round(theta, 6),
                "elo_display": round(bt_to_elo(theta), 2),
                "bt_ci_low": round(ci_low, 6),
                "bt_ci_high": round(ci_high, 6),
                "elo_ci_low": round(bt_to_elo(ci_low), 2),
                "elo_ci_high": round(bt_to_elo(ci_high), 2),
                "matches_played": int(played),
                "wins": round(rec_stats["wins"], 3),
                "losses": round(rec_stats["losses"], 3),
                "ties": round(rec_stats["ties"], 3),
                "win_rate": round(win_rate, 4),
            }
        )

    rankings.sort(
        key=lambda row: (-float(row["bt_score"]), str(row["hypothesis_id"]))
    )
    for rank_idx, row in enumerate(rankings, start=1):
        row["rank"] = rank_idx

    paired_count = sum(1 for rec in reconciled if rec["paired_side_swap"])
    return models.TournamentState(
        converged=converged,
        iterations=iterations,
        match_count=len(matches),
        paired_match_count=paired_count,
        discordant_swap_count=discordant_count,
        prior_strength=prior_strength,
        n_bootstrap=n_bootstrap,
        rankings=rankings,
        reconciled_pairs=reconciled,
    )


def assign_cross_family_judge(
    family_a: str,
    family_b: str,
    available_families: Sequence[str],
    pair_index: int = 0,
) -> tuple[str, bool]:
    """Selects a cross-family judge family when >=2 families are available.

    Args:
      family_a: Canonical model family that generated hypothesis A.
      family_b: Canonical model family that generated hypothesis B.
      available_families: Distinct available model families in the roster.
      pair_index: Deterministic rotation index when multiple disjoint families
        are available.

    Returns:
      Tuple ``(assigned_family, is_strict_cross_family)``.
    """
    unique_fams = sorted(
        {fam.strip().lower() for fam in available_families if fam and fam.strip()}
    )
    if not unique_fams:
        return "unknown", False
    excluded = {family_a.strip().lower(), family_b.strip().lower()}
    disjoint = [fam for fam in unique_fams if fam not in excluded]
    if disjoint:
        return disjoint[pair_index % len(disjoint)], True
    # Only 1-2 families exist and both A/B cover them; choose family != A first.
    not_a = [fam for fam in unique_fams if fam != family_a.strip().lower()]
    if not_a:
        return not_a[pair_index % len(not_a)], False
    return unique_fams[pair_index % len(unique_fams)], False


def schedule_tournament_matches(
    cards: Sequence[models.HypothesisCard],
    *,
    proximity_graph: models.ProximityGraph | None = None,
    existing_matches: Sequence[models.MatchOutcome] = (),
    round_index: int = 1,
    max_pairs: int = 8,
    top_k_focus: int = config.DEFAULT_TOP_K_FOCUS,
    multi_turn_top_k: int = 4,
    enforce_side_swap: bool = True,
    available_families: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Schedules proximity-weighted, top/new-prioritized pairwise matches.

    Args:
      cards: Active hypothesis cards eligible for tournament matches.
      proximity_graph: Optional proximity graph for similarity weighting.
      existing_matches: Previously played matches to avoid redundant pairings
        and prioritize newly introduced hypotheses.
      round_index: Current tournament round (1-based).
      max_pairs: Maximum unordered pairs to schedule this round.
      top_k_focus: Number of top-ranked hypotheses prioritized for sharp
        comparisons.
      multi_turn_top_k: Number of top-ranked hypotheses qualifying for
        multi-turn scientific debate.
      enforce_side_swap: Emit both ``AB`` and ``BA`` directional match specs.
      available_families: Available canonical model families for cross-family
        judge assignment.

    Returns:
      Ordered list of scheduled directional match dictionaries.
    """
    active = [card for card in cards if card.status == "ACTIVE"]
    if len(active) < 2 or max_pairs <= 0:
        return []

    card_by_id = {card.hypothesis_id: card for card in active}
    sorted_by_rank = sorted(
        active,
        key=lambda card: (
            0 if card.bt_score is not None else 1,
            -(card.bt_score or 0.0),
            card.hypothesis_id,
        ),
    )
    top_ids = {card.hypothesis_id for card in sorted_by_rank[:top_k_focus]}
    multi_turn_ids = {
        card.hypothesis_id for card in sorted_by_rank[:multi_turn_top_k]
    }

    sim_map: dict[tuple[str, str], float] = {}
    if proximity_graph is not None:
        for edge in proximity_graph.edges:
            u_id, v_id = sorted(
                (str(edge["hypothesis_a_id"]), str(edge["hypothesis_b_id"]))
            )
            sim_map[(u_id, v_id)] = float(edge.get("similarity", 0.0))

    play_counts: dict[str, int] = {hid: 0 for hid in card_by_id}
    pair_history: dict[tuple[str, str], int] = {}
    for match in existing_matches:
        if (
            match.hypothesis_a_id in card_by_id
            and match.hypothesis_b_id in card_by_id
        ):
            play_counts[match.hypothesis_a_id] += 1
            play_counts[match.hypothesis_b_id] += 1
            pair = tuple(
                sorted((match.hypothesis_a_id, match.hypothesis_b_id))
            )
            pair_history[pair] = pair_history.get(pair, 0) + 1

    candidates: list[tuple[float, str, str]] = []
    node_ids = sorted(card_by_id)
    for idx_a, hid_a in enumerate(node_ids):
        for hid_b in node_ids[idx_a + 1 :]:
            pair = (hid_a, hid_b)
            sim = sim_map.get(pair, 0.0)
            played_before = pair_history.get(pair, 0)
            new_bonus = (
                2.0
                if (play_counts[hid_a] == 0 or play_counts[hid_b] == 0)
                else 0.0
            )
            top_bonus = (
                1.5
                if (hid_a in top_ids and hid_b in top_ids)
                else (0.6 if (hid_a in top_ids or hid_b in top_ids) else 0.0)
            )
            # Proximity bonus favors close rivals, while cross-cluster anchors
            # keep the graph connected when sim == 0.
            prox_bonus = 1.0 * sim if sim > 0.0 else 0.25
            repeat_penalty = 1.8 * played_before
            priority = new_bonus + top_bonus + prox_bonus - repeat_penalty
            candidates.append((priority, hid_a, hid_b))

    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    chosen = candidates[:max_pairs]

    scheduled: list[dict[str, Any]] = []
    for pair_idx, (priority, hid_a, hid_b) in enumerate(chosen, start=1):
        card_a = card_by_id[hid_a]
        card_b = card_by_id[hid_b]
        pair_key = f"R{round_index:02d}-{hid_a}--{hid_b}"
        judge_family, is_cross = assign_cross_family_judge(
            card_a.generator_family,
            card_b.generator_family,
            available_families,
            pair_index=pair_idx - 1,
        )
        is_multi_turn = hid_a in multi_turn_ids and hid_b in multi_turn_ids
        tier = "frontier" if is_multi_turn else "fast"
        directions = (
            [("AB", hid_a, hid_b), ("BA", hid_b, hid_a)]
            if enforce_side_swap
            else [("AB", hid_a, hid_b)]
        )
        for direction, first_id, second_id in directions:
            scheduled.append(
                {
                    "match_id": f"M-{pair_key}-{direction}",
                    "pair_key": pair_key,
                    "round_index": round_index,
                    "order_direction": direction,
                    "hypothesis_a_id": first_id,
                    "hypothesis_b_id": second_id,
                    "priority_score": round(priority, 4),
                    "similarity": round(sim_map.get((hid_a, hid_b), 0.0), 4),
                    "multi_turn": is_multi_turn,
                    "compute_tier": tier,
                    "assigned_judge_family": judge_family,
                    "strict_cross_family_judge": is_cross,
                }
            )
    return scheduled
