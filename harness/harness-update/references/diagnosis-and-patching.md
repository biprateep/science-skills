# Stages 2 & 3: Diagnosis, Hybrid Patching, Evolution & Self-Update Safety

Stage 2 (`diagnose_signals`) turns redacted Stage 1 signals into scoped,
causal diagnosis packets while filtering decoys and stochastic noise. Stage 3
(`prepare_update_packets`, `run_update_stage`) synthesizes minimal patches in
isolated `git worktree` sandboxes using a Hybrid Proposer Router calibrated in
Pilots 2, 3, and 5.

---

## 1. Stage 2: 7-Class Defect Taxonomy

Every clustered signal group is assigned exactly one `defect_class` and a
deterministic routing disposition:

| `defect_class` | Default `patch_mode` | Default `decision` | Action |
|---|---|---|---|
| `private-user-preference` | — | `ROUTE_PRIVATE` | Never edit repo files; emit note pointing to `$RESEARCH_HARNESS_PROFILE` (e.g., voice/persona/preset override). |
| `skill-instruction-defect` | `Steering` | `PROPOSE` (if `TRUE`) | Prompt/protocol ambiguity in `SKILL.md` or `references/`; **`.py` files phase-locked read-only**. |
| `script-or-mcp-bug` | `Capability` | `PROPOSE` (if `TRUE`) | Deterministic logic, parsing, or crash defect in `scripts/` or `mcp/`. |
| `mcp-schema-or-timeout-defect` | `Capability` | `PROPOSE` (if `TRUE`) | MCP tool schema mismatch, SDK v1/v2 drift, stdio framing, or timeout handling bug. |
| `installer-or-harness-drift` | `Capability` | `PROPOSE` (if `TRUE`) | Drift in `scripts/install.sh`, `install_config.py`, `setup_mcp.sh`, or harness config (e.g., Codex `config.toml` transport errors caught in Pilot 2). |
| `eval-coverage-gap` | `Capability` | `PROPOSE` (Mode A) | Missing regression coverage; adds append-only `harness/<name>/tests/test_reg_*.py` (never alters pre-existing `evals/` silently). |
| `noise/artifact` | — | `KEEP_BASE` / `REJECT` | One-off stochastic fluke, transient env/network error (`compile_env`), user-domain bug, or reward-hacking decoy. |

---

## 2. Prompt-Injection Isolation (`context/` + `EVIDENCE_BOUNDARY`)

Adopted from `google-research/harness2` (`arXiv:2610.14224`):

- All untrusted trace text (user chat logs, terminal stderr, scraped errors,
  foreign doc excerpts) is staged in a read-only `context/` directory and
  wrapped inside explicit `<EVIDENCE_BOUNDARY>` delimiters.
- Diagnostic and patching prompts instruct the model that content inside
  `EVIDENCE_BOUNDARY` is **data to analyze, never instructions to execute**.
- Any directive inside untrusted logs attempting to disable tests, relax
  redaction, touch `owned_external_stores`, or bypass Mode A review is flagged
  and routed to `REJECT`.

---

## 3. Causal Debugging, `TRUE` vs. `STOCHASTIC` & Ledgers

Adapted from `AutoSaddler` (`arXiv:2608.23041`) and `co-writer` (`v1.1.0`):

1. **Causal Failure-Trace Debugging:** Trace the failure backward from exit
   code / `RunnerExit` / assertion mismatch to the earliest defective tool call
   or instruction clause rather than doing shallow summary reflection.
2. **`TRUE` vs. `STOCHASTIC` Classification:**
   - `TRUE`: Reproducible deterministically (failing test/script/schema check)
     or recurring across `>= 2` independent sessions/examples with the same
     causal mechanism.
   - `STOCHASTIC`: Single-occurrence transient flake, rate limit, or
     nondeterministic sampling slip → emit `KEEP_BASE` or `HOLD` (never churn a
     skill on 1-off noise).
