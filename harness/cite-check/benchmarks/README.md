# `cite-check` Public Benchmarking System

A repeatable, zero-ML-dependency, two-track public benchmarking suite for measuring `cite-check` (`cite_check_engine`) accuracy, grounding fidelity, latency, API efficiency, and commit-to-commit regressions on public scientific citation datasets.

- **Track A — Reference Existence & Bibliographic Integrity (Zero LLM Required):** Benchmarks `verify_bib`, `lint_bib`, `extract_cites`, `resolve_citation`, and `search_citation` directly against public hallucination and real-reference corpora.
- **Track B — Retrieval, Coordinate-Tag Grounding & Claim-Support Entailment:**
  - **Stage B1 (Zero LLM Required):** Deterministic `find_passages` + `structure.parse_document_structure` `[s, p, sent]` coordinate-tag rationale retrieval benchmark (100% offline against locally cached abstracts).
  - **Stage B2 (Pluggable LLM Judge + Real `record_support` Gate):** End-to-end claim-support entailment with verbatim/coordinate-tag enforcement, 1-retry grounding feedback, and official SciFact evaluation metrics.

---

## Why `harness/cite-check/benchmarks/` (Not `evals/`)?

This suite deliberately lives at `harness/cite-check/benchmarks/` rather than inside `harness/cite-check/evals/` or `harness/cite-check/tests/`:

1. **Preserves the `evals/` tree fingerprint:** `evaluation/contracts.py` hashes the entire `harness/cite-check/evals/` directory (`tree_digest(evals)`), and `harness/cite-check/evals/score.py` invalidates prior evaluation reports whenever that digest changes. Keeping public benchmarks outside `evals/` guarantees `python -m evaluation validate --require-coverage` remains untouched.
2. **Preserves offline, zero-skip regression CI:** `harness/cite-check/tests/run_regression.py` runs strictly offline and fails on any skipped test. Public benchmark self-tests live under `harness/cite-check/benchmarks/tests/` using tiny checked-in synthetic fixtures (`fixtures/`) with **zero network calls and zero skipped tests**.
3. **Never commits corpora or run outputs:** Downloaded raw datasets live in `/.benchmark-cache/` and timestamped reports live in `/.benchmark-runs/` — both gitignored. Only tiny synthetic CI fixtures and pinned slice manifests (`slices/*.json`) are checked into git.
4. **Python 3.10+ stdlib only:** No `datasets`, `huggingface_hub`, `pandas`, `scikit-learn`, or `torch` dependencies; runs inside `harness/cite-check/mcp/.venv` on Python 3.10–3.13+.

---

## Quickstart

Run all commands from the repository root using `harness/cite-check/mcp/.venv/bin/python` (the CLI automatically puts `harness/cite-check/mcp` on `sys.path`):

```bash
# 1. Inspect available datasets, local cache status, and pinned slices
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py list

# 2. Fetch and SHA-256 verify public datasets into /.benchmark-cache/
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py fetch \
  hallmark_v1.2 citeaudit scifact healthver

# 3. Generate or inspect a deterministic stratified slice (seed=20261209)
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py slice \
  hallmark_v1.2 --split dev_public --size 150 --seed 20261209

# 4. Run Track A — Reference existence & bibliographic integrity (zero LLM)
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-a \
  hallmark_v1.2 --split test_public --slice dev
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-a \
  citeaudit --slice dev --batch-size 25

# 5. Run Track B Stage B1 — Deterministic retrieval & coordinate tags (zero LLM, offline)
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-b \
  scifact --split dev --slice full --stage retrieval
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-b \
  healthver --split val --slice dev --stage retrieval

# 6. Run Track B Stage B2 — Full entailment + real record_support gate
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-b \
  scifact --split dev --slice dev --stage full --judge gemini --model gemini-2.5-pro
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-b \
  scifact --split dev --slice dev --stage full --judge command --judge-cmd "python my_judge.py"

# 7. Compare baseline vs. candidate runs for regressions
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py compare \
  .benchmark-runs/<baseline-run-id>/run.json \
  .benchmark-runs/<candidate-run-id>/run.json \
  --format markdown
```

Run the 100% offline self-test suite (zero network, zero skips):

```bash
harness/cite-check/mcp/.venv/bin/python -m unittest discover \
  -s harness/cite-check/benchmarks/tests -p 'test_*.py'
```

---

## Datasets & Licenses

