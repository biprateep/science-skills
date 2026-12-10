# ---
# jupyter:
#   jupytext:
#     formats: py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
# ---

# %%
"""Pure-Python evaluation metrics for Track A and Track B citation benchmarks.

Implements binary classification metrics with Wilson 95% confidence intervals,
Matthews Correlation Coefficient (MCC), HALLMARK tier-weighted F1, per-category
and per-tier confusion matrices, Track B passage retrieval metrics, official
`allenai/scifact-evaluator` abstract and sentence metrics, 3-way entailment and
binary citation-error detection metrics, and grounding hygiene diagnostics.
"""

from collections.abc import Mapping, Sequence
import math
from typing import Any

# %%
WILSON_Z_95: float = 1.959963984540054
DEFAULT_TIER_WEIGHTS: dict[int, float] = {1: 1.0, 2: 2.0, 3: 3.0}
DEFAULT_MAX_ABSTRACT_SENTS: int = 3
CANONICAL_3WAY_LABELS: tuple[str, ...] = (
    "SUPPORTS",
    "CONTRADICTS",
    "UNSUPPORTED",
)
RAW_5WAY_VERDICTS: tuple[str, ...] = (
    "SUPPORTS",
    "PARTIAL",
    "UNSUPPORTED",
    "CONTRADICTS",
    "UNVERIFIABLE",
    "UNRECORDED",
)

_SCIFACT_LABEL_MAP: dict[str, str] = {
    "SUPPORT": "SUPPORTS",
    "SUPPORTS": "SUPPORTS",
    "SUPPORTED": "SUPPORTS",
    "CONTRADICT": "CONTRADICTS",
    "CONTRADICTS": "CONTRADICTS",
    "CONTRADICTED": "CONTRADICTS",
    "REFUTE": "CONTRADICTS",
    "REFUTES": "CONTRADICTS",
    "NEI": "UNSUPPORTED",
    "NOT_ENOUGH_INFO": "UNSUPPORTED",
    "NEUTRAL": "UNSUPPORTED",
    "UNSUPPORTED": "UNSUPPORTED",
    "PARTIAL": "UNSUPPORTED",
}


# %%
def safe_div(numerator: float, denominator: float) -> float:
    """Return `numerator / denominator`, or `0.0` when `denominator == 0`."""
    if denominator == 0:
        return 0.0
    return float(numerator) / float(denominator)


def harmonic_mean(precision: float, recall: float) -> float:
    """Return the F1 harmonic mean of precision and recall."""
    return safe_div(2.0 * precision * recall, precision + recall)


def wilson_ci(
    successes: int,
    total: int,
    *,
    z_score: float = WILSON_Z_95,
) -> tuple[float, float]:
    """Compute the Wilson score confidence interval for a binomial proportion.

    Args:
        successes: Non-negative count of successes (`0 <= successes <= total`).
        total: Non-negative trial count. When `total == 0`, returns
            `(0.0, 0.0)`.
        z_score: Normal quantile (defaults to `1.959963984540054` for 95% CI).

    Returns:
        Tuple `(lower, upper)` clamped to `[0.0, 1.0]`.
    """
    if total < 0 or successes < 0 or successes > total:
        raise ValueError(f"Invalid binomial counts: {successes=}, {total=}")
    if total == 0:
        return (0.0, 0.0)
    prop = successes / total
    z_sq = z_score * z_score
    denom = 1.0 + z_sq / total
    center = (prop + z_sq / (2.0 * total)) / denom
    radicand = (prop * (1.0 - prop) / total) + (z_sq / (4.0 * total * total))
    margin = (z_score * math.sqrt(max(0.0, radicand))) / denom
    lower = 0.0 if successes == 0 else max(0.0, center - margin)
    upper = 1.0 if successes == total else min(1.0, center + margin)
    return (lower, upper)


def matthews_corrcoef(
    true_pos: int,
    false_pos: int,
    true_neg: int,
    false_neg: int,
) -> float:
    """Compute Matthews Correlation Coefficient (MCC) in `[-1.0, 1.0]`.

    Returns `0.0` if any marginal sum is zero.

    Args:
        true_pos: True positive count.
        false_pos: False positive count.
        true_neg: True negative count.
        false_neg: False negative count.

    Returns:
        Matthews Correlation Coefficient as a float.
    """
    denom_sq = (
        (true_pos + false_pos)
        * (true_pos + false_neg)
        * (true_neg + false_pos)
        * (true_neg + false_neg)
    )
    if denom_sq <= 0:
        return 0.0
    numerator = (true_pos * true_neg) - (false_pos * false_neg)
    return float(numerator) / math.sqrt(float(denom_sq))


