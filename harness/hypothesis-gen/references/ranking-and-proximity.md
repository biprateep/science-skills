# Ranking Math, Side-Swap Debiasing & Proximity Graph

Load this reference when inspecting tournament scheduling, Bradley-Terry MLE
fitting, proximity clustering, diversity entropy, or cross-family judge rules
in `harness/hypothesis-gen/`.

---

## 1. Why Order-Invariant Bradley-Terry MLE Beats Sequential Elo

Google AI Co-Scientist uses sequential online Elo updates (`K`-factor rating
updates after each match). Sequential Elo is **order-dependent**: replaying the
exact same match outcomes in a different chronological order produces different
ratings and can alter top-K rankings, especially with sparse tournament graphs
and late-arriving evolved children.

Following *Bradley & Terry (1952)* (`doi:10.2307/2334029`), *Hunter (2004)*
(`doi:10.1214/aos/1079120141`), and *Zhang et al. (NeurIPS 2025)*
(`arXiv:2506.11343`), `fit_bradley_terry` solves the global maximum likelihood
estimate over all recorded match outcomes:

$$P(i \succ j) = \frac{\pi_i}{\pi_i + \pi_j}, \qquad \pi_i > 0, \quad \sum_i \log \pi_i = 0$$

### Deterministic MM Solver (`fit_bradley_terry`)
- Uses Hunter's Minorization-Maximization (MM) fixed-point iteration with a
  small symmetric regularization prior (`prior_strength = 1e-3`) so disconnected
  components or undefeated/winless hypotheses converge smoothly to unique finite
  strengths without NaN/Inf divergence.
- **Order invariance:** Permuting the match list produces identical `bt_score`
  estimates up to floating-point convergence tolerance (`tol = 1e-8`).
- **Elo display parity:** For human intuition alongside Co-Scientist reports,
  log-strengths are also reported on the familiar Elo scale:
  $$\text{elo\_display}_i = 1200 + 400 \log_{10}(\pi_i)$$
- **Bootstrap 95% confidence intervals:** Resamples matches (`n_bootstrap = 200`,
  deterministic `seed = 42`) to emit `[bt_ci_low, bt_ci_high]`. Overlapping CIs
  between Rank #1 and Rank #2 automatically trigger **Contrastive
  Discriminating Experiments** and priority rematch scheduling.

---

## 2. Mandatory Side-Swap Debiasing (`A/B` + `B/A`)

LLM pairwise judges exhibit documented position bias (preferring whichever
option appears first or last). Every scheduled comparison `(H_i, H_j)` in
`schedule_matches(enforce_side_swap=True)` generates two symmetric judgments:

1. **Forward match:** `(A = H_i, B = H_j)`
2. **Swapped match:** `(A = H_j, B = H_i)`

| Forward Winner | Swapped Winner | Debiased Outcome Recorded for Bradley-Terry |
|---|---|---|
| `H_i` | `H_i` | **Win for `H_i`** (`1.0` to `H_i`, `0.0` to `H_j`) |
| `H_j` | `H_j` | **Win for `H_j`** (`0.0` to `H_i`, `1.0` to `H_j`) |
| `H_i` | `H_j` (position-flipped) | **Tie** (`0.5` / `0.5`, flagged `position_inconsistent: true`) |
| `H_j` | `H_i` (position-flipped) | **Tie** (`0.5` / `0.5`, flagged `position_inconsistent: true`) |
| Explicit `TIE` | Either / `TIE` | `0.5` / `0.5` (or half-win weighted accordingly) |

The `position_inconsistent` rate is tracked in `telemetry_summary` so fragile
judges or ambiguous rubrics are immediately visible.

---

## 3. Match Scheduling Strategy (`schedule_matches`)

Complete round-robin tournaments scale as $O(N^2)$. `schedule_matches` allocates
a bounded match budget efficiently using three prioritized queues:

1. **New-entrant calibration:** Newly generated or evolved hypotheses play
   against median and high-ranked anchors to locate their initial strength
   quickly without starving established leaders.
2. **Top-tier refinement (multi-turn debate):** Top-`K` hypotheses
   (`top_k_focus = 6`), especially pairs with overlapping 95% bootstrap CIs,
   receive multi-turn scientific debate packets (`frontier` tier) rather than
   single-turn comparisons.
3. **Proximity-weighted intra-cluster play:** Hypotheses within the same
   proximity cluster are matched preferentially so near-variants compete head-to-
   head for cluster leadership instead of diluting top-K diversity.

---

## 4. Proximity Graph, Deduplication & Diversity Entropy

`compute_proximity_graph` runs deterministically in Python (stdlib TF-IDF +
cosine similarity over normalized hypothesis text, mechanism, and sub-assumptions,
optionally refined by `semantic_overrides` from an LLM pass):

- **Cluster formation:** Connected components / agglomerative grouping at edge
  threshold `similarity_threshold = 0.45` assigns every active card a
  `cluster_id` (`C-001`, `C-002`, ...).
- **Near-duplicate detection:** Pairs with similarity `>= near_duplicate_threshold`
  (`0.82`) flag the lower-ranked (or later-created) duplicate as
  `status: NEAR_DUPLICATE`, preserving the record in history while excluding it
  from active top-K slots.
- **Diversity entropy:** Let $p_k = n_k / N$ be the fraction of active
  hypotheses in cluster $k \in \{1, \dots, K\}$:
  $$H = -\sum_{k=1}^{K} p_k \ln p_k, \qquad H_{\text{norm}} = \begin{cases} H / \ln K & K > 1 \\ 0 & K \le 1 \end{cases}$$
- **Under-explored cluster alerts:** Small clusters containing high-potential
  (or uncompared) hypotheses are surfaced to `supervisor_step` and Meta-Review
  to guide `meta_review_expansion` and prevent premature convergence.

---

## 5. Cross-Family Judge Guard (Internal & Benchmark)

Self-preference bias—where a model family preferentially scores outputs written
in its own stylistic distribution—undermines both internal tournaments and
external benchmarks:

- **Canonical family detection:** Resolved via `shared.llm_backends`
  (`canonical_family(backend, model)`), mapping CLI hosts and model IDs to
  canonical families (`anthropic`, `openai`, `google`, `xai`, `deepseek`,
  `meta`, `qwen`, `mock`, `unknown`). Using `agy` with a Gemini model to judge
  `agy` running a Claude model is recognized as cross-family (`google` vs.
  `anthropic`), whereas `codex` judging `openai` is blocked as same-family.
- **Internal tournament policy:** When >= 2 families are present in
  `backend_roster`, `schedule_matches` assigns each pair a judge from a family
  disjoint from `{H_a.generator_family, H_b.generator_family}` when available,
  or a balanced cross-family panel when both families are represented in the
  pair.
- **Benchmark harness policy:** `evals/benchmarks/run_benchmark.py` **refuses**
  to run when `judge_family == generator_family` (or when `judge_family`
  overlaps an ensemble family without `--allow-same-family`), exiting with code
  `2` unless `--allow-same-family` is passed explicitly (which stamps an
  explicit warning in `run_manifest.json` and `summary.json`).

---

## Sources

- R. A. Bradley & M. E. Terry (1952), *Biometrika* **39**(3/4):324–345, `doi:10.2307/2334029`.
- D. R. Hunter (2004), *The Annals of Statistics* **32**(1):384–406, `doi:10.1214/aos/1079120141`.
- Y. Zhang et al. (2025), *NeurIPS 2025*, `arXiv:2506.11343`.
- Gottweis et al. (2026), *Nature* **655**(8122):487–496, `doi:10.1038/s41586-026-10644-y`.
- Sinhahajari, Majumder, & Poria (2026), *RQ-Bench*, `arXiv:2606.12071`.