Every fetched dataset is verified and logged with SHA-256 digests in `<cache_dir>/cache_manifest.json` (default `/.benchmark-cache/`, overridable via `CITE_CHECK_BENCHMARK_CACHE` or `--cache-dir`).

| Dataset ID | Track | Source / Paper | Scale & Splits | License | Notes |
|---|---|---|---|---|---|
| `hallmark_v1.2` | A (Primary) | `rpatrik96/hallmark` (`arXiv:2607.18360`) | 2,066 public BibTeX entries (`dev_public` 1,119; `test_public` 825; `stress_test` 122) across 14 hallucination types & 3 difficulty tiers | MIT | Direct GitHub raw JSONL; includes 6 atomic `subtests`. Preserves hex `bibtex_key` verbatim. |
| `citeaudit` | A (Secondary) | `shiiiikw/CiteAudit` (`arXiv:2602.23452`) | 9,442 raw citation strings (`realworld` + `generated`, boolean `GT`) | Research / Repo license | Direct GitHub raw JSON; exercises `extract_cites` raw-string parsing + verification. |
| `paperaudit_local` | A / B (Optional) | `TU2021/PaperAudit` (`arXiv:2601.19916`) | 220 AI/ML papers, >2,200 synthetic errors (`reference_background_fabrication`, `claim_distortion`) | Research / Repo license | Local-shard adapter (`--input-dir <path>`); no OpenReview/LlamaParse download required. |
| RefChecker export | A (Comparator) | `markrussinovich/refchecker` (`arXiv:2607.00738`) | User-supplied `refchecker --json` audit exports | MIT | Informs our Conservative Existence operating point; optional JSON comparator adapter. |
| `scifact` | B (Primary) | `allenai/scifact` (`arXiv:2004.14974`) | 5,183 abstracts; 300 labeled `dev` claims (124 `SUPPORT`, 64 `CONTRADICT`, 112 `NEI`; 209 CE pairs); 809 `train` claims | CC BY-NC 2.0 (claims) / ODC-By 1.0 (corpus) | Direct S3 `data.tar.gz`; sentence-level gold rationales test Stage B1 & Stage B2. |
| `scifact_open` | B (Secondary) | `dwadden/scifact-open` (`arXiv:2210.13777`) | 279 expert-verified claims over 500,000 abstracts | CC BY-NC 2.0 / ODC-By 1.0 | Direct S3 archive; streamed JSONL corpus index avoids loading all 500K abstracts into RAM. |
| `healthver` | B (Secondary) | `sarrouti/healthver` & `dwadden/healthver_entailment` (`arXiv:2109.10599`) | 14,330 pairs (`train` 10,590; `val` 1,917; `test` 1,823) | Research / Repo license | Real-world health claims paired with PubMed/COVID-19 abstracts and rationale sentences. |

---

## Metrics, Dual Operating Points & SciFact Scoring

### Track A: Dual Operating Points (Computed in One Pass)

Every Track A run scores `verify_bib` + `lint_bib` output simultaneously at two operating points with zero extra API calls:

| Engine Signal | Conservative (Existence / RefChecker-Aligned) | Strict (Bibliographic Integrity / HALLMARK-Aligned) |
|---|---|---|
| `NOT_FOUND` | Flagged (`HALLUCINATED`) | Flagged (`HALLUCINATED`) |
| `MISMATCH` | Flagged (`HALLUCINATED`) | Flagged (`HALLUCINATED`) |
| `PROBABLE` | `VALID` (not flagged as phantom) | Flagged (`HALLUCINATED`) |
| `VERIFIED` / `FOUND` with `author_list_match=False`, `venue_match=False`, or `lint_bib` `future_date` / `placeholder_author` | `VALID` (identity exists; benign drift) | Flagged (`HALLUCINATED`) |
| Clean `VERIFIED` / `FOUND` | `VALID` | `VALID` |
| `UNRESOLVED` | **Abstained** (never counted as `HALLUCINATED`) | **Abstained** (never counted as `HALLUCINATED`) |

- **Epistemic Integrity Rule:** `UNRESOLVED` (network timeout, HTTP 429/5xx, malformed registry response) is **never** scored as `HALLUCINATED`. Reports publish `unresolved_rate` alongside both **decided** metrics (`precision`, `recall`, `f1`, `fpr` with Wilson 95% CI, `mcc`, `tier_weighted_f1`) and **all-items Recall** (`TP / n_hallucinated_total`) so abstaining cannot game Recall.
- **Diagnostics:** Per-category (14 HALLMARK types), per-tier (Tier 1/2/3), and 6 atomic HALLMARK `subtests` breakdowns, plus exact `_RequestBudget` telemetry (`api_requests`, `api_searches`, `http_cache_hits`, `coalesced_waits`, `elapsed_seconds`, `p50_ms`, `p95_ms`).

