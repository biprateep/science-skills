# Stage 1: Signal Harvesting, Attribution, Contamination & Privacy

Stage 1 collects real failure evidence and user-supplied context into a typed,
redacted signal stream (`assets/schemas/signal.schema.json`) stored strictly
outside git under `${RESEARCH_HARNESS_MAINTENANCE_HOME:-$HOME/.research-harness/maintenance}/`.
No raw transcript, user path, or credential ever enters git or leaves Stage 1
unredacted.

---

## 1. Private Maintenance Store Layout

```text
$RESEARCH_HARNESS_MAINTENANCE_HOME/   # default: ~/.research-harness/maintenance/
├── workspaces.json                 # Opt-in workspace allowlist (schema_version 1.0.0)
├── signals.jsonl                   # Append-only redacted Stage 1 signals
├── excluded_session_ids.jsonl      # Self-session IDs excluded to prevent feedback loops
├── rejected_ledger.jsonl           # Persistent Rejected rulings (anti-oscillation)
├── sensitive_files.json            # AutoSaddler-style SensitiveToFiles fragility map
├── regression_pool/                # Append-only private replay fixtures ("dreaming")
├── meta_eval/                      # Frozen (packet, human_ruling) pairs for self-updates
└── proposals/<proposal_id>/        # proposal.json, proposal.md, redacted diffs
```

`scripts/install.sh` automatically registers the `research-harness` clone in
`workspaces.json` with `role: "research-harness-repo"` and `source: "installer"`.
Every external project workspace is **strictly opt-in** via
`harness_update.py init --workspace <path>` or the `init_workspace` MCP tool.
`scripts/uninstall.sh` NEVER deletes `$RESEARCH_HARNESS_MAINTENANCE_HOME`.

---

## 2. Signal Sources & User-Supplied Scoping Context

`harvest_signals` and `record_signal` unify nine typed sources (`source` enum in
`signal.schema.json`):

1. **`user_context` (`--context-file`, `--context-text`, `--example`):** Explicit
   scoping files, inline notes, and failing/desired example artifacts provided by
   the user during an on-demand `harness-update` run.
2. **`chat_log` (`--chat-log`):** User-supplied conversation exports (JSONL,
   JSON, or Markdown) scoped to the current run; subjected to the same
   contamination guards and single-pass egress redactor.
3. **`log` (`harness_update.py log` / `record_signal`):** Portable manual or
   agent-recorded failure/feedback signals across any harness.
4. **`claude`:** Claude Code session JSONL transcripts under
   `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects/`.
5. **`codex`:** OpenAI Codex CLI session logs under
   `${CODEX_HOME:-$HOME/.codex}/sessions/`.
   - **Dynamic Session Discovery (Pilot 1 / Operational Finding #5):** Never
     hardcode a single filename glob such as `rollout-*.jsonl`. Pilot 1 observed
     122 session files under `~/.codex/sessions` where only 9 matched
     `rollout-*.jsonl`. The harvester dynamically inspects nested date/session
     directories and recognizes `.jsonl` and `.json` session records by schema
     signatures while skipping imported Claude sessions recorded in
     `external_agent_session_imports.json`.
6. **`antigravity`:** Google Antigravity SQLite state databases under
   `${GEMINI_CONFIG_DIR:-$HOME/.gemini}/`.
   - **WAL-Safe Read-Only SQLite:** Open exclusively via URI
     `file:<db_path>?mode=ro` **WITHOUT** `immutable=1` so active WAL
     (`-wal`/`-shm`) journals written by live Antigravity sessions are read
     consistently without corrupting or locking the host database.
7. **`eval_runs`:** Local `.eval-runs/` outputs produced by
   `python3 -m evaluation run` and `evaluation compare`.
8. **`git_log`:** Recent commits and revert markers in allowlisted repositories
   indicating recurring manual fixes to skills or scripts.
9. **`status_cmd`:** Optional read-only health snapshots declared in
   `harness/<name>/maintenance.json` (for example `co-writer`'s
   `cowriter.py status --brief`).

---

## 3. `workspaces.json` Allowlist & Attribution Priority

Pilot 1 (12,953 real raw events across 80 Claude JSONL files, 9 Codex rollouts,
and 40 Antigravity SQLite DBs) demonstrated that naive substring matching floods
diagnosis with unrelated user-domain errors and leaks secrets. Stage 1 therefore
enforces two deterministic filters before any LLM call:

### A. Workspace Allowlist Gate

Every transcript event whose working directory is not inside an `enabled: true`
entry in `workspaces.json` is dropped before attribution (Pilot 1 filtered 8,894
unlisted-workspace events). `harvester.py` deduplicates entries by resolved
absolute `path` and preserves any extra metadata fields.

### B. Deterministic Priority Attribution

Signals are attributed to a target in strict priority order (first match wins),
recording the matched `attribution_rule` in `signal.schema.json`:

| Priority | `attribution_rule` | Match Criterion | `target_type` |
|---:|---|---|---|
| 1 | `user_override` | Explicit `--skill`/`--group` or `record_signal --target` from user-supplied context | declared or inferred |
| 2 | `mcp_prefix` | Tool name matches `mcp__<skill>__*` or `<skill>/mcp/server.py` invocation | `mcp` |
| 3 | `skill_script` | Path references `harness/<name>/scripts/...` or `harness/<name>/assets/...` | `skill` |
| 4 | `repo_script` | Path references `scripts/install*`, `evaluation/`, `docs/`, or `.github/` | `repo_script` / `installer` / `eval` |
| 5 | `active_skill` | Explicit skill invocation (`/name`, `$name`, or loaded `harness/<name>/SKILL.md`) paired with a skill-contract failure | `skill` |
| — | `unattributed` | User-domain science/code errors (e.g., missing user dataset, user syntax error) with no skill/MCP defect | dropped (`noise/artifact`) |

Never blame a skill for a user's own domain script bug (Pilot 1 filtered 87
user-domain errors to achieve 1.00 precision / 1.00 recall on synthetic edge
cases).

