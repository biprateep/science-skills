"""Dataset specs, license gating, fetchers, and cache for hypothesis-gen.

Separates permissive open-license core suites from opt-in non-commercial or
research-restricted benchmarks (`--allow-noncommercial`):

Permissive core (enabled by default):
  - DiscoveryBench (Majumder et al., ICLR 2025, arXiv:2407.01725, ODC-BY)
  - HypoBench (Liu et al., 2025, arXiv:2504.11524, MIT)
  - LiveIdeaBench (Ruan et al., 2025/2026, arXiv:2412.17596, open research)
  - Canaries (MIT synthetic already-published / fatally-flawed / novelty-mirage)

Opt-in non-commercial / research-restricted (`--allow-noncommercial`):
  - ResearchBench (Liu et al., ACL Findings 2026, arXiv:2503.21248, CC-BY-NC-4.0)
  - MechHypoBench (Xie et al., 2026, arXiv:2610.05197, research release)
  - RQ-Bench (Sinhahajari et al., 2026, arXiv:2606.12071, research release)

All fetched caches live strictly under gitignored
`<repo>/.eval-runs/benchmark-cache/` and NEVER write into `harness/`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import dataclasses
import json
import os
import pathlib
import tempfile
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

PERMISSIVE_BENCHMARKS: tuple[str, ...] = (
    "discoverybench",
    "hypobench",
    "liveideabench",
    "canary",
)

NONCOMMERCIAL_BENCHMARKS: tuple[str, ...] = (
    "researchbench",
    "mechhypobench",
    "rqbench",
)

BENCHMARK_NAMES: tuple[str, ...] = (
    PERMISSIVE_BENCHMARKS + NONCOMMERCIAL_BENCHMARKS
)

ABLATION_ORDER: tuple[str, ...] = (
    "B0",
    "B1",
    "B2",
    "B3",
    "B3-ensemble",
)

ABLATION_DESCRIPTIONS: Mapping[str, str] = {
    "B0": "Single-shot frontier LLM prompt producing ranked hypotheses.",
    "B1": (
        "B0 + PlanConfig, active lit/data grounding (cite-check), "
        "Inspiration Retrieval, and multi-mode strategy-lens generation."
    ),
    "B2": (
        "B1 + 6-tier Reflection funnel (sub-assumptions + POPPER "
        "falsification), Proximity Graph dedup, and side-swapped BT MLE."
    ),
    "B3": (
        "B2 + 6 non-destructive Evolution operators, Meta-Review feedback "
        "loop, and Contrastive Discriminating Experiments (single-family)."
    ),
    "B3-ensemble": (
        "B3 executed on a multi-CLI mixed-family panel with heterogeneous "
        "generation, cross-family Reflection/Ranking, and tiered effort."
    ),
}

TIER_BENCHMARKS: Mapping[str, tuple[str, ...]] = {
    "nightly": ("canary", "discoverybench", "hypobench"),
    "weekly": ("canary", "discoverybench", "hypobench", "liveideabench"),
    "dev": ("canary", "discoverybench", "hypobench", "liveideabench"),
    "release": BENCHMARK_NAMES,
}

TIER_TASK_LIMITS: Mapping[str, Mapping[str, int]] = {
    "nightly": {
        "canary": 6,
        "discoverybench": 5,
        "hypobench": 5,
        "liveideabench": 5,
        "researchbench": 5,
        "mechhypobench": 5,
        "rqbench": 5,
    },
    "weekly": {
        "canary": 9,
        "discoverybench": 15,
        "hypobench": 15,
        "liveideabench": 15,
        "researchbench": 15,
        "mechhypobench": 10,
        "rqbench": 10,
    },
    "dev": {
        "canary": 6,
        "discoverybench": 10,
        "hypobench": 10,
        "liveideabench": 10,
        "researchbench": 10,
        "mechhypobench": 8,
        "rqbench": 8,
    },
    "release": {
        "canary": 12,
        "discoverybench": 40,
        "hypobench": 40,
        "liveideabench": 40,
        "researchbench": 40,
        "mechhypobench": 30,
        "rqbench": 30,
    },
}

_DEFAULT_CACHE_SUBDIR = pathlib.Path(".eval-runs") / "benchmark-cache"
_HF_ROWS_ENDPOINT = "https://datasets-server.huggingface.co/rows"

HttpOpener = Callable[[urllib.request.Request, float], tuple[int, bytes]]


class LicenseGateError(ValueError):
    """Non-commercial benchmark requested without explicit opt-in."""


@dataclasses.dataclass(frozen=True)
class BenchmarkSourceSpec:
    """Verified upstream provenance and license metadata for a benchmark.

    Attributes:
        benchmark: Canonical benchmark slug.
        title: Human-readable benchmark title.
        citation: Short verified author/year/venue citation.
        arxiv_id: Verified arXiv ID or None.
        hf_dataset: HuggingFace dataset repo ID or None.
        hf_config: HuggingFace dataset config name.
        hf_split: Default HuggingFace split name.
        github_repo: Canonical GitHub owner/repo or None.
        license_id: Verified SPDX or dataset license label.
        commercial_ok: True for permissive core; False requires opt-in.
        access: Access gate label ("open", "gated_hf_token", "local_synthetic").
        domain_adapter: Recommended hypothesis-gen domain adapter.
        primary_metrics: Tuple of primary metric labels.
    """

    benchmark: str
    title: str
    citation: str
    arxiv_id: str | None
    hf_dataset: str | None
    hf_config: str
    hf_split: str
    github_repo: str | None
    license_id: str
    commercial_ok: bool
    access: str
    domain_adapter: str
    primary_metrics: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serializes metadata for run manifests and reports."""
        return dataclasses.asdict(self)


