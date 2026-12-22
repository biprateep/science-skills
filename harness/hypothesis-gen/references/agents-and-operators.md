# Specialized Agents, Reflection Funnel & Evolution Operators

Load this reference when inspecting or tuning the prompts and contracts for
Generation, Reflection, Evolution, Meta-Review, and Contrastive Discriminating
Experiments in `harness/hypothesis-gen/`.

---

## 1. Multi-Mode Heterogeneous Generation (`generation`)

To counter single-prompt homogenization (Si et al., `arXiv:2409.04109`) and
separate out-of-distribution inspiration discovery from hypothesis synthesis
(*SciMON*, `arXiv:2305.14259`; *MOOSE-Chem*, `arXiv:2410.07076`), Generation
dispatches across **four complementary modes** paired with **six generalized
strategy lenses**:

### Four Generation Modes
1. **`literature_exploration`** (*ResearchAgent* + *SciMON* pattern): Explores
   retrieved papers, 1-hop citation neighborhoods, and cross-concept entity
   bridges from `grounding_corpus.json`. Extracts explicit Problem–Method–
   Limitation–Future-Work (P-M-L-F) trajectories (*EvoNarrator*,
   `doi:10.18653/v1/2026.acl-long.544`) to propose structurally grounded
   innovations rather than superficial keyword mashups.
2. **`self_play_debate`** (*Co-Scientist* simulated scientific debate): Runs a
   structured multi-perspective debate inside the generator packet (Proposer vs.
   Domain Skeptic vs. Experimentalist) to refine vague intuitions into concrete
   mechanistic hypotheses before emitting cards.
3. **`assumption_hops`** (*MOOSE-Chem* + iterative assumption-chain): Lists the
   load-bearing assumptions of the prevailing paradigm, perturbs or inverts one
   assumption at a time, and traces mechanistic consequences to a testable
   hypothesis.
4. **`meta_review_expansion`** (Rounds >= 2): Conditions directly on recurring
   flaws, unaddressed research-goal facets, and under-explored proximity
   clusters surfaced by the prior round's Meta-Review.

### Six Generalized Diversification Lenses (`strategy_lens`)
Generalized from `harness/co-scientist/references/strategies/` so they remain
background-independent across any scientific discipline:

- **`scamper`** (Eberle 1971): Substitute, Combine, Adapt, Modify, Put to
  another use, Eliminate, or Reverse a component of an existing mechanism or
  model.
- **`triz`** (Altshuller 1984): Resolve an apparent physical, statistical, or
  computational trade-off/contradiction without sacrificing either pole.
- **`morphological`** (Zwicky 1969): Factor the system into orthogonal
  structural axes and sample neglected cells in the morphological box.
- **`six_hats`** (de Bono 1985): Separate empirical facts, risks, generative
  optimism, and process synthesis to break tunnel vision.
- **`biomimicry`** (Benyus 1997): Transfer robust natural, physical, or
  evolutionary organizational principles into mechanistic hypotheses.
- **`reverse_assumptions`** (de Bono 1970): Invert a taken-for-granted field
  axiom and derive what measurable anomaly would follow if the inversion holds.

Every generated card must populate `statement`, `mechanism`, `novelty_claim`,
initial `sub_assumptions[]`, initial `falsification_tests[]`, and
`citations[]` drawn strictly from verified grounding records.

---

## 2. Six-Tier Cross-Family Reflection Funnel (`reflection`)

Inspired by Google AI Co-Scientist's 6 review types (`doi:10.1038/s41586-026-10644-y`),
*POPPER*'s sequential falsification (`arXiv:2502.09858`), *RQ-Bench*'s novelty-mirage
audit (`arXiv:2606.12071`), and *deep-review*'s skeptical verification discipline:

| Tier | Check | Mode Scope | Failure Action |
|---|---|---|---|
| **Tier 1: Initial Fast Filter** | Basic coherence, scope match to `research_goal`, constraint compliance, obvious physical/logical impossibility | All modes (`fast` tier backend) | `REJECT` (`status: PRUNED` or `CANARY_REJECTED`) |
| **Tier 2: Literature-Grounded Novelty Audit** | Compare against retrieved `grounding_corpus.json` (verified via `cite-check`). Flag **already-published restatements** and **narrow/source-bound** RQs (*RQ-Bench* anti-novelty-mirage check) | All modes | `REJECT` (`CANARY_REJECTED` if already-published) or `REVISE` |
| **Tier 3: Deep Sub-Assumption Decomposition** | Decompose the hypothesis into atomic `sub_assumptions[]`, mark which are `load_bearing: true`, and evaluate each independently (`SUPPORTED` / `QUESTIONABLE` / `REFUTED`) | All modes (cross-family `frontier` backend) | `REJECT` if any load-bearing assumption is `REFUTED`; `REVISE` if `QUESTIONABLE` |
| **Tier 4: POPPER Falsification & Relevance Gate** | Verify every hypothesis has >= 1 decisive `falsification_tests[]` entry with an explicit `falsifying_outcome` and `measurable_metric`; prune irrelevant nulls or unfalsifiable tautologies | All modes (cross-family `frontier` backend) | `REJECT` if unfalsifiable; `REVISE` if test is weak/confirmatory only |
| **Tier 5: Observation & Data Alignment** | Check consistency with supplied dataset EDA summaries (`data_driven` / `HypoRefine`) or known empirical anomalies; detect counterexamples | `standard`, `deep` (and whenever `dataset_paths` non-empty) | `REVISE` (queues counterexample repair) or `REJECT` |
| **Tier 6: Recurrent Feasibility & Execution Critic** | Stress-test implementation realism to close the *Ideation-Execution Gap* (Si et al., `arXiv:2506.20803`): required controls, confounders, sample/compute feasibility | `standard`, `deep` | `REVISE` or `PASS` with recorded caveats |

