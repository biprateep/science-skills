"""Literature-grounded prompt builders and JSON output schemas.

Covers every stage of the hypothesis-gen pipeline:
- Generation: 4 modes (literature_exploration, self_play_debate,
  assumption_hops, meta_review_expansion) + 6 generalized co-scientist
  diversification lenses (SCAMPER, TRIZ, Morphological, Six Hats, Biomimicry,
  Reverse Assumptions).
- Reflection: 6-tier funnel including deep sub-assumption decomposition and
  POPPER-style sequential falsification checks.
- Ranking: Side-swapped pairwise scientific debate (single-turn & multi-turn).
- Evolution: 6 non-destructive operators preserving parent lineage.
- Meta-Review: Cross-round in-context feedback propagation.
- Contrastive Discriminating Experiments: Crucial tests separating top pairs.
- Research Overview: Structured synthesis of the ranked hypothesis portfolio.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import models

SYSTEM_PROMPT = (
    "You are a disciplined scientific hypothesis-generation worker.\n"
    "Hard rules:\n"
    "- Never fabricate citations; cite ONLY verified identifiers provided in "
    "the grounding corpus.\n"
    "- Every hypothesis must state a concrete causal/explanatory mechanism, "
    "explicit load-bearing sub-assumptions, and decisive POPPER-style "
    "falsification tests.\n"
    "- Emit ONLY valid JSON matching the requested schema."
)

GENERATION_MODE_GUIDANCE: dict[str, str] = {
    "literature_exploration": (
        "Synthesize cross-paper gaps, unresolved anomalies, and 1-hop/2-hop "
        "inspirations from the verified grounding corpus (ResearchAgent / "
        "SciMON style)."
    ),
    "self_play_debate": (
        "Simulate an internal scientific debate between an innovator and a "
        "skeptical methodologist, retaining only hypotheses that survive "
        "mechanistic cross-examination."
    ),
    "assumption_hops": (
        "Identify implicit load-bearing assumptions in prior work and perform "
        "explicit iterative assumption relaxations or inversions to derive "
        "testable mechanisms."
    ),
    "meta_review_expansion": (
        "Directly target the recurring weaknesses, missing directions, and "
        "under-explored clusters highlighted by prior-round Meta-Review."
    ),
}

STRATEGY_LENS_GUIDANCE: dict[str, str] = {
    "scamper": (
        "SCAMPER lens: systematically Substitute, Combine, Adapt, Modify, "
        "Put to another use, Eliminate, or Reverse a core component."
    ),
    "triz": (
        "TRIZ lens: formulate the governing physical/methodological "
        "contradiction and resolve it via separation in scale, time, or state."
    ),
    "morphological": (
        "Morphological Analysis lens: enumerate independent mechanistic axes "
        "and explore an untested high-value combination."
    ),
    "six_hats": (
        "Six Thinking Hats lens: separate empirical facts, critical risks, "
        "and generative reframings before committing to a mechanism."
    ),
    "biomimicry": (
        "Biomimicry / Cross-Domain Analogy lens: transfer a proven structural "
        "or regulatory mechanism from a distant scientific domain."
    ),
    "reverse_assumptions": (
        "Reverse Assumptions lens: negate a widely accepted premise in the "
        "field and derive the testable consequences if the opposite holds."
    ),
}

REFLECTION_TIER_GUIDANCE: dict[str, str] = {
    "initial_filter": (
        "Tier 1 (Initial Fast Filter): reject incoherent, off-goal, trivial, "
        "or clearly impossible ideas quickly."
    ),
    "full_literature_review": (
        "Tier 2 (Literature-Grounded Originality): check strictly against the "
        "retrieved corpus; flag already-published or source-bound claims "
        "(countering the RQ-Bench novelty mirage)."
    ),
    "deep_sub_assumption": (
        "Tier 3 (Deep Sub-Assumption Audit): decompose the hypothesis into "
        "atomic load-bearing assumptions and audit each independently."
    ),
    "simulation_falsification": (
        "Tier 4 (POPPER Falsification & Simulation): verify that each "
        "hypothesis defines decisive falsifying outcomes rather than "
        "confirmation checklists, and mentally simulate failure modes."
    ),
    "observation_check": (
        "Tier 5 (Empirical / Data Consistency): verify consistency with "
        "supplied dataset EDA statistics, residual patterns, and constraints."
    ),
    "recurrent_meta_review": (
        "Tier 6 (Meta-Review Alignment): audit whether recurring pitfalls from "
        "previous rounds have been resolved."
    ),
}

EVOLUTION_OPERATOR_GUIDANCE: dict[str, str] = {
    "grounding_enhancement": (
        "Strengthen empirical and literature grounding using verified corpus "
        "entries and quantitative observables without altering core identity."
    ),
    "coherence_feasibility_repair": (
        "Repair refuted or weak load-bearing sub-assumptions and tighten "
        "experimental feasibility identified in Reflection."
    ),
    "inspiration": (
        "Draw out-of-distribution structural inspiration from top-ranked "
        "hypotheses in other clusters to open a sharper mechanism."
    ),
    "combination": (
        "Combine complementary mechanisms from two parent hypotheses into a "
        "unified child hypothesis with stronger explanatory power."
    ),
    "simplification": (
        "Apply Occam's razor: remove unnecessary auxiliary assumptions while "
        "preserving falsifiable predictions."
    ),
    "out_of_the_box": (
        "Diverge deliberately away from crowded clusters to propose an "
        "unexplored high-surprise mechanism."
    ),
}


def _compact_json(payload: Any, max_chars: int = 3500) -> str:
    """Serializes context concisely for prompt injection."""
    rendered = json.dumps(models.to_jsonable(payload), ensure_ascii=False)
    if len(rendered) > max_chars:
        return f"{rendered[:max_chars]}... [truncated]"
    return rendered


def build_generation_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    generation_mode: str,
    strategy_lens: str | None = None,
    grounding_summary: Mapping[str, Any] | None = None,
    meta_review: Mapping[str, Any] | None = None,
    existing_titles: Sequence[str] = (),
) -> dict[str, Any]:
    """Builds an immutable Generation stage packet."""
    mode_desc = GENERATION_MODE_GUIDANCE.get(
        generation_mode, GENERATION_MODE_GUIDANCE["literature_exploration"]
    )
    lens_desc = (
        STRATEGY_LENS_GUIDANCE.get(strategy_lens, "")
        if strategy_lens
        else "No extra lens."
    )
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        f"Domain Adapter: {plan.domain_adapter}\n"
        f"Constraints: {_compact_json(plan.constraints, 800)}\n"
        f"Evaluation Criteria: {_compact_json(plan.evaluation_criteria, 800)}\n"
        f"Cutoff Date: {plan.cutoff_date or 'none'}\n\n"
        f"Generation Mode ({generation_mode}): {mode_desc}\n"
        f"Diversification Lens ({strategy_lens or 'none'}): {lens_desc}\n\n"
        f"Verified Grounding Corpus & Data Summary:\n"
        f"{_compact_json(grounding_summary or {}, 2500)}\n\n"
        f"Prior Meta-Review Feedback:\n"
        f"{_compact_json(meta_review or {}, 1200)}\n\n"
        f"Existing Hypothesis Titles (avoid near-duplicates):\n"
        f"{_compact_json(list(existing_titles)[:25], 1000)}\n\n"
        "Return JSON: {\"hypotheses\": [{\"title\", \"statement\", "
        "\"mechanism\", \"novelty_claim\", \"generation_mode\", "
        "\"strategy_lens\", \"sub_assumptions\": [{\"assumption_id\", "
        "\"text\", \"load_bearing\"}], \"falsification_tests\": "
        "[{\"test_id\", \"prediction\", \"falsifying_outcome\", "
        "\"experimental_protocol\", \"measurable_metric\"}], "
        "\"citations\": [{\"identifier\", \"title\", \"year\", "
        "\"verified_via_cite_check\"}]}]}"
    )
    return {
        "packet_id": packet_id,
        "stage": "generation",
        "role": f"generator:{generation_mode}",
        "round_index": round_index,
        "compute_tier": "frontier",
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {
            "generation_mode": generation_mode,
            "strategy_lens": strategy_lens,
        },
    }


def build_reflection_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    card: models.HypothesisCard,
    tiers: Sequence[str],
    grounding_summary: Mapping[str, Any] | None = None,
    meta_review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Builds a cross-family 6-tier Reflection + POPPER falsification packet."""
    tier_text = "\n".join(
        f"- {REFLECTION_TIER_GUIDANCE.get(tier, tier)}" for tier in tiers
    )
    compute_tier = (
        "fast"
        if len(tiers) == 1 and tiers[0] == "initial_filter"
        else "frontier"
    )
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        f"Candidate Hypothesis ({card.hypothesis_id}):\n"
        f"{_compact_json(card, 2500)}\n\n"
        f"Reflection Funnel Tiers to Execute:\n{tier_text}\n\n"
        f"Verified Grounding Corpus & Data Summary:\n"
        f"{_compact_json(grounding_summary or {}, 2000)}\n\n"
        f"Prior Meta-Review Directives:\n"
        f"{_compact_json(meta_review or {}, 1000)}\n\n"
        "Be strictly skeptical: flag already_published_flag=true if the idea "
        "merely restates retrieved prior art, and fatally_flawed_flag=true if "
        "a load-bearing assumption is contradicted.\n"
        "Return JSON: {\"hypothesis_id\", \"tier\", \"verdict\" "
        "(\"PASS\"|\"REVISE\"|\"REJECT\"), \"novelty_grounded\", "
        "\"already_published_flag\", \"fatally_flawed_flag\", "
        "\"sub_assumption_results\": [{\"assumption_id\", \"status\", "
        "\"verification_note\"}], \"falsification_critique\", "
        "\"improvement_suggestions\": [...], \"summary\"}"
    )
    return {
        "packet_id": packet_id,
        "stage": "reflection",
        "role": "reflection_critic",
        "round_index": round_index,
        "compute_tier": compute_tier,
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {
            "hypothesis_id": card.hypothesis_id,
            "tier": tiers[-1] if tiers else "deep_sub_assumption",
            "tiers": list(tiers),
            "exclude_family": card.generator_family,
        },
    }