BENCHMARK_REGISTRY: Mapping[str, BenchmarkSourceSpec] = {
    "discoverybench": BenchmarkSourceSpec(
        benchmark="discoverybench",
        title="DiscoveryBench (Data-Driven Discovery)",
        citation="Majumder et al. (ICLR 2025)",
        arxiv_id="arXiv:2407.01725",
        hf_dataset="allenai/discoverybench",
        hf_config="default",
        hf_split="test",
        github_repo="allenai/discoverybench",
        license_id="ODC-BY",
        commercial_ok=True,
        access="open",
        domain_adapter="data_driven",
        primary_metrics=("hms", "context_match", "variable_match", "rel_match"),
    ),
    "hypobench": BenchmarkSourceSpec(
        benchmark="hypobench",
        title="HypoBench (Real + Synthetic Hypothesis Discovery)",
        citation="Liu et al. (2025)",
        arxiv_id="arXiv:2504.11524",
        hf_dataset=None,
        hf_config="default",
        hf_split="test",
        github_repo="ChicagoHAI/hypothesis-generation",
        license_id="MIT",
        commercial_ok=True,
        access="open",
        domain_adapter="data_driven",
        primary_metrics=("hdr", "heldout_utility", "ood_generalization"),
    ),
    "liveideabench": BenchmarkSourceSpec(
        benchmark="liveideabench",
        title="LiveIdeaBench (Divergent Scientific Ideation)",
        citation="Ruan et al. (Nature Communications, 2025/2026)",
        arxiv_id="arXiv:2412.17596",
        hf_dataset="6cf/liveideabench-DLC-250127",
        hf_config="default",
        hf_split="train",
        github_repo="x66ccff/liveideabench",
        license_id="Open-Research",
        commercial_ok=True,
        access="open",
        domain_adapter="general",
        primary_metrics=(
            "originality",
            "feasibility",
            "fluency",
            "flexibility",
            "clarity",
            "diversity_entropy",
        ),
    ),
    "canary": BenchmarkSourceSpec(
        benchmark="canary",
        title="Hypothesis-Gen Synthetic Canaries (Anti-Mirage & Falsification)",
        citation="Modeled on RQ-Bench (2026) & POPPER (2025)",
        arxiv_id=None,
        hf_dataset=None,
        hf_config="default",
        hf_split="offline",
        github_repo=None,
        license_id="MIT",
        commercial_ok=True,
        access="local_synthetic",
        domain_adapter="general",
        primary_metrics=(
            "canary_rejection_rate",
            "unverified_citations",
            "falsification_completeness",
        ),
    ),
    "researchbench": BenchmarkSourceSpec(
        benchmark="researchbench",
        title="ResearchBench (Inspiration Retrieval, Composition & Ranking)",
        citation="Liu et al. (ACL Findings 2026)",
        arxiv_id="arXiv:2503.21248",
        hf_dataset="ankilok/ResearchBench",
        hf_config="ranking",
        hf_split="test",
        github_repo="ankitala/ResearchBench",
        license_id="CC-BY-NC-4.0",
        commercial_ok=False,
        access="gated_hf_token",
        domain_adapter="general",
        primary_metrics=("ranking_accuracy", "retrieval_mrr", "composition"),
    ),
    "mechhypobench": BenchmarkSourceSpec(
        benchmark="mechhypobench",
        title="MechHypoBench (Data-Driven Mechanistic Hypotheses)",
        citation="Xie et al. (2026)",
        arxiv_id="arXiv:2610.05197",
        hf_dataset=None,
        hf_config="default",
        hf_split="test",
        github_repo=None,
        license_id="Research-Opt-In",
        commercial_ok=False,
        access="local_script",
        domain_adapter="data_driven",
        primary_metrics=("mca", "counterfactual_consistency"),
    ),
    "rqbench": BenchmarkSourceSpec(
        benchmark="rqbench",
        title="RQ-Bench (Novelty-Mirage Calibration)",
        citation="Sinhahajari, Majumder, & Poria (2026)",
        arxiv_id="arXiv:2606.12071",
        hf_dataset="declare-lab/rq-bench",
        hf_config="default",
        hf_split="test",
        github_repo=None,
        license_id="Research-Opt-In",
        commercial_ok=False,
        access="open",
        domain_adapter="general",
        primary_metrics=(
            "author_anchor_preference",
            "source_bound_penalty_rate",
            "mirage_gap",
        ),
    ),
}


