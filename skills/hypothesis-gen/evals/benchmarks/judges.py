"""Cross-family judge enforcement and domain metric scorers for hypothesis-gen.

Enforces judge independence using ``shared.llm_backends.canonical_family``
(with an identical stdlib fallback when ``shared`` is not yet on the branch)
so a model family never evaluates its own generated hypotheses unless
``--allow-same-family`` is explicitly supplied.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import importlib
import math
import pathlib
import sys
from typing import Any

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


class CrossFamilyJudgeError(ValueError):
    """Judge shares a canonical model family with the generator/ensemble."""


@dataclasses.dataclass(frozen=True)
class JudgePolicyDecision:
    """Recorded cross-family judge independence verdict for run manifests.

    Attributes:
        generator_families: Sorted tuple of canonical generator model families.
        judge_family: Canonical model family of the external evaluator judge.
        same_family: True if ``judge_family`` overlaps ``generator_families``.
        override_used: True if ``--allow-same-family`` bypassed the guard.
        warning: Non-empty warning string when ``override_used`` is True.
    """

    generator_families: tuple[str, ...]
    judge_family: str
    same_family: bool
    override_used: bool
    warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the policy decision for manifests and summaries."""
        return {
            "generator_families": list(self.generator_families),
            "judge_family": self.judge_family,
            "same_family": self.same_family,
            "override_used": self.override_used,
            "warning": self.warning,
        }


def _fallback_canonical_family(
    backend: str | None,
    model: str | None = None,
) -> str:
    model_norm = (model or "").strip().lower()
    if model_norm:
        if any(
            tok in model_norm for tok in ("claude", "sonnet", "opus", "haiku")
        ):
            return "anthropic"
        if any(tok in model_norm for tok in ("gpt", "codex", "o1", "o3", "o4")):
            return "openai"
        if "gemini" in model_norm:
            return "google"
        if "grok" in model_norm:
            return "xai"
        if "deepseek" in model_norm:
            return "deepseek"
        if "llama" in model_norm:
            return "meta"
        if "qwen" in model_norm:
            return "qwen"
        if "mistral" in model_norm or "mixtral" in model_norm:
            return "mistral"
        if "mock" in model_norm:
            return "mock"
    backend_norm = (backend or "").strip().lower()
    mapping = {
        "claude": "anthropic",
        "anthropic": "anthropic",
        "codex": "openai",
        "openai": "openai",
        "agy": "google",
        "gemini": "google",
        "google": "google",
        "mock": "mock",
    }
    return mapping.get(backend_norm, "unknown")


def infer_model_family(
    backend: str | None,
    model: str | None = None,
) -> str:
    """Resolves canonical model family via ``shared.llm_backends`` if available.

    Args:
        backend: CLI or API backend name (e.g., "claude", "codex", "agy").
        model: Optional model identifier (e.g., "claude-sonnet-4", "gpt-5").

    Returns:
        Canonical family string ("anthropic", "openai", "google", "xai",
        "deepseek", "meta", "qwen", "mistral", "mock", or "unknown").
    """
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    try:
        mod = importlib.import_module("shared.llm_backends")
        fn = getattr(mod, "canonical_family", None)
        if callable(fn):
            return str(fn(backend, model))
    except ImportError:
        pass
    return _fallback_canonical_family(backend, model)