### Track B: Stage B1 Retrieval & Stage B2 SciFact / Entailment Metrics

- **Stage B1 (Zero LLM):** Seeds each abstract into an isolated temp `CITE_CHECK_CACHE` via real `_record_cache_put` + `fetch_text`, runs real `find_passages(include_tags=True)`, and measures:
  - `rationale_sentence_recall@k`, `rationale_set_containment@k`, `rationale_sentence_precision@k`, `rationale_sentence_f1@k` (`k ∈ {1, 2, 3, 6}`), and `mrr`.
  - `tag_roundtrip_accuracy` (must be `1.000` via `structure.resolve_tag`) and `splitter_exact_alignment_rate`.
- **Stage B2 (Pluggable Judge + Real `record_support`):**
  - **Official `allenai/scifact-evaluator` Metrics** (`max_abstract_sents = 3`): `abstract_label_only`, `abstract_rationalized`, `sentence_selection`, and `sentence_label` (each P / R / F1).
  - **3-Way Classification:** `accuracy_3way`, `macro_f1_3way`, per-class P/R/F1 (`SUPPORTS`, `CONTRADICTS`, `UNSUPPORTED`, with `PARTIAL` mapped conservatively to `UNSUPPORTED` and tracked separately).
  - **Binary Citation-Error Detection:** `error_precision`, `error_recall`, `error_f1`, `false_accusation_rate_on_supports`, `accuracy`.
  - **Grounding & Epistemic Hygiene:** `grounding_first_pass_rate`, `grounding_final_rate`, `tag_grounding_share`, `quote_grounding_share`, `unverifiable_refusal_rate`, `invalid_output_rate`, `abstention_rate`.

### Non-Gating External Reference Comparison

Generated Markdown reports include a clearly labeled **Non-Gating Reference Comparison** note citing Google DeepMind Citation Checker published figures for directional context only (never used as CI gates, since datasets and protocols differ unless evaluated on the exact same slice):

- **Reference Existence (Gemini 4 Argon):** `90.2% ± 0.7%` Precision, `70.1% ± 1.8%` Recall (`~78.9%` F1).
- **Attributed Claim Verification (Gemini 4 Carbon):** `95.1%` Precision, `76.2%` Recall (`~84.6%` F1), `86.0%` Accuracy.

---

## Pluggable Judge Adapters (`judges.py`)

Track B Stage B2 is vendor-neutral and supports six built-in stdlib adapters:

| Adapter | Flag | Credentials / Input | Intended Use |
|---|---|---|---|
| `replay` | `--judge replay --replay-file <path>` | Pre-recorded JSON map | 100% deterministic offline CI & scorer verification |
| `mock` | `--judge mock` | None | Fast lexical pipeline smoke testing |
| `command` | `--judge command --judge-cmd "<cmd>"` | JSON on stdin → JSON on stdout | Any local model, CLI agent (`claude`, `codex`, `agy`), or custom wrapper |
| `openai-compat` | `--judge openai-compat --model <id>` | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL` | OpenAI, vLLM, Ollama, LiteLLM, or any `/v1/chat/completions` endpoint |
| `anthropic` | `--judge anthropic --model <id>` | `ANTHROPIC_API_KEY` | Anthropic Messages API |
| `gemini` | `--judge gemini --model <id>` | `GEMINI_API_KEY` | Gemini `generateContent` API |

> **Security Invariant:** API keys and bearer tokens (`ADS_API_TOKEN`, `OPENALEX_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) are **never** written into `run.json`, `report.md`, or caches. Provenance records booleans only (e.g. `ads_enabled`, `openalex_key_configured`).

---

## Regression Tracking Workflow Across Engine Updates

Every benchmark run writes a self-contained, timestamped directory under `/.benchmark-runs/<run_id>/`:

```text
.benchmark-runs/20261210T034500Z-track_a-hallmark_v1.2-dev/
├── run.json      # Schema version 1: provenance, metrics, by_category, telemetry, items
└── report.md     # Human-readable Markdown tables + non-gating reference note
```

### Standard Before/After Engine Update Loop