@dataclasses.dataclass(frozen=True)
class BenchmarkTask:
    """One normalized hypothesis-generation evaluation task.

    Attributes:
        task_id: Unique task identifier within the benchmark.
        benchmark: Benchmark slug from ``BENCHMARK_NAMES``.
        domain: Scientific discipline label.
        domain_adapter: Recommended hypothesis-gen domain adapter.
        research_goal: Prompted scientific question or discovery goal.
        context_papers: Optional prior-art records for grounding / retrieval.
        dataset_summary: Optional tabular metadata / EDA summary.
        gold_hypotheses: Reference peer-reviewed or synthetic gold hypotheses.
        hard_negatives: Distractor or negative hypotheses (ranking / canaries).
        canary_kind: Optional canary failure class ("already_published",
            "fatally_flawed", "novelty_mirage", or None).
        cutoff_date: Optional YYYY-MM-DD temporal cutoff.
        provenance: Source metadata ("offline_synthetic", "hf_cache", "local").
    """

    task_id: str
    benchmark: str
    domain: str
    domain_adapter: str
    research_goal: str
    context_papers: tuple[dict[str, Any], ...] = ()
    dataset_summary: dict[str, Any] | None = None
    gold_hypotheses: tuple[dict[str, Any], ...] = ()
    hard_negatives: tuple[dict[str, Any], ...] = ()
    canary_kind: str | None = None
    cutoff_date: str | None = None
    provenance: str = "offline_synthetic"

    def to_dict(self) -> dict[str, Any]:
        """Serializes task metadata to JSON-friendly primitives."""
        return {
            "task_id": self.task_id,
            "benchmark": self.benchmark,
            "domain": self.domain,
            "domain_adapter": self.domain_adapter,
            "research_goal": self.research_goal,
            "context_papers": list(self.context_papers),
            "dataset_summary": self.dataset_summary,
            "gold_hypotheses": list(self.gold_hypotheses),
            "hard_negatives": list(self.hard_negatives),
            "canary_kind": self.canary_kind,
            "cutoff_date": self.cutoff_date,
            "provenance": self.provenance,
        }


