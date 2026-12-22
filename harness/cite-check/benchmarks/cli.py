# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.16.0
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Unified CLI for the `cite-check` Public Benchmarking System
#
# Provides `list`, `fetch`, `slice`, `run-a`, `run-b`, and `compare`
# subcommands. Automatically registers `harness/cite-check/mcp` and
# `harness/cite-check` on `sys.path` so invocations work identically via
# `python harness/cite-check/benchmarks/cli.py ...` or
# `PYTHONPATH=harness/cite-check python -m benchmarks ...`.

# %% Imports and path bootstrap
import argparse
from collections.abc import Sequence
import json
import pathlib
import sys
from typing import Any


def _ensure_cli_paths() -> None:
    """Add `harness/cite-check/mcp` and `harness/cite-check` to `sys.path`."""
    bench_dir = pathlib.Path(__file__).resolve().parent
    skill_dir = bench_dir.parent
    mcp_dir = skill_dir / "mcp"
    for candidate in (str(mcp_dir), str(skill_dir)):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)


_ensure_cli_paths()

from benchmarks import compare  # noqa: E402 - path bootstrap.
from benchmarks import datasets  # noqa: E402 - path bootstrap.
from benchmarks import judges  # noqa: E402 - path bootstrap.
from benchmarks import metrics  # noqa: E402 - path bootstrap.
from benchmarks import report  # noqa: E402 - path bootstrap.
from benchmarks import slices  # noqa: E402 - path bootstrap.
from benchmarks import track_a  # noqa: E402 - path bootstrap.
from benchmarks import track_b  # noqa: E402 - path bootstrap.

# %% [markdown]
# ## Path and Argument Helpers
#
# Resolves default output directories and accepts both positional `dataset`
# arguments and `--dataset <id>` flags across `slice`, `run-a`, and `run-b`.


# %% Helper functions
def _default_output_dir() -> pathlib.Path:
    """Return `<repo_root>/.benchmark-runs` when inside the repo, else cwd."""
    bench_dir = pathlib.Path(__file__).resolve().parent
    for parent in bench_dir.parents:
        if (parent / ".git").exists():
            return parent / report.DEFAULT_RUNS_DIRNAME
    return pathlib.Path.cwd() / report.DEFAULT_RUNS_DIRNAME


def _resolve_dataset_arg(
    positional: str | None,
    flagged: str | None,
) -> str:
    """Resolve mutually compatible positional `dataset` and `--dataset` args."""
    if positional and flagged and positional != flagged:
        raise ValueError(
            f"Conflicting dataset arguments: positional={positional!r} "
            f"vs --dataset={flagged!r}"
        )
    chosen = flagged or positional
    if not chosen:
        raise ValueError(
            "A dataset ID is required (pass positional <dataset> or "
            "--dataset <dataset>)"
        )
    return chosen


def _all_known_dataset_tracks() -> dict[str, str]:
    """Return dataset ID -> track mapping including offline fixtures."""
    tracks = {
        spec.id: spec.track for spec in datasets.DATASET_REGISTRY.values()
    }
    tracks.update(
        {
            "hallmark_mini": "A",
            "citeaudit_mini": "A",
            "scifact_mini": "B",
        }
    )
    return tracks


# %% [markdown]
# ## Subcommand Handlers
#
# Each handler executes one CLI subcommand and returns a POSIX exit code.