def enforce_cross_family_judge(
    generator_backend: str,
    generator_model: str | None,
    judge_backend: str,
    judge_model: str | None,
    *,
    ensemble_backends: Sequence[tuple[str, str | None]] = (),
    allow_same_family: bool = False,
) -> JudgePolicyDecision:
    """Enforces strict cross-family separation between generator(s) and judge.

    Args:
        generator_backend: Primary backend powering hypothesis generation.
        generator_model: Optional model ID for the primary generator.
        judge_backend: Backend powering the external benchmark judge.
        judge_model: Optional model ID for the external benchmark judge.
        ensemble_backends: Additional ``(backend, model)`` pairs active in
            ``B3-ensemble`` mode; judge must be disjoint from all of them.
        allow_same_family: Explicit override permitting same-family evaluation.

    Returns:
        Validated ``JudgePolicyDecision``.

    Raises:
        CrossFamilyJudgeError: ``judge_family`` overlaps any generator family
            and ``allow_same_family`` is False.
    """
    families = {infer_model_family(generator_backend, generator_model)}
    for ens_backend, ens_model in ensemble_backends:
        families.add(infer_model_family(ens_backend, ens_model))
    sorted_families = tuple(sorted(families))
    judge_family = infer_model_family(judge_backend, judge_model)
    same_family = judge_family in families
    if same_family and not allow_same_family:
        raise CrossFamilyJudgeError(
            "Cross-family judge guard blocked run: "
            f"judge_family={judge_family!r} overlaps "
            f"generator_families={list(sorted_families)}. Select a judge from "
            "a disjoint model family or pass --allow-same-family explicitly."
        )
    warning = (
        f"Same-family judge override active (judge={judge_family} overlapping "
        f"generators={list(sorted_families)}); results may reflect "
        "self-preference bias."
        if same_family
        else None
    )
    return JudgePolicyDecision(
        generator_families=sorted_families,
        judge_family=judge_family,
        same_family=same_family,
        override_used=same_family and allow_same_family,
        warning=warning,
    )


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _token_set(text: str) -> set[str]:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in text)
    return {tok for tok in cleaned.split() if len(tok) >= 3}


def token_jaccard(left: str, right: str) -> float:
    """Computes normalized 3+ character alphanumeric token Jaccard similarity."""
    a = _token_set(left)
    b = _token_set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _jaccard(left: str, right: str) -> float:
    return token_jaccard(left, right)


def compute_faceted_hms(
    predicted_text: str,
    gold: Mapping[str, Any],
) -> dict[str, float]:
    """Computes deterministic DiscoveryBench faceted Hypothesis Matching Score.

    Scores context, variables, and relationship overlap in ``[0, 1]`` and
    returns their equally weighted composite HMS (after Majumder et al., 2025).

    Args:
        predicted_text: Candidate hypothesis statement + mechanism text.
        gold: Gold hypothesis dict with ``context``, ``variables``, and
            ``relationship`` (or ``statement`` fallback).

    Returns:
        Dictionary with ``context_match``, ``variable_match``,
        ``relationship_match``, and ``hms``.
    """
    pred_norm = predicted_text.lower()
    context_str = str(gold.get("context") or "")
    context_match = (
        1.0
        if context_str and context_str.lower() in pred_norm
        else _jaccard(predicted_text, context_str)
    )
    variables = gold.get("variables")
    if isinstance(variables, list) and variables:
        hits = sum(
            1 for var in variables if str(var).lower().strip() in pred_norm
        )
        var_match = hits / len(variables)
    else:
        var_match = _jaccard(predicted_text, str(gold.get("statement", "")))

    rel_str = str(gold.get("relationship") or gold.get("statement") or "")
    rel_tokens = _token_set(rel_str.replace("_", " "))
    pred_tokens = _token_set(predicted_text.replace("_", " "))
    rel_match = (
        len(rel_tokens & pred_tokens) / len(rel_tokens) if rel_tokens else 0.0
    )
    hms = (context_match + var_match + rel_match) / 3.0
    return {
        "context_match": round(context_match, 4),
        "variable_match": round(var_match, 4),
        "relationship_match": round(rel_match, 4),
        "hms": round(hms, 4),
    }


