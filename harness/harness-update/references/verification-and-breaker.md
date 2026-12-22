# Stages 4a & 4b: 3-Tier Verification, Adversarial Breaker & Promotion

Every candidate worktree must pass Stage 4a (`verify_candidate`) and—when
applicable—Stage 4b (`run_adversarial_breaker`) before `export_proposal` emits a
promotion packet for Mode A human adjudication (`record_ruling`).

---

## 1. Stage 4a: 3-Tier Verification Pipeline

### Tier 1 — Offline Deterministic Gates (Mandatory for All Patches)

Executed inside the isolated `git worktree` (never on partial file copies):

1. **Shared Evaluation Validation & Calibration:**
   - `python3 -m evaluation validate --require-coverage`
   - `python3 -m evaluation run --runner replay --repeats 2` (validates fixture
     and grader plumbing; never reported as agent quality)
   - `python3 -m evaluation compare` (must exit `0` on unchanged `evals/`;
     exits `1` or `2` trigger rejection/rollback)
2. **Unit & Regression Test Suites:**
   - `pytest --import-mode=importlib evaluation/tests evals/tests harness/*/evals/tests docs/tests -q`
   - Skill-specific `harness/<name>/tests/` and `scripts/tests/` for touched
     targets.
   - Any newly added append-only `harness/<name>/tests/test_reg_*.py` MUST be
     verified to **fail on `HEAD`** and **pass on the candidate worktree**.
3. **Code Style & Static Checks:**
   - `python3 harness/code-style/scripts/check_code_style.py` on every modified
     or newly added Python file (`0` errors, `<= 80` columns, type annotations).
   - `ruff` / `mypy` where configured.
4. **Worktree-Safe MCP & Installer Verification:**
   - For skills shipping `mcp/server.py`: `setup_mcp.sh --dry-run` in isolated
     temp `HOME` / config dirs, plus `verify_mcp.sh` with `*_TEST_PYTHON`
     pointing read-only to the primary `.venv` when `requirements.txt` is
     unchanged (or an offline wheelhouse when changed).
   - For `scripts/install*` changes: isolated temp `HOME`, `CLAUDE_CONFIG_DIR`,
     `GEMINI_CONFIG_DIR`, `CODEX_HOME`, and `RESEARCH_HARNESS_MAINTENANCE_HOME`.
   - Remind the user on MCP server edits that **live stdio MCP servers reload
     at the next harness session start**.
5. **Pilot 4 Line-Budget Enforcement:**
   - New `SKILL.md`: **`lines_after <= 350`**.
   - Grandfathered existing `SKILL.md`: **`lines_after <= max(350, lines_before)`**
     (7 of 9 original skills span 365–478 lines; zero upward drift permitted).
   - Reference files (`harness/<name>/references/*.md`): **`<= 400` lines/file**
     and **`<= 2,000` lines total per skill**.
   - Enforce budget headroom via `absorbed_into` umbrella folding (adapted from
     `tigerless-labs/autoharness`), moving detail into `references/`, or
     offloading deterministic rules into scripts (`Harness^2` C1–C8 principle).
6. **Anti-Cheating & Frozen-Surface Audit:**
   - Reject any diff touching pre-existing `tests/` or `evals/` files (unless
     explicitly staged in a separate Mode A eval-update packet with `HEAD`
     re-baseline).
   - Scan diffs for eval-ID branching, fixture-string hardcoding, `pytest.skip`
     injections, or `redactor` bypasses.
7. **`AGENTS.md` Citation-Acknowledgment Lint:**
   - When a diff introduces or materially adapts external papers, repositories,
     benchmarks, or APIs, verify matching verified entries exist in
     `SKILL.md` (`## Sources`), the touched `references/*.md`, and `README.md`
     (`## Acknowledgments and Sources`), including license and scope-of-use
     statements.

### Tier 2 — All-History Replay ("Dreaming") & Contrastive Probing

Adapted from `Dream-RSI` (Table 2: all-history accumulation `1.90` vs.
current-round-only `1.59`) and `Harness^2` (`k=1` contrastive probe):

- Replay the candidate against the append-only private
  `$RESEARCH_HARNESS_MAINTENANCE_HOME/regression_pool/` across **all** prior
  historical failure fixtures (not only the triggering session) to catch
  oscillation and regressions.
- For `Steering` prose edits lacking deterministic unit tests, run a `k=1`
  contrastive probe (base vs. candidate in isolated sandboxes) plus a
  held-out canary check (never exposed in proposer `context/`, guarded by a
  leak tripwire). If the candidate does not clearly beat base, Composer emits
  `KEEP_BASE`.

### Tier 3 — Post-Adoption Telemetry & `Experience Reflector`

Adapted from `tigerless-labs/autoharness` (`use`/`view`/`patch`/`reused_gen`)
and `Harness^2` (`Experience Reflector`):

- After human adoption, subsequent Stage 1 harvests track observational
  adherence (`use`, `view`, `patch`, `reused_gen`), MCP error rates, and
  `co-writer` mean edit distance (read-only via `status_cmd`).
