"""Deterministic TF-IDF proximity graph, clustering, deduplication, and entropy.

Builds a similarity graph over active hypotheses using stdlib TF-IDF cosine
similarity with optional LLM semantic overrides, performs deterministic
average-linkage agglomerative clustering, flags near-duplicates, computes
Shannon diversity entropy, and identifies under-explored clusters.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
import re
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import models

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,}")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "with",
        "this",
        "from",
        "into",
        "over",
        "under",
        "between",
        "through",
        "using",
        "used",
        "based",
        "within",
        "across",
        "their",
        "these",
        "those",
        "which",
        "where",
        "when",
        "while",
        "have",
        "has",
        "had",
        "will",
        "would",
        "could",
        "should",
        "than",
        "then",
        "also",
        "such",
        "more",
        "most",
        "other",
        "each",
        "both",
        "only",
        "some",
        "many",
        "much",
        "very",
        "can",
        "may",
        "not",
        "but",
        "are",
        "was",
        "were",
        "been",
        "being",
        "its",
        "our",
        "they",
        "them",
    }
)


def tokenize_text(text: str) -> list[str]:
    """Extracts normalized unigrams and bigrams from scientific text.

    Args:
      text: Raw hypothesis text.

    Returns:
      Ordered list of normalized unigram and bigram tokens.
    """
    raw = _TOKEN_RE.findall(text.lower())
    unigrams = [tok for tok in raw if tok not in _STOPWORDS and len(tok) >= 2]
    if not unigrams:
        unigrams = [tok for tok in raw if len(tok) >= 2]
    bigrams = [
        f"{unigrams[idx]}_{unigrams[idx + 1]}"
        for idx in range(len(unigrams) - 1)
    ]
    return unigrams + bigrams


def hypothesis_text(card: models.HypothesisCard) -> str:
    """Combines canonical semantic fields of a HypothesisCard for similarity."""
    parts = [
        card.title,
        card.statement,
        card.mechanism,
        card.novelty_claim,
    ]
    return " ".join(part.strip() for part in parts if part and part.strip())


def build_tfidf_vectors(
    documents: Mapping[str, str],
) -> dict[str, dict[str, float]]:
    """Computes L2-normalized smoothed TF-IDF vectors for keyed documents.

    Args:
      documents: Mapping from document ID to text.

    Returns:
      Mapping from document ID to normalized sparse token-weight dictionaries.
    """
    num_docs = len(documents)
    if num_docs == 0:
        return {}

    tokenized: dict[str, list[str]] = {}
    doc_freq: dict[str, int] = {}
    for doc_id in sorted(documents):
        tokens = tokenize_text(documents[doc_id])
        tokenized[doc_id] = tokens
        for token in set(tokens):
            doc_freq[token] = doc_freq.get(token, 0) + 1

    vectors: dict[str, dict[str, float]] = {}
    for doc_id, tokens in tokenized.items():
        if not tokens:
            vectors[doc_id] = {}
            continue
        counts: dict[str, int] = {}
        for tok in tokens:
            counts[tok] = counts.get(tok, 0) + 1
        total = float(len(tokens))
        weighted: dict[str, float] = {}
        norm_sq = 0.0
        for tok, count in counts.items():
            tf = count / total
            idf = math.log((1.0 + num_docs) / (1.0 + doc_freq[tok])) + 1.0
            val = tf * idf
            weighted[tok] = val
            norm_sq += val * val
        norm = math.sqrt(norm_sq)
        if norm > 0.0:
            vectors[doc_id] = {tok: val / norm for tok, val in weighted.items()}
        else:
            vectors[doc_id] = {}
    return vectors


def cosine_similarity(
    vec_a: Mapping[str, float],
    vec_b: Mapping[str, float],
) -> float:
    """Computes cosine similarity between two L2-normalized sparse vectors."""
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = 0.0
    for token, weight in vec_a.items():
        other = vec_b.get(token)
        if other is not None:
            dot += weight * other
    return max(0.0, min(1.0, dot))


def _canonical_pair(first_id: str, second_id: str) -> tuple[str, str]:
    """Returns a canonically sorted pair of IDs."""
    return (first_id, second_id) if first_id < second_id else (second_id, first_id)


def _agglomerative_clusters(
    node_ids: Sequence[str],
    sim_lookup: Mapping[tuple[str, str], float],
    threshold: float,
) -> list[list[str]]:
    """Performs deterministic average-linkage agglomerative clustering."""
    clusters: list[list[str]] = [[nid] for nid in sorted(node_ids)]
    while len(clusters) > 1:
        best_sim = -1.0
        best_pair: tuple[int, int] | None = None
        for idx_a in range(len(clusters)):
            for idx_b in range(idx_a + 1, len(clusters)):
                members_a = clusters[idx_a]
                members_b = clusters[idx_b]
                total = 0.0
                count = 0
                for member_a in members_a:
                    for member_b in members_b:
                        pair = _canonical_pair(member_a, member_b)
                        total += sim_lookup.get(pair, 0.0)
                        count += 1
                avg_sim = total / count if count > 0 else 0.0
                if avg_sim > best_sim + 1e-12:
                    best_sim = avg_sim
                    best_pair = (idx_a, idx_b)
        if best_pair is None or best_sim < threshold:
            break
        first_idx, second_idx = best_pair
        merged = sorted(clusters[first_idx] + clusters[second_idx])
        clusters[first_idx] = merged
        clusters.pop(second_idx)
        clusters.sort(key=lambda members: members[0])
    clusters.sort(key=lambda members: (-len(members), members[0]))
    return clusters


def shannon_diversity_entropy(
    cluster_sizes: Sequence[int],
) -> tuple[float, float]:
    """Computes Shannon diversity entropy (nats) and normalized entropy [0, 1].

    Args:
      cluster_sizes: Sequence of positive cluster member counts.

    Returns:
      Tuple ``(entropy_nats, normalized_entropy)``. ``normalized_entropy`` is
      ``0.0`` when fewer than 2 items exist, and ``1.0`` when every item lies
      in its own singleton cluster.
    """
    sizes = [size for size in cluster_sizes if size > 0]
    total = sum(sizes)
    if total <= 1:
        return 0.0, 0.0
    entropy = 0.0
    for size in sizes:
        prob = size / float(total)
        entropy -= prob * math.log(prob)
    max_entropy = math.log(float(total))
    normalized = entropy / max_entropy if max_entropy > 0.0 else 0.0
    return round(entropy, 6), round(max(0.0, min(1.0, normalized)), 6)


def _pick_representative(
    members: Sequence[str],
    card_by_id: Mapping[str, models.HypothesisCard],
) -> str:
    """Chooses the canonical representative of a cluster or duplicate pair."""

    def _rank_key(hid: str) -> tuple[int, float, str]:
        card = card_by_id.get(hid)
        if card is not None and card.bt_score is not None:
            return (0, -card.bt_score, hid)
        return (1, 0.0, hid)

    return min(members, key=_rank_key)


def build_proximity_graph(
    cards: Sequence[models.HypothesisCard],
    *,
    similarity_threshold: float = config.DEFAULT_SIMILARITY_THRESHOLD,
    near_duplicate_threshold: float = config.DEFAULT_NEAR_DUPLICATE_THRESHOLD,
    semantic_overrides: Sequence[Mapping[str, Any]] | None = None,
) -> models.ProximityGraph:
    """Computes the proximity graph, clusters, duplicates, and diversity.

    Args:
      cards: Hypothesis cards to include in the graph.
      similarity_threshold: Edge & clustering threshold in ``[0.0, 1.0]``.
      near_duplicate_threshold: Near-duplicate flagging threshold in
        ``[0.0, 1.0]``.
      semantic_overrides: Optional list of LLM semantic similarity overrides
        with keys ``hypothesis_a_id``, ``hypothesis_b_id``, and ``similarity``.

    Returns:
      Populated :class:`models.ProximityGraph` dataclass.
    """
    card_by_id = {card.hypothesis_id: card for card in cards}
    node_ids = sorted(card_by_id)
    if not node_ids:
        return models.ProximityGraph(
            similarity_threshold=similarity_threshold,
            near_duplicate_threshold=near_duplicate_threshold,
        )

    docs = {hid: hypothesis_text(card_by_id[hid]) for hid in node_ids}
    vectors = build_tfidf_vectors(docs)

    override_map: dict[tuple[str, str], float] = {}
    for item in semantic_overrides or ():
        hid_a = str(item.get("hypothesis_a_id") or "").strip()
        hid_b = str(item.get("hypothesis_b_id") or "").strip()
        if hid_a in card_by_id and hid_b in card_by_id and hid_a != hid_b:
            sim_val = max(0.0, min(1.0, float(item.get("similarity", 0.0))))
            override_map[_canonical_pair(hid_a, hid_b)] = sim_val

    sim_lookup: dict[tuple[str, str], float] = {}
    edges: list[dict[str, Any]] = []
    near_duplicates: list[dict[str, Any]] = []

    for idx_a, hid_a in enumerate(node_ids):
        for hid_b in node_ids[idx_a + 1 :]:
            pair = (hid_a, hid_b)
            tfidf_sim = cosine_similarity(vectors[hid_a], vectors[hid_b])
            if pair in override_map:
                eff_sim = override_map[pair]
                source = "llm_semantic"
            else:
                eff_sim = tfidf_sim
                source = "tfidf_cosine"
            sim_lookup[pair] = eff_sim
            if eff_sim >= similarity_threshold:
                edges.append(
                    {
                        "hypothesis_a_id": hid_a,
                        "hypothesis_b_id": hid_b,
                        "similarity": round(eff_sim, 4),
                        "tfidf_similarity": round(tfidf_sim, 4),
                        "source": source,
                        "near_duplicate": eff_sim >= near_duplicate_threshold,
                    }
                )
            if eff_sim >= near_duplicate_threshold:
                keep_id = _pick_representative((hid_a, hid_b), card_by_id)
                dup_id = hid_b if keep_id == hid_a else hid_a
                near_duplicates.append(
                    {
                        "hypothesis_a_id": hid_a,
                        "hypothesis_b_id": hid_b,
                        "similarity": round(eff_sim, 4),
                        "recommended_keep_id": keep_id,
                        "duplicate_id": dup_id,
                    }
                )

    raw_clusters = _agglomerative_clusters(
        node_ids, sim_lookup, similarity_threshold
    )
    clusters: list[dict[str, Any]] = []
    cluster_sizes: list[int] = []
    for idx, members in enumerate(raw_clusters, start=1):
        cid = f"C-{idx:02d}"
        rep_id = _pick_representative(members, card_by_id)
        families = sorted(
            {card_by_id[mid].generator_family for mid in members}
        )
        cluster_sizes.append(len(members))
        clusters.append(
            {
                "cluster_id": cid,
                "member_ids": members,
                "size": len(members),
                "representative_id": rep_id,
                "representative_title": card_by_id[rep_id].title,
                "families": families,
            }
        )

    entropy, norm_entropy = shannon_diversity_entropy(cluster_sizes)
    mean_size = sum(cluster_sizes) / float(len(cluster_sizes))
    under_explored: list[str] = []
    if len(clusters) > 1:
        for cluster in clusters:
            if cluster["size"] == 1 or cluster["size"] < mean_size * 0.6:
                under_explored.append(cluster["cluster_id"])

    return models.ProximityGraph(
        similarity_threshold=similarity_threshold,
        near_duplicate_threshold=near_duplicate_threshold,
        nodes=node_ids,
        edges=edges,
        clusters=clusters,
        near_duplicates=near_duplicates,
        diversity_entropy=entropy,
        normalized_entropy=norm_entropy,
        under_explored_clusters=under_explored,
    )