1. **Capture baseline before editing `cite_check_engine`:**
   ```bash
   harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-a \
     hallmark_v1.2 --split dev_public --slice dev
   ```
   Every run hashes the exact ordered list of evaluated IDs into `slice_sha256` and captures `git_sha`, `git_dirty`, `engine_version`, `python_version`, and `cache_mode`.
2. **Apply engine changes** in `harness/cite-check/mcp/cite_check_engine/`.
3. **Run the identical pinned slice on the candidate commit:**
   ```bash
   harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py run-a \
     hallmark_v1.2 --split dev_public --slice dev
   ```
4. **Diff baseline vs. candidate and audit item-level flips:**
   ```bash
   harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py compare \
     .benchmark-runs/<baseline>/run.json \
     .benchmark-runs/<candidate>/run.json \
     --max-f1-drop 0.01 \
     --max-fpr-increase 0.01 \
     --max-unresolved-increase 0.02 \
     --format markdown
   ```

### Compatibility Guard, Default Gates & Exit Codes

- **Compatibility Guard:** `compare` refuses mismatched `track`, `dataset`, `split`, or `slice_sha256` with exit code `2` so runs on different slices are never silently compared. Pass `--allow-slice-mismatch` only for intentional cross-slice diagnostics on the same track.
- **Default Regression Thresholds:**
  - `max_f1_drop`: `0.01` (Track A `f1` at both operating points; Track B `error_f1`, `macro_f1_3way`, `abstract_rationalized_f1`)
  - `max_fpr_increase`: `0.01` (Track A `fpr`; Track B `false_accusation_rate_on_supports`)
  - `max_unresolved_increase`: `0.02` (Track A `unresolved_rate`; Track B `abstention_rate` / `unverifiable_refusal_rate`)
  - `max_grounding_drop`: `0.01` (Track B `grounding_final_rate`)
  - `max_recall_at_3_drop`: `0.02` (Track B `rationale_sentence_recall@3`)
- **Item-Level Flip Audit:** Prints exact `PASS -> FAIL` regressions (e.g. `TP -> FN`, `TN -> FP`, `CORRECT -> UNGROUNDED`) and `FAIL -> PASS` improvements keyed by `item_id` / `pair_id` with category and before/after status so debugging regressions is immediate.
- **Exit Codes:**
  - `0` — Pass / improved (no regression gate breached)
  - `1` — Regression detected (one or more gates breached)
  - `2` — Incompatible or invalid run reports

---

## Release Automation & CI

- **Every PR / push to `main` (`.github/workflows/citation-regression.yml`):** Runs the offline, zero-network self-test suite (`harness/cite-check/benchmarks/tests/`) across every Python / MCP SDK matrix cell so engine refactors cannot break the benchmark harness.
- **Every `vMAJOR.MINOR.PATCH` release tag (`.github/workflows/release.yml`, plus manual `workflow_dispatch`):** Automatically runs after the GitHub release is created:
  1. Verifies the offline benchmark self-tests.
  2. Fetches `hallmark_v1.2` and `scifact` into isolated runner storage.
  3. Executes **Track B Stage B1** (`scifact --slice full --stage retrieval`, zero LLM) and **Track A** (`hallmark_v1.2 --slice dev`, zero LLM; `continue-on-error: true` so transient third-party registry outages never block publishing a release tag).
  4. Writes the full Markdown reports to `$GITHUB_STEP_SUMMARY`, uploads a 90-day workflow artifact (`cite-check-benchmarks-<tag>`), and attaches versioned receipts directly to the GitHub Release:
     - `cite-check-scifact-<tag>-run.json` & `cite-check-scifact-<tag>-report.md`
     - `cite-check-hallmark-<tag>-run.json` & `cite-check-hallmark-<tag>-report.md`

### Comparing Across Releases

Download the `run.json` receipt from the previous release and the new release (via `gh release download`) and diff them directly:

```bash
gh release download v0.14.0 -p 'cite-check-hallmark-*-run.json' -D /tmp/rel-prev
gh release download v0.15.0 -p 'cite-check-hallmark-*-run.json' -D /tmp/rel-next
harness/cite-check/mcp/.venv/bin/python harness/cite-check/benchmarks/cli.py compare \
  /tmp/rel-prev/cite-check-hallmark-v0.14.0-run.json \
  /tmp/rel-next/cite-check-hallmark-v0.15.0-run.json \
  --format markdown
```
