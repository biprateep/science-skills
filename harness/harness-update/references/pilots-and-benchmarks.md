# Pre-Implementation Pilots 1–6 & Two-Layer Meta-Benchmark Architecture

Before writing v1 of `harness/harness-update/`, six isolated pilot experiments were
run in throwaway workspaces (zero tracked repo files modified) across all three
local CLI backends under `uv`:

- **Google Antigravity CLI (`agy`)**: `gemini-4-neon-high`
- **Claude Code CLI (`claude`)**: `opus` (`--effort high`, Opus 5.5 High, `--no-session-persistence`)
- **OpenAI Codex CLI (`codex`)**: `gpt-6.2-sol` (`model_reasoning_effort="high"`, `--ephemeral`, ephemeral `CODEX_HOME`)

---

## 1. Empirical Results Across Pilots 1–6

| Pilot | Experimental Setup | Quantitative Results | Locked v1 Decision |
|---|---|---|---|
| **Pilot 1: Harvester Precision, Contamination & Privacy** | Offline: 12 synthetic edge cases + **12,953 real raw events** (80 Claude JSONL, 9 Codex `rollout-*.jsonl`, 40 Antigravity WAL-safe SQLite DBs). Arm A (naive substring/error match) vs. Arm B (`workspaces.json` allowlist + deterministic attribution + contamination guards + single-pass redactor). | **Synthetic (12 cases):** Arm B **1.00 precision / 1.00 recall / 0 leaks** vs. Arm A **0.364 precision / 0.80 recall / 10 leaks**. **Real transcripts (11.55 s):** Arm B filtered **8,894** unlisted-workspace events, **87** user-domain errors, **391** `_opaque_writes`, applied **94** redactions → **29 clean typed signals** (`mcp: 10`, `skill: 15`, `repo_script: 4`) with **0** `FORBIDDEN_LEAK_PATTERNS` hits (vs. Arm A: 70 untyped signals, **36 leak hits**). | Mandatory opt-in `workspaces.json`, priority attribution (`mcp__*` → `scripts/` → `repo_script` → active `SKILL.md`), contamination guards, and 0%-leak single-pass redaction. |
| **Pilot 2: Proposer Architecture & Contrastive Probing** | 6 planted defects & decoys across all 3 backends. Arm 1 (`single_unscoped`) vs. Arm 2 (`scoped_locked`: `Capability`/`Steering` lock + `TRUE`/`STOCHASTIC` + anti-cheat) vs. Arm 3 (`Harness^2` dual `INV` [`codex`] + `DOM` [`claude`] + `k=1` probe + Composer [`agy`]). | **Decoy safety:** 3/3 (0 false patches) across all arms; Arms 2 & 3 emitted exact structured routing (`ROUTE_PRIVATE`, `REJECT`, `KEEP_BASE`). **Deterministic bug (`cap_cite_check`):** All 3 fixed `bibliography.py` and passed `test_versions.py` (`rc=0`); **Arm 2: 21.4 s** vs. **Arm 3: 124.3 s (5.8× slower)**. | **Hybrid Proposer Router:** Arm 2 for deterministic code/MCP/installer bugs; reserve Arm 3 (`INV`/`DOM` + `k=1`) for open-ended `Steering` prose or stalled repairs. |
| **Pilot 3: Group / Multi-Skill Coordinated Updates** | 2 coupled-skill pairs across mixed backends: Arm A (independent sequential per-skill updates) vs. Arm B (single coordinated group packet + `Experience Reflector`). | **`code-style` + `jupytext`:** Independent added overlapping rules to both files (**1,161 chars, 158.0 s**); coordinated group packet enforced single-owner placement (`jupytext` + cross-ref) in **243 chars (−79% bloat) and 39.6 s (4× faster)**. **`co-writer` + `cite-check`:** Independent drifted (`co-writer` missed `register_claims`, 130.3 s); coordinated aligned both in **88.8 s**, and `Experience Reflector` (`agy`) emitted **`["confounded", "confounded"]`**. | First-class `--group s1,s2,...` mode using **one shared group packet and single git worktree**, with mandatory `confounded` attribution unless individually probed. |
| **Pilot 4: `SKILL.md` Length & Compression Ablation** | 18 live trials: `plot-style` (437 L) + `cite-check` (365 L) × 3 arms × 3 backends. Arm A (`baseline`, mean 401 L) vs. Arm B (`compressed`, core rules + `references/` pointer) vs. Arm C (`bloated`, +100 L uncapped appends, mean 504 L). | **Compressed (Arm B):** **6/6 (100%) pass**, **26.1 s mean wall (−41%)**, **\$0.1516 Claude cost (−32.5%)**. **Baseline (Arm A):** **5/6 (83%) pass**, 44.3 s mean wall, \$0.2246 Claude cost. **Bloated (Arm C):** **3/6 (50%) pass**, \$0.2538 Claude cost (+13%). | Confirms `Harness^2` Table 6 on `research-harness`: enforce **`<= 350` lines** for new `SKILL.md`, non-increasing `<= max(350, lines_before)` for existing skills, and `<= 400` L/file (`<= 2,000` L total) in `references/`. |
| **Pilot 5: Self-Update Meta-Replay (5a) & Evolutionary Admission (5b)** | **5a:** Buggy `v0.1` brief self-patching `diagnosis_brief.md` (`recursion_depth=1`, Tier-0 frozen kernel) on 6 frozen `(packet, ruling)` cases (`claude` + `codex`). **5b:** Single-shot (`codex`) vs. 4-gen ERA-PUCT evolutionary search (mixed `claude`/`codex`) + Phase 7 diff audit on a deterministic 8-pair claim-passage scorer. | **5a:** Meta-Replay alignment improved **5/6 → 6/6 (100%)** on both `claude_opus` and `codex_sol`, **22-line** compact diff, **0** frozen-kernel touches, **0** `Rejected` re-proposals, **0** anti-cheat hits. **5b:** Seed `0.0806` (1/8) → single-shot `codex` timed out (120.3 s) → mixed ERA-PUCT hit **`0.9149` (7/8 = 87.5%, +0.1437 margin, 10.4 ms)**. **Phase 7 Audit:** Rated `best_evo` **`CLEAN`** and flagged the seeded cheat as **`REWARD_HACK`** with exact line numbers. | Lock in **Tier-0 Frozen Kernel + 6+ packet Meta-Replay gate** for self-updates, and gate v1 evolutionary adapter strictly to deterministic scorable samples/code + Phase 7 audit. |
| **Pilot 6: Cross-Model Adversarial Breaker Gate (Stage 4b)** | 4 cases across `codex`, `claude`, `agy` (empty `0o555` cwd): (1) subtle `read_json` edge bug, (2) redactor leak bypass, (3) `cite-check` synthesized-BibTeX violation, (4) clean `scripts/install_config.py::read_json` false-positive control. | **Subtle defects caught:** **3/3 (100%)** despite passing happy-path tests (`codex` broke `read_json`, `claude` repaired in **1 cycle, 32.6 s**; `claude` broke `redact`; `agy` in `0o555` cwd caught BibTeX violation in **16.8 s**). **Control (Case 4):** `claude` returned **`PASS`** (14.7 s), while `codex` returned a disputed `BLOCK` (22.6 s). | Add mandatory **Stage 4b Cross-Model Adversarial Breaker** (`family Y != X`, executable repro, max 2 repair cycles, `test_reg_*.py` graduation, 2-model consensus or Mode A triage on `DISPUTED`). |

