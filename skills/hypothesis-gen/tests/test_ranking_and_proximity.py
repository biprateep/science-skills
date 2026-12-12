"""Tests for Bradley-Terry MLE ranking, side-swap debiasing, and proximity."""

from __future__ import annotations

import math
import pathlib
import random
import sys

_MCP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

from hypothesis_engine import models  # noqa: E402
from hypothesis_engine import proximity  # noqa: E402
from hypothesis_engine import ranking  # noqa: E402


def _make_card(
    hid: str,
    title: str,
    statement: str,
    *,
    family: str = "anthropic",
    bt_score: float | None = None,
) -> models.HypothesisCard:
    """Helper constructing a valid HypothesisCard for unit tests."""
    return models.HypothesisCard(
        hypothesis_id=hid,
        title=title,
        statement=statement,
        mechanism=f"Mechanism for {title}",
        novelty_claim=f"Novelty claim for {title}",
        generator_backend=f"{family}-cli",
        generator_family=family,
        bt_score=bt_score,
    )


def test_bt_mle_recovers_known_strengths_and_is_order_invariant() -> None:
    """Bradley-Terry MLE recovers ground-truth ordering and is order-invariant."""
    players = ["H-001", "H-002", "H-003", "H-004"]
    # True ordering: H-001 > H-002 > H-003 > H-004.
    pair_wins = [
        ("H-001", "H-002", 7, 3),
        ("H-001", "H-003", 9, 1),
        ("H-001", "H-004", 10, 0),
        ("H-002", "H-003", 7, 3),
        ("H-002", "H-004", 8, 2),
        ("H-003", "H-004", 7, 3),
    ]
    matches: list[models.MatchOutcome] = []
    match_idx = 0
    for hid_a, hid_b, wins_a, wins_b in pair_wins:
        for round_num in range(1, wins_a + 1):
            match_idx += 1
            matches.append(
                models.MatchOutcome(
                    match_id=f"M-{match_idx}-AB",
                    pair_key=f"P-{hid_a}-{hid_b}-W{round_num}",
                    round_index=round_num,
                    hypothesis_a_id=hid_a,
                    hypothesis_b_id=hid_b,
                    winner="A",
                    order_direction="AB",
                )
            )
            matches.append(
                models.MatchOutcome(
                    match_id=f"M-{match_idx}-BA",
                    pair_key=f"P-{hid_a}-{hid_b}-W{round_num}",
                    round_index=round_num,
                    hypothesis_a_id=hid_b,
                    hypothesis_b_id=hid_a,
                    winner="B",
                    order_direction="BA",
                )
            )
        for round_num in range(wins_a + 1, wins_a + wins_b + 1):
            match_idx += 1
            matches.append(
                models.MatchOutcome(
                    match_id=f"M-{match_idx}-AB",
                    pair_key=f"P-{hid_a}-{hid_b}-L{round_num}",
                    round_index=round_num,
                    hypothesis_a_id=hid_a,
                    hypothesis_b_id=hid_b,
                    winner="B",
                    order_direction="AB",
                )
            )
            matches.append(
                models.MatchOutcome(
                    match_id=f"M-{match_idx}-BA",
                    pair_key=f"P-{hid_a}-{hid_b}-L{round_num}",
                    round_index=round_num,
                    hypothesis_a_id=hid_b,
                    hypothesis_b_id=hid_a,
                    winner="A",
                    order_direction="BA",
                )
            )

    state_orig = ranking.fit_bradley_terry_mle(
        players, matches, n_bootstrap=100, seed=7
    )
    assert state_orig.converged is True
    assert state_orig.discordant_swap_count == 0
    ranked_ids = [row["hypothesis_id"] for row in state_orig.rankings]
    assert ranked_ids == ["H-001", "H-002", "H-003", "H-004"]

    # Verify bootstrap 95% CIs bracket the point estimate and Elo parity holds.
    for row in state_orig.rankings:
        assert row["bt_ci_low"] <= row["bt_score"] <= row["bt_ci_high"]
        expected_elo = round(ranking.bt_to_elo(row["bt_score"]), 2)
        assert abs(row["elo_display"] - expected_elo) <= 0.05

    # Shuffle both match list and player list -> bit-for-bit identical scores!
    rng = random.Random(12345)
    shuffled_matches = list(matches)
    rng.shuffle(shuffled_matches)
    shuffled_players = list(reversed(players))
    state_shuf = ranking.fit_bradley_terry_mle(
        shuffled_players, shuffled_matches, n_bootstrap=100, seed=7
    )
    assert state_shuf.rankings == state_orig.rankings


