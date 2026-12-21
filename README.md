# Science Skills

This repository contains a collection of AI agent skills tailored for scientific research: brainstorming, mathematical derivation, prototyping, code style, publication figures, presentation slides, citation integrity, technical peer review and paper writing.

**Documentation:** Browse the [project documentation site](https://biprateep.github.io/science-skills/) (maintained via [docs/README.md](docs/README.md)).

## Note on Customization

> [!WARNING]
> **Not General Purpose**
> These tools and skills are highly customized to suit the specific physics, mathematics, statistics, and AI research needs of the creator. They are not intended as general-purpose, out-of-the-box solutions for all use cases.

## Agent Compatibility

Every skill here is **harness-agnostic**: a single `SKILL.md` runs on **Claude
Code**, **OpenAI Codex**, **Google Antigravity** and other harnesses. The five
that ship an MCP toolbox (`co-scientist`, `cite-check`, `deep-review`,
`hypothesis-gen`, `skill-update`) carry a *Harness Adapter* — a capability map
at the top of the skill that the agent resolves to its own tools at runtime,
with a CLI fallback that runs the same code. The
others (`code-style`, `co-writer`, `jupytext`, `plot-style`, `slides-style`,
`slides-animated`) need only file access and a shell with Python 3
(`code-style` runs its checks through [uv](https://docs.astral.sh/uv/);
`slides-animated` decks run in any browser, and its render-and-check script
uses uv with Playwright's Chromium). The methodologies are conceptual and adapt
to further frameworks by adding a column to a map.

## Evaluation

All current and future skills share a [behavioral evaluation framework](evals/README.md).
It discovers per-skill task manifests, runs repeatable trials, reports separate
quality and reliability metrics, and compares compatible baselines. CI checks
offline fixtures and graders; live Claude Code, Codex, and Antigravity runners
require explicit opt-in. Replay calibration is never reported as agent performance.
Generated evaluation runs and local runner settings are ignored by Git.

Cite-check also has a [native MCP regression matrix](skills/cite-check/references/regression-ci.md)
covering both SDK generations, with separate opt-in live-provider smoke checks,
plus a repeatable [public benchmarking suite](skills/cite-check/benchmarks/README.md)
(Track A reference existence on HALLMARK v1.2 / CiteAudit / PaperAudit-Bench;
Track B retrieval, coordinate-tag grounding and claim-support entailment on
SciFact / SciFact-Open / HealthVer) that runs automatically on every
`vMAJOR.MINOR.PATCH` release tag and attaches versioned `run.json` and
`report.md` receipts to the GitHub release.

## Installation

Clone the repo anywhere, then run the one script:

```sh
git clone https://github.com/biprateep/science-skills.git
bash science-skills/scripts/install.sh
```

To install only one skill, select it explicitly:

```sh
bash science-skills/scripts/install.sh --skill cite-check
# Or select a small set; repeated names are handled once:
bash science-skills/scripts/install.sh --skill cite-check --skill co-writer
```

Without `--skill`, the script installs or refreshes all discovered skills as
before. A selection changes only those skills and their MCP toolboxes; it does
not remove previously installed siblings or automatically install skills named
as collaborators in a skill's instructions. Select those collaborators too
when their capabilities are needed. Unknown names are rejected before changes.

The script does five things, and skips whatever this machine does not have:

1. **Registers the selected skills** (all by default) in `skills/` with each harness it finds:

   | Harness | Mechanism | Picks up new skills |
   | :--- | :--- | :--- |
   | **Claude Code** | symlinks in `~/.claude/skills/<name>` | rerun the script |
   | **Google Antigravity** | symlinks in `~/.gemini/config/skills/<name>` | rerun the script |
   | **OpenAI Codex, all skills** | one symlink `~/.agents/skills/science-skills` → `skills/` | automatically |
   | **OpenAI Codex, selected skills** | per-skill symlinks in `~/.agents/skills/<name>` | rerun with the desired selection |

2. **Builds and registers the MCP toolboxes** that selected skills ship (`co-scientist`,
   `cite-check`, `deep-review`, `hypothesis-gen`, and `skill-update`): one `.venv` per toolbox, then an entry in Claude Code
   (user-scope `~/.claude.json`), OpenAI Codex (`~/.codex/config.toml`) and Antigravity
   (`~/.gemini/config/mcp_config.json`, read by the app, the IDE and the `agy`
   CLI alike). When `skill-update` is among the selected skills, the installer
   also idempotently registers this `science-skills` clone in
   `~/.science-skills/maintenance/workspaces.json` (or
   `$SCIENCE_SKILLS_MAINTENANCE_HOME/workspaces.json`) while keeping all
   external project repositories strictly opt-in; uninstall never deletes
   private maintenance state. This step needs the network and takes a minute —
   pass `--skip-mcp` to leave it out, or run
   `bash skills/co-scientist/mcp/setup_mcp.sh` on its own later.

3. **Asks for registry API keys** that a toolbox can use (cite-check: a NASA
   ADS token, a contact e-mail for the Crossref/OpenAlex polite pools, and
   an optional GitHub token that lifts the repository-check limit from 60
   to 5000 requests an hour).
   Typing is not echoed; a token is tested against the registry before it is
   kept; secrets go to the OS keychain (macOS Keychain or Linux Secret
   Service) when there is one and otherwise to a 0600 file under
   `~/.config/cite-check/keys/` — never into a harness config, a command
   line, or this repo. Press Enter to skip a key and that source simply stays
   off while the others work. With no terminal the questions are skipped;
   `--skip-keys` skips them explicitly. Enter or change keys later with
   `bash skills/cite-check/mcp/setup_mcp.sh --keys`.

4. **Sets up your private profile** (when `co-writer`, `slides-style`,
   `slides-animated`, `deep-review`, or `hypothesis-gen` is installed). The skills here are general purpose;
   what is yours lives outside this repository, in one private git
   repository with a folder per skill: `co-writer/` (your voice: a core plus
   one overlay per genre), `slides/` (your name line, email, affiliation,
   logos, headshots, hero images and template deck), `deep-review/`
   (optional named reviewer personas, custom rubrics and saved CLI backend
   presets), and `hypothesis-gen/` (saved multi-CLI routing presets and
   custom domain adapters). It is cloned or linked
   at `~/.science-skills/profile/` (or `$SCIENCE_SKILLS_PROFILE`), and
   co-writer's `~/.co-writer/profile/` points at it. Interactively, enter a
   local path or private git repo URL (and optional branch), or press Enter
   to go without one: co-writer then starts a blank `v0.0.0` voice that
   learns from your edits, and the slides skills leave your details as
   placeholders. Pass `--profile <dir|git-url>` (and optionally
   `--profile-branch <branch>`) to configure it non-interactively
   (`--voice-profile` and `--voice-branch` still work). A profile an older
   install cloned into `~/.co-writer/profile/` moves to the shared place once
   it has per-skill folders. On reinstall, a git-backed profile (cloned or
   symlinked) is fast-forwarded to the latest upstream commit when the
   working tree is clean; profiles are never deleted on uninstall.

5. **Checks the tools the skills run** — [uv](https://docs.astral.sh/uv/)
   (`code-style` formats, lints and type-checks through it; the toolboxes also
   build faster with it) and Python 3.10+ — and prints the install command for
   any that is missing. It installs neither itself; without them the skills
   still load, only `code-style`'s checks cannot run.

No skill file is copied — every harness reads this working tree, so a `git pull`
publishes skill edits immediately, with no reinstall. The script is idempotent,
never touches unrelated skills, MCP servers or config entries, and understands
`--skill NAME`, `--profile PATH|URL`, `--profile-branch BRANCH`,
`--dry-run`, `--skip-mcp`, `--skip-keys` and `--help`. Set `CLAUDE_CONFIG_DIR`,
`GEMINI_CONFIG_DIR`, `CODEX_HOME`, `AGENTS_SKILLS_DIR`, `CO_WRITER_HOME`,
`CO_WRITER_PROFILE_DIR`, `SCIENCE_SKILLS_PROFILE`, or
`SCIENCE_SKILLS_MAINTENANCE_HOME` to target a non-default install location.

To undo all of it — symlinks, config entries, MCP registrations and the
toolbox venvs — run the matching uninstaller, which takes the same flags
(stored API keys are kept; `bash skills/cite-check/mcp/setup_mcp.sh --uninstall
--purge-keys` forgets them too):

```sh
bash science-skills/scripts/uninstall.sh --dry-run   # see what would go
bash science-skills/scripts/uninstall.sh             # do it
```

To remove one skill and only its MCP toolbox, use the same selection:

```sh
bash science-skills/scripts/uninstall.sh --skill cite-check --dry-run
bash science-skills/scripts/uninstall.sh --skill cite-check
# Equivalent entry point:
bash science-skills/scripts/install.sh --uninstall --skill cite-check
```

`--skip-mcp` keeps the selected toolbox registered. Stored API keys remain unless
`--purge-keys` is explicitly requested, and only selected toolbox setup scripts
receive that option. The clone itself stays in place.

When a selected operation encounters an owned Codex whole-collection link, the
installer replaces it with individual links, preserving the skills already
exposed by the collection except those explicitly removed. Existing legacy
Antigravity directory registrations are migrated with the same preservation
rule. Unrelated links and conflicting user-owned paths are not overwritten.
These conversions do not edit the repository's skill files.

After a selective Codex operation, future skills added to the repository are
not automatically installed. Rerun with `--skill NAME` to add one, or rerun
without selectors to restore the all-skills collection. Existing linked skill
edits still appear through `git pull`. Use `--dry-run` to inspect the scope
without changing links, receipts, MCP registrations or environments.

A directory under `skills/` is installed only if it contains a `SKILL.md`;
work-in-progress folders are reported and skipped.

**MCP servers load at the next session start**, and so do skills in Codex and
Antigravity, so start a new session before looking for them (Claude Code also
picks up skill edits inside a running session). To confirm the install took:

```sh
ls -l ~/.claude/skills                                                                         # one symlink per skill into this repo
claude mcp list | grep -E 'co-scientist|cite-check|deep-review|hypothesis-gen|skill-update'    # ✔ Connected
codex mcp list | grep -E 'co-scientist|cite-check|deep-review|hypothesis-gen|skill-update'     # enabled
```

In a fresh Claude Code session, `/co-scientist`, `/cite-check`, `/deep-review`, `/hypothesis-gen`, `/skill-update`, `/co-writer`,
`/code-style`, `/jupytext`, `/plot-style`, `/slides-style` and `/slides-animated` should appear; in Codex they are
listed to the agent and can be named in a prompt (`$co-scientist`, …); in
Antigravity the skills show up in the skills menu.

cite-check uses NASA ADS when a token was entered at install time (astronomy
search and ADS BibTeX exports); `bash skills/cite-check/mcp/setup_mcp.sh --keys`
adds or changes it, and `python skills/cite-check/mcp/server.py keys list`
shows what is configured — see `skills/cite-check/references/registries.md`.

For other harnesses (Cursor, …) place or reference the skill
folder wherever that agent discovers instructions — the Harness Adapter maps the
capabilities.

### Codex sandbox

Codex runs the agent's shell commands in a sandbox that, by default, has no
network and cannot write outside the workspace. The MCP toolboxes run outside
it and are unaffected, but uv cannot write its cache there, so every `uvx ruff`,
`uv run mypy` or `uv add` (code-style, co-scientist) — and any registry call
made outside a toolbox — stops for your approval. That works; it is just slow.
To let uv run inside the sandbox, add uv's two directories (`uv cache dir`
prints the first) as writable roots in `~/.codex/config.toml`:

```toml
[sandbox_workspace_write]
writable_roots = ["/home/you/.cache/uv", "/home/you/.local/share/uv"]
# network_access = true   # also lets uv download and curl fetch without asking
```

Cached tools then run with no prompt; a first download or a new dependency
still needs the network, either by approval or by `network_access`. Each widens
what Codex may do unattended, so the installer leaves this choice to you.

### Updating

On each machine where the skills are installed, pull and rerun the installer:

```sh
git -C science-skills pull
bash science-skills/scripts/install.sh
```

The pull alone makes edits to existing skills live. The rerun covers what a
pull cannot: it links skills that are new since the last run into Claude Code
and Antigravity,
removes the links of skills renamed or deleted upstream, reinstalls each MCP
toolbox's requirements, and repeats the tool check. Codex scans `skills/`
automatically. As always, start a new session to load the changes.

Installers preserve foreign directories, links (including dangling links),
and MCP registrations. Ownership receipts beside client configurations let
an unchanged registration follow a moved clone when its old path is gone.
Conflicts fail visibly; inspect the old launcher before removing or migrating
it. Existing same-path installations are adopted on the first refresh.
Codex TOML edits use `tomlkit` to preserve unrelated tables and comments.
Antigravity's old `skills.json` entry is removed only when it points to this
clone, as skills move to the documented global skill directory.

The shell installers and file locks support Linux, macOS, and WSL; native
Windows installation is not supported by these Bash scripts.

## Featured Skills

### Co-Scientist (`skills/co-scientist`)
A scientific research partner that develops an idea into grounded, verified,
written-up work. It is built around one rule — **verify substance, don't just
perform process** — and features:
- **Operating modes**: a lightweight path for quick questions and single
  derivations, and a full multi-phase pipeline for research projects.
- **Hypothesis ranking**: generates and ranks competing hypotheses before
  committing to one.
- **Verified mathematics**: step-by-step derivations with dimensional/limiting-case
  sanity checks and independent symbolic + numeric (`sympy`) verification — not
  just well-formatted output.
- **Grounded literature**: a survey with an explicit novelty / prior-art
  verdict; every citation goes through cite-check (real paper, official
  BibTeX, claim supported, `audit` ok before the report compiles).
- **Adversarial red-team**: an independent reviewer tries to break each result
  before it reaches the report.
- **Reproducible computation & data analysis**: seeds, an environment locked
  by uv (`uv.lock`), and effect sizes — for synthetic data and the user's real
  datasets.
- **Single-writer subagent orchestration**: a resumable run manifest, an
  assumptions/limitations ledger, and LaTeX reporting that compiles to PDF.
- **Composes the other skills, never copies them**: citations are
  cite-check's, figures plot-style's, Python and its uv environment
  code-style's, and report prose co-writer's. Each is loaded when its portion
  of the run begins, so an update to any of them reaches co-scientist with no
  edit to it.
- **MCP Toolbox** (`skills/co-scientist/mcp/`): the enforcement-critical core —
  step-chain CAS verification, file-locked manifest
  state, figure validation, and a gate-enforcing report compiler — implemented
  as an MCP server, so verdicts come from code the agent cannot narrate around.
  `scripts/install.sh` builds and registers it in every harness found on the
  machine; `bash skills/co-scientist/mcp/setup_mcp.sh` does the same step alone.
  The skill self-bootstraps: if the tools are absent at run time it runs this
  script itself and falls back to the identical CLI interface
  (`mcp/server.py call <tool> '<json>'`) for the current session.

### Cite-Check (`skills/cite-check`)
Citation integrity for anything the agent writes with references, grown out
of co-scientist's former `resolve_citation` tool and hardened against the ways an LLM
bibliography actually fails:
- **Existence, properly tested**: every entry's own DOI / arXiv id / bibcode is
  resolved (with OpenAlex/Crossref bulk prefetch on large bibliographies) and
  its title, authors (umlaut/transliteration, East-Asian name swaps, full-list
  and middle `et al.`, consortia), venue aliases, and year compared with the
  registry record — a real DOI on an invented title is a `MISMATCH`, not a pass.
  Entries with no identifier (including titleless AAS/MNRAS/physics entries)
  are searched across registries, and Crossref `publication_status` flags
  retracted or corrected papers.
- **Official BibTeX only**: entries are fetched from NASA ADS, Crossref,
  DataCite, INSPIRE or arXiv exports, stamped with a provenance comment, and
  inserted by the tool; nothing is hand-written.
- **Public GitHub repositories as citations**: a repository URL resolves to
  a software record built from its `CITATION.cff` (title, authors, software
  DOI, the paper its authors ask to be cited) and README. `verify_bib`
  catches a wrong repository, a paper filed under its code's URL, a fork, a
  renamed repository and a version that was never tagged. A repository with
  no DOI export gets an `@software` entry laid out from its own metadata,
  with the version or commit pinned. Support is judged against the README.
- **Search that does not trust the registries**: candidates from ADS, arXiv,
  Crossref, OpenAlex (including `/autocomplete/works` fallback) and INSPIRE are
  merged and re-ranked locally (Crossref and OpenAlex both rank a fraudulent
  republication of *Attention Is All You Need* first).
- **Standalone PDF & open-access full-text recall**: extracts embedded PDF
  `/URI` links and bibliography section boundaries (`bibliography_section`,
  `bibliography_candidates`), expands OA full-text retrieval (arXiv HTML/PDF/
  pinned GCS, PMC OA S3 + NCBI `idconv` JATS XML, OpenAlex Content API +
  Unpaywall, `<meta name="citation_pdf_url">`, plus `pdf_dir` bulk local PDF
  ingestion), and cleans PDF running headers/cover pages deterministically.
- **Claim support with coordinate-tag grounding**: each citation instance is
  extracted with its sentence, the cited paper's text is fetched and indexed
  with deterministic `(section, paragraph, sentence)` tags (with optional
  full-paper tagged reading and `wrap_untrusted` XML prompt-injection defense),
  an independent judge returns one of 5 verdicts, and the ledger accepts
  `SUPPORTS`/`PARTIAL`/`CONTRADICTS` only with verbatim quotes or resolved
  `evidence_tags` verified directly against the cached snapshot.
- **An audit gate, inert HTML report & Draft 2020-12 schemas**: `audit` fails
  on undefined keys, retracted/mismatched entries, and unsupported or unjudged
  claims; `correction_report` emits Markdown, JSON validated against
  `references/schemas/*.schema.json`, and a self-contained zero-JS CSP-locked
  tabbed HTML report.
- **Release-triggered public benchmarks** ([`skills/cite-check/benchmarks/`](skills/cite-check/benchmarks/README.md)):
  tracks precision, recall, F1, false-positive rate, retrieval containment, and
  grounding compliance across HALLMARK v1.2, CiteAudit, SciFact, and HealthVer,
  running automatically on every release tag (`compare` diffs any two runs).
- **MCP Toolbox** (`skills/cite-check/mcp/`), installed and registered by
  `scripts/install.sh`; `co-writer`, `co-scientist` and `deep-review` are meant to call it
  rather than verify citations themselves (`references/integration.md`).

### Deep Review (`skills/deep-review`)
Evidence-first, multi-perspective peer review and technical auditing for
scientific manuscripts, grant proposals, book chapters/tutorials, and faculty
job applications:
- **Segmented deep internal verification**: partitions full manuscripts
  (including appendices) into overlapping, non-contiguous logical segments with
  adaptive thinking tiers (`light` / `medium` / `high`) while keeping full-document
  context and scanning for hidden-text / white-on-white prompt injections.
- **External literature & competitor scouting**: runs a cutoff-enforced topical
  discovery adapter (OpenAlex, arXiv, optional Semantic Scholar) for ScholarPeer-style
  Domain Narratives and Adversarial Baseline Scouting, while delegating 100% of
  citation existence, retraction, full-text, and claim-support auditing—and
  verification of every suggested missing reference—to **`cite-check`**.
- **Multimodal figures & companion-code seams**: renders PDF pages and cropped
  figure/table PNGs (`pypdfium2` + `pillow`) to catch visual-vs-prose
  contradictions, and inspects companion repositories (`ast` + safe SymPy
  symbolic/dimensional checks) to catch equation-vs-code seams (such as
  detached gradients, missing normalization factors, or train/test leakage).
- **Orthogonal blind persona packs**: ships generic public worldview archetypes
  for `paper/`, `grant/`, `book_chapter/` (CIDL-evolved Student/Scientist/Practitioner
  authority model), and `faculty_app/` (distilled R1 committee archetypes), with
  private named persona and rubric overrides loaded from
  `$SCIENCE_SKILLS_PROFILE/deep-review/`. Never certifies prose voice.
- **Batched Skeptical Verifier & anti-committee-soup synthesis**: deterministically
  checks anchors, clusters duplicates, runs hard-capped hostile disproof batches
  (`1 / 4 / 6` calls across `Fast` / `Standard` / `Exhaustive` modes) to cut
  false positives, preserves genuine persona disagreements, and defaults to
  evidence-first critique (`CRITICAL` / `MAJOR` / `MINOR` / `SUGGESTION`) with
  opt-in post-ledger calibrated venue scoring and a stateful HITL triage queue.
- **Hybrid execution & interactive scoping**: declarative 3-round `<ask-user>`
  questionnaire (`get_review_questionnaire` / `configure_review`) supporting
  host-native subagents and/or parallel stateless multi-CLI/HTTP worker panels
  (`agy`, `claude`, `codex`, OpenAI-compatible HTTP) behind a dual-mode
  14-tool **MCP Toolbox** (`skills/deep-review/mcp/`), plus offline CI evals
  and a release-triggered `B0–B3` public benchmark harness (`skills/deep-review/evals/`,
  no scheduled cron).
- **Recorded release benchmarks (`v0.1.0`, 2026-12-10)**: controlled live
  `B0–B3` ablation on the 20-paper fast release-smoke split (`codex` /
  `gpt-6.2-sol` effort=`low`, cross-family judge `agy` / `gemini-4-carbon-low`,
  80/80 runs) achieved **0.0% → 80.0% strict / 100.0% logic-aware** recall on
  real **SciCoQA** paper–code discrepancies when `code_seam` activates in `B3`
  (replicated on `claude:sonnet` catching the Koopa bug at Rank #1 `F-001`),
  **40.0%** strict / **50.0%** PAT Math/CS logic-aware recall on **SPOT**, and
  **0.0%** prompt-injection flip rate with **100.0%** parser-alert & flaw
  recall across all four ablations (with tighter `B2`/`B3` finding-volume
  deduplication queued for v0.2; full tables in
  `skills/deep-review/references/benchmarks.md`).

### Hypothesis-Gen (`skills/hypothesis-gen`)
Standalone, domain- and harness-independent scientific hypothesis generation,
falsification-first reflection, proximity clustering, order-invariant
Bradley-Terry tournament ranking, non-destructive multi-operator evolution,
and contrastive discriminating experiment design:
- **Active dual-mode grounding**: runs cutoff-enforced literature retrieval
  (arXiv, OpenAlex, and domain adapters via **`cite-check`** so zero unverified
  citations enter cards) alongside optional read-only tabular EDA summaries
  (`HypoRefine` pattern) for data-driven discovery.
- **Heterogeneous multi-mode generation**: combines 4 generation modes
  (`literature_exploration`, `self_play_debate`, `assumption_hops`,
  `meta_review_expansion`) with 6 generalized brainstorming lenses (`scamper`,
  `triz`, `morphological`, `six_hats`, `biomimicry`, `reverse_assumptions`),
  explicit Inspiration Retrieval, and multi-CLI model-family mixing (`claude`,
  `codex`, `agy`, HTTP) with a configurable `min_family_floor` diversity quota.
- **Cross-family 6-tier Reflection funnel & POPPER falsification**: routes
  candidates to a disjoint model family (`family Y != X`) when >= 2 families
  are active, decomposing load-bearing `sub_assumptions[]`, gating every
  surviving hypothesis on decisive Popperian `falsification_tests[]`, and
  rejecting already-published, unfalsifiable, and narrow source-bound
  "novelty mirage" candidates.
- **Proximity graph & order-invariant Bradley-Terry tournament**: builds a
  deterministic TF-IDF/cosine (+ semantic override) proximity graph flagging
  near-duplicates (`>= 0.82`) and tracking Shannon diversity entropy, schedules
  proximity-weighted mandatory `A/B` + `B/A` side-swapped scientific debates,
  and fits global order-invariant **Bradley-Terry MLE** (Hunter MM algorithm)
  with 95% bootstrap confidence intervals and Elo display parity.
- **Non-destructive evolution, Meta-Review & Contrastive Discrimination**:
  applies 6 lineage-preserving operators (`grounding_enhancement`,
  `coherence_feasibility_repair`, `inspiration`, `combination`,
  `simplification`, `out_of_the_box`), propagates recurring Meta-Review flaws
  into subsequent rounds, and designs **Contrastive Discriminating
  Experiments** separating top competing hypotheses.
- **Modular `co-scientist` handoff & public benchmark harness**: ships a
  13-tool dual-mode **MCP Toolbox** (`skills/hypothesis-gen/mcp/`), private
  profile preset overrides (`$SCIENCE_SKILLS_PROFILE/hypothesis-gen/`),
  versioned `hypothesis_handoff.json` (`schema_version: "1.0.0"`) export for
  downstream `co-scientist` Phase 2/3 composition, offline CI starter evals,
  and a checkpointed `B0`–`B3-ensemble` public benchmark harness
  (`skills/hypothesis-gen/evals/benchmarks/`).

### Skill-Update (`skills/skill-update`)
On-demand, evidence-driven maintenance and recursive self-improvement for every
current and future skill, MCP toolbox, installer, and repository script in
`science-skills`:
- **Zero hardcoded skill lists & declarative contracts**: discovers targets
  dynamically via `skills/*/SKILL.md` plus optional
  `skills/<name>/maintenance.json` contracts (for example
  `skills/co-writer/maintenance.json` declares `$CO_WRITER_HOME` and
  `$SCIENCE_SKILLS_PROFILE/co-writer` as read-only external boundaries and
  `cowriter.py status --brief` as its read-only health probe).
- **On-demand intake with user scoping & private store**: supports
  `--skill <name>` (including self-updates via `--skill skill-update`),
  `--group <s1,s2,...>`, and `--all`, alongside user-supplied
  `--context-file`, `--chat-log`, `--context-text`, and `--example` inputs.
  Raw transcripts, signals, `Rejected`/`SensitiveToFiles` ledgers,
  `regression_pool/`, and `meta_eval/` archives live privately under
  `~/.science-skills/maintenance/` (`$SCIENCE_SKILLS_MAINTENANCE_HOME`), with
  the `science-skills` clone auto-registered in `workspaces.json` and external
  project repos strictly opt-in.
- **Contamination-filtered Stage 1 harvesting & 0% egress leak gate**:
  collects from user context, Claude JSONL, dynamically discovered Codex
  sessions, WAL-safe read-only Antigravity SQLite (`?mode=ro` without
  `immutable=1`), `.eval-runs/`, `git log`, and `status_cmd` with deterministic
  priority attribution, `_opaque_writes`/`agent_spans`/`RunnerExit`/self-session
  guards, and single-pass `redaction_rules.toml` egress scrubbing enforcing
  zero `FORBIDDEN_LEAK_PATTERNS` hits.
- **Stage 2–3 Hybrid Proposer Router in isolated `git worktree` sandboxes**:
  classifies signals across 7 defect classes inside `<EVIDENCE_BOUNDARY>`
  isolation (`TRUE` vs. `STOCHASTIC`; `ROUTE_PRIVATE`, `REJECT`, `KEEP_BASE`
  decoy safety), routes deterministic code/MCP bugs to single scoped
  `Capability` patching (Arm 2), reserves `Harness^2` `INV`/`DOM` + `k=1`
  contrastive probing (Arm 3) for `Steering` prose (blocking `.py` edits),
  uses one shared group packet for coupled `--group` updates, and gates simple
  v1 deterministic evolutionary search behind declared scorable evaluators +
  mandatory Phase 7 anti-reward-hacking diff audits.
- **Stage 4a/4b verification, Pilot 4 budgets & Mode A promotion**: runs
  offline `evaluation`/`pytest`/`check_code_style.py`/worktree-safe
  `verify_mcp.sh` checks, enforces non-increasing `SKILL.md` (`<= 350` lines
  for new skills) and `references/` (`<= 400` L/file, `<= 2,000` L/skill)
  budgets, protects a Tier-0 Frozen Kernel + 6-packet Meta-Replay gate on
  self-updates, runs a **Stage 4b Cross-Model Adversarial Breaker Gate**
  (`breaker_family != patcher_family`, max 2 repair cycles, append-only
  `test_reg_*.py` graduation, 2-model consensus or Mode A triage on `DISPUTED`
  blocks), and requires explicit human Mode A approval (`adopt | test | hold |
  reject`) before merging to `main` via a 14-tool dual-mode **MCP Toolbox**
  (`skills/skill-update/mcp/`) and CLI (`skills/skill-update/scripts/skill_update.py`).

### Co-Writer (`skills/co-writer`)
Writes and rewrites prose in the author's own voice — from rough notes, an
agent's draft or a collaborator's section — preserving the information and
changing only how it is said, across the author's genres: papers, tutorials
and software docs, blog posts, research grants, books and academic job
applications. No personal writing samples ship in this repository; each
user's voice profile lives privately outside the repo, in the `co-writer/`
folder of their private profile (`~/.co-writer/profile/`, or
`$CO_WRITER_PROFILE_DIR`). Key features:
- **One voice, layered by genre**: a `core/` profile holds what is the
  author's everywhere (claim ladder, spelling, Never words, words that stay)
  and `genres/<genre>/` overlays hold each genre's own rules, registers and
  verbatim specimens, rendered into one file at write time
  (`cowriter.py profile --genre G --render`). An overlay departs from the
  core only through a named override. Graded rules (`HARD` / `STRONG` /
  `LIGHT`), Never lists and specimens indexed by slot, as before. The
  profile can live in your own private git repository, linked on any
  machine with `cowriter.py init --link /path/to/private-voice`.
- **Routing**: `cowriter.py route --file F` decides a file's genre from what
  is on record, else from its suffix, path and text (`references/genres.json`),
  and says when to ask the author instead; the answer is remembered per file.
  New genres are one `cowriter.py init --genre <name>` away.
- **Preservation outranks voice**: numbers survive exactly, a claim never moves
  up the profile's ladder (`proves > demonstrates > shows > indicates > is
  consistent with > suggests`), the citation set never grows, LaTeX markup,
  code cells, inline code, links and roles pass through untouched, and
  flourish with no checkable content is dropped; `scripts/check_fixed.py`
  gates all of it (LaTeX, Markdown/MyST, notebooks, py:percent), and a cold
  read by an agent that never saw the input answers the question the writer
  cannot — would the author have written this.
- **Usable on day 1, grows from edits (or finished documents)**: running
  `python3 skills/co-writer/scripts/cowriter.py init` installs a `0.0.0`
  starter core and one starter overlay per genre that learn as you edit
  outputs. To jumpstart a genre from finished documents, extract their prose,
  run `references/extraction.md` for that genre, and answer
  `references/interview.md`. A version-1 (single, paper-only) profile is
  moved into `genres/paper/` by `cowriter.py migrate-profile`.
- **Improves from use, genre by genre**: every agent logs every rewrite
  through one script, `scripts/cowriter.py`, into one store,
  `~/.co-writer/`. When the author says "co-writer update",
  `scripts/update.sh` harvests those logs, each document's git history and
  the Claude Code, Codex and Antigravity transcripts, file by file in each
  file's format, into pairs of what an agent delivered and what the author
  kept, and has an agent digest each genre's new pairs into a proposal whose
  candidates are scoped to the genre, the core or an override. The profile
  changes only when the author rules on it ("co-writer review"). A fixed
  six-input `eval/` set scores each paper-profile version by how much the
  author still edits.
- **Citations go through cite-check**, never through co-writer's own
  reasoning: a rewrite that touches a citing sentence is re-judged against
  the cited paper, a citation gap is filled by `search_citation` → `bib_add`,
  and a draft is finished only when cite-check's `audit` is ok. co-writer
  keeps one check of its own — the citation set never grows or moves.

### Code Style (`skills/code-style`)
Every line of Python an agent writes follows the
[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html),
with a modern toolchain in place of Google's own:
- **The whole guide, restated**: `references/rules.md` goes through it
  section by section — imports of modules only, Google docstrings,
  exceptions, defaults, truthiness, resources, naming, `main()`, type
  annotations — with the reason for each rule, an example from scientific
  code, and the check that enforces it.
- **ruff for lint and format** in place of pylint and Black:
  `assets/ruff.toml` selects the ruff equivalents of the checks Google's
  pylintrc keeps and of the guide's own rules (80 columns, Google docstring
  convention, Google import order), each annotated with its guide section.
- **uv for Python, environments and dependencies**: projects through
  `uv init` / `uv add` with a committed `uv.lock`, standalone scripts through
  inline PEP 723 metadata — including where that block goes in a jupytext
  notebook.
- **mypy in place of pytype**, which Google has discontinued
  (`assets/mypy.ini`); every function signature is annotated.
- **A checker for what ruff cannot express** (`scripts/check_code_style.py`,
  standard library only): member imports resolved against the real packages,
  NumPy- or reST-style docstrings, a notebook's title cell standing in for
  its module docstring, `@staticmethod`, asserts used for validation,
  unclosed h5py/FITS/xarray handles and figures, the TODO layout, top-level
  program code, and more — 30 rules, each tied to a guide section, with
  tests.
- **Research code in mind**: shapes and units in docstrings, NumPy
  truthiness, paper notation with a citation, explicit random generators,
  and notebook-specific allowances agreed with `jupytext` and `plot-style`.
- **Followed across the repository**: the examples of `jupytext` and
  `plot-style`, plot-style's helper and checker, co-writer's scripts and
  co-scientist's script template are all written to it.

### Jupytext (`skills/jupytext`)
An agent skill that enforces the Jupytext percent format (`py:percent`) for all generated Python scripts. Key features:
- **Dual-Purpose Files**: Scripts are valid `.py` files AND openable as Jupyter notebooks in VS Code, JupyterLab, and PyCharm.
- **Clean Version Control**: Produces human-readable diffs unlike JSON-based `.ipynb` files.
- **Mandatory Structure**: Enforces YAML headers, cell delimiters, narrative markdown, and meaningful chunking.
- **Anti-Pattern Guards**: Prevents common LLM mistakes like missing headers, monolithic cells, and mixed markdown styles.
- **Code-style inside the cells**: the complete example follows `code-style` — modules imported, constants in a configuration cell, the figure closed once saved.

### Plot Style (`skills/plot-style`)
Enforces a single publication matplotlib aesthetic on every figure, derived from
the figure code in real AASTeX (AJ/ApJ) manuscripts. Key features:
- **Journal geometry**: figure widths are always the measured `\columnwidth` or
  `\textwidth` of a registered journal class (AASTeX by default; add another
  with one `register_journal()` call), heights a named aspect of that width — so
  figures drop into the manuscript unscaled and print with the same type size
  as the surrounding text.
- **One preamble, every glyph**: Computer Modern, text and math, at the
  manuscript's 9/10/12 pt, on ticks, labels, titles, legends,
  colorbars and annotations alike; inward ticks on all four sides; frameless
  legends — set once, never patched per-axis.
- **Idiom library** (`assets/plotstyle.py`): stacked histograms, shared
  colorbars, one-to-one comparisons, and equal-count running-median bands, each
  as a helper plus a copy-paste template in `references/recipes.md`. The
  helper follows `code-style` (typed, Google docstrings) and is imported as a
  module: `import plotstyle`, then `plotstyle.use_style()`.
- **Matplotlib's own palettes** unless the user names one: the default cycle
  for series, `viridis` for continuous data, pinned by the style sheet; a
  stated palette is installed once in the preamble and series still address
  it by `C`-index.
- **Press-ready output**: tight 300 dpi PNG, every time.
- **Enforced, not narrated**: `verify_style()` fails at run time if the face
  silently fell back to anything but Computer Modern, and `scripts/check_plot_style.py` lints a
  plotting script for invented figure sizes, vector output, boxed legends,
  hand-picked colours, unrequested third-party palettes and numeric font sizes.

### Slides Style (`skills/slides-style`)
Enforces the author's presentation style on every deck, measured from the XML of
eleven of their talks (2021-2026), with lessons from two Claude-made decks. The
style is public and is the default; who gives the talk (name, affiliation,
logos, headshots, the template deck) comes from the `slides/` folder of the
user's private profile, with placeholders when there is none. Key
features:
- **The figure is the slide**: one figure covering a third to a half of the
  slide, a few short labels with thin arrows into it, one bold takeaway, a
  small credit line; no bullets outside the summary, no cards, icons or
  decoration, no text under 36 px except 24 px credits.
- **House chrome**: 16:9 white slides, the title top-left in Title Case, a
  short blue dash under it and a small slide number, as in the author's own
  theme.
- **Native decks from a template**: every deck is the host's native deck (a
  Claude Slides artifact in Claude) copied from the author's template deck
  (title slide with name and affiliation logos, acknowledgements, statement,
  figure slide, summary with the closing formula, backup divider); PowerPoint
  and PDF come from the host's export. Logos and headshots stay in a local,
  uncommitted assets folder.
- **An alignment pass**: `scripts/check_deck.py` measures every element of a
  finished deck and reports near-miss edges and centres, uneven rows,
  overlaps, dangling arrows and chrome that drifts between slides, each with
  the exact value to set, plus a per-slide alignment score; it also checks the
  house rules (face, sizes, titles, bullets, notes, leftover placeholders).
- **Native math**: Unicode math in Latin Modern Math, and outline SVGs from
  LaTeX for stacked equations (`scripts/latex_to_svg.py`).

### Slides Animated (`skills/slides-animated`)
The second pathway for talks: a deck that tells its story in 3Blue1Brown-style
animation, built as a reveal.js web deck instead of the host's native slides.
Key features:
- **manim, ported**: a bundled JavaScript engine (`assets/motion/`) that ports
  3b1b's manimgl (MIT): its Bézier point lists and path alignment, rate
  functions, `Write`, `ShowCreation`, `Transform`, `TransformMatchingTex`,
  `FadeIn`, `FlashAround`, `ValueTracker` and updaters, `Axes` and graphs,
  camera moves, all with manim's defaults, drawn as SVG.
- **Verified against manim itself**: fixtures recorded from real manimgl
  (`npm test`), and a pixel comparison of static and mid-animation frames in
  which everything but TeX agrees to antialiasing.
- **Equations from MathJax**: one SVG path per glyph in New Computer Modern,
  sized and centred like manim's `Tex`, with parts selected by their TeX or a
  `\class{}` tag.
- **Clicks are steps**: each `await s.next()` becomes a reveal.js fragment;
  forward plays the step live, back and jumps rebuild its end state exactly.
- **Two looks**: 3b1b's dark one, or the house look of `slides-style`, from
  the same scene code.
- **Offline and checked**: `scripts/new_deck.py` vendors pinned, hash-checked
  reveal.js, MathJax and fonts into the deck; `scripts/render_deck.py` renders
  every step to PNG and PDF and reports layout and playback problems.

## Acknowledgments and Sources

This repository builds on published literature, open-source projects, technical
standards, and empirical measurements from the author's own manuscripts and
talks. Sources are grouped below by skill; when contributing or extending any
skill, follow the source-attribution rules in [AGENTS.md](AGENTS.md).

### Repository-Wide (Skill Design, Harnesses, Evaluation & Packaging)

- **[Gemini CLI Skill Best Practices](https://geminicli.com/docs/cli/skills-best-practices/)**:
  used to audit and structure skill instructions for adherence and progressive
  disclosure.
- **[Claude Agent Skills Best Practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)**:
  guidance on XML constraint tags (`<HARD-GATE>`, `<HARD-RULE>`), explicit
  anti-patterns, and progressive disclosure.
- **Harness & MCP specifications**:
  [Model Context Protocol](https://modelcontextprotocol.io/) (and the official
  Python SDK, MIT), [Claude Code skills](https://code.claude.com/docs/en/skills)
  and [MCP docs](https://code.claude.com/docs/en/mcp),
  [OpenAI Codex skills](https://learn.chatgpt.com/docs/build-skills) and
  [MCP docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), and
  [Google Antigravity skills](https://antigravity.google/docs/skills),
  [MCP](https://antigravity.google/docs/mcp), and
  [headless CLI docs](https://www.antigravity.google/docs/cli/headless/) —
  used by `scripts/install.sh`, the Harness Adapters, and `evals/`.
- **[aliradid/citation-needed](https://github.com/aliradid/citation-needed)**
  (MIT; reviewed at commit `8777c08` in `reviews/2026-10-20/review.md`):
  inspired the shared behavioral evaluation architecture (`evaluation/`,
  `evals/`), including planted-error recall, true-control false-alarm checks,
  omitted-claim tracking, and multi-agent runner separation.
- **IETF RFC 6901 — JSON Pointer** (P. Bryan, K. Zyp & M. Nottingham, 2013;
  [RFC 6901](https://datatracker.ietf.org/doc/html/rfc6901)): pointer syntax
  for `json_equals` checks in `evaluation/`.
- **[uv](https://docs.astral.sh/uv/)** (Astral, Apache 2.0 / MIT) and
  **[tomlkit](https://github.com/python-poetry/tomlkit)** (MIT): environment
  bootstrapping and comment-preserving TOML registration edits in
  `scripts/install.sh` and `scripts/install_config.py`.
- **Shared multi-CLI/HTTP LLM backend layer (`shared/llm_backends/`)**:
  ported and generalized from
  **[biprateep/we-have-alphaevolve-at-home](https://github.com/biprateep/we-have-alphaevolve-at-home)**
  (`v0.3.0`, © 2026 Local AlphaEvolve Contributors, Apache 2.0) into a 100%
  Python stdlib-only shared package reused by `skills/deep-review/` (via thin
  re-export shims) and future skills. Extends the upstream layer with an
  extensible backend registry (`registry.py`), single non-interactive
  `BROWSER=false` pre-flight auth probes (`discovery.py`), batch auth/quota
  circuit breaking (`AuthCircuitBreaker`), `0o555` empty-cwd isolation and
  `>32 KiB` NDJSON `stream-json` framing for `agy`, `CodexCLIEngine` stderr
  `tokens used` telemetry parsing, and cross-family weighted failover routing
  (`EnsembleRouter` / `BackendPool`).
- **Documentation site & GitHub Pages deployment** (`zensical.toml`, `docs/`,
  `.github/workflows/pages.yml`): built with
  **[Zensical](https://zensical.org/)**
  ([zensical/zensical](https://github.com/zensical/zensical), MIT; static site
  generator) and
  **[PyMdown Extensions](https://facelessuser.github.io/pymdown-extensions/)**
  (MIT; tabbed code blocks, admonitions, syntax highlighting, and Mermaid fences),
  and deployed via the official GitHub Pages actions
  **[actions/configure-pages](https://github.com/actions/configure-pages)**
  (`v5`, MIT),
  **[actions/upload-pages-artifact](https://github.com/actions/upload-pages-artifact)**
  (`v3`, MIT), and
  **[actions/deploy-pages](https://github.com/actions/deploy-pages)**
  (`v4`, MIT).

### Co-Scientist (`skills/co-scientist`)

- **[K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills)**
  (`skills/scientific-brainstorming`): supplied the initial scientific
  brainstorming workflow template and ideation frameworks, refactored into
  `references/strategy_index.md` and `references/strategies/*.md` with examples
  adapted for physics, mathematics, statistics, and AI.
- **[obra/superpowers](https://github.com/obra/superpowers)**
  (`skills/brainstorming`): inspired the phased process flow, explicit
  user-approval gating (`<HARD-GATE>`), and structured anti-patterns.
- **Google AI Co-Scientist** — J. Gottweis, W.-H. Weng, V. Natarajan et al.
  (2025), *"Towards an AI co-scientist"* (revised as *"Accelerating scientific
  discovery with Co-Scientist"*),
  [arXiv:2502.18864](https://arxiv.org/abs/2502.18864): directly inspired the
  optional Elo hypothesis tournament protocol (`references/protocols/tournament.md`:
  generate → pairwise scientific debate → Elo ranking → evolve → meta-review).
- **Foundational brainstorming & ranking literature** (underlying
  `references/strategies/` and `references/protocols/tournament.md`):
  - **Elo rating system**: A. E. Elo (1978), *The Rating of Chessplayers, Past
    and Present* (Arco Publishing) — deterministic pairwise rating updates
    (`K = 32`, starting rating 1200) in `tournament.md`.
  - **SCAMPER**: B. Eberle (1971), *SCAMPER: Games for Imagination Development*
    (building on A. F. Osborn, 1953, *Applied Imagination*) —
    `strategies/scamper.md`.
  - **Six Thinking Hats & Lateral Thinking / Provocation**: E. de Bono (1985),
    *Six Thinking Hats* (Little, Brown) and E. de Bono (1970), *Lateral
    Thinking* — `strategies/six_thinking_hats.md` and
    `strategies/provocation_and_random.md`.
  - **Morphological Analysis**: F. Zwicky (1969), *Discovery, Invention,
    Research through the Morphological Approach* (Macmillan) —
    `strategies/morphological_analysis.md`.
  - **TRIZ**: G. S. Altshuller (1984), *Creativity as an Exact Science: The
    Theory of the Solution of Inventive Problems* (Gordon and Breach) —
    `strategies/triz.md`.
  - **Biomimicry**: J. M. Benyus (1997), *Biomimicry: Innovation Inspired by
    Nature* (William Morrow) — adapted to physical and algorithmic analogies in
    `strategies/biomimicry_ai.md`.
- **Symbolic & numeric verification and literature discovery backends**:
  - **SymPy** — A. Meurer et al. (2017), *"SymPy: symbolic computing in
    Python"*, *PeerJ Computer Science* 3:e103,
    [doi:10.7717/peerj-cs.103](https://doi.org/10.7717/peerj-cs.103) (BSD-3-Clause),
    and **[mpmath](https://mpmath.org/)** (BSD-3-Clause): step-chain CAS
    verification (`mcp/server.py`, `references/protocols/cas_verification.md`).
  - **[arXiv API](https://info.arxiv.org/help/api/)** and **OpenAlex** —
    J. Priem, H. Piwowar & R. Orr (2022), *"OpenAlex: A fully-open index of
    scholarly works, authors, venues, institutions, and concepts"*,
    [arXiv:2205.01833](https://arxiv.org/abs/2205.01833): literature discovery
    endpoints.

### Cite-Check (`skills/cite-check`)

- **[cheyanneshariat/OverCite](https://github.com/cheyanneshariat/OverCite)**
  and **[biprateep/zerovibes](https://github.com/biprateep/zerovibes)**:
  `cite-check`'s registry search with official NASA ADS BibTeX export and its
  tiered title-search verifier grew directly from these two projects.
- **[color4-alt/CiteCheck](https://github.com/color4-alt/CiteCheck)** (MIT;
  reviewed at commit `fae7888` in `reviews/2026-10-20/review.md`): informed the
  modular engine separation (`mcp/cite_check_engine/`), advisory bibliography
  linting categories (`lint_bib`), PDF/manuscript input adapters, and opt-in
  Semantic Scholar / PubMed / dblp discovery adapters (while retaining stricter
  identity and official-export gates; no matching heuristics copied).
- **[aliradid/citation-needed](https://github.com/aliradid/citation-needed)**
  (MIT; reviewed at commit `8777c08` in `reviews/2026-10-20/review.md`):
  informed atomic claim decomposition (`register_claims`), explicit unchecked
  states, prioritized verification budgets (`verification_job`), actionable
  correction reports with annotated source copies (`correction_report`), and
  controlled planted-error evaluation (`skills/cite-check/evals/`).
- **Bibliographic registries, APIs & metadata standards**:
  - **NASA ADS** — M. J. Kurtz et al. (2000), *"The NASA Astrophysics Data
    System: Overview"*, *A&AS* 143, 41,
    [doi:10.1051/aas:2000170](https://doi.org/10.1051/aas:2000170)
    ([API](https://ui.adsabs.harvard.edu/)): astronomy/physics search, bibcode
    resolution, and official BibTeX export.
  - **Crossref & Retraction Watch** — G. Hendricks et al. (2020), *"Crossref:
    The sustainable source of community-owned scholarly metadata"*,
    *Quantitative Science Studies* 1(1), 414–427,
    [doi:10.1162/qss_a_00022](https://doi.org/10.1162/qss_a_00022);
    [Crossref registering updates](https://www.crossref.org/documentation/register-maintain-records/maintaining-your-metadata/registering-updates/)
    and [Crossref Retraction Watch data](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/):
    DOI resolution, BibTeX content negotiation, and directional retraction /
    correction status (`references/publication-status.md`).
  - **[DataCite REST API](https://api.datacite.org/)**,
    **[arXiv API & BibTeX](https://info.arxiv.org/help/api/)**,
    **OpenAlex** (Priem, Piwowar & Orr, 2022,
    [arXiv:2205.01833](https://arxiv.org/abs/2205.01833)), and
    **[INSPIRE-HEP API](https://inspirehep.net/api)**: canonical resolution,
    cross-linking, full-text discovery, and official BibTeX exports.
  - **[GitHub REST API](https://docs.github.com/en/rest)** and **Citation File
    Format (`CITATION.cff`)** — S. Druskat et al. (2021), *Citation File
    Format* v1.2.0,
    [doi:10.5281/zenodo.5171937](https://doi.org/10.5281/zenodo.5171937):
    software repository verification, `preferred-citation` detection, and
    `@software` metadata extraction.
  - **Opt-in discovery adapters** (`references/literature-sources.md`):
    **Semantic Scholar Academic Graph** — R. M. Kinney et al. (2023), *"The
    Semantic Scholar Open Data Platform"*,
    [arXiv:2301.10140](https://arxiv.org/abs/2301.10140)
    ([API docs](https://api.semanticscholar.org/api-docs/));
    **NCBI PubMed E-utilities** — E. Sayers, *"The E-utilities In-Depth:
    Parameters, Syntax and More"*,
    [NCBI Bookshelf NBK25499](https://www.ncbi.nlm.nih.gov/books/NBK25499/);
    **dblp** — M. Ley (2009), *"DBLP — Some Lessons Learned"*, *PVLDB* 2(2),
    1493–1500, [doi:10.14778/1687553.1687577](https://doi.org/10.14778/1687553.1687577)
    ([search API docs](https://dblp.org/faq/How+to+use+the+dblp+search+API.html)).
  - **[BibLaTeX](https://www.ctan.org/tex-archive/macros/latex/contrib/biblatex/)**
    and [plk/biblatex examples](https://github.com/plk/biblatex/blob/dev/bibtex/bib/biblatex/biblatex-examples.bib):
    entry-type rules, alternative fields, and macro/inheritance semantics for
    `lint_bib` (`references/bibliography-lint.md`).
  - **Open-access full-text APIs & standards** (`references/registries.md`,
    `references/schemas/`):
    **[PMC Open Access Subset / S3](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/)**
    and **[NCBI PMC ID Converter API](https://pmc.ncbi.nlm.nih.gov/tools/id-converter-api/)**
    (JATS XML full text), **[Unpaywall REST API](https://unpaywall.org/products/api)**,
    **[OpenAlex Content API](https://docs.openalex.org/)**,
    **[JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12)**
    (output schemas in `references/schemas/`), and **ISO 4 / ISSN LTWA**
    (venue abbreviation matching).
- **Public benchmark datasets & evaluation references**
  (`skills/cite-check/benchmarks/README.md`; downloaded on demand into
  gitignored `/.benchmark-cache/`, never bundled into `science-skills`):
  - **HALLMARK v1.2** — [rpatrik96/hallmark](https://github.com/rpatrik96/hallmark)
    ([arXiv:2607.18360](https://arxiv.org/abs/2607.18360), MIT): Track A primary
    reference-existence and bibliographic-integrity benchmark.
  - **CiteAudit** — [shiiiikw/CiteAudit](https://github.com/shiiiikw/CiteAudit)
    ([arXiv:2602.23452](https://arxiv.org/abs/2602.23452)): Track A raw
    citation-string parsing and verification benchmark.
  - **PaperAudit-Bench** — [TU2021/PaperAudit](https://github.com/TU2021/PaperAudit)
    ([arXiv:2601.19916](https://arxiv.org/abs/2601.19916), CC-BY-NC-SA-4.0):
    optional local-shard Track A/B adapter (`paperaudit_local`; never bundled).
  - **RefChecker** — [markrussinovich/refchecker](https://github.com/markrussinovich/refchecker)
    ([arXiv:2607.00738](https://arxiv.org/abs/2607.00738), MIT): informs the
    Conservative Existence operating point and optional JSON comparator adapter.
  - **SciFact** — [allenai/scifact](https://github.com/allenai/scifact)
    ([arXiv:2004.14974](https://arxiv.org/abs/2004.14974), CC BY-NC 2.0 claims /
    ODC-By 1.0 corpus) and **SciFact-Open** —
    [dwadden/scifact-open](https://github.com/dwadden/scifact-open)
    ([arXiv:2210.13777](https://arxiv.org/abs/2210.13777)): Track B retrieval,
    coordinate-tag grounding, and claim-support entailment benchmarks.
  - **HealthVer** — [sarrouti/healthver](https://github.com/sarrouti/healthver)
    & [dwadden/healthver_entailment](https://github.com/dwadden/healthver_entailment)
    ([arXiv:2109.10599](https://arxiv.org/abs/2109.10599)): Track B health-claim
    entailment benchmark.
- **Core Python dependencies**: **[HTTPX](https://www.python-httpx.org/)**
  (BSD-3-Clause; client lifecycle, resource limits, and proxy/TLS settings in
  `references/acquisition-efficiency.md`), **[pypdf](https://pypdf.readthedocs.io/)**
  (BSD-3-Clause), and **[PyYAML](https://pyyaml.org/)** (MIT).

### Deep Review (`skills/deep-review`)

- **Google PAT & Deep Review** — R. Jayaram, S. Tyler, D. Woodruff, C. Cortes,
  Y. Matias, V. Mirrokni & V. Cohen-Addad (2026), *"Towards Automating
  Scientific Review with Google's Paper Assistant Tool"*,
  [arXiv:2606.28277](https://arxiv.org/abs/2606.28277); R. Jayaram &
  V. Cohen-Addad (2026),
  [*"Analyzing technical documents with Deep Review"*](https://research.google/blog/analyzing-technical-documents-with-deep-review/)
  (Google Research blog, Oct 14, 2026); and the public
  [Deep Review v1 REST Discovery API](https://deepreview.googleapis.com/$discovery/rest?version=v1)
  (revision `20261209`): architectural blueprint for overlapping/non-contiguous
  document segmentation, adaptive thinking tiers, evidence-first non-scoring
  critique posture, 4-tier severity taxonomy (`CRITICAL` / `MAJOR` / `MINOR` /
  `SUGGESTION`), and polymorphic document anchoring (design inspiration only;
  **no proprietary Google code copied**).
- **ScholarPeer** — P. Goyal, M. Parmar, Y. Song, H. Palangi, T. Pfister &
  J. Yoon (2026), *"ScholarPeer: A Context-Aware Multi-Agent Framework for
  Automated Peer Review"*,
  [arXiv:2601.22638](https://arxiv.org/abs/2601.22638) (CC BY 4.0), and the
  author's local prototype
  **[biprateep/OpenScholarPeer](https://github.com/biprateep/OpenScholarPeer)**:
  informed the cutoff-enforced external literature expansion, Sub-Domain
  Historian narrative, Adversarial Baseline/Competitor Scout, and multi-aspect
  Q&A interrogation stream.
- **Automated peer-review verification, safety & benchmark literature**:
  - **TreeReview** — Y. Chang et al. (2025), *"TreeReview: A Dynamic Tree of
    Questions Framework for Deep and Efficient LLM-based Scientific Peer
    Review"*, [arXiv:2506.07642](https://arxiv.org/abs/2506.07642): dynamic
    question decomposition informing targeted verification prompts.
  - **PaperAudit-Bench** — Tu et al. (2026), *"PaperAudit-Bench: Benchmarking
    Error Detection in Research Papers for Critical Automated Peer Review"*,
    [arXiv:2601.19916](https://arxiv.org/abs/2601.19916)
    ([TU2021/PaperAudit](https://github.com/TU2021/PaperAudit),
    **CC-BY-NC-SA-4.0**): evidence-first flaw-detection taxonomy and opt-in
    research benchmark target (guarded by `--allow-noncommercial`; never
    bundled into MIT `science-skills`).
  - **DeepReviewer 2.0** (2026), *"DeepReviewer 2.0: A Traceable Agentic System
    for Auditable Scientific Peer Review"*,
    [arXiv:2604.09590](https://arxiv.org/abs/2604.09590)
    ([ResearAI/DeepReviewer-v2](https://github.com/ResearAI/DeepReviewer-v2)):
    informed the strict Claim–Evidence–Risk ledger contract.
  - **SPOT** — G. Son et al. (2025),
    [arXiv:2505.11855](https://arxiv.org/abs/2505.11855)
    ([guijinSON/SPOT](https://github.com/guijinSON/SPOT),
    [amphora/SPOT-MetaData](https://huggingface.co/datasets/amphora/SPOT-MetaData),
    **CC-BY-4.0**, open/ungated): retraction/errata-grade stress-test benchmark
    for release-triggered `nightly` / `weekly` / `release` tiers (dual-reported
    as full 83-paper strict Recall+Precision and PAT's 26-paper Math/CS slice).
  - **SciCoQA** — T. Baumgärtner & I. Gurevych (ACL 2026),
    [arXiv:2601.12910](https://arxiv.org/abs/2601.12910)
    ([UKPLab/scicoqa](https://github.com/UKPLab/scicoqa),
    [HF UKPLab/scicoqa](https://huggingface.co/datasets/UKPLab/scicoqa),
    **CC-BY-4.0** data / **Apache-2.0** code, open/ungated): 92 real and 543
    synthetic paper–code discrepancies with versioned arXiv PDFs and pinned
    GitHub commits, used in release-triggered `nightly` / `weekly` / `release`
    tiers to validate `audit_code_seams`.
  - **FLAWS** — Xi, Rao, Payan & Shah (2025),
    [arXiv:2511.21843](https://arxiv.org/abs/2511.21843)
    ([xasayi/FLAWS](https://github.com/xasayi/FLAWS),
    [HF xasayi/FLAWS](https://huggingface.co/datasets/xasayi/FLAWS), academic /
    upstream LaTeX licenses): 713 paper–error `.tex` pairs used in
    release-triggered `weekly` / `release` tiers for LaTeX ingestion and
    `Accuracy@10` flaw localization.
  - **PRISM** — Loc et al. (2026), *"PRISM: A Multi-Dimensional Benchmark for
    Evaluating LLM Peer Reviewers"*,
    [arXiv:2605.26730](https://arxiv.org/abs/2605.26730)
    ([prism-benchmark.github.io](https://prism-benchmark.github.io/)): holistic
    4-axis review quality benchmark and empirical motivation for specialized
    perspectives.
  - **PRISMM-Bench** — Selch et al. (2025),
    [arXiv:2510.16505](https://arxiv.org/abs/2510.16505)
    ([da-luggas/prismm-bench](https://github.com/da-luggas/prismm-bench),
    [wlin21at/PRISMM-Bench](https://huggingface.co/datasets/wlin21at/PRISMM-Bench),
    **Apache-2.0**, HF-gated requiring `HF_TOKEN`): multimodal figure/table/text
    inconsistency benchmark motivating `render_visuals` and `visual_audit`.
  - **REVIEWARENA-EVAL**
    ([Samarth0710/reviewarena](https://huggingface.co/datasets/Samarth0710/reviewarena),
    **CC-BY-4.0**, open/ungated with inlined OCR Markdown): opt-in venue scoring
    calibration benchmark (`weekly` / `release` tiers) and motivation for
    deterministic score–rationale consistency linting. *(Note:
    `WestlakeNLP/DeepReview-13K` and `Review-5K` were evaluated and explicitly
    excluded from automated continuous testing because their custom licenses
    prohibit real-world peer review use.)*
  - **AuditOwl** — Iversen et al. (2026), *"Evaluating the evidence trace of
    NeurIPS 2025 contributions with agentic code auditing"* (OpenReview), and
    **To Err Is Human** — F. Bianchi et al. (2025),
    [arXiv:2512.05925](https://arxiv.org/abs/2512.05925): motivated companion
    code-to-paper seam auditing (`audit_code_seams`) and safe symbolic/numeric
    checks.
  - **ICLR 2025 RCT** — N. Thakkar et al. (2025), *"Can LLM feedback enhance
    review quality? A randomized study of 20K reviews at ICLR 2025"*,
    [arXiv:2504.09737](https://arxiv.org/abs/2504.09737): motivated mandatory
    location + failure-mechanism + minimal-fix specificity.
  - **Prompt-injection & peer-review risk studies** — R. Ye et al. (2024),
    *"Are We There Yet? Revealing the Risks of Utilizing Large Language Models
    in Scholarly Peer Review"*,
    [arXiv:2412.01708](https://arxiv.org/abs/2412.01708): motivated
    `<untrusted_manuscript>` quarantine, hidden/tiny/white-text PDF scanning,
    and the prompt-injection canary evaluation suite.
- **[biprateep/we-have-alphaevolve-at-home](https://github.com/biprateep/we-have-alphaevolve-at-home)**
  (`v0.3.0`, Apache 2.0): ported and generalized the stateless isolated CLI/HTTP
  model-calling layer (`mcp/deep_review_engine/llm/`, hardened for Python 3.10+
  with `tomlkit`, thread-safe immutable `LLMRequest`, `agy` `>32 KiB`
  `stream-json` stdin routing, and multimodal staging) and the declarative
  multi-round `<ask-user>` multiple-choice questionnaire pattern
  (`questionnaire.py`).
- **[biprateep/conceptual_intro_to_deep_learning](https://github.com/biprateep/conceptual_intro_to_deep_learning)**
  (`docs/READERS.md`, `.claude/agents/student-reader.md`, `docs/ARCHAEOLOGY.md`,
  and historical `archive/REVIEWER_PERSONAS.md`): supplied the orthogonal reader
  authority hierarchy, anti-committee-soup arbitration rules, bounded batched
  verifier cap (Dead End 16), and the empirical rule prohibiting AI prose/voice
  self-certification.
- **Author's local `faculty-blind-review` & seam-audit prototypes**: distilled
  into the public generic `assets/personas/faculty_app/` archetypes (with zero
  living-person names in the public repository), the 2-stage objective-dossier
  $\to$ blind-persona workflow, and the equation-vs-code seam checklist.
- **Antigravity Teamwork Document Review & `scientific-literature` citation
  patterns** ([antigravity.google/docs/teamwork](https://antigravity.google/docs/teamwork/)):
  architectural inspiration for two-phase scoping, adversarial verification
  gates, `(section, paragraph, sentence)` coordinate maps, and untrusted-text
  XML escaping (**design inspiration only; no proprietary code copied**).
- **Runtime Python dependencies** (`skills/deep-review/mcp/requirements.txt`):
  **[pypdfium2](https://github.com/pypdfium2-team/pypdfium2)** (Apache 2.0 /
  BSD-3-Clause), **[Pillow](https://python-pillow.org/)** (HPND / MIT-CMU),
  **[pypdf](https://pypdf.readthedocs.io/)** (BSD-3-Clause),
  **[SymPy](https://www.sympy.org/)** (BSD-3-Clause),
  **[PyYAML](https://pyyaml.org/)** (MIT), and
  **[tomlkit](https://github.com/python-poetry/tomlkit)** (MIT).

### Hypothesis-Gen (`skills/hypothesis-gen`)

- **Google AI Co-Scientist** — J. Gottweis, W.-H. Weng, A. Daryin, T. Tu et al.
  (2026), *"Accelerating scientific discovery with Co-Scientist"*, *Nature*
  655(8122), 487–496,
  [doi:10.1038/s41586-026-10644-y](https://doi.org/10.1038/s41586-026-10644-y)
  (preprint [arXiv:2502.18864](https://arxiv.org/abs/2502.18864)): primary
  architectural inspiration for the Research Plan Config, Adaptive Supervisor,
  multi-mode Generation, 6-tier Reflection funnel, Proximity graph,
  non-destructive Evolution operators, and Meta-Review feedback propagation
  (**design inspiration only; no proprietary Google code copied**; adapted to
  be domain-independent, pluggable-tool, and Bradley-Terry ranked).
- **HypoGeniC, HypoRefine & HypoBench** — Y. Zhou, H. Liu, T. Srivastava,
  H. Mei & C. Tan (2024), *"Hypothesis Generation with Large Language Models"*,
  [arXiv:2404.04326](https://arxiv.org/abs/2404.04326); H. Liu, Y. Zhou, M. Li,
  C. Yuan & C. Tan (2025), *"Literature Meets Data: A Synergistic Approach to
  Hypothesis Generation"*,
  [arXiv:2410.17309](https://arxiv.org/abs/2410.17309); and H. Liu, S. Huang,
  J. Hu, Y. Zhou & C. Tan (2025), *"HypoBench: Towards Systematic and
  Principled Benchmarking for Hypothesis Generation"*,
  [arXiv:2504.11524](https://arxiv.org/abs/2504.11524)
  ([ChicagoHAI/hypothesis-generation](https://github.com/ChicagoHAI/hypothesis-generation),
  **MIT**): informed dual Literature + Data (`data_driven`) grounding and
  counterexample-driven refinement, and serves as a permissive core benchmark
  target (`HDR`, held-out utility).
- **Literature-graph & inspiration-decomposition frameworks**:
  - **ResearchAgent** — J. Baek, S. K. Jauhar, S. Cucerzan & S. J. Hwang (2025),
    *"ResearchAgent: Iterative Research Idea Generation over Scientific
    Literature with Large Language Models"*, *NAACL-HLT 2025* (pp. 6709–6738),
    [arXiv:2404.07738](https://arxiv.org/abs/2404.07738)
    ([JinheonBaek/ResearchAgent](https://github.com/JinheonBaek/ResearchAgent)):
    informed citation-graph traversal and entity-bridging literature
    exploration.
  - **SciMON** — Q. Wang, D. Downey, H. Ji & T. Hope (2024), *"SciMON:
    Scientific Inspiration Machines Optimized for Novelty"*, *ACL 2024*,
    [doi:10.18653/v1/2024.acl-long.18](https://doi.org/10.18653/v1/2024.acl-long.18)
    ([arXiv:2305.14259](https://arxiv.org/abs/2305.14259)), and **MOOSE-Chem** —
    Z. Yang, W. Liu, B. Gao, T. Xie, Y. Li, W. Ouyang, S. Poria, E. Cambria &
    D. Zhou (2025), *"MOOSE-Chem: Large Language Models for Rediscovering Unseen
    Chemistry Scientific Hypotheses"*, *ICLR 2025*,
    [arXiv:2410.07076](https://arxiv.org/abs/2410.07076): motivated explicit
    Inspiration Retrieval separated from hypothesis composition and evolutionary
    recombination.
  - **EvoNarrator** — X. Le, P. Qian, Y. Zhai, X. Zhang, Q. Liu, F. Dawei &
    B. Ding (2026), *"EvoNarrator: Modeling Scientific Evolution for Feasible
    Hypothesis Generation"*, *ACL 2026* (pp. 11846–11865),
    [doi:10.18653/v1/2026.acl-long.544](https://doi.org/10.18653/v1/2026.acl-long.544):
    informed Problem–Method–Limitation–Future-Work evolutionary trajectory
    grounding in Generation.
  - **HypoEvolve** — J. Liu, M. Hu, J. Chen, J. Kong, P. Jagannatha et al.
    (2026), *"HypoEvolve: Genetic Algorithms Enable Multi-Agent LLMs to Discover
    Scientific Hypotheses"*,
    [arXiv:2609.15938](https://arxiv.org/abs/2609.15938): informed explicit
    generational population lineage tracking and diversity-floor accounting.
- **Falsification, contrastive discrimination & Bayesian surprise**:
  - **POPPER** — K. Huang, Y. Jin, R. Li, M. Y. Li, E. Candès & J. Leskovec
    (2025), *"Automated Hypothesis Validation with Agentic Sequential
    Falsifications"*, *ICML 2025* (*PMLR* 267),
    [arXiv:2502.09858](https://arxiv.org/abs/2502.09858)
    ([snap-stanford/POPPER](https://github.com/snap-stanford/POPPER), CC BY 4.0
    paper): motivated falsification-first Tier 4 Reflection and mandatory
    `falsification_tests[]` with explicit falsifying outcomes.
  - **Contrastive Discovery** (2026), *"Contrastive Discovery: Open-Ended
    Scientific Discovery over Competing Explanations"*,
    [arXiv:2611.14514](https://arxiv.org/abs/2611.14514) (CC BY-NC-SA 4.0
    paper): conceptual inspiration for **Contrastive Discriminating
    Experiments** separating competing explanations (`H_a` vs. `H_b`) rather
    than pointwise scoring alone (**concept only; no code copied**).
  - **AutoDiscovery** — D. Agarwal, B. P. Majumder, R. Adamson, M. Chakravorty
    et al. (2025), *"AutoDiscovery: Open-ended Scientific Discovery via Bayesian
    Surprise"*, *NeurIPS 2025*,
    [arXiv:2507.00310](https://arxiv.org/abs/2507.00310) (CC BY 4.0): informed
    Bayesian surprise epistemic value framing in `data_driven` discovery mode.
- **Order-invariant pairwise ranking (Bradley-Terry MLE)**:
  - R. A. Bradley & M. E. Terry (1952), *"Rank Analysis of Incomplete Block
    Designs: I. The Method of Paired Comparisons"*, *Biometrika* 39(3/4),
    324–345, [doi:10.2307/2334029](https://doi.org/10.2307/2334029), and
    D. R. Hunter (2004), *"MM algorithms for generalized Bradley-Terry models"*,
    *The Annals of Statistics* 32(1), 384–406,
    [doi:10.1214/aos/1079120141](https://doi.org/10.1214/aos/1079120141): exact
    mathematical formulation of `fit_bradley_terry` and `fit_bradley_terry_reference`.
  - Y. Zhang, H. Zhang, W. Ji, T. Hua, N. Haber et al. (2025), *"From
    Replication to Redesign: Exploring Pairwise Comparisons for LLM-Based Peer
    Review"*, *NeurIPS 2025*,
    [arXiv:2506.11343](https://arxiv.org/abs/2506.11343): empirical motivation
    for global Bradley-Terry ranking over sparse pairwise judgments instead of
    path-dependent sequential Elo.
- **Empirical failure-mode studies & public benchmarks**
  (`skills/hypothesis-gen/evals/benchmarks/`):
  - **DiscoveryBench** — B. P. Majumder, H. Surana, D. Agarwal, B. D. Mishra
    et al. (2025), *"DiscoveryBench: Towards Data-Driven Discovery with Large
    Language Models"*, *ICLR 2025*,
    [arXiv:2407.01725](https://arxiv.org/abs/2407.01725)
    ([allenai/discoverybench](https://github.com/allenai/discoverybench),
    **ODC-BY**): permissive core data-driven benchmark (`HMS` faceted matching).
  - **LiveIdeaBench** — K. Ruan et al. (2025/2026), *"LiveIdeaBench: Evaluating
    LLMs' Divergent Thinking Capabilities for Scientific Idea Generation with
    Minimal Context"*, *Nature Communications*,
    [arXiv:2412.17596](https://arxiv.org/abs/2412.17596)
    ([x66ccff/liveideabench](https://github.com/x66ccff/liveideabench), HF
    `6cf/liveideabench-DLC-250127`): permissive divergent-ideation benchmark and
    empirical motivation for multi-family ensemble generation across the
    Originality–Feasibility Pareto frontier.
  - **ResearchBench** — Y. Liu, Z. Yang, J. Ni, B. Gao, Y. Li, S. Tang &
    D. Zhou (2026), *"ResearchBench: Benchmarking LLMs in Scientific Discovery
    via Inspiration-Based Task Decomposition"*, *Findings of ACL 2026*,
    [arXiv:2503.21248](https://arxiv.org/abs/2503.21248) (code
    [ankitala/ResearchBench](https://github.com/ankitala/ResearchBench) **MIT**;
    dataset HF [ankilok/ResearchBench](https://huggingface.co/datasets/ankilok/ResearchBench)
    **CC-BY-NC-4.0**, gated): opt-in non-commercial benchmark target guarded by
    `--allow-noncommercial` (**never bundled into MIT `science-skills`**).
  - **MechHypoBench** — X. Xie, Q. Long, M. Xiao, W. Ju, Y. Zhou, H. Zhu &
    X. Wang (2026), *"From Scientific Observations to Mechanisms: Benchmarking
    Hypothesis Generation by AI Scientists"*,
    [arXiv:2610.05197](https://arxiv.org/abs/2610.05197): opt-in mechanistic
    data-driven benchmark target (`MCA`, guarded by `--allow-noncommercial`).
  - **RQ-Bench** — S. Sinhahajari, N. Majumder & S. Poria (2026), *"On the
    Limits of LLM-as-Judge for Scientific Novelty Assessment"*,
    [arXiv:2606.12071](https://arxiv.org/abs/2606.12071) (HF
    `declare-lab/rq-bench`): documented the LLM-judge "novelty mirage" and
    narrow/source-bound RQ bias, motivating retrieved prior-art grounding,
    cross-family judge guards, synthetic novelty-mirage canaries, and opt-in
    calibration benchmarking (`--allow-noncommercial`).
  - **AgentIdeaBench** — Y. Mo, T. Zheng, Y. Gao, R. Wang et al. (2026),
    *"AgentIdeaBench: Benchmarking Scientific Ideation in the Agent Era"*,
    [arXiv:2609.07611](https://arxiv.org/abs/2609.07611)
    ([HKUST-KnowComp/AgentIdeaBench](https://github.com/HKUST-KnowComp/AgentIdeaBench),
    CC BY 4.0): empirical evidence that active literature exploration scales
    ~2× faster than static prompting.
  - **Ideation-execution & diversity studies** — C. Si, D. Yang & T. Hashimoto
    (2024), *"Can LLMs Generate Novel Research Ideas? A Large-Scale Human Study
    with 100+ NLP Researchers"*,
    [arXiv:2409.04109](https://arxiv.org/abs/2409.04109); C. Si, T. Hashimoto &
    D. Yang (2025), *"The Ideation-Execution Gap: Execution Outcomes of
    LLM-Generated versus Human Research Ideas"*,
    [arXiv:2506.20803](https://arxiv.org/abs/2506.20803); and T. Xu et al.
    (2026), *"Idea2Story: An Automated Pipeline for Transforming Research
    Concepts into Complete Scientific Narratives"*,
    [arXiv:2601.20833](https://arxiv.org/abs/2601.20833): motivated deep
    sub-assumption audits, skeptical feasibility critique, and active proximity
    diversity controls.
- **Internal repository lineage**: reuses `shared/llm_backends/` (adapted from
  [biprateep/we-have-alphaevolve-at-home](https://github.com/biprateep/we-have-alphaevolve-at-home)
  `v0.3.0`, Apache 2.0), generalizes brainstorming strategy lenses from
  `skills/co-scientist/references/strategies/`, delegates citation verification
  to `skills/cite-check/`, and mirrors `skills/deep-review/`'s dual-mode
  MCP/CLI and benchmark harness conventions.

### Skill-Update (`skills/skill-update`)

- **Google Dream-RSI** — T. Zheng, X. Wu, Z. Zhang, Z. He, C. Zhang,
  B. Coleman et al. (2026), *"Dream-RSI: Recursive Self-Improvement through
  Evolving Worlds"*, [arXiv:2609.14858](https://arxiv.org/abs/2609.14858);
  **[google-research/dream-rsi](https://github.com/google-research/dream-rsi)**
  (commit `8ec35bd2`, Apache 2.0) and
  **[zhengkid/Dream-RSI](https://github.com/zhengkid/Dream-RSI)** (commit
  `b92bc1ea`): adapted all-history replay accumulation (Table 2: `1.90` vs.
  `1.59` current-round-only), incumbent competition, and separating environment
  (`compile_env`) failures from repairable bugs into `regression_pool/`
  ("dreaming"); **no upstream code copied**. **Evaluated and rejected:** global
  directional prompt injection (`GUIDANCE=1`, empirically harmful in Sec. 5.1)
  and fixed `W × R` discovery grids (`TraceEnv`/`plan_grid`). **Excluded
  upstream benchmarks:** `SimpleTES` (GNU AGPL-3.0 copyleft, excluded even by
  Dream-RSI) and `KernelBench` (MIT, GPU-only).
- **Google `Harness^2`** — R. Xu, Y. Chen, Z. CuiZhu, B. D. Mishra, Y. Ming,
  H. Yu, R. Han, C.-Y. Lee & T. Pfister (2026), *"Harness^2: Recursive Agent
  Harnessing for an Open World"*,
  [arXiv:2610.14224](https://arxiv.org/abs/2610.14224) (CC BY 4.0);
  **[google-research/harness2](https://github.com/google-research/harness2)**
  (commit `68688175`, Apache 2.0): adopted two-level recursion separation,
  `context/` + `EVIDENCE_BOUNDARY` prompt-injection isolation, short-path
  rollout sandbox isolation (`PR #112`), `RunnerExit` non-zero/`SIGKILL`
  annotations (`PR #122`), `SCRUB_ENV` credential scrubbing (`PR #37`), and
  `inputs_fingerprint` invalidation (`PR #76`); adapted `INV`/`DOM` + `k=1`
  contrastive probing for `Steering` prose, `Experience Reflector`
  (`helped | hurt | no observed effect | confounded` + `NO_ENTRY`), C1–C8
  script offload, and `harness2/demo.py` planted-defect smoke patterns;
  **no upstream code copied**. **Evaluated and rejected:** `4k`-rollout `k>1`
  scaling. **Excluded upstream benchmarks:** `WorkBuddy-Bench` (custom Tencent
  license with EU territorial restriction + Docker office/web domain),
  `JobBench`, and `Harvey LAB`.
- **Microsoft AutoSaddler** — S. Park, W. Kim, R. Tan, J. Zhang, W.-S. Han,
  P. Gao, C. Park, Y. Yao, R. Fu, E. Nallipogu, Q. Lin, S. Rajmohan & D. Zhang
  (2026), *"AutoSaddler: Automatic Harness Optimization with Durable Updates
  from Agent Execution Traces"*, *NeurIPS 2026*,
  [arXiv:2608.23041](https://arxiv.org/abs/2608.23041);
  **[microsoft/AutoSaddler](https://github.com/microsoft/AutoSaddler)**
  (`v0.2.0`, commit `bb0217ae`, MIT; V1 adapted from
  **[gepa-ai/gepa](https://github.com/gepa-ai/gepa)**, MIT): adapted
  `Capability` vs. `Steering` patch phase locks (blocking `.py` edits during
  steering repairs), causal failure-trace debugging, `TRUE` vs. `STOCHASTIC`
  reflection, `SensitiveToFiles` fragility tracking, isolated git worktrees +
  append-only `EvoDAG` `events.jsonl` lineage, and anti-cheating diff
  verification (`MetaAREVerifier`); **no upstream code copied**. **Evaluated
  and rejected:** `max_rollouts=30000` batch scale. **Excluded upstream
  benchmarks:** `GAIA2` and `SWE-Bench Pro` (runner unreleased); `Terminal-Bench
  2.0` (MIT split manifests) retained as an external sanity-check reference
  only.
- **[tigerless-labs/autoharness](https://github.com/tigerless-labs/autoharness)**
  (commit `9e75f564`, `.claude-plugin/plugin.json` `v0.6.0` / git tag `v0.2.5`,
  MIT): adapted the propose-only reflector + deterministic promoter boundary,
  single-pass `redaction_rules.toml` egress sanitization, read-only owner
  deduplication, `absorbed_into` umbrella folding for size budgets,
  `last_run.json` anti-silence reporting, and observational
  `use`/`view`/`patch`/`reused_gen` adherence telemetry; **no upstream code
  copied**. **Evaluated and rejected:** Claude-only `hooks.json`/`claude -p`
  coupling, strict `25`-line `SKILL.md` cap, and low-`use` auto-eviction.
  *(Disambiguation: distinct from Google DeepMind's unrelated game
  action-filtering paper **AutoHarness** — X. Lou, M. Lázaro-Gredilla,
  A. Dedieu, C. Wendelken, W. Lehrach & K. P. Murphy (2026), *"AutoHarness:
  improving LLM agents by automatically synthesizing a code harness"*,
  [arXiv:2603.03329](https://arxiv.org/abs/2603.03329), cited for
  disambiguation only.)*
- **Local AlphaEvolve & evolutionary coding foundations** (Issue #63):
  **[biprateep/we-have-alphaevolve-at-home](https://github.com/biprateep/we-have-alphaevolve-at-home)**
  (`v0.3.0`, commit `c04fd825`, Apache 2.0), building on **AlphaEvolve** —
  A. Novikov, N. Vũ, M. Eisenberger, E. Dupont, P.-S. Huang et al. (2025),
  *"AlphaEvolve: A coding agent for scientific and algorithmic discovery"*,
  [arXiv:2506.13131](https://arxiv.org/abs/2506.13131)
  ([google-deepmind/alphaevolve](https://github.com/google-deepmind/alphaevolve))
  — and **ERA** — E. Aygün, A. Belyaeva, G. Comanici, M. Coram et al. (2026),
  *"An AI system to help scientists write expert-level empirical software"*,
  *Nature* 654(8120), 909–916,
  [doi:10.1038/s41586-026-10658-6](https://doi.org/10.1038/s41586-026-10658-6)
  ([google-research/era](https://github.com/google-research/era)): informed the
  admission-gated simple v1 deterministic evolutionary optimizer adapter
  (`evolution_adapter.py`) and mandatory **Phase 7** line-by-line
  anti-reward-hacking diff audit (`benchmarks/` retained as optional CPU
  adapter validation reference).
- **HAL / CORE-Bench (motivation & external reference only)** — S. Kapoor,
  B. Stroebl, P. Kirgis, N. Nadgir, Z. S. Siegel et al. (2025), *"Holistic
  Agent Leaderboard: The Missing Infrastructure for AI Agent Evaluation"*,
  [arXiv:2510.11977](https://arxiv.org/abs/2510.11977): cited for empirical
  harness-sensitivity motivation (`tigerless-labs/autoharness`); not a repo
  dependency.
- **Internal repository lineage**: reuses `shared/llm_backends/` for
  cross-family multi-CLI/HTTP execution (`BROWSER=false`, `AuthCircuitBreaker`,
  `0o555` empty-cwd `agy` isolation, ephemeral `CODEX_HOME`) and adapts
  `skills/co-writer/` (`v1.1.0`, MIT) external-store, cross-harness transcript
  harvesting, `_opaque_writes`/`agent_spans` contamination guards, and
  persistent `Rejected` ledger idioms while keeping `$CO_WRITER_HOME` strictly
  owned by `co-writer` via `skills/co-writer/maintenance.json`.

### Co-Writer (`skills/co-writer`)

- **[lout33/writing-style-skill](https://github.com/lout33/writing-style-skill)**:
  packaging pattern — a thin `SKILL.md` over a separate voice profile and the
  "return only the rewritten text" output discipline.
- **[Artificial Corner, "Voice"](https://artificialcorner.com/p/voice)** and
  **[AI Blew My Mind, "Claude Skills: AI that writes like you"](https://aiblewmymind.substack.com/p/claude-skills-ai-write-like-you)**:
  supplied the interview instrument (pushing back on vague answers, rejecting
  aspirational and generic rules, grading rules `HARD` / `STRONG` / `LIGHT`,
  weighting rejections over preferences) and the extraction-first workflow with
  a profile size cap.
- **[biprateep/conceptual_intro_to_deep_learning](https://github.com/biprateep/conceptual_intro_to_deep_learning)**
  (`.claude/skills`): supplied the cold-read protocol (`references/cold-read.md`),
  the trim protocol (`references/trim.md`: measure first, two classes of cut,
  scaffolding never cut, author rules on each), the tested route for profile
  changes, and the ported `scripts/check_fixed.py` and
  `scripts/check_mannered.py`.
- **Burrows's Delta** — J. Burrows (2002), *"‘Delta’: a Measure of Stylistic
  Difference and a Guide to Likely Authorship"*, *Literary and Linguistic
  Computing* 17(3), 267–287,
  [doi:10.1093/llc/17.3.267](https://doi.org/10.1093/llc/17.3.267): evaluated
  during the initial design pass (commit `f9c89c9`) on genre-matched control
  papers and empirically rejected as a voice signal in favor of qualitative
  extraction, author interviews, and verbatim specimens.

### Code Style (`skills/code-style`)

- **[Google Python Style Guide](https://google.github.io/styleguide/pyguide.html)**
  and its **[pylintrc](https://google.github.io/styleguide/pylintrc)**
  (© Google, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)):
  primary specification restated section by section in `references/rules.md`,
  mapped onto `assets/ruff.toml`, and extended by `scripts/check_code_style.py`
  (`GS001`–`GS030`).
- **PEP 723 — Inline script metadata** (O. Lev, 2023;
  [PEP 723](https://peps.python.org/pep-0723/)): standalone script and notebook
  dependency blocks (`SKILL.md`, `references/tooling.md`).
- **Toolchain**: **[Ruff](https://docs.astral.sh/ruff/)** and
  **[ruff-pre-commit](https://github.com/astral-sh/ruff-pre-commit)** (Astral,
  MIT; replacing `pylint` and `Black`/`Pyink`),
  **[uv](https://docs.astral.sh/uv/)** (Astral, Apache 2.0 / MIT), and
  **[mypy](https://mypy-lang.org/)** (MIT; replacing Google's discontinued
  `pytype`).
- **Scientific-code notation example** — D. W. Hogg, J. Bovy & D. Lang (2010),
  *"Data analysis recipes: Fitting a model to data"*,
  [arXiv:1008.4686](https://arxiv.org/abs/1008.4686): cited in
  `references/rules.md` (§3.16.5) as the worked example of paper-derived
  mathematical notation (`A`, `C`, `Y`) in internal scientific code.

### Jupytext (`skills/jupytext`)

- **[mwouts/jupytext](https://github.com/mwouts/jupytext)** (M. Wouts, MIT;
  [documentation](https://jupytext.readthedocs.io/)): source of the `py:percent`
  format specification (format version 1.3) — commented YAML header, `# %%` and
  `# %% [markdown]` cell delimiters, cell metadata tags, commented magics, and
  `jupytext --to ipynb` / `--sync` round-tripping.

### Plot Style (`skills/plot-style`)

- **[biprateep/desi-deep-pilot](https://github.com/biprateep/desi-deep-pilot)**
  (`notebooks/paper_*.ipynb` and `notebooks/utils.py`): source of the measured
  AASTeX figure widths, aspect-ratio table, publication rcParams, figure
  idioms, and the `better_step` helper.
- **[AASTeX](https://journals.aas.org/aastex-package-for-manuscript-preparation/)**
  (American Astronomical Society, LPPL): default journal geometry
  (`\columnwidth = 242.26653 pt`, `\textwidth = 513.11743 pt`).
- **Matplotlib** — J. D. Hunter (2007), *"Matplotlib: A 2D Graphics
  Environment"*, *Computing in Science & Engineering* 9(3), 90–95,
  [doi:10.1109/MCSE.2007.55](https://doi.org/10.1109/MCSE.2007.55)
  (PSF-based license): style-sheet architecture (`assets/paper.mplstyle`),
  default `tab10` property cycle, and default `viridis` colormap.
- **Typefaces**: **Computer Modern** (D. E. Knuth, 1986, *Computer Modern
  Typefaces*, Addison-Wesley), **Computer Modern Unicode (`CMU Serif`)**
  (A. V. Panov, SIL OFL), and **[GUST Latin Modern Roman](https://www.gust.org.pl/projects/e-foundry/latin-modern)**
  (B. Jackowski & J. M. Nowacki, GUST Font License) — the serif fallback chain
  enforced by `use_style()` and `verify_style()`.

### Slides Style (`skills/slides-style`)

- **Author's presentation corpus (2021–2026)**: empirically measured from the
  XML of eleven of the author's decks (`example-slides/`, summarized in
  `example-slides/style-analysis.md` and the private profile's
  `slides/evidence.md`), plus lessons from two Claude Slides decks.
- **Claude Slides artifact format** (Anthropic): native deck project schema
  (`project/deck.json`, `project/slides/*.html`, `1920 × 1080 px` canvas,
  `x-connector`, `data-build-in`) documented in `references/claude-slides.md`.
- **Typefaces & equation rendering**:
  **[Google Noto Sans & Noto Sans Bengali](https://fonts.google.com/noto)**
  (SIL OFL 1.1), **[GUST Latin Modern Math](https://www.gust.org.pl/projects/e-foundry/lm-math)**
  (GUST Font License; `latinmodern-math.otf`), and
  **[dvisvgm](https://dvisvgm.de/)** (M. Gieseking, GPL-3.0) with LaTeX for
  outline SVG display math (`scripts/latex_to_svg.py`).

### Slides Animated (`skills/slides-animated`)

- **[3b1b/manim](https://github.com/3b1b/manim)** (`manimgl`, commit `fafa083`,
  © 3Blue1Brown LLC, MIT): `assets/motion/` (`core.js`, `mobject.js`,
  `shapes.js`, `coordinates.js`, `animation.js`, `scene.js`, `svgpath.js`) is a
  JavaScript port of its Bézier point lists, alignment, rate functions,
  mobjects, and animations, credited at the top of each module and verified
  numerically and pixel-for-pixel against `manimgl` output
  (`references/verification.md`).
- **[3b1b/videos](https://github.com/3b1b/videos)** (commit `31f8ffe`,
  CC BY-NC-SA 4.0): analyzed across 110 files (181,731 lines of 2022–2026
  scenes; 10,715 `self.play` calls) for the empirical animation standards and
  usage counts in `references/manim-standards.md` — conventions and counts
  only, **no code copied**, and Pi creatures, logo, and end screens excluded.
- **[maloyan/manim-web](https://github.com/maloyan/manim-web)**: inspired the
  Layer 2 pixel-comparison verification harness against real `manim` renders
  (`references/verification.md`; not ported, as it targets ManimCE rather than
  `manimgl`).
- **Runtime, fonts & rendering stack** (`scripts/new_deck.py`,
  `scripts/render_deck.py`, `package.json`):
  **[reveal.js](https://revealjs.com/)** (H. El Hattab, MIT; pinned `6.0.2`),
  **[MathJax](https://www.mathjax.org/)** (Apache 2.0; pinned `4.1.3`) with
  **`@mathjax/mathjax-newcm-font`** (New Computer Modern),
  **[Fontsource Noto Sans](https://fontsource.org/fonts/noto-sans)**
  (`@fontsource/noto-sans` `5.3.1`, SIL OFL 1.1),
  **[Playwright](https://playwright.dev/)** (Microsoft, Apache 2.0), and
  **[Pillow](https://python-pillow.org/)** (HPND / MIT-CMU).