# %% Subcommand: list
def _cmd_list(args: argparse.Namespace) -> int:
    """List registered datasets, offline fixtures, cache status, and slices."""
    cache_dir = datasets.resolve_cache_dir(args.cache_dir)
    slices_dir = (
        pathlib.Path(args.slices_dir)
        if args.slices_dir
        else slices.DEFAULT_SLICES_DIR
    )

    dataset_rows: list[dict[str, Any]] = []
    for dataset_id, spec in sorted(datasets.DATASET_REGISTRY.items()):
        status = datasets.get_dataset_cache_status(
            dataset_id, cache_dir=cache_dir
        )
        dataset_rows.append(
            {
                "id": dataset_id,
                "track": spec.track,
                "splits": list(spec.splits),
                "default_split": spec.default_split,
                "cached": bool(status.get("cached", False)),
                "license": spec.license,
                "kind": "registry",
            }
        )

    fixture_meta = (
        ("hallmark_mini", "A", ["mini"]),
        ("citeaudit_mini", "A", ["all"]),
        ("scifact_mini", "B", ["mini"]),
    )
    for fix_id, track, fix_splits in fixture_meta:
        dataset_rows.append(
            {
                "id": fix_id,
                "track": track,
                "splits": fix_splits,
                "default_split": fix_splits[0],
                "cached": True,
                "license": "Synthetic CI fixture",
                "kind": "fixture",
            }
        )

    pinned_slices: list[dict[str, Any]] = []
    if slices_dir.is_dir():
        for path in sorted(slices_dir.glob("*.json")):
            try:
                manifest = slices.load_slice_manifest(path)
            except (OSError, ValueError):
                continue
            pinned_slices.append(
                {
                    "file": path.name,
                    "dataset": manifest.dataset,
                    "split": manifest.split,
                    "slice_name": manifest.slice_name,
                    "size": len(manifest.item_ids),
                    "seed": manifest.seed,
                    "slice_sha256": manifest.slice_sha256,
                }
            )

    if args.json:
        payload = {
            "cache_dir": str(cache_dir),
            "datasets": dataset_rows,
            "pinned_slices": pinned_slices,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"Benchmark cache directory: {cache_dir}")
    print("\nDatasets:")
    for row in dataset_rows:
        state = "cached" if row["cached"] else "not-cached"
        splits_str = ", ".join(row["splits"])
        print(
            f"  - {row['id']:18s} [Track {row['track']}] ({row['kind']}, "
            f"{state}) splits=[{splits_str}]"
        )
    print("\nPinned slices:")
    if not pinned_slices:
        print("  (none)")
    else:
        for sl in pinned_slices:
            print(
                f"  - {sl['file']}: {sl['dataset']} ({sl['split']}, "
                f"{sl['slice_name']}, n={sl['size']}, "
                f"sha256={sl['slice_sha256'][:12]}...)"
            )
    return 0


# %% Subcommand: fetch
def _cmd_fetch(args: argparse.Namespace) -> int:
    """Download and SHA-256 verify one or more public datasets."""
    results: dict[str, Any] = {}
    for dataset_id in args.datasets:
        info = datasets.fetch_dataset(
            dataset_id,
            cache_dir=args.cache_dir,
            force=args.force,
            timeout_seconds=args.timeout,
        )
        results[dataset_id] = info
        if not args.json:
            digest = str(info.get("dataset_sha256", ""))[:16]
            print(
                f"Fetched {dataset_id}: {len(info.get('files', {}))} file(s), "
                f"dataset_sha256={digest}..."
            )
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


# %% Subcommand: slice
def _cmd_slice(args: argparse.Namespace) -> int:
    """Generate or inspect a deterministic stratified slice manifest."""
    dataset_id = _resolve_dataset_arg(args.dataset_pos, args.dataset)
    track_map = _all_known_dataset_tracks()
    track = track_map.get(dataset_id)
    if track is None:
        raise ValueError(f"Unknown dataset_id={dataset_id!r}")

    if track == "A":
        items: Sequence[Any] = datasets.load_track_a_dataset(
            dataset_id,
            split=args.split,
            cache_dir=args.cache_dir,
            input_dir=args.input_dir,
        )
    else:
        items = datasets.load_track_b_dataset(
            dataset_id,
            split=args.split,
            cache_dir=args.cache_dir,
            input_dir=args.input_dir,
        )

    resolved_split = (
        args.split
        or (items[0].split if items else None)
        or (
            datasets.DATASET_REGISTRY[dataset_id].default_split
            if dataset_id in datasets.DATASET_REGISTRY
            else "default"
        )
    )
    slice_spec = args.slice_name or (
        str(args.size) if args.size is not None else "dev"
    )
    selected, manifest = slices.select_slice(
        items,
        slice_spec,
        dataset=dataset_id,
        split=resolved_split,
        seed=args.seed,
        size=args.size,
        slices_dir=args.slices_dir,
    )

    saved_path: pathlib.Path | None = None
    if args.output:
        saved_path = slices.save_slice_manifest(manifest, args.output)
    elif args.save:
        target_dir = (
            pathlib.Path(args.slices_dir)
            if args.slices_dir
            else slices.DEFAULT_SLICES_DIR
        )
        filename = f"{dataset_id}_{resolved_split}_{len(selected)}.json"
        saved_path = slices.save_slice_manifest(manifest, target_dir / filename)

    payload = manifest.to_dict()
    if saved_path is not None:
        payload["saved_path"] = str(saved_path)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(
            f"Slice {manifest.dataset} ({manifest.split}, "
            f"{manifest.slice_name}): {len(selected)}/{len(items)} items, "
            f"seed={manifest.seed}, slice_sha256={manifest.slice_sha256}"
        )
        if saved_path is not None:
            print(f"Saved manifest: {saved_path}")
    return 0


