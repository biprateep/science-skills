"""Central configuration, mode budgets, domain adapters, and defaults."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

from hypothesis_engine import exceptions

PACKAGE_VERSION = "0.1.0"
SCHEMA_VERSION = "1.0.0"

SKILL_ROOT = pathlib.Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_ROOT / "assets"
SCHEMAS_DIR = ASSETS_DIR / "schemas"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

HARD_CALL_CEILING = 120

VALID_MODES: tuple[str, ...] = ("fast", "standard", "deep")
VALID_EXECUTION_MODES: tuple[str, ...] = (
    "host_native",
    "nested_cli",
    "hybrid",
)
VALID_DOMAIN_ADAPTERS: tuple[str, ...] = (
    "general",
    "astro_physics",
    "data_driven",
    "biomed_chem",
)
VALID_STAGES: tuple[str, ...] = (
    "generation",
    "reflection",
    "ranking",
    "evolution",
    "meta_review",
    "contrastive_experiments",
    "research_overview",
)
GENERATION_MODES: tuple[str, ...] = (
    "literature_exploration",
    "self_play_debate",
    "assumption_hops",
    "meta_review_expansion",
)
STRATEGY_LENSES: tuple[str, ...] = (
    "scamper",
    "triz",
    "morphological",
    "six_hats",
    "biomimicry",
    "reverse_assumptions",
)
REFLECTION_TIERS: tuple[str, ...] = (
    "initial_filter",
    "full_literature_review",
    "deep_sub_assumption",
    "simulation_falsification",
    "observation_check",
    "recurrent_meta_review",
)
EVOLUTION_OPERATORS: tuple[str, ...] = (
    "grounding_enhancement",
    "coherence_feasibility_repair",
    "inspiration",
    "combination",
    "simplification",
    "out_of_the_box",
)

DEFAULT_MODE = "standard"
DEFAULT_EXECUTION_MODE = "hybrid"
DEFAULT_DOMAIN_ADAPTER = "general"
DEFAULT_MIN_FAMILY_FLOOR = 0.2
DEFAULT_SIMILARITY_THRESHOLD = 0.45
DEFAULT_NEAR_DUPLICATE_THRESHOLD = 0.82
DEFAULT_TOP_K_FOCUS = 6
DEFAULT_BT_PRIOR_STRENGTH = 1e-3

EFFORT_TIMEOUTS_SECONDS: dict[str, int] = {
    "low": 120,
    "medium": 180,
    "high": 240,
    "xhigh": 300,
    "max": 300,
}

# Stages mapped to default compute tiers ("fast" vs "frontier").
STAGE_COMPUTE_TIERS: dict[str, str] = {
    "generation": "frontier",
    "reflection": "frontier",
    "ranking": "frontier",
    "evolution": "frontier",
    "meta_review": "frontier",
    "contrastive_experiments": "frontier",
    "research_overview": "frontier",
    "initial_filter": "fast",
    "proximity_assist": "fast",
    "lower_tier_ranking": "fast",
}


@dataclasses.dataclass(frozen=True)
class ModeBudget:
    """Budget and fan-out caps for one hypothesis-gen operating mode."""

    mode: str
    initial_hypotheses: int
    max_rounds: int
    matches_per_round: int
    evolutions_per_round: int
    reflection_tiers: tuple[str, ...]
    multi_turn_top_k: int
    hard_call_ceiling: int
    est_min_calls: int
    est_max_calls: int

    def to_dict(self) -> dict[str, Any]:
        """Returns a plain JSON-safe dictionary of this budget."""
        return dataclasses.asdict(self)


MODE_BUDGETS: dict[str, ModeBudget] = {
    "fast": ModeBudget(
        mode="fast",
        initial_hypotheses=4,
        max_rounds=1,
        matches_per_round=4,
        evolutions_per_round=2,
        reflection_tiers=(
            "initial_filter",
            "full_literature_review",
            "deep_sub_assumption",
            "simulation_falsification",
        ),
        multi_turn_top_k=2,
        hard_call_ceiling=24,
        est_min_calls=10,
        est_max_calls=20,
    ),
    "standard": ModeBudget(
        mode="standard",
        initial_hypotheses=8,
        max_rounds=2,
        matches_per_round=8,
        evolutions_per_round=4,
        reflection_tiers=(
            "initial_filter",
            "full_literature_review",
            "deep_sub_assumption",
            "simulation_falsification",
            "observation_check",
            "recurrent_meta_review",
        ),
        multi_turn_top_k=4,
        hard_call_ceiling=60,
        est_min_calls=24,
        est_max_calls=48,
    ),
    "deep": ModeBudget(
        mode="deep",
        initial_hypotheses=12,
        max_rounds=4,
        matches_per_round=12,
        evolutions_per_round=6,
        reflection_tiers=(
            "initial_filter",
            "full_literature_review",
            "deep_sub_assumption",
            "simulation_falsification",
            "observation_check",
            "recurrent_meta_review",
        ),
        multi_turn_top_k=6,
        hard_call_ceiling=HARD_CALL_CEILING,
        est_min_calls=50,
        est_max_calls=110,
    ),
}


def get_mode_budget(mode: str) -> ModeBudget:
    """Returns the validated ModeBudget for an operating mode.

    Args:
      mode: Operating mode (``"fast"``, ``"standard"``, or ``"deep"``).

    Returns:
      Matching immutable :class:`ModeBudget`.

    Raises:
      exceptions.ConfigError: If ``mode`` is unsupported.
    """
    normalized = mode.strip().lower()
    if normalized not in MODE_BUDGETS:
        raise exceptions.ConfigError(
            f"Unknown mode {mode!r}; expected one of {VALID_MODES}.",
            details={"mode": mode, "valid_modes": list(VALID_MODES)},
        )
    return MODE_BUDGETS[normalized]


def validate_execution_mode(execution_mode: str) -> str:
    """Validates and normalizes an execution mode slug."""
    normalized = execution_mode.strip().lower()
    if normalized not in VALID_EXECUTION_MODES:
        raise exceptions.ConfigError(
            f"Unknown execution_mode {execution_mode!r}; expected one of "
            f"{VALID_EXECUTION_MODES}.",
            details={"execution_mode": execution_mode},
        )
    return normalized


def validate_domain_adapter(domain_adapter: str) -> str:
    """Validates and normalizes a domain adapter slug."""
    normalized = domain_adapter.strip().lower()
    if normalized not in VALID_DOMAIN_ADAPTERS:
        raise exceptions.ConfigError(
            f"Unknown domain_adapter {domain_adapter!r}; expected one of "
            f"{VALID_DOMAIN_ADAPTERS}.",
            details={"domain_adapter": domain_adapter},
        )
    return normalized


def estimate_run_budget(
    mode: str,
    *,
    max_rounds: int | None = None,
    enforce_side_swap: bool = True,
) -> dict[str, Any]:
    """Computes a deterministic call-budget preview for a hypothesis run.

    Args:
      mode: Operating mode (``"fast"``, ``"standard"``, or ``"deep"``).
      max_rounds: Optional round count override.
      enforce_side_swap: Whether pairwise ranking doubles calls for A/B + B/A.

    Returns:
      Dictionary detailing planned calls by stage and ceilings.
    """
    budget = get_mode_budget(mode)
    rounds = budget.max_rounds if max_rounds is None else max(1, int(max_rounds))
    swap_mult = 2 if enforce_side_swap else 1
    gen_calls = budget.initial_hypotheses
    ref_calls = budget.initial_hypotheses + max(0, rounds - 1) * (
        budget.evolutions_per_round
    )
    rank_calls = rounds * budget.matches_per_round * swap_mult
    evo_calls = max(0, rounds - 1) * budget.evolutions_per_round
    meta_calls = rounds
    contrastive_calls = 1
    overview_calls = 1
    planned = {
        "generation": gen_calls,
        "reflection": ref_calls,
        "ranking": rank_calls,
        "evolution": evo_calls,
        "meta_review": meta_calls,
        "contrastive_experiments": contrastive_calls,
        "research_overview": overview_calls,
    }
    raw_total = sum(planned.values())
    capped = min(raw_total, budget.hard_call_ceiling, HARD_CALL_CEILING)
    return {
        "mode": budget.mode,
        "max_rounds": rounds,
        "planned_calls_by_stage": planned,
        "estimated_total_calls": capped,
        "raw_total_calls": raw_total,
        "mode_expected_call_range": [
            budget.est_min_calls,
            budget.est_max_calls,
        ],
        "hard_call_ceiling": budget.hard_call_ceiling,
        "side_swap_enabled": enforce_side_swap,
    }
