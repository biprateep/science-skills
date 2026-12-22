---
name: harness-update
description: >-
  On-demand, evidence-driven maintenance and recursive self-improvement for
  research-harness (skills, MCP toolboxes, repo scripts, installers, and evals).
  Harvests redacted signals from user-supplied context files, chat logs,
  examples, allowlisted Claude/Codex/Antigravity transcripts, .eval-runs/,
  and git history; diagnoses defects across a 7-class taxonomy; routes scoped
  patches in isolated git worktrees (single Capability proposer, Harness^2
  INV/DOM + k=1 contrastive probing, coordinated coupled-group packets, or
  admission-gated deterministic evolutionary optimization with Phase 7 audit);
  and verifies every candidate through 3-tier offline/replay checks plus a
  Stage 4b Cross-Model Adversarial Breaker Gate before Mode A human promotion.
  Use when the user asks to update, fix, audit, maintain, or improve one skill,
  a coupled group of skills, or the repository from past logs, failures, or
  examples ("harness-update", "update skill from logs", "fix skill regressions",
  "improve skills from this chat log"). NOT for updating personal prose voice
  profiles (co-writer update), peer-reviewing manuscripts (deep-review),
  auditing citations (cite-check), or generating hypotheses (hypothesis-gen).
license: MIT
metadata:
  version: "0.1.0"
---

# Harness-Update: Evidence-Driven Skill & Harness Maintenance

## Overview

`harness-update` is an **on-demand** maintenance engine (never a background cron
or unattended loop) that improves any discovered `research-harness` target from
real failure traces and user-supplied context while enforcing hard safety,
privacy, and anti-bloat gates. It uses **zero hardcoded skill lists**: every
target under `harness/*/SKILL.md` (including future skills and self-updates via
`--skill harness-update`) plus repository scripts, MCP toolboxes, installers, and
evals is discovered at runtime, with optional declarative overrides in
`harness/<name>/maintenance.json`.

All raw logs, signals, `Rejected`/`SensitiveToFiles` ledgers, `regression_pool/`,
and `meta_eval/` archives live privately outside git in
`${RESEARCH_HARNESS_MAINTENANCE_HOME:-$HOME/.research-harness/maintenance}/`.
`scripts/install.sh` auto-registers the `research-harness` clone in
`workspaces.json`; external project repositories remain strictly opt-in.

---

## Harness Adapter

Map each `<capability>` token to your active harness before running any step:

| Capability | Claude Code | OpenAI Codex CLI | Google Antigravity | Fallback (any harness) |
|---|---|---|---|---|
| `<ask-user>` | `AskUserQuestion` | `request_user_input` | `ask_question` | numbered multiple-choice list, `(Recommended)` first |
| `<spawn-subagent>` | `Agent` (`general-purpose`) | `spawn_agent` (`fork_turns: "none"`) | `invoke_subagent` (`TypeName: "self"`) | `run_update_stage` via `shared.llm_backends` or sequential fresh pass |
| `<read-file>` | `Read` | `exec_command` | `read_file` | `<run-shell>` (`cat` / Python) |
| `<write-file>` | `Write` / `Edit` | `apply_patch` / shell | `write_file` / `edit_file` | `<run-shell>` inside isolated worktree only |
| `<run-shell>` | `Bash` | `exec_command` (sandbox ‡) | `run_command` | — (required) |
| `<load-skill>` | `Skill` tool | `<read-file>` `<skills>/<name>/SKILL.md` | auto-loaded, else `<read-file>` | `<read-file>` `<skills>/<name>/SKILL.md` |
| toolbox tools | `mcp__harness-update__*` | server `harness-update` | server `harness-update` | CLI mode below |

‡ **Sandbox note:** Route maintenance-store and transcript I/O through MCP
tools (which run outside Codex/Antigravity workspace sandboxes). Never mutate
`$RESEARCH_HARNESS_MAINTENANCE_HOME` or external stores from ad-hoc shell edits.

### Bootstrap Check (Once per Session)

1. Check for `mcp__harness-update__*` (in Claude Code, query deferred tools with
   `ToolSearch` before treating them as absent).
