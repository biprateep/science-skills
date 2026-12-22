# Modular Handoff Contract to `harness/co-scientist/`

Load this reference when exporting `hypothesis_handoff.json` via
`export_co_scientist_handoff` or integrating `hypothesis-gen` into a downstream
research workflow such as `harness/co-scientist/`.

---

## 1. Design Philosophy: Compose, Never Duplicate

`research-harness` follows strict skill composition: `co-scientist` already
delegates citations to `cite-check`, figures to `plot-style`, Python checks to
`code-style`, and prose to `co-writer` via `<load-skill>`.

`hypothesis-gen` is designed so `co-scientist` Phase 2 (Ideation & Hypothesis
Selection) can cleanly delegate hypothesis generation, falsification-first
reflection, proximity deduplication, Bradley-Terry tournament ranking, and
non-destructive evolution to `hypothesis-gen`, retiring its older inline
`references/protocols/tournament.md` Elo prototype without tight coupling.

---

## 2. Versioned `hypothesis_handoff.json` Contract (`schema_version: "1.0.0"`)

Validated against `assets/schemas/hypothesis_handoff.schema.json` and emitted by
`export_co_scientist_handoff(run_dir, top_k=5, output_path=None)`:

| Field | Type / Value | Consumer Role in `co-scientist` |
|---|---|---|
| `schema_version` | `"1.0.0"` | Strict compatibility check before ingestion |
| `producer` | `"hypothesis-gen"` | Provenance tag |
| `producer_version` | `"0.1.0"` | Semantic version of emitting skill |
| `run_id` | `string` | Traceability link back to `run_dir` checkpoints |
| `created_at` | ISO-8601 UTC timestamp | Run provenance |
| `research_goal` | `string` | Verifies alignment with `co-scientist` project goal |
| `domain_adapter` | `"general" \| "astro_physics" \| "data_driven" \| "biomed_chem"` | Guides downstream derivation/computation tooling |
| `cutoff_date` | `"YYYY-MM-DD" \| null` | Temporal reproducibility metadata |
| `ranking_method` | `"bradley_terry_mle_side_swapped"` | Documents order-invariant, side-swapped scoring |
| `top_hypotheses` | `HypothesisCard[]` (`minItems: 1`) | Ranked candidates with `bt_score`, `elo_display`, `[bt_ci_low, bt_ci_high]`, `sub_assumptions[]`, `falsification_tests[]`, and model lineage |
| `discriminating_experiments` | `DiscriminatingExperiment[]` | Crucial experiments (`distinguishing_prediction_a`, `distinguishing_prediction_b`, `protocol`, `decision_rule`) feeding directly into `co-scientist` Phase 3 Experimental Design Gate |
| `verified_bibliography` | `Citation[]` | Deduplicated `cite-check`-verified references (`verified_via_cite_check: true`) ready for `bib_add` |
| `proximity_summary` | `{cluster_count, diversity_entropy, normalized_entropy, near_duplicate_count}` | Portfolio diversity audit |
| `lineage_edges` | `{parent_id, child_id, operator}[]` | Reproducible evolutionary DAG |
| `telemetry_summary` | `object` | Per-family yield, side-swap consistency rate, and circuit-breaker log |
| `co_scientist_import_notes` | `string` | Actionable Phase 3 guidance (unresolved CI overlaps, load-bearing assumptions to verify via SymPy/code) |

---

## 3. Planned Phase 2 Integration Workflow (Future `co-scientist` Update)

When `co-scientist` delegates Phase 2 to `hypothesis-gen`:

1. `co-scientist` loads `hypothesis-gen` via `<load-skill>`.
2. Runs `configure_hypothesis_run` → `run_literature_grounding` → iterative
   Generation / Reflection / Proximity / Bradley-Terry / Evolution loop.
3. Calls `export_co_scientist_handoff(run_dir, top_k=5, output_path="<project>/hypothesis_handoff.json")`.
4. `co-scientist` validates `hypothesis_handoff.json` against
   `hypothesis_handoff.schema.json`, presents the top ranked hypotheses and
   `discriminating_experiments` at its **Phase 3 Design Gate** (`<ask-user>`),
   seeds its assumptions ledger from `sub_assumptions[]`, and hands off the
   selected hypothesis to SymPy CAS verification and `uv`-locked experiments.