Each Reflection verdict is one of `PASS`, `REVISE`, or `REJECT`, with atomic
updates written back to `sub_assumptions[]`, `falsification_tests[]`, and
`reflection_verdict` on the `HypothesisCard`.

---

## 3. Six Non-Destructive Evolution Operators (`evolution`)

Following Co-Scientist's non-destructive evolution (`doi:10.1038/s41586-026-10644-y`)
and *HypoEvolve*'s explicit generational lineage tracking (`arXiv:2609.15938`),
Evolution **never overwrites** a parent card. Every operator spawns a new child
`HypothesisCard` with `parent_ids: [...]` and `operator: "<op>"` that must
pass Reflection and compete fairly in the Bradley-Terry tournament:

| Operator | Trigger / Target | Action |
|---|---|---|
| **`grounding_enhancement`** | Promising card with thin prior-art linkage or weak quantitative grounding | Deepen mechanism using verified papers from `grounding_corpus.json` and tighter quantitative predictions |
| **`coherence_feasibility_repair`** | Card flagged `REVISE` in Tier 3, 4, or 6 (questionable sub-assumption or weak falsification test) | Replace or fortify the fragile load-bearing assumption and sharpen the falsification protocol |
| **`inspiration`** | High-ranked parent paired with a distant paper or cross-disciplinary finding | Synthesize a novel variant transferring an external method/mechanism (*SciMON*/*MOOSE-Chem*) |
| **`combination`** | Two complementary high-ranked hypotheses from distinct proximity clusters | Fuse their strongest compatible mechanisms into a unified child (`parent_ids: [H_a, H_b]`) |
| **`simplification`** | Over-parameterized or brittle high-ranked card | Apply Occam's razor: strip auxiliary epicycles while preserving predictive/explanatory power |
| **`out_of_the_box`** | Low cluster entropy (`normalized_entropy < 0.65`) or dominant cluster crowding | Deliberately diverge from the top cluster using a fresh strategy lens (`reverse_assumptions`, `triz`, `biomimicry`) on a different model family |

---

## 4. Meta-Review & In-Context Feedback Propagation (`meta_review`)

At the end of each tournament round, the Meta-Review agent inspects:
- Top-ranked vs. bottom-ranked Bradley-Terry cards and debate transcripts.
- All `REFUTED` / `QUESTIONABLE` sub-assumptions and rejected canary patterns.
- Proximity cluster distribution and under-explored directions.

It outputs a concise, structured `MetaReviewState` appended directly to
`context_memory.json`:
- `recurring_flaws[]`: concrete failure modes injected into the next round's
  Generation and Reflection prompts (*"avoid X; verify Y"*).
- `promising_mechanisms[]`: high-yield structural motifs to explore further.
- `under_explored_clusters[]`: regions prioritized for `meta_review_expansion`
  and `out_of_the_box` Evolution.

---

## 5. Contrastive Discriminating Experiments (`contrastive_experiments`)

Inspired by *Contrastive Discovery* (`arXiv:2611.14514`): evaluating a single
hypothesis in isolation yields mostly rejections without telling the scientist
which competing explanation wins. For the top competing hypothesis pairs
`(H_a, H_b)` (especially close Bradley-Terry rivals with overlapping 95% CIs or
distinct mechanistic clusters), `hypothesis-gen` generates explicit **Crucial
Discriminating Experiments**:

- `distinguishing_prediction_a`: Quantitative/qualitative outcome expected if
  `H_a` holds.
- `distinguishing_prediction_b`: Mutually exclusive outcome expected if `H_b`
  holds.
- `protocol`: Minimal executable experimental, observational, or computational
  protocol.
- `decision_rule`: Explicit threshold or statistical criterion that resolves
  `H_a` vs. `H_b` (or rules out both).

---

## Sources

- Gottweis et al. (2026), *Nature* **655**(8122):487–496, `doi:10.1038/s41586-026-10644-y`.
- Baek et al. (2025), *ResearchAgent*, *NAACL-HLT 2025*, `arXiv:2404.07738`.
- Wang et al. (2024), *SciMON*, *ACL 2024*, `doi:10.18653/v1/2024.acl-long.18`.
- Yang et al. (2025), *MOOSE-Chem*, *ICLR 2025*, `arXiv:2410.07076`.
- Huang et al. (2025), *POPPER*, *ICML 2025*, `arXiv:2502.09858`.
- Le et al. (2026), *EvoNarrator*, *ACL 2026*, `doi:10.18653/v1/2026.acl-long.544`.
- Liu et al. (2026), *HypoEvolve*, `arXiv:2609.15938`.
- *Contrastive Discovery* (2026), `arXiv:2611.14514` (conceptual design only; no code copied).
- Si et al. (2024), `arXiv:2409.04109`; Si et al. (2025), `arXiv:2506.20803`.
- Sinhahajari, Majumder, & Poria (2026), *RQ-Bench*, `arXiv:2606.12071`.