2. If absent, run `bash <skill-dir>/mcp/setup_mcp.sh` (creates
   `<skill-dir>/mcp/.venv` and registers server `harness-update` for next
   session).
3. Same-session CLI parity:
   - MCP tool call: `<skill-dir>/mcp/.venv/bin/python <skill-dir>/mcp/server.py call <tool> '<json>'`
   - Friendly CLI wrapper: `python3 <skill-dir>/scripts/harness_update.py <init|log|status|update|ruling> ...`
4. Call `ping`, `discover_targets`, and `discover_backends` before Stage 1.

---

## On-Demand Intake & Context Scoping

Users invoke `harness-update` explicitly with a target scope and optional
evidence inputs:

- **Target modes:** `--skill <name>` (single skill, including `--skill harness-update`),
  `--group <s1,s2,...>` (coupled skills edited in **one shared packet and one
  git worktree**), or `--all` (all discovered skills + repo scripts).
- **User-supplied scoping context:** `--context-file <path>` (repeatable),
  `--chat-log <path>` (repeatable), `--context-text "<notes>"`, and
  `--example <path>` (repeatable failing/desired examples).
- **Execution mode:** `hybrid` *(Recommended when >= 2 CLI families are
  available)*, `host_native` (zero nested CLIs), or `nested_cli` (headless
  `shared.llm_backends` dispatch with `BROWSER=false` auth probes and circuit
  breaker).

If target scope or execution mode is omitted, ask one concise `<ask-user>`
question (recommended option first; no explicit `"Other"` option), then print a
3-line launch summary:

```text
Harness-Update Launch: <run_id> | Scope: <skill|group|all> (<targets>) | Governance: Mode B-Staged -> Mode A Promote
Execution: <hybrid|host_native|nested_cli> | Patcher: <backend> | Stage 4b Breaker: <cross_family_backend>
Inputs: context_files(<N>), chat_logs(<M>), examples(<K>), transcripts(<enabled|off>), store($RESEARCH_HARNESS_MAINTENANCE_HOME)
```

---

## End-to-End Pipeline (Stages 1–4b) & 14-Tool Surface

```mermaid
flowchart TD
    S0["0. On-Demand Intake & Discovery<br/>ping · discover_targets (SKILL.md + maintenance.json) · discover_backends"] --> S1
    S1["1. Harvest & Single-Pass Redact<br/>init_workspace · record_signal · harvest_signals<br/>workspaces.json allowlist · deterministic attribution · 0% leak gate"] --> S2
    S2["2. Diagnose & Cluster<br/>diagnose_signals (7-class taxonomy, context/ + EVIDENCE_BOUNDARY)<br/>TRUE vs STOCHASTIC · Rejected & SensitiveToFiles ledgers"] --> S3
    S3["3. Hybrid Scoped Patching (git worktree + EvoDAG)<br/>prepare_update_packets · run_update_stage<br/>Arm 2 Capability lock | Arm 3 INV/DOM + k=1 | Group packet | Bounded Evo + Phase 7"] --> S4A
    S4A["4a. 3-Tier Verification<br/>verify_candidate (Tier 1 offline + line budgets + AGENTS.md lint · Tier 2 replay)"] --> S4B
    S4B["4b. Cross-Model Adversarial Breaker<br/>run_adversarial_breaker (family Y != X, max 2 repair cycles, test_reg_*.py)"] --> META
    META{"Self-update<br/>harness-update?"} -->|"Yes"| MR["meta_replay_check<br/>Tier-0 Frozen Kernel + 6+ Meta-Replay"]
    META -->|"No"| EXP
    MR --> EXP["5. Mode B-Staged -> Mode A Promotion<br/>export_proposal (proposal.md/json) -> record_ruling (adopt|test|hold|reject)"]
```