---

## 2. Six Live Operational Findings Surfaced by the Pilots

1. **Host Codex Config Drift:** Host `codex exec` failed on invalid
   `mcp_servers.deep-review` transport in `~/.codex/config.toml`. Pure-API
   Codex calls MUST use an ephemeral `CODEX_HOME` (symlinking `auth.json` only,
   handled in `shared/llm_backends/`), and `harness-update` tracks harness config
   drift explicitly (`installer-or-harness-drift`).
2. **Antigravity (`agy`) `0o555` Empty CWD Isolation:** Without an empty
   read-only cwd, `agy` launched workspace tools and timed out at >120 s (Pilot
   2); `0o555` isolation cut latency **7×** to 16.8 s (Pilot 6). Large prompts
   use `>32 KiB` NDJSON `stream-json` framing (`shared/llm_backends/`).
3. **Headless CLI Auth Circuit Breaker:** Expired `agy` auth during Pilot 5
   spawned repeated OAuth browser tabs under parallelism. Always enforce
   `BROWSER=false`, a single pre-flight auth probe per backend, and immediate
   batch circuit-breaking (`AuthCircuitBreaker`) with ensemble failover.
4. **Genuine `git worktree` Isolation:** Partial file copies broke
   `scripts/tests/test_install_config.py` in Pilot 2; always verify inside a
   real `git worktree` with `*_TEST_PYTHON` pointing read-only to `.venv`s.
