# Science Skills

Harness-agnostic AI agent skills for scientific research: brainstorming, verified derivations, citation integrity, multi-perspective peer review, voice-preserving writing, Google-style Python, interactive notebooks, publication figures, and scientific talks.

!!! warning "Not General Purpose"
    These skills are tailored to the physics, mathematics, statistics, and AI research workflows of their author. They are shared openly as inspectable engineering patterns and reference implementations rather than general-purpose, out-of-the-box defaults for every discipline.

## Supported Harnesses

Every skill ships as a single `SKILL.md` that runs across **Claude Code**, **OpenAI Codex**, **Google Antigravity**, and other tool-using agents.

| Harness | Discovery Mechanism | How to Invoke | Config & MCP Paths |
| :--- | :--- | :--- | :--- |
| **Claude Code** | Per-skill symlinks into your clone (rerun installer for new skills) | `/co-scientist`, `/cite-check`, `/deep-review`, `/hypothesis-gen`, `/skill-update`, `/co-writer`, `/code-style`, `/jupytext`, `/plot-style`, `/slides-style`, `/slides-animated` | `~/.claude/skills/<name>` · `~/.claude.json` |
| **OpenAI Codex** | Single collection symlink for all-skills installs (auto-discovers new skills); switches to per-skill links on `--skill` | `$co-scientist`, `$cite-check`, `$deep-review`, `$hypothesis-gen`, `$skill-update`, and sibling skill names in prompts | `~/.agents/skills/science-skills` · `~/.codex/config.toml` |
| **Google Antigravity** | Per-skill symlinks into the global skills directory (rerun installer for new skills) | Skills menu in the Antigravity app, IDE, or `agy` CLI | `~/.gemini/config/skills/<name>` · `~/.gemini/config/mcp_config.json` |

Other harnesses (such as Cursor) can reference any `skills/<name>/` directory directly—the skill's Harness Adapter maps capabilities to whatever tools the host provides.

---

## How It Works

Every skill lives under `skills/<name>/`, anchored by one `SKILL.md` contract. Verification that matters runs in deterministic code rather than agent prose, complex workflows compose leaf skills at runtime instead of copying their rules, and personal data stays outside this repository.

```mermaid
flowchart LR
    H["Agent Harnesses: Claude Code, Codex, Antigravity"] --> S["skills/name/SKILL.md + Harness Adapter"]
    S --> M["MCP Toolboxes (Python .venv + CLI fallback): co-scientist, cite-check, deep-review, hypothesis-gen, skill-update"]
    S --> P["Local Python 3 / uv & Web Assets: co-writer, code-style, jupytext, plot-style, slides-style, slides-animated"]
    PR["Private Profile & Maintenance Store: ~/.science-skills/"] -.-> M
    PR -.-> P
```

- **Harness-Agnostic `SKILL.md` + Adapter:** Skills that orchestrate subagents, web lookups, or toolboxes declare a capability map (`<run-shell>`, `<spawn-subagent>`, `<ask-user>`, `<load-skill>`) at the top of `SKILL.md`. Agents resolve each token to their native tools or documented fallbacks without maintaining per-harness forks.
- **MCP Toolboxes vs. CLI & Python Scripts:** Enforcement-critical operations—CAS derivation checks, registry lookups, official BibTeX exports, file-locked state, peer-review ledgers, Bradley-Terry hypothesis tournaments, and evidence-driven skill maintenance—live in isolated Python MCP servers (`mcp/server.py`) with an identical CLI interface (`server.py call <tool> '<json>'`). The other six skills need only file access, Python 3 / `uv`, or vendored browser assets.
- **Skill Composition Without Duplication:** `co-scientist` loads `cite-check`, `plot-style`, `code-style`, and `co-writer` at the point of use; `deep-review`, `hypothesis-gen`, and `co-writer` delegate all citation verification to `cite-check`; `hypothesis-gen` exports versioned `hypothesis_handoff.json` for modular downstream consumption; `slides-animated` reuses `slides-style`'s light-theme geometry; `skill-update` discovers every skill and optional `maintenance.json` contract dynamically at runtime. Updating any leaf skill propagates automatically.
- **Private Profile & Maintenance Separation:** Personal voice profiles (`co-writer/`), slide templates, logos, and headshots (`slides/`), named reviewer personas or custom rubrics (`deep-review/`), and saved multi-CLI routing presets or domain adapters (`hypothesis-gen/`) live outside this repo at `~/.science-skills/profile/` (or `$SCIENCE_SKILLS_PROFILE`), while `skill-update` keeps raw logs, allowlists (`workspaces.json`), ledgers, and replay pools in `~/.science-skills/maintenance/` (`$SCIENCE_SKILLS_MAINTENANCE_HOME`). Registry API keys stay in the OS keychain or `0600` files—never in harness configs or Git.