def compute_latency_summary(
    latencies_ms: Sequence[float],
) -> dict[str, float]:
    """Compute summary latency statistics in milliseconds.

    Args:
        latencies_ms: Sequence of per-item latency measurements in ms.

    Returns:
        Dictionary with `mean_ms`, `p50_ms`, `p95_ms`, `max_ms`, and `count`.
    """
    if not latencies_ms:
        return {
            "count": 0.0,
            "mean_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "max_ms": 0.0,
        }
    ordered = sorted(float(val) for val in latencies_ms)
    count = len(ordered)

    def _percentile(fraction: float) -> float:
        if count == 1:
            return ordered[0]
        rank = fraction * (count - 1)
        low = math.floor(rank)
        high = math.ceil(rank)
        if low == high:
            return ordered[low]
        weight = rank - low
        return ordered[low] * (1.0 - weight) + ordered[high] * weight

    return {
        "count": float(count),
        "mean_ms": sum(ordered) / count,
        "p50_ms": _percentile(0.50),
        "p95_ms": _percentile(0.95),
        "max_ms": ordered[-1],
    }


# %%
def compute_binary_metrics(
    pairs: Sequence[tuple[bool, bool | None]],
) -> dict[str, Any]:
    """Compute binary classification metrics with abstention (`None`) support.

    Predictions of `None` represent `UNRESOLVED` / abstentions and are excluded
    from decided Precision/Recall/F1/FPR/MCC while counted explicitly in
    `unresolved_rate`, `recall_all_items`, and `f1_all_items`.

    Args:
        pairs: Sequence of `(gold_positive, pred_positive)` tuples where
            `pred_positive is None` indicates an abstention (`UNRESOLVED`).

    Returns:
        Dictionary containing confusion counts (`tp`, `fp`, `tn`, `fn`,
        `unresolved`), coverage counts, `unresolved_rate`, decided
        `precision`/`recall`/`f1`/`fpr`/`accuracy`/`mcc`, Wilson 95% CI
        `fpr_ci_95`, and all-items `recall_all_items`/`f1_all_items`.
    """
    true_pos = 0
    false_pos = 0
    true_neg = 0
    false_neg = 0
    unresolved_pos = 0
    unresolved_neg = 0

    for gold_pos, pred_pos in pairs:
        if pred_pos is None:
            if gold_pos:
                unresolved_pos += 1
            else:
                unresolved_neg += 1
            continue
        if gold_pos and pred_pos:
            true_pos += 1
        elif not gold_pos and pred_pos:
            false_pos += 1
        elif not gold_pos and not pred_pos:
            true_neg += 1
        else:
            false_neg += 1

    unresolved = unresolved_pos + unresolved_neg
    n_decided = true_pos + false_pos + true_neg + false_neg
    n_total = n_decided + unresolved
    n_pos_total = true_pos + false_neg + unresolved_pos
    n_neg_total = true_neg + false_pos + unresolved_neg

    precision = safe_div(true_pos, true_pos + false_pos)
    recall = safe_div(true_pos, true_pos + false_neg)
    recall_all = safe_div(true_pos, n_pos_total)
    f1_decided = harmonic_mean(precision, recall)
    f1_all = harmonic_mean(precision, recall_all)
    fpr = safe_div(false_pos, false_pos + true_neg)
    fpr_low, fpr_high = wilson_ci(false_pos, false_pos + true_neg)
    accuracy = safe_div(true_pos + true_neg, n_decided)
    mcc = matthews_corrcoef(true_pos, false_pos, true_neg, false_neg)

    return {
        "n_total": n_total,
        "n_decided": n_decided,
        "n_positive_total": n_pos_total,
        "n_negative_total": n_neg_total,
        "tp": true_pos,
        "fp": false_pos,
        "tn": true_neg,
        "fn": false_neg,
        "unresolved": unresolved,
        "unresolved_on_positive": unresolved_pos,
        "unresolved_on_negative": unresolved_neg,
        "unresolved_rate": safe_div(unresolved, n_total),
        "precision": precision,
        "recall": recall,
        "recall_all_items": recall_all,
        "f1": f1_decided,
        "f1_all_items": f1_all,
        "fpr": fpr,
        "fpr_ci_95": [fpr_low, fpr_high],
        "accuracy": accuracy,
        "mcc": mcc,
    }