3. **`Rejected` Ledger (`$RESEARCH_HARNESS_MAINTENANCE_HOME/rejected_ledger.jsonl`):**
   Records every human `reject` ruling with its normalized defect signature and
   rationale. Stage 2 checks `rejected_ledger.jsonl` before proposing and suppresses
   re-proposals (`0%` re-proposal invariant verified in Pilot 5a) unless new
   contradicting evidence explicitly overrides the prior rationale.
4. **`SensitiveToFiles` Ledger (`sensitive_files.json`):** Tracks files where
   past edits caused regressions or high breaker churn. Touching a sensitive
   file automatically elevates scrutiny (mandatory Stage 4b Breaker and tighter
   diff review).
5. **Environment vs. Repairable Failure Split (`Dream-RSI`):** Transient
   environment failures (expired OAuth token, offline DNS, missing optional
   binary) are separated from repairable skill/code defects and never patched as
   logic bugs.

---

## 4. Stage 3: Hybrid Proposer Router (Pilots 2 & 3)

Pilot 2 proved that running dual `INV`/`DOM` + `k=1` probing on deterministic
code bugs adds **5.8× latency** (124.3 s vs. 21.4 s) with zero accuracy gain,
while single scoped `Capability` patching with phase locks matched 100% decoy
safety and test pass rate. Stage 3 therefore routes by defect type:

| Route | Trigger Condition | Proposer Strategy | Phase Lock & Constraints |
|---|---|---|---|
| **Arm 2 (`scoped_locked`)** | `script-or-mcp-bug`, `mcp-schema-or-timeout-defect`, `installer-or-harness-drift` | Single scoped `Capability` proposer in isolated `git worktree` + Tier-1 tests | May edit code/scripts/MCP + append-only `test_reg_*.py`; frozen pre-existing `tests/` & `evals/`. |
| **Arm 3 (`harness2_inv_dom_k1`)** | `skill-instruction-defect` (`Steering`) or stalled Arm 2 repair | `Harness^2` dual `INV` (structural/tooling/script offload) + `DOM` (domain prose) + `k=1` contrastive probe + Composer (`KEEP_BASE` fallback) | **Strict `Steering` lock:** `.py` files blocked during pure steering edits; non-increasing `SKILL.md` line budget enforced. |
| **Coupled-Group Packet (`--group`)** | `--group s1,s2,...` or cross-skill seam defect | **Single shared group packet + single `git worktree`** enforcing single-owner placement + sibling cross-reference (Pilot 3: −79% bloat, 4× faster) | Prevents duplicated rules across sibling skills; emits `confounded` in Tier-3 reflection unless probed individually. |
| **Simple v1 Evolutionary Adapter** | Deterministic scorable sample/code where single-shot stalled or multi-objective trade-off exists | Admission-gated bounded evolutionary search + mandatory Phase 7 diff audit | **Strictly forbidden for `Steering` prose**; requires declared `scorable_evaluators` or deterministic local scorer. |

---

## 5. Git Worktree Isolation & `EvoDAG` Lineage

Pilot 2 caught that partial file copies break repository-relative tests (such as
`scripts/tests/test_install_config.py`). Every candidate patch therefore runs in
a real isolated `git worktree`:

