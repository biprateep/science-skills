# Pipeline Architecture, Execution Modes & Multi-CLI Routing

Load this reference when configuring or troubleshooting end-to-end execution,
checkpoint resume, multi-CLI role routing, or auth/quota failover in
`harness/hypothesis-gen/`.

---

## 1. Execution Modes (`host_native` / `nested_cli` / `hybrid`)

All three execution modes share the **exact same** deterministic Python engine
(`harness/hypothesis-gen/mcp/hypothesis_engine/`), immutable worker packets
(`prepare_stage_packets`), atomic JSONL checkpoints, and `context_memory.json`
state store:

| Mode | Who Runs LLM Stages? | Best For | External CLIs Needed |
|---|---|---|---|
| **`host_native`** | Host agent spawns isolated `<spawn-subagent>` workers per packet and feeds results into `record_stage_outputs` | Restricted sandboxes (e.g., Codex no-network shell), zero-setup single-agent runs | None |
| **`nested_cli`** | `run_hypothesis_stage` dispatches packets in parallel via `shared.llm_backends` (`EnsembleRouter`) across `claude`, `codex`, `agy`, and OpenAI-compatible HTTP endpoints | Headless runs, public benchmarks (`B0`–`B3-ensemble`), 3-family evolutionary sweeps | >= 1 CLI or HTTP endpoint |
| **`hybrid`** *(default)* | Host handles interactive `<ask-user>` scoping, literature triage, and final synthesis while `run_hypothesis_stage` fans out parallel Generation, Reflection, Ranking, and Evolution across the multi-CLI ensemble | Interactive research sessions seeking multi-family diversity and cross-family judging | >= 1 CLI (gracefully falls back to `host_native` if none healthy) |

---

## 2. Multi-CLI Role Routing & Effort Tiering

Empirical evidence from *LiveIdeaBench* (`arXiv:2412.17596`) and *RQ-Bench*
(`arXiv:2606.12071`) shows that different model families sit at distinct points
on the Originality–Feasibility Pareto frontier and exhibit measurable
same-family self-preference. `hypothesis-gen` exploits multi-CLI ensembles via
three deterministic routing policies configured in `plan_config.json`:

1. **Heterogeneous Generation & Evolution (`min_family_floor`):**
   - Each backend entry in `backend_roster` carries `{name, backend, model,
     effort, family, tier, weight}`.
   - Generation modes and strategy lenses are distributed across all active
     model families (`anthropic`, `openai`, `google`, etc.).
   - `supervisor_step` tracks per-family reflection survival and Bradley-Terry
     win rate, adjusting allocation weights while enforcing `min_family_floor`
     (default `0.20`–`0.25`) so no single family monopolizes the population.
2. **Cross-Family Reflection & Ranking (`family Y != family X`):**
   - Every `HypothesisCard` records `generator_backend` and `generator_family`.
   - When >= 2 canonical families are healthy in `backend_roster`,
     `prepare_stage_packets` and `schedule_matches` prefer a Reflection critic
     or pairwise Ranking judge whose canonical family differs from the
     candidate's `generator_family` (via `EnsembleRouter.pick_cross_family`).
   - When only one family is available, single-family routing is permitted with
     an explicit telemetry flag (`single_family_mode: true`) in
     `context_memory.json`.
3. **Tiered Effort Allocation (`fast` vs. `frontier`):**
   - `tier: "fast"` (low effort): Tier-1 initial reflection screening,
     lower-tier single-turn pairwise matches, and lightweight semantic proximity
     refinement.
   - `tier: "frontier"` (medium/high effort): Multi-mode Generation, Deep
     Sub-Assumption & POPPER Falsification Reflection, top-tier multi-turn
     scientific debates, 6-operator Evolution, Meta-Review, and Contrastive
     Discriminating Experiments.

---

## 3. Atomic Checkpointing & Crash Recovery

Every run owns an isolated directory (`run_dir`, outside `harness/`):

