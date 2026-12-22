"""Typed dataclasses and schema validation for hypothesis-gen artifacts.

All models are Python 3.10+ compatible and serialize deterministically to
JSON-safe structures matching the versioned schemas under
``harness/hypothesis-gen/assets/schemas/``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import datetime
import pathlib
import re
from typing import Any, Literal

from hypothesis_engine import config
from hypothesis_engine import exceptions

HypothesisStatus = Literal[
    "ACTIVE",
    "PRUNED",
    "NEAR_DUPLICATE",
    "CANARY_REJECTED",
]
ReflectionVerdict = Literal["PASS", "REVISE", "REJECT"]
MatchWinner = Literal["A", "B", "TIE"]

VALID_HYPOTHESIS_STATUSES: tuple[str, ...] = (
    "ACTIVE",
    "PRUNED",
    "NEAR_DUPLICATE",
    "CANARY_REJECTED",
)
VALID_REFLECTION_VERDICTS: tuple[str, ...] = ("PASS", "REVISE", "REJECT")
VALID_MATCH_WINNERS: tuple[str, ...] = ("A", "B", "TIE")
VALID_ASSUMPTION_STATUSES: tuple[str, ...] = (
    "UNCHECKED",
    "SUPPORTED",
    "CONTESTED",
    "REFUTED",
)
_CUTOFF_RE = re.compile(r"^\d{4}(?:-\d{2}-\d{2})?$")


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format."""
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def to_jsonable(value: Any) -> Any:
    """Recursively converts dataclasses, paths, and containers to JSON values.

    Args:
      value: Arbitrary Python object to normalize.

    Returns:
      JSON-serializable value composed of dicts, lists, strings, numbers,
      booleans, and ``None``.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: to_jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, pathlib.Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): to_jsonable(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, set):
        return sorted(to_jsonable(item) for item in value)
    return value


def validate_cutoff_date(cutoff_date: str | None) -> str | None:
    """Validates and normalizes an optional ``YYYY`` or ``YYYY-MM-DD`` cutoff."""
    if cutoff_date is None or not str(cutoff_date).strip():
        return None
    cleaned = str(cutoff_date).strip()
    if not _CUTOFF_RE.match(cleaned):
        raise exceptions.ValidationError(
            f"cutoff_date must be YYYY or YYYY-MM-DD, got {cutoff_date!r}",
            details={"cutoff_date": cutoff_date},
        )
    if len(cleaned) == 4:
        return f"{cleaned}-12-31"
    return cleaned


@dataclasses.dataclass
class BackendRosterEntry:
    """One backend entry in a multi-CLI / HTTP ensemble roster."""

    name: str
    backend: str
    model: str | None = None
    effort: str | None = None
    family: str = "unknown"
    tier: str = "frontier"
    weight: float = 1.0
    api_base: str | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> BackendRosterEntry:
        """Constructs a validated BackendRosterEntry from a mapping."""
        backend = str(data.get("backend") or "mock").strip().lower()
        name = str(data.get("name") or backend).strip()
        weight = float(data.get("weight", 1.0))
        if weight < 0.0:
            raise exceptions.ValidationError(
                f"Backend weight must be non-negative, got {weight}",
                details={"name": name, "weight": weight},
            )
        tier = str(data.get("tier") or "frontier").strip().lower()
        if tier not in ("fast", "frontier"):
            tier = "frontier"
        return cls(
            name=name,
            backend=backend,
            model=(
                str(data["model"]) if data.get("model") is not None else None
            ),
            effort=(
                str(data["effort"]) if data.get("effort") is not None else None
            ),
            family=str(data.get("family") or "unknown").strip().lower(),
            tier=tier,
            weight=weight,
            api_base=(
                str(data["api_base"])
                if data.get("api_base") is not None
                else None
            ),
        )


@dataclasses.dataclass
class PlanConfig:
    """Research Plan Configuration governing a hypothesis-gen run."""

    run_id: str
    research_goal: str
    mode: str = config.DEFAULT_MODE
    execution_mode: str = config.DEFAULT_EXECUTION_MODE
    domain_adapter: str = config.DEFAULT_DOMAIN_ADAPTER
    constraints: list[str] = dataclasses.field(default_factory=list)
    evaluation_criteria: list[str] = dataclasses.field(default_factory=list)
    cutoff_date: str | None = None
    seed_hypotheses: list[str] = dataclasses.field(default_factory=list)
    dataset_paths: list[str] = dataclasses.field(default_factory=list)
    backend_roster: list[BackendRosterEntry] = dataclasses.field(
        default_factory=list
    )
    role_routing: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    min_family_floor: float = config.DEFAULT_MIN_FAMILY_FLOOR
    max_rounds: int = 2
    hard_call_ceiling: int = 60
    schema_version: str = config.SCHEMA_VERSION
    created_at: str = dataclasses.field(default_factory=utc_now_iso)

    def validate(self) -> None:
        """Validates invariants on this PlanConfig."""
        if not self.research_goal or not self.research_goal.strip():
            raise exceptions.ValidationError(
                "research_goal must be a non-empty string."
            )
        config.get_mode_budget(self.mode)
        config.validate_execution_mode(self.execution_mode)
        config.validate_domain_adapter(self.domain_adapter)
        validate_cutoff_date(self.cutoff_date)
        if not 0.0 <= self.min_family_floor <= 0.5:
            raise exceptions.ValidationError(
                "min_family_floor must lie in [0.0, 0.5].",
                details={"min_family_floor": self.min_family_floor},
            )
        if self.max_rounds < 1:
            raise exceptions.ValidationError(
                "max_rounds must be >= 1.",
                details={"max_rounds": self.max_rounds},
            )
        if self.hard_call_ceiling < 1:
            raise exceptions.ValidationError(
                "hard_call_ceiling must be >= 1.",
                details={"hard_call_ceiling": self.hard_call_ceiling},
            )

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PlanConfig:
        """Reconstructs and validates a PlanConfig from a raw dictionary."""
        raw_roster = data.get("backend_roster") or ()
        roster = [
            BackendRosterEntry.from_mapping(item)
            for item in raw_roster
            if isinstance(item, Mapping)
        ]
        raw_routing = data.get("role_routing") or {}
        routing = {
            str(role): [str(name) for name in names]
            for role, names in raw_routing.items()
            if isinstance(names, Sequence) and not isinstance(names, str)
        }
        plan = cls(
            schema_version=str(
                data.get("schema_version") or config.SCHEMA_VERSION
            ),
            run_id=str(data.get("run_id") or "run-001"),
            research_goal=str(data.get("research_goal") or "").strip(),
            mode=str(data.get("mode") or config.DEFAULT_MODE).strip().lower(),
            execution_mode=str(
                data.get("execution_mode") or config.DEFAULT_EXECUTION_MODE
            )
            .strip()
            .lower(),
            domain_adapter=str(
                data.get("domain_adapter") or config.DEFAULT_DOMAIN_ADAPTER
            )
            .strip()
            .lower(),
            constraints=[str(x) for x in (data.get("constraints") or ())],
            evaluation_criteria=[
                str(x) for x in (data.get("evaluation_criteria") or ())
            ],
            cutoff_date=validate_cutoff_date(data.get("cutoff_date")),
            seed_hypotheses=[
                str(x) for x in (data.get("seed_hypotheses") or ())
            ],
            dataset_paths=[str(x) for x in (data.get("dataset_paths") or ())],
            backend_roster=roster,
            role_routing=routing,
            min_family_floor=float(
                data.get("min_family_floor", config.DEFAULT_MIN_FAMILY_FLOOR)
            ),
            max_rounds=int(data.get("max_rounds", 2)),
            hard_call_ceiling=int(data.get("hard_call_ceiling", 60)),
            created_at=str(data.get("created_at") or utc_now_iso()),
        )
        plan.validate()
        return plan


@dataclasses.dataclass
class SubAssumption:
    """One decomposed load-bearing sub-assumption of a hypothesis."""

    assumption_id: str
    text: str
    load_bearing: bool = True
    status: str = "UNCHECKED"
    verification_note: str = ""

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        default_id: str = "A-1",
    ) -> SubAssumption:
        """Reconstructs a SubAssumption from a dictionary."""
        status = str(data.get("status") or "UNCHECKED").strip().upper()
        if status not in VALID_ASSUMPTION_STATUSES:
            status = "UNCHECKED"
        return cls(
            assumption_id=str(data.get("assumption_id") or default_id),
            text=str(data.get("text") or "").strip(),
            load_bearing=bool(data.get("load_bearing", True)),
            status=status,
            verification_note=str(data.get("verification_note") or "").strip(),
        )


@dataclasses.dataclass
class FalsificationTest:
    """One POPPER-style decisive falsification test for a hypothesis."""

    test_id: str
    prediction: str
    falsifying_outcome: str
    experimental_protocol: str = ""
    measurable_metric: str = ""

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        default_id: str = "T-1",
    ) -> FalsificationTest:
        """Reconstructs a FalsificationTest from a dictionary."""
        return cls(
            test_id=str(data.get("test_id") or default_id),
            prediction=str(data.get("prediction") or "").strip(),
            falsifying_outcome=str(
                data.get("falsifying_outcome") or ""
            ).strip(),
            experimental_protocol=str(
                data.get("experimental_protocol") or ""
            ).strip(),
            measurable_metric=str(data.get("measurable_metric") or "").strip(),
        )


@dataclasses.dataclass
class CitationRef:
    """One citation attached to a hypothesis card."""

    identifier: str
    title: str
    authors: list[str] = dataclasses.field(default_factory=list)
    year: int | None = None
    venue: str = ""
    verified_via_cite_check: bool = False

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> CitationRef:
        """Reconstructs a CitationRef from a dictionary."""
        raw_year = data.get("year")
        year_val = int(raw_year) if isinstance(raw_year, int) else None
        return cls(
            identifier=str(data.get("identifier") or "").strip(),
            title=str(data.get("title") or "").strip(),
            authors=[str(x) for x in (data.get("authors") or ())],
            year=year_val,
            venue=str(data.get("venue") or "").strip(),
            verified_via_cite_check=bool(
                data.get("verified_via_cite_check", False)
            ),
        )


@dataclasses.dataclass
class HypothesisCard:
    """Canonical representation of a scientific hypothesis with lineage."""

    hypothesis_id: str
    title: str
    statement: str
    mechanism: str = ""
    novelty_claim: str = ""
    round_created: int = 1
    generation_mode: str = "literature_exploration"
    strategy_lens: str | None = None
    operator: str | None = None
    parent_ids: list[str] = dataclasses.field(default_factory=list)
    generator_backend: str = "host_native"
    generator_family: str = "unknown"
    sub_assumptions: list[SubAssumption] = dataclasses.field(
        default_factory=list
    )
    falsification_tests: list[FalsificationTest] = dataclasses.field(
        default_factory=list
    )
    citations: list[CitationRef] = dataclasses.field(default_factory=list)
    status: HypothesisStatus = "ACTIVE"
    cluster_id: str | None = None
    bt_score: float | None = None
    elo_display: float | None = None
    bt_ci_low: float | None = None
    bt_ci_high: float | None = None
    reflection_verdict: ReflectionVerdict | None = None
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)

    def validate(self) -> None:
        """Validates required hypothesis fields and enum values."""
        if not self.hypothesis_id.strip():
            raise exceptions.ValidationError("hypothesis_id must be non-empty.")
        if not self.title.strip():
            raise exceptions.ValidationError(
                f"Hypothesis {self.hypothesis_id} requires a non-empty title."
            )
        if not self.statement.strip():
            raise exceptions.ValidationError(
                f"Hypothesis {self.hypothesis_id} requires a statement."
            )
        if self.status not in VALID_HYPOTHESIS_STATUSES:
            raise exceptions.ValidationError(
                f"Invalid hypothesis status {self.status!r}."
            )
        if (
            self.reflection_verdict is not None
            and self.reflection_verdict not in VALID_REFLECTION_VERDICTS
        ):
            raise exceptions.ValidationError(
                f"Invalid reflection_verdict {self.reflection_verdict!r}."
            )

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        default_id: str = "H-001",
    ) -> HypothesisCard:
        """Reconstructs and validates a HypothesisCard from a dictionary."""
        raw_assumptions = data.get("sub_assumptions") or ()
        assumptions = [
            SubAssumption.from_mapping(item, default_id=f"A-{idx}")
            for idx, item in enumerate(raw_assumptions, start=1)
            if isinstance(item, Mapping)
        ]
        raw_tests = data.get("falsification_tests") or ()
        tests = [
            FalsificationTest.from_mapping(item, default_id=f"T-{idx}")
            for idx, item in enumerate(raw_tests, start=1)
            if isinstance(item, Mapping)
        ]
        raw_cites = data.get("citations") or ()
        citations = [
            CitationRef.from_mapping(item)
            for item in raw_cites
            if isinstance(item, Mapping)
        ]
        raw_status = str(data.get("status") or "ACTIVE").strip().upper()
        if raw_status not in VALID_HYPOTHESIS_STATUSES:
            raw_status = "ACTIVE"
        raw_verdict = data.get("reflection_verdict")
        verdict: ReflectionVerdict | None = None
        if raw_verdict is not None and str(raw_verdict).strip():
            cand = str(raw_verdict).strip().upper()
            if cand in VALID_REFLECTION_VERDICTS:
                verdict = cand  # type: ignore[assignment]
        card = cls(
            hypothesis_id=str(data.get("hypothesis_id") or default_id).strip(),
            title=str(data.get("title") or "").strip(),
            statement=str(data.get("statement") or "").strip(),
            mechanism=str(data.get("mechanism") or "").strip(),
            novelty_claim=str(data.get("novelty_claim") or "").strip(),
            round_created=int(data.get("round_created", 1)),
            generation_mode=str(
                data.get("generation_mode") or "literature_exploration"
            ).strip(),
            strategy_lens=(
                str(data["strategy_lens"]).strip()
                if data.get("strategy_lens")
                else None
            ),
            operator=(
                str(data["operator"]).strip() if data.get("operator") else None
            ),
            parent_ids=[
                str(pid).strip()
                for pid in (data.get("parent_ids") or ())
                if str(pid).strip()
            ],
            generator_backend=str(
                data.get("generator_backend") or "host_native"
            ).strip(),
            generator_family=str(
                data.get("generator_family") or "unknown"
            )
            .strip()
            .lower(),
            sub_assumptions=assumptions,
            falsification_tests=tests,
            citations=citations,
            status=raw_status,  # type: ignore[arg-type]
            cluster_id=(
                str(data["cluster_id"]) if data.get("cluster_id") else None
            ),
            bt_score=(
                float(data["bt_score"])
                if data.get("bt_score") is not None
                else None
            ),
            elo_display=(
                float(data["elo_display"])
                if data.get("elo_display") is not None
                else None
            ),
            bt_ci_low=(
                float(data["bt_ci_low"])
                if data.get("bt_ci_low") is not None
                else None
            ),
            bt_ci_high=(
                float(data["bt_ci_high"])
                if data.get("bt_ci_high") is not None
                else None
            ),
            reflection_verdict=verdict,
            metadata=(
                dict(data["metadata"])
                if isinstance(data.get("metadata"), Mapping)
                else {}
            ),
        )
        card.validate()
        return card


@dataclasses.dataclass
class ReflectionReport:
    """Output of the multi-tier Reflection funnel for one hypothesis."""

    hypothesis_id: str
    round_index: int
    tier: str
    verdict: ReflectionVerdict
    critic_backend: str = "host_native"
    critic_family: str = "unknown"
    cross_family: bool = False
    novelty_grounded: bool = False
    already_published_flag: bool = False
    fatally_flawed_flag: bool = False
    sub_assumption_results: list[dict[str, Any]] = dataclasses.field(
        default_factory=list
    )
    falsification_critique: str = ""
    improvement_suggestions: list[str] = dataclasses.field(default_factory=list)
    summary: str = ""

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> ReflectionReport:
        """Reconstructs a validated ReflectionReport from a mapping."""
        raw_verdict = str(data.get("verdict") or "REVISE").strip().upper()
        if raw_verdict not in VALID_REFLECTION_VERDICTS:
            raw_verdict = "REVISE"
        return cls(
            hypothesis_id=str(data.get("hypothesis_id") or "").strip(),
            round_index=int(data.get("round_index", 1)),
            tier=str(data.get("tier") or "deep_sub_assumption").strip(),
            verdict=raw_verdict,  # type: ignore[arg-type]
            critic_backend=str(
                data.get("critic_backend") or "host_native"
            ).strip(),
            critic_family=str(
                data.get("critic_family") or "unknown"
            )
            .strip()
            .lower(),
            cross_family=bool(data.get("cross_family", False)),
            novelty_grounded=bool(data.get("novelty_grounded", False)),
            already_published_flag=bool(
                data.get("already_published_flag", False)
            ),
            fatally_flawed_flag=bool(data.get("fatally_flawed_flag", False)),
            sub_assumption_results=[
                dict(item)
                for item in (data.get("sub_assumption_results") or ())
                if isinstance(item, Mapping)
            ],
            falsification_critique=str(
                data.get("falsification_critique") or ""
            ).strip(),
            improvement_suggestions=[
                str(x) for x in (data.get("improvement_suggestions") or ())
            ],
            summary=str(data.get("summary") or "").strip(),
        )


@dataclasses.dataclass
class MatchOutcome:
    """Single directional pairwise comparison outcome between two hypotheses."""

    match_id: str
    pair_key: str
    round_index: int
    hypothesis_a_id: str
    hypothesis_b_id: str
    winner: MatchWinner
    order_direction: str = "AB"
    judge_backend: str = "host_native"
    judge_family: str = "unknown"
    cross_family: bool = False
    multi_turn: bool = False
    rationale: str = ""
    criteria_scores: dict[str, Any] = dataclasses.field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> MatchOutcome:
        """Reconstructs a MatchOutcome from a mapping."""
        hid_a = str(data.get("hypothesis_a_id") or "").strip()
        hid_b = str(data.get("hypothesis_b_id") or "").strip()
        if not hid_a or not hid_b or hid_a == hid_b:
            raise exceptions.ValidationError(
                "MatchOutcome requires two distinct hypothesis IDs.",
                details={"hypothesis_a_id": hid_a, "hypothesis_b_id": hid_b},
            )
        raw_winner = str(data.get("winner") or "TIE").strip().upper()
        if raw_winner == hid_a.upper():
            raw_winner = "A"
        elif raw_winner == hid_b.upper():
            raw_winner = "B"
        if raw_winner not in VALID_MATCH_WINNERS:
            raise exceptions.ValidationError(
                f"Invalid match winner {raw_winner!r}; expected A, B, or TIE."
            )
        pair_key = str(
            data.get("pair_key") or "::".join(sorted((hid_a, hid_b)))
        )
        return cls(
            match_id=str(data.get("match_id") or f"M-{hid_a}-{hid_b}"),
            pair_key=pair_key,
            round_index=int(data.get("round_index", 1)),
            hypothesis_a_id=hid_a,
            hypothesis_b_id=hid_b,
            winner=raw_winner,  # type: ignore[arg-type]
            order_direction=str(data.get("order_direction") or "AB").upper(),
            judge_backend=str(
                data.get("judge_backend") or "host_native"
            ).strip(),
            judge_family=str(data.get("judge_family") or "unknown")
            .strip()
            .lower(),
            cross_family=bool(data.get("cross_family", False)),
            multi_turn=bool(data.get("multi_turn", False)),
            rationale=str(data.get("rationale") or "").strip(),
            criteria_scores=(
                dict(data["criteria_scores"])
                if isinstance(data.get("criteria_scores"), Mapping)
                else {}
            ),
        )


@dataclasses.dataclass
class TournamentState:
    """Bradley-Terry MLE tournament fit and uncertainty summaries."""

    method: str = "bradley_terry_mle_side_swapped"
    converged: bool = True
    iterations: int = 0
    match_count: int = 0
    paired_match_count: int = 0
    discordant_swap_count: int = 0
    prior_strength: float = config.DEFAULT_BT_PRIOR_STRENGTH
    n_bootstrap: int = 200
    rankings: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    reconciled_pairs: list[dict[str, Any]] = dataclasses.field(
        default_factory=list
    )


@dataclasses.dataclass
class ProximityGraph:
    """Similarity graph, cluster assignments, near-duplicates, and entropy."""

    similarity_threshold: float
    near_duplicate_threshold: float
    nodes: list[str] = dataclasses.field(default_factory=list)
    edges: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    clusters: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    near_duplicates: list[dict[str, Any]] = dataclasses.field(
        default_factory=list
    )
    diversity_entropy: float = 0.0
    normalized_entropy: float = 0.0
    under_explored_clusters: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class MetaReviewState:
    """Cross-round Meta-Review feedback propagated into Gen/Ref prompts."""

    round_index: int = 0
    recurring_strengths: list[str] = dataclasses.field(default_factory=list)
    recurring_weaknesses: list[str] = dataclasses.field(default_factory=list)
    missing_directions: list[str] = dataclasses.field(default_factory=list)
    generation_directives: list[str] = dataclasses.field(default_factory=list)
    reflection_directives: list[str] = dataclasses.field(default_factory=list)
    summary: str = ""


@dataclasses.dataclass
class DiscriminatingExperiment:
    """Contrastive crucial experiment separating two competing hypotheses."""

    experiment_id: str
    hypothesis_a_id: str
    hypothesis_b_id: str
    distinguishing_prediction_a: str
    distinguishing_prediction_b: str
    protocol: str
    decision_rule: str

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        default_id: str = "DE-001",
    ) -> DiscriminatingExperiment:
        """Reconstructs a DiscriminatingExperiment from a mapping."""
        return cls(
            experiment_id=str(data.get("experiment_id") or default_id),
            hypothesis_a_id=str(data.get("hypothesis_a_id") or "").strip(),
            hypothesis_b_id=str(data.get("hypothesis_b_id") or "").strip(),
            distinguishing_prediction_a=str(
                data.get("distinguishing_prediction_a") or ""
            ).strip(),
            distinguishing_prediction_b=str(
                data.get("distinguishing_prediction_b") or ""
            ).strip(),
            protocol=str(data.get("protocol") or "").strip(),
            decision_rule=str(data.get("decision_rule") or "").strip(),
        )


@dataclasses.dataclass
class HypothesisHandoff:
    """Versioned handoff payload for future modular ``co-scientist`` Phase 2."""

    run_id: str
    research_goal: str
    domain_adapter: str
    cutoff_date: str | None
    top_hypotheses: list[dict[str, Any]]
    discriminating_experiments: list[dict[str, Any]]
    verified_bibliography: list[dict[str, Any]]
    proximity_summary: dict[str, Any]
    lineage_edges: list[dict[str, Any]]
    telemetry_summary: dict[str, Any]
    co_scientist_import_notes: str = ""
    ranking_method: str = "bradley_terry_mle_side_swapped"
    schema_version: str = config.SCHEMA_VERSION
    producer: str = "hypothesis-gen"
    producer_version: str = config.PACKAGE_VERSION
    created_at: str = dataclasses.field(default_factory=utc_now_iso)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> HypothesisHandoff:
        """Reconstructs a HypothesisHandoff, normalizing notes to ``str``."""
        raw_notes = data.get("co_scientist_import_notes")
        if isinstance(raw_notes, Sequence) and not isinstance(raw_notes, str):
            notes = " ".join(
                str(part).strip() for part in raw_notes if str(part).strip()
            )
        else:
            notes = str(raw_notes or "").strip()
        return cls(
            run_id=str(data.get("run_id") or "").strip(),
            research_goal=str(data.get("research_goal") or "").strip(),
            domain_adapter=str(
                data.get("domain_adapter") or config.DEFAULT_DOMAIN_ADAPTER
            ).strip(),
            cutoff_date=validate_cutoff_date(data.get("cutoff_date")),
            top_hypotheses=[
                dict(item)
                for item in (data.get("top_hypotheses") or ())
                if isinstance(item, Mapping)
            ],
            discriminating_experiments=[
                dict(item)
                for item in (data.get("discriminating_experiments") or ())
                if isinstance(item, Mapping)
            ],
            verified_bibliography=[
                dict(item)
                for item in (data.get("verified_bibliography") or ())
                if isinstance(item, Mapping)
            ],
            proximity_summary=dict(data.get("proximity_summary") or {}),
            lineage_edges=[
                dict(item)
                for item in (data.get("lineage_edges") or ())
                if isinstance(item, Mapping)
            ],
            telemetry_summary=dict(data.get("telemetry_summary") or {}),
            co_scientist_import_notes=notes,
            ranking_method=str(
                data.get("ranking_method") or "bradley_terry_mle_side_swapped"
            ),
            schema_version=str(
                data.get("schema_version") or config.SCHEMA_VERSION
            ),
            producer=str(data.get("producer") or "hypothesis-gen"),
            producer_version=str(
                data.get("producer_version") or config.PACKAGE_VERSION
            ),
            created_at=str(data.get("created_at") or utc_now_iso()),
        )