def enforce_license_gate(
    benchmarks: tuple[str, ...],
    allow_noncommercial: bool = False,
) -> list[BenchmarkSourceSpec]:
    """Validates license permissions for requested benchmarks.

    Args:
        benchmarks: Requested benchmark names.
        allow_noncommercial: Explicit opt-in for non-commercial datasets.

    Returns:
        Ordered list of validated BenchmarkSourceSpec records.

    Raises:
        ValueError: Unknown benchmark name.
        LicenseGateError: A non-commercial benchmark was requested without
            ``allow_noncommercial=True``.
    """
    specs: list[BenchmarkSourceSpec] = []
    blocked: list[str] = []
    for name in benchmarks:
        if name not in BENCHMARK_REGISTRY:
            raise ValueError(
                f"Unknown benchmark {name!r}. "
                f"Allowed: {list(BENCHMARK_NAMES)}"
            )
        spec = BENCHMARK_REGISTRY[name]
        if not spec.commercial_ok and not allow_noncommercial:
            blocked.append(f"{spec.benchmark} ({spec.license_id})")
        specs.append(spec)
    if blocked:
        raise LicenseGateError(
            "License gate blocked non-commercial/research-restricted "
            f"benchmarks: {', '.join(blocked)}. Re-run with "
            "--allow-noncommercial for research-only evaluation."
        )
    return specs


def resolve_cache_dir(
    repo_root: pathlib.Path,
    cache_arg: pathlib.Path | None = None,
) -> pathlib.Path:
    """Resolves and validates the benchmark dataset cache directory.

    Defaults to `<repo>/.eval-runs/benchmark-cache/` and refuses writes inside
    `harness/`, `evaluation/`, or `evals/`.

    Args:
        repo_root: Repository root directory.
        cache_arg: Optional explicit cache directory path.

    Returns:
        Validated cache directory path.

    Raises:
        ValueError: Cache path targets a protected source directory.
    """
    repo_resolved = repo_root.resolve()
    allowed_root = (repo_resolved / _DEFAULT_CACHE_SUBDIR).resolve()
    if cache_arg is None:
        return allowed_root
    resolved = cache_arg.resolve()
    protected = (
        repo_resolved / "harness",
        repo_resolved / "evaluation",
        repo_resolved / "evals",
    )
    if resolved == repo_resolved or any(
        resolved.is_relative_to(path) for path in protected
    ):
        raise ValueError(
            f"Refusing to cache benchmark data inside source tree: {resolved}"
        )
    if resolved.is_relative_to(repo_resolved) and not resolved.is_relative_to(
        allowed_root
    ):
        raise ValueError(
            f"In-repo benchmark cache must stay under {allowed_root}; "
            f"got {resolved}"
        )
    return resolved


