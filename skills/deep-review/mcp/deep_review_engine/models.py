"""Typed dataclasses and schemas for deep-review engine artifacts.

All models are Python 3.10+ compatible and serialize cleanly to JSON-safe
structures matching the canonical run-directory contract.
"""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Literal, TypedDict

Severity = Literal["CRITICAL", "MAJOR", "MINOR", "NIT"]
Confidence = Literal["HIGH", "MEDIUM", "LOW"]
AnchorKind = Literal[
    "text_lines",
    "pdf_page",
    "code_file",
    "figure_or_table",
    "document_wide",
]
DensityTier = Literal["light", "medium", "high"]
VerificationStatus = Literal[
    "PENDING",
    "CONFIRMED",
    "REFUTED",
    "DOWNGRADED",
    "UNVERIFIED",
]
TriageAction = Literal["accept", "mark_fixed", "dispute", "defer", "wont_fix"]
TriageStateValue = Literal[
    "OPEN",
    "ACCEPTED",
    "FIXED",
    "DISPUTED",
    "DISPUTED_UNSUBSTANTIATED",
    "DEFERRED",
    "WONTFIX",
]
ExecutionMode = Literal["host_native", "nested_cli", "hybrid"]
SourceFormat = Literal["tex", "pdf", "md", "txt"]

VALID_SEVERITIES: tuple[str, ...] = ("CRITICAL", "MAJOR", "MINOR", "NIT")
VALID_CONFIDENCES: tuple[str, ...] = ("HIGH", "MEDIUM", "LOW")
VALID_ANCHOR_KINDS: tuple[str, ...] = (
    "text_lines",
    "pdf_page",
    "code_file",
    "figure_or_table",
    "document_wide",
)
VALID_TRIAGE_ACTIONS: tuple[str, ...] = (
    "accept",
    "mark_fixed",
    "dispute",
    "defer",
    "wont_fix",
)
VALID_TRIAGE_STATES: tuple[str, ...] = (
    "OPEN",
    "ACCEPTED",
    "FIXED",
    "DISPUTED",
    "DISPUTED_UNSUBSTANTIATED",
    "DEFERRED",
    "WONTFIX",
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
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, set):
        return sorted(to_jsonable(item) for item in value)
    return value


class CostEstimateDict(TypedDict):
    """Typed dictionary returned by budget estimation helpers."""

    mode: str
    doc_tokens: int
    planned_calls_by_stage: dict[str, int]
    estimated_total_calls: int
    mode_expected_call_range: list[int]
    hard_call_ceiling: int
    fanout_caps: dict[str, int]
    wall_clock_range_s: list[int]
    caching_strategy: str


