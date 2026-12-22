"""Core typed data models for the harness-update pipeline."""

from __future__ import annotations

from collections.abc import Mapping
import dataclasses
import pathlib
from typing import Any


def to_jsonable(value: Any) -> Any:
    """Recursively converts dataclasses and paths into JSON-safe objects."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: to_jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, pathlib.Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, set):
        return sorted(to_jsonable(item) for item in value)
    return value


@dataclasses.dataclass
class WorkspaceEntry:
    """One allowlisted workspace recorded in ``workspaces.json``."""

    path: str
    name: str
    role: str = "project"
    source: str = "cli"
    added_at: str = ""
    enabled: bool = True
    extra: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Returns a schema-valid JSON dictionary preserving extra keys."""
        payload = dict(self.extra)
        payload.update(
            {
                "path": self.path,
                "name": self.name,
                "role": self.role,
                "source": self.source,
                "added_at": self.added_at,
                "enabled": self.enabled,
            }
        )
        return payload

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> WorkspaceEntry:
        """Builds a WorkspaceEntry from a JSON object."""
        known = {"path", "name", "role", "source", "added_at", "enabled"}
        extra = {str(k): v for k, v in raw.items() if k not in known}
        raw_path = str(raw.get("path") or "")
        default_name = pathlib.Path(raw_path).name if raw_path else "workspace"
        return cls(
            path=raw_path,
            name=str(raw.get("name") or default_name),
            role=str(raw.get("role") or "project"),
            source=str(raw.get("source") or "cli"),
            added_at=str(raw.get("added_at") or ""),
            enabled=bool(raw.get("enabled", True)),
            extra=extra,
        )


