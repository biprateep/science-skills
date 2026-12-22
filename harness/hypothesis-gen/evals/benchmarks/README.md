# Hypothesis-Gen Headless Benchmark Harness

Checkpointed multi-benchmark ablation runner (`B0` → `B1` → `B2` → `B3` →
`B3-ensemble`) writing all run outputs strictly to gitignored
`.eval-runs/benchmarks/` and all fetched dataset caches strictly to gitignored
`.eval-runs/benchmark-cache/`.

Live benchmarks are triggered manually before releases (never via scheduled
cron) and recorded in `harness/hypothesis-gen/references/benchmarks.md` and
`README.md`.

## Permissive Core vs. Opt-In Non-Commercial Suites

| Group | Benchmarks | License | Default Enabled |
|---|---|---|---|
| **Permissive Core** | `discoverybench` (ODC-BY), `hypobench` (MIT), `liveideabench` (Open Research), `canary` (MIT synthetic) | Permissive / Open | Yes |
| **Opt-In Non-Commercial** | `researchbench` (CC-BY-NC-4.0, HF gated), `mechhypobench` (Research release), `rqbench` (Research release) | Non-commercial / Research | Requires `--allow-noncommercial` |

## Usage

```bash
# 1. Offline dry-run across permissive core (CI / zero tokens)
python3 harness/hypothesis-gen/evals/benchmarks/run_benchmark.py \
  --tier nightly \
  --ablations B0,B1,B2,B3,B3-ensemble \
  --backend claude \
  --ensemble-backends claude,codex \
  --judge-backend agy \
  --dry-run

# 2. Offline mock ablation run including opt-in non-commercial suites
python3 harness/hypothesis-gen/evals/benchmarks/run_benchmark.py \
  --tier dev \
  --benchmarks all \
  --ablations B0,B1,B2,B3,B3-ensemble \
  --backend claude \
  --ensemble-backends claude,codex \
  --judge-backend agy \
  --allow-noncommercial \
  --use-mock

# 3. Live release-trigger ablation (checkpointed, cross-family judge)
python3 harness/hypothesis-gen/evals/benchmarks/run_benchmark.py \
  --tier weekly \
  --ablations B0,B1,B2,B3,B3-ensemble \
  --backend claude \
  --ensemble-backends claude,codex \
  --judge-backend agy \
  --fetch \
  --workers 4 \
  --resume \
  --output .eval-runs/benchmarks/release-v0.1.0
```

## Guardrails

- **Git hygiene:** Outputs default to `.eval-runs/benchmarks/<run_id>` and
  caches default to `.eval-runs/benchmark-cache/`; the runner refuses writing
  inside `harness/`, `evaluation/`, or `evals/`.
- **License gate:** Requesting `researchbench`, `mechhypobench`, or `rqbench`
  without `--allow-noncommercial` exits with code `2`.
- **Cross-family judge guard:** Uses `shared.llm_backends.canonical_family`
  (comparing canonical model families rather than CLI wrapper names). In
  `B3-ensemble`, the judge family must be disjoint from **every** family in
  `--ensemble-backends`, else the runner exits with code `2` unless
  `--allow-same-family` is passed explicitly (stamping a warning into
  `run_manifest.json` and `summary.json`).
- **Atomic checkpointing & resume:** Every completed task flushes to
  `checkpoints/<benchmark>_<ablation>.jsonl`; rerun with `--resume --output
  <dir>` to skip completed tasks cleanly.
