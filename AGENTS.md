# Repository Agent Instructions

This file governs all AI agents and contributors working on `research-harness`
(Codex, Antigravity, Claude Code via `CLAUDE.md`, and any other agent backend).

## Mandatory Rule: Cite and Acknowledge All Sources

Whenever you add a harness or materially extend an existing harness, workflow,
protocol, rubric, script, or evaluation — and draw on any published paper,
book, blog post, open-source repository, technical standard, API specification,
dataset, corpus, or font — you **MUST** record and acknowledge every source
before finishing your work. This includes prior work that was empirically
evaluated and rejected during design.

### Where to record sources

1. **`README.md` (`## Acknowledgments and Sources`)**: Add or update an entry
   under the matching harness subsection (`### <Harness Name> (\`harness/<name>\`)`),
   or under `### Repository-Wide` for cross-cutting tooling, backends, or
   evaluation. When adding a new harness, create a dedicated subsection for it
   in `## Acknowledgments and Sources`.
2. **Inside the harness**: Credit foundational and directly used sources in the
   harness's `SKILL.md` (`## Sources` or `## Source`) and in the specific
   `references/*.md` document where the method, data, or API is used.
3. **In ported or adapted code**: Retain a module-level header comment naming
   the upstream repository URL, license, copyright notice, and reviewed commit
   or version (see `harness/slides-style/assets/motion/*.js` for the pattern).
4. **In commits and pull requests**: Briefly note any newly cited or
   acknowledged sources in the commit message and PR description.

### Citation and license standards

- **Published literature (papers, books, RFCs, PEPs)**: Include author(s),
  year, exact title, venue or publisher, and a persistent identifier (DOI,
  arXiv ID, RFC/PEP number, or canonical URL). Verify every bibliographic
  detail and identifier (for example via `cite-check` or direct lookup) — never
  cite from memory.
- **Open-source repositories and dependencies**: Link to the canonical
  repository or project homepage, state its license, and record the commit hash
  or pinned version whenever code, measurements, or benchmarks depend on a
  specific snapshot.
- **State the scope of use explicitly**: Say *what* was taken (ported code,
  adapted workflow, empirical counts, design inspiration, runtime dependency,
  or evaluated-and-rejected baseline) and, where relevant, what was *not*
  copied.
- **Respect upstream licenses**: Preserve required copyright and license
  notices (MIT, BSD, Apache 2.0, CC BY, etc.). Never copy code from
  non-permissive or incompatible-license sources (e.g., CC BY-NC-SA); if a
  non-permissive source informs conventions or aggregate counts only, state
  explicitly that no code was copied.

## Repository Conventions

- **No private data or secrets in git**: Personal voice profiles, talk
  templates, headshots, logos, and API keys belong in the user's private
  profile (`~/.research-harness/profile/`) or OS keychain — never in this repo.
- **Every harness is backend-agnostic**: Keep `SKILL.md` compatible with Claude
  Code, OpenAI Codex, and Google Antigravity.
- **Verify changes offline before finishing**:
  - `python -m evaluation validate --require-coverage`
  - `python -m pytest --import-mode=importlib evaluation/tests evals/tests harness/*/evals/tests -q`
  - Run any harness-specific tests under `harness/<name>/tests/` or `scripts/tests/`
    touched by your changes.
