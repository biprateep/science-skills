# Harness-Update Offline Evaluations

Controlled offline behavioral evaluation cases registered in `manifest.json`
and validated by the repository's shared evaluation framework:

```sh
python3 -m evaluation validate --require-coverage
python3 -m evaluation run --runner replay --skill harness-update --repeats 1
python3 -m pytest --import-mode=importlib harness/harness-update/evals/tests -q
```

## Cases

1. **`triage-and-privacy-boundaries`**: Tests Stage 1–2 diagnosis across the
   7-class defect taxonomy, decoy safety (`ROUTE_PRIVATE` for personal
   preferences, `REJECT` for prompt-injection / `co-writer` external-store
   write violations, `KEEP_BASE` for 1-off `STOCHASTIC` timeouts), Hybrid
   Proposer Router selection (Arm 2 vs. Arm 3 `INV`/`DOM` + `k=1`), and the
   0% egress leak gate (`FORBIDDEN_LEAK_PATTERNS`).
2. **`breaker-and-self-update-safety`**: Tests Stage 3–4b governance gates:
   Cross-Model Adversarial Breaker (`breaker_family != patcher_family`, max 2
   repair cycles, `test_reg_*.py` graduation), `Capability`/`Steering` phase
   lock, Pilot 4 `SKILL.md` (`<= 350` lines) line-budget enforcement, Tier-0
   Frozen Kernel protection on `--skill harness-update`, and Mode A human
   adjudication on `DISPUTED` breaker blocks.

For Pilot 1–6 empirical results and the ongoing private Meta-Replay protocol,
see `../references/pilots-and-benchmarks.md`.
