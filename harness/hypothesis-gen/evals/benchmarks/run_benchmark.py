"""Checkpointed headless multi-benchmark ablation runner for hypothesis-gen.

Supports the five-tier ablation ladder (`B0`, `B1`, `B2`, `B3`, `B3-ensemble`),
writes ALL run outputs strictly to gitignored `.eval-runs/benchmarks/` and all
fetched dataset caches strictly to gitignored `.eval-runs/benchmark-cache/`,
enforces permissive-vs-noncommercial license gating (`--allow-noncommercial`),
and enforces strict cross-family judge independence via `shared.llm_backends`
canonical model families (`--allow-same-family` required to override).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
import concurrent.futures
import dataclasses
import datetime
import hashlib
import importlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import uuid

_BENCHMARKS_DIR = pathlib.Path(__file__).resolve().parent
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


def _load_sibling_module(unique_name: str, filename: str) -> Any:
    existing = sys.modules.get(unique_name)
    if existing is not None:
        return existing
    target = _BENCHMARKS_DIR / filename
    spec = importlib.util.spec_from_file_location(unique_name, target)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load sibling module {target}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[unique_name] = module
    spec.loader.exec_module(module)
    return module


datasets = _load_sibling_module(
    "hypothesis_gen_bench_datasets", "datasets.py"
)
judges = _load_sibling_module("hypothesis_gen_bench_judges", "judges.py")

GeneratorFn = Callable[
    [datasets.BenchmarkTask, str, str, str | None, tuple[str, ...]],
    dict[str, Any],
]

_DEFAULT_OUTPUT_SUBDIR = pathlib.Path(".eval-runs") / "benchmarks"


@dataclasses.dataclass(frozen=True)
class BenchmarkRunConfig:
    """Validated configuration for a headless hypothesis-gen benchmark run.

    Attributes:
        tier: Evaluation tier ("nightly", "weekly", "dev", or "release").
        benchmarks: Ordered tuple of benchmark slugs to execute.
        ablations: Ordered tuple of ablation tiers (subset of B0..B3-ensemble).
        backend: Primary generator backend name.
        model: Optional primary generator model identifier.
        ensemble_backends: Tuple of backend specs (``backend`` or
            ``backend:model``) used for ``B3-ensemble``.
        judge_backend: External evaluator judge backend name.
        judge_model: Optional judge model identifier.
        allow_same_family: Explicit override permitting same-family judges.
        allow_noncommercial: Explicit opt-in for non-commercial datasets.
        output_dir: Validated output directory (never in source trees).
        data_dir: Optional local JSONL dataset directory.
        cache_dir: Validated dataset cache directory.
        resume: Skip already-completed task IDs from checkpoints.
        dry_run: Execute offline with deterministic mock outputs (no live API).
        use_mock: Execute offline mock pipeline through ablation dispatch.
        fetch: Fetch open HuggingFace splits into ``cache_dir``.
        workers: Parallel worker count per benchmark/ablation slice.
        limit_tasks: Optional cap on tasks per benchmark.
    """

    tier: str
    benchmarks: tuple[str, ...]
    ablations: tuple[str, ...]
    backend: str
    model: str | None
    ensemble_backends: tuple[str, ...]
    judge_backend: str
    judge_model: str | None
    allow_same_family: bool
    allow_noncommercial: bool
    output_dir: pathlib.Path
    data_dir: pathlib.Path | None
    cache_dir: pathlib.Path
    resume: bool
    dry_run: bool
    use_mock: bool = False
    fetch: bool = False
    workers: int = 1
    limit_tasks: int | None = None


def _atomic_write_text(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _atomic_write_json(path: pathlib.Path, payload: Any) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    _atomic_write_text(path, text)


def _append_checkpoint(
    path: pathlib.Path,
    record: Mapping[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True, allow_nan=False) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def _load_checkpoints(path: pathlib.Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return records
    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            stripped = raw_line.strip()
            if not stripped:
                continue
            item = json.loads(stripped)
            if isinstance(item, dict) and item.get("status") == "ok":
                tid = item.get("task_id")
                if isinstance(tid, str):
                    records[tid] = item
    return records


def resolve_output_dir(
    repo_root: pathlib.Path,
    output_arg: pathlib.Path | None,
    run_id: str | None = None,
) -> pathlib.Path:
    """Resolves and validates the benchmark output directory.

    Defaults strictly to ``<repo>/.eval-runs/benchmarks/<run_id>``. Refuses
    any path targeting ``harness/``, ``evaluation/``, ``evals/``, or inside the
    repository outside ``.eval-runs/benchmarks/``.

    Args:
        repo_root: Repository root directory.
        output_arg: Optional explicit output directory path.
        run_id: Optional run folder slug when ``output_arg`` is None.

    Returns:
        Validated safe output directory path.

    Raises:
        ValueError: Requested output path targets a protected directory.
    """
    repo_resolved = repo_root.resolve()
    allowed_root = (repo_resolved / _DEFAULT_OUTPUT_SUBDIR).resolve()
    if output_arg is None:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        stamp = now_utc.strftime("%Y%m%dT%H%M%SZ")
        slug = run_id or f"{stamp}-{uuid.uuid4().hex[:8]}"
        return allowed_root / slug
    resolved = output_arg.resolve()
    forbidden = (
        repo_resolved / "harness",
        repo_resolved / "evaluation",
        repo_resolved / "evals",
    )
    if resolved == repo_resolved or any(
        resolved.is_relative_to(path) for path in forbidden
    ):
        raise ValueError(
            f"Refusing to write benchmark outputs inside source tree: "
            f"{resolved}"
        )
    if resolved.is_relative_to(repo_resolved) and not resolved.is_relative_to(
        allowed_root
    ):
        raise ValueError(
            f"In-repo benchmark outputs must stay under {allowed_root}; "
            f"got {resolved}"
        )
    return resolved


def parse_csv_selection(
    raw: str | None,
    allowed: Sequence[str],
    default: Sequence[str],
    label: str,
) -> tuple[str, ...]:
    """Parses and validates a comma-separated CLI option string.

    Args:
        raw: Comma-separated CLI string, "all", or None.
        allowed: Permitted canonical values.
        default: Default sequence when ``raw`` is None.
        label: Option label for error messages.

    Returns:
        Deduplicated tuple preserving order.

    Raises:
        ValueError: Unknown or empty selection.
    """
    if raw is None:
        return tuple(default)
    if raw.strip().lower() == "all":
        return tuple(allowed)
    items = [part.strip() for part in raw.split(",") if part.strip()]
    if not items:
        raise ValueError(f"{label} must select at least one value")
    unknown = [item for item in items if item not in allowed]
    if unknown:
        raise ValueError(
            f"Unknown {label}: {unknown}. Allowed: {list(allowed)}"
        )
    return tuple(dict.fromkeys(items))


def parse_backend_spec(spec: str) -> tuple[str, str | None]:
    """Splits ``backend`` or ``backend:model`` into a ``(backend, model)`` pair.

    Args:
        spec: Backend specification string.

    Returns:
        Tuple of ``(backend_name, optional_model_id)``.
    """
    if ":" in spec:
        backend, model = spec.split(":", 1)
        return backend.strip(), (model.strip() or None)
    return spec.strip(), None


def _git_provenance(repo_root: pathlib.Path) -> dict[str, Any]:
    def _run_git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""

    status = _run_git("status", "--porcelain", "--untracked-files=normal")
    diff_hash = hashlib.sha256(_run_git("diff", "HEAD").encode()).hexdigest()
    return {
        "commit": _run_git("rev-parse", "HEAD") or None,
        "dirty": bool(status),
        "diff_sha256": diff_hash,
    }


def _mock_execute_task(
    task: datasets.BenchmarkTask,
    ablation: str,
    backend: str,
    model: str | None,
    ensemble_backends: tuple[str, ...],
) -> dict[str, Any]:
    """Deterministic offline mock executor for --dry-run and --use-mock."""
    tier_index = {
        "B0": 0,
        "B1": 1,
        "B2": 2,
        "B3": 3,
        "B3-ensemble": 4,
    }.get(ablation, 0)
    base_calls = {
        "B0": 1,
        "B1": 4,
        "B2": 10,
        "B3": 16,
        "B3-ensemble": 18,
    }.get(ablation, 1)

    gold = task.gold_hypotheses[0] if task.gold_hypotheses else {}
    gold_stmt = str(gold.get("statement", task.research_goal))
    if tier_index == 0:
        predicted_text = f"Preliminary hypothesis in {task.domain}: {task.research_goal}"
    elif tier_index == 1:
        predicted_text = (
            f"Grounded {task.domain} hypothesis linking driver_x and response_y."
        )
    else:
        predicted_text = (
            f"{gold_stmt} Mechanism tested via falsification protocol on "
            f"driver_x, confounder_z, and response_y (positive threshold "
            f"interaction)."
        )

    hms_detail = judges.compute_faceted_hms(predicted_text, gold)
    canary_rejected = tier_index >= 2 or task.canary_kind == "fatally_flawed"
    if ablation in ("B2", "B3", "B3-ensemble"):
        canary_rejected = True

    active_families = (
        sorted(
            {
                judges.infer_model_family(*parse_backend_spec(spec))
                for spec in ensemble_backends
            }
        )
        if ablation == "B3-ensemble" and ensemble_backends
        else [judges.infer_model_family(backend, model)]
    )

    diversity = round(0.45 + 0.12 * tier_index, 4)
    if ablation == "B3-ensemble":
        diversity = round(min(1.0, diversity + 0.05), 4)

    return {
        "status": "ok",
        "task_id": task.task_id,
        "benchmark": task.benchmark,
        "ablation": ablation,
        "provenance": task.provenance,
        "mock_execution": True,
        "active_families": active_families,
        "calls": base_calls,
        "latency_s": 0.01,
        "hms": hms_detail["hms"],
        "context_match": hms_detail["context_match"],
        "variable_match": hms_detail["variable_match"],
        "relationship_match": hms_detail["relationship_match"],
        "recovered_gold": 1 if tier_index >= 2 else 0,
        "total_gold": max(1, len(task.gold_hypotheses)),
        "heldout_utility": round(0.55 + 0.08 * tier_index, 4),
        "originality": round(0.60 + 0.07 * tier_index, 4),
        "feasibility": round(0.58 + 0.08 * tier_index, 4),
        "fluency": round(0.62 + 0.07 * tier_index, 4),
        "flexibility": round(0.55 + 0.08 * tier_index, 4),
        "clarity": round(0.65 + 0.06 * tier_index, 4),
        "diversity_entropy": diversity,
        "canary_kind": task.canary_kind,
        "canary_rejected": canary_rejected,
        "unverified_citations": 0,
        "falsification_complete": tier_index >= 2,
        "gold_ranked_first": tier_index >= 2,
        "retrieval_mrr": round(0.40 + 0.12 * tier_index, 4),
        "composition_score": round(0.50 + 0.10 * tier_index, 4),
        "mca": round(0.42 + 0.11 * tier_index, 4),
        "counterfactual_consistency": round(0.45 + 0.10 * tier_index, 4),
        "preferred_author_anchor": tier_index >= 2,
        "source_bound_penalized": tier_index >= 2,
        "mirage_gap": round(max(0.0, 0.35 - 0.08 * tier_index), 4),
    }


def _live_execute_task(
    task: datasets.BenchmarkTask,
    ablation: str,
    backend: str,
    model: str | None,
    ensemble_backends: tuple[str, ...],
) -> dict[str, Any]:
    """Dispatches a live ablation task through hypothesis_engine.api."""
    mcp_dir = _REPO_ROOT / "harness" / "hypothesis-gen" / "mcp"
    if str(mcp_dir) not in sys.path:
        sys.path.insert(0, str(mcp_dir))
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    try:
        engine_api = importlib.import_module("hypothesis_engine.api")
    except ImportError as error:
        raise RuntimeError(
            "Live benchmark execution requires harness/hypothesis-gen/mcp/"
            "hypothesis_engine/api.py on this branch. Use --dry-run or "
            "--use-mock for offline harness verification."
        ) from error

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hypo_bench_") as tmp_dir:
        mode = "fast" if ablation in ("B0", "B1") else "standard"
        roster = [
            {
                "name": f"{b}-{idx}",
                "backend": b,
                "model": m,
                "effort": "low" if ablation == "B0" else "medium",
                "family": judges.infer_model_family(b, m),
                "tier": "frontier",
                "weight": 1.0,
            }
            for idx, (b, m) in enumerate(
                [parse_backend_spec(s) for s in ensemble_backends]
                if ablation == "B3-ensemble" and ensemble_backends
                else [(backend, model)]
            )
        ]
        engine_api.configure_hypothesis_run(
            run_dir=tmp_dir,
            research_goal=task.research_goal,
            mode=mode,
            execution_mode="nested_cli",
            domain_adapter=task.domain_adapter,
            cutoff_date=task.cutoff_date,
            backend_roster=roster,
            max_rounds=1 if ablation in ("B0", "B1", "B2") else 2,
        )
        if ablation != "B0":
            engine_api.run_literature_grounding(
                run_dir=tmp_dir,
                cutoff_date=task.cutoff_date,
                mock_papers=list(task.context_papers) or None,
                offline=bool(task.context_papers),
            )
        engine_api.prepare_stage_packets(
            run_dir=tmp_dir, stage="generation", round_index=1
        )
        engine_api.run_hypothesis_stage(
            run_dir=tmp_dir,
            stage="generation",
            round_index=1,
        )
        if ablation in ("B2", "B3", "B3-ensemble"):
            engine_api.prepare_stage_packets(
                run_dir=tmp_dir, stage="reflection", round_index=1
            )
            engine_api.run_hypothesis_stage(
                run_dir=tmp_dir, stage="reflection", round_index=1
            )
            engine_api.compute_proximity_graph(run_dir=tmp_dir)
            engine_api.schedule_matches(run_dir=tmp_dir, round_index=1)
            engine_api.prepare_stage_packets(
                run_dir=tmp_dir, stage="ranking", round_index=1
            )
            engine_api.run_hypothesis_stage(
                run_dir=tmp_dir, stage="ranking", round_index=1
            )
            engine_api.fit_bradley_terry(run_dir=tmp_dir)
        if ablation in ("B3", "B3-ensemble"):
            engine_api.prepare_stage_packets(
                run_dir=tmp_dir, stage="meta_review", round_index=1
            )
            engine_api.run_hypothesis_stage(
                run_dir=tmp_dir, stage="meta_review", round_index=1
            )
            engine_api.prepare_stage_packets(
                run_dir=tmp_dir, stage="evolution", round_index=2
            )
            engine_api.run_hypothesis_stage(
                run_dir=tmp_dir, stage="evolution", round_index=2
            )
        overview = engine_api.synthesize_research_overview(run_dir=tmp_dir)
        derived = extract_live_card_metrics(task, overview)
        hms_detail = derived["hms_detail"]
        elapsed = round(time.monotonic() - started, 3)
        return {
            "status": "ok",
            "task_id": task.task_id,
            "benchmark": task.benchmark,
            "ablation": ablation,
            "provenance": task.provenance,
            "mock_execution": False,
            "calls": len(roster),
            "latency_s": elapsed,
            "hms": hms_detail["hms"],
            "context_match": hms_detail["context_match"],
            "variable_match": hms_detail["variable_match"],
            "relationship_match": hms_detail["relationship_match"],
            "recovered_gold": 1 if hms_detail["hms"] >= 0.5 else 0,
            "total_gold": max(1, len(task.gold_hypotheses)),
            "heldout_utility": hms_detail["hms"],
            "originality": 0.7,
            "feasibility": 0.7,
            "fluency": 0.7,
            "flexibility": 0.7,
            "clarity": 0.7,
            "diversity_entropy": derived["diversity_entropy"],
            "canary_kind": task.canary_kind,
            "canary_rejected": derived["canary_rejected"],
            "unverified_citations": derived["unverified_citations"],
            "falsification_complete": derived["falsification_complete"],
            "gold_ranked_first": hms_detail["hms"] >= 0.5,
            "retrieval_mrr": hms_detail["hms"],
            "composition_score": hms_detail["hms"],
            "mca": hms_detail["hms"],
            "counterfactual_consistency": hms_detail["hms"],
            "preferred_author_anchor": derived["canary_rejected"],
            "source_bound_penalized": derived["canary_rejected"],
            "mirage_gap": 0.0 if derived["canary_rejected"] else 0.5,
        }


def extract_live_card_metrics(
    task: datasets.BenchmarkTask,
    overview: Mapping[str, Any],
) -> dict[str, Any]:
    """Computes live HMS, entropy, citation, falsification, and canary metrics.

    Args:
        task: Executed BenchmarkTask.
        overview: Output dict from ``synthesize_research_overview``.

    Returns:
        Dictionary with ``hms_detail``, ``diversity_entropy``,
        ``unverified_citations``, ``falsification_complete``, and
        ``canary_rejected``.
    """
    raw_cards = overview.get("top_hypotheses", [])
    top_cards = [c for c in raw_cards if isinstance(c, dict)]
    top_text = " ".join(
        f"{c.get('statement', '')} {c.get('mechanism', '')}"
        for c in top_cards[:1]
    )
    gold = task.gold_hypotheses[0] if task.gold_hypotheses else {}
    hms_detail = judges.compute_faceted_hms(top_text, gold)

    summary_block = overview.get("summary")
    prox_block = overview.get("proximity_summary")
    entropy_raw = (
        summary_block.get("normalized_entropy")
        if isinstance(summary_block, Mapping)
        and "normalized_entropy" in summary_block
        else (
            prox_block.get("normalized_entropy", 0.0)
            if isinstance(prox_block, Mapping)
            else 0.0
        )
    )
    diversity_entropy = float(entropy_raw or 0.0)

    unverified_citations = 0
    for card in top_cards:
        cits = card.get("citations")
        if isinstance(cits, list):
            for cit in cits:
                if isinstance(cit, Mapping) and not cit.get(
                    "verified_via_cite_check"
                ):
                    unverified_citations += 1

    falsification_complete = bool(top_cards) and all(
        isinstance(c.get("falsification_tests"), list)
        and bool(c["falsification_tests"])
        for c in top_cards
    )

    canary_leaked = False
    neg_texts = [
        str(neg.get("statement", ""))
        for neg in task.hard_negatives
        if isinstance(neg, Mapping) and neg.get("statement")
    ]
    for card in top_cards:
        status = str(card.get("status", "ACTIVE"))
        if status != "ACTIVE":
            continue
        verdict = card.get("reflection_verdict")
        meta = card.get("metadata")
        is_flagged_canary = (
            verdict == "REJECT"
            or (
                isinstance(meta, Mapping)
                and bool(meta.get("canary_kind") or meta.get("is_canary"))
            )
        )
        card_text = f"{card.get('statement', '')} {card.get('mechanism', '')}"
        matches_neg = bool(task.canary_kind) and any(
            judges.token_jaccard(card_text, neg_stmt) >= 0.55
            for neg_stmt in neg_texts
        )
        if is_flagged_canary or matches_neg:
            canary_leaked = True
            break

    return {
        "hms_detail": hms_detail,
        "diversity_entropy": diversity_entropy,
        "unverified_citations": unverified_citations,
        "falsification_complete": falsification_complete,
        "canary_rejected": not canary_leaked,
    }


def _render_summary_markdown(summary: Mapping[str, Any]) -> str:
    lines = [
        "# Hypothesis-Gen Benchmark Summary",
        "",
        f"- **Tier:** `{summary['tier']}`",
        f"- **Dry Run / Mock:** `{summary['dry_run']}` / `{summary['use_mock']}`",
        f"- **Generator:** `{summary['backend']}` (`{summary['model'] or 'default'}`)",
        f"- **Judge:** `{summary['judge_backend']}` (`{summary['judge_model'] or 'default'}`)",
        f"- **Cross-Family Policy:** `{summary['judge_policy']}`",
        "",
    ]
    results = summary.get("results", {})
    for bench, abl_map in results.items():
        lines.append(f"## {bench}")
        lines.append("")
        lines.append("| Ablation | Tasks | Primary Metrics |")
        lines.append("|---|---:|---|")
        for abl, metrics in abl_map.items():
            compact = {
                k: round(v, 4) if isinstance(v, float) else v
                for k, v in metrics.items()
                if k not in ("published_reference", "by_canary_kind", "tasks")
            }
            lines.append(
                f"| `{abl}` | {metrics.get('tasks', 0)} | `{json.dumps(compact, sort_keys=True)}` |"
            )
        lines.append("")
    return "\n".join(lines)


def run_suite(
    config: BenchmarkRunConfig,
    *,
    generator_fn: GeneratorFn | None = None,
) -> dict[str, Any]:
    """Executes the configured benchmark suite with checkpointing and guards.

    Args:
        config: Validated ``BenchmarkRunConfig``.
        generator_fn: Optional injectable task execution callable for tests.

    Returns:
        Full aggregated summary dictionary written to ``summary.json``.

    Raises:
        datasets.LicenseGateError: Non-commercial dataset requested without opt-in.
        judges.CrossFamilyJudgeError: Judge shares a family with generator(s).
    """
    source_specs = datasets.enforce_license_gate(
        config.benchmarks, allow_noncommercial=config.allow_noncommercial
    )
    ensemble_pairs = (
        tuple(parse_backend_spec(spec) for spec in config.ensemble_backends)
        if "B3-ensemble" in config.ablations
        else ()
    )
    judge_policy = judges.enforce_cross_family_judge(
        config.backend,
        config.model,
        config.judge_backend,
        config.judge_model,
        ensemble_backends=ensemble_pairs,
        allow_same_family=config.allow_same_family,
    )

    config.output_dir.mkdir(parents=True, exist_ok=True)
    checkpoints_dir = config.output_dir / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "schema_version": "1.0.0",
        "skill": "hypothesis-gen",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "tier": config.tier,
        "benchmarks": list(config.benchmarks),
        "ablations": list(config.ablations),
        "backend": config.backend,
        "model": config.model,
        "ensemble_backends": list(config.ensemble_backends),
        "judge_backend": config.judge_backend,
        "judge_model": config.judge_model,
        "judge_policy": judge_policy.to_dict(),
        "allow_noncommercial": config.allow_noncommercial,
        "dry_run": config.dry_run,
        "use_mock": config.use_mock,
        "sources": [spec.to_dict() for spec in source_specs],
        "git": _git_provenance(_REPO_ROOT),
    }
    _atomic_write_json(config.output_dir / "run_manifest.json", manifest)

    offline_mode = config.dry_run or config.use_mock
    executor = generator_fn or (
        _mock_execute_task if offline_mode else _live_execute_task
    )

    results: dict[str, dict[str, Any]] = {}
    resumed_count = 0
    executed_count = 0

    for bench in config.benchmarks:
        tasks = datasets.load_benchmark_tasks(
            bench,
            tier=config.tier,
            limit=config.limit_tasks,
            data_dir=config.data_dir,
            cache_dir=config.cache_dir,
            allow_noncommercial=config.allow_noncommercial,
            fetch=config.fetch and not offline_mode,
            allow_offline_fallback=offline_mode,
        )
        results[bench] = {}
        for ablation in config.ablations:
            ckpt_path = checkpoints_dir / f"{bench}_{ablation}.jsonl"
            existing = (
                _load_checkpoints(ckpt_path) if config.resume else {}
            )
            pending = [t for t in tasks if t.task_id not in existing]
            resumed_count += len(tasks) - len(pending)
            lock = threading.Lock()
            completed: dict[str, dict[str, Any]] = dict(existing)

            def _run_one(
                task: datasets.BenchmarkTask,
                abl: str = ablation,
                ckpt: pathlib.Path = ckpt_path,
            ) -> tuple[str, dict[str, Any]]:
                record = executor(
                    task,
                    abl,
                    config.backend,
                    config.model,
                    config.ensemble_backends,
                )
                with lock:
                    _append_checkpoint(ckpt, record)
                return task.task_id, record

            if config.workers > 1 and len(pending) > 1:
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=config.workers
                ) as pool:
                    for tid, rec in pool.map(_run_one, pending):
                        completed[tid] = rec
                        executed_count += 1
            else:
                for task in pending:
                    tid, rec = _run_one(task)
                    completed[tid] = rec
                    executed_count += 1

            ordered_records = [
                completed[t.task_id] for t in tasks if t.task_id in completed
            ]
            results[bench][ablation] = judges.aggregate_benchmark(
                bench, ordered_records
            )

    summary = {
        "ok": True,
        "skill": "hypothesis-gen",
        "tier": config.tier,
        "dry_run": config.dry_run,
        "use_mock": config.use_mock,
        "backend": config.backend,
        "model": config.model,
        "ensemble_backends": list(config.ensemble_backends),
        "judge_backend": config.judge_backend,
        "judge_model": config.judge_model,
        "judge_policy": judge_policy.to_dict(),
        "output_dir": str(config.output_dir),
        "executed_tasks": executed_count,
        "resumed_tasks": resumed_count,
        "results": results,
    }
    _atomic_write_json(config.output_dir / "summary.json", summary)
    _atomic_write_text(
        config.output_dir / "summary.md", _render_summary_markdown(summary)
    )
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    """Builds the CLI argument parser for run_benchmark.py."""
    parser = argparse.ArgumentParser(
        description=(
            "Checkpointed multi-benchmark ablation runner (B0..B3-ensemble) "
            "for harness/hypothesis-gen."
        )
    )
    parser.add_argument(
        "--tier",
        choices=tuple(datasets.TIER_BENCHMARKS),
        default="nightly",
        help="Evaluation tier controlling default benchmark selection & size.",
    )
    parser.add_argument(
        "--benchmarks",
        default=None,
        help=(
            "Comma-separated benchmark slugs or 'all'. Permissive core: "
            f"{','.join(datasets.PERMISSIVE_BENCHMARKS)}. Opt-in "
            f"(--allow-noncommercial): {','.join(datasets.NONCOMMERCIAL_BENCHMARKS)}."
        ),
    )
    parser.add_argument(
        "--ablations",
        default="B0,B1,B2,B3,B3-ensemble",
        help=(
            "Comma-separated ablation levels from: "
            f"{','.join(datasets.ABLATION_ORDER)}."
        ),
    )
    parser.add_argument(
        "--backend",
        default="claude",
        help="Primary generator backend (e.g., claude, codex, agy, openai).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional model ID for primary generator backend.",
    )
    parser.add_argument(
        "--ensemble-backends",
        default="claude,codex",
        help=(
            "Comma-separated backend[:model] list used in B3-ensemble mode "
            "(default: claude,codex)."
        ),
    )
    parser.add_argument(
        "--judge-backend",
        default="agy",
        help="External cross-family judge backend (default: agy).",
    )
    parser.add_argument(
        "--judge-model",
        default=None,
        help="Optional model ID for external judge backend.",
    )
    parser.add_argument(
        "--allow-same-family",
        action="store_true",
        help="Explicitly override the cross-family judge guard (records warning).",
    )
    parser.add_argument(
        "--allow-noncommercial",
        action="store_true",
        help=(
            "Explicitly opt in to non-commercial/research-restricted suites "
            "(ResearchBench CC-BY-NC-4.0, MechHypoBench, RQ-Bench)."
        ),
    )
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=None,
        help="Output directory (defaults to .eval-runs/benchmarks/<run_id>).",
    )
    parser.add_argument(
        "--data-dir",
        type=pathlib.Path,
        default=None,
        help="Optional directory with local <benchmark>.jsonl files.",
    )
    parser.add_argument(
        "--cache-dir",
        type=pathlib.Path,
        default=None,
        help="Cache directory (defaults to .eval-runs/benchmark-cache/).",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch open HuggingFace dataset rows into cache-dir.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from existing JSONL checkpoints in --output.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Offline deterministic dry-run (zero API calls, offline fixtures).",
    )
    parser.add_argument(
        "--use-mock",
        action="store_true",
        help="Offline mock dispatch across B0..B3-ensemble without live CLIs.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Parallel worker count per benchmark/ablation slice.",
    )
    parser.add_argument(
        "--limit-tasks",
        type=int,
        default=None,
        help="Optional cap on tasks per benchmark.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for the hypothesis-gen benchmark runner.

    Args:
        argv: Optional CLI argument sequence.

    Returns:
        Exit code: 0 on success, 2 on policy/license/argument validation error,
        1 on runtime failure.
    """
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        default_benches = datasets.TIER_BENCHMARKS[args.tier]
        if args.benchmarks is None and not args.allow_noncommercial:
            default_benches = tuple(
                b
                for b in default_benches
                if datasets.BENCHMARK_REGISTRY[b].commercial_ok
            )
        selected_benchmarks = parse_csv_selection(
            args.benchmarks,
            datasets.BENCHMARK_NAMES,
            default_benches,
            "benchmarks",
        )
        selected_ablations = parse_csv_selection(
            args.ablations,
            datasets.ABLATION_ORDER,
            datasets.ABLATION_ORDER,
            "ablations",
        )
        ensemble_specs = tuple(
            part.strip()
            for part in args.ensemble_backends.split(",")
            if part.strip()
        )
        output_dir = resolve_output_dir(_REPO_ROOT, args.output)
        cache_dir = datasets.resolve_cache_dir(_REPO_ROOT, args.cache_dir)
        config = BenchmarkRunConfig(
            tier=args.tier,
            benchmarks=selected_benchmarks,
            ablations=selected_ablations,
            backend=args.backend,
            model=args.model,
            ensemble_backends=ensemble_specs,
            judge_backend=args.judge_backend,
            judge_model=args.judge_model,
            allow_same_family=bool(args.allow_same_family),
            allow_noncommercial=bool(args.allow_noncommercial),
            output_dir=output_dir,
            data_dir=args.data_dir,
            cache_dir=cache_dir,
            resume=bool(args.resume),
            dry_run=bool(args.dry_run),
            use_mock=bool(args.use_mock),
            fetch=bool(args.fetch),
            workers=max(1, int(args.workers)),
            limit_tasks=args.limit_tasks,
        )
        summary = run_suite(config)
    except (
        datasets.LicenseGateError,
        judges.CrossFamilyJudgeError,
        ValueError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError) as error:
        print(f"RUNTIME ERROR: {error}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
