"""Adapter bridging hypothesis_engine to ``shared.llm_backends``.

Supports ``host_native``, ``nested_cli``, and ``hybrid`` execution modes plus
multi-CLI mixed-backend ensembles with cross-family routing and tiered
fast/frontier effort allocation. Imports ``shared.llm_backends`` by ensuring
the repository root is on ``sys.path``; provides a minimal stdlib offline
fallback (supporting ``mock`` and CLI PATH discovery) if ``shared.llm_backends``
is not yet present in the checkout.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import concurrent.futures
import dataclasses
import importlib
import json
import pathlib
import shutil
import sys
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import exceptions
from hypothesis_engine import models

_CLI_BACKENDS: tuple[str, ...] = ("agy", "claude", "codex")


def ensure_repo_root_on_path() -> pathlib.Path:
    """Adds the repository root to ``sys.path`` if not already present."""
    repo_root = config.REPO_ROOT
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.append(root_str)
    return repo_root


def load_shared_llm_backends() -> Any | None:
    """Imports ``shared.llm_backends`` when available, else returns None."""
    ensure_repo_root_on_path()
    try:
        return importlib.import_module("shared.llm_backends")
    except ImportError:
        return None


def shared_llm_available() -> bool:
    """Returns True when ``shared.llm_backends`` is importable."""
    return load_shared_llm_backends() is not None


def canonical_family(backend: str | None, model: str | None = None) -> str:
    """Maps a backend + model identifier to its canonical model family."""
    shared = load_shared_llm_backends()
    if shared is not None and hasattr(shared, "canonical_family"):
        return str(shared.canonical_family(backend, model))

    model_l = (model or "").strip().lower()
    backend_l = (backend or "").strip().lower()
    if backend_l == "mock" or model_l.startswith("mock"):
        return "mock"
    for prefix, family in (
        ("claude", "anthropic"),
        ("anthropic", "anthropic"),
        ("gpt", "openai"),
        ("o1", "openai"),
        ("o3", "openai"),
        ("o4", "openai"),
        ("codex", "openai"),
        ("gemini", "google"),
        ("gemma", "google"),
        ("grok", "xai"),
        ("deepseek", "deepseek"),
        ("llama", "meta"),
        ("qwen", "qwen"),
        ("mistral", "mistral"),
    ):
        if prefix in model_l:
            return family
    if backend_l == "claude":
        return "anthropic"
    if backend_l == "codex":
        return "openai"
    if backend_l == "agy":
        return "google"
    return "unknown"


def discover_available_backends(
    *,
    backend: str | None = None,
    include_live: bool = False,
    probe_auth: bool = False,
) -> dict[str, Any]:
    """Discovers available CLI/HTTP/mock backends and their canonical families.

    Args:
      backend: Optional single backend filter (e.g., ``"claude"``).
      include_live: Whether to invoke live model discovery via
        ``shared.llm_backends`` (slow; invokes CLI/HTTP probes).
      probe_auth: Whether to run a single non-interactive ``BROWSER=false``
        pre-flight auth probe per backend.

    Returns:
      JSON-safe dictionary describing available backends, families, and auth.
    """
    shared = load_shared_llm_backends()
    requested = (
        [backend.strip().lower()]
        if backend is not None and backend.strip()
        else None
    )

    if shared is not None and (include_live or probe_auth):
        avail_map = shared.discover_backends(
            backends=requested,
            probe_auth=probe_auth,
        )
        backends_out: dict[str, dict[str, Any]] = {}
        available_cli: list[str] = []
        families: set[str] = set()
        auth_status: dict[str, str] = {}
        for name, info in avail_map.items():
            entry = info.to_dict() if hasattr(info, "to_dict") else dict(info)
            backends_out[name] = entry
            if name in _CLI_BACKENDS and entry.get("available"):
                available_cli.append(name)
            fam = str(entry.get("family") or canonical_family(name))
            if fam and fam != "unknown" and entry.get("available"):
                families.add(fam)
            auth_status[name] = str(entry.get("auth_status") or "unknown")
        return {
            "shared_llm_available": True,
            "backends": backends_out,
            "available_cli_backends": sorted(available_cli),
            "families": sorted(families),
            "auth_status": auth_status,
        }

    # Fast offline PATH discovery (no subprocess calls unless requested).
    targets = requested or ["agy", "claude", "codex", "openai", "mock"]
    backends_out = {}
    available_cli = []
    families = set()
    auth_status = {}
    for name in targets:
        if name in _CLI_BACKENDS:
            exe = shutil.which(name)
            avail = exe is not None
            if avail:
                available_cli.append(name)
            fam = canonical_family(name)
            if avail and fam != "unknown":
                families.add(fam)
            backends_out[name] = {
                "backend": name,
                "type": "cli",
                "available": avail,
                "executable": exe,
                "family": fam,
                "auth_status": "unchecked",
            }
            auth_status[name] = "unchecked"
        elif name in ("openai", "openai_compatible", "vllm", "ollama"):
            backends_out[name] = {
                "backend": name,
                "type": "http",
                "available": True,
                "executable": None,
                "family": canonical_family(name),
                "auth_status": "unchecked",
            }
            auth_status[name] = "unchecked"
        elif name == "mock":
            backends_out[name] = {
                "backend": "mock",
                "type": "mock",
                "available": True,
                "executable": None,
                "family": "mock",
                "auth_status": "ok",
            }
            families.add("mock")
            auth_status["mock"] = "ok"

    return {
        "shared_llm_available": shared is not None,
        "backends": backends_out,
        "available_cli_backends": sorted(available_cli),
        "families": sorted(families),
        "auth_status": auth_status,
    }


def _try_parse_json(text: str) -> Any | None:
    """Attempts to extract a JSON object or array from raw LLM text."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(stripped[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