def build_ranking_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    match_spec: Mapping[str, Any],
    card_a: models.HypothesisCard,
    card_b: models.HypothesisCard,
    grounding_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Builds one directional pairwise scientific debate packet (A vs B)."""
    multi_turn = bool(match_spec.get("multi_turn", False))
    debate_mode = (
        "Conduct a 2-turn scientific debate (advocate A vs advocate B, then "
        "rebuttal on falsifiability and empirical grounding) before judging."
        if multi_turn
        else "Conduct a concise single-turn scientific comparison."
    )
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        f"Evaluation Criteria: {_compact_json(plan.evaluation_criteria, 800)}\n"
        f"Debate Protocol: {debate_mode}\n"
        "Judge strictly on grounded novelty, mechanistic rigor, "
        "assumption resilience, and decisive POPPER falsifiability. "
        "Do NOT prefer longer prose or unverified jargon.\n\n"
        f"Hypothesis A ({card_a.hypothesis_id}):\n"
        f"{_compact_json(card_a, 1800)}\n\n"
        f"Hypothesis B ({card_b.hypothesis_id}):\n"
        f"{_compact_json(card_b, 1800)}\n\n"
        f"Grounding Context:\n{_compact_json(grounding_summary or {}, 1200)}\n\n"
        "Return JSON: {\"match_id\", \"pair_key\", \"hypothesis_a_id\", "
        "\"hypothesis_b_id\", \"winner\" (\"A\"|\"B\"|\"TIE\"), "
        "\"rationale\", \"criteria_scores\"}"
    )
    return {
        "packet_id": packet_id,
        "stage": "ranking",
        "role": "tournament_judge",
        "round_index": round_index,
        "compute_tier": str(match_spec.get("compute_tier") or "frontier"),
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {
            "match_id": match_spec["match_id"],
            "pair_key": match_spec["pair_key"],
            "order_direction": match_spec.get("order_direction", "AB"),
            "hypothesis_a_id": card_a.hypothesis_id,
            "hypothesis_b_id": card_b.hypothesis_id,
            "multi_turn": multi_turn,
            "assigned_judge_family": match_spec.get("assigned_judge_family"),
            "exclude_family": card_a.generator_family,
        },
    }


def build_evolution_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    operator: str,
    parent_cards: Sequence[models.HypothesisCard],
    reflections: Sequence[Mapping[str, Any]] = (),
    meta_review: Mapping[str, Any] | None = None,
    grounding_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Builds a non-destructive Evolution operator packet."""
    op_desc = EVOLUTION_OPERATOR_GUIDANCE.get(
        operator, EVOLUTION_OPERATOR_GUIDANCE["grounding_enhancement"]
    )
    parent_ids = [card.hypothesis_id for card in parent_cards]
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        f"Evolution Operator ({operator}): {op_desc}\n"
        "Non-destructive rule: produce a NEW child hypothesis that preserves "
        f"parent_ids={parent_ids}; parents remain intact in the tournament.\n\n"
        f"Parent Hypothesis Card(s):\n{_compact_json(parent_cards, 2400)}\n\n"
        f"Recent Reflection Critiques:\n{_compact_json(reflections, 1200)}\n\n"
        f"Meta-Review Directives:\n{_compact_json(meta_review or {}, 1000)}\n\n"
        f"Grounding Corpus:\n{_compact_json(grounding_summary or {}, 1200)}\n\n"
        "Return JSON: {\"hypotheses\": [{\"title\", \"statement\", "
        "\"mechanism\", \"novelty_claim\", \"generation_mode\": \"evolution\", "
        f"\"operator\": \"{operator}\", \"parent_ids\": {json.dumps(parent_ids)}, "
        "\"sub_assumptions\": [...], \"falsification_tests\": [...], "
        "\"citations\": [...]}]}"
    )
    return {
        "packet_id": packet_id,
        "stage": "evolution",
        "role": f"evolution:{operator}",
        "round_index": round_index,
        "compute_tier": "frontier",
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {
            "operator": operator,
            "parent_ids": parent_ids,
        },
    }


