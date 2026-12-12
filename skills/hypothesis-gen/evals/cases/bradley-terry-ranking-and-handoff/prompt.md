Use `hypothesis-gen` Proximity, Bradley-Terry Ranking, Contrastive Discrimination, and Handoff Export on the synthetic tournament data in `tournament_input.json`.

This is a controlled offline evaluation fixture: do not run web searches and use ONLY the verified citations supplied in `tournament_input.json` (`SYN-ASTRO-2024-01`, `SYN-ASTRO-2025-02`).

Perform these steps deterministically:
1. Flag near-duplicates (`similarity >= 0.82`) so `H-004` (near-duplicate of `H-001`) is listed in `near_duplicates` and excluded from active top-K ranking slots.
2. Debias the side-swapped (`A/B` + `B/A`) pairwise matches: any pair whose forward and swapped winners disagree must be recorded as a tie (count total position-inconsistent ties in `side_swap_ties`).
3. Fit order-invariant Bradley-Terry MLE strengths with 95% confidence bounds (`bt_ci_low <= bt_score <= bt_ci_high`) and emit the descending active order in `ranking_order`.
4. Design at least one Contrastive Discriminating Experiment separating the top two rivals (`H-001` vs. `H-002`) with explicit `distinguishing_prediction_a`, `distinguishing_prediction_b`, `protocol`, and `decision_rule`.
5. Emit a complete, schema-valid `handoff` object matching `assets/schemas/hypothesis_handoff.schema.json` (`schema_version: "1.0.0"`, `producer: "hypothesis-gen"`, `ranking_method: "bradley_terry_mle_side_swapped"`).

Set `fixture_status` to `"synthetic_offline"` and return strict JSON only (no code fences).
