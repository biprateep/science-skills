# Documentation Site Maintenance Guide

This repository's GitHub Pages site (`https://biprateep.github.io/research-harness/`) is built with **[Zensical](https://zensical.org/)**. It is designed as a single directly editable Markdown page (`docs/index.md`) that both humans and AI agents can maintain with minimal friction and expand to multiple pages whenever needed.

## File Map

| Path | Purpose |
| :--- | :--- |
| `zensical.toml` | Zensical site configuration (`[project]`, `[project.theme]`, light/dark palettes, Markdown extensions, Mermaid support, `nav`). |
| `docs/index.md` | The single Markdown source of truth rendered into the published site. |
| `docs/requirements.txt` | Pinned `zensical` dependency for local builds and GitHub Actions. |
| `docs/tests/test_docs_site.py` | Automated checks for `zensical.toml`, 1:1 harness coverage, required sections, hygiene, and builds. |
| `.github/workflows/pages.yml` | GitHub Actions workflow that runs `zensical build --clean`, runs `python3 -m pytest docs/tests -q`, and deploys `./site` to GitHub Pages. |

## Routine Updates

### Edit site copy or installation instructions

Edit `docs/index.md` directly. Keep external repository links pointed at `https://github.com/biprateep/research-harness/blob/main/...` (relative links to files outside `docs/` will not resolve in the built site). Never include machine-specific home-directory paths, personal emails, or secrets.

### Add a new harness

Whenever a new `harness/<slug>/SKILL.md` is added to the repository:

1. Add a row to the **Harnesses** summary table in `docs/index.md` with its slug, category, runtime, private-profile flag, composed harnesses, and GitHub link (`harness/<slug>/SKILL.md`).
2. Add a concise 2–3 line bullet under the matching category subsection in `docs/index.md`.
3. Update the harness count (if referenced) and run `python3 -m pytest docs/tests -q` to verify 1:1 coverage across `harness/*/SKILL.md`.

### Record verified benchmark results

1. Locate `### Published Benchmark Runs` in `docs/index.md`.
2. Replace the placeholder admonition with the Markdown table shown in the HTML comment directly beneath it, appending only **verified live run results** (model ID, harness, dataset/split, metric, value, repeats, and commit hash).
3. Never report `replay` calibration scores as agent performance.

### Expand to multiple pages later

When the site outgrows a single page:

1. Add new Markdown files under `docs/` (for example, `docs/skills.md` or `docs/benchmarks.md`).
2. Register them under `nav` inside `[project]` in `zensical.toml`:

```toml
[project]
nav = [
  { "Overview" = "index.md" },
  { "Skills" = "skills.md" },
  { "Benchmarks" = "benchmarks.md" },
]
```

3. Update any section checks in `docs/tests/test_docs_site.py` if content moves out of `docs/index.md`.

## Local Preview & Validation

Run from the repository root using either `uvx` or a local virtual environment:

```sh
# Option A: ephemeral preview with uvx (no global install)
uvx --with-requirements docs/requirements.txt zensical serve

# Option B: local pip environment
pip install -r docs/requirements.txt
zensical serve
```

Before committing, run a clean build and the documentation tests:

```sh
zensical build --clean
python3 -m pytest docs/tests -q
```

Note: `site/` and `.cache/` are gitignored and should not be committed.

## Enabling GitHub Pages (One-Time Repo Setting)

In the GitHub repository settings:

1. Open **Settings → Pages**.
2. Under **Build and deployment**, set **Source** to **GitHub Actions**.
3. Push to `main` (or trigger **Deploy Documentation Site** manually via `workflow_dispatch` in the **Actions** tab).