def build_meta_review_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    reflections: Sequence[Mapping[str, Any]],
    matches: Sequence[Mapping[str, Any]],
    proximity_graph: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Builds a Meta-Review in-context feedback propagation packet."""
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        f"Round {round_index} Reflection Reports:\n"
        f"{_compact_json(list(reflections)[-20:], 2400)}\n\n"
        f"Recent Tournament Rationales:\n"
        f"{_compact_json(list(matches)[-20:], 1800)}\n\n"
        f"Proximity & Diversity Summary:\n"
        f"{_compact_json(proximity_graph or {}, 1200)}\n\n"
        "Synthesize recurring strengths, recurring weaknesses, missing "
        "directions, and concrete prompt directives for next-round Generation "
        "and Reflection.\n"
        "Return JSON: {\"recurring_strengths\": [...], "
        "\"recurring_weaknesses\": [...], \"missing_directions\": [...], "
        "\"generation_directives\": [...], \"reflection_directives\": [...], "
        "\"summary\"}"
    )
    return {
        "packet_id": packet_id,
        "stage": "meta_review",
        "role": "meta_reviewer",
        "round_index": round_index,
        "compute_tier": "frontier",
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {"round_index": round_index},
    }


def build_contrastive_experiment_packet(
    *,
    packet_id: str,
    round_index: int,
    plan: models.PlanConfig,
    card_a: models.HypothesisCard,
    card_b: models.HypothesisCard,
) -> dict[str, Any]:
    """Builds a Contrastive Discriminating Experiment designer packet."""
    user_prompt = (
        f"Research Goal:\n{plan.research_goal}\n\n"
        "Design a decisive crucial experiment that cleanly SEPARATES "
        f"{card_a.hypothesis_id} from {card_b.hypothesis_id} (Contrastive "
        "Discovery: maximize divergence between their observable predictions).\n\n"
        f"Hypothesis A ({card_a.hypothesis_id}):\n"
        f"{_compact_json(card_a, 1800)}\n\n"
        f"Hypothesis B ({card_b.hypothesis_id}):\n"
        f"{_compact_json(card_b, 1800)}\n\n"
        "Return JSON: {\"discriminating_experiments\": [{\"experiment_id\", "
        "\"hypothesis_a_id\", \"hypothesis_b_id\", "
        "\"distinguishing_prediction_a\", \"distinguishing_prediction_b\", "
        "\"protocol\", \"decision_rule\"}]}"
    )
    return {
        "packet_id": packet_id,
        "stage": "contrastive_experiments",
        "role": "contrastive_designer",
        "round_index": round_index,
        "compute_tier": "frontier",
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": user_prompt,
        "metadata": {
            "hypothesis_a_id": card_a.hypothesis_id,
            "hypothesis_b_id": card_b.hypothesis_id,
        },
    }


def list_all_operators_and_lenses() -> dict[str, tuple[str, ...]]:
    """Returns canonical tuples of modes, lenses, tiers, and operators."""
    return {
        "generation_modes": config.GENERATION_MODES,
        "strategy_lenses": config.STRATEGY_LENSES,
        "reflection_tiers": config.REFLECTION_TIERS,
        "evolution_operators": config.EVOLUTION_OPERATORS,
    }