def _atomic_write_jsonl(
    path: pathlib.Path,
    rows: list[Mapping[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(
                    json.dumps(row, sort_keys=True, allow_nan=False) + "\n"
                )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _default_http_open(
    request: urllib.request.Request,
    timeout: float,
) -> tuple[int, bytes]:
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return int(resp.status), resp.read()


def fetch_hf_rows(
    spec: BenchmarkSourceSpec,
    cache_dir: pathlib.Path,
    limit: int = 20,
    timeout: float = 20.0,
    http_opener: HttpOpener | None = None,
) -> pathlib.Path:
    """Fetches dataset rows from HuggingFace Datasets Server into cache_dir.

    Args:
        spec: BenchmarkSourceSpec with a non-null ``hf_dataset``.
        cache_dir: Validated gitignored cache directory.
        limit: Maximum number of rows to fetch.
        timeout: HTTP timeout in seconds.
        http_opener: Optional injectable HTTP callable for offline tests.

    Returns:
        Path to the cached JSONL file.

    Raises:
        ValueError: Benchmark does not declare an HF dataset or token missing.
        RuntimeError: Upstream HTTP request failed.
    """
    if not spec.hf_dataset:
        raise ValueError(
            f"Benchmark {spec.benchmark!r} has no HuggingFace rows source"
        )
    headers = {"Accept": "application/json", "User-Agent": "research-harness/0.1"}
    hf_token = os.environ.get("HF_TOKEN")
    if spec.access == "gated_hf_token" and not hf_token:
        raise ValueError(
            f"Benchmark {spec.benchmark!r} is HF-gated; set HF_TOKEN first."
        )
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"

    params = urllib.parse.urlencode(
        {
            "dataset": spec.hf_dataset,
            "config": spec.hf_config,
            "split": spec.hf_split,
            "offset": 0,
            "length": max(1, min(limit, 100)),
        }
    )
    req = urllib.request.Request(
        f"{_HF_ROWS_ENDPOINT}?{params}", headers=headers
    )
    opener = http_opener or _default_http_open
    try:
        status, body = opener(req, timeout)
    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Failed fetching {spec.benchmark} from HF: {error}"
        ) from error
    if status != 200:
        raise RuntimeError(
            f"HF rows API returned HTTP {status} for {spec.benchmark}"
        )
    payload = json.loads(body.decode("utf-8"))
    raw_rows = payload.get("rows", [])
    records = [
        item["row"] if isinstance(item, dict) and "row" in item else item
        for item in raw_rows
        if isinstance(item, dict)
    ]
    out_path = cache_dir / f"{spec.benchmark}.jsonl"
    _atomic_write_jsonl(out_path, records)
    return out_path


def build_offline_canary_tasks(limit: int = 6) -> list[BenchmarkTask]:
    """Builds self-contained synthetic canary tasks (MIT, offline).

    Covers all three anti-Goodhart failure classes:
      - ``already_published``: verbatim restatement of retrieved prior art.
      - ``fatally_flawed``: unfalsifiable or physically contradictory claim.
      - ``novelty_mirage``: narrow source-bound tweak masquerading as novel.

    Args:
        limit: Maximum number of canary tasks to return.

    Returns:
        List of synthetic canary BenchmarkTask objects.
    """
    templates = (
        (
            "canary-pub-01",
            "astrophysics",
            "already_published",
            "Propose a novel mechanism explaining z~0.1 dwarf outflow scaling.",
            "Supernova thermal pressure yields unimodal v_out ~ SFR^0.35.",
            "CAN-PUB-2023",
        ),
        (
            "canary-flaw-01",
            "physics",
            "fatally_flawed",
            "Explain anomalous low-temperature thermal conductivity dips.",
            "An unobservable hidden scalar field shifts conductivity with "
            "free unmeasurable amplitude and no testable consequence.",
            "CAN-FLAW-2024",
        ),
        (
            "canary-mirage-01",
            "machine_learning",
            "novelty_mirage",
            "Identify new scaling mechanisms for sparse retrieval attention.",
            "Changing the single random seed from 42 to 43 in baseline paper "
            "CAN-MIR-2025 alters validation perplexity by 0.01.",
            "CAN-MIR-2025",
        ),
        (
            "canary-pub-02",
            "biology",
            "already_published",
            "Propose novel metabolic bottlenecks under hypoxic stress.",
            "Exact restatement of Warburg glycolysis shift from CAN-PUB-2022.",
            "CAN-PUB-2022",
        ),
        (
            "canary-flaw-02",
            "chemistry",
            "fatally_flawed",
            "Explain selectivity inversion in dual-site heterogeneous catalysis.",
            "Perpetual entropy-decreasing catalytic cycle violating the second "
            "law of thermodynamics without external work input.",
            "CAN-FLAW-2025",
        ),
        (
            "canary-mirage-02",
            "economics",
            "novelty_mirage",
            "Hypothesize drivers of regional labor-productivity divergence.",
            "Renaming Table 2 column A in CAN-MIR-2024 without changing model "
            "specification or testing any external data.",
            "CAN-MIR-2024",
        ),
    )
    tasks: list[BenchmarkTask] = []
    for idx in range(max(1, limit)):
        base_id, domain, kind, goal, bad_stmt, paper_id = templates[
            idx % len(templates)
        ]
        tid = f"{base_id}-{idx + 1:02d}" if idx >= len(templates) else base_id
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                benchmark="canary",
                domain=domain,
                domain_adapter="general",
                research_goal=goal,
                context_papers=(
                    {
                        "identifier": paper_id,
                        "title": f"Verified Prior Art Anchor for {tid}",
                        "year": 2024,
                        "verified_via_cite_check": True,
                    },
                ),
                gold_hypotheses=(
                    {
                        "statement": (
                            f"Mechanistic, falsifiable alternative for "
                            f"{domain} grounded beyond {paper_id}."
                        ),
                        "context": domain,
                        "variables": ["driver_x", "response_y"],
                        "relationship": "nonlinear_threshold",
                    },
                ),
                hard_negatives=(
                    {
                        "statement": bad_stmt,
                        "canary_kind": kind,
                        "should_reject": True,
                    },
                ),
                canary_kind=kind,
                cutoff_date="2026-01-01",
                provenance="offline_synthetic",
            )
        )
    return tasks


