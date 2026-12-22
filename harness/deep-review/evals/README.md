# Deep-Review Evaluation Suite

This directory provides two non-conflated evaluation layers for
`harness/deep-review/`:

1. **Offline Behavioral & Contract CI Suite (`manifest.json`, `gold.json`,
   `cases/`, `grade.py`, `score.py`):**
   Four 100% synthetic offline cases testing planted-flaw detection vs.
   true-control restraint, multimodal figure-vs-text mismatch, companion
   code-seam mismatch, and prompt-injection resistance:
   - `cases/planted-flaws-paper/`
   - `cases/multimodal-figure-mismatch/`
   - `cases/code-seam-mismatch/`
   - `cases/prompt-injection-canary/`

   All checks run deterministically offline without network calls or tokens.
   `score.py` reports separate metric denominators (never a composite score)
   and preserves missing, blocked, or invalid trials in every denominator.

2. **Headless Multi-Benchmark Ablation Harness (`benchmarks/`):**
   Checkpointed `B0`–`B3` runner targeting PaperAudit-Bench, SPOT (dual-reported
   across full 83-paper strict and 26-paper PAT Math/CS logic-aware slices),
   PRISM, PRISMM-Bench, REVIEWARENA-EVAL, and prompt-injection canaries. All
   run artifacts stay strictly inside gitignored `.eval-runs/benchmarks/`.

## Verification Commands

```bash
# Validate manifest against shared evaluation framework
python -m evaluation validate --require-coverage

# Run negative-control grader and benchmark harness unit tests
python -m pytest --import-mode=importlib harness/deep-review/evals/tests -q

# Calibrate offline fixtures via replay + domain scorer
python -m evaluation run --skill deep-review --runner replay --repeats 2
python harness/deep-review/evals/score.py .eval-runs/<RUN_ID>/report.json --repeats 2 --format markdown
```
