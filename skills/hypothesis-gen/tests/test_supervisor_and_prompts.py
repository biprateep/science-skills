"""Tests for Supervisor yield telemetry, diversity floor, and prompt builders."""

from __future__ import annotations

import pathlib
import sys

_MCP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

from hypothesis_engine import config  # noqa: E402
from hypothesis_engine import models  # noqa: E402
from hypothesis_engine import prompts  # noqa: E402
from hypothesis_engine import proximity  # noqa: E402
from hypothesis_engine import ranking  # noqa: E402
from hypothesis_engine import supervisor  # noqa: E402


def test_family_weights_enforce_min_family_floor() -> None:
    """Multi-family allocation enforces min_family_floor even under 100% skew."""
    telemetry = {
        "anthropic": {"survival_rate": 1.0, "bt_win_rate": 1.0},
        "openai": {"survival_rate": 0.0, "bt_win_rate": 0.0},
        "google": {"survival_rate": 0.5, "bt_win_rate": 0.5},
    }
    weights = supervisor.allocate_family_weights(
        ["anthropic", "openai", "google"],
        telemetry,
        min_family_floor=0.2,
    )
    assert abs(sum(weights.values()) - 1.0) < 1e-5
    for fam, weight in weights.items():
        assert weight >= 0.2, f"family {fam} fell below diversity floor"
    assert weights["anthropic"] > weights["google"] > weights["openai"]


def test_supervisor_telemetry_generation_vs_evolution_and_budget() -> None:
    """Supervisor tracks Gen vs Evo win rates and transitions to finalize."""
    plan = models.PlanConfig(
        run_id="run-sup",
        research_goal="Identify causal drivers of anomalous metallicity gradients.",
        mode="standard",
        execution_mode="hybrid",
        backend_roster=[
            models.BackendRosterEntry(name="claude", backend="claude", family="anthropic"),
            models.BackendRosterEntry(name="codex", backend="codex", family="openai"),
        ],
        min_family_floor=0.25,
        max_rounds=2,
        hard_call_ceiling=30,
    )
    cards = [
        models.HypothesisCard(
            hypothesis_id="H-001",
            title="Radial migration driver",
            statement="Bar-driven radial migration flattens outer disk gradients.",
            generation_mode="literature_exploration",
            generator_backend="claude",
            generator_family="anthropic",
        ),
        models.HypothesisCard(
            hypothesis_id="H-002",
            title="Evolved accretion + migration synthesis",
            statement="Pristine gas infall coupled with bar migration explains steep inner gradients.",
            generation_mode="evolution",
            operator="combination",
            parent_ids=["H-001"],
            generator_backend="codex",
            generator_family="openai",
        ),
    ]
    refs = [
        models.ReflectionReport(
            hypothesis_id="H-001",
            round_index=1,
            tier="deep_sub_assumption",
            verdict="PASS",
            critic_family="openai",
            cross_family=True,
        ),
        models.ReflectionReport(
            hypothesis_id="H-002",
            round_index=1,
            tier="deep_sub_assumption",
            verdict="PASS",
            critic_family="anthropic",
            cross_family=True,
        ),
    ]
    matches = [
        models.MatchOutcome(
            match_id="M-1",
            pair_key="R01-H-001--H-002",
            round_index=1,
            hypothesis_a_id="H-001",
            hypothesis_b_id="H-002",
            winner="B",
            order_direction="AB",
        ),
        models.MatchOutcome(
            match_id="M-2",
            pair_key="R01-H-001--H-002",
            round_index=1,
            hypothesis_a_id="H-002",
            hypothesis_b_id="H-001",
            winner="A",
            order_direction="BA",
        ),
    ]
    tourn = ranking.fit_bradley_terry_mle(
        ["H-001", "H-002"], matches, n_bootstrap=20
    )
    prox = proximity.build_proximity_graph(cards)

    step1 = supervisor.run_supervisor_step(
        plan, cards, refs, tourn, prox, current_round=1, calls_used=10
    )
    assert step1["recommended_action"] == "continue_evolution"
    gve = step1["telemetry"]["generation_vs_evolution"]
    assert gve["evolution"]["bt_win_rate"] == 1.0
    assert gve["generation"]["bt_win_rate"] == 0.0
    assert step1["next_allocation"]["family_weights"]["anthropic"] >= 0.25

    step_done = supervisor.run_supervisor_step(
        plan, cards, refs, tourn, prox, current_round=2, calls_used=29
    )
    assert step_done["recommended_action"] == "finalize"


def test_prompts_cover_all_modes_lenses_tiers_and_operators() -> None:
    """All literature-grounded modes, strategy lenses, tiers, and ops exist."""
    catalog = prompts.list_all_operators_and_lenses()
    assert len(catalog["generation_modes"]) == 4
    assert len(catalog["strategy_lenses"]) == 6
    assert len(catalog["reflection_tiers"]) == 6
    assert len(catalog["evolution_operators"]) == 6

    plan = models.PlanConfig(
        run_id="run-prm",
        research_goal="Test prompt assembly across all lenses.",
    )
    for mode_name in config.GENERATION_MODES:
        for lens in config.STRATEGY_LENSES:
            pkt = prompts.build_generation_packet(
                packet_id=f"p-{mode_name}-{lens}",
                round_index=1,
                plan=plan,
                generation_mode=mode_name,
                strategy_lens=lens,
            )
            assert mode_name in pkt["user_prompt"]
            assert lens in pkt["user_prompt"]
