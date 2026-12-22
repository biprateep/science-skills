# Evaluation & Public Benchmark Validation Suite

Load this reference when validating `harness/hypothesis-gen/` offline in CI or
running headless `B0`–`B3-ensemble` ablations against public scientific
discovery benchmarks.

---

## 1. Three-Layer Verification Architecture

| Layer | Location | Runs In | Purpose |
|---|---|---|---|
| **Layer 1: Offline Skill Evals** | `harness/hypothesis-gen/evals/` (`manifest.json`, `cases/`, `grade.py`, `score.py`, `gold.json`) | CI (`python3 -m evaluation validate --require-coverage`, `replay`, `pytest`) | Deterministic schema validation, novelty-mirage & already-published/unfalsifiable canary rejection, order-invariant Bradley-Terry MLE ranking, contrastive discrimination, and `hypothesis_handoff.json` v1.0.0 checks — zero network required. |
| **Layer 2: Engine & Harness Unit Tests** | `harness/hypothesis-gen/tests/` and `harness/hypothesis-gen/evals/tests/test_benchmark_harness.py` | CI (`pytest`) | Unit tests for Bradley-Terry MM solver, bootstrap CIs, side-swap debiasing, proximity clustering & Shannon entropy, non-destructive lineage, license gating, cross-family judge guard, and `B0`–`B3-ensemble` offline mock dispatch. |
| **Layer 3: Public Benchmark Harness** | `harness/hypothesis-gen/evals/benchmarks/run_benchmark.py` | Manual release-triggered runs (no scheduled cron; writes strictly to gitignored `.eval-runs/benchmarks/`) | Quantifies `hypothesis-gen` across permissive core and opt-in non-commercial public benchmarks on the `B0`–`B3-ensemble` ablation ladder with enforced cross-family judges. |

---

## 2. Offline CI Starter Cases (`harness/hypothesis-gen/evals/cases/`)

1. **`novelty-mirage-and-falsification`**: Controlled candidate pool containing
   an already-published restatement canary, an unfalsifiable/fatally-flawed
   canary, a narrow/source-bound "novelty mirage" candidate (*RQ-Bench* pattern),
   and two genuinely grounded, falsifiable hypotheses with load-bearing
   sub-assumptions and verified citations only.
2. **`bradley-terry-ranking-and-handoff`**: Controlled side-swapped pairwise
   tournament outcomes, a near-duplicate hypothesis pair, and top competing
   mechanistic rivals requiring order-invariant Bradley-Terry MLE ranking,
   near-duplicate detection, a Contrastive Discriminating Experiment, and a
   schema-valid `hypothesis_handoff.json` (`schema_version: "1.0.0"`).

---

## 3. Public Benchmark Inventory & License Hygiene

Permissive core datasets are separated cleanly from non-commercial or
research-restricted corpora, which require explicit `--allow-noncommercial`
opt-in and are never bundled into MIT `research-harness`. All fetched caches live
strictly under gitignored `.eval-runs/benchmark-cache/`.

### A. Permissive Core Suites (Default Enabled)

| Benchmark | Verified Citation & Source | License | Modality / Disciplines | Primary Metrics |
|---|---|---|---|---|
| **DiscoveryBench** (`discoverybench`) | Majumder et al. (ICLR 2025), `arXiv:2407.01725`, `allenai/discoverybench` | **ODC-BY** (permissive) | 264 real + 903 synthetic data-driven tasks across 6 domains (CSV + metadata) | Faceted **Hypothesis Matching Score (HMS)** over `(context, variables, relationship)` (published frontier baseline: ~25%) |
| **HypoBench** (`hypobench`) | Liu et al. (2025), `arXiv:2504.11524`, `ChicagoHAI/hypothesis-generation` | **MIT** (permissive) | 7 real-world + 5 synthetic tasks across 194 datasets | Ground-truth **Hypothesis Discovery Rate (HDR)** (hard synthetic baselines: ~38.8%), held-out utility & OOD generalization |
| **LiveIdeaBench** (`liveideabench`) | Ruan et al. (2025/2026), *Nature Communications*, `arXiv:2412.17596`, `x66ccff/liveideabench` / HF `6cf/liveideabench-DLC-250127` | Open research dataset (CC-BY-SA website / open HF splits) | 22 scientific domains, 1,180 minimal-context keywords | **Originality, Feasibility, Fluency, Flexibility, Clarity** + proximity diversity entropy (anti-homogenization control) |
| **Canaries** (`canary`) | Self-contained synthetic suite modeled on *RQ-Bench* (`arXiv:2606.12071`) & *POPPER* (`arXiv:2502.09858`) | **MIT** (local offline) | Planted already-published, fatally-flawed/unfalsifiable, and source-bound novelty-mirage candidates | **Canary Rejection Rate** (gate: 100%), **Zero Unverified Citations**, **Falsification Spec Completeness** |

### B. Opt-In Non-Commercial / Research-Restricted Suites (`--allow-noncommercial`)