- `Experience Reflector` classifies each adopted patch's downstream effect as:
  - `helped` | `hurt` | `no observed effect` | `confounded` | `NO_ENTRY`.
- **Coupled-Group Rule (Pilot 3):** When `--group` edited multiple sibling
  skills simultaneously without individual probing, `Experience Reflector` MUST
  emit `confounded` for each member rather than fabricating per-file credit.
- A `hurt` verdict, `pytest` failure, or `evaluation compare` exit `1`/`2`
  triggers a rollback recommendation.

---

## 2. Stage 4b: Cross-Model Adversarial Breaker Gate (Pilot 6)

Pilot 6 proved that subtle bugs (edge-case JSON handling, redactor leak bypass,
and BibTeX synthesis contract violations) slip past happy-path unit tests
(`3/3` subtle defects caught by cross-model breakers).

### When Stage 4b Is Mandatory

- All `Capability` patches (scripts, MCP servers, installers)
- All `--group` coordinated multi-skill updates
- All self-updates (`--skill harness-update`)
- Any edit touching a file listed in `sensitive_files.json`
- *(Optional/skipped only for trivial doc typos with explicit `SKIPPED` status)*

### Breaker Contract & Operational Rules

1. **Strict Cross-Family Separation:** Select `breaker_family != patcher_family`
   via `shared.llm_backends.canonical_family` (for example, `claude` patcher
   checked by `codex` or `agy` breaker). When `agy` runs headless as breaker,
   isolate it in an empty `0o555` working directory (Pilot 6: 7× speedup to
   16.8 s, preventing tool-loop timeouts) with `BROWSER=false` and
   `AuthCircuitBreaker`.
2. **Executable Proof Requirement:** The breaker receives the diff, contract,
   and target files and must return either:
   - `PASS` (no concrete counterexample found), OR
   - `BLOCK` backed by an **executable failing test/command** (for code/MCP) or
     a **line-numbered contract violation** (for `SKILL.md`/docs). Vague style
     critiques without repro proof are rejected as invalid blocks.
3. **Bounded Repair Loop (`max 2 repair cycles`):**
   - On `BLOCK`, the patcher repairs the candidate inside the worktree and
     re-runs Tier 1 + the breaker's failing test.
   - If repaired within `<= 2` cycles (`status: "REPAIRED"`), the breaker's
     repro **graduates permanently** into an append-only
     `harness/<name>/tests/test_reg_<slug>.py` regression file.
4. **False-Positive Guard (`DISPUTED` Adjudication):**
   - Pilot 6 Case 4 (`scripts/install_config.py::read_json` control) showed one
     model (`claude`) returned `PASS` while another (`codex`) emitted a
     questionable `BLOCK`.
   - When the patcher disputes a `BLOCK` (or when a block challenges an
     intended spec boundary), escalate to **2-model Breaker consensus** (third
     independent family if available) or mark `status: "DISPUTED"` for explicit
     **Mode A human adjudication**—never auto-drop or auto-force a disputed
     change.

---

## 3. Hybrid Governance: Mode B-Staged + Mode A Promotion

| Action | Mode | Human Sign-Off Required? |
|---|---|---|
| Stage 1 harvest, Stage 2 diagnosis, Stage 3 worktree patch, Stage 4a/4b verification, `proposal.md`/`proposal.json` export | Mode B-Staged | No (read-only on `main`; isolated worktree) |
| Private append-only `regression_pool/` fixture capture | Mode B-Staged | No (strictly outside git) |
| Merging any proposal to `main` (`adopt \| test \| hold \| reject`) | **Mode A** | **Yes (mandatory)** |
| Self-update (`--skill harness-update`) or staged edits to `evals/manifest.json` / pre-existing tests | **Strict Mode A** | **Yes (mandatory + Meta-Replay)** |

`record_ruling` records the human decision in `proposal.json`, appends rejected
signatures to `rejected_ledger.jsonl`, updates `sensitive_files.json`, and archives
`(packet, human_ruling)` into `meta_eval/` for future Meta-Replay checks.

---

## Sources

- `google-research/dream-rsi` @ `8ec35bd2` (Apache-2.0; `arXiv:2609.14858`):
  all-history replay accumulation (Table 2).
- `google-research/harness2` @ `68688175` (Apache-2.0; `arXiv:2610.14224`, CC BY
  4.0): `Experience Reflector` (`helped|hurt|no observed effect|confounded` +
  `NO_ENTRY`), C1–C8 script offload, and `SKILL.md` length degradation (Table 6).
- `tigerless-labs/autoharness` @ `9e75f564` (MIT): `absorbed_into` folding,
  `last_run.json` anti-silence reporting, and `use`/`view`/`patch`/`reused_gen`
  telemetry.
- `microsoft/AutoSaddler` @ `bb0217ae` (`v0.2.0`, MIT; `arXiv:2608.23041`):
  `SensitiveToFiles` and anti-cheating verification (`MetaAREVerifier`).
- Issue #9 Pilot 4 (`SKILL.md` compression ablation) and Pilot 6 (Cross-Model
  Adversarial Breaker Gate).