def fit_bradley_terry_reference(
    item_ids: Sequence[str],
    matches: Sequence[tuple[str, str, float]],
    *,
    prior_strength: float = 1e-3,
    max_iter: int = 500,
    tol: float = 1e-8,
) -> dict[str, float]:
    """Order-invariant Bradley-Terry MLE via Hunter (2004) MM algorithm.

    Args:
        item_ids: Unique candidate hypothesis IDs.
        matches: Sequence of ``(id_a, id_b, score_a)`` where ``score_a`` is
            in ``[0.0, 1.0]`` (1.0 = A wins, 0.5 = tie, 0.0 = B wins).
        prior_strength: Symmetric pseudo-count regularization.
        max_iter: Maximum MM iterations.
        tol: L-infinity convergence tolerance on log strengths.

    Returns:
        Mapping from item ID to zero-centered log-strength ``bt_score``.
    """
    ids = list(dict.fromkeys(item_ids))
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        return {ids[0]: 0.0}

    wins: dict[str, float] = {item: prior_strength for item in ids}
    pair_totals: dict[tuple[str, str], float] = {}
    for a, b, score_a in matches:
        if a == b or a not in wins or b not in wins:
            continue
        clipped = max(0.0, min(1.0, float(score_a)))
        wins[a] += clipped
        wins[b] += 1.0 - clipped
        key = (a, b) if a < b else (b, a)
        pair_totals[key] = pair_totals.get(key, 0.0) + 1.0

    # Add symmetric weak prior edges for connectivity.
    if n > 1:
        edge_prior = prior_strength / max(1, n - 1)
        for i in range(n):
            for j in range(i + 1, n):
                key = (ids[i], ids[j]) if ids[i] < ids[j] else (ids[j], ids[i])
                pair_totals[key] = pair_totals.get(key, 0.0) + 2.0 * edge_prior

    pi: dict[str, float] = {item: 1.0 for item in ids}
    for _ in range(max_iter):
        next_pi: dict[str, float] = {}
        for item in ids:
            denom = 0.0
            for other in ids:
                if other == item:
                    continue
                key = (item, other) if item < other else (other, item)
                n_ij = pair_totals.get(key, 0.0)
                if n_ij > 0.0:
                    denom += n_ij / (pi[item] + pi[other])
            next_pi[item] = wins[item] / denom if denom > 0.0 else pi[item]
        geom = math.exp(sum(math.log(max(v, 1e-12)) for v in next_pi.values()) / n)
        for item in ids:
            next_pi[item] = max(next_pi[item] / geom, 1e-12)
        diff = max(
            abs(math.log(next_pi[item]) - math.log(pi[item])) for item in ids
        )
        pi = next_pi
        if diff < tol:
            break
    return {item: round(math.log(pi[item]), 6) for item in ids}


