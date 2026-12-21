"""Central configuration, mode budgets, timeouts, and path defaults."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

from deep_review_engine import exceptions

PACKAGE_VERSION = "0.1.0"

SKILL_ROOT = pathlib.Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_ROOT / "assets"
SCHEMAS_DIR = ASSETS_DIR / "schemas"
PERSONAS_DIR = ASSETS_DIR / "personas"
RUBRICS_DIR = ASSETS_DIR / "rubrics"
EXAMPLE_PROFILE_PATH = ASSETS_DIR / "profile.example.yaml"

HARD_CALL_CEILING = 60

VALID_MODES: tuple[str, ...] = ("fast", "standard", "exhaustive")
VALID_DOC_TYPES: tuple[str, ...] = (
    "paper",
    "grant",
    "book_chapter",
    "faculty_app",
)
VALID_EXECUTION_MODES: tuple[str, ...] = (
    "host_native",
    "nested_cli",
    "hybrid",
)
VALID_CITE_POLICIES: tuple[str, ...] = ("exploratory", "submission-ready")
VALID_REVIEW_FORMATS: tuple[str, ...] = (
    "default",
    "technical_ledger",
    "custom",
)

DEFAULT_MODE = "standard"
DEFAULT_DOC_TYPE = "paper"
DEFAULT_EXECUTION_MODE = "hybrid"
DEFAULT_CITE_POLICY = "exploratory"
DEFAULT_REVIEW_FORMAT = "default"
DEFAULT_EFFORT = "medium"

OVERVIEW_SCORE_SCALE: tuple[tuple[int, str, str], ...] = (
    (
        6,
        "Groundbreaking — Direct Accept",
        "Groundbreaking contribution with sound science; ready for direct "
        "acceptance.",
    ),
    (
        5,
        "Strong — Accept",
        "Solid, well-executed paper that looks good and can be accepted as-is.",
    ),
    (
        4,
        "Accept with Minor Changes",
        "Sound paper with clear value; ready to accept after localized minor "
        "revisions.",
    ),
    (
        3,
        "Potential — Major Changes Required",
        "Paper has genuine potential, but substantive methodological, "
        "statistical, or validation issues must be addressed.",
    ),
    (
        2,
        "Sound Core Idea — Complete Overhaul Needed",
        "The paper is alright in essence, but execution, framing, or evidence "
        "requires a complete overhaul.",
    ),
    (
        1,
        "Reject Outright",
        "Fundamentally flawed science, irredeemable validity errors, or lack "
        "of meaningful novelty.",
    ),
)

CONFIDENCE_LEVELS: dict[int, str] = {
    5: "Very High",
    4: "High",
    3: "Moderate",
    2: "Low",
    1: "Very Low",
}

DEFAULT_DPI = 160
DEFAULT_MAX_VISUAL_IMAGES = 24
DEFAULT_VISUAL_MAX_SIDE_PX = 1600
DEFAULT_SYMPY_TIMEOUT_SECONDS = 15
DEFAULT_SEGMENT_OVERLAP_PARAGRAPHS = 2
DEFAULT_MAX_ANCHORED_COMMENTS = 300

EFFORT_TIMEOUTS_SECONDS: dict[str, int] = {
    "low": 120,
    "medium": 180,
    "high": 240,
    "xhigh": 300,
    "max": 300,
}


@dataclasses.dataclass(frozen=True)
class ModeBudget:
    """Budget and fan-out caps for a single deep-review operating mode."""

    mode: str
    min_segments: int
    max_segments: int
    min_personas: int
    max_personas: int
    lit_expansion_hops: int
    max_lit_expansion_hops: int
    qa_questions: int
    cite_check_scope: str
    visuals_scope: str
    code_scope: str
    max_verifier_batches: int
    findings_per_verifier_batch: int
    est_min_calls: int
    est_max_calls: int
    hard_call_ceiling: int

    def to_dict(self) -> dict[str, Any]:
        """Returns a plain dictionary representation of the budget."""
        return dataclasses.asdict(self)


MODE_BUDGETS: dict[str, ModeBudget] = {
    "fast": ModeBudget(
        mode="fast",
        min_segments=1,
        max_segments=2,
        min_personas=2,
        max_personas=2,
        lit_expansion_hops=0,
        max_lit_expansion_hops=0,
        qa_questions=0,
        cite_check_scope="existence_and_retractions",
        visuals_scope="metadata_and_layout",
        code_scope="static_ast",
        max_verifier_batches=1,
        findings_per_verifier_batch=10,
        est_min_calls=5,
        est_max_calls=8,
        hard_call_ceiling=12,
    ),
    "standard": ModeBudget(
        mode="standard",
        min_segments=3,
        max_segments=5,
        min_personas=3,
        max_personas=4,
        lit_expansion_hops=1,
        max_lit_expansion_hops=2,
        qa_questions=6,
        cite_check_scope="core_claims_and_existence",
        visuals_scope="key_figures",
        code_scope="core_seams",
        max_verifier_batches=4,
        findings_per_verifier_batch=8,
        est_min_calls=15,
        est_max_calls=25,
        hard_call_ceiling=32,
    ),
    "exhaustive": ModeBudget(
        mode="exhaustive",
        min_segments=6,
        max_segments=10,
        min_personas=4,
        max_personas=5,
        lit_expansion_hops=3,
        max_lit_expansion_hops=3,
        qa_questions=10,
        cite_check_scope="full_claim_support",
        visuals_scope="all_figures_and_pages",
        code_scope="full_code_and_sympy",
        max_verifier_batches=6,
        findings_per_verifier_batch=8,
        est_min_calls=35,
        est_max_calls=55,
        hard_call_ceiling=HARD_CALL_CEILING,
    ),
}


def get_mode_budget(mode: str) -> ModeBudget:
    """Returns the validated ModeBudget for an operating mode.

    Args:
        mode: Operating mode name (``fast``, ``standard``, or ``exhaustive``).

    Returns:
        The matching ``ModeBudget`` record.

    Raises:
        ConfigError: If ``mode`` is not one of ``VALID_MODES``.
    """
    normalized = mode.strip().lower()
    if normalized not in MODE_BUDGETS:
        raise exceptions.ConfigError(
            f"Unknown review mode {mode!r}; expected one of {VALID_MODES}.",
            details={"mode": mode, "valid_modes": list(VALID_MODES)},
        )
    return MODE_BUDGETS[normalized]


def timeout_for_effort(effort: str | None) -> int:
    """Maps an effort level to its default per-call timeout in seconds.

    Args:
        effort: Effort string (e.g. ``low``, ``medium``, ``high``, ``xhigh``)
            or ``None`` to use ``DEFAULT_EFFORT``.

    Returns:
        Timeout in seconds clamped to ``EFFORT_TIMEOUTS_SECONDS``.
    """
    key = (effort or DEFAULT_EFFORT).strip().lower()
    return EFFORT_TIMEOUTS_SECONDS.get(
        key,
        EFFORT_TIMEOUTS_SECONDS[DEFAULT_EFFORT],
    )


def estimate_run_budget(
    mode: str,
    *,
    doc_tokens: int = 0,
    num_segments: int | None = None,
    num_personas: int | None = None,
    has_visuals: bool = False,
    has_code: bool = False,
    include_scoring: bool = False,
) -> dict[str, Any]:
    """Computes a deterministic call and latency estimate for a review run.

    Args:
        mode: Operating mode (``fast``, ``standard``, ``exhaustive``).
        doc_tokens: Estimated manuscript token count.
        num_segments: Optional planned segment count override.
        num_personas: Optional selected persona count override.
        has_visuals: Whether multimodal visual audit calls are expected.
        has_code: Whether companion-code verification calls are expected.
        include_scoring: Whether opt-in post-ledger venue scoring is enabled.

    Returns:
        Dictionary with planned calls by stage, fan-out caps, estimated total
        calls, and approximate wall-clock range in seconds.
    """
    budget = get_mode_budget(mode)
    segs = (
        max(1, min(num_segments, budget.max_segments))
        if num_segments is not None
        else budget.max_segments
    )
    personas = (
        max(1, min(num_personas, budget.max_personas))
        if num_personas is not None
        else budget.max_personas
    )
    lit_calls = (
        0
        if budget.lit_expansion_hops == 0
        else (2 if budget.mode == "standard" else 4)
    )
    qa_calls = (
        0
        if budget.qa_questions == 0
        else (2 if budget.mode == "standard" else 3)
    )
    visual_calls = 0
    if has_visuals:
        visual_calls = 1 if budget.mode != "exhaustive" else 3
    code_calls = 0
    if has_code:
        code_calls = 1 if budget.mode != "exhaustive" else 2
    scoring_calls = 1 if include_scoring else 0

    planned_by_stage: dict[str, int] = {
        "summarize": 1,
        "segment_verify": segs,
        "lit_dossier": lit_calls,
        "qa_agenda": qa_calls,
        "persona_panel": personas,
        "visual_audit": visual_calls,
        "code_seam": code_calls,
        "skeptical_verifier": budget.max_verifier_batches,
        "synthesis": 1,
        "opt_in_scoring": scoring_calls,
    }
    raw_total = sum(planned_by_stage.values())
    capped_total = min(raw_total, budget.hard_call_ceiling, HARD_CALL_CEILING)

    # Approximate parallel wall-clock duration in seconds.
    per_wave_s = 25 if doc_tokens < 15_000 else 45
    waves = (
        4 if budget.mode == "fast" else (6 if budget.mode == "standard" else 9)
    )
    wall_min_s = waves * per_wave_s
    wall_max_s = int(wall_min_s * 1.8)

    return {
        "mode": budget.mode,
        "doc_tokens": max(0, int(doc_tokens)),
        "planned_calls_by_stage": planned_by_stage,
        "estimated_total_calls": capped_total,
        "mode_expected_call_range": [
            budget.est_min_calls,
            budget.est_max_calls,
        ],
        "hard_call_ceiling": min(budget.hard_call_ceiling, HARD_CALL_CEILING),
        "fanout_caps": {
            "max_segments": budget.max_segments,
            "max_personas": budget.max_personas,
            "max_verifier_batches": budget.max_verifier_batches,
            "findings_per_verifier_batch": budget.findings_per_verifier_batch,
            "max_lit_expansion_hops": budget.max_lit_expansion_hops,
        },
        "wall_clock_range_s": [wall_min_s, wall_max_s],
        "caching_strategy": "static_prefix_first",
    }
