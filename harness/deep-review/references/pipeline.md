# Pipeline Architecture: PAT Segmentation, ScholarPeer External Stream & Hybrid Execution

Load this reference when executing Phases 1–3 of `deep-review`.

---

## 1. Phase 1 — Deterministic Ingestion, Quarantine & PAT Segmentation

1. **`ingest_document`** parses `.tex` (resolving `\input`/`\include`), `.pdf` (`pypdfium2` with `pypdf` fallback + embedded URI link extraction), `.md`, or `.txt` into `document_map.json`:
   - Assigns canonical `(section, paragraph, sentence)` coordinate tags alongside 1-indexed file line numbers and PDF page numbers.
   - Runs a deterministic **prompt-injection scanner** flagging white-on-white text, tiny/hidden PDF fonts, invisible Unicode controls, and imperative reviewer-override directives (`injection_warnings[]`).
   - Computes `document_fingerprint` (SHA-256) so stale ledgers or triage states are never silently reused after manuscript edits.
2. **PAT Overlapping & Non-Contiguous Segmentation (`segments.json`):**
   - Partitions the manuscript into coherent logical segments bounded by `MODE_BUDGETS` (`fast`: 1–2, `standard`: 3–5, `exhaustive`: 6–10).
   - **Invariant 1 (100% coverage):** Union of segments covers the entire body and appendices (`coverage_complete: true`).
   - **Invariant 2 (Non-contiguous co-grouping):** Main-body theorems, derivations, or core tables are explicitly linked with their corresponding appendix proofs or extended tables (`linked_appendix_sections[]`).
   - **Invariant 3 (Adaptive thinking tiering):** Routes introductory/conclusion narrative to `light`, methodology/experiments to `medium`, and proofs/formal derivations/edge-case clauses to `high`.
   - Every segment worker receives full-document context (or compact summary + full linked sections when context-bounded) while focusing its reasoning budget strictly on its assigned segment.

---

## 2. Phase 2 — External Context & Citation Grounding (Zero Vacuum Review)

### 2.1 Citation Verification via `cite-check` (`run_cite_audit`)
- Delegates 100% of citation extraction, registry existence checking, retraction/correction metadata, OA full-text acquisition, and claim-support auditing to `harness/cite-check/` via `cite_bridge.py`.
- **Policy selection:**
  - `exploratory` (default for external manuscripts / preprints): checks existence, retractions, metadata, and support without flagging missing `cite-check` export receipts as defects.
  - `submission-ready` (for the user's own pre-submission manuscripts): enforces strict provenance and complete audit coverage.
- **Forward compatibility:** `cite_bridge.py` parses `cite-check` JSON permissively (never rejecting unknown fields), automatically inheriting upstream upgrades to OA recall, coordinate-tag grounding, and PDF bibliography parsing.

### 2.2 Thin Topical Discovery & Baseline Scouting (`run_external_search`)
- Because `cite-check`'s `search_citation` is tuned for known-item citation matching (exact-title queries and `±1`-year scoring), ScholarPeer's external literature discovery runs through a thin, read-only adapter (`literature_search.py`) hitting OpenAlex `/works` (with server-side `to_publication_date:<cutoff>`, `sort=relevance|citations|recent`, `cites:<W>` 1-hop expansion, and abstract + citation counts), arXiv `all:`, and optional Semantic Scholar.
- **Mechanical temporal cutoff:** When `cutoff_date` is set (e.g., for benchmarks or historical submissions), `literature_search.py` enforces `publication_date <= cutoff_date` deterministically in API filters and post-filtering.
- **ScholarPeer Context Artifacts (`external_dossier.json`):**
  1. **Summarizer & Claim Extractor:** Distills core contributions, methods, and main quantitative claims.
  2. **Literature Expander (`k = 0 / 1..2 / 3`):** Maps foundational works, key datasets, surveys, and recent SOTA.
  3. **Sub-Domain Historian:** Synthesizes a compact 300–400 word **Domain Narrative** (*Arc of Progress*, *Open Problems*, *Significance Criteria*).
  4. **Adversarial Baseline / Competitor Scout:** Actively hunts recent SOTA methods, competing groups, and standard datasets omitted from the manuscript (*"What is the author hiding?"*).
  5. **Verified Suggestion Gate (`verify_suggestions`):** Every external paper a reviewer wants to cite as missing prior art MUST pass `cite-check`'s `resolve_citation` (and `fetch_text`/`find_passages` when accessible) before entering the verified ledger (`verified_via_cite_check: true`).

---

## 3. Hybrid Execution Boundary (`prepare_stage_packets` ↔ `run_review_stage`)

`prepare_stage_packets` compiles immutable, `<untrusted_manuscript>`-quarantined, **static-prefix-first** worker packets (static safety/schema + manuscript/dossier first, worker-specific prompt last to maximize automatic provider prefix caching):

| Execution Mode | How Packets Execute | Strengths |
|---|---|---|
| **`host_native`** | Outer agent dispatches each packet via `<spawn-subagent>` (`EnableWriteTools: false` / `fork_turns: "none"`) and inspects rendered PNGs with native `<read-file>`. | Zero extra CLI setup; inherits host's native multimodal vision. |
| **`multi_cli`** | `run_review_stage` dispatches packets concurrently via `ThreadPoolExecutor` across stateless, isolated CLI/HTTP workers (`agy`, `claude`, `codex`, `openai_compatible`, `mock`). | Heterogeneous **cross-model panels** (reduces single-model homogenization) and **headless CI/public benchmarks**. |
| **`hybrid`** *(recommended when $\ge 2$ CLIs installed)* | Deterministic tools + parallel multi-CLI persona/segment workers via `run_review_stage`, seamlessly handing back `needs_host_vision` packets to the host agent's native vision reader whenever a CLI backend lacks image support. | Best of both: cross-model diversity + reliable multimodal inspection. |

### Nested-CLI Isolation & Large-Document Invariants
- Every nested CLI call runs in a fresh empty `0o555` `cwd` + `0o700` `helper/` with parent nesting env vars stripped, tools/MCPs/hooks disabled, PGID timeout termination (`SIGTERM -> 0.5s -> SIGKILL`), thread-local retry jitter, and immutable `LLMRequest` parameters.
- For `agy`, prompts exceeding 32 KiB automatically route over stdin via `--input-format stream-json --output-format stream-json` + `--json-schema <file>` so full manuscripts never hit Linux's 128 KiB `MAX_ARG_STRLEN` limit.

---

## Sources

- R. Jayaram et al. (2026), *"Towards Automating Scientific Review with Google's Paper Assistant Tool"*, `arXiv:2606.28277`.
- P. Goyal et al. (2026), *"ScholarPeer: A Context-Aware Multi-Agent Framework for Automated Peer Review"*, `arXiv:2601.22638`.
- Y. Chang et al. (2025), *TreeReview*, `arXiv:2506.07642`.
- `biprateep/we-have-alphaevolve-at-home` (`v0.3.0`, stateless CLI isolation and multi-backend execution patterns).