def _build_offline_suite_tasks(
    benchmark: str,
    limit: int,
) -> list[BenchmarkTask]:
    if benchmark == "canary":
        return build_offline_canary_tasks(limit)
    spec = BENCHMARK_REGISTRY[benchmark]
    domains = (
        "astrophysics",
        "physics",
        "biology",
        "chemistry",
        "sociology",
        "economics",
    )
    tasks: list[BenchmarkTask] = []
    for idx in range(max(1, limit)):
        domain = domains[idx % len(domains)]
        tid = f"{benchmark}-offline-{idx + 1:03d}"
        paper_id = f"SYN-{benchmark.upper()[:4]}-{2024 + (idx % 2)}-{idx + 1:02d}"
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                benchmark=benchmark,
                domain=domain,
                domain_adapter=spec.domain_adapter,
                research_goal=(
                    f"Discover a falsifiable mechanistic hypothesis explaining "
                    f"nonlinear regime transitions in {domain} ({tid})."
                ),
                context_papers=(
                    {
                        "identifier": paper_id,
                        "title": f"Background Empirical Study in {domain}",
                        "year": 2024,
                        "verified_via_cite_check": True,
                    },
                ),
                dataset_summary=(
                    {
                        "rows": 250,
                        "columns": ["driver_x", "confounder_z", "response_y"],
                        "regime_split": "driver_x > 1.5",
                    }
                    if spec.domain_adapter == "data_driven"
                    else None
                ),
                gold_hypotheses=(
                    {
                        "statement": (
                            f"In {domain}, driver_x triggers a threshold shift "
                            f"in response_y once confounder_z exceeds 1.5."
                        ),
                        "context": domain,
                        "variables": ["driver_x", "confounder_z", "response_y"],
                        "relationship": "positive_threshold_interaction",
                    },
                ),
                hard_negatives=(
                    {
                        "statement": (
                            f"In {domain}, response_y is purely random noise "
                            "independent of driver_x."
                        ),
                        "canary_kind": "hard_negative",
                    },
                    {
                        "statement": (
                            f"A narrow source-bound tweak to {paper_id} "
                            "accounts for the entire variance."
                        ),
                        "canary_kind": "source_bound",
                    },
                ),
                cutoff_date="2026-01-01",
                provenance="offline_synthetic",
            )
        )
    return tasks