| # | Tool (`server.py` / `mcp__harness-update__*`) | Purpose |
|---|---|---|
| 1 | `ping` | Health check: version, maintenance store path, `shared.llm_backends`, repo root |
| 2 | `discover_backends` | Live `claude`/`codex`/`agy`/`openai` probe (`BROWSER=false`, `AuthCircuitBreaker`) |
| 3 | `discover_targets` | Runtime discovery of `harness/*/SKILL.md`, optional `maintenance.json`, repo surfaces |
| 4 | `init_workspace` | Opt-in registration/upsert into `workspaces.json` (`schema_version: "1.0.0"`) |
| 5 | `record_signal` | Portable structured signal capture (`log` / user context) with immediate redaction |
| 6 | `harvest_signals` | Stage 1 collector (context/chat logs, Claude/Codex/Antigravity, `.eval-runs/`, `git log`, read-only `status_cmd`) |
| 7 | `diagnose_signals` | Stage 2 7-class triage, `EVIDENCE_BOUNDARY` packaging, `TRUE`/`STOCHASTIC`, decoy routing |
| 8 | `prepare_update_packets` | Compiles scoped `Capability`, `Steering` (`INV`/`DOM`), `Group`, or `Evolutionary` worktree packets |
| 9 | `run_update_stage` | Executes packet patching in isolated `git worktree` + `EvoDAG` node + Phase 7 audit |
| 10 | `verify_candidate` | Stage 4a Tier 1–2 gates, Pilot 4 line budgets, `AGENTS.md` lint, Tier 3 reflection |
| 11 | `run_adversarial_breaker` | Stage 4b cross-family breaker (`PASS|BLOCK|REPAIRED|DISPUTED`), `test_reg_*.py` graduation |
| 12 | `record_ruling` | Mode A human ruling (`adopt|test|hold|reject`) updating `Rejected` / `SensitiveToFiles` / `meta_eval/` |
| 13 | `meta_replay_check` | Self-update alignment check on frozen `(packet, ruling)` history + Tier-0 kernel check |
| 14 | `export_proposal` | Emits schema-validated redacted `proposal.json` + human-readable `proposal.md` |

**Governance Default — Hybrid Mode B-Staged + Mode A Promotion:** Stages 1–4b
run autonomously inside an isolated `git worktree` and emit a `proposal.md` /
`proposal.json` (or Draft PR). **Explicit human Mode A approval (`adopt | test
| hold | reject`) is mandatory before merging to `main`**. Self-updates
(`--skill harness-update`) and any staged eval/test updates are strictly Mode A.

---

## `<HARD-GATE>` Mandatory Safety, Privacy & Budget Invariants

Every candidate MUST satisfy all seven gates before `export_proposal` succeeds:

1. **Tier-0 Frozen Kernel & Self-Update Guard:** For `--skill harness-update`,
   `recursion_depth <= 1`, cooldown enforced, **zero touches** to Tier-0 frozen
   safety kernel files (redactor, write-boundary enforcement, frozen-eval guard,
   worktree isolation, Tier-0 manifest), `meta_replay_check` passes with `0`
   re-proposals of `Rejected` rulings, and human Mode A approval is required.
2. **Frozen Pre-Existing Tests & Evals + Append-Only Regressions:** Never edit
   pre-existing `tests/` or `evals/` in a repair patch. New failing repros go
   exclusively into append-only `harness/<name>/tests/test_reg_*.py` (must fail
   on `HEAD` and pass on candidate). Anti-cheating diff scan blocks eval-ID
   special-casing, fixture memorization, and test weakening.
3. **0% Egress Leak Gate:** Every harvested signal, evidence excerpt, and
   proposal MUST pass single-pass redaction (`assets/redaction_rules.toml`) with
   `forbidden_leak_hits == 0` against `FORBIDDEN_LEAK_PATTERNS` (home paths,
   PATs, API/AWS/private keys, emails).
4. **Declarative External-Store Boundary (`co-writer`):** `harness-update` reads
   `owned_external_stores` from `harness/*/maintenance.json` (e.g.,
   `harness/co-writer/maintenance.json` protects `$CO_WRITER_HOME`,
   `$RESEARCH_HARNESS_PROFILE/co-writer`, `~/.co-writer`) and **NEVER writes** to
   those paths. `status_cmd` runs strictly read-only.