@dataclasses.dataclass
class BackendSpec:
    """Configuration for a single LLM backend endpoint or CLI."""

    backend: str
    model: str | None = None
    effort: str | None = None
    api_base: str | None = None
    timeout_seconds: int | None = None
    supports_vision: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Serializes the backend spec to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class ReviewConfig:
    """Persisted configuration for a single deep-review run."""

    run_dir: str
    doc_path: str
    doc_type: str = "paper"
    mode: str = "standard"
    execution_mode: ExecutionMode = "hybrid"
    persona_pack: str = "paper"
    personas: list[str] = dataclasses.field(default_factory=list)
    code_repo_path: str | None = None
    bib_path: str | None = None
    cutoff_date: str | None = None
    cite_policy: str = "exploratory"
    include_scoring: bool = False
    rubric: str | None = None
    review_format: str = "default"
    custom_format_instructions: str | None = None
    anonymize: bool = False
    stage_routing: dict[str, str] = dataclasses.field(default_factory=dict)
    backends: list[BackendSpec] = dataclasses.field(default_factory=list)
    profile_source: str = "example"
    extra: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the review config to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class SentenceCoord:
    """Canonical coordinate for a single sentence in a manuscript."""

    section_index: int
    paragraph_index: int
    sentence_index: int
    coord_id: str
    text: str
    start_line: int
    end_line: int
    char_start: int
    char_end: int
    page: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the sentence coordinate to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class ParagraphCoord:
    """Canonical coordinate for a paragraph and its extracted references."""

    section_index: int
    paragraph_index: int
    coord_id: str
    text: str
    start_line: int
    end_line: int
    page: int | None = None
    sentences: list[SentenceCoord] = dataclasses.field(default_factory=list)
    is_equation_heavy: bool = False
    figure_refs: list[str] = dataclasses.field(default_factory=list)
    table_refs: list[str] = dataclasses.field(default_factory=list)
    equation_refs: list[str] = dataclasses.field(default_factory=list)
    appendix_refs: list[str] = dataclasses.field(default_factory=list)
    citations: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the paragraph coordinate to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class SectionCoord:
    """Canonical coordinate for a manuscript section or appendix."""

    section_index: int
    title: str
    level: int
    is_appendix: bool
    start_line: int
    end_line: int
    start_page: int | None = None
    end_page: int | None = None
    paragraphs: list[ParagraphCoord] = dataclasses.field(default_factory=list)
    word_count: int = 0
    math_density: float = 0.0
    source_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the section coordinate to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class InjectionWarning:
    """Suspicious hidden text or prompt-injection directive found on ingest."""

    warning_id: str
    category: str
    severity: Severity
    reason: str
    snippet: str
    page: int | None = None
    start_line: int | None = None
    end_line: int | None = None
    source_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the injection warning to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class DocumentMap:
    """Complete canonical coordinate index of an ingested manuscript."""

    doc_path: str
    source_format: SourceFormat
    title: str
    total_lines: int
    total_pages: int | None
    total_words: int
    estimated_tokens: int
    content_sha256: str
    sections: list[SectionCoord] = dataclasses.field(default_factory=list)
    source_files: list[str] = dataclasses.field(default_factory=list)
    embedded_uris: list[str] = dataclasses.field(default_factory=list)
    injection_warnings: list[InjectionWarning] = dataclasses.field(
        default_factory=list
    )
    normalized_text: str = ""
    warnings: list[str] = dataclasses.field(default_factory=list)
    line_numbering: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the document map to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class SegmentUnit:
    """One PAT-style logical review segment with overlap and appendix links."""

    segment_id: str
    title: str
    density_tier: DensityTier
    section_indices: list[int]
    paragraph_coords: list[str]
    linked_appendix_sections: list[int] = dataclasses.field(
        default_factory=list
    )
    linked_appendix_paragraphs: list[str] = dataclasses.field(
        default_factory=list
    )
    overlap_paragraph_coords: list[str] = dataclasses.field(
        default_factory=list
    )
    start_line: int = 1
    end_line: int = 1
    pages: list[int] = dataclasses.field(default_factory=list)
    estimated_tokens: int = 0
    rationale: str = ""
    is_non_contiguous: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serializes the segment unit to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class SegmentPlan:
    """Complete PAT segment plan covering 100% of manuscript sections."""

    mode: str
    total_sections: int
    covered_section_indices: list[int]
    coverage_ratio: float
    segments: list[SegmentUnit] = dataclasses.field(default_factory=list)
    tier_counts: dict[str, int] = dataclasses.field(default_factory=dict)
    notes: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the segment plan to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class VisualAsset:
    """Rendered page, cropped figure/table, or caption record."""

    asset_id: str
    kind: Literal["page", "figure", "table"]
    label: str
    page: int | None = None
    image_path: str | None = None
    width_px: int | None = None
    height_px: int | None = None
    dpi: int | None = None
    bbox_norm: list[float] | None = None
    caption: str = ""
    referencing_coords: list[str] = dataclasses.field(default_factory=list)
    source_file: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    layout_warnings: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the visual asset to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class VisualManifest:
    """Manifest describing extracted and rendered visual assets."""

    doc_path: str
    source_format: str
    renderer: str
    rendered_available: bool
    degraded_reason: str | None = None
    total_pages_rendered: int = 0
    assets: list[VisualAsset] = dataclasses.field(default_factory=list)
    layout_warnings: list[str] = dataclasses.field(default_factory=list)
    cross_ref_gaps: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the visual manifest to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class CodeSymbol:
    """Code symbol or hyperparameter extracted from a companion repository."""

    name: str
    kind: str
    file_path: str
    start_line: int
    end_line: int
    language: str
    value_repr: str | None = None
    signature: str | None = None
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializes the code symbol to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class MathCheckResult:
    """Deterministic SymPy symbolic or dimensional consistency check result."""

    check_id: str
    kind: Literal[
        "symbolic_equivalence",
        "sign_factor",
        "dimensional_sanity",
    ]
    expression_lhs: str
    expression_rhs: str
    status: Literal["PASS", "MISMATCH", "ERROR", "SKIPPED"]
    simplified_diff: str | None = None
    message: str = ""
    manuscript_anchor: str | None = None
    code_anchor: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the math check result to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class CodeSeamCandidate:
    """Flagged discrepancy or audit seam between manuscript and code."""

    seam_id: str
    category: str
    severity: Severity
    summary: str
    manuscript_ref: str = ""
    manuscript_value: str | None = None
    code_file: str | None = None
    code_line: int | None = None
    code_symbol: str | None = None
    code_value: str | None = None
    evidence: str = ""
    math_check: MathCheckResult | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the code seam candidate to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class CodeAuditManifest:
    """Manifest produced by deterministic companion-code seam auditing."""

    repo_path: str
    scanned_files: list[str] = dataclasses.field(default_factory=list)
    languages: list[str] = dataclasses.field(default_factory=list)
    sympy_available: bool = False
    symbols: list[CodeSymbol] = dataclasses.field(default_factory=list)
    manuscript_hyperparams: dict[str, str] = dataclasses.field(
        default_factory=dict
    )
    seam_candidates: list[CodeSeamCandidate] = dataclasses.field(
        default_factory=list
    )
    math_checks: list[MathCheckResult] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the code audit manifest to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class FindingAnchor:
    """Exact verifiable anchor locating a finding in manuscript or code."""

    kind: AnchorKind
    quote: str = ""
    start_line: int | None = None
    end_line: int | None = None
    pdf_page: int | None = None
    coord_id: str | None = None
    code_file: str | None = None
    figure_or_table_id: str | None = None
    claim_sentence: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes the finding anchor to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class FindingEvidence:
    """Structured evidence backing a candidate or verified finding."""

    summary: str
    quotes: list[str] = dataclasses.field(default_factory=list)
    verified_via_cite_check: bool = False
    cite_check_refs: list[str] = dataclasses.field(default_factory=list)
    visual_asset_ids: list[str] = dataclasses.field(default_factory=list)
    code_seam_ids: list[str] = dataclasses.field(default_factory=list)
    math_check_ids: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the finding evidence to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class CandidateFinding:
    """Unverified candidate finding produced by a segment or persona worker."""

    candidate_id: str
    persona: str
    stage: str
    category: str
    title: str
    severity: Severity
    confidence: Confidence
    anchor: FindingAnchor
    claim_under_review: str
    failure_mechanism: str
    evidence: FindingEvidence
    minimal_fix: str

    def to_dict(self) -> dict[str, Any]:
        """Serializes the candidate finding to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class DisproofAttempt:
    """Record of the Skeptical Verifier's attempt to refute a candidate."""

    verifier_batch_id: str
    counterargument: str
    checked_evidence: list[str] = dataclasses.field(default_factory=list)
    outcome: VerificationStatus = "PENDING"
    revised_severity: Severity | None = None
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializes the disproof attempt to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class VerifiedFinding:
    """Clustered, verified finding stored in the Claim-Evidence-Risk Ledger."""

    finding_id: str
    title: str
    category: str
    severity: Severity
    confidence: Confidence
    status: VerificationStatus
    anchor: FindingAnchor
    claim_under_review: str
    failure_mechanism: str
    evidence: FindingEvidence
    minimal_fix: str
    source_personas: list[str] = dataclasses.field(default_factory=list)
    candidate_ids: list[str] = dataclasses.field(default_factory=list)
    disproof_attempt: DisproofAttempt | None = None
    rebuttal_notes: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the verified finding to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class DisagreementRecord:
    """Preserved disagreement between orthogonal reviewer personas."""

    topic: str
    positions: dict[str, str] = dataclasses.field(default_factory=dict)
    resolution_status: str = "unresolved"
    evidence_needed: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializes the disagreement record to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class AuditCoverage:
    """Coverage telemetry recorded in the review ledger."""

    sections_covered: int = 0
    total_sections: int = 0
    appendices_covered: int = 0
    figures_inspected: int = 0
    code_files_scanned: int = 0
    citations_audited: int = 0
    verifier_batches_run: int = 0
    llm_calls_used: int = 0
    skipped_checks: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the audit coverage record to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class ReviewLedger:
    """Canonical Claim-Evidence-Risk Ledger persisted as ledger.json."""

    schema_version: str = "1.0.0"
    run_id: str = ""
    doc_path: str = ""
    mode: str = "standard"
    audit_coverage: AuditCoverage = dataclasses.field(
        default_factory=AuditCoverage
    )
    verified_findings: list[VerifiedFinding] = dataclasses.field(
        default_factory=list
    )
    refuted_candidates_count: int = 0
    disagreements: list[DisagreementRecord] = dataclasses.field(
        default_factory=list
    )
    unverified_gaps: list[str] = dataclasses.field(default_factory=list)
    injection_warnings: list[InjectionWarning] = dataclasses.field(
        default_factory=list
    )

    def to_dict(self) -> dict[str, Any]:
        """Serializes the review ledger to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class RubricCriterionScore:
    """Score for a single criterion in an opt-in venue scorecard."""

    criterion_id: str
    label: str
    score: float
    scale_min: float
    scale_max: float
    rationale: str
    linked_finding_ids: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the rubric criterion score to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class OptionalVenueScorecard:
    """Post-ledger opt-in calibrated venue scorecard."""

    rubric_id: str
    venue_name: str
    overall_score: float
    overall_scale_min: float
    overall_scale_max: float
    recommendation: str
    criteria: list[RubricCriterionScore] = dataclasses.field(
        default_factory=list
    )
    fatal_flaw_ids: list[str] = dataclasses.field(default_factory=list)
    score_ceiling_applied: float | None = None
    consistency_check_passed: bool = True
    consistency_notes: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the venue scorecard to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class TriageHistoryItem:
    """Single historical action recorded on a triaged finding."""

    action: TriageAction
    resulting_state: TriageStateValue
    evidence: str
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        """Serializes the triage history entry to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class TriageEntry:
    """Persisted triage state for a single verified finding."""

    finding_id: str
    state: TriageStateValue = "OPEN"
    last_action: TriageAction | None = None
    evidence: str = ""
    updated_at: str = ""
    history: list[TriageHistoryItem] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the triage entry to a JSON-safe dictionary."""
        return to_jsonable(self)


@dataclasses.dataclass
class TriageState:
    """Stateful HITL triage queue persisted as triage_state.json."""

    run_id: str
    doc_path: str
    entries: dict[str, TriageEntry] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the triage state to a JSON-safe dictionary."""
        return to_jsonable(self)