# %% Subcommand: run-a
def _cmd_run_a(args: argparse.Namespace) -> int:
    """Execute Track A deterministic reference existence & integrity run."""
    dataset_id = _resolve_dataset_arg(args.dataset_pos, args.dataset)
    output_dir = (
        pathlib.Path(args.output_dir)
        if args.output_dir
        else _default_output_dir()
    )
    run_report = track_a.run_track_a(
        dataset_id,
        split=args.split,
        slice_spec=args.slice,
        size=args.size,
        seed=args.seed,
        batch_size=args.batch_size,
        cache_dir=args.cache_dir,
        input_dir=args.input_dir,
        warm_cache_dir=args.warm_cache,
        output_dir=output_dir,
        run_id=args.run_id,
        slices_dir=args.slices_dir,
        refchecker_json=args.refchecker_json,
    )
    run_dir = output_dir / run_report["run_id"]

    if args.json:
        print(json.dumps(run_report, indent=2, ensure_ascii=False))
        return 0

    cons = run_report["metrics"]["conservative"]
    strict = run_report["metrics"]["strict"]
    tel = run_report["telemetry"]
    print(f"Track A run complete: {run_report['run_id']}")
    print(
        f"  Dataset: {run_report['dataset']} ({run_report['split']}, "
        f"slice={run_report['slice']}, n={run_report['metrics']['n_total']})"
    )
    print(
        f"  Conservative: P={cons['precision']:.4f} R={cons['recall']:.4f} "
        f"F1={cons['f1']:.4f} FPR={cons['fpr']:.4f}"
    )
    print(
        f"  Strict:       P={strict['precision']:.4f} "
        f"R={strict['recall']:.4f} F1={strict['f1']:.4f} "
        f"FPR={strict['fpr']:.4f} "
        f"Unresolved={run_report['metrics']['unresolved_rate']:.4f}"
    )
    print(
        f"  Telemetry:    elapsed={tel['elapsed_seconds']:.2f}s "
        f"requests={tel['api_requests']} searches={tel['api_searches']}"
    )
    print(f"  Report:       {run_dir / 'run.json'}")
    return 0


# %% Subcommand: run-b
def _cmd_run_b(args: argparse.Namespace) -> int:
    """Execute Track B Stage B1 retrieval and optional Stage B2 entailment."""
    dataset_id = _resolve_dataset_arg(args.dataset_pos, args.dataset)
    output_dir = (
        pathlib.Path(args.output_dir)
        if args.output_dir
        else _default_output_dir()
    )

    adapter: judges.JudgeAdapter | None = None
    if args.stage == "full":
        if not args.judge:
            raise ValueError(
                "--judge is required when --stage full "
                "(e.g. --judge replay|mock|command|openai-compat|anthropic|"
                "gemini)"
            )
        adapter = judges.create_judge_adapter(
            args.judge,
            model=args.model,
            replay_file=args.replay_file,
            judge_cmd=args.judge_cmd,
            base_url=args.base_url,
            timeout_seconds=args.judge_timeout,
        )

    run_report = track_b.run_track_b(
        dataset_id,
        split=args.split,
        slice_spec=args.slice,
        size=args.size,
        seed=args.seed,
        stage=args.stage,
        judge=adapter,
        retrieval_k=args.retrieval_k,
        retrieval_window=args.retrieval_window,
        max_abstract_sents=args.max_abstract_sents,
        cache_dir=args.cache_dir,
        input_dir=args.input_dir,
        output_dir=output_dir,
        run_id=args.run_id,
        slices_dir=args.slices_dir,
    )
    run_dir = output_dir / run_report["run_id"]

    if args.json:
        print(json.dumps(run_report, indent=2, ensure_ascii=False))
        return 0

    ret = run_report["metrics"]["retrieval"]
    print(f"Track B ({args.stage}) run complete: {run_report['run_id']}")
    print(
        f"  Dataset:    {run_report['dataset']} ({run_report['split']}, "
        f"slice={run_report['slice']}, n={run_report['metrics']['n_total']})"
    )
    print(
        f"  Stage B1:   R@3={ret['rationale_sentence_recall@3']:.4f} "
        f"Contain@3={ret['rationale_set_containment@3']:.4f} "
        f"MRR={ret['mrr']:.4f} "
        f"TagRT={ret.get('tag_roundtrip_accuracy', 0.0):.4f}"
    )
    if args.stage == "full":
        ent = run_report["metrics"]["entailment"]
        sf_rat = ent["scifact"]["abstract_rationalized"]["f1"]
        gnd = ent["grounding"]["grounding_final_rate"]
        print(
            f"  Stage B2:   Acc3={ent['accuracy_3way']:.4f} "
            f"MacroF1={ent['macro_f1_3way']:.4f} "
            f"ErrF1={ent['error_f1']:.4f} "
            f"SciFactRatF1={sf_rat:.4f} Grounding={gnd:.4f}"
        )
    print(f"  Report:     {run_dir / 'run.json'}")
    return 0