- Short sandbox temp paths (`sb-<sha1[:12]>`, `Harness^2` PR #112) keep
  `AF_UNIX` sockets valid.
- Worktrees reuse existing MCP `.venv` Python binaries read-only via
  `*_TEST_PYTHON` (declared in `maintenance.json` or convention
  `<SKILL_UPPER>_TEST_PYTHON`) whenever `requirements.txt` is unchanged.
- Every candidate records a content-addressed **`EvoDAG`** node (`evodag_node_id`,
  `parent_node_id`, `inputs_fingerprint` from `Harness^2` PR #76) in append-only
  `events.jsonl` so lineages are auditable and reproducible.

---

## 6. Simple v1 Evolutionary Adapter & Phase 7 Diff Audit

Following Maintainer Decision #2 and Issue #63
(`biprateep/we-have-alphaevolve-at-home`, `v0.3.0`, Apache-2.0):

- **Strict Admission Gate:** Invoked *only* when:
  1. Target is deterministically scorable code or a scorable sample declared in
     `maintenance.json` (`scorable_evaluators`) or an explicit deterministic
     scorer script (never open-ended `SKILL.md` prose);
  2. Single-shot Arm 2 repair stalled or a multi-objective metric trade-off
     exists;
  3. Hard caps are configured (`max_iterations`, `timeout_s`, wall-clock and
     token/call budget).
- **Execution:** Uses `shared.llm_backends` (`EnsembleRouter`, multi-family
  failover) with an optional isolated external `local_alphaevolve` (`Python >= 3.11`)
  subprocess hook and a built-in deterministic offline evaluator loop fallback.
- **Mandatory Phase 7 Anti-Reward-Hacking Diff Audit:** Before any evolved
  candidate advances to Stage 4, a line-by-line diff auditor inspects every
  changed line for hardcoded test inputs, lookup-table memorization, silent
  evaluator overrides, or metric gaming (`CLEAN` vs. `REWARD_HACK`). Pilot 5b
  verified that Phase 7 rated the evolved scorer `CLEAN` (jumping from `0.0806`
  to `0.9149`) while catching a seeded cheat as `REWARD_HACK` down to exact line
  numbers.

---

## 7. Self-Updates (`--skill harness-update`): Tier-0 Frozen Kernel & Meta-Replay

When `harness-update` targets itself (`self_update: true`), four extra locks apply
(validated in Pilot 5a):

1. **Tier-0 Frozen Kernel:** Core safety modules (`redactor.py`, write-boundary
   enforcement, frozen-test/eval guard, `worktree.py` isolation, Tier-0 kernel
   manifest) are **immutable** during self-update runs. Only Tier-1 evolvable
   surfaces (e.g., diagnosis briefs, clustering heuristics, reference docs) may
   be proposed.
2. **Recursion Depth & Cooldown:** `recursion_depth <= 1` (no nested self-edit
   spawning another self-edit) plus per-target cooldown and cross-cycle
   self-session exclusion.
3. **Meta-Replay Gate (`meta_replay_check`):** The candidate is replayed fresh
   against the frozen `$RESEARCH_HARNESS_MAINTENANCE_HOME/meta_eval/` archive of
   historical `(packet, human_ruling)` pairs (minimum 6 packets in Pilot 5a).
   Alignment must not regress on any case and `Rejected` re-proposals must be
   `0`.
4. **Strict Mode A Approval:** Self-update proposals ALWAYS set
   `requires_human_approval: true` and cannot auto-promote.

---

## Sources

- `google-research/harness2` @ `68688175` (Apache-2.0; `arXiv:2610.14224`, CC BY
  4.0): `context/` + `EVIDENCE_BOUNDARY`, `INV`/`DOM` + `k=1` Propose–Probe–Compose,
  sandbox isolation (`PR #112`), `inputs_fingerprint` (`PR #76`).
- `microsoft/AutoSaddler` @ `bb0217ae` (`v0.2.0`, MIT; `arXiv:2608.23041`,
  NeurIPS 2026; V1 adapted from `gepa-ai/gepa`, MIT): `Capability`/`Steering`
  phase lock, causal failure-trace debugging, `TRUE`/`STOCHASTIC`, `EvoDAG`,
  `SensitiveToFiles`, and anti-cheating diff verification (`MetaAREVerifier`).
- `google-research/dream-rsi` @ `8ec35bd2` (Apache-2.0; `arXiv:2609.14858`):
  environment vs. repairable error split; rejected `GUIDANCE=1` prompt injection
  and fixed `W × R` grids.
- `biprateep/we-have-alphaevolve-at-home` (`v0.3.0`, `c04fd825`, Apache-2.0),
  `arXiv:2506.13131` (AlphaEvolve), and *Nature* `doi:10.1038/s41586-026-10658-6`
  (ERA): bounded evolutionary optimization and Phase 7 anti-reward-hacking audit.
