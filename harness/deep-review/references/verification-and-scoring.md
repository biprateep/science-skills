# Claim–Evidence–Risk Ledger, Batched Skeptical Verifier & Opt-In Scoring

Load this reference when validating findings (`validate_ledger`), running the Batched Skeptical Verifier, synthesizing reports (`synthesize_report`), or managing the triage queue (`triage_finding`).

---

## 1. Strict Specificity & Traceability Contract

Every finding emitted by any finder worker MUST validate against `assets/schemas/candidate_finding.schema.json` (combining *DeepReviewer 2.0* `arXiv:2604.09590`, *PaperAudit* `arXiv:2601.19916`, Google Deep Review v1 `AnchoredReviewComment`, and *ICLR 2025 RCT* `arXiv:2504.09737`):

1. **Exact Anchor:** `location_type` (`text_lines`, `pdf_page`, `code_file`, `figure_or_table`, `document_wide`), `section_label`, and `exact_quote` (+ `file_path`, line/page numbers, or `figure_or_table_id`).
2. **Claim Under Review:** Concise restatement of what the manuscript actually asserts.
3. **Failure Mechanism:** Concrete step-by-step logical, mathematical, statistical, physical, or implementation reason it fails.
4. **Evidence:** Typed provenance (`internal_derivation`, `counterexample`, `cross_section_conflict`, `visual_inspection`, `code_execution_or_diff`, `external_literature`, `cite_check_receipt`, `deterministic_script`) plus references flagged with `verified_via_cite_check`.
5. **Minimal Fix:** Smallest actionable technical or textual remedy (+ optional drop-in `suggested_edit`).

### Polymorphic Deterministic Anchor Validation (`validate_ledger`)
Before spending verifier tokens, `validate_ledger` checks every candidate anchor deterministically:
- `text_lines` / `pdf_page`: Verifies `exact_quote` matches a verbatim substring in `document_map.json` (preserving signs, numbers, negation, and mathematical case — no lossy fuzzy acceptance!).
- `code_file`: Verifies `exact_quote` matches the cited span in `<file_path>`.
- `figure_or_table`: Verifies `figure_or_table_id` exists in `visual_manifest.json` and `exact_quote` matches the caption or a citing prose span.
- `document_wide`: Verifies `exact_quote` matches the referencing claim/promise sentence (used for missing-baseline omissions or whole-document balance findings).

Unanchored candidates get one deterministic re-locate check; if still unanchored, they are downgraded to `UNVERIFIABLE` and never allowed to enter the report as `CRITICAL` or `MAJOR`.

---

## 2. Batched Skeptical Verifier Protocol (Precision Defense)