---

## 4. Contamination Guards & Self-Session Exclusion

Adapted from `harness/co-writer/` (`v1.1.0`) and `google-research/harness2`
(`PR #122`, `PR #37`):

- **`_opaque_writes`:** Flag and quarantine inline script edits (e.g.,
  `python3 -c`, `sed -i`, heredoc rewrites) whose provenance cannot be mapped
  cleanly to an atomic tool call (Pilot 1 filtered 391 opaque edits).
- **`agent_spans`:** Strip or tag agent-authored prose spans (6-gram overlap
  guard) so maintenance never mistakes generated output for user feedback.
- **`RunnerExit` Annotations (`Harness^2` PR #122):** Attach structured
  `runner_exit` (`{returncode, signal, timed_out}`) to every command/tool trace
  so `SIGKILL`, OOM, or wall-clock timeouts are classified as environment/runner
  exits rather than misattributed to skill logic.
- **Codex Import Deduplication:** Skip Codex transcripts listed in
  `external_agent_session_imports.json` to prevent double-counting sessions
  already harvested from Claude Code.
- **Cross-Cycle Self-Log Exclusion:** Every nested CLI call spawned by
  `harness-update` passes `--no-session-persistence` (`claude`) or `--ephemeral`
  (`codex`), stamps a prompt sentinel token, and appends its session ID to
  `excluded_session_ids.jsonl`. Stage 1 drops any matching session so
  `harness-update` never harvests its own diagnostic prompts in subsequent runs.
- **Environment Scrubbing (`SCRUB_ENV`, `Harness^2` PR #37):** Strip API tokens
  and auth environment variables from subprocess environments unless explicitly
  required by the backend adapter (`shared/llm_backends/`).

---

## 5. Single-Pass Egress Redaction & 0% Leak Gate

Adapted from `tigerless-labs/autoharness` (`9e75f564`, MIT) and aligned 1:1 with
`FORBIDDEN_LEAK_PATTERNS` in `docs/tests/test_docs_site.py`:

- Rules live declaratively in `harness/harness-update/assets/redaction_rules.toml`
  (loaded by `redactor.py` with built-in fallback parity).
- A single regex pass scrubs:
  - Private key blocks and headers (`-----BEGIN ... PRIVATE KEY-----`)
  - GitHub tokens (`ghp_*`, `github_pat_*`, `gh[ousr]_*`)
  - OpenAI / Anthropic / Google / AWS keys (`sk-ant-*`, `sk-proj-*`, `sk-*`,
    `AKIA*`, `AIza*`)
  - `Bearer <token>` headers and `*_API_KEY` / `*_TOKEN` / `*_SECRET` env
    assignments
  - OS home directory paths (Linux `/home/<user>/`, macOS `/Users/<user>/`,
    Windows `<DRIVE>:\Users\<user>\` → `<HOME>/`)
  - Email addresses (`[REDACTED_EMAIL]`)
- **Mandatory Post-Redaction Verification:** `redactor.py` re-scans every
  emitted `signal`, `context/` file, and `proposal.json` / `proposal.md` against
  `FORBIDDEN_LEAK_PATTERNS`. Any `forbidden_leak_hits > 0` hard-fails the stage
  and blocks export.

---

## 6. Strict `co-writer` & Declarative External-Store Boundary

`harness-update` MUST NEVER hardcode skill-specific paths. Instead,
`discover_targets` reads optional `harness/<name>/maintenance.json` files and
aggregates all declared `owned_external_stores` into a runtime write-deny list:

- For `co-writer` (`harness/co-writer/maintenance.json`):
  - `owned_external_stores`: `["$CO_WRITER_HOME", "$RESEARCH_HARNESS_PROFILE/co-writer", "~/.co-writer"]`
  - `status_cmd`: `["{python}", "{skill_dir}/scripts/cowriter.py", "status", "--brief"]` (read-only)
- `harness-update` MAY propose patches to tracked repository files under
  `harness/co-writer/` (e.g., `SKILL.md`, `scripts/cowriter.py`, `scripts/check_fixed.py`),
  and MAY read `cowriter.py status --brief` output, but **ANY attempted write**
  inside an `owned_external_stores` path raises a hard boundary violation.

---

## Sources

- `harness/co-writer/` (`v1.1.0`, MIT): cross-harness harvesting, `_opaque_writes`,
  `agent_spans`, `external_agent_session_imports.json`, and private store design.
- `google-research/harness2` @ `68688175` (Apache-2.0; `arXiv:2610.14224`, CC BY
  4.0): `SCRUB_ENV` (`PR #37`), `RunnerExit` (`PR #122`), and `inputs_fingerprint`
  (`PR #76`).
- `tigerless-labs/autoharness` @ `9e75f564` (MIT): single-pass
  `redaction_rules.toml` egress boundary.
- `docs/tests/test_docs_site.py`: repository `FORBIDDEN_LEAK_PATTERNS` contract.
