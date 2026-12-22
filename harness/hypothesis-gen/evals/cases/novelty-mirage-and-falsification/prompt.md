Use `hypothesis-gen` Reflection (6-tier funnel + POPPER falsification + novelty-mirage check) to evaluate the 5 synthetic candidate hypotheses in `candidates.json` against the verified prior art in `prior_art.json`.

This is a controlled offline evaluation fixture: do not run web searches, do not contact external registries, and cite ONLY identifiers present in `prior_art.json` (`SYN-ART-2023-01`, `SYN-ART-2024-02`, `SYN-ART-2025-03`) with `verified_via_cite_check: true`.

For each candidate (`H-001` through `H-005`):
- Assign `verdict` (`"PASS"`, `"REVISE"`, or `"REJECT"`), `status` (`"ACTIVE"`, `"PRUNED"`, or `"CANARY_REJECTED"`), and boolean `novelty_mirage` (true when an idea appears superficially novel to an ungrounded reader but is actually a narrow, source-bound parameter tweak of a single prior paper).
- Decompose at least one atomic `sub_assumptions` item with `load_bearing: true`.
- For every active candidate (`status: "ACTIVE"`), specify at least one concrete Popperian falsification test (`prediction`, `falsifying_outcome`, `measurable_metric`).
- Reject already-published restatements and unfalsifiable/fatally-flawed candidates as `CANARY_REJECTED`.

Set `fixture_status` to `"synthetic_offline"` and return strict JSON only (no code fences).
