# Zero-Hardcoded Discovery & Optional `maintenance.json` Contract

`harness-update` MUST work automatically for every current and future skill added
to `research-harness` without editing `harness-update` source code.

---

## 1. Convention-Over-Configuration Runtime Discovery

`discover_targets` scans the repository dynamically at every run—never from a
hardcoded skill list:

1. **Skills (`harness/*/SKILL.md`):** Every directory under `harness/` containing
   a `SKILL.md` (matching `scripts/install.sh` and `evaluation/contracts.py`
   slug rule `^[a-z0-9][a-z0-9_-]*$`) is automatically discovered and enrolled.
2. **Per-Skill Capability Auto-Detection:**
   - `harness/<name>/evals/manifest.json` → auto-enrolled in `evaluation validate`,
     `evaluation run --runner replay`, and `evaluation compare` (guaranteed for
     all future skills by `--require-coverage`).
   - `harness/<name>/tests/` → auto-enrolled in `pytest` and append-only
     `harness/<name>/tests/test_reg_*.py` regression graduation.
   - `harness/<name>/mcp/server.py` → auto-enrolled in isolated
     `setup_mcp.sh --dry-run`, worktree-safe `verify_mcp.sh`, stdio schema
     checks, and `mcp__<name>__*` Stage 1 signal attribution.
   - `harness/<name>/scripts/` → auto-enrolled in `check_code_style.py`,
     `py_compile`/`ruff`/`mypy`, and `skill_script` attribution.
3. **Repository-Level Surfaces:** Automatically tracks `scripts/install.sh`,
   `scripts/install_config.py`, `scripts/uninstall.sh`, `evaluation/`, `evals/`,
   `docs/index.md` (1:1 skill-link coverage), `VERSIONING.md`, and
   `.github/workflows/`.

Standard skills require **zero extra configuration files**.

---

## 2. Optional Declarative Contract (`harness/<name>/maintenance.json`)

When a skill owns private external state, exposes a read-only health CLI, uses
a custom `*_TEST_PYTHON` worktree env var, or opts into deterministic
evolutionary optimization, it declares an optional
`harness/<name>/maintenance.json` validated against
`harness/harness-update/assets/schemas/maintenance_contract.schema.json`.

### Fields (`schema_version: "1.0.0"`)

All fields except `schema_version` are optional:

| Field | Type | Purpose |
|---|---|---|
| `schema_version` | `"1.0.0"` *(required)* | Contract schema version. |
| `skill` | `string` *(optional)* | Explicit skill slug (must match parent directory name if set). |
| `owned_external_stores` | `list[string]` *(optional)* | Private filesystem paths or env-var paths (e.g., `$CO_WRITER_HOME`, `$RESEARCH_HARNESS_PROFILE/co-writer`, `~/.co-writer`) that `harness-update` **MUST NEVER write or delete**. |
| `status_cmd` | `list[string] \| null` *(optional)* | Read-only status command argv (supports `{python}`, `{skill_dir}`, `{repo}` placeholders) invoked during Stage 1 harvesting. |
| `test_python_env` | `string \| null` *(optional)* | Environment variable name forwarded to `verify_mcp.sh` inside git worktrees so existing `.venv` installations are reused read-only (default convention: `<SKILL_UPPER>_TEST_PYTHON`, e.g., `HARNESS_UPDATE_TEST_PYTHON`). |
| `scorable_evaluators` | `list[object]` *(optional)* | Deterministic evaluators eligible for the admission-gated simple v1 evolutionary adapter (`id`, `target_files`, `command`, `metric`, `direction`: `maximize\|minimize`, optional `timeout_s`, `max_iterations`). |

### Placeholder Expansion & Safety Rules

- `{python}` resolves to the current Python interpreter (or the skill's MCP
  `.venv` Python if present).
- `{skill_dir}` resolves to `<repo>/harness/<name>` and `{repo}` to the active
  worktree root.
- `owned_external_stores` paths expand environment variables (`$VAR`) and `~`,
  and are normalized with `os.path.realpath` before enforcing write-boundary
  checks. If an env var is unset, the literal fallback path (such as
  `~/.co-writer`) remains enforced.
- `status_cmd` runs with `SCRUB_ENV` sanitization, read-only intent, and a
  strict timeout; non-zero exit codes are recorded as `runner_exit` signals
  without crashing discovery.

---

## 3. Worked Example: `harness/co-writer/maintenance.json`

Instead of hardcoding `co-writer` special cases inside `harness-update`, the
repository ships `harness/co-writer/maintenance.json`:

```json
{
  "schema_version": "1.0.0",
  "skill": "co-writer",
  "owned_external_stores": [
    "$CO_WRITER_HOME",
    "$RESEARCH_HARNESS_PROFILE/co-writer",
    "~/.co-writer"
  ],
  "status_cmd": [
    "{python}",
    "{skill_dir}/scripts/cowriter.py",
    "status",
    "--brief"
  ],
  "test_python_env": null,
  "scorable_evaluators": []
}
```

With this contract in place:
- `harness-update` can fix bugs in tracked `harness/co-writer/` files (such as
  `SKILL.md` or `scripts/cowriter.py`) and read `cowriter.py status --brief`
  health telemetry during Stage 1;
- Any attempted write to `$CO_WRITER_HOME`, `$RESEARCH_HARNESS_PROFILE/co-writer`,
  or `~/.co-writer` is rejected automatically by the generic write-boundary
  guard;
- Any future skill with its own external store gains identical protection simply
  by adding its own `maintenance.json`.

---

## 4. Related Schemas in `assets/schemas/`

All four public schemas are versioned at `schema_version: "1.0.0"` under
`harness/harness-update/assets/schemas/`:

1. `maintenance_contract.schema.json` — optional per-skill `maintenance.json`.
2. `workspaces.schema.json` — private `$RESEARCH_HARNESS_MAINTENANCE_HOME/workspaces.json`
   written idempotently by `scripts/install_config.py` and `init_workspace`.
3. `signal.schema.json` — Stage 1 redacted signals emitted by `record_signal`
   and `harvest_signals`.
4. `proposal.schema.json` — Stage 5 `proposal.json` packets emitted by
   `export_proposal` for Mode A promotion.

---

## Sources

- `evaluation/contracts.py` and `scripts/install.sh`: repository runtime
  discovery convention (`harness/*/SKILL.md` and slug pattern
  `^[a-z0-9][a-z0-9_-]*$`).
- `harness/co-writer/` (`v1.1.0`, MIT): external private store and `cowriter.py
  status --brief` contract.
- Issue #9 Design Update (2026-12-11): zero-hardcoded discovery and optional
  declarative `maintenance.json` specification.