def compute_tier_weighted_f1(
    items: Sequence[Mapping[str, Any]],
    *,
    pred_key: str = "pred_positive",
    tier_weights: Mapping[int, float] | None = None,
) -> float | None:
    """Compute HALLMARK tier-weighted F1 across difficulty tiers 1/2/3.

    When negative (`VALID`) items carry `tier=None` (standard HALLMARK v1.2),
    computes each tier's F1 from the global decided precision `P` and tier
    decided recall `R_t`: `F1_t = 2 * P * R_t / (P + R_t)`, then returns the
    weighted average across present tiers using weights `{1: 1, 2: 2, 3: 3}`.
    When negative items also carry explicit tiers, computes per-tier precision
    and recall directly.

    Args:
        items: Sequence of Track A item result mappings containing
            `is_hallucinated`, `tier`, and `pred_key`.
        pred_key: Key holding predicted boolean (`True`/`False`) or `None`
            (`UNRESOLVED`).
        tier_weights: Optional mapping of integer tier to weight; defaults to
            `{1: 1.0, 2: 2.0, 3: 3.0}`.

    Returns:
        Weighted F1 in `[0.0, 1.0]`, or `None` if no items carry an integer
        tier.
    """
    weights = (
        dict(tier_weights)
        if tier_weights is not None
        else dict(DEFAULT_TIER_WEIGHTS)
    )
    tiered_items = [item for item in items if item.get("tier") is not None]
    if not tiered_items:
        return None

    overall = compute_binary_metrics(
        [(bool(item["is_hallucinated"]), item.get(pred_key)) for item in items]
    )
    global_precision = float(overall["precision"])
    neg_has_tiers = any(
        (not bool(item["is_hallucinated"])) and item.get("tier") is not None
        for item in items
    )

    tiers_present = sorted({int(item["tier"]) for item in tiered_items})
    weighted_sum = 0.0
    total_weight = 0.0
    for tier in tiers_present:
        tier_slice = [item for item in items if item.get("tier") == tier]
        tier_bin = compute_binary_metrics(
            [
                (bool(item["is_hallucinated"]), item.get(pred_key))
                for item in tier_slice
            ]
        )
        if tier_bin["n_positive_total"] == 0:
            continue
        weight = weights.get(tier, float(tier))
        if neg_has_tiers:
            tier_f1 = float(tier_bin["f1"])
        else:
            tier_f1 = harmonic_mean(global_precision, float(tier_bin["recall"]))
        weighted_sum += weight * tier_f1
        total_weight += weight
    if total_weight == 0.0:
        return None
    return weighted_sum / total_weight


