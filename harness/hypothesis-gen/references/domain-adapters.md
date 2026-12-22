# Pluggable Domain Adapters (Background Independence)

Load this reference when selecting or customizing a domain adapter in
`harness/hypothesis-gen/`.

---

## 1. Design Principle: Zero Domain Hardcoding in the Core Loop

Google AI Co-Scientist's original deployment focused heavily on biomedical
drug-repurposing workflows. `hypothesis-gen` decouples the discovery engine
(Generation, 6-Tier Reflection, Proximity Graph, Bradley-Terry Tournament,
Evolution, Meta-Review) from discipline-specific sources and validation idioms
via pluggable **Domain Adapters**:

| Adapter (`domain_adapter`) | Primary Literature Registries (via `cite-check` / `run_literature_grounding`) | Data / Empirical Tooling | Domain-Specific Reflection Checks |
|---|---|---|---|
| **`general`** *(default)* | OpenAlex + arXiv + Crossref | Optional CSV/JSON metadata inspection | Broad methodological clarity, falsifiability, non-obviousness, cross-field transferability |
| **`astro_physics`** | NASA ADS + arXiv (`astro-ph`, `hep-*`, `gr-qc`, `quant-ph`) + OpenAlex | Optional tabular/catalog CSV/JSON EDA summaries | Dimensional consistency, conservation laws, limiting cases, observational SNR / selection-bias discriminability |
| **`data_driven`** | OpenAlex + arXiv | Safe read-only tabular EDA (column schemas, summary stats, missingness, simple correlations) + *HypoRefine* counterexample loop + *AutoDiscovery* Bayesian surprise | Quantitative consistency against observed dataset statistics, distractor-variable pruning, counterfactual/out-of-distribution testability |
| **`biomed_chem`** | PubMed + OpenAlex + arXiv (`q-bio`, `physics.chem-ph`) | Optional assay/compound tabular summaries | Mechanistic pathway plausibility, assay specificity, target/off-target controls, clinical/experimental feasibility |

---

## 2. Dual-Mode Literature + Data Grounding (`data_driven`)

Empirical results from *HypoRefine* (`arXiv:2410.17309`) and *HypoBench*
(`arXiv:2504.11524`) show that combining literature priors with empirical data
(`Literature ∪ Data`) outperforms pure literature or pure data-only baselines
across both real-world and synthetic tasks:

1. **Read-Only Safe Tabular EDA:** When `dataset_paths` are supplied to
   `run_literature_grounding`, the engine computes bounded, deterministic schema
   and distribution summaries (row/column counts, data types, quantiles,
   missingness, top group contrasts) without mutating raw files.
2. **Counterexample-Driven Refinement (*HypoRefine*):** Reflection Tier 5 checks
   each hypothesis against empirical summaries and surfaces anomalous subgroups
   or counterexamples that feed directly into `coherence_feasibility_repair` and
   `grounding_enhancement` Evolution.
3. **Bayesian Surprise Epistemic Signal (*AutoDiscovery*, `arXiv:2507.00310`):**
   In data-driven mode, candidates are prompted to articulate prior expectations
   vs. empirical shift so the tournament rewards genuinely informative
   mechanisms rather than trivial restatements of obvious correlations.
4. **Mechanistic Focus (*MechHypoBench*, `arXiv:2610.05197`):** Distinguishes
   mere statistical patterns (*"X correlates with Y"*) from true causal/physical
   mechanisms (*"process M produces Y under condition C, implying counterfactual
   outcome Y' under C'"*).

---

## 3. Private Profile Custom Adapters

Users working in specialized subfields (e.g., cosmology surveys, materials
synthesis, econometrics) can place custom adapter definitions outside git in:

```text
$RESEARCH_HARNESS_PROFILE/hypothesis-gen/domain_adapters/<name>.yaml
```

A custom adapter specifies default query templates, preferred `cite-check`
registries, domain constraints, and Reflection checklist reminders while
reusing one of the four core engine adapter types (`general`, `astro_physics`,
`data_driven`, `biomed_chem`) for deterministic grounding execution.

---

## Sources

- H. Liu, Y. Zhou, M. Li, C. Yuan, & C. Tan (2025), *HypoRefine*, `arXiv:2410.17309`.
- H. Liu, S. Huang, J. Hu, Y. Zhou, & C. Tan (2025), *HypoBench*, `arXiv:2504.11524`.
- D. Agarwal, B. P. Majumder et al. (2025), *AutoDiscovery*, *NeurIPS 2025*, `arXiv:2507.00310`.
- X. Xie et al. (2026), *MechHypoBench*, `arXiv:2610.05197`.
- B. P. Majumder et al. (2025), *DiscoveryBench*, *ICLR 2025*, `arXiv:2407.01725`.