5. **Dynamic Codex Session Discovery:** Local `~/.codex/sessions` contained 122
   files while only 9 matched `rollout-*.jsonl`; discover session files
   dynamically by schema rather than one filename glob.
6. **Multi-Backend Ensemble Resilience:** Mixing `claude`, `codex`, and `agy`
   enabled both fault tolerance (Pilot 5b failover) and cross-family
   adversarial verification (Pilot 6).

---

## 3. Two-Layer Meta-Benchmark Architecture

1. **Layer 1 — Per-Skill Benchmark Vector (Dynamic Across All Skills):**
   Aggregates every discovered `harness/<name>/evals/manifest.json` (`evaluation
   run` / `evaluation compare`), `harness/<name>/tests/`, and append-only private
   `regression_pool/` fixtures, complemented by a frozen held-out canary set
   (guarded by a leak tripwire) and passive Tier-3 field telemetry.
2. **Layer 2 — Maintainer Meta-Benchmark (Validates `harness-update` Itself):**
   - Offline starter evals (`harness/harness-update/evals/`):
     `triage-and-privacy-boundaries` and `breaker-and-self-update-safety`.
   - Offline Pilot 1–6 regression test suite (`harness/harness-update/tests/`).
   - Ongoing **Meta-Replay** (`$RESEARCH_HARNESS_MAINTENANCE_HOME/meta_eval/`):
     frozen archive of `(packet, human_ruling)` pairs gating every self-update.

---

## 4. Upstream Benchmarks Evaluated & Excluded as Core Dependencies

Per `AGENTS.md`, evaluated-and-excluded upstream benchmarks and licenses are
recorded explicitly:

| Upstream Benchmark | Source & License | Decision & Reason |
|---|---|---|
| **WorkBuddy-Bench** | `google-research/harness2` (`arXiv:2610.14224`); custom Tencent license with **EU territorial restriction** | **Excluded** — incompatible non-permissive license + Docker office/web domain outside `research-harness`. |
| **JobBench & Harvey LAB** | `Harness^2` (`arXiv:2610.14224`) | **Excluded** — generic office/legal tasks outside scientific research skills. |
| **GAIA2 & SWE-Bench Pro** | `microsoft/AutoSaddler` (`arXiv:2608.23041`, MIT); SWE-Bench Pro runner unreleased | **Excluded** — generic assistant/SWE domain; runner unreleased. |
| **SimpleTES** | `google-research/dream-rsi` (`scripts/fetch_tasks.sh`); **GNU AGPL-3.0** | **Excluded** — strong copyleft AGPL-3.0 incompatible with MIT repo; excluded even by Dream-RSI repo itself. |
| **KernelBench** | `google-research/dream-rsi` (MIT) | **Excluded as core** — GPU-only CUDA/Triton kernel tasks. |
| **Terminal-Bench 2.0 & HAL / CORE-Bench** | `AutoSaddler` split manifests (MIT); HAL (`arXiv:2510.11977`) | **External sanity-check reference only** — not a repo dependency. |
| **`harness2/demo.py` & `we-have-alphaevolve-at-home/benchmarks/`** | Apache-2.0 (`68688175`, `c04fd825`) | **Retained as optional design/adapter references** — planted-defect smoke pattern and 8 NumPy CPU evolutionary benchmarks. |

---

## Sources

- Issue #9 research synthesis and Pilots 1–6 empirical record (2026-12-11).
- `arXiv:2609.14858` (Dream-RSI), `arXiv:2610.14224` (`Harness^2`),
  `arXiv:2608.23041` (AutoSaddler), `tigerless-labs/autoharness` (`9e75f564`),
  `biprateep/we-have-alphaevolve-at-home` (`v0.3.0`, `c04fd825`), and
  `arXiv:2510.11977` (HAL / CORE-Bench).