---

## Skills

All 11 skills currently shipping under `skills/`:

| Skill | Category | Runtime | Private Profile / Store | Composes | Source |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Co-Scientist** (`co-scientist`) | Research & Verification | MCP Toolbox | No | `cite-check`, `plot-style`, `code-style`, `co-writer` | [`skills/co-scientist/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/co-scientist/SKILL.md) |
| **Cite-Check** (`cite-check`) | Research & Verification | MCP Toolbox | No | — | [`skills/cite-check/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/cite-check/SKILL.md) |
| **Deep Review** (`deep-review`) | Research & Verification | MCP Toolbox | Yes | `cite-check` | [`skills/deep-review/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/deep-review/SKILL.md) |
| **Hypothesis-Gen** (`hypothesis-gen`) | Research & Verification | MCP Toolbox | Yes | `cite-check` | [`skills/hypothesis-gen/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/hypothesis-gen/SKILL.md) |
| **Skill-Update** (`skill-update`) | Maintenance & Self-Improvement | MCP Toolbox | Maintenance Store | Dynamic discovery (`skills/*/SKILL.md` + `maintenance.json`) | [`skills/skill-update/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/skill-update/SKILL.md) |
| **Co-Writer** (`co-writer`) | Writing & Presentations | Python | Yes | `cite-check` | [`skills/co-writer/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/co-writer/SKILL.md) |
| **Slides Style** (`slides-style`) | Writing & Presentations | Python | Yes | — | [`skills/slides-style/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/slides-style/SKILL.md) |
| **Slides Animated** (`slides-animated`) | Writing & Presentations | Reveal.js / Web | Yes | `slides-style` | [`skills/slides-animated/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/slides-animated/SKILL.md) |
| **Code Style** (`code-style`) | Code & Figures | Python / `uv` | No | — | [`skills/code-style/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/code-style/SKILL.md) |
| **Jupytext** (`jupytext`) | Code & Figures | Python | No | `code-style` | [`skills/jupytext/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/jupytext/SKILL.md) |
| **Plot Style** (`plot-style`) | Code & Figures | Python | No | `code-style` | [`skills/plot-style/SKILL.md`](https://github.com/biprateep/science-skills/blob/main/skills/plot-style/SKILL.md) |

### Research & Verification

- **`co-scientist`:** End-to-end scientific research partner built around *verify substance, don't just perform process*. Generates and ranks competing hypotheses (including an optional Elo debate tournament), verifies derivation chains with SymPy (`verify_derivation`), runs `uv`-locked experiments, red-teams results adversarially, and gates LaTeX compilation on verified manifests, figures, and citations.
- **`cite-check`:** Code-enforced citation integrity for papers and public GitHub repositories. Resolves DOIs, arXiv IDs, NASA ADS bibcodes, OpenAlex, INSPIRE, and `CITATION.cff` records; inserts only digest-stamped official registry BibTeX exports; judges every citation instance against fetched source text with code-verified verbatim quotes; and gates completion through `audit` and `correction_report`.
- **`deep-review`:** Evidence-first multi-perspective peer review for manuscripts, grant proposals, book chapters, and faculty applications behind a 14-tool MCP/CLI toolbox. Combines PAT-style overlapping document segmentation with hidden-text prompt-injection scanning, cutoff-enforced external literature scouting, rendered PDF figure checks, AST/SymPy companion-code seam audits, orthogonal blind personas, a hard-capped Batched Skeptical Verifier, and stateful HITL triage—delegating 100% of citation verification to `cite-check`.
- **`hypothesis-gen`:** Standalone, domain-independent scientific hypothesis generation behind a 13-tool MCP/CLI toolbox. Combines active literature and tabular data grounding (`cite-check` verified), 4 generation modes plus 6 brainstorming lenses across mixed multi-CLI model families (`claude`, `codex`, `agy`, HTTP) or host-native subagents, a cross-family 6-tier Reflection funnel with sub-assumption decomposition and POPPER falsification gates, proximity clustering and Shannon diversity entropy, side-swapped order-invariant Bradley-Terry MLE ranking with bootstrap CIs, 6 non-destructive Evolution operators, Contrastive Discriminating Experiments, and versioned `hypothesis_handoff.json` export for downstream `co-scientist` runs.

### Maintenance & Self-Improvement

- **`skill-update`:** On-demand, evidence-driven maintenance and recursive self-improvement behind a 14-tool MCP/CLI toolbox (`--skill`, `--group`, `--all`, plus user-supplied `--context-file`, `--chat-log`, `--context-text`, and `--example` scoping). Discovers all current and future skills dynamically (`skills/*/SKILL.md` + optional `maintenance.json`, enforcing `co-writer`'s external store boundaries with zero hardcoded lists); harvests allowlisted, contamination-filtered, 0%-leak redacted signals; diagnoses defects across a 7-class taxonomy with `EVIDENCE_BOUNDARY` isolation; routes patches inside isolated `git worktree` sandboxes via a Hybrid Proposer Router (Arm 2 `Capability` phase lock, Arm 3 `Harness^2` `INV`/`DOM` + `k=1`, coordinated coupled-group packets, or admission-gated deterministic evolutionary optimization + Phase 7 diff audit); enforces Pilot 4 `SKILL.md` line budgets, Tier-0 Frozen Kernel + Meta-Replay on self-updates, and a **Stage 4b Cross-Model Adversarial Breaker Gate** before Mode A human promotion.

### Writing & Presentations

- **`co-writer`:** Rewrites rough notes, collaborator drafts, or LLM-sounding text in the author's layered voice (`core/` + `genres/<genre>/`) across papers, tutorials, blogs, grants, books, and academic job applications. `check_fixed.py` enforces exact preservation of numbers, units, math, headings, code spans, and citation sets; cold reads catch voice drift; changed citing sentences go to `cite-check`; and `cowriter.py` harvests author edits for iterative profile updates.
- **`slides-style`:** Figure-first scientific presentation style on a 1920×1080 pure white canvas built in the host's native deck format from a private template. Enforces Title Case titles with the short blue house dash, Noto Sans 36–48 px labels, 24 px credits, Latin Modern Math / LaTeX-to-SVG equations, no bullets outside the summary, and pixel-level geometry verification via `check_deck.py`.
- **`slides-animated`:** 3Blue1Brown-style animated reveal.js web decks powered by a bundled JavaScript SVG motion engine ported from `3b1b/manim` (`manimgl`). Supports both 3b1b's dark aesthetic and `slides-style`'s light look from one scene file, vendors hash-checked reveal.js, MathJax, and fonts for offline playback, lints scenes (`check_scenes.py`), and renders every step to PNG and PDF (`render_deck.py`).

### Code & Figures

- **`code-style`:** Enforces the Google Python Style Guide using `ruff` (lint + 80-column format), `mypy` (all function signatures annotated), `uv` (`uv.lock` for projects, inline PEP 723 metadata for standalone scripts), and a stdlib-only 30-rule AST checker (`check_code_style.py`, `GS001`–`GS030`) covering module-only imports, Google docstrings with shapes/units, and scientific resource handling.
- **`jupytext`:** Default `py:percent` format for generated scientific Python scripts so every file runs directly as Python and opens as an interactive notebook in VS Code, JupyterLab, PyCharm, and Spyder with clean Git diffs. Enforces commented YAML headers, `# %%` cell chunking, consistent markdown comment style, and `code-style` inside cells.
- **`plot-style`:** Publication matplotlib aesthetic built so figures drop into LaTeX manuscripts unscaled at their natural print size. Uses measured journal widths (AASTeX by default, extensible via `register_journal()`), Computer Modern text and math at 9/10/12 pt, inward ticks on all four sides, frameless legends, tight 300 dpi PNG output, runtime `verify_style()` checks, and static linting via `check_plot_style.py`.

---

## Installation & Usage

**Prerequisites:** Linux, macOS, or WSL with `git` and `bash` (native Windows is not supported by the Bash installers), Python 3.10+, [`uv`](https://docs.astral.sh/uv/) (recommended for `code-style`, faster MCP venv builds, and `slides-animated` rendering), and at least one supported harness.

No skill files are copied—harnesses read your clone directly, so `git pull` makes edits to linked skills live immediately.

=== "All skills"

    Clone the repository and run the idempotent installer. It detects installed harnesses, links all skills containing a `SKILL.md`, builds MCP `.venv` environments, prompts for optional `cite-check` registry keys, and checks local tools:

    ```sh
    git clone https://github.com/biprateep/science-skills.git
    bash science-skills/scripts/install.sh
    ```

=== "Selected skills"

    Install one skill or a subset using repeatable `--skill` flags. Only selected skills and their MCP toolboxes are changed; collaborator skills referenced in instructions are separate selections:

    ```sh
    bash science-skills/scripts/install.sh --skill cite-check
    bash science-skills/scripts/install.sh --skill cite-check --skill co-writer
    ```

=== "Private profile & keys"

    Attach a local directory or private Git repository at `~/.science-skills/profile/` for `co-writer`, `slides-style`, `slides-animated`, `deep-review`, and `hypothesis-gen`, or configure `cite-check` registry keys (NASA ADS, Crossref/OpenAlex email, optional GitHub token) at any time:

    ```sh
    bash science-skills/scripts/install.sh --profile <dir-or-git-url>
    bash science-skills/scripts/install.sh --profile <git-url> --profile-branch main

    # Add or rotate cite-check API keys later (stored in OS keychain or 0600 file):
    bash science-skills/skills/cite-check/mcp/setup_mcp.sh --keys
    python3 science-skills/skills/cite-check/mcp/server.py keys list
    ```

=== "Update"

    Pull upstream changes and rerun the installer to link new skills into Claude Code and Antigravity, prune removed links, update MCP toolbox dependencies, and fast-forward a clean Git-backed private profile:

    ```sh
    git -C science-skills pull
    bash science-skills/scripts/install.sh
    ```

=== "Uninstall"

    Preview or undo all managed symlinks, harness config entries, and MCP `.venv` directories (or scope to one skill with `--skill`). Private profiles, the repo clone, and stored API keys (unless `--purge-keys` is passed) are preserved:

    ```sh
    bash science-skills/scripts/uninstall.sh --dry-run
    bash science-skills/scripts/uninstall.sh
    bash science-skills/scripts/uninstall.sh --skill cite-check
    ```

=== "Verify"

    Start a fresh harness session (MCP servers and Codex/Antigravity skills load on session start), then confirm symlinks and MCP registrations:

    ```sh
    ls -l ~/.claude/skills
    claude mcp list | grep -E 'co-scientist|cite-check|deep-review|hypothesis-gen|skill-update'
    codex mcp list | grep -E 'co-scientist|cite-check|deep-review|hypothesis-gen|skill-update'
    ```

=== "Codex sandbox"

    MCP toolboxes run outside Codex's default sandbox, but `uv` (`code-style`, `co-scientist`) cannot write its cache inside the sandbox without per-command approval. To allow cached `uv` tools unattended, add your `uv` cache and data directories (printed by `uv cache dir`) to `~/.codex/config.toml`:

    ```toml
    [sandbox_workspace_write]
    writable_roots = ["<uv-cache-dir>", "<uv-data-dir>"]  # e.g. from: uv cache dir
    # network_access = true  # optional: allow unattended downloads & curl
    ```

### Installer Flags

| Flag | Effect |
| :--- | :--- |
| `--skill NAME` | Install or uninstall only the named skill and its MCP toolbox (repeatable; unknown names fail before changes). |
| `--profile PATH\|URL` | Link a local directory or clone a private Git repo to `~/.science-skills/profile/` (alias: `--voice-profile`). |
| `--profile-branch BRANCH` | Checkout or track a specific branch for a Git-backed private profile (alias: `--voice-branch`). |
| `--skip-mcp` | Skip building, registering, or removing MCP toolboxes; manage skill symlinks only. |
| `--skip-keys` | Skip interactive prompts for `cite-check` registry API keys (also auto-skipped without a TTY). |
| `--dry-run` | Preview all planned symlink, MCP, and profile operations without changing any files. |
| `--uninstall` | Remove symlinks, config entries, and MCP venvs created by the installer (same as `scripts/uninstall.sh`). |
| `--purge-keys` | With uninstall, also delete stored `cite-check` API keys from the keychain or `0600` key files. |

### Example Workflows

| Skill | Example Prompt | What Runs |
| :--- | :--- | :--- |
| `co-scientist` | *"Develop a Bayesian hierarchical model for selection bias, verify the posterior derivation, and write a LaTeX report."* | Ranks hypotheses, checks algebra with SymPy (`verify_derivation`), runs `uv`-locked scripts under `code-style` + `plot-style`, red-teams claims, audits references via `cite-check`, and gates PDF compilation. |
| `cite-check` | *"Audit `paper.tex` and `refs.bib` before submission and verify every cited paper supports its claim."* | Checks DOIs/arXiv/ADS/GitHub records, replaces hand-written BibTeX with official exports, judges each claim against fetched paper text with verbatim quotes, and writes `.cite-check/audit.md`. |
| `deep-review` | *"Deep-review `draft.pdf` alongside `src/model.py` as a conference paper."* | Runs 3-round scoping, splits into overlapping PAT segments, delegates citations to `cite-check`, inspects rendered PDF figures and AST/SymPy code seams, runs blind personas + Batched Skeptical Verifier, and writes a read-only ledger. |
| `hypothesis-gen` | *"Generate, falsify, and rank competing mechanisms for bimodal z~0.1 dwarf galaxy outflows and export a handoff for co-scientist."* | Configures domain & multi-CLI roster, grounds against verified prior art (`cite-check`), runs 4-mode generation + 6-tier cross-family reflection, clusters via proximity graph, fits side-swapped Bradley-Terry MLE with 95% CIs, evolves non-destructively, and emits discriminating experiments + `hypothesis_handoff.json`. |
| `skill-update` | *"Run skill-update on `--group code-style,jupytext` using `failing_chat.jsonl` to fix recurring header drift without bloating `SKILL.md`."* | Harvests redacted signals from the allowlisted workspace and supplied chat log, triages defects across 7 classes, edits inside an isolated `git worktree` via one coordinated group packet, runs 3-tier verification + Stage 4b Cross-Model Adversarial Breaker, and emits `proposal.md` for Mode A human ruling. |
| `co-writer` | *"Rewrite Section 3 in my voice and de-AI transitions without altering any numbers or claims."* | Routes genre, renders core + overlay profile, gates fixed numbers/math/citations with `check_fixed.py`, runs a cold read, sends modified citing sentences to `cite-check`, and logs delivery. |
| `plot-style` + `jupytext` | *"Plot a two-panel AASTeX column-width residual figure with running medians in an interactive script."* | Emits a Google-style `py:percent` script with Computer Modern 9/10/12 pt type, inward ticks, frameless legends, 300 dpi PNG output, and `verify_style()` / `check_plot_style.py` checks. |
| `slides-animated` | *"Animate the derivation of Bayes' theorem as a 3Blue1Brown-style reveal.js talk."* | Proposes a beat storyboard first, scaffolds an offline deck with vendored reveal.js/MathJax/fonts, writes async SVG scenes, lints with `check_scenes.py`, and renders PNGs + PDF via `render_deck.py`. |

---

## Benchmarks & Evaluation

All 11 skills share a stdlib-only behavioral evaluation framework ([`evals/README.md`](https://github.com/biprateep/science-skills/blob/main/evals/README.md) and `evaluation/`) that discovers per-skill `evals/manifest.json` tasks, runs repeatable trials, reports separate quality and reliability dimensions (never a single composite score), and enforces strict fingerprint matching for baseline comparisons.

!!! note "Anti-Contamination Rule"
    GitHub Actions runs offline manifest validation, negative-control grader tests, replay calibration, MCP SDK v1/v2 regression matrices, and motion-engine parity suites automatically. **Replay calibration validates fixture and grader plumbing only and is never reported as agent performance.** Live Claude Code, OpenAI Codex, and Google Antigravity runs require explicit `--allow-live` opt-in and write to gitignored `.eval-runs/`.

### Evaluation, Regression & Parity Suites

| Suite | Scope | Type | Status | Tracked Metrics / Checks | Reference |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Shared Behavioral Evaluation Framework** | All 11 skills (18 offline cases) | Offline CI | Verified offline (Py 3.10 & 3.13) | `task_success`, `constraint_adherence`, `coverage`, critical failures, trial latency, fingerprinted baseline diff | [`evals/README.md`](https://github.com/biprateep/science-skills/blob/main/evals/README.md) |
| **Cite-Check Controlled Synthetic Suite** | `cite-check` (3 tasks, 20 claims: 9 planted errors, 8 controls, 3 inaccessible) | Offline CI | Verified offline | Exact verdict accuracy, planted-error detection, control false accusations, omitted claims, verbatim evidence spans, inaccessible triage | [`skills/cite-check/evals/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/cite-check/evals/README.md) |
| **Cite-Check Native MCP Regression Matrix** | `cite-check` & `co-scientist` MCP toolboxes | Regression matrix | Verified offline (Py 3.10/3.12/3.13 × MCP SDK v1/v2) | Zero-skip test gate, stdio protocol & schema checks, loopback HTTP/PDF/provenance/retraction regressions, separate manual public probes | [`skills/cite-check/references/regression-ci.md`](https://github.com/biprateep/science-skills/blob/main/skills/cite-check/references/regression-ci.md) |
| **Deep-Review Offline Contract & Injection Suite** | `deep-review` (4 synthetic cases) | Offline CI | Verified offline | Planted-flaw recall, true-control false-alarm rate, multimodal & code-seam detection, prompt-injection flip rate, anchor validity | [`skills/deep-review/evals/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/deep-review/evals/README.md) |
| **Deep-Review B0–B3 Public Benchmark Harness** | `deep-review` (6 public benchmarks: PaperAudit-Bench, SPOT 83 + 26-paper PAT slice, PRISM, PRISMM-Bench, REVIEWARENA-EVAL, canaries) | Benchmark harness | Harness ready (opt-in) | Macro-F1, dual-reported SPOT strict & logic-aware P/R, PRISM 4-axis quality, PRISMM multimodal detection, cross-family judge guard | [`skills/deep-review/evals/benchmarks/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/deep-review/evals/benchmarks/README.md) |
| **Hypothesis-Gen Offline & B0–B3-ensemble Benchmark Harness** | `hypothesis-gen` (2 offline cases + permissive core DiscoveryBench, HypoBench, LiveIdeaBench, Canaries + opt-in ResearchBench, MechHypoBench, RQ-Bench) | Offline CI & benchmark harness | Harness ready (opt-in) | Faceted HMS, HDR, LiveIdeaBench 5-axis creativity & diversity entropy, canary rejection rate, order-invariant Bradley-Terry MLE, cross-family judge & license gates | [`skills/hypothesis-gen/evals/benchmarks/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/hypothesis-gen/evals/benchmarks/README.md) |
| **Skill-Update Offline Governance & Pilot 1–6 Suite** | `skill-update` (2 offline starter cases + Pilot 1–6 regression suite + ongoing private Meta-Replay) | Offline CI & meta-benchmark | Verified offline | 7-class triage & decoy safety, 0% egress leak gate, `co-writer` external-store boundary, Stage 4b cross-family breaker & `test_reg_*.py` graduation, Pilot 4 line budgets, Tier-0 Frozen Kernel | [`skills/skill-update/evals/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/skill-update/evals/README.md) |
| **Slides-Animated Manim Numerical & Pixel Parity** | `slides-animated` JS motion engine | Parity suite | Verified offline (Node 22 CI) | Numerical parity to `2e-6` vs `3b1b/manim` (`fafa083`), MathJax glyph alignment (`<= 0.06` units), instant step-rebuild equivalence, scene linter | [`skills/slides-animated/references/verification.md`](https://github.com/biprateep/science-skills/blob/main/skills/slides-animated/references/verification.md) |
| **Co-Writer Fixed-Set Voice & Preservation Protocol** | `co-writer` (6 fixed LaTeX slots) | Benchmark harness | Harness ready (per-author) | `check_fixed.py` preservation gate, mean author edit distance across profile versions | [`skills/co-writer/eval/README.md`](https://github.com/biprateep/science-skills/blob/main/skills/co-writer/eval/README.md) |

Run the shared offline checks from the repository root:

```sh
python3 -m evaluation validate --require-coverage
python3 -m pytest --import-mode=importlib evaluation/tests evals/tests skills/*/evals/tests -q
python3 -m evaluation run --runner replay --repeats 2
```

### Published Benchmark Runs

!!! info "Live Benchmark Runs Pending"
    No live agent benchmark runs are committed to this repository yet. Verified live results from opt-in harness runs (`--allow-live` or `skills/deep-review/evals/benchmarks/run_benchmark.py`) will be recorded here as they are published—never replay calibration numbers.

<!--
Published live benchmark table format — replace the info admonition above with this table once verified live runs exist:

| Date | Suite | Skill | Harness | Model | Dataset | Metric | Value | Baseline | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| YYYY-MM-DD | cite-check-controlled | cite-check | claude / codex / antigravity | exact-model-id | suite or benchmark split | metric_name | verified numeric value | paired baseline (optional) | repeats, commit hash, ablation tier |
-->

---

## Maintaining & Updating

This documentation site is built with **[Zensical](https://zensical.org/)** from a single directly editable Markdown source (`docs/index.md`) configured by `zensical.toml`, validated in CI, and deployed automatically to GitHub Pages on push to `main`.

1. Edit `docs/index.md` directly to update copy, add a new skill row and summary, or append a verified live benchmark run.
2. Preview locally with `uvx --with-requirements docs/requirements.txt zensical serve` (or `pip install -r docs/requirements.txt && zensical serve`).
3. Validate builds and repository checks with `zensical build --clean` and `python3 -m pytest docs/tests -q`.
4. Commit and push to `main`; `.github/workflows/pages.yml` builds and publishes the site.

For full contributor and AI-agent instructions (including expanding to multiple pages), see [`docs/README.md`](https://github.com/biprateep/science-skills/blob/main/docs/README.md).

### Acknowledgments & Links

- **GitHub Repository:** [biprateep/science-skills](https://github.com/biprateep/science-skills)
- **Acknowledgments & Sources:** [README.md § Acknowledgments and Sources](https://github.com/biprateep/science-skills#acknowledgments-and-sources)
- **Contributor & Agent Attribution Policy:** [`AGENTS.md`](https://github.com/biprateep/science-skills/blob/main/AGENTS.md) — every upstream paper, repository, dataset, and standard must be cited and acknowledged.
- **Documentation Guide:** [`docs/README.md`](https://github.com/biprateep/science-skills/blob/main/docs/README.md)