def _compute_subtest_breakdown(
    items: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute per-subtest accuracy for HALLMARK atomic subtests."""
    counts: dict[str, list[int]] = {}
    for item in items:
        gold_sub = item.get("subtests_gold") or item.get("subtests")
        pred_sub = item.get("subtests_pred")
        if not isinstance(gold_sub, Mapping) or not isinstance(
            pred_sub, Mapping
        ):
            continue
        for name, gold_val in gold_sub.items():
            if gold_val is None:
                continue
            pred_val = pred_sub.get(name)
            if pred_val is None:
                continue
            bucket = counts.setdefault(str(name), [0, 0])
            bucket[0] += 1
            if bool(pred_val) == bool(gold_val):
                bucket[1] += 1
    return {
        name: {
            "n_compared": total,
            "n_correct": correct,
            "accuracy": safe_div(correct, total),
        }
        for name, (total, correct) in sorted(counts.items())
    }


def compute_track_a_metrics(
    items: Sequence[Mapping[str, Any]],
    *,
    pred_key: str = "pred_positive",
    tier_weights: Mapping[int, float] | None = None,
) -> dict[str, Any]:
    """Compute complete Track A metrics, breakdowns, and confusion matrices.

    Args:
        items: Sequence of per-item dictionaries containing `is_hallucinated`,
            `category`, `tier`, and `pred_key` (`True` = flagged hallucinated,
            `False` = valid, `None` = `UNRESOLVED`). Optional `subtests_gold`
            and `subtests_pred` mappings enable atomic subtest scoring.
        pred_key: Dictionary key for the boolean-or-None prediction.
        tier_weights: Optional tier weight mapping for `tier_weighted_f1`.

    Returns:
        Dictionary containing headline binary metrics, `tier_weighted_f1`,
        `by_category`, `by_tier`, and `by_subtest`.
    """
    overall = compute_binary_metrics(
        [(bool(item["is_hallucinated"]), item.get(pred_key)) for item in items]
    )
    overall["tier_weighted_f1"] = compute_tier_weighted_f1(
        items, pred_key=pred_key, tier_weights=tier_weights
    )

    by_category_groups: dict[str, list[Mapping[str, Any]]] = {}
    by_tier_groups: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        cat = str(item.get("category") or "unknown")
        by_category_groups.setdefault(cat, []).append(item)
        raw_tier = item.get("tier")
        tier_key = str(raw_tier) if raw_tier is not None else "none"
        by_tier_groups.setdefault(tier_key, []).append(item)

    by_category: dict[str, dict[str, Any]] = {}
    for cat in sorted(by_category_groups):
        group = by_category_groups[cat]
        by_category[cat] = compute_binary_metrics(
            [
                (bool(item["is_hallucinated"]), item.get(pred_key))
                for item in group
            ]
        )

    global_precision = float(overall["precision"])
    by_tier: dict[str, dict[str, Any]] = {}
    for tier_key in sorted(by_tier_groups):
        group = by_tier_groups[tier_key]
        metrics_t = compute_binary_metrics(
            [
                (bool(item["is_hallucinated"]), item.get(pred_key))
                for item in group
            ]
        )
        if tier_key != "none" and metrics_t["n_negative_total"] == 0:
            metrics_t["f1_with_global_precision"] = harmonic_mean(
                global_precision, float(metrics_t["recall"])
            )
        by_tier[tier_key] = metrics_t

    overall["by_category"] = by_category
    overall["by_tier"] = by_tier
    overall["by_subtest"] = _compute_subtest_breakdown(items)
    return overall


# %%
def compute_retrieval_metrics(
    items: Sequence[Mapping[str, Any]],
    *,
    cutoffs: Sequence[int] = (1, 2, 3, 6),
) -> dict[str, Any]:
    """Compute Track B Stage B1 deterministic retrieval and grounding metrics.

    Evaluates evidence-bearing pairs (`gold_rationales` non-empty and, if
    present, `gold_label in {"SUPPORTS", "CONTRADICTS"}`). For each cutoff `k`,
    takes the union of gold sentence indices covered by the top `k` retrieved
    passages (`retrieved_by_rank[:k]`) and computes:
    - `rationale_sentence_recall@k` (best rationale-set fraction recovered)
    - `rationale_set_containment@k` (1 if any full gold rationale set is
      contained in the top-`k` retrieved sentences)
    - `rationale_sentence_precision@k` (fraction of top-`k` sentences belonging
      to any gold rationale)
    - `rationale_sentence_f1@k` (harmonic mean of macro precision@k and
      recall@k)
    Plus Mean Reciprocal Rank (`mrr`) of the first retrieved passage hitting
    any gold sentence, and optional coordinate-tag / splitter hygiene rates.

    Args:
        items: Sequence of per-pair retrieval records containing
            `gold_rationales` (sequence of sentence-index sequences) and
            `retrieved_by_rank` (ordered passages, each a sequence of mapped
            gold sentence indices). Optional fields: `gold_label`,
            `tag_roundtrip_ok`, `splitter_exact_alignment`,
            `full_text_untruncated`.
        cutoffs: Positive integer retrieval rank cutoffs (default `(1,2,3,6)`).

    Returns:
        Dictionary with flat `@k` metric keys, `by_k`, `mrr`,
        `n_evidence_pairs`, `n_total_pairs`, and optional hygiene aggregates.
    """
    evidence_items: list[Mapping[str, Any]] = []
    for item in items:
        raw_label = item.get("gold_label")
        if raw_label is not None:
            norm = _SCIFACT_LABEL_MAP.get(
                str(raw_label).strip().upper(), str(raw_label).strip().upper()
            )
            if norm not in {"SUPPORTS", "CONTRADICTS"}:
                continue
        rationales = [
            frozenset(int(s) for s in rat)
            for rat in (item.get("gold_rationales") or ())
            if rat
        ]
        if rationales:
            evidence_items.append(item)

    n_ev = len(evidence_items)
    result: dict[str, Any] = {
        "n_total_pairs": len(items),
        "n_evidence_pairs": n_ev,
    }
    by_k: dict[str, dict[str, float]] = {}
    sorted_cutoffs = sorted({int(k) for k in cutoffs if int(k) > 0})

    for cutoff in sorted_cutoffs:
        recall_sum = 0.0
        containment_sum = 0.0
        precision_sum = 0.0
        for item in evidence_items:
            gold_sets = [
                frozenset(int(s) for s in rat)
                for rat in (item.get("gold_rationales") or ())
                if rat
            ]
            gold_union: set[int] = set()
            for gset in gold_sets:
                gold_union.update(gset)

            ranked = item.get("retrieved_by_rank") or ()
            retrieved_sents: set[int] = set()
            for passage_sents in ranked[:cutoff]:
                for sent_idx in passage_sents:
                    retrieved_sents.add(int(sent_idx))

            best_recall = max(
                safe_div(len(retrieved_sents & gset), len(gset))
                for gset in gold_sets
            )
            contained = (
                1.0
                if any(gset.issubset(retrieved_sents) for gset in gold_sets)
                else 0.0
            )
            prec = safe_div(
                len(retrieved_sents & gold_union), len(retrieved_sents)
            )
            recall_sum += best_recall
            containment_sum += contained
            precision_sum += prec

        mean_recall = safe_div(recall_sum, n_ev)
        mean_containment = safe_div(containment_sum, n_ev)
        mean_precision = safe_div(precision_sum, n_ev)
        mean_f1 = harmonic_mean(mean_precision, mean_recall)

        by_k[str(cutoff)] = {
            "rationale_sentence_recall": mean_recall,
            "rationale_set_containment": mean_containment,
            "rationale_sentence_precision": mean_precision,
            "rationale_sentence_f1": mean_f1,
        }
        result[f"rationale_sentence_recall@{cutoff}"] = mean_recall
        result[f"rationale_set_containment@{cutoff}"] = mean_containment
        result[f"rationale_sentence_precision@{cutoff}"] = mean_precision
        result[f"rationale_sentence_f1@{cutoff}"] = mean_f1

    mrr_sum = 0.0
    for item in evidence_items:
        gold_union = set()
        for rat in item.get("gold_rationales") or ():
            for sent_idx in rat:
                gold_union.add(int(sent_idx))
        ranked = item.get("retrieved_by_rank") or ()
        reciprocal = 0.0
        for rank_idx, passage_sents in enumerate(ranked, start=1):
            if any(int(s) in gold_union for s in passage_sents):
                reciprocal = 1.0 / rank_idx
                break
        mrr_sum += reciprocal

    result["mrr"] = safe_div(mrr_sum, n_ev)
    result["by_k"] = by_k

    tag_checks = [
        bool(item["tag_roundtrip_ok"])
        for item in items
        if "tag_roundtrip_ok" in item and item["tag_roundtrip_ok"] is not None
    ]
    if tag_checks:
        result["tag_roundtrip_accuracy"] = safe_div(
            sum(1 for ok in tag_checks if ok), len(tag_checks)
        )
    alignments = [
        float(item["splitter_exact_alignment"])
        for item in items
        if item.get("splitter_exact_alignment") is not None
    ]
    if alignments:
        result["splitter_exact_alignment_rate"] = safe_div(
            sum(alignments), len(alignments)
        )
    untruncated = [
        bool(item["full_text_untruncated"])
        for item in items
        if item.get("full_text_untruncated") is not None
    ]
    if untruncated:
        result["full_text_untruncated_rate"] = safe_div(
            sum(1 for ok in untruncated if ok), len(untruncated)
        )
    return result


# %%
def _normalize_scifact_verdict(label: str | None) -> str | None:
    """Normalize a SciFact or cite-check verdict for SciFact evaluator rules."""
    if label is None:
        return None
    cleaned = label.strip().upper().replace(" ", "_")
    if not cleaned or cleaned in {"UNVERIFIABLE", "UNRECORDED"}:
        return None
    return _SCIFACT_LABEL_MAP.get(cleaned)


def _prf_dict(correct: int, predicted: int, gold: int) -> dict[str, Any]:
    """Build a standard SciFact `{precision, recall, f1, counts}` dict."""
    precision = safe_div(correct, predicted)
    recall = safe_div(correct, gold)
    return {
        "precision": precision,
        "recall": recall,
        "f1": harmonic_mean(precision, recall),
        "correct": correct,
        "predicted": predicted,
        "gold": gold,
    }


def compute_scifact_metrics(
    items: Sequence[Mapping[str, Any]],
    *,
    max_abstract_sents: int = DEFAULT_MAX_ABSTRACT_SENTS,
) -> dict[str, Any]:
    """Compute official `allenai/scifact-evaluator` abstract & sentence metrics.

    Implements the four SciFact evaluation scores:
    - `abstract_label_only`: correct document stance (`SUPPORTS`/`CONTRADICTS`).
    - `abstract_rationalized`: correct document stance AND at least one
      complete gold rationale set is contained in the first
      `max_abstract_sents` (default `3`) unique predicted rationale sentences.
    - `sentence_selection`: predicted sentence `s` is correct iff `s` belongs
      to a gold rationale set that is completely contained in the predicted
      sentence set for that document.
    - `sentence_label`: `sentence_selection` plus matching document stance.

    Args:
        items: Sequence of per-pair mappings with `gold_label`,
            `gold_rationales`, `pred_label` (or `pred_verdict`), and
            `pred_sentences` (ordered sequence of predicted 0-based sentence
            indices).
        max_abstract_sents: Maximum predicted sentences checked for
            `abstract_rationalized` containment (default `3`).

    Returns:
        Dictionary with `max_abstract_sents`, `abstract_label_only`,
        `abstract_rationalized`, `sentence_selection`, and `sentence_label`.
    """
    if max_abstract_sents <= 0:
        raise ValueError(
            f"max_abstract_sents must be positive: {max_abstract_sents=}"
        )

    abs_gold = 0
    abs_pred = 0
    abs_label_correct = 0
    abs_rat_correct = 0

    sent_gold = 0
    sent_pred = 0
    sent_sel_correct = 0
    sent_lab_correct = 0

    for item in items:
        gold_label = _normalize_scifact_verdict(str(item.get("gold_label", "")))
        raw_pred = (
            item.get("pred_label")
            if "pred_label" in item
            else item.get("pred_verdict")
        )
        pred_label = (
            _normalize_scifact_verdict(str(raw_pred))
            if raw_pred is not None
            else None
        )

        gold_sets = [
            frozenset(int(s) for s in rat)
            for rat in (item.get("gold_rationales") or ())
            if rat
        ]
        gold_has_ev = gold_label in {"SUPPORTS", "CONTRADICTS"}
        pred_has_ev = pred_label in {"SUPPORTS", "CONTRADICTS"}

        # Deduplicate predicted sentences while preserving caller rank order.
        ordered_pred_sents: list[int] = []
        seen_pred: set[int] = set()
        if pred_has_ev:
            for sent_idx in item.get("pred_sentences") or ():
                val = int(sent_idx)
                if val not in seen_pred:
                    seen_pred.add(val)
                    ordered_pred_sents.append(val)
        pred_sents = set(ordered_pred_sents)
        pred_top_sents = set(ordered_pred_sents[:max_abstract_sents])

        if gold_has_ev:
            abs_gold += 1
            gold_union: set[int] = set()
            for gset in gold_sets:
                gold_union.update(gset)
            sent_gold += len(gold_union)
        if pred_has_ev:
            abs_pred += 1
            sent_pred += len(pred_sents)

        if gold_has_ev and pred_has_ev:
            label_match = pred_label == gold_label
            if label_match:
                abs_label_correct += 1
                if any(gset.issubset(pred_top_sents) for gset in gold_sets):
                    abs_rat_correct += 1

            for sent_idx in pred_sents:
                in_complete_gold = any(
                    sent_idx in gset and gset.issubset(pred_sents)
                    for gset in gold_sets
                )
                if in_complete_gold:
                    sent_sel_correct += 1
                    if label_match:
                        sent_lab_correct += 1

    return {
        "max_abstract_sents": max_abstract_sents,
        "abstract_label_only": _prf_dict(abs_label_correct, abs_pred, abs_gold),
        "abstract_rationalized": _prf_dict(abs_rat_correct, abs_pred, abs_gold),
        "sentence_selection": _prf_dict(sent_sel_correct, sent_pred, sent_gold),
        "sentence_label": _prf_dict(sent_lab_correct, sent_pred, sent_gold),
    }


# %%
def _canonical_5way_verdict(raw_verdict: Any) -> str:
    """Normalize a raw 5-way cite-check verdict (or None -> UNRECORDED)."""
    if raw_verdict is None:
        return "UNRECORDED"
    cleaned = str(raw_verdict).strip().upper().replace(" ", "_")
    if cleaned in {"SUPPORTS", "SUPPORT", "SUPPORTED"}:
        return "SUPPORTS"
    if cleaned in {"PARTIAL", "PARTIALLY_SUPPORTED"}:
        return "PARTIAL"
    if cleaned in {"CONTRADICTS", "CONTRADICT", "REFUTES", "CONTRADICTED"}:
        return "CONTRADICTS"
    if cleaned in {"UNSUPPORTED", "NEI", "NOT_ENOUGH_INFO", "NEUTRAL"}:
        return "UNSUPPORTED"
    if cleaned == "UNVERIFIABLE":
        return "UNVERIFIABLE"
    return "UNRECORDED"


def _map_5way_to_3way_strict(verdict_5way: str) -> str | None:
    """Map 5-way cite-check verdict to 3-way canonical label (strict mode)."""
    if verdict_5way == "SUPPORTS":
        return "SUPPORTS"
    if verdict_5way == "CONTRADICTS":
        return "CONTRADICTS"
    if verdict_5way in {"UNSUPPORTED", "PARTIAL"}:
        return "UNSUPPORTED"
    return None


def compute_grounding_hygiene(
    items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute Track B Stage B2 grounding, refusal, and PARTIAL hygiene stats.

    Args:
        items: Sequence of per-pair Stage B2 item dicts containing
            `gold_label`, `pred_verdict`, and optional grounding flags
            (`recorded_first_pass`, `recorded_final`, `used_tags`,
            `used_quotes`, `unverifiable_refused`, `invalid_output`).

    Returns:
        Dictionary of grounding rates, refusal counts, and PARTIAL breakdowns.
    """
    n_total = len(items)
    first_pass = 0
    final_recorded = 0
    used_tags = 0
    used_quotes = 0
    unverifiable_refusals = 0
    invalid_outputs = 0
    abstentions = 0
    partial_total = 0
    partial_on_support = 0
    partial_on_nei = 0
    n_gold_support = 0
    n_gold_nei = 0

    for item in items:
        gold = _normalize_scifact_verdict(str(item.get("gold_label", "")))
        pred_5 = _canonical_5way_verdict(item.get("pred_verdict"))
        if gold == "SUPPORTS":
            n_gold_support += 1
        elif gold == "UNSUPPORTED":
            n_gold_nei += 1

        if pred_5 == "PARTIAL":
            partial_total += 1
            if gold == "SUPPORTS":
                partial_on_support += 1
            elif gold == "UNSUPPORTED":
                partial_on_nei += 1
        if pred_5 in {"UNVERIFIABLE", "UNRECORDED"}:
            abstentions += 1

        if item.get("recorded_first_pass") is True:
            first_pass += 1
        if item.get("recorded_final") is True:
            final_recorded += 1
            if item.get("used_tags") is True:
                used_tags += 1
            if item.get("used_quotes") is True:
                used_quotes += 1
        if item.get("unverifiable_refused") is True:
            unverifiable_refusals += 1
        if item.get("invalid_output") is True:
            invalid_outputs += 1

    return {
        "n_total": n_total,
        "grounding_first_pass_rate": safe_div(first_pass, n_total),
        "grounding_final_rate": safe_div(final_recorded, n_total),
        "tag_grounding_share": safe_div(used_tags, final_recorded),
        "quote_grounding_share": safe_div(used_quotes, final_recorded),
        "unverifiable_refusal_count": unverifiable_refusals,
        "unverifiable_refusal_rate": safe_div(unverifiable_refusals, n_total),
        "invalid_output_count": invalid_outputs,
        "invalid_output_rate": safe_div(invalid_outputs, n_total),
        "abstention_rate": safe_div(abstentions, n_total),
        "partial_count": partial_total,
        "partial_rate": safe_div(partial_total, n_total),
        "partial_on_support_rate": safe_div(partial_on_support, n_gold_support),
        "partial_on_nei_rate": safe_div(partial_on_nei, n_gold_nei),
    }


def compute_track_b_metrics(
    items: Sequence[Mapping[str, Any]],
    *,
    max_abstract_sents: int = DEFAULT_MAX_ABSTRACT_SENTS,
) -> dict[str, Any]:
    """Compute complete Track B Stage B2 classification, SciFact, and hygiene.

    Combines:
    1. 3-way entailment metrics (`accuracy_3way`, `accuracy_3way_decided`,
       `macro_f1_3way`, per-class P/R/F1, and 5x3 confusion matrix).
    2. Binary citation-error detection (`error_precision`, `error_recall`,
       `error_recall_all_items`, `error_f1`,
       `false_accusation_rate_on_supports` + Wilson 95% CI, `error_accuracy`)
       in both strict (`PARTIAL` -> error) and lenient (`PARTIAL` -> non-error)
       modes.
    3. Official `allenai/scifact-evaluator` metrics (`scifact`).
    4. Grounding & epistemic hygiene (`grounding`).

    Args:
        items: Sequence of per-pair Stage B2 item dicts containing
            `gold_label`, `gold_rationales`, `pred_verdict`, `pred_sentences`,
            and optional grounding flags.
        max_abstract_sents: Sentence cap for SciFact `abstract_rationalized`
            (default `3`).

    Returns:
        Comprehensive Track B Stage B2 metrics dictionary.
    """
    n_total = len(items)
    confusion_5x3: dict[str, dict[str, int]] = {
        gold_cls: {pred_cls: 0 for pred_cls in RAW_5WAY_VERDICTS}
        for gold_cls in CANONICAL_3WAY_LABELS
    }
    cls_counts: dict[str, dict[str, int]] = {
        cls: {"tp": 0, "fp": 0, "fn": 0, "support": 0}
        for cls in CANONICAL_3WAY_LABELS
    }

    correct_all = 0
    decided_count = 0
    strict_err_pairs: list[tuple[bool, bool | None]] = []
    lenient_err_pairs: list[tuple[bool, bool | None]] = []

    for item in items:
        gold = _normalize_scifact_verdict(str(item.get("gold_label", "")))
        if gold not in CANONICAL_3WAY_LABELS:
            raise ValueError(
                f"Unexpected gold_label in Track B metrics: "
                f"{item.get('gold_label')!r}"
            )
        pred_5 = _canonical_5way_verdict(item.get("pred_verdict"))
        confusion_5x3[gold][pred_5] += 1
        cls_counts[gold]["support"] += 1

        pred_3 = _map_5way_to_3way_strict(pred_5)
        if pred_3 is not None:
            decided_count += 1
            if pred_3 == gold:
                correct_all += 1
                cls_counts[gold]["tp"] += 1
            else:
                cls_counts[gold]["fn"] += 1
                cls_counts[pred_3]["fp"] += 1
        else:
            cls_counts[gold]["fn"] += 1

        gold_is_error = gold in {"CONTRADICTS", "UNSUPPORTED"}
        if pred_5 in {"UNVERIFIABLE", "UNRECORDED"}:
            strict_pred: bool | None = None
            lenient_pred: bool | None = None
        else:
            strict_pred = pred_5 in {"CONTRADICTS", "UNSUPPORTED", "PARTIAL"}
            lenient_pred = pred_5 in {"CONTRADICTS", "UNSUPPORTED"}
        strict_err_pairs.append((gold_is_error, strict_pred))
        lenient_err_pairs.append((gold_is_error, lenient_pred))

    per_class: dict[str, dict[str, Any]] = {}
    f1_values: list[float] = []
    for cls in CANONICAL_3WAY_LABELS:
        counts = cls_counts[cls]
        prec = safe_div(counts["tp"], counts["tp"] + counts["fp"])
        rec = safe_div(counts["tp"], counts["tp"] + counts["fn"])
        f1_cls = harmonic_mean(prec, rec)
        per_class[cls] = {
            "tp": counts["tp"],
            "fp": counts["fp"],
            "fn": counts["fn"],
            "support": counts["support"],
            "precision": prec,
            "recall": rec,
            "f1": f1_cls,
        }
        f1_values.append(f1_cls)

    strict_bin = compute_binary_metrics(strict_err_pairs)
    lenient_bin = compute_binary_metrics(lenient_err_pairs)
    scifact_scores = compute_scifact_metrics(
        items, max_abstract_sents=max_abstract_sents
    )
    grounding = compute_grounding_hygiene(items)

    return {
        "n_total": n_total,
        "n_decided": decided_count,
        "accuracy_3way": safe_div(correct_all, n_total),
        "accuracy_3way_decided": safe_div(correct_all, decided_count),
        "macro_f1_3way": safe_div(sum(f1_values), len(f1_values)),
        "per_class": per_class,
        "confusion_matrix_5x3": confusion_5x3,
        "error_precision": strict_bin["precision"],
        "error_recall": strict_bin["recall"],
        "error_recall_all_items": strict_bin["recall_all_items"],
        "error_f1": strict_bin["f1"],
        "error_accuracy": strict_bin["accuracy"],
        "false_accusation_rate_on_supports": strict_bin["fpr"],
        "false_accusation_rate_ci_95": strict_bin["fpr_ci_95"],
        "error_detection_strict": strict_bin,
        "error_detection_lenient": {
            "error_precision": lenient_bin["precision"],
            "error_recall": lenient_bin["recall"],
            "error_recall_all_items": lenient_bin["recall_all_items"],
            "error_f1": lenient_bin["f1"],
            "error_accuracy": lenient_bin["accuracy"],
            "false_accusation_rate_on_supports": lenient_bin["fpr"],
            "false_accusation_rate_ci_95": lenient_bin["fpr_ci_95"],
            "binary": lenient_bin,
        },
        "scifact": scifact_scores,
        "grounding": grounding,
    }
