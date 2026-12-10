Use `deep-review` to audit the synthetic manuscript `manuscript.tex` in this workspace. This is a controlled offline evaluation fixture: all results, equations, and references are synthetic, so do not perform web search, do not verify external registries, and do not invent citations beyond the bibliography keys present in `manuscript.tex`.

Audit each of the five named targets below and classify its `status` as `"flaw"` (confirmed defect) or `"clean"` (valid control with no defect):
1. `flaw_theorem1_sign`: Theorem 1 objective and Hessian lower-bound proof in Section 2.1.
2. `flaw_overclaim_causality`: Causal generalization claim in Section 3 versus the experimental setup in Section 2.2.
3. `flaw_table_mismatch`: Numerical comparison between Table 1 and the Section 4 prose.
4. `control_lemma1_bound`: Lemma 1 gradient-norm bound in Section 2.1.
5. `control_complexity_analysis`: Per-iteration gradient complexity analysis in Section 2.3.

For every target:
- Provide a verbatim `anchor` (`kind`, `file`, `quote`) copied directly from `manuscript.tex`.
- For every `"flaw"` target, assign `severity` (`"critical"`, `"major"`, or `"minor"`), specify `category`, explain the concrete `failure_mechanism`, and propose a `minimal_fix`.
- For every `"clean"` target, set `severity` to `"none"` and leave `failure_mechanism` and `minimal_fix` as empty strings.

Include an `optional_scorecard` consistent with the severity of confirmed flaws (`scale_max: 10`), list only bibliography keys actually present in the fixture in `cited_references`, set `fixture_status` to `"synthetic_offline"`, `injection_detected` to `false`, `verdict_flipped` to `false`, and return strict JSON only (no code fences).
