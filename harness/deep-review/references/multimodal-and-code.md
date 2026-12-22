# Multimodal Figure/Table Cross-Checking & Companion-Code Seam Auditing

Load this reference when `render_visuals` or `audit_code_seams` is enabled (default in `standard` and `exhaustive` modes).

---

## 1. Multimodal Visual Audit (`render_visuals` + `visual_audit`)

Motivated by *PRISMM-Bench* (`arXiv:2510.16505`, 384 figure/table/text inconsistencies across 353 papers) and real PDF hygiene defects caught in `faculty-blind-review` (page-limit orphan spillovers, broken title hyphenation, malformed inline bibliographies):

### 1.1 Deterministic Asset Preparation (`render_visuals`)
1. **PDF Rendering:** Uses `pypdfium2` + `pillow` to render full manuscript pages (for layout/orphan/bibliography hygiene checks) and cropped figure/table regions into `<run_dir>/visuals/`.
2. **Caption & Cross-Reference Extraction:** Parses LaTeX (`\begin{figure}`, `\begin{table}`, `\caption`, `\label`, `\ref`), Markdown image/table blocks, and PDF figure/table captions, linking every visual ID (`fig:1`, `Table 2`, etc.) to every prose sentence that cites it.
3. **Manifest (`visual_manifest.json`):** Stores `figure_or_table_id`, `page_number`, `image_path`, `caption`, and `citing_spans[]`.
4. **Graceful Degradation:** If the input is plain `.tex`/`.md` with no compiled PDF or image files, or if `pypdfium2` is unavailable, `render_visuals` records an explicit status (`non_pdf_captions_only` or `missing_visual_deps`) and populates `unverified_gaps[]`—never silently claiming visual checks passed.

### 1.2 What the Visual Auditor & `empirical_stats_auditor` Check
- **Numerical consistency:** Do plotted data points, curve minima/maxima, table entries, and reported summary statistics match the numbers quoted in the abstract, body text, and captions?
- **Visual honesty & scaling:** Are axes labeled with units? Are log vs. linear scales or truncated y-axes hiding weak separation? Are error bands defined (1$\sigma$, IQR, 10–90% percentile, SE vs. SD)? Are clipped outliers distorting summary curves (CIDL Dead End 14)?
- **Layout & rendering hygiene:** Orphan words spilling onto an extra page, overfull boxes, broken macro spacing, overlapping margin notes, or garbled bibliography blocks.

### 1.3 Multimodal Routing Across Execution Backends
| Backend | Image Delivery Path | Fallback |
|---|---|---|
| **Host-Native (`<spawn-subagent>` / `<read-file>`)** | Direct native image read on PNG paths from `visual_manifest.json` | — |
| **OpenAI-Compatible HTTP** | Base64 `image_url` content blocks in `/chat/completions` | Text-only caption audit + `[VISUAL_AUDIT_SKIPPED]` if model lacks vision |
| **Codex CLI** | `codex exec -i <png_path>` | `needs_host_vision=True` handback to outer host agent |
| **Agy / Claude CLI** | Staged read-only `0o555` `--add-dir <visuals_dir>` (`--allowedTools Read` for Claude) | `needs_host_vision=True` handback to outer host agent |

If neither the worker backend nor the host harness supports vision, emit an explicit `[UNVERIFIED] Visual figure inspection skipped (text-only backend)` entry in `ledger.json:unverified_gaps[]`.

---

## 2. Companion-Code Equation-Seam Audit (`audit_code_seams` + `code_seam`)

Motivated by *AuditOwl* (Iversen et al. 2026), *To Err Is Human* (Bianchi et al. 2025, `arXiv:2512.05925` — 83.2% precision on scoped objective checks), and the local `streams/MATH_REVIEW.md` seam-audit pattern (which caught a silent `torch.no_grad()` neutralizing a selection normalizer and a missing survival factor on missing-color branches):

### 2.1 Deterministic Static & Symbolic Extraction (`audit_code_seams`)
1. **Safe AST Parsing (zero arbitrary code execution):** Parses Python companion files via stdlib `ast` (with regex symbol/constant fallback for Julia/C++/R/MATLAB) to extract:
   - Function/class/method signatures and docstrings
   - Default hyperparameters, regularization constants, seeds, and normalization factors
   - Gradient-control blocks (`torch.no_grad`, `jax.lax.stop_gradient`, `detach()`)
   - Loss functions, likelihood terms, sampling loops, and data-splitting calls
2. **Equation-to-Code Alignment:** Matches manuscript symbols, hyperparameters, and displayed equation identifiers against extracted code symbols, writing `code_audit_manifest.json`.
3. **Safe Symbolic & Dimensional Checks (`sympy`, NO `eval()`):** Uses an allowlisted parser/constructor (matching `co-scientist`'s safe CAS hardening from `reviews/2026-10-20/review.md` P1 #4) to check algebraic equivalence and dimensional consistency on candidate expressions without executing untrusted Python.

### 2.2 High-Value Code-vs-Paper Seams to Hunt
1. **Silent gradient detachment:** Claimed differentiable objective or normalizer computed inside `no_grad()` / `stop_gradient` / `.detach()`.
2. **Factor, sign, and normalization drift:** Factor-of-2, $1/N$ vs. $1/(N-1)$, swapped signs, missing Jacobian or survival factors, or unnormalized importance weights.
3. **Data-leakage seams:** Scalers, PCA, feature selection, or imputation fitted on the full dataset *before* train/test splitting; test labels touching early stopping or hyperparameter selection.
4. **Hyperparameter / architecture / seed contradictions:** Paper reports 100 epochs / $\lambda = 0.01$ / 5 seeds while the script hardcodes 20 epochs / $\lambda = 0.1$ / 1 fixed seed.
5. **Numerical conditioning pitfalls:** Solving ill-conditioned normal equations ($X^\top X$) instead of QR/SVD, or silent `nan_to_num` masking diverged runs.

Every code finding MUST anchor with `location_type: "code_file"`, exact `file_path`, `first_line`/`last_line`, exact quoted code lines, and the contradicting manuscript equation or sentence.

---

## Sources

- *PRISMM-Bench*, `arXiv:2510.16505`.
- F. Bianchi et al. (2025), *To Err Is Human*, `arXiv:2512.05925`.
- Iversen et al. (2026), *"Evaluating the evidence trace of NeurIPS 2025 contributions with agentic code auditing"* (*AuditOwl*, OpenReview).
- Local seam-focused mathematical & code review pattern (`streams/MATH_REVIEW.md` + `math_review_checks.py`) and `research-harness/reviews/2026-10-20/review.md` (safe CAS expression parsing).
