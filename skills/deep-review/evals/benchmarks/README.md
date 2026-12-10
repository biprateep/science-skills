# Deep-Review Headless Benchmark Harness

Checkpointed multi-benchmark ablation runner (`B0` -> `B1` -> `B2` -> `B3`)
writing all run outputs strictly to gitignored `.eval-runs/benchmarks/` and
all fetched dataset caches strictly to gitignored `.eval-runs/benchmark-cache/`.

## Continuous Testing Tiers

| Tier | Cadence | Default Benchmarks | Est. Size |
|---|---|---|---|
| `nightly` | Nightly CI | `canary,spot,scicoqa` | 20 papers |
| `weekly` | Weekly CI | `spot,scicoqa,flaws,reviewarena,canary` | 65 papers |
| `dev` | Interactive dev | `paperaudit,spot,prismm,canary` | 51 papers |
| `release` | Pre-release milestone | All 8 suites (incl. full 83 SPOT + 26 PAT slice) | 285 papers |

## Usage

```bash
# Offline dry-run validation across nightly continuous-testing tier
python3 skills/deep-review/evals/benchmarks/run_benchmark.py \
  --tier nightly \
  --ablations B0,B1,B2,B3 \
  --backend claude \
  --judge-backend openai \
  --dry-run

# Offline dry-run across weekly stratified tier
python3 skills/deep-review/evals/benchmarks/run_benchmark.py \
  --tier weekly \
  --ablations B0,B1,B2,B3 \
  --backend agy \
  --judge-backend claude \
  --dry-run

# Programmatic fetch & cache of open CC-BY-4.0 datasets (SPOT, SciCoQA, REVIEWARENA)
# into gitignored .eval-runs/benchmark-cache/ (pass HF_TOKEN for gated PRISMM-Bench)
python3 skills/deep-review/evals/benchmarks/run_benchmark.py \
  --tier nightly \
  --benchmarks spot,scicoqa,canary \
  --fetch \
  --backend mock \
  --judge-backend openai
```

## Guardrails

- **Git hygiene:** Outputs default to `.eval-runs/benchmarks/<timestamp>-<id>`
  and caches default to `.eval-runs/benchmark-cache/`; the runner refuses
  writing inside `skills/`, `evaluation/`, or `evals/`.
- **License hygiene:** Permissive open datasets (`SPOT`, `SciCoQA`,
  `REVIEWARENA-EVAL`, `PRISMM-Bench`) are separated from non-commercial
  `CC-BY-NC-SA-4.0` datasets (`PaperAudit-Bench`), which require explicit
  `--allow-noncommercial` opt-in for research-only runs. Datasets whose custom
  licenses prohibit real-world peer review (`DeepReview-13K`, `Review-5K`) are
  intentionally excluded.
- **Cross-family judge enforcement:** Refuses runs where
  `judge_family == reviewer_family` unless `--allow-same-family` is explicitly
  supplied (recording an explicit warning in `run_manifest.json` and
  `summary.json`).
- **SPOT dual-reporting:** Every SPOT summary always reports both
  `full_83_strict` (strict Recall, Precision, F1 vs. o3 `21.1% R / 6.1% P`) and
  `pat_26_math_cs_logic_aware` (logic-aware Recall and Precision on the
  26-paper Math/CS proof slice vs. Google PAT `89.7% R`).
- **Checkpointing & resume:** Each paper result is flushed atomically to
  `checkpoints/<benchmark>_<ablation>.jsonl`; rerun with `--resume --output
  <dir>` to skip already-completed papers.

## Verified Benchmark Sources

- **SPOT:** Son et al. (2025), `arXiv:2505.11855`, HF `amphora/SPOT-MetaData`
  (`CC-BY-4.0`, open/ungated), `https://github.com/guijinSON/SPOT`.
- **SciCoQA:** Baumgaertner & Gurevych (2026), *SciCoQA: Quality Assurance for
  Scientific Paper-Code Alignment*, ACL / `arXiv:2601.12910`, HF
  `UKPLab/scicoqa` (`CC-BY-4.0` data, `Apache-2.0` code, open/ungated),
  `https://github.com/UKPLab/scicoqa`.
- **REVIEWARENA-EVAL:** HF `Samarth0710/reviewarena` &
  `anonymousNeurIPS2026submission4281/reviewarena-eval` (`CC-BY-4.0`,
  open/ungated, self-contained OCR Markdown).
- **FLAWS:** Xi, Rao, Payan, & Shah (2025), `arXiv:2511.21843`, HF
  `xasayi/FLAWS` & `https://github.com/xasayi/FLAWS` (open LaTeX tarballs).
- **PRISMM-Bench:** Selch et al. (2025), `arXiv:2510.16505`, HF
  `wlin21at/PRISMM-Bench` (`Apache-2.0`, gated — requires `HF_TOKEN`),
  `https://github.com/da-luggas/prismm-bench`.
- **PaperAudit-Bench:** Tu et al. (2026), `arXiv:2601.19916`,
  `https://github.com/TU2021/PaperAudit` (`CC-BY-NC-SA-4.0`, research-only
  opt-in).
- **PRISM:** Loc et al. (2026), `arXiv:2605.26730`,
  `https://prism-benchmark.github.io/`.
- **Prompt-Injection & Contract Canaries:** Modeled on Ye et al. (2024),
  `arXiv:2412.01708`, and DeepReviewer 2.0 (Weng et al., 2026,
  `arXiv:2604.09590`).