```text
<run_dir>/
  plan_config.json               # Validated PlanConfig (schema 1.0.0)
  context_memory.json            # Resumable state: cards, matches, clusters, meta-review feedback, telemetry
  grounding_corpus.json          # Cutoff-enforced papers + verified cite-check metadata + optional EDA summary
  checkpoints/
    round_1_generation.jsonl     # Atomic per-packet append-only records (fsync'd)
    round_1_reflection.jsonl
    round_1_ranking.jsonl
    round_1_meta_review.jsonl
    round_2_evolution.jsonl
    ...
  packets/
    round_<r>_<stage>.json       # Immutable compiled packets for host_native or nested_cli replay
  research_overview.md           # Synthesized human-readable portfolio & discriminating experiments
  hypothesis_handoff.json        # Optional versioned handoff for harness/co-scientist/
```

- **Atomic writes:** JSON snapshots use `tempfile.mkstemp` + `fsync` +
  `os.replace`; stage checkpoints append one JSONL line per completed packet.
- **Resume:** Re-invoking `prepare_stage_packets` / `run_hypothesis_stage` on
  an existing `run_dir` skips packet IDs already recorded in `checkpoints/` and
  continues cleanly from the last completed round.
- **Static-prefix prompt ordering:** Packets place immutable goal, rubric, and
  grounding corpus before per-hypothesis instructions so provider prompt caches
  hit across parallel workers.

---

## 4. Subprocess Hardening & Auth/Quota Circuit Breaker

Delegated to `shared/llm_backends/` (adapted from
`biprateep/we-have-alphaevolve-at-home` v0.3.0, Apache-2.0):

- **Sanitized subprocess environment:** Strips nested parent-agent session
  variables (`CLAUDECODE`, `CODEX_SANDBOX`, `ANTIGRAVITY_*`, etc.) so nested
  CLIs never collide with the host harness.
- **Ephemeral `CODEX_HOME`:** Symlinks only `auth.json` into a clean temp
  directory, insulating runs from host `~/.codex/config.toml` drift; parses
  `CodexCLIEngine` stderr `tokens used` into `LLMResponse.usage`.
- **Isolated `agy` execution:** Pure-API `agy` calls run in an empty `0o555`
  read-only working directory (preventing workspace tool-loop stalls) with
  NDJSON `stream-json` stdin framing for payloads exceeding 32 KB.
- **`BROWSER=false` & `AuthCircuitBreaker`:**
  - `discover_backends(probe_auth=True)` runs at most one non-interactive auth
    probe per backend before fanning out.
  - Inside `run_hypothesis_stage`, `BROWSER=false` is forced in the subprocess
    environment so expired OAuth tokens never spawn browser windows.
  - If any backend raises `BackendAuthError` or `BackendQuotaError`, the
    per-backend `AuthCircuitBreaker` trips immediately and `EnsembleRouter`
    fails over remaining packets to healthy backends in `backend_roster`
    (recording the failover in `telemetry_summary`). If *all* CLI backends trip,
    `run_hypothesis_stage` halts cleanly with saved checkpoints so the host can
    finish in `host_native` mode.

---

## 5. Adaptive Supervisor Loop (`supervisor_step`)

After each round's Bradley-Terry fit and Meta-Review:

1. Compute **Generation vs. Evolution yield** (mean BT score and top-K share of
   evolved children vs. fresh candidates).
2. Compute **per-backend & per-family telemetry** (reflection survival rate,
   mean BT score, win rate) and update sampling weights subject to
   `min_family_floor`.
3. Compute **diversity health** from `compute_proximity_graph` (Shannon entropy
   `H`, normalized `H_norm`, near-duplicate count, under-explored clusters).
4. Emit structured recommendations for the next round:
   - Increase `out_of_the_box` Evolution and distant-cluster Generation if
     `normalized_entropy < 0.65`.
   - Prioritize `coherence_feasibility_repair` and `grounding_enhancement` if
     reflection survival `< 0.50`.
   - Stop early if top-K rankings stabilize (Kendall tau >= 0.90 across rounds
     with non-overlapping CIs for Rank #1) or `hard_call_ceiling` is reached.

---

## Sources

- Gottweis et al. (2026), *Nature* **655**(8122):487–496, `doi:10.1038/s41586-026-10644-y`.
- `biprateep/we-have-alphaevolve-at-home` v0.3.0 (Apache-2.0) via `shared/llm_backends/`.
- Ruan et al. (2025/2026), *LiveIdeaBench*, `arXiv:2412.17596`.
- Sinhahajari, Majumder, & Poria (2026), *RQ-Bench*, `arXiv:2606.12071`.