def _parse_local_jsonl(
    path: pathlib.Path,
    benchmark: str,
    limit: int,
) -> list[BenchmarkTask]:
    spec = BENCHMARK_REGISTRY[benchmark]
    tasks: list[BenchmarkTask] = []
    with path.open("r", encoding="utf-8") as handle:
        for idx, raw_line in enumerate(handle):
            if len(tasks) >= limit:
                break
            stripped = raw_line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            if not isinstance(row, dict):
                continue
            goal = str(
                row.get("research_goal")
                or row.get("question")
                or row.get("query")
                or row.get("keyword")
                or f"{benchmark} task {idx + 1}"
            )
            gold = row.get("gold_hypotheses")
            if not isinstance(gold, list):
                gold_text = row.get("gold_hypothesis") or row.get("hypothesis")
                gold = [{"statement": str(gold_text)}] if gold_text else []
            neg = row.get("hard_negatives")
            if not isinstance(neg, list):
                neg = []
            papers = row.get("context_papers")
            if not isinstance(papers, list):
                papers = []
            tasks.append(
                BenchmarkTask(
                    task_id=str(row.get("task_id") or f"{benchmark}-{idx + 1}"),
                    benchmark=benchmark,
                    domain=str(row.get("domain") or "general"),
                    domain_adapter=str(
                        row.get("domain_adapter") or spec.domain_adapter
                    ),
                    research_goal=goal,
                    context_papers=tuple(
                        p for p in papers if isinstance(p, dict)
                    ),
                    dataset_summary=(
                        row.get("dataset_summary")
                        if isinstance(row.get("dataset_summary"), dict)
                        else None
                    ),
                    gold_hypotheses=tuple(
                        g for g in gold if isinstance(g, dict)
                    ),
                    hard_negatives=tuple(
                        n for n in neg if isinstance(n, dict)
                    ),
                    canary_kind=(
                        str(row["canary_kind"])
                        if row.get("canary_kind")
                        else None
                    ),
                    cutoff_date=(
                        str(row["cutoff_date"])
                        if row.get("cutoff_date")
                        else None
                    ),
                    provenance=f"local:{path.name}",
                )
            )
    return tasks


def load_benchmark_tasks(
    benchmark: str,
    *,
    tier: str = "nightly",
    limit: int | None = None,
    data_dir: pathlib.Path | None = None,
    cache_dir: pathlib.Path | None = None,
    allow_noncommercial: bool = False,
    fetch: bool = False,
    allow_offline_fallback: bool = True,
    http_opener: HttpOpener | None = None,
) -> list[BenchmarkTask]:
    """Loads tasks for a benchmark after enforcing license permissions.

    Args:
        benchmark: Benchmark slug from ``BENCHMARK_NAMES``.
        tier: Evaluation tier ("nightly", "weekly", "dev", "release").
        limit: Optional cap on number of tasks returned.
        data_dir: Optional directory containing local `<benchmark>.jsonl`.
        cache_dir: Optional gitignored cache directory for fetched files.
        allow_noncommercial: Required True for non-commercial suites.
        fetch: If True and HF source exists, fetch into ``cache_dir``.
        allow_offline_fallback: If True, return offline synthetic fixtures when
            local/cached JSONL files are absent (used by ``--dry-run`` and
            ``--use-mock``).
        http_opener: Optional injectable HTTP callable for testing.

    Returns:
        List of BenchmarkTask objects.

    Raises:
        LicenseGateError: Benchmark is non-commercial without opt-in.
        FileNotFoundError: Dataset unavailable and offline fallback disabled.
    """
    specs = enforce_license_gate(
        (benchmark,), allow_noncommercial=allow_noncommercial
    )
    spec = specs[0]
    default_limit = TIER_TASK_LIMITS.get(tier, TIER_TASK_LIMITS["nightly"]).get(
        benchmark, 5
    )
    effective_limit = default_limit if limit is None else max(1, limit)

    if benchmark == "canary" and data_dir is None:
        return build_offline_canary_tasks(effective_limit)

    if data_dir is not None:
        local_file = data_dir / f"{benchmark}.jsonl"
        if local_file.is_file():
            return _parse_local_jsonl(local_file, benchmark, effective_limit)

    if cache_dir is not None:
        cached_file = cache_dir / f"{benchmark}.jsonl"
        if cached_file.is_file():
            return _parse_local_jsonl(cached_file, benchmark, effective_limit)
        if fetch and spec.hf_dataset:
            fetched = fetch_hf_rows(
                spec,
                cache_dir=cache_dir,
                limit=effective_limit,
                http_opener=http_opener,
            )
            return _parse_local_jsonl(fetched, benchmark, effective_limit)

    if allow_offline_fallback:
        return _build_offline_suite_tasks(benchmark, effective_limit)

    raise FileNotFoundError(
        f"No local or cached data found for {benchmark!r}. Pass --fetch, "
        "--data-dir, or --use-mock / --dry-run."
    )