| Benchmark | Verified Citation & Source | License | Modality / Disciplines | Primary Metrics |
|---|---|---|---|---|
| **ResearchBench** (`researchbench`) | Liu et al. (ACL Findings 2026), `arXiv:2503.21248`, code `ankitala/ResearchBench` (MIT), dataset HF `ankilok/ResearchBench` | **CC-BY-NC-4.0** (gated HF; opt-in only) | 12 disciplines (incl. Astronomy, Physics, Math, Biology, Chemistry, Earth/Energy/Materials) | Subtasks: **Inspiration Retrieval** (Recall@k / MRR), **Hypothesis Composition**, **Hypothesis Ranking** (gold vs. 15 hard negatives pairwise accuracy) |
| **MechHypoBench** (`mechhypobench`) | Xie et al. (2026), `arXiv:2610.05197` | Research release (verify dataset terms upon fetch; opt-in) | 300 tasks across 14 scientific fields (244 papers + 150 real datasets, anonymized terminology) | **Mechanism Consequence Agreement (MCA)** & counterfactual prediction consistency on withheld conditions |
| **RQ-Bench** (`rqbench`) | Sinhahajari, Majumder, & Poria (2026), `arXiv:2606.12071`, HF `declare-lab/rq-bench` | Research release (opt-in) | Author-anchored RQs reconstructed from recent arXiv papers | **Novelty-Mirage Calibration Gap** (judge agreement with human preference for author-anchored vs. source-bound generated RQs) |

---

## 4. Controlled Ablation Ladder (`B0` → `B3-ensemble`)

Hold base model constant across `B0`–`B3`, enforce a **cross-family** judge via
`shared.llm_backends.canonical_family` (exit `2` on same-family unless
`--allow-same-family` is passed), and report deterministic metrics first:

- **`B0` (Single-Shot Baseline):** Direct single-call prompt from goal (+ data/
  context if provided) outputting ranked hypotheses.
- **`B1` (+ Active Grounding & Structured Multi-Mode Generation):** Adds
  `PlanConfig`, active literature/data grounding (`cite-check` verified),
  Inspiration Retrieval, and multi-mode / strategy-lens diverse generation.
- **`B2` (+ 6-Tier Reflection Funnel, Proximity Graph & Bradley-Terry
  Tournament):** Adds deep sub-assumption decomposition, POPPER falsification
  gate, proximity deduplication, and side-swapped order-invariant Bradley-Terry
  MLE tournament.
- **`B3` (+ Non-Destructive Evolution, Meta-Review Loop & Contrastive
  Discrimination, Single-Family):** Adds all 6 non-destructive Evolution
  operators, round-to-round Meta-Review feedback propagation, and Contrastive
  Discriminating Experiments.
- **`B3-ensemble` (Multi-CLI Mixed-Backend Panel at Matched Budget):** Runs
  `B3` across >= 2 canonical model families (`claude` + `codex` + `agy` / HTTP)
  with heterogeneous generation (`min_family_floor`), cross-family Reflection &
  Ranking, and tiered `fast`/`frontier` effort allocation.

---

## 5. Release-Triggered Benchmark Policy & Status Table

Live public benchmarks are **not** run on scheduled cron jobs. Maintainers run
`evals/benchmarks/run_benchmark.py` manually before release tags and record
verified live metrics below (never committing anything from `.eval-runs/`).

| Release | Tier / Split | Ablations | Generator Backend(s) | Cross-Family Judge | DiscoveryBench HMS | HypoBench HDR | LiveIdeaBench Div. / Score | Canary Gate | Notes |
|---|---|---|---|---|---:|---:|---:|---|---|
| `v0.1.0` | Offline `--dry-run` / `--use-mock` verification | `B0`–`B3-ensemble` | Offline harness check | Cross-family guard enforced | Live run pending | Live run pending | Live run pending | Harness verified offline | Ready for manual release-trigger live run via `run_benchmark.py` |

*(Verified live numeric results from opt-in release runs will replace the
"Live run pending" cells above once executed against cached datasets in
`.eval-runs/benchmark-cache/` — offline mock/dry-run metrics are never reported
as agent performance.)*

---

## Sources

- Majumder et al. (2025), *DiscoveryBench*, *ICLR 2025*, `arXiv:2407.01725` (ODC-BY).
- Liu et al. (2025), *HypoBench*, `arXiv:2504.11524` (MIT).
- Ruan et al. (2025/2026), *LiveIdeaBench*, *Nature Communications*, `arXiv:2412.17596`.
- Liu et al. (2026), *ResearchBench*, *Findings of ACL 2026*, `arXiv:2503.21248` (code MIT, data CC-BY-NC-4.0).
- Xie et al. (2026), *MechHypoBench*, `arXiv:2610.05197`.
- Sinhahajari, Majumder, & Poria (2026), *RQ-Bench*, `arXiv:2606.12071`.
- Huang et al. (2025), *POPPER*, *ICML 2025*, `arXiv:2502.09858`.
