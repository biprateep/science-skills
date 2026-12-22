# Personas, Orthogonal Authority & Anti-Committee-Soup Arbitration

Load this reference when selecting persona packs, configuring private overrides, or synthesizing Phase 4 blind reviews.

---

## 1. Why Orthogonal Blind Personas Beat a Single Monolithic Reviewer

Both Google's ScholarPeer evaluation (`RDS = 0.29` vs. human `0.43`, `arXiv:2601.22638`) and the *PRISM* benchmark (`arXiv:2605.26730`) show that monolithic LLM reviewers regress toward homogenized, surface-level critiques. Conversely, the user's `faculty-blind-review` runs and CIDL book experiments showed that **ideologically diverse, scope-disciplined blind personas grounded in a shared factual dossier** catch orthogonal fatal defects (e.g., physical non-identifiability, missing cosmological perturbations, MNAR positivity failures, prerequisite leaps) without descending into contradictory noise—**provided** strict arbitration rules govern synthesis.

### Six Non-Negotiable Persona Rules
1. **Zero living-person names in public packs:** All files under `assets/personas/<doc_type>/` define generic worldview archetypes. Named individual personas belong strictly in `$RESEARCH_HARNESS_PROFILE/deep-review/personas/<pack>/` or a local `.deep-review/personas/` directory.
2. **Generalist Worldview Guardrail:** Personas evaluate through their epistemological standards, never by demanding the author switch sub-topics.
3. **Strict Blindness:** Personas run in parallel, isolated from each other and from drafting-session history, receiving only their own profile, the quarantined manuscript/visuals/code, and the shared objective Pre-Review Dossier.
4. **Orthogonal Authority & Explicit Out-of-Scope Boundaries:** Every persona declares what it owns and what it must ignore (reducing cross-persona noise and preventing duplicate copy-editing).
5. **Zero AI Prose/Voice Certification (CIDL `ARCHAEOLOGY.md` #1, #2, #3, #12, #38):** Empirical post-mortems in the CIDL book proved that **fact and comprehension instruments consistently caught real bugs, while every AI prose-quality/style grading lens failed** (in one test, all 41/41 checklist findings from a 5-lens panel had valid counterexamples in the author's published writing). `deep-review` therefore **never** certifies voice, runs banned-word style patrols, or declares prose "publication-ready."
6. **Clean-Pass Honesty:** When a persona finds zero defects within its authority domain, it returns an empty `findings` list and states `"None found"` rather than inventing filler complaints.

---

## 2. Public Persona Packs & Authority Hierarchies

### `paper/` (Primary v1 — Scientific & Technical Papers)
1. **`method_theory_skeptic`** (`fast`, `standard`, `exhaustive`): Owns proofs, derivations, hidden assumptions, symmetries, limiting cases, and causal/physical identifiability.
2. **`empirical_stats_auditor`** (`fast`, `standard`, `exhaustive`): Owns experimental design, data leakage, systematics, UQ calibration, and multimodal figure/table consistency.
3. **`domain_novelty_strategist`** (`standard`, `exhaustive`): Owns frontier positioning, missing SOTA/competitors (via dossier), significance, and evidentiary claim ceilings.
4. **`reproducibility_code_auditor`** (`standard`, `exhaustive`, auto-enabled if code attached): Owns equation-vs-code seams, numerical conditioning, compute realism, and reproducibility.
5. **`clarity_prerequisite_reader`** (`exhaustive`): Owns undefined/overloaded notation, broken intro-to-body promise delivery, and unbridged logical steps (never prose style).

*Arbitration hierarchy:* Verified soundness defects (`method_theory_skeptic`, `empirical_stats_auditor`, `reproducibility_code_auditor`) override framing preferences; claim strength is bounded by `domain_novelty_strategist`.

### `grant/` (Research Grants & Fellowships)
1. **`program_officer`** (`fast`, `standard`, `exhaustive`): Owns call alignment, milestone/budget/resource realism, Plan-B risk mitigation, and concrete broader impacts.
2. **`technical_skeptic`** (`fast`, `standard`, `exhaustive`): Owns methodological feasibility, Aim decoupling, preliminary figures/power calculations, and competing approaches.
3. **`feasibility_impact_strategist`** (`standard`, `exhaustive`): Owns 5-minute panelist legibility, pain-point framing, "why now / why this team," and open-science legacy.

### `book_chapter/` (Textbooks, Tutorials & Technical Docs — CIDL-Evolved)
1. **`blind_student_reader`** (`fast`, `standard`, `exhaustive`): **Governs explanation & pacing** via CIDL's 3 diagnostic questions (missing intuition, undefined first-use terms, skipped steps) grounded in deterministic `Named` vs. `Taught` vs. `Fluent` concept-state auditing.
2. **`domain_scientist_guard`** (`fast`, `standard`, `exhaustive`): **Governs claim ceilings** (*"When does this fail?"*), diagnostic controls, and exhibit/figure numerical fidelity.
3. **`mechanism_practitioner`** (`standard`, `exhaustive`): **Governs practical mechanisms** (*"Why does X work, and when does it break?"*) and transfer boundaries.

*Arbitration hierarchy (CIDL `docs/READERS.md` §6):* Explain at the Student's pace, bound every claim at the Scientist's evidentiary ceiling, and ground practical techniques in the Practitioner's mechanisms. Accessibility never justifies overclaiming.

### `faculty_app/` (Academic Job Applications — Distilled From `faculty-blind-review`)
1. **`methods_innovator`** (`fast`, `standard`, `exhaustive`): Pain-point framing, science-forward layout, realistic "how a PhD goes" lab plan, UQ/interpretability, modern AI-era pedagogy.
2. **`formal_stats_skeptic`** (`fast`, `standard`, `exhaustive`): Explicit generative/causal models, statistical guarantees, anti-hype scrutiny, "figures first" clarity.
3. **`theory_compute_pragmatist`** (`standard`, `exhaustive`): First-principles theory, conservation/scaling realism, HPC/simulation grounding, core teaching citizenship.
4. **`programmatic_strategist`** (`fast`, `standard`, `exhaustive`): PI independence, 6-year tenure/grant viability, 40/60–60/40 Past-vs.-Future balance, independent institutional fit, packet hygiene.
5. **`empirical_observer_educator`** (`standard`, `exhaustive`): Direct empirical payoff, degeneracy humility, public catalogs/tools, authentic student-centered teaching/mentoring/DEI.

---

## 3. Private Profile Overrides (PR #67 Convention)

To use named personas (e.g., real faculty committee members or specific lab collaborators) without polluting the public repository:

```text
$RESEARCH_HARNESS_PROFILE/deep-review/
  profile.yaml
  personas/
    my_committee/
      pack.yaml          # base_pack: faculty_app | mode: replace (or extend)
      reviewer_a.md      # same YAML frontmatter schema as public personas
      reviewer_b.md
```

- `mode: replace`: swaps the built-in pack with the private persona files.
- `mode: extend`: merges private personas onto the built-in `base_pack` (matching `id` overrides the public persona).

---

## 4. Anti-Committee-Soup Synthesis Rules

When `synthesize_report` merges verified findings into `review.md`:

1. **Consensus Root-Cause Clustering:** Multiple personas flagging the same anchor/defect merge into **one** `F-NNN` entry crediting all `raising_agents` and proposing **one** crisp fix—never stacking multiple redundant fixes for one flaw.
2. **No Additive Merging of Contradictory Preferences:** Check every proposed revision against the document's primary audience and opinionated stance. Route out-of-scope demands to optional appendix notes or reject them cleanly instead of bloating the text.
3. **Preserve Genuine Disagreements:** When two personas disagree on a legitimate strategic trade-off (e.g., scoping tightly vs. keeping an ambitious vision pillar), record both positions in `ledger.json:disagreements[]` with an explicit arbitration recommendation so the author decides.
4. **Never Auto-Patch Committee Prose (CIDL Dead End 5):** Present a Claim-by-Claim Cross-Examination + prioritized Actionable Revision Blueprint while keeping the manuscript untouched.

---

## Sources

- CIDL book persona archive (`archive/REVIEWER_PERSONAS.md`), production reader model (`docs/READERS.md`, `.claude/agents/student-reader.md`, `reader_state.py`), and 54-entry empirical post-mortem (`docs/ARCHAEOLOGY.md`), `biprateep/conceptual_intro_to_deep_learning`.
- `faculty-blind-review` hybrid multi-persona search-committee workflow (author's local faculty application review prototype).
- *PRISM: A Multi-Dimensional Benchmark for Evaluating LLM Peer Reviewers*, `arXiv:2605.26730`.
- `harness/co-writer/references/cold-read.md` (blind zero-leakage cold-read contract).
