# Versioning

This repo uses a single repo-level version with tags of the form
**`vMAJOR.MINOR.PATCH`** (e.g. `v0.4.0`).

## When to bump what

- **MAJOR** — breaking changes: a harness is removed or renamed, or its
  invocation/interface changes in a way that breaks existing users.
- **MINOR** — a new harness is added, or an existing harness gets a substantive
  revision (new capabilities, rewritten workflow).
- **PATCH** — fixes, typos, docs, and other changes that don't alter what a
  harness can do.

Individual harness iterations mentioned in commit messages (e.g. "co-scientist
v0.4") are informal working labels; the repo tag is the version of record.

## How to cut a release

From an up-to-date `main` with a clean tree:

```sh
scripts/release.sh v0.5.0
```

The script validates the version format, creates an annotated tag, and pushes
it. Pushing the tag triggers `.github/workflows/release.yml`, which:

1. Creates the GitHub release with auto-generated notes.
2. Runs the `cite-check` public benchmark suite (`harness/cite-check/benchmarks/`):
   Track B deterministic retrieval & coordinate-tag grounding (`scifact`, full
   dev split, zero LLM) and Track A reference existence (`hallmark_v1.2`,
   `dev` slice, zero LLM).
3. Uploads the versioned `run.json` and `report.md` benchmark receipts as
   GitHub release assets (and workflow summary tables) so any two releases can
   be diffed with `harness/cite-check/benchmarks/cli.py compare`.

No other steps are needed. See [harness/cite-check/benchmarks/README.md](harness/cite-check/benchmarks/README.md)
for details on running or comparing release benchmarks locally.

## History note

Tags `0.1` and `v0.2` predate this convention and are kept as-is. The
convention applies from `v0.4.0` onward.
