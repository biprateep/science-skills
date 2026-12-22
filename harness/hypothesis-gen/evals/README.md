# Hypothesis-Gen Offline Evaluations

Controlled offline behavioral evaluation cases registered in `manifest.json`
and validated by the repository's shared evaluation framework:

```sh
python3 -m evaluation validate --require-coverage
python3 -m evaluation run --runner replay --skill hypothesis-gen --repeats 1
python3 -m pytest --import-mode=importlib harness/hypothesis-gen/evals/tests -q
```

## Cases

1. **`novelty-mirage-and-falsification`**: Tests 6-tier Reflection against
   three planted failure canaries (`already_published`, `unfalsifiable_flaw`,
   and narrow source-bound `novelty_mirage`) alongside two valid falsifiable
   control hypotheses with verified-only citations and load-bearing
   sub-assumptions.
2. **`bradley-terry-ranking-and-handoff`**: Tests order-invariant Bradley-Terry
   MLE ranking over side-swapped (`A/B` + `B/A`) tournament matches (including
   a position-inconsistent tie), near-duplicate flagging, Contrastive
   Discriminating Experiment design between the top two rivals, and
   `hypothesis_handoff.json` (`schema_version: "1.0.0"`) contract compliance.

For the public multi-benchmark `B0`–`B3-ensemble` ablation runner, see
`benchmarks/README.md`.