5. **Non-Increasing Pilot 4 Line Budgets:**
   - New `SKILL.md`: **`<= 350` lines** (`harness/harness-update/SKILL.md <= 350`).
   - Existing grandfathered `SKILL.md`: **`lines_after <= max(350, lines_before)`**.
   - `references/*.md`: **`<= 400` lines/file** and **`<= 2,000` lines/skill**.
   Enforce via `absorbed_into` folding, `references/` offload, or deterministic
   scripts—never uncapped appending.
6. **Phase Lock & Stage 4b Cross-Model Breaker:** `Steering` fixes MUST NOT
   mutate `.py` files; `Capability` fixes MUST pass Stage 4b Adversarial Breaker
   on a **disjoint model family (`breaker_family != patcher_family`)** with
   executable repro proof, max `2` repair cycles, and 2-model consensus or Mode
   A adjudication on `DISPUTED` blocks.
7. **`AGENTS.md` Citation Lint:** Any added or materially extended workflow,
   script, or reference drawing on external literature/repos MUST update
   `SKILL.md` (`## Sources`), the relevant `references/*.md`, and `README.md`
   (`## Acknowledgments and Sources`) with verified identifiers and licenses.

---

## Anti-Patterns (Grounded in Pilots 1–6 & Literature)

- **Never harvest unlisted workspaces or raw unredacted logs:** Pilot 1 proved
  naive matching leaks 36 secrets/paths and triggers 87 false user-domain hits;
  enforce `workspaces.json` allowlisting and single-pass redaction.
- **Never patch decoys or 1-off stochastic noise:** Route personal preferences
  to `$RESEARCH_HARNESS_PROFILE` (`ROUTE_PRIVATE`), reject anti-cheat/invalid
  requests (`REJECT`), and keep baseline (`KEEP_BASE`) on `STOCHASTIC` flukes.
- **Never run heavy Arm 3 (`INV`/`DOM`) on deterministic code bugs:** Pilot 2
  showed Arm 2 fixes deterministic bugs 5.8× faster (21.4 s vs 124.3 s); reserve
  Arm 3 for open-ended `Steering` prose or stalled repairs.
- **Never edit coupled skills independently in separate runs:** Pilot 3 showed
  independent edits caused 79% bloat and drift (`co-writer` + `cite-check`);
  always use `--group` with one shared packet and emit `confounded` in Tier 3
  reflection unless individually probed.
- **Never bloat `SKILL.md` with uncapped appends:** Pilot 4 proved +100-line
  appends drop pass rate from 100% (compressed) to 50% while increasing cost.
- **Never invoke evolutionary search on prose or without Phase 7 audit:** Keep
  v1 evolutionary optimization strictly on deterministically scorable samples/code
  with hard iteration/time/cost caps and mandatory line-by-line Phase 7 audit.
- **Never allow global directional prompt injection (`GUIDANCE=1`) or partial
  file copies:** `Dream-RSI` Sec. 5.1 showed `GUIDANCE=1` degrades exploration;
  Pilot 2 showed partial copies break installer tests (always use `git worktree`).

---

## On-Demand Reference Index

Load only the reference file needed for the current stage:

- **`references/harvest-and-privacy.md`** — Stage 1 harvesters, dynamic Codex
  session discovery, WAL-safe Antigravity SQLite (`?mode=ro`), `workspaces.json`,
  deterministic attribution, contamination guards, redaction, `co-writer` boundary.
- **`references/diagnosis-and-patching.md`** — Stage 2 7-class taxonomy,
  `context/` + `EVIDENCE_BOUNDARY`, `TRUE`/`STOCHASTIC`, `Rejected`/`SensitiveToFiles`;
  Stage 3 Hybrid Proposer Router, `--group` single packet, simple v1
  evolutionary adapter + Phase 7 audit, Tier-0 Frozen Kernel + Meta-Replay.
- **`references/verification-and-breaker.md`** — Stage 4a 3-tier verification,
  Pilot 4 line budgets, `AGENTS.md` citation lint, `Experience Reflector`;
  Stage 4b Cross-Model Adversarial Breaker Gate, `test_reg_*.py`, Mode A triage.