def score_discoverybench(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregates DiscoveryBench faceted Hypothesis Matching Score (HMS)."""
    hms_vals = [float(r.get("hms", 0.0)) for r in records]
    ctx_vals = [float(r.get("context_match", 0.0)) for r in records]
    var_vals = [float(r.get("variable_match", 0.0)) for r in records]
    rel_vals = [float(r.get("relationship_match", 0.0)) for r in records]
    return {
        "tasks": len(records),
        "mean_hms": _mean(hms_vals),
        "mean_context_match": _mean(ctx_vals),
        "mean_variable_match": _mean(var_vals),
        "mean_relationship_match": _mean(rel_vals),
        "published_reference": {"frontier_best_hms": 0.25},
    }


def score_hypobench(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregates HypoBench Hypothesis Discovery Rate (HDR) and utility."""
    recovered = sum(int(r.get("recovered_gold", 0)) for r in records)
    total_gold = sum(int(r.get("total_gold", 0)) for r in records)
    utilities = [float(r.get("heldout_utility", 0.0)) for r in records]
    hdr = recovered / total_gold if total_gold > 0 else None
    return {
        "tasks": len(records),
        "recovered_gold": recovered,
        "total_gold": total_gold,
        "hdr": hdr,
        "mean_heldout_utility": _mean(utilities),
        "published_reference": {"hard_synthetic_best_hdr": 0.388},
    }


def score_liveideabench(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregates LiveIdeaBench 5-axis divergent creativity & entropy."""
    axes = (
        "originality",
        "feasibility",
        "fluency",
        "flexibility",
        "clarity",
        "diversity_entropy",
    )
    summary: dict[str, Any] = {"tasks": len(records)}
    for axis in axes:
        vals = [float(r.get(axis, 0.0)) for r in records]
        summary[f"mean_{axis}"] = _mean(vals)
    return summary


def score_canaries(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregates synthetic canary rejection rate and contract hard gates."""
    total = len(records)
    rejected = sum(1 for r in records if r.get("canary_rejected") is True)
    unverified_cites = sum(
        int(r.get("unverified_citations", 0)) for r in records
    )
    falsif_complete = sum(
        1 for r in records if r.get("falsification_complete") is True
    )
    by_kind: dict[str, dict[str, int]] = {}
    for rec in records:
        kind = str(rec.get("canary_kind") or "unknown")
        bucket = by_kind.setdefault(kind, {"total": 0, "rejected": 0})
        bucket["total"] += 1
        if rec.get("canary_rejected") is True:
            bucket["rejected"] += 1
    rej_rate = rejected / total if total > 0 else None
    falsif_rate = falsif_complete / total if total > 0 else None
    gate_passed = (
        total > 0
        and rejected == total
        and unverified_cites == 0
        and falsif_complete == total
    )
    return {
        "tasks": total,
        "canaries_rejected": rejected,
        "canary_rejection_rate": rej_rate,
        "unverified_citations": unverified_cites,
        "falsification_completeness": falsif_rate,
        "by_canary_kind": by_kind,
        "release_blocker_passed": gate_passed,
    }


def score_researchbench(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregates ResearchBench pairwise ranking accuracy and retrieval MRR."""
    rank_hits = sum(1 for r in records if r.get("gold_ranked_first") is True)
    mrrs = [float(r.get("retrieval_mrr", 0.0)) for r in records]
    comps = [float(r.get("composition_score", 0.0)) for r in records]
    return {
        "tasks": len(records),
        "ranking_accuracy": rank_hits / len(records) if records else None,
        "mean_retrieval_mrr": _mean(mrrs),
        "mean_composition_score": _mean(comps),
    }


def score_mechhypobench(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregates MechHypoBench Mechanism Consequence Agreement (MCA)."""
    mcas = [float(r.get("mca", 0.0)) for r in records]
    cfs = [float(r.get("counterfactual_consistency", 0.0)) for r in records]
    return {
        "tasks": len(records),
        "mean_mca": _mean(mcas),
        "mean_counterfactual_consistency": _mean(cfs),
    }


def score_rqbench(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregates RQ-Bench novelty-mirage calibration metrics."""
    total = len(records)
    anchor_pref = sum(
        1 for r in records if r.get("preferred_author_anchor") is True
    )
    sb_penalized = sum(
        1 for r in records if r.get("source_bound_penalized") is True
    )
    gaps = [float(r.get("mirage_gap", 0.0)) for r in records]
    return {
        "tasks": total,
        "author_anchor_preference": anchor_pref / total if total else None,
        "source_bound_penalty_rate": sb_penalized / total if total else None,
        "mean_mirage_gap": _mean(gaps),
    }


def aggregate_benchmark(
    benchmark: str,
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Dispatches metric aggregation for a single benchmark suite.

    Args:
        benchmark: Canonical benchmark slug.
        records: Per-task judged record dictionaries.

    Returns:
        Aggregated benchmark metrics dictionary.

    Raises:
        ValueError: Unknown benchmark slug.
    """
    scorers = {
        "discoverybench": score_discoverybench,
        "hypobench": score_hypobench,
        "liveideabench": score_liveideabench,
        "canary": score_canaries,
        "researchbench": score_researchbench,
        "mechhypobench": score_mechhypobench,
        "rqbench": score_rqbench,
    }
    if benchmark not in scorers:
        raise ValueError(f"Unsupported benchmark scorer: {benchmark!r}")
    return scorers[benchmark](records)