def test_side_swap_discordant_position_bias_reconciles_to_tie() -> None:
    """When slot A wins in both A/B and B/A, reconciliation emits a 0.5 tie."""
    matches = [
        models.MatchOutcome(
            match_id="M-1-AB",
            pair_key="R01-H-001--H-002",
            round_index=1,
            hypothesis_a_id="H-001",
            hypothesis_b_id="H-002",
            winner="A",
            order_direction="AB",
        ),
        models.MatchOutcome(
            match_id="M-1-BA",
            pair_key="R01-H-001--H-002",
            round_index=1,
            hypothesis_a_id="H-002",
            hypothesis_b_id="H-001",
            winner="A",  # Position bias! Slot A won both times.
            order_direction="BA",
        ),
    ]
    state = ranking.fit_bradley_terry_mle(
        ["H-001", "H-002"], matches, n_bootstrap=50, seed=42
    )
    assert state.discordant_swap_count == 1
    assert state.paired_match_count == 1
    assert state.reconciled_pairs[0]["u_score"] == 0.5
    assert state.reconciled_pairs[0]["v_score"] == 0.5
    scores = {row["hypothesis_id"]: row["bt_score"] for row in state.rankings}
    assert math.isclose(scores["H-001"], 0.0, abs_tol=1e-6)
    assert math.isclose(scores["H-002"], 0.0, abs_tol=1e-6)


def test_disconnected_graph_stays_finite_and_converges() -> None:
    """Symmetric anchor regularization handles disconnected components safely."""
    matches = [
        models.MatchOutcome(
            match_id="M-1",
            pair_key="P-12",
            round_index=1,
            hypothesis_a_id="H-001",
            hypothesis_b_id="H-002",
            winner="A",
        ),
        models.MatchOutcome(
            match_id="M-2",
            pair_key="P-34",
            round_index=1,
            hypothesis_a_id="H-003",
            hypothesis_b_id="H-004",
            winner="B",
        ),
    ]
    state = ranking.fit_bradley_terry_mle(
        ["H-001", "H-002", "H-003", "H-004"], matches, n_bootstrap=20
    )
    assert state.converged is True
    for row in state.rankings:
        assert math.isfinite(row["bt_score"])
        assert math.isfinite(row["elo_display"])


def test_match_scheduler_side_swaps_and_assigns_cross_family_judge() -> None:
    """Scheduler emits AB+BA pairs and selects a disjoint judge family."""
    cards = [
        _make_card("H-001", "Dark matter halos", "Warm dark matter cores", family="anthropic"),
        _make_card("H-002", "Baryonic feedback", "Supernova outflows flatten cusps", family="openai"),
        _make_card("H-003", "Self-interacting DM", "Velocity-dependent cross section", family="google"),
    ]
    scheduled = ranking.schedule_tournament_matches(
        cards,
        round_index=1,
        max_pairs=3,
        enforce_side_swap=True,
        available_families=["anthropic", "openai", "google"],
    )
    assert len(scheduled) == 6  # 3 unordered pairs * 2 directions
    by_pair: dict[str, list[dict[str, object]]] = {}
    for item in scheduled:
        by_pair.setdefault(str(item["pair_key"]), []).append(item)
    assert len(by_pair) == 3
    fam_map = {c.hypothesis_id: c.generator_family for c in cards}
    for pair_items in by_pair.values():
        assert len(pair_items) == 2
        directions = {item["order_direction"] for item in pair_items}
        assert directions == {"AB", "BA"}
        first = pair_items[0]
        judge_fam = first["assigned_judge_family"]
        assert first["strict_cross_family_judge"] is True
        assert judge_fam not in {
            fam_map[str(first["hypothesis_a_id"])],
            fam_map[str(first["hypothesis_b_id"])],
        }


def test_proximity_graph_clustering_dedup_and_entropy() -> None:
    """Proximity graph detects near-duplicates, clusters, and entropy."""
    cards = [
        _make_card(
            "H-001",
            "Supernova feedback cusp flattening",
            "Episodic supernova gas outflows flatten dark matter density cusps in dwarf galaxies.",
            bt_score=1.2,
        ),
        _make_card(
            "H-002",
            "Supernova feedback cusp flattening in dwarfs",
            "Episodic supernova gas outflows flatten dark matter density cusps in dwarf galaxies.",
            bt_score=0.4,
        ),
        _make_card(
            "H-003",
            "Quantum entanglement phase transition",
            "Measurement-induced entanglement entropy scaling in hybrid Clifford circuits.",
            bt_score=0.9,
        ),
        _make_card(
            "H-004",
            "Catalytic CO2 electroreduction selectivity",
            "Copper single-atom alloy surfaces enhance multicarbon ethylene faradaic efficiency.",
            bt_score=0.5,
        ),
    ]
    graph = proximity.build_proximity_graph(
        cards,
        similarity_threshold=0.35,
        near_duplicate_threshold=0.75,
    )
    assert len(graph.near_duplicates) == 1
    dup = graph.near_duplicates[0]
    assert dup["recommended_keep_id"] == "H-001"
    assert dup["duplicate_id"] == "H-002"
    # 3 clusters: {H-001, H-002}, {H-003}, {H-004}
    assert len(graph.clusters) == 3
    assert 0.5 < graph.normalized_entropy < 1.0
    assert len(graph.under_explored_clusters) == 2

    # LLM semantic override can link two lexically distinct hypotheses.
    graph_override = proximity.build_proximity_graph(
        cards,
        similarity_threshold=0.45,
        near_duplicate_threshold=0.90,
        semantic_overrides=[
            {
                "hypothesis_a_id": "H-003",
                "hypothesis_b_id": "H-004",
                "similarity": 0.92,
            }
        ],
    )
    override_edges = [
        e for e in graph_override.edges if e["source"] == "llm_semantic"
    ]
    assert len(override_edges) == 1
    assert override_edges[0]["near_duplicate"] is True
