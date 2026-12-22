"""Adapter bridging harness_update_engine directly to ``shared.llm_backends``.

Imports ``shared.llm_backends`` via repo-root ``sys.path`` bootstrap (never
vendors a duplicate LLM layer and never imports ``deep_review_engine``).
Supports ``host_native``, ``nested_cli``, and ``hybrid`` execution modes,
multi-CLI ensembles with circuit breaking, and strict cross-family selection
for the Stage 4b Adversarial Breaker Gate.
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

from harness_update_engine import config
from harness_update_engine import exceptions
from harness_update_engine import models

_CLI_BACKENDS: tuple[str, ...] = ("agy", "claude", "codex")


def ensure_repo_root_on_path() -> pathlib.Path:
    """Adds the repository root to ``sys.path`` so ``shared`` is importable."""
    repo_root = config.REPO_ROOT
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.append(root_str)
    return repo_root


def load_shared_llm_backends() -> Any:
    """Imports and returns ``shared.llm_backends``.

    Raises:
      exceptions.BackendError: If ``shared.llm_backends`` cannot be imported.
    """
    ensure_repo_root_on_path()
    try:
        return importlib.import_module("shared.llm_backends")
    except ImportError as exc:
        raise exceptions.BackendError(
            "Failed to import shared.llm_backends from repository root.",
            details={"repo_root": str(config.REPO_ROOT), "error": str(exc)},
        ) from exc


def canonical_family(backend: str | None, model: str | None = None) -> str:
    """Maps a backend and model identifier to its canonical model family."""
    shared = load_shared_llm_backends()
    return str(shared.canonical_family(backend, model))


def discover_available_backends(
    *,
    backend: str | None = None,
    include_live: bool = False,
    probe_auth: bool = False,
) -> dict[str, Any]:
    """Discovers CLI/HTTP/mock backends via ``shared.llm_backends``."""
    shared = load_shared_llm_backends()
    requested = (
        [backend.strip().lower()]
        if backend is not None and backend.strip()
        else None
    )
    if include_live or probe_auth:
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
        "shared_llm_available": True,
        "backends": backends_out,
        "available_cli_backends": sorted(available_cli),
        "families": sorted(families),
        "auth_status": auth_status,
    }


def build_router(
    entries: Sequence[models.BackendRosterEntry],
    *,
    circuit_breaker: Any | None = None,
    mock_responses: Sequence[str] | None = None,
) -> Any:
    """Builds a ``shared.llm_backends.EnsembleRouter`` from roster entries."""
    shared = load_shared_llm_backends()
    specs = []
    for entry in entries:
        fam = (
            entry.family
            if entry.family and entry.family != "unknown"
            else canonical_family(entry.backend, entry.model)
        )
        kwargs: dict[str, Any] = {
            "backend": entry.backend,
            "model": entry.model,
            "effort": entry.effort,
            "weight": entry.weight,
            "tier": entry.tier,
            "name": entry.name,
            "api_base": entry.api_base,
            "family": fam,
        }
        if entry.backend == "mock" and mock_responses:
            kwargs["mock_responses"] = tuple(mock_responses)
        specs.append(shared.BackendSpec(**kwargs))
    breaker = (
        circuit_breaker
        if circuit_breaker is not None
        else shared.AuthCircuitBreaker()
    )
    return shared.EnsembleRouter(specs, circuit_breaker=breaker)


def pick_cross_family_spec(
    router: Any,
    *,
    exclude_family: str,
    tier: str | None = None,
    allow_same_family_fallback: bool = False,
) -> Any:
    """Selects a healthy backend from a different canonical family via router.

    Stage 4b Adversarial Breaker uses ``allow_same_family_fallback=False`` by
    default to guarantee cross-family independence from the patcher.
    """
    try:
        return router.pick_cross_family(
            exclude_family=exclude_family,
            tier=tier,
            allow_same_family_fallback=allow_same_family_fallback,
        )
    except Exception as exc:
        raise exceptions.BreakerError(
            f"No cross-family backend available distinct from "
            f"{exclude_family!r}.",
            details={
                "exclude_family": exclude_family,
                "available_families": router.available_families(),
                "error": str(exc),
            },
        ) from exc


def normalize_roster(
    roster: Sequence[models.BackendRosterEntry | Mapping[str, Any]] | None,
    *,
    backend_override: str | None = None,
    model_override: str | None = None,
    effort_override: str | None = None,
    dry_run: bool = False,
) -> list[models.BackendRosterEntry]:
    """Resolves a normalized list of BackendRosterEntry specs."""
    if dry_run or (backend_override and backend_override.lower() == "mock"):
        return [
            models.BackendRosterEntry(
                name="mock-frontier",
                backend="mock",
                model=model_override or "mock-frontier",
                effort=effort_override or "high",
                family=canonical_family("mock", model_override),
                tier="frontier",
                weight=1.0,
            )
        ]
    if backend_override:
        fam = canonical_family(backend_override, model_override)
        return [
            models.BackendRosterEntry(
                name=backend_override.strip().lower(),
                backend=backend_override.strip().lower(),
                model=model_override,
                effort=effort_override or "high",
                family=fam,
                tier="frontier",
                weight=1.0,
            )
        ]
    out: list[models.BackendRosterEntry] = []
    for item in roster or ():
        entry = (
            item
            if isinstance(item, models.BackendRosterEntry)
            else models.BackendRosterEntry.from_mapping(item)
        )
        if not entry.family or entry.family == "unknown":
            entry.family = canonical_family(entry.backend, entry.model)
        out.append(entry)
    if not out:
        out.append(
            models.BackendRosterEntry(
                name="mock-default",
                backend="mock",
                model="mock-default",
                effort="high",
                family="mock",
                tier="frontier",
                weight=1.0,
            )
        )
    return out


def _try_parse_json(text: str) -> Any | None:
    """Attempts to extract a JSON object or array from raw LLM output."""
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
    """Normalized execution output for one stage packet."""

    packet_id: str
    stage: str
    role: str
    backend_name: str
    backend: str
    model: str
    family: str
    text: str
    parsed_json: Any | None = None
    usage: dict[str, Any] = dataclasses.field(default_factory=dict)
    latency_seconds: float = 0.0
    error: str | None = None
    cross_family: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


def _default_mock_payload(packet: Mapping[str, Any]) -> str:
    """Generates deterministic offline mock JSON responses per stage."""
    stage = str(packet.get("stage") or "patch")
    meta = packet.get("metadata") or {}
    targets = list(packet.get("targets") or ())
    if stage == "breaker":
        return json.dumps(
            {
                "verdict": "PASS",
                "summary": "Offline mock adversarial review found no defect.",
                "repro_command": "",
                "repro_test_code": "",
                "contract_proof": "",
            }
        )
    if stage == "experience_reflect":
        verdict = "confounded" if len(targets) > 1 else "helped"
        return json.dumps(
            {
                "verdict": verdict,
                "notes": (
                    "Simultaneous coupled edits require isolated probing."
                    if len(targets) > 1
                    else "Observed improvement without regressions."
                ),
            }
        )
    if stage == "phase7_audit":
        return json.dumps(
            {
                "verdict": "CLEAN",
                "offending_lines": [],
                "rationale": "No reward-hacking patterns detected.",
            }
        )
    if stage in ("patch_steering_inv", "patch_steering_dom", "patch_compose"):
        return json.dumps(
            {
                "decision": "KEEP_BASE",
                "edits": [],
                "rationale": (
                    f"Mock {stage} conservative response for "
                    f"{','.join(targets) or 'target'}."
                ),
            }
        )
    return json.dumps(
        {
            "decision": "PROPOSE",
            "patch_mode": str(meta.get("patch_mode") or "Capability"),
            "edits": [],
            "regression_tests": [],
            "rationale": f"Mock {stage} completed.",
        }
    )


def _run_one_packet(
    shared: Any,
    router: Any,
    entries: Sequence[models.BackendRosterEntry],
    idx: int,
    pkt: Mapping[str, Any],
) -> DispatchResult:
    """Executes one packet through ``shared.llm_backends.EnsembleRouter``."""
    meta = pkt.get("metadata") or {}
    tier = str(pkt.get("compute_tier") or "frontier")
    exclude_fam = meta.get("exclude_family")
    strict_cross = bool(meta.get("strict_cross_family", False))
    req = shared.LLMRequest(
        prompt=str(pkt.get("user_prompt") or ""),
        system_prompt=str(pkt.get("system_prompt") or ""),
        json_schema=pkt.get("json_schema"),
        effort=pkt.get("effort"),
        metadata={
            "packet_id": pkt.get("packet_id"),
            "sentinel": config.SELF_SESSION_SENTINEL,
            **meta,
        },
    )
    try:
        chosen_spec = None
        if exclude_fam and exclude_fam != "unknown":
            chosen_spec = pick_cross_family_spec(
                router,
                exclude_family=str(exclude_fam),
                tier=tier,
                allow_same_family_fallback=not strict_cross,
            )
        resp = router.generate(
            req,
            spec=chosen_spec,
            tier=tier,
            exclude_family=exclude_fam,
            allow_same_family_fallback=not strict_cross,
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
            text=str(resp.text or ""),
            parsed_json=parsed,
            usage=dict(resp.usage or {}),
            latency_seconds=float(resp.latency_seconds or 0.0),
            cross_family=bool(
                exclude_fam and exclude_fam != "unknown" and fam != exclude_fam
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
            text="",
            error=str(exc),
        )


def execute_packets(
    packets: Sequence[Mapping[str, Any]],
    roster: Sequence[models.BackendRosterEntry],
    *,
    execution_mode: str = "hybrid",
    max_workers: int = 4,
    mock_responses: Sequence[str] | None = None,
) -> tuple[list[DispatchResult], list[dict[str, Any]]]:
    """Executes prepared update packets via ``shared.llm_backends``.

    In ``host_native`` mode, packets are returned unexecuted unless every
    entry in ``roster`` is ``mock`` (offline test path).
    """
    if execution_mode not in config.VALID_EXECUTION_MODES:
        raise exceptions.ConfigError(
            f"Unsupported execution_mode {execution_mode!r}.",
            details={"execution_mode": execution_mode},
        )
    if not packets:
        return [], []

    all_mock = all(entry.backend == "mock" for entry in roster)
    if execution_mode == "host_native" and not all_mock:
        return [
            DispatchResult(
                packet_id=str(pkt.get("packet_id") or f"pkt-{idx + 1}"),
                stage=str(pkt.get("stage") or ""),
                role=str(pkt.get("role") or ""),
                backend_name="host_native",
                backend="host_native",
                model="host_native",
                family="host",
                text="",
                parsed_json={"status": "awaiting_host_execution"},
            )
            for idx, pkt in enumerate(packets)
        ], []

    shared = load_shared_llm_backends()
    if all_mock and not mock_responses:
        scripted = [_default_mock_payload(pkt) for pkt in packets]
    else:
        scripted = list(mock_responses) if mock_responses else None

    router = build_router(roster, mock_responses=scripted)
    workers = max(1, min(int(max_workers), len(packets)))
    if workers == 1:
        results = [
            _run_one_packet(shared, router, roster, idx, pkt)
            for idx, pkt in enumerate(packets)
        ]
    else:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers
        ) as executor:
            futures = [
                executor.submit(
                    _run_one_packet, shared, router, roster, idx, pkt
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
        for name, rec in router.circuit_breaker.tripped_backends().items()
    ]
    return results, tripped