@dataclasses.dataclass
class ScorableEvaluator:
    """One deterministic evaluator declared in ``maintenance.json``."""

    evaluator_id: str
    target_files: list[str]
    command: list[str]
    metric: str = "score"
    direction: str = "maximize"
    timeout_s: int = 30
    max_iterations: int = 8

    def to_dict(self) -> dict[str, Any]:
        """Returns a schema-valid dictionary using canonical key names."""
        return {
            "id": self.evaluator_id,
            "target_files": list(self.target_files),
            "command": list(self.command),
            "metric": self.metric,
            "direction": self.direction,
            "timeout_s": self.timeout_s,
            "max_iterations": self.max_iterations,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> ScorableEvaluator:
        """Deserializes one scorable evaluator entry."""
        eval_id = str(raw.get("id") or raw.get("evaluator_id") or "eval")
        return cls(
            evaluator_id=eval_id,
            target_files=[str(p) for p in (raw.get("target_files") or ())],
            command=[str(arg) for arg in (raw.get("command") or ())],
            metric=str(raw.get("metric") or "score"),
            direction=str(raw.get("direction") or "maximize"),
            timeout_s=int(raw.get("timeout_s", 30)),
            max_iterations=int(raw.get("max_iterations", 8)),
        )


@dataclasses.dataclass
class MaintenanceContract:
    """Optional declarative per-skill contract from ``maintenance.json``."""

    schema_version: str = "1.0.0"
    skill: str = ""
    owned_external_stores: list[str] = dataclasses.field(default_factory=list)
    status_cmd: list[str] | None = None
    test_python_env: str | None = None
    scorable_evaluators: list[ScorableEvaluator] = dataclasses.field(
        default_factory=list
    )

    def to_dict(self) -> dict[str, Any]:
        """Returns a schema-valid dictionary."""
        return {
            "schema_version": self.schema_version,
            "skill": self.skill,
            "owned_external_stores": list(self.owned_external_stores),
            "status_cmd": (
                list(self.status_cmd) if self.status_cmd is not None else None
            ),
            "test_python_env": self.test_python_env,
            "scorable_evaluators": [
                item.to_dict() for item in self.scorable_evaluators
            ],
        }

    @classmethod
    def from_mapping(
        cls, raw: Mapping[str, Any], *, default_skill: str = ""
    ) -> MaintenanceContract:
        """Deserializes a MaintenanceContract from JSON."""
        raw_cmd = raw.get("status_cmd")
        status_cmd = (
            [str(part) for part in raw_cmd]
            if isinstance(raw_cmd, list)
            else None
        )
        raw_env = raw.get("test_python_env")
        evaluators = [
            ScorableEvaluator.from_mapping(item)
            for item in (raw.get("scorable_evaluators") or ())
            if isinstance(item, Mapping)
        ]
        return cls(
            schema_version=str(raw.get("schema_version") or "1.0.0"),
            skill=str(raw.get("skill") or default_skill),
            owned_external_stores=[
                str(p) for p in (raw.get("owned_external_stores") or ())
            ],
            status_cmd=status_cmd,
            test_python_env=str(raw_env) if raw_env else None,
            scorable_evaluators=evaluators,
        )


@dataclasses.dataclass
class DiscoveredTarget:
    """Runtime-discovered skill or repository maintenance surface."""

    name: str
    kind: str
    path: str
    has_evals: bool = False
    has_tests: bool = False
    has_mcp: bool = False
    has_scripts: bool = False
    has_references: bool = False
    skill_md_lines: int = 0
    contract: MaintenanceContract | None = None

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary representation."""
        return {
            "name": self.name,
            "kind": self.kind,
            "path": self.path,
            "has_evals": self.has_evals,
            "has_tests": self.has_tests,
            "has_mcp": self.has_mcp,
            "has_scripts": self.has_scripts,
            "has_references": self.has_references,
            "skill_md_lines": self.skill_md_lines,
            "contract": (
                self.contract.to_dict() if self.contract is not None else None
            ),
        }


@dataclasses.dataclass
class SignalRecord:
    """One redacted Stage 1 maintenance signal."""

    signal_id: str
    timestamp: str
    source: str
    harness: str
    workspace: str
    target_type: str
    target: str
    attribution_rule: str
    severity: str
    summary: str
    evidence: str = ""
    session_id: str = ""
    runner_exit: dict[str, Any] | None = None
    flags: list[str] = dataclasses.field(default_factory=list)
    schema_version: str = "1.0.0"

    def to_dict(self) -> dict[str, Any]:
        """Returns a schema-valid JSON dictionary."""
        return {
            "schema_version": self.schema_version,
            "signal_id": self.signal_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "harness": self.harness,
            "workspace": self.workspace,
            "target_type": self.target_type,
            "target": self.target,
            "attribution_rule": self.attribution_rule,
            "severity": self.severity,
            "summary": self.summary,
            "evidence": self.evidence,
            "session_id": self.session_id,
            "runner_exit": self.runner_exit,
            "flags": list(self.flags),
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> SignalRecord:
        """Deserializes a SignalRecord from JSON."""
        raw_exit = raw.get("runner_exit")
        return cls(
            schema_version=str(raw.get("schema_version") or "1.0.0"),
            signal_id=str(raw.get("signal_id") or ""),
            timestamp=str(raw.get("timestamp") or ""),
            source=str(raw.get("source") or "log"),
            harness=str(raw.get("harness") or "unknown"),
            workspace=str(raw.get("workspace") or ""),
            target_type=str(raw.get("target_type") or "unknown"),
            target=str(raw.get("target") or "unknown"),
            attribution_rule=str(raw.get("attribution_rule") or "unattributed"),
            severity=str(raw.get("severity") or "info"),
            summary=str(raw.get("summary") or ""),
            evidence=str(raw.get("evidence") or ""),
            session_id=str(raw.get("session_id") or ""),
            runner_exit=dict(raw_exit)
            if isinstance(raw_exit, Mapping)
            else None,
            flags=[str(f) for f in (raw.get("flags") or ())],
        )


@dataclasses.dataclass
class DiagnosisItem:
    """One clustered Stage 2 defect diagnosis."""

    diagnosis_id: str
    targets: list[str]
    defect_class: str
    patch_mode: str
    causality: str
    decision: str
    rationale: str
    signal_ids: list[str] = dataclasses.field(default_factory=list)
    sensitive_files: list[str] = dataclasses.field(default_factory=list)
    rejected_match: bool = False
    context_dir: str = ""
    evidence_nonce: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary representation."""
        return dataclasses.asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> DiagnosisItem:
        """Deserializes a DiagnosisItem from JSON."""
        return cls(
            diagnosis_id=str(raw.get("diagnosis_id") or ""),
            targets=[str(t) for t in (raw.get("targets") or ())],
            defect_class=str(raw.get("defect_class") or "noise/artifact"),
            patch_mode=str(raw.get("patch_mode") or "Steering"),
            causality=str(raw.get("causality") or "STOCHASTIC"),
            decision=str(raw.get("decision") or "KEEP_BASE"),
            rationale=str(raw.get("rationale") or ""),
            signal_ids=[str(s) for s in (raw.get("signal_ids") or ())],
            sensitive_files=[
                str(p) for p in (raw.get("sensitive_files") or ())
            ],
            rejected_match=bool(raw.get("rejected_match", False)),
            context_dir=str(raw.get("context_dir") or ""),
            evidence_nonce=str(raw.get("evidence_nonce") or ""),
        )


@dataclasses.dataclass
class BackendRosterEntry:
    """Normalized backend specification for multi-CLI / mock routing."""

    name: str
    backend: str
    model: str | None = None
    effort: str | None = None
    family: str = "unknown"
    tier: str = "frontier"
    weight: float = 1.0
    api_base: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> BackendRosterEntry:
        """Constructs a BackendRosterEntry from a mapping."""
        backend = str(raw.get("backend") or "mock").strip().lower()
        name = str(raw.get("name") or backend).strip()
        model = raw.get("model")
        effort = raw.get("effort")
        api_base = raw.get("api_base")
        return cls(
            name=name,
            backend=backend,
            model=str(model) if model else None,
            effort=str(effort) if effort else None,
            family=str(raw.get("family") or "unknown").strip().lower(),
            tier=str(raw.get("tier") or "frontier").strip().lower(),
            weight=float(raw.get("weight", 1.0)),
            api_base=str(api_base) if api_base else None,
        )


@dataclasses.dataclass
class UpdatePacket:
    """Immutable stage packet passed to host-native or nested-CLI proposers."""

    packet_id: str
    stage: str
    role: str
    target_mode: str
    targets: list[str]
    patch_mode: str
    proposer_arm: str
    system_prompt: str
    user_prompt: str
    compute_tier: str = "frontier"
    effort: str | None = "high"
    json_schema: dict[str, Any] | None = None
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class EvoDAGNode:
    """One content-addressed candidate lineage node."""

    node_id: str
    parent_id: str
    created_at: str
    targets: list[str]
    branch: str
    worktree_path: str
    tree_hash: str
    proposer_arm: str
    patch_mode: str
    changed_files: list[str] = dataclasses.field(default_factory=list)
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class LineBudgetCheck:
    """Result of grandfathered SKILL.md and references/ line budget checks."""

    ok: bool
    skill: str
    skill_md_before: int
    skill_md_after: int
    skill_md_limit: int
    reference_file_lines: dict[str, int] = dataclasses.field(
        default_factory=dict
    )
    reference_total_lines: int = 0
    reference_file_limit: int = 400
    reference_total_limit: int = 2000
    violations: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class BreakerReport:
    """Result of Stage 4b Cross-Model Adversarial Breaker verification."""

    status: str
    patcher_family: str
    breaker_family: str
    cross_family_enforced: bool
    repair_cycles: int = 0
    repro_command: str = ""
    repro_test_code: str = ""
    contract_proof: str = ""
    graduated_tests: list[str] = dataclasses.field(default_factory=list)
    adjudication: dict[str, Any] | None = None
    findings: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class HumanRuling:
    """Recorded Mode A human promotion ruling."""

    status: str = "pending"
    ruling: str | None = None
    note: str = ""
    decided_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


@dataclasses.dataclass
class ProposalRecord:
    """Complete Stage 1-4b maintenance proposal exported to JSON & Markdown."""

    proposal_id: str
    created_at: str
    target_mode: str
    targets: list[str]
    defect_class: str
    patch_mode: str
    proposer_arm: str
    decision: str
    governance_mode: str = "mode_b_staged_mode_a_promote"
    requires_human_approval: bool = True
    self_update: bool = False
    recursion_depth: int = 0
    worktree_branch: str = ""
    evodag_node_id: str = ""
    parent_node_id: str = ""
    changed_files: list[str] = dataclasses.field(default_factory=list)
    added_regression_tests: list[str] = dataclasses.field(default_factory=list)
    line_budget_report: dict[str, Any] = dataclasses.field(default_factory=dict)
    tier1_verification: dict[str, Any] = dataclasses.field(default_factory=dict)
    tier2_replay: dict[str, Any] = dataclasses.field(default_factory=dict)
    stage4b_breaker: dict[str, Any] = dataclasses.field(default_factory=dict)
    tier3_reflection: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {"verdict": "NO_ENTRY", "notes": ""}
    )
    redaction_audit: dict[str, Any] = dataclasses.field(
        default_factory=lambda: {
            "redactions_applied": 0,
            "forbidden_leak_hits": 0,
        }
    )
    human_ruling: HumanRuling = dataclasses.field(default_factory=HumanRuling)
    schema_version: str = "1.0.0"

    def to_dict(self) -> dict[str, Any]:
        """Returns a schema-valid JSON dictionary."""
        return to_jsonable(self)