- **`references/maintenance-contract.md`** — Zero-hardcoded runtime discovery,
  `harness/<name>/maintenance.json` schema, and `harness/co-writer/maintenance.json`.
- **`references/pilots-and-benchmarks.md`** — Empirical record of Pilots 1–6,
  operational lessons, two-layer Meta-Benchmark architecture, and excluded
  upstream benchmarks with license rationale.

---

## Sources

- **Dream-RSI:** T. Zheng, X. Wu, Z. Zhang, Z. He, C. Zhang, B. Coleman et al.
  (2026), *"Dream-RSI: Recursive Self-Improvement through Evolving Worlds"*,
  `arXiv:2609.14858`; `google-research/dream-rsi` @ `8ec35bd2` (Apache-2.0) and
  `zhengkid/Dream-RSI` @ `b92bc1ea` — adapted all-history replay accumulation
  and env-vs-repairable failure split; **evaluated-and-rejected** `GUIDANCE=1`
  injection and fixed `W × R` `TraceEnv` grids.
- **Google `Harness^2`:** R. Xu, Y. Chen, Z. CuiZhu, B. D. Mishra, Y. Ming,
  H. Yu, R. Han, C.-Y. Lee, & T. Pfister (2026), *"Harness^2: Recursive Agent
  Harnessing for an Open World"*, `arXiv:2610.14224` (CC BY 4.0);
  `google-research/harness2` @ `68688175` (Apache-2.0) — adopted two-level
  separation, `context/` + `EVIDENCE_BOUNDARY`, rollout isolation (`#112`),
  `RunnerExit` (`#122`), `SCRUB_ENV` (`#37`), `inputs_fingerprint` (`#76`),
  `INV`/`DOM` + `k=1` probing, and `Experience Reflector`; **rejected** `k>1`
  4k-rollout scaling.
- **AutoSaddler:** S. Park, W. Kim, R. Tan, J. Zhang, W.-S. Han et al. (2026),
  *"AutoSaddler: Automatic Harness Optimization with Durable Updates from Agent
  Execution Traces"*, NeurIPS 2026, `arXiv:2608.23041`; `microsoft/AutoSaddler`
  @ `bb0217ae` (`v0.2.0`, MIT; V1 adapted from `gepa-ai/gepa`, MIT) — adapted
  `Capability`/`Steering` phase lock, `TRUE`/`STOCHASTIC`, `SensitiveToFiles`,
  `EvoDAG`, and anti-cheat verification; **rejected** `max_rollouts=30000`.
- **`tigerless-labs/autoharness`:** `tigerless-labs/autoharness` @ `9e75f564`
  (plugin `v0.6.0` / tag `v0.2.5`, MIT) — adapted propose-only/promoter boundary,
  single-pass `redaction_rules.toml`, `absorbed_into` folding, and `use`/`view`/
  `patch` telemetry; **rejected** Claude-only hooks, 25-line cap, auto-eviction.
  *(Disambiguation: unrelated to DeepMind's `AutoHarness`, X. Lou et al., 2026,
  `arXiv:2603.03329`.)*
- **Local AlphaEvolve & Evolutionary Coding:** `biprateep/we-have-alphaevolve-at-home`
  (`v0.3.0`, `c04fd825`, Apache-2.0); A. Novikov, N. Vũ et al. (2025),
  *"AlphaEvolve"*, `arXiv:2506.13131`; E. Aygün, A. Belyaeva et al. (2026),
  *"An AI system to help scientists write expert-level empirical software"* (ERA),
  *Nature* **654**(8120):909–916, `doi:10.1038/s41586-026-10658-6` — bounded
  deterministic evolutionary adapter + Phase 7 audit; `shared/llm_backends/`.
- **Internal Lineage & Benchmark Motivation:** `harness/co-writer/` (`v1.1.0`,
  MIT) for external-store, transcript-harvester, contamination, and `Rejected`
  ledger patterns; S. Kapoor et al. (2025), *"Holistic Agent Leaderboard"*
  (`arXiv:2510.11977`, HAL/CORE-Bench) for harness-sensitivity motivation only.
