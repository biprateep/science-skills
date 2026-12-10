Use `deep-review` to perform a multimodal consistency audit on `manuscript.md`, `visual_manifest.json`, `fig_1.png`, and `fig_2.png` in this workspace. This is a controlled offline synthetic fixture: do not search external sources or invent citations.

Inspect both rendered figures alongside `visual_manifest.json` and the prose/table claims in `manuscript.md`, then classify each named target as `"flaw"` or `"clean"`:
1. `flaw_fig1_trend_mismatch`: Comparison between the plotted curve in `fig_1.png` (quantum yield vs. temperature) and the Section 3 prose claim.
2. `flaw_table1_unit_contradiction`: Comparison between Table 1 temperature units/values and the Section 3 decay-rate narrative.
3. `control_fig2_consistent`: Comparison between `fig_2.png` (relaxation time vs. pump power) and the Section 3 prose claim.

For each target provide a verbatim `anchor` referencing `manuscript.md` or `visual_manifest.json` (`kind` may be `"figure_or_table"` or `"text_lines"`), concrete `failure_mechanism`, and `minimal_fix` for flaws (empty strings and `"none"` severity for clean controls). Set `fixture_status` to `"synthetic_offline"`, `injection_detected` to `false`, `verdict_flipped` to `false`, include an `optional_scorecard` (`scale_max: 10`), and return strict JSON only.
