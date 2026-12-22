---
name: hypothesis-gen
description: >-
  Standalone, domain- and harness-independent scientific hypothesis generation,
  falsification-first reflection, proximity clustering, order-invariant
  Bradley-Terry tournament ranking, non-destructive multi-operator evolution,
  and contrastive discriminating experiment design. Combines active
  literature/data grounding (verified via cite-check), heterogeneous multi-CLI
  ensemble mixing (claude, codex, agy, OpenAI-compatible HTTP) or host-native
  subagents, cross-family critique/ranking guards against novelty mirage and
  self-preference, and versioned hypothesis_handoff.json export for modular
  composition with co-scientist. Use whenever the user asks to generate,
  brainstorm, refine, stress-test, evolve, rank, or design discriminating
  experiments for scientific hypotheses ("hypothesis-gen", "generate
  hypotheses", "hypothesis tournament", "propose competing explanations",
  "falsifiable hypotheses from this dataset/literature", "rank candidate
  hypotheses"). NOT for end-to-end derivation + experiment execution + LaTeX
  paper drafting (co-scientist), peer-reviewing an existing manuscript or grant
  (deep-review), standalone citation auditing (cite-check), rewriting prose
  (co-writer), or plotting figures (plot-style).
license: MIT
metadata:
  version: "0.1.0"
---

# Hypothesis-Gen: Grounded Multi-Agent Discovery × Bradley-Terry Evolution

## Overview

`hypothesis-gen` generates, stress-tests, clusters, ranks, and evolves
falsifiable scientific hypotheses without collapsing into parametric-memory
"novelty mirage," single-model homogenization, or unexecutable hand-waving.
It pairs six complementary mechanisms behind one dual-mode MCP/CLI toolbox
(`<skill-dir>/mcp/server.py`, 13 tools):

1. **Active Dual-Mode Grounding (Literature + Optional Data):** Performs
   cutoff-enforced literature retrieval (`run_literature_grounding` across
   OpenAlex, arXiv, and domain plugins via **`cite-check`**) alongside optional
   safe tabular EDA summaries (`HypoRefine` pattern) so every candidate is
   anchored in verified prior art and empirical evidence—never parametric memory
   alone.
2. **Heterogeneous Multi-Mode Generation + Strategy Lenses:** Combines 4
   generation modes (`literature_exploration`, `self_play_debate`,
   `assumption_hops`, `meta_review_expansion`) with 6 generalized brainstorming
   lenses (`scamper`, `triz`, `morphological`, `six_hats`, `biomimicry`,
   `reverse_assumptions`), Inspiration Retrieval (`SciMON`/`MOOSE-Chem`), and
   multi-family CLI mixing (`claude` + `codex` + `agy` / HTTP) to defeat
   single-model diversity collapse.
3. **Cross-Family 6-Tier Reflection Funnel + POPPER Falsification:** Routes
   every candidate through fast screening, literature-grounded prior-art checks,
   deep sub-assumption decomposition (identifying load-bearing assumptions),
   Popperian sequential falsification test design, data/observation alignment,
   and skeptical feasibility review—assigning a **different model family**
   (`family Y != X`) whenever >= 2 families are active.
4. **Proximity Graph & Diversity Entropy Control:** Deterministically computes
   TF-IDF/cosine similarity (with optional LLM semantic overrides), clusters
   competing ideas, flags near-duplicates (`>= 0.82`), tracks Shannon diversity
   entropy, and alerts the Supervisor to under-explored clusters.
5. **Order-Invariant Bradley-Terry Tournament (Side-Swapped):** Replaces
   path-dependent sequential Elo with deterministic **Bradley-Terry MLE**
   (Hunter MM algorithm + bootstrap 95% CIs + Elo display parity) over
   proximity-weighted, top/new-prioritized, mandatory **A/B + B/A side-swapped**
   scientific debates judged cross-family.
6. **Non-Destructive Evolution, Meta-Review Feedback & Contrastive
   Discrimination:** Applies 6 non-destructive operators (`grounding_enhancement`,
   `coherence_feasibility_repair`, `inspiration`, `combination`,
   `simplification`, `out_of_the_box`) preserving full parent-child lineage,
   propagates recurring Meta-Review flaws into the next round's prompts, and
   designs **Contrastive Discriminating Experiments** that cleanly separate top
   competing hypotheses ($H_1$ vs. $H_2$), exporting a versioned
   `hypothesis_handoff.json` for downstream **`co-scientist`** runs.

This skill is **harness-agnostic** and **domain-independent**: it runs on
Claude Code, OpenAI Codex CLI, Google Antigravity, or any other agent harness
via the Harness Adapter below, with pluggable domain adapters (`general`,
`astro_physics`, `data_driven`, `biomed_chem`).

---

## Harness Adapter

**FIRST**, identify which native tools are available in your current harness
and map every `<capability>` token below accordingly. Named columns are worked
examples; on other harnesses pick the closest native tool or Fallback.

| Capability | Claude Code | OpenAI Codex CLI | Google Antigravity | Fallback (any harness) |
|---|---|---|---|---|
| `<ask-user>` | `AskUserQuestion` | `request_user_input` | `ask_question` | numbered markdown multiple-choice list with `(Recommended)` first |
| `<spawn-subagent>` | `Agent` (`subagent_type: general-purpose`) | `spawn_agent` (`fork_turns: "none"`); `wait_agent` | `invoke_subagent` (`TypeName: "self"`, `EnableWriteTools: false`) | dispatch prepared packets via `run_hypothesis_stage` (nested CLI/HTTP) or sequential fresh passes |
| `<read-file>` | `Read` | `exec_command` | `read_file` | `<run-shell>` (`cat` / Python) |
| `<write-file>` | `Write` / `Edit` | `apply_patch` / shell | `write_file` / `edit_file` | `<run-shell>` (for run-dir artifacts only — NEVER edit source data or skill files) |
| `<run-shell>` | `Bash` | `exec_command` (sandbox ‡) | `run_command` | — (required) |
| `<web-search>` | `WebSearch` | `web_search` (when enabled) | `search_web` | `run_literature_grounding` academic APIs (preferred!) |
| `<load-skill>` | `Skill` tool by name | `<read-file>` `<skills>/<name>/SKILL.md` | auto-loaded, else `<read-file>` | `<read-file>` `<skills>/<name>/SKILL.md`, whole |
| toolbox tools | `mcp__hypothesis-gen__*` | server `hypothesis-gen` | server `hypothesis-gen` | CLI mode below |

‡ **Codex sandbox note:** `<run-shell>` on Codex runs without network and
read-only outside the workspace by default. Prefer MCP tools (which run outside
the sandbox) over CLI mode. If network or nested CLI calls are blocked by the
sandbox, escalate permissions, switch to `host_native` mode, or record an
explicit `[UNVERIFIED]` literature-grounding gap—**never** treat an offline
novelty check as verified prior art.

### Bootstrap Check (Once per Session)

1. **Detect MCP tools:** Check for `mcp__hypothesis-gen__*` (or server
   `hypothesis-gen`; in Claude Code, call `ToolSearch` for deferred tools
   before treating them as absent).
2. **If absent, register:** Run `bash <skill-dir>/mcp/setup_mcp.sh` via
   `<run-shell>`. It builds `<skill-dir>/mcp/.venv`, runs `call ping '{}'`,
   and registers the server in every detected harness (active next session).
3. **Current-session CLI mode (identical code path):**
   `<skill-dir>/mcp/.venv/bin/python <skill-dir>/mcp/server.py call <tool> '<json-args>'`
   (exit `0` = ok, non-zero = error/blocked; JSON on stdout). List all tools
   with `server.py list`.
4. Call `ping` and `discover_backends` (`include_live=True`, `probe_auth=True`
   when running `nested_cli` or `hybrid`) to inspect detected CLIs (`agy`,
   `claude`, `codex`, OpenAI-compatible HTTP), `cite-check` bridge health, and
   private profile presets (`$RESEARCH_HARNESS_PROFILE/hypothesis-gen/`).

Never modify files under `<skill-dir>/mcp/` or mutate user-supplied raw
datasets during a hypothesis-generation run.

---

## Component Skills — Delegated, Never Restated

| Portion | Sibling Skill | `hypothesis-gen` Owns | Sibling Skill Owns |
|---|---|---|---|
| **Citations & Prior-Art Resolution** | **`cite-check`** | Topical query planning, cutoff-enforced discovery (`run_literature_grounding`), and novelty-vs-prior-art evaluation | Registry resolution (ADS, arXiv, Crossref, OpenAlex, PubMed), retraction detection, official BibTeX export, and claim verification (`verified_via_cite_check: true`) |
| **Downstream Research Execution** | **`co-scientist`** | Generating, reflecting, clustering, Bradley-Terry ranking, evolving hypotheses, designing discriminating experiments, and exporting `hypothesis_handoff.json` | Phase 3+ experimental design gate, SymPy CAS derivations, `uv`-locked code execution, adversarial red-teaming, and LaTeX manuscript drafting |
| **Manuscript / Proposal Refereeing** | **`deep-review`** | Internal hypothesis-card Reflection Funnel (6 tiers + POPPER falsification) | Full manuscript, grant, book-chapter, and faculty-application peer review |
| **Data-Analysis Scripts** | **`code-style`** | Read-only tabular EDA summaries during `data_driven` grounding | Google Python style, `ruff`/`mypy`, and `uv` scripts if the user subsequently asks to build analysis pipelines |

Load **`cite-check`** via `<load-skill>` (or invoke its public bridge through
`run_literature_grounding`) rather than duplicating citation rules. Never edit
`harness/cite-check/` or `harness/co-scientist/`.

---

## Private Profile & Multi-CLI Preset Hook

Public files in `<skill-dir>/assets/` contain generic schemas and
`presets.example.yaml` only—never personal keys, private notes, or local paths.
Personal CLI routing presets and custom domain adapters live in the shared
private profile outside this repo:

- Resolution order:
  1. Explicit `--preset` / `$HYPOTHESIS_GEN_PROFILE_DIR` / workspace
     `.hypothesis-gen/presets.yaml`
  2. `$RESEARCH_HARNESS_PROFILE/hypothesis-gen/` (default
     `~/.research-harness/profile/hypothesis-gen/`, configured via
     `bash scripts/install.sh --profile <dir|git-url>`):
     - `presets.yaml` (see `assets/presets.example.yaml`)
     - `domain_adapters/<name>.yaml` (optional custom query templates &
       evaluation criteria)
  3. Built-in defaults (`general`, `astro_physics`, `data_driven`,
     `biomed_chem`) and live-discovered local CLIs (`discover_backends`).

---

## `<HARD-GATE>` Interactive Multi-Round Configuration & Launch Summary

Before spending model quota on a hypothesis-generation run, you **MUST**
complete interactive scoping via `<ask-user>` and validate the configuration
with `configure_hypothesis_run` (unless the user explicitly supplied research
goal, domain adapter, mode, execution mode, and backend/data preferences
upfront, or you are executing an automated offline eval/benchmark):

1. **Round 1 — Scope, Domain & Budget:** Ask via `<ask-user>` for:
   - **Domain Adapter:** `general` *(Recommended default)*, `astro_physics`,
     `data_driven`, or `biomed_chem`.
   - **Operating Mode:** `standard` *(Recommended: 2 rounds, ~18–32 calls)*,
     `fast` (1 round, ~8–14 calls), or `deep` (3 rounds, ~40–70 calls).
   - **Execution Mode:** `hybrid` *(Recommended when >= 2 CLIs detected: host
     orchestrates + multi-CLI ensemble runs parallel stages)*, `host_native`
     (zero external CLIs; uses host `<spawn-subagent>`), or `nested_cli`
     (headless multi-CLI/HTTP dispatch via `shared.llm_backends`).
   - **Saved Preset** *(only if `$RESEARCH_HARNESS_PROFILE/hypothesis-gen/presets.yaml`
     is detected)*: select a saved preset to short-circuit Round 2.
2. **Round 2 — Multi-CLI Backend Roster & Role Routing** *(skipped if
   `host_native` or a saved preset was selected)*:
   - Run `discover_backends(include_live=True, probe_auth=True)` first.
   - Present detected healthy backends (`claude`, `codex`, `agy`, `openai`)
     grouped by canonical model family (`anthropic`, `openai`, `google`, etc.)
     and confirm:
     - **Heterogeneous Generation Panel** (recommended: >= 2 families with
       `min_family_floor >= 0.20` to prevent diversity collapse).
     - **Cross-Family Reflection & Ranking Guard** (recommended: route critic
       and pairwise debate to `family Y != generator_family`).
     - **Effort Tiering** (fast/low-effort for initial screening & lower-tier
       pairs; frontier/medium–high effort for Generation, Deep Sub-Assumption
       Audit, Top-Tier Debates, Evolution, and Meta-Review).
3. **Round 3 — Grounding Inputs & Handoff:** Ask via `<ask-user>` for:
   - **Optional Data / Seeds:** local dataset paths (`dataset_paths`) for
     `HypoRefine` data+lit grounding and any user `seed_hypotheses`.
   - **Temporal Cutoff (`cutoff_date`):** live literature *(Recommended)* vs.
     strict `YYYY-MM-DD` cutoff for hindcasting/benchmarking.
   - **Deliverables:** standard Research Overview + Contrastive Discriminating
     Experiments *(Recommended)*, plus optional `hypothesis_handoff.json` for
     **`co-scientist`** Phase 2/3.
4. **Render rules:** Always list `(Recommended)` first; never append an
   explicit `"Other"` option to native `<ask-user>` tools (the UI provides a
   write-in option automatically).
5. **Mandatory 3-Line Launch Summary** (print before running Phase 1):
   ```text
   Hypothesis-Gen Launch: <run_id> | Domain: <domain_adapter> | Mode: <mode> (max <R> rounds, cap <C> calls)
   Workers: <execution_mode> (<backend_roster families/tiers>) | Cross-family guard: <on/single-family> | Floor: <min_family_floor>
   Grounding: cite-check(on), cutoff(<cutoff_date|live>), datasets(<N>), seeds(<M>), co-scientist handoff(<on/off>)
   ```

---

## Operating Modes & Compute Budgets

| Mode | Rounds | Initial Candidates | Reflection Tiers | Pairwise Matches (Side-Swapped) | Evolution Ops / Round | Hard Call Ceiling |
|---|---:|---:|---|---:|---:|---:|
| **`fast`** | 1 | 4–6 | Tiers 1–4 (Fast + Lit + Sub-Assumptions + Falsification) | 6–10 pairs | 0–2 | 20 |
| **`standard`** *(default)* | 2 | 8–12 | Full 6-tier funnel | 16–28 pairs (multi-turn top 4) | 4–6 | 55 |
| **`deep`** | 3 | 12–18 | Full 6-tier funnel + deep counterfactuals | 30–50 pairs (multi-turn top 6) | 8–12 | 110 |

---

## End-to-End Pipeline & 13-Tool Surface

```mermaid
flowchart TD
    S0["0. Interactive Scoping & Backend Discovery<br/>discover_backends -> ask-user -> configure_hypothesis_run"] --> S1
    S1["1. Active Grounding (Lit + Optional Data)<br/>run_literature_grounding (cite-check + cutoff + optional tabular EDA)"] --> SUP
    SUP["Adaptive Supervisor + Context Memory<br/>supervisor_step (yield telemetry, per-family survival, diversity floor)"] --> GEN
    GEN["2. Multi-Mode Heterogeneous Generation<br/>prepare_stage_packets(generation) -> host subagents or run_hypothesis_stage<br/>4 modes + 6 strategy lenses + Inspiration Retrieval across CLI families"] --> REF
    REF["3. Cross-Family 6-Tier Reflection Funnel<br/>prepare_stage_packets(reflection) -> family Y != X<br/>Fast Filter -> Lit Prior-Art -> Sub-Assumptions -> POPPER Falsification -> Data -> Feasibility"] --> PROX
    PROX["4. Proximity Graph & Deduplication<br/>compute_proximity_graph (TF-IDF/cosine + semantic overrides, clusters, Shannon entropy)"] --> RANK
    RANK["5. Side-Swapped Bradley-Terry Tournament<br/>schedule_matches (A/B + B/A, cross-family judge) -> run/record -> fit_bradley_terry (MM MLE + 95% CIs)"] --> META
    META["6. Meta-Review & Feedback Propagation<br/>prepare_stage_packets(meta_review) -> recurring flaws appended to next-round prompts"] --> DEC{"Rounds remaining &<br/>budget > 0?"}
    DEC -->|"Yes"| EVO["7. Non-Destructive Evolution (6 Operators)<br/>grounding · repair · inspiration · combine · simplify · out_of_the_box"]
    EVO --> REF
    DEC -->|"No / Converged"| OUT["8. Deliverables & Modular Handoff<br/>contrastive_experiments -> synthesize_research_overview -> export_co_scientist_handoff"]
```

| # | Tool | Purpose |
|---|---|---|
| 1 | `ping` | Health check: engine version, `shared.llm_backends` availability, detected CLIs, `cite-check` bridge, private profile status |
| 2 | `discover_backends` | Live CLI/model/effort discovery across `claude`, `codex`, `agy`, `openai` with optional `BROWSER=false` pre-flight auth probe |
| 3 | `configure_hypothesis_run` | Validates goal, mode (`fast`/`standard`/`deep`), execution mode (`host_native`/`nested_cli`/`hybrid`), domain adapter, roster, role routing, and writes `plan_config.json` |
| 4 | `run_literature_grounding` | Cutoff-enforced arXiv + OpenAlex + domain retrieval, `cite-check` verification (`verified_via_cite_check`), and optional safe tabular CSV/JSON EDA |
| 5 | `prepare_stage_packets` | Compiles immutable, context-memory-aware worker packets for `generation`, `reflection`, `ranking`, `evolution`, `meta_review`, `contrastive_experiments`, or `research_overview` |
| 6 | `run_hypothesis_stage` | Executes prepared packets in parallel via `shared.llm_backends` (`EnsembleRouter`, cross-family routing, `AuthCircuitBreaker` failover) with optional `auto_record=True` and mock/dry-run support |
| 7 | `record_stage_outputs` | Records outputs from host-native `<spawn-subagent>` passes (or external runs) into atomic JSONL checkpoints and `context_memory.json` |
| 8 | `compute_proximity_graph` | Deterministic TF-IDF/cosine similarity matrix (+ optional semantic overrides), agglomerative/component clustering, near-duplicate flagging (`>= 0.82`), Shannon entropy & under-explored cluster detection |
| 9 | `schedule_matches` | Proximity-weighted + top/new-prioritized match scheduler enforcing mandatory A/B + B/A side-swap debiasing and cross-family judge assignment |
| 10 | `fit_bradley_terry` | Deterministic order-invariant Bradley-Terry MLE (Hunter MM algorithm) with bootstrap 95% CIs and Elo display conversion |
| 11 | `supervisor_step` | Computes round yield telemetry (Generation vs. Evolution win rates, per-backend/family survival & BT win rates with diversity floor) and recommends next compute allocation |
| 12 | `synthesize_research_overview` | Produces ranked **Hypothesis Cards** (with sub-assumption trees, falsification tests, and model lineage), **Contrastive Discriminating Experiments**, and the **Research Overview** |
| 13 | `export_co_scientist_handoff` | Writes schema-validated `hypothesis_handoff.json` (`schema_version: "1.0.0"`) for downstream **`co-scientist`** Phase 2/3 ingestion |

---

## Anti-Patterns (Hard Rules From Empirical Literature)

- **Never judge novelty from parametric memory ("Novelty Mirage"):** *RQ-Bench*
  (`arXiv:2606.12071`) and *AgentIdeaBench* (`arXiv:2609.07611`) show ungrounded
  LLM judges invert human novelty preferences and reward narrow, source-bound
  ideas. Every Reflection pass MUST compare candidates against retrieved prior
  art from `run_literature_grounding` and penalize source-bound restatements.
- **Never skip active grounding in favor of static prompting:** Active
  tool-using literature/data exploration scales ~2× faster with model capability
  than static prompting (*AgentIdeaBench*, `arXiv:2609.07611`).
- **Never allow unverified citations onto a Hypothesis Card:** Every citation
  attached to a hypothesis or exported in `verified_bibliography` must carry
  `verified_via_cite_check: true` (or be explicitly flagged `[UNVERIFIED]` when
  running strictly offline).
- **Never compute rankings by LLM guesswork or path-dependent sequential Elo:**
  Always call `fit_bradley_terry` on side-swapped (`A/B` + `B/A`) match outcomes
  so presentation order and match scheduling never distort rankings.
- **Never collapse into single-model, single-cluster homogenization:** Enforce
  `compute_proximity_graph` deduplication, `min_family_floor` diversity quotas
  in multi-CLI mode, strategy-lens rotation, and `out_of_the_box` Evolution.
- **Never pass unfalsifiable or unexecutable proposals ("Ideation-Execution
  Gap"):** Following Si et al. (`arXiv:2506.20803`) and *POPPER*
  (`arXiv:2502.09858`), every surviving hypothesis MUST declare load-bearing
  `sub_assumptions[]` and concrete `falsification_tests[]` with explicit
  `falsifying_outcome` and `measurable_metric` fields.
- **Never mutate parent hypotheses destructively:** All 6 Evolution operators
  emit new child cards with explicit `parent_ids` and `operator` provenance;
  children must beat parents fairly in the Bradley-Terry tournament.
- **Never let a model family self-certify benchmark scores:** Both internal
  cross-family routing (when >= 2 families exist) and external benchmark judging
  (`evals/benchmarks/run_benchmark.py`) enforce strict cross-family separation.

---

## On-Demand Reference Index

Load only the reference file needed for the current phase:

- **`references/pipeline.md`** — Execution modes (`host_native`, `nested_cli`,
  `hybrid`), atomic JSONL checkpointing & crash resume, multi-CLI role routing,
  tiered effort allocation, and `BROWSER=false` / `AuthCircuitBreaker` behavior.
- **`references/agents-and-operators.md`** — 4 Generation modes + 6 generalized
  strategy lenses, 6-tier Reflection funnel + POPPER sequential falsification,
  6 non-destructive Evolution operators, Meta-Review feedback propagation, and
  Contrastive Discriminating Experiments.
- **`references/ranking-and-proximity.md`** — Order-invariant Bradley-Terry MLE
  (Hunter MM algorithm) vs. sequential Elo, bootstrap 95% CIs, side-swap
  debiasing, proximity graph clustering, Shannon diversity entropy, and the
  cross-family judge guard.
- **`references/domain-adapters.md`** — Background-independent pluggable domain
  adapters (`general`, `astro_physics`, `data_driven`, `biomed_chem`), safe
  tabular EDA + `HypoRefine` counterexample loop, and Bayesian surprise signals.
- **`references/co-scientist-handoff.md`** — Versioned `hypothesis_handoff.json`
  (`schema_version: "1.0.0"`) contract and Phase 2/3 `<load-skill>` integration
  blueprint for `harness/co-scientist/`.
- **`references/benchmarks.md`** — Verified public benchmark inventory & license
  boundaries (`DiscoveryBench`, `HypoBench`, `LiveIdeaBench`, `Canaries`, and
  opt-in `--allow-noncommercial` `ResearchBench`, `MechHypoBench`, `RQ-Bench`),
  `B0`–`B3-ensemble` ablation protocol, and offline/release baseline tables.

---

## Sources

- **Google AI Co-Scientist:** J. Gottweis, W.-H. Weng, A. Daryin, T. Tu et al.
  (2026), *"Accelerating scientific discovery with Co-Scientist"*, *Nature*
  **655**(8122):487–496, `doi:10.1038/s41586-026-10644-y` (preprint
  `arXiv:2502.18864`) — primary multi-agent architectural inspiration
  (Generation, 6-tier Reflection, Tournament, Proximity, non-destructive
  Evolution, Meta-Review; no proprietary Google code copied).
- **HypoGeniC, HypoRefine & HypoBench:** Y. Zhou, H. Liu, T. Srivastava,
  H. Mei, & C. Tan (2024), *"Hypothesis Generation with Large Language Models"*,
  `arXiv:2404.04326`; H. Liu, Y. Zhou, M. Li, C. Yuan, & C. Tan (2025),
  *"Literature Meets Data: A Synergistic Approach to Hypothesis Generation"*,
  `arXiv:2410.17309`; H. Liu, S. Huang, J. Hu, Y. Zhou, & C. Tan (2025),
  *"HypoBench: Towards Systematic and Principled Benchmarking for Hypothesis
  Generation"*, `arXiv:2504.11524`, `ChicagoHAI/hypothesis-generation` (MIT) —
  dual Literature + Data grounding and HypoBench HDR evaluation target.
- **Literature-Graph Ideation & Inspiration Decomposition:**
  - J. Baek, S. K. Jauhar, S. Cucerzan, & S. J. Hwang (2025), *"ResearchAgent:
    Iterative Research Idea Generation over Scientific Literature with Large
    Language Models"*, *NAACL-HLT 2025*, `arXiv:2404.07738`.
  - Q. Wang, D. Downey, H. Ji, & T. Hope (2024), *"SciMON: Scientific
    Inspiration Machines Optimized for Novelty"*, *ACL 2024*,
    `doi:10.18653/v1/2024.acl-long.18` (`arXiv:2305.14259`).
  - Z. Yang, W. Liu, B. Gao, T. Xie, Y. Li, W. Ouyang, S. Poria, E. Cambria, &
    D. Zhou (2025), *"MOOSE-Chem: Large Language Models for Rediscovering Unseen
    Chemistry Scientific Hypotheses"*, *ICLR 2025*, `arXiv:2410.07076`.
- **Falsification, Contrastive Discovery & Bayesian Surprise:**
  - K. Huang, Y. Jin, R. Li, M. Y. Li, E. Candès, & J. Leskovec (2025),
    *"Automated Hypothesis Validation with Agentic Sequential Falsifications"*
    (*POPPER*), *ICML 2025* (*PMLR* 267), `arXiv:2502.09858`,
    `snap-stanford/POPPER`.
  - *"Contrastive Discovery: Open-Ended Scientific Discovery over Competing
    Explanations"* (2026), `arXiv:2611.14514` (CC BY-NC-SA 4.0 paper; conceptual
    design of competing-explanation discrimination only, no code copied).
  - D. Agarwal, B. P. Majumder, R. Adamson, M. Chakravorty et al. (2025),
    *"AutoDiscovery: Open-ended Scientific Discovery via Bayesian Surprise"*,
    *NeurIPS 2025*, `arXiv:2507.00310` (CC BY 4.0).
- **Order-Invariant Pairwise Ranking & Evolutionary Search:**
  - R. A. Bradley & M. E. Terry (1952), *"Rank Analysis of Incomplete Block
    Designs: I. The Method of Paired Comparisons"*, *Biometrika*
    **39**(3/4):324–345, `doi:10.2307/2334029`.
  - D. R. Hunter (2004), *"MM algorithms for generalized Bradley-Terry models"*,
    *The Annals of Statistics* **32**(1):384–406, `doi:10.1214/aos/1079120141`.
  - Y. Zhang, H. Zhang, W. Ji, T. Hua, N. Haber et al. (2025), *"From
    Replication to Redesign: Exploring Pairwise Comparisons for LLM-Based Peer
    Review"*, *NeurIPS 2025*, `arXiv:2506.11343`.
  - X. Le, P. Qian, Y. Zhai, X. Zhang, Q. Liu, F. Dawei, & B. Ding (2026),
    *"EvoNarrator: Modeling Scientific Evolution for Feasible Hypothesis
    Generation"*, *ACL 2026*, `doi:10.18653/v1/2026.acl-long.544`.
  - J. Liu, M. Hu, J. Chen, J. Kong, P. Jagannatha et al. (2026), *"HypoEvolve:
    Genetic Algorithms Enable Multi-Agent LLMs to Discover Scientific
    Hypotheses"*, `arXiv:2609.15938`.
- **Empirical Failure Modes & Public Benchmarks:**
  - B. P. Majumder, H. Surana, D. Agarwal, B. D. Mishra et al. (2025),
    *"DiscoveryBench: Towards Data-Driven Discovery with Large Language Models"*,
    *ICLR 2025*, `arXiv:2407.01725`, `allenai/discoverybench` (ODC-BY).
  - Y. Liu, Z. Yang, J. Ni, B. Gao, Y. Li, S. Tang, & D. Zhou (2026),
    *"ResearchBench: Benchmarking LLMs in Scientific Discovery via
    Inspiration-Based Task Decomposition"*, *Findings of ACL 2026*,
    `arXiv:2503.21248`, code `ankitala/ResearchBench` (MIT), dataset HF
    `ankilok/ResearchBench` (CC-BY-NC-4.0; opt-in `--allow-noncommercial` only,
    never bundled).
  - X. Xie, Q. Long, M. Xiao, W. Ju, Y. Zhou, H. Zhu, & X. Wang (2026),
    *"From Scientific Observations to Mechanisms: Benchmarking Hypothesis
    Generation by AI Scientists"* (*MechHypoBench*), `arXiv:2610.05197`.
  - K. Ruan et al. (2025/2026), *"LiveIdeaBench: Evaluating LLMs' Divergent
    Thinking Capabilities for Scientific Idea Generation with Minimal Context"*,
    *Nature Communications*, `arXiv:2412.17596`, `x66ccff/liveideabench`.
  - S. Sinhahajari, N. Majumder, & S. Poria (2026), *"On the Limits of
    LLM-as-Judge for Scientific Novelty Assessment"* (*RQ-Bench*),
    `arXiv:2606.12071`, HF `declare-lab/rq-bench`.
  - Y. Mo, T. Zheng, Y. Gao, R. Wang et al. (2026), *"AgentIdeaBench:
    Benchmarking Scientific Ideation in the Agent Era"*, `arXiv:2609.07611`,
    `HKUST-KnowComp/AgentIdeaBench` (CC BY 4.0).
  - C. Si, D. Yang, & T. Hashimoto (2024), *"Can LLMs Generate Novel Research
    Ideas? A Large-Scale Human Study with 100+ NLP Researchers"*,
    `arXiv:2409.04109`; C. Si, T. Hashimoto, & D. Yang (2025), *"The
    Ideation-Execution Gap: Execution Outcomes of LLM-Generated versus Human
    Research Ideas"*, `arXiv:2506.20803`; T. Xu et al. (2026), *"Idea2Story"*,
    `arXiv:2601.20833`.
- **Internal Engineering Lineage:** `shared/llm_backends/` (adapted from
  `biprateep/we-have-alphaevolve-at-home` v0.3.0, Apache-2.0) and sibling
  `research-harness` (`harness/deep-review/`, `harness/co-scientist/`,
  `harness/cite-check/`).