# %% Subcommand: compare
def _cmd_compare(args: argparse.Namespace) -> int:
    """Compare baseline and candidate run reports and return gate exit code."""
    thresholds: dict[str, float] = {
        "max_f1_drop": args.max_f1_drop,
        "max_fpr_increase": args.max_fpr_increase,
        "max_unresolved_increase": args.max_unresolved_increase,
        "max_grounding_drop": args.max_grounding_drop,
        "max_recall_at_3_drop": args.max_recall_at_3_drop,
    }
    diff = compare.compare_runs(
        args.baseline,
        args.candidate,
        allow_slice_mismatch=args.allow_slice_mismatch,
        thresholds=thresholds,
    )
    if args.format == "json":
        print(json.dumps(diff, indent=2, ensure_ascii=False))
    else:
        print(
            compare.render_comparison_markdown(
                diff, max_flip_rows=args.max_flip_rows
            ),
            end="",
        )
    return int(diff["exit_code"])


# %% [markdown]
# ## Argument Parser Construction and Entrypoint (`main`)
#
# Builds the `argparse.ArgumentParser` and dispatches subcommands cleanly.


# %% build_parser and main
def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for `cite-check` benchmarks."""
    parser = argparse.ArgumentParser(
        prog="cite-check-benchmarks",
        description=(
            "Repeatable two-track public benchmarking CLI for cite-check."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # list
    p_list = sub.add_parser(
        "list", help="List datasets, cache status, and pinned slices."
    )
    p_list.add_argument("--cache-dir", default=None)
    p_list.add_argument("--slices-dir", default=None)
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(handler=_cmd_list)

    # fetch
    p_fetch = sub.add_parser(
        "fetch", help="Download and SHA-256 verify public datasets."
    )
    p_fetch.add_argument("datasets", nargs="+", help="Dataset IDs to fetch.")
    p_fetch.add_argument("--cache-dir", default=None)
    p_fetch.add_argument("--force", action="store_true")
    p_fetch.add_argument("--timeout", type=float, default=60.0)
    p_fetch.add_argument("--json", action="store_true")
    p_fetch.set_defaults(handler=_cmd_fetch)

    # slice
    p_slice = sub.add_parser(
        "slice", help="Generate or inspect a deterministic stratified slice."
    )
    p_slice.add_argument("dataset_pos", nargs="?", default=None)
    p_slice.add_argument("--dataset", default=None)
    p_slice.add_argument("--split", default=None)
    p_slice.add_argument("--slice-name", default=None)
    p_slice.add_argument("--size", type=int, default=None)
    p_slice.add_argument("--seed", type=int, default=slices.DEFAULT_SEED)
    p_slice.add_argument("--cache-dir", default=None)
    p_slice.add_argument("--input-dir", default=None)
    p_slice.add_argument("--slices-dir", default=None)
    p_slice.add_argument("--output", default=None)
    p_slice.add_argument("--save", action="store_true")
    p_slice.add_argument("--json", action="store_true")
    p_slice.set_defaults(handler=_cmd_slice)

    # run-a
    p_a = sub.add_parser(
        "run-a",
        help="Run Track A reference existence & metadata integrity (zero LLM).",
    )
    p_a.add_argument("dataset_pos", nargs="?", default=None)
    p_a.add_argument("--dataset", default=None)
    p_a.add_argument("--split", default=None)
    p_a.add_argument("--slice", default="dev")
    p_a.add_argument("--size", type=int, default=None)
    p_a.add_argument("--seed", type=int, default=slices.DEFAULT_SEED)
    p_a.add_argument(
        "--batch-size", type=int, default=track_a.DEFAULT_BATCH_SIZE
    )
    p_a.add_argument("--cache-dir", default=None)
    p_a.add_argument("--input-dir", default=None)
    p_a.add_argument("--warm-cache", default=None)
    p_a.add_argument("--output-dir", default=None)
    p_a.add_argument("--run-id", default=None)
    p_a.add_argument("--slices-dir", default=None)
    p_a.add_argument("--refchecker-json", default=None)
    p_a.add_argument("--json", action="store_true")
    p_a.set_defaults(handler=_cmd_run_a)

    # run-b
    p_b = sub.add_parser(
        "run-b",
        help="Run Track B retrieval (Stage B1) & entailment (Stage B2).",
    )
    p_b.add_argument("dataset_pos", nargs="?", default=None)
    p_b.add_argument("--dataset", default=None)
    p_b.add_argument("--split", default=None)
    p_b.add_argument("--slice", default="dev")
    p_b.add_argument("--size", type=int, default=None)
    p_b.add_argument("--seed", type=int, default=slices.DEFAULT_SEED)
    p_b.add_argument(
        "--stage", choices=("retrieval", "full"), default="retrieval"
    )
    p_b.add_argument(
        "--judge",
        choices=(
            "replay",
            "mock",
            "command",
            "openai-compat",
            "anthropic",
            "gemini",
        ),
        default=None,
    )
    p_b.add_argument("--model", default=None)
    p_b.add_argument("--replay-file", default=None)
    p_b.add_argument("--judge-cmd", default=None)
    p_b.add_argument("--base-url", default=None)
    p_b.add_argument("--judge-timeout", type=float, default=60.0)
    p_b.add_argument(
        "--retrieval-k", type=int, default=track_b.DEFAULT_RETRIEVAL_K
    )
    p_b.add_argument(
        "--retrieval-window",
        type=int,
        default=track_b.DEFAULT_RETRIEVAL_WINDOW,
    )
    p_b.add_argument(
        "--max-abstract-sents",
        type=int,
        default=metrics.DEFAULT_MAX_ABSTRACT_SENTS,
    )
    p_b.add_argument("--cache-dir", default=None)
    p_b.add_argument("--input-dir", default=None)
    p_b.add_argument("--output-dir", default=None)
    p_b.add_argument("--run-id", default=None)
    p_b.add_argument("--slices-dir", default=None)
    p_b.add_argument("--json", action="store_true")
    p_b.set_defaults(handler=_cmd_run_b)

    # compare
    p_cmp = sub.add_parser(
        "compare",
        help="Compare baseline vs. candidate run reports for regressions.",
    )
    p_cmp.add_argument("baseline", help="Baseline run dir or run.json path.")
    p_cmp.add_argument("candidate", help="Candidate run dir or run.json path.")
    p_cmp.add_argument("--allow-slice-mismatch", action="store_true")
    p_cmp.add_argument(
        "--max-f1-drop",
        type=float,
        default=compare.DEFAULT_THRESHOLDS["max_f1_drop"],
    )
    p_cmp.add_argument(
        "--max-fpr-increase",
        type=float,
        default=compare.DEFAULT_THRESHOLDS["max_fpr_increase"],
    )
    p_cmp.add_argument(
        "--max-unresolved-increase",
        type=float,
        default=compare.DEFAULT_THRESHOLDS["max_unresolved_increase"],
    )
    p_cmp.add_argument(
        "--max-grounding-drop",
        type=float,
        default=compare.DEFAULT_THRESHOLDS["max_grounding_drop"],
    )
    p_cmp.add_argument(
        "--max-recall-at-3-drop",
        type=float,
        default=compare.DEFAULT_THRESHOLDS["max_recall_at_3_drop"],
    )
    p_cmp.add_argument(
        "--format", choices=("markdown", "json"), default="markdown"
    )
    p_cmp.add_argument("--max-flip-rows", type=int, default=50)
    p_cmp.set_defaults(handler=_cmd_compare)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, execute the selected subcommand, return exit code.

    Args:
        argv: Optional argument vector; defaults to `sys.argv[1:]`.

    Returns:
        POSIX exit code (`0` success, `1` regression/runtime error, `2`
        invalid/incompatible arguments).
    """
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.handler(args))
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