@dataclasses.dataclass
class DispatchResult:
    """Normalized response for one executed stage packet."""

    packet_id: str
    stage: str
    role: str
    backend_name: str
    backend: str
    model: str
    family: str
    tier: str
    text: str
    parsed_json: Any | None = None
    usage: dict[str, Any] = dataclasses.field(default_factory=dict)
    latency_seconds: float = 0.0
    error: str | None = None
    cross_family: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary representation."""
        return dataclasses.asdict(self)


def normalize_roster(
    roster: Sequence[models.BackendRosterEntry | Mapping[str, Any]] | None,
    *,
    backend_override: str | None = None,
    model_override: str | None = None,
    effort_override: str | None = None,
    api_base_override: str | None = None,
    dry_run: bool = False,
) -> list[models.BackendRosterEntry]:
    """Resolves a normalized list of BackendRosterEntry specs for dispatch."""
    if dry_run or (backend_override and backend_override.lower() == "mock"):
        return [
            models.BackendRosterEntry(
                name="mock-frontier",
                backend="mock",
                model=model_override or "mock-frontier",
                effort=effort_override or "medium",
                family=canonical_family("mock", model_override),
                tier="frontier",
                weight=1.0,
            )
        ]

    if backend_override:
        fam = canonical_family(backend_override, model_override)
        return [
            models.BackendRosterEntry(
                name=backend_override,
                backend=backend_override.strip().lower(),
                model=model_override,
                effort=effort_override,
                family=fam,
                tier="frontier",
                weight=1.0,
                api_base=api_base_override,
            )
        ]

    entries: list[models.BackendRosterEntry] = []
    for item in roster or ():
        entry = (
            item
            if isinstance(item, models.BackendRosterEntry)
            else models.BackendRosterEntry.from_mapping(item)
        )
        if not entry.family or entry.family == "unknown":
            entry.family = canonical_family(entry.backend, entry.model)
        entries.append(entry)

    if not entries:
        entries.append(
            models.BackendRosterEntry(
                name="mock-default",
                backend="mock",
                model="mock-default",
                effort="medium",
                family="mock",
                tier="frontier",
                weight=1.0,
            )
        )
    return entries


def _select_entry_for_packet(
    entries: Sequence[models.BackendRosterEntry],
    *,
    tier: str,
    exclude_family: str | None,
    preferred_family: str | None,
    packet_index: int,
) -> tuple[models.BackendRosterEntry, bool]:
    """Selects a roster entry matching tier and cross-family constraints."""
    pool = [entry for entry in entries if entry.tier == tier] or list(entries)

    if preferred_family and preferred_family != "unknown":
        pref = [e for e in pool if e.family == preferred_family]
        if pref:
            chosen = pref[packet_index % len(pref)]
            is_cross = (
                exclude_family is not None
                and exclude_family != "unknown"
                and chosen.family != exclude_family
            )
            return chosen, is_cross

    if exclude_family and exclude_family != "unknown":
        disjoint = [e for e in pool if e.family != exclude_family]
        if not disjoint:
            disjoint = [e for e in entries if e.family != exclude_family]
        if disjoint:
            return disjoint[packet_index % len(disjoint)], True

    return pool[packet_index % len(pool)], False


def _default_mock_payload(packet: Mapping[str, Any]) -> str:
    """Generates a deterministic schema-valid offline mock JSON response."""
    stage = str(packet.get("stage") or "generation")
    packet_id = str(packet.get("packet_id") or "pkt-001")
    meta = packet.get("metadata") or {}

    if stage == "generation":
        mode = str(meta.get("generation_mode") or "literature_exploration")
        lens = meta.get("strategy_lens")
        return json.dumps(
            {
                "hypotheses": [
                    {
                        "title": f"Hypothesis from {mode} ({packet_id})",
                        "statement": (
                            f"Mechanistic hypothesis generated via {mode} "
                            f"(lens={lens or 'none'}) for {packet_id}."
                        ),
                        "mechanism": (
                            "Coupled causal mechanism linking domain variables "
                            "to observed residuals."
                        ),
                        "novelty_claim": (
                            "Integrates cross-domain perturbation predictions "
                            "not tested in prior baseline studies."
                        ),
                        "generation_mode": mode,
                        "strategy_lens": lens,
                        "sub_assumptions": [
                            {
                                "assumption_id": "A-1",
                                "text": "Primary coupling dominates noise.",
                                "load_bearing": True,
                                "status": "UNCHECKED",
                            }
                        ],
                        "falsification_tests": [
                            {
                                "test_id": "T-1",
                                "prediction": "Slope exceeds 2-sigma under shift.",
                                "falsifying_outcome": "Zero effect under intervention.",
                                "experimental_protocol": "Controlled holdout split.",
                                "measurable_metric": "Effect size delta",
                            }
                        ],
                        "citations": [],
                    }
                ]
            }
        )

    if stage == "reflection":
        hid = str(meta.get("hypothesis_id") or "H-001")
        return json.dumps(
            {
                "hypothesis_id": hid,
                "tier": str(meta.get("tier") or "deep_sub_assumption"),
                "verdict": "PASS",
                "novelty_grounded": True,
                "already_published_flag": False,
                "fatally_flawed_flag": False,
                "sub_assumption_results": [
                    {
                        "assumption_id": "A-1",
                        "status": "SUPPORTED",
                        "verification_note": "Consistent with grounding corpus.",
                    }
                ],
                "falsification_critique": "Falsification threshold is measurable.",
                "improvement_suggestions": [
                    "Quantify sensitivity to confounders."
                ],
                "summary": f"Reflection passed for {hid}.",
            }
        )

    if stage == "ranking":
        return json.dumps(
            {
                "match_id": str(meta.get("match_id") or packet_id),
                "pair_key": str(meta.get("pair_key") or ""),
                "hypothesis_a_id": str(meta.get("hypothesis_a_id") or "H-001"),
                "hypothesis_b_id": str(meta.get("hypothesis_b_id") or "H-002"),
                "winner": "A",
                "rationale": "Stronger falsifiability and grounding.",
                "criteria_scores": {
                    "novelty": {"A": 4, "B": 3},
                    "falsifiability": {"A": 5, "B": 3},
                },
            }
        )

    if stage == "evolution":
        operator = str(meta.get("operator") or "grounding_enhancement")
        parents = list(meta.get("parent_ids") or ())
        return json.dumps(
            {
                "hypotheses": [
                    {
                        "title": f"Evolved hypothesis via {operator} ({packet_id})",
                        "statement": (
                            f"Refined non-destructive hypothesis from "
                            f"{','.join(parents)} via {operator}."
                        ),
                        "mechanism": (
                            "Sharpened causal mechanism addressing reflection "
                            "and meta-review critiques."
                        ),
                        "novelty_claim": (
                            "Resolves parent assumptions while preserving "
                            "falsifiable quantitative predictions."
                        ),
                        "generation_mode": "evolution",
                        "operator": operator,
                        "parent_ids": parents,
                        "sub_assumptions": [
                            {
                                "assumption_id": "A-1",
                                "text": "Refined mechanism holds out-of-domain.",
                                "load_bearing": True,
                                "status": "UNCHECKED",
                            }
                        ],
                        "falsification_tests": [
                            {
                                "test_id": "T-1",
                                "prediction": "Out-of-sample residual drops >=15%.",
                                "falsifying_outcome": "Residual unchanged or worse.",
                                "experimental_protocol": "Cross-regime ablation.",
                                "measurable_metric": "Held-out MSE reduction",
                            }
                        ],
                        "citations": [],
                    }
                ]
            }
        )

    if stage == "meta_review":
        return json.dumps(
            {
                "recurring_strengths": ["Clear falsification metrics."],
                "recurring_weaknesses": ["Needs tighter confounder controls."],
                "missing_directions": ["Non-linear interaction regimes."],
                "generation_directives": [
                    "Explore under-represented clusters and boundary regimes."
                ],
                "reflection_directives": [
                    "Audit every load-bearing assumption against cutoff literature."
                ],
                "summary": "Meta-review feedback synthesized for next round.",
            }
        )

    if stage == "contrastive_experiments":
        return json.dumps(
            {
                "discriminating_experiments": [
                    {
                        "experiment_id": f"DE-{packet_id}",
                        "hypothesis_a_id": str(
                            meta.get("hypothesis_a_id") or "H-001"
                        ),
                        "hypothesis_b_id": str(
                            meta.get("hypothesis_b_id") or "H-002"
                        ),
                        "distinguishing_prediction_a": (
                            "Predicts monotonic increase under perturbation."
                        ),
                        "distinguishing_prediction_b": (
                            "Predicts saturation plateau under perturbation."
                        ),
                        "protocol": (
                            "Sweep control variable across extreme quartiles."
                        ),
                        "decision_rule": (
                            "Reject B if high-quartile slope > 2 * baseline SE."
                        ),
                    }
                ]
            }
        )

    return json.dumps({"summary": f"Completed {stage} ({packet_id})."})


def _run_one_shared_packet(
    shared: Any,
    router: Any,
    entries: Sequence[models.BackendRosterEntry],
    idx: int,
    pkt: Mapping[str, Any],
) -> DispatchResult:
    """Executes one stage packet against a shared ``EnsembleRouter``."""
    meta = pkt.get("metadata") or {}
    tier = str(pkt.get("compute_tier") or "frontier")
    exclude_fam = meta.get("exclude_family")
    pref_fam = meta.get("assigned_judge_family")
    req = shared.LLMRequest(
        prompt=str(pkt.get("user_prompt") or ""),
        system_prompt=str(pkt.get("system_prompt") or ""),
        json_schema=pkt.get("json_schema"),
        effort=pkt.get("effort"),
        metadata={"packet_id": pkt.get("packet_id"), **meta},
    )
    chosen_spec = None
    if pref_fam and pref_fam != "unknown":
        matching = [
            sp
            for sp in router.healthy_specs(tier=tier)
            if sp.resolved_family == pref_fam
        ]
        if matching:
            chosen_spec = matching[idx % len(matching)]
    try:
        resp = router.generate(
            req,
            spec=chosen_spec,
            tier=tier,
            exclude_family=exclude_fam,
            allow_same_family_fallback=True,
        )
        fam = str(
            getattr(resp, "family", None)
            or canonical_family(resp.backend, resp.model)
        )
        parsed = (
            resp.parsed_json
            if resp.parsed_json is not None
            else _try_parse_json(resp.text)
        )
        return DispatchResult(
            packet_id=str(pkt.get("packet_id") or f"pkt-{idx + 1}"),
            stage=str(pkt.get("stage") or ""),
            role=str(pkt.get("role") or ""),
            backend_name=str(resp.backend or "shared"),
            backend=str(resp.backend or ""),
            model=str(resp.model or ""),
            family=fam,
            tier=tier,
            text=str(resp.text or ""),
            parsed_json=parsed,
            usage=dict(resp.usage or {}),
            latency_seconds=float(resp.latency_seconds or 0.0),
            cross_family=bool(
                exclude_fam
                and exclude_fam != "unknown"
                and fam != exclude_fam
            ),
        )
    except Exception as exc:  # noqa: BLE001
        return DispatchResult(
            packet_id=str(pkt.get("packet_id") or f"pkt-{idx + 1}"),
            stage=str(pkt.get("stage") or ""),
            role=str(pkt.get("role") or ""),
            backend_name=entries[0].name,
            backend=entries[0].backend,
            model=entries[0].model or "",
            family=entries[0].family,
            tier=tier,
            text="",
            error=str(exc),
        )


def _execute_via_shared_router(
    shared: Any,
    packets: Sequence[Mapping[str, Any]],
    entries: Sequence[models.BackendRosterEntry],
    *,
    max_workers: int,
    mock_responses: Sequence[str] | None,
) -> tuple[list[DispatchResult], list[dict[str, Any]]]:
    """Executes stage packets through ``shared.llm_backends.EnsembleRouter``."""
    specs = []
    for entry in entries:
        spec_kwargs: dict[str, Any] = {
            "backend": entry.backend,
            "model": entry.model,
            "effort": entry.effort,
            "weight": entry.weight,
            "tier": entry.tier,
            "name": entry.name,
            "api_base": entry.api_base,
            "family": entry.family,
        }
        if entry.backend == "mock" and mock_responses:
            spec_kwargs["mock_responses"] = tuple(mock_responses)
        specs.append(shared.BackendSpec(**spec_kwargs))

    breaker = shared.AuthCircuitBreaker()
    router = shared.EnsembleRouter(specs, circuit_breaker=breaker)

    workers = max(1, min(int(max_workers), len(packets)))
    if workers == 1:
        results = [
            _run_one_shared_packet(shared, router, entries, idx, pkt)
            for idx, pkt in enumerate(packets)
        ]
    else:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers
        ) as executor:
            futures = [
                executor.submit(
                    _run_one_shared_packet, shared, router, entries, idx, pkt
                )
                for idx, pkt in enumerate(packets)
            ]
            results = [future.result() for future in futures]

    tripped = [
        {
            "backend": name,
            "kind": getattr(rec, "kind", "unknown"),
            "reason": getattr(rec, "reason", ""),
        }
        for name, rec in breaker.tripped_backends().items()
    ]
    return results, tripped


def execute_stage_packets(
    packets: Sequence[Mapping[str, Any]],
    roster: Sequence[models.BackendRosterEntry],
    *,
    max_workers: int = 4,
    mock_responses: Sequence[str] | None = None,
) -> tuple[list[DispatchResult], list[dict[str, Any]]]:
    """Executes prepared stage packets using ``shared.llm_backends`` or mock.

    Args:
      packets: Immutable stage packets produced by ``prepare_stage_packets``.
      roster: Normalized :class:`models.BackendRosterEntry` roster.
      max_workers: Maximum concurrent worker threads.
      mock_responses: Optional scripted JSON responses for ``mock`` backends.

    Returns:
      Tuple ``(dispatch_results, circuit_breaker_events)``.
    """
    if not packets:
        return [], []

    all_mock = all(entry.backend == "mock" for entry in roster)
    shared = load_shared_llm_backends()
    if shared is not None and not all_mock:
        return _execute_via_shared_router(
            shared,
            packets,
            roster,
            max_workers=max_workers,
            mock_responses=mock_responses,
        )

    if not all_mock and shared is None:
        raise exceptions.BackendError(
            "shared.llm_backends is required for non-mock backend execution.",
            details={"backends": [entry.backend for entry in roster]},
        )

    # Deterministic offline mock execution honoring cross-family & tier routing.
    results: list[DispatchResult] = []
    for idx, pkt in enumerate(packets):
        meta = pkt.get("metadata") or {}
        tier = str(pkt.get("compute_tier") or "frontier")
        exclude_fam = meta.get("exclude_family")
        pref_fam = meta.get("assigned_judge_family")
        entry, is_cross = _select_entry_for_packet(
            roster,
            tier=tier,
            exclude_family=exclude_fam,
            preferred_family=pref_fam,
            packet_index=idx,
        )
        if mock_responses:
            text = str(mock_responses[idx % len(mock_responses)])
        else:
            text = _default_mock_payload(pkt)
        parsed = _try_parse_json(text)
        results.append(
            DispatchResult(
                packet_id=str(pkt.get("packet_id") or f"pkt-{idx + 1}"),
                stage=str(pkt.get("stage") or ""),
                role=str(pkt.get("role") or ""),
                backend_name=entry.name,
                backend=entry.backend,
                model=entry.model or entry.name,
                family=entry.family,
                tier=tier,
                text=text,
                parsed_json=parsed,
                usage={"prompt_tokens": 0, "completion_tokens": 0},
                latency_seconds=0.0,
                cross_family=is_cross,
            )
        )
    return results, []