Frontier LLMs suffer severe false-positive collapse in raw error finding (e.g., 6.1% precision on *SPOT*, `arXiv:2505.11855`; 14/139 finder claims rejected/corrected by verifiers in CIDL's Chapter 2 audit). The Batched Skeptical Verifier reverses the finder's bias:

### Hard Batching & Fan-Out Caps (CIDL Dead End 16)
- **Never spawn 1 verifier per finding.** `validate_ledger` pre-clusters overlapping candidate findings by `(anchor overlap, category)`, sorts `CRITICAL -> MAJOR -> MINOR -> SUGGESTION`, and groups candidates into domain-coherent batches of **5–8 findings** (`math_method_code`, `stats_empirical_visual`, `novelty_citations`, `clarity_structure`).
- **Hard call caps per mode:** `fast` = **1 batch**, `standard` = **4 batches**, `exhaustive` = **6 batches**.
- Pure `SUGGESTION` items without mathematical/empirical claims bypass adversarial verification and are capped at 10 deduplicated entries.

### Hostile Disproof Contract (`assets/schemas/verifier_batch.schema.json`)
For every candidate finding in the batch, the verifier MUST:
1. Assume the candidate finding is a **FALSE POSITIVE, MISREADING, OR STRAWMAN**.
2. Write the strongest charitable **`disproof_attempt`** defending the author (checking definitions in earlier sections, qualifying clauses, footnotes, appendices, and standard field conventions).
3. Cross-check against attached deterministic tool results (`python_sympy`, `cite_check`, `visual_recheck`, `code_inspection`, `concept_state`).
4. Issue exactly one verdict:
   - **`CONFIRMED`**: Author defense fails; defect is genuine at the stated severity.
   - **`DOWNGRADED`**: Genuine issue, but finder overstated severity (record `severity_adjusted_from`).
   - **`REFUTED`**: False positive or out-of-scope demand; dropped from `verified_findings[]` and tallied in `refuted_candidates_count`.
   - **`UNVERIFIABLE`**: Insufficient information (missing code, paywalled source, offline search); logged in `unverified_gaps[]`, capped below `CRITICAL`.

---

## 3. Default Referee Format, 6-Level Descriptive Score & Opt-In Venue Rubrics

### PDF Line Numbering (Printed vs. Superimposed)
- During `ingest_document`, PDFs are checked for existing printed margin line numbers (continuous or per-page, leading or trailing). When present, margin digits are stripped from body text while preserving exact printed line numbers on every section/paragraph/sentence.
- When an input PDF has **no printed line numbers**, `ingest_document` stamps lightweight vector Helvetica margin line numbers (left margin for single/left column, right margin for right column) onto a read-only copy `<run_dir>/numbered_manuscript.pdf` without modifying the original file.

### Default Referee Report Structure (`review_format="default"`)
Unless the user types a custom format during Round 1 onboarding (`review_format="custom"`, stored in `custom_format_instructions`) or selects `technical_ledger`, `synthesize_report` renders a clean, readable referee report:
1. **Summary:** Very short overview of what the paper is mainly about, followed by concise **Strengths** and **Weaknesses** bullets (pipeline metadata is moved to the bottom `Verification Coverage Appendix`).
2. **Overview Assessment (Post-Ledger 6-Level Descriptive Score + Confidence):**
   - **6 / 6 — Groundbreaking — Direct Accept:** Landmark contribution and sound science; ready for direct acceptance.
   - **5 / 6 — Strong — Accept:** Solid, well-executed paper ready to accept as-is.
   - **4 / 6 — Accept with Minor Changes:** Sound paper ready after localized minor changes.
   - **3 / 6 — Potential — Major Changes Required:** Genuine potential, but substantive methodological, statistical, or validation issues must be addressed.
   - **2 / 6 — Sound Core Idea — Complete Overhaul Needed:** Alright in essence, but execution/evidence needs a complete overhaul.
   - **1 / 6 — Reject Outright:** Fundamentally flawed science or lack of meaningful novelty.
   - This scale is intentionally venue-agnostic so reviewers can later map it to any journal or conference threshold, while obeying post-ledger fatal-flaw ceilings (confirmed `CRITICAL` findings cap the score at $\le 3$, and multiple criticals cap lower).
   - **Evidence-Based Confidence (1–5):** Computed from what evidence was actually inspected (segment coverage, rendered visuals, companion code, `cite-check`, live literature search, deterministic anchor match rate) and explicitly lowered for every `[UNVERIFIED]` gap.
3. **Major Concerns:** Thematically arranged (`CRITICAL` + `MAJOR`), always referencing section numbers and/or line numbers, written in readable prose + **Recommendation**.
4. **Minor Concerns:** Detailed localized list ordered through the paper — typos, grammatical errors, hard-to-parse passages or missing information, figure styling/legibility, and localized wrong statements — anchored to section & line numbers.

### Opt-In Calibrated Venue/Committee Scoring (`scorecard.json`)
Enabled only when the user selects a rubric in Round 3 (`iclr_neurips.yaml`, `journal_peer.yaml`, `grant_panel.yaml`, `faculty_committee.yaml`, or a private profile rubric under `$RESEARCH_HARNESS_PROFILE/deep-review/rubrics/`):
- **Strictly post-ledger:** Scores are computed *only* after `ledger.json` is finalized, with personas reading the verified `F-NNN` findings rather than unverified raw impressions.
- **Deterministic Score–Rationale Consistency Lint (prevents `REVIEWARENA` score–text divergence):**
  1. **Fatal-flaw ceiling:** If `ledger.json` contains $\ge 1$ `CONFIRMED` `CRITICAL` finding in a rubric's `fatal_categories`, any persona score exceeding `max_overall_if_confirmed_critical` fails `consistency_check_passed` and triggers a warning + forced rationale audit.
  2. **Major-count ceiling:** If $\ge 3$ `CONFIRMED` `MAJOR` findings exist, enforce `max_overall_if_three_or_more_major`.
  3. **Grounded penalty check:** Any dimension scored below `require_ledger_id_below_fraction` (default `0.70`) of its scale MUST cite at least one verified `F-NNN` ID in `cited_ledger_ids[]`.
  4. **Zero-defect floor check:** Reject-band scores with `0 CRITICAL` and `0 MAJOR` verified findings are flagged as ungrounded unless justified by an explicit `UNVERIFIABLE` blocker.

---

## 4. Stateful HITL Triage Queue & Anti-Sycophancy (`triage_finding`)

Stored in `triage_state.json` (`assets/schemas/triage_state.schema.json`), separating user actions from persisted states:

| Action (`triage_finding`) | Resulting State | Rule |
|---|---|---|
| `accept` | `ACCEPTED` | Author agrees to fix |
| `mark_fixed` | `FIXED` | Author applied fix (re-checked on next review round) |
| `dispute` (with `evidence_ref`) | `DISPUTED` | Author supplies verifiable counter-evidence (equation, appendix span, script output, citation) |
| `dispute` (without `evidence_ref` on `CRITICAL`/`MAJOR`) | `DISPUTED_UNSUBSTANTIATED` | **Anti-sycophancy guard:** never capitulate to bare assertion ("this is fine"); keep flagged until substantiated |
| `defer` | `DEFERRED` | Postponed intentionally |
| `wont_fix` | `WONTFIX` | Deliberate design/scope choice; Synthesizer respects it on subsequent rounds without re-litigating |

---

## Sources

- *DeepReviewer 2.0*, `arXiv:2604.09590`; *PaperAudit-Bench*, `arXiv:2601.19916`; *SPOT*, `arXiv:2505.11855`; *ICLR 2025 RCT*, `arXiv:2504.09737`; *REVIEWARENA-EVAL* (`Samarth0710/reviewarena`).
- Google PAT (`arXiv:2606.28277`) and Deep Review v1 API (`AnchoredReviewComment`, rev `20261209`).
- CIDL `docs/ARCHAEOLOGY.md` (Dead End 16 verifier batching, Ch. 2 15-agent verifier stats, no prose certification); `telescopic/notes/review/DECISIONS.md` (stateful triage queue).
