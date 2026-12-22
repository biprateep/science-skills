# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Declarative 3-round multiple-choice questionnaire and review configurator.

Provides a harness-agnostic ``<ask-user>`` questionnaire with ``(Recommended)``
options sorted first, zero embedded ``"Other"`` options, live backend/model
discovery via ``llm.discovery``, resilient selection resolution, dotted
override merging, live cost estimation, and atomic ``run_config.json`` output.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import models
from deep_review_engine import persistence
from deep_review_engine import profiles
from deep_review_engine.llm import discovery

_RECOMMENDED_PREFIX = "(Recommended) "
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_HARNESS_HINTS: dict[str, dict[str, Any]] = {
    "antigravity": {
        "tool": "ask_question",
        "supports_multi_select": True,
        "recommended_prefix": _RECOMMENDED_PREFIX,
        "include_other_option": False,
        "notes": (
            "Pass each round's questions[] directly to ask_question; the UI "
            "adds numbering and an 'Other' free-text option automatically."
        ),
    },
    "claude_code": {
        "tool": "AskUserQuestion",
        "supports_multi_select": True,
        "recommended_prefix": _RECOMMENDED_PREFIX,
        "include_other_option": False,
        "notes": (
            "Render each round via AskUserQuestion (<=4 questions/call); do "
            "not append an 'Other' choice."
        ),
    },
    "codex": {
        "tool": "request_user_input",
        "supports_multi_select": False,
        "recommended_prefix": _RECOMMENDED_PREFIX,
        "include_other_option": False,
        "notes": (
            "Render single-select questions via request_user_input; for "
            "multi-select items summarize defaults and accept comma-separated "
            "selections."
        ),
    },
    "cli": {
        "tool": "markdown_list",
        "supports_multi_select": True,
        "recommended_prefix": _RECOMMENDED_PREFIX,
        "include_other_option": False,
        "notes": (
            "Present numbered options in plain text and pass selections to "
            "configure_review."
        ),
    },
}

_DOC_TYPE_LABELS: dict[str, tuple[str, str]] = {
    "paper": (
        "Scientific Paper / Preprint",
        "Journal or conference manuscript (math, experiments, citations).",
    ),
    "grant": (
        "Grant Proposal",
        "Funding proposal evaluated for aims, feasibility, and impact.",
    ),
    "book_chapter": (
        "Book Chapter / Tutorial",
        "Pedagogical chapter checked for prerequisites and technical accuracy.",
    ),
    "faculty_app": (
        "Faculty Application Packet",
        "R1 tenure-track research/teaching/cover packet.",
    ),
}


def detect_outer_harness() -> str:
    """Detects which outer agent harness is hosting the current session."""
    if os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or any(
        key.startswith("ANTIGRAVITY_") for key in os.environ
    ):
        return "antigravity"
    if os.environ.get("CLAUDECODE") or any(
        key.startswith("CLAUDE_CODE_") for key in os.environ
    ):
        return "claude_code"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex"
    return "cli"


def get_harness_rendering_hints(harness: str | None = None) -> dict[str, Any]:
    """Returns declarative UI rendering hints for the active outer harness."""
    key = harness or detect_outer_harness()
    return dict(_HARNESS_HINTS.get(key, _HARNESS_HINTS["cli"]))


def _option(
    option_id: str,
    label: str,
    *,
    description: str = "",
    config_patch: dict[str, Any] | None = None,
    recommended: bool = False,
) -> dict[str, Any]:
    """Constructs one normalized questionnaire option."""
    clean_label = label.strip()
    if clean_label.startswith(_RECOMMENDED_PREFIX):
        clean_label = clean_label[len(_RECOMMENDED_PREFIX) :]
    full_label = (
        f"{_RECOMMENDED_PREFIX}{clean_label}" if recommended else clean_label
    )
    return {
        "id": option_id,
        "label": full_label,
        "description": description,
        "recommended": recommended,
        "config_patch": dict(config_patch or {}),
    }


def _sort_recommended_first(
    options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Sorts options so recommended items appear first, never adding 'Other'."""
    filtered = [
        opt
        for opt in options
        if opt["id"].strip().lower() != "other"
        and opt["label"].strip().lower() != "other"
    ]
    rec = [opt for opt in filtered if opt.get("recommended")]
    rest = [opt for opt in filtered if not opt.get("recommended")]
    return rec + rest


def _detect_available_cli_backends() -> list[str]:
    """Checks which nested CLI binaries are available on PATH."""
    found: list[str] = []
    for name in ("agy", "claude", "codex"):
        if shutil.which(name) is not None:
            found.append(name)
    return found


def _build_round_1(
    *,
    default_doc_type: str,
    default_mode: str,
    default_exec_mode: str,
    default_review_format: str,
    cli_profiles: dict[str, Any],
) -> dict[str, Any]:
    """Builds Round 1: scope, operating mode, execution mode, review format."""
    doc_opts = [
        _option(
            dtype,
            _DOC_TYPE_LABELS[dtype][0],
            description=_DOC_TYPE_LABELS[dtype][1],
            config_patch={"doc_type": dtype},
            recommended=(dtype == default_doc_type),
        )
        for dtype in config.VALID_DOC_TYPES
    ]

    mode_descs = {
        "fast": (
            "1-2 segments, 2 personas, no lit expansion, 1 verifier batch "
            "(~5-8 calls)."
        ),
        "standard": (
            "3-5 segments, 3-4 personas, k=1..2 lit expansion, <=4 verifier "
            "batches (~15-25 calls)."
        ),
        "exhaustive": (
            "6-10 segments, up to 5 personas, k=3 lit + Q&A, <=6 verifier "
            "batches (~35-55 calls, hard cap 60)."
        ),
    }
    mode_opts = [
        _option(
            mode_key,
            f"{mode_key.title()} Deep Review",
            description=mode_descs[mode_key],
            config_patch={"mode": mode_key},
            recommended=(mode_key == default_mode),
        )
        for mode_key in config.VALID_MODES
    ]

    exec_specs = [
        (
            "hybrid",
            "Hybrid (Host-Native + Nested Multi-CLI)",
            "Combines host vision/orchestration with nested CLI workers.",
        ),
        (
            "host_native",
            "Host-Native Subagents Only",
            "Zero extra CLI setup; all stages run via host subagents.",
        ),
        (
            "multi_cli",
            "Nested Multi-CLI / HTTP Panel",
            "Cross-model panel via agy / claude / codex / OpenAI HTTP.",
        ),
    ]
    exec_opts = [
        _option(
            key,
            label,
            description=desc,
            config_patch={"execution_mode": key},
            recommended=(key == default_exec_mode),
        )
        for key, label, desc in exec_specs
    ]

    questions: list[dict[str, Any]] = [
        {
            "id": "doc_type",
            "question": "What type of document are we reviewing?",
            "is_multi_select": False,
            "options": _sort_recommended_first(doc_opts),
        },
        {
            "id": "operating_mode",
            "question": "Which operating depth and call budget should we use?",
            "is_multi_select": False,
            "options": _sort_recommended_first(mode_opts),
        },
        {
            "id": "execution_mode",
            "question": "How should review worker packets be executed?",
            "is_multi_select": False,
            "options": _sort_recommended_first(exec_opts),
        },
    ]

    format_opts = [
        _option(
            "default",
            "Default Referee Report",
            description=(
                "Short summary (about, strengths, weaknesses), 6-level "
                "descriptive score + evidence-based confidence, thematic "
                "Major Concerns, and localized Minor Concerns with section "
                "and line numbers."
            ),
            config_patch={"review_format": "default"},
            recommended=(default_review_format == "default"),
        ),
        _option(
            "custom",
            "Custom Review Format (describe your preferred layout)",
            description=(
                "Type your desired sections/structure directly (or pass "
                "overrides.custom_format_instructions)."
            ),
            config_patch={"review_format": "custom"},
            recommended=(default_review_format == "custom"),
        ),
        _option(
            "technical_ledger",
            "Technical Audit Ledger (Legacy Compact)",
            description=(
                "Finding-by-finding Claim-Evidence-Risk dump with inline "
                "verifier disproof details."
            ),
            config_patch={"review_format": "technical_ledger"},
            recommended=(default_review_format == "technical_ledger"),
        ),
    ]
    questions.append(
        {
            "id": "review_format",
            "question": (
                "What review output format should we use? (Pick default or "
                "type your own format)"
            ),
            "is_multi_select": False,
            "options": _sort_recommended_first(format_opts),
        }
    )

    if cli_profiles:
        profile_opts = [
            _option(
                "fresh",
                "Configure fresh for this review",
                description="Choose personas and backends interactively.",
                config_patch={"saved_profile": None},
                recommended=True,
            )
        ]
        for prof_name, prof_val in sorted(cli_profiles.items()):
            desc = (
                str(prof_val.get("description", ""))
                if isinstance(prof_val, dict)
                else ""
            )
            profile_opts.append(
                _option(
                    f"profile:{prof_name}",
                    f"Saved profile: {prof_name}",
                    description=(
                        desc or "Reusable backend preset from profile.yaml"
                    ),
                    config_patch={"saved_profile": prof_name},
                    recommended=False,
                )
            )
        questions.append(
            {
                "id": "saved_profile",
                "question": "Use a saved CLI/panel profile or configure fresh?",
                "is_multi_select": False,
                "options": _sort_recommended_first(profile_opts),
            }
        )

    return {
        "round": 1,
        "title": "Scope, Mode, Execution & Format",
        "questions": questions,
    }


def _build_round_2(
    *,
    doc_type: str,
    selected_backends: list[str] | None,
    api_base: str | None,
    assets_dir: pathlib.Path | None,
    discover_live_models: bool,
) -> dict[str, Any]:
    """Builds Round 2: persona pack and live discovered backends/models."""
    pack_catalog = profiles.list_persona_packs(assets_dir=assets_dir)
    pack_opts: list[dict[str, Any]] = []
    for pack_key, info in sorted(pack_catalog.items()):
        is_rec = pack_key == doc_type
        src_tag = "private" if info["source"] == "private" else "public"
        count = len(info.get("files", []))
        pack_opts.append(
            _option(
                pack_key,
                f"{pack_key} ({src_tag}, {count} personas)",
                description=f"Mode: {info.get('mode', 'extend')}",
                config_patch={"persona_pack": pack_key},
                recommended=is_rec,
            )
        )
    if not pack_opts:
        pack_opts.append(
            _option(
                doc_type,
                f"{doc_type} (default pack)",
                config_patch={"persona_pack": doc_type},
                recommended=True,
            )
        )

    available_clis = _detect_available_cli_backends()
    cli_auth_state: dict[str, tuple[bool, str, str]] = {}
    if discover_live_models:
        for cli_name in available_clis:
            try:
                cli_auth_state[cli_name] = discovery.probe_backend_auth(
                    cli_name,
                    timeout_seconds=3.0,
                )
            except Exception:  # noqa: BLE001
                cli_auth_state[cli_name] = (
                    True,
                    "skipped",
                    "auth probe unavailable",
                )
    ready_clis = [
        name
        for name in available_clis
        if not discover_live_models
        or cli_auth_state.get(name, (True, "ok", ""))[0]
    ]
    backend_opts = [
        _option(
            "host_native",
            "Host-Native Subagents",
            description="Uses the current outer agent harness directly.",
            config_patch={"backends_add": "host_native"},
            recommended=(not ready_clis),
        )
    ]
    for cli_name in ("agy", "claude", "codex"):
        installed = cli_name in available_clis
        auth_ok, auth_status, auth_msg = cli_auth_state.get(
            cli_name, (installed, "skipped", "")
        )
        if not installed:
            suffix = " (not on PATH)"
            desc = f"Nested {cli_name} worker subprocess."
            is_rec = False
        elif discover_live_models and not auth_ok:
            suffix = f" (detected — {auth_status})"
            desc = auth_msg or f"Nested {cli_name} CLI requires authentication."
            is_rec = False
        else:
            suffix = " (detected)"
            desc = f"Nested {cli_name} worker subprocess."
            is_rec = True
        backend_opts.append(
            _option(
                cli_name,
                f"{cli_name} CLI{suffix}",
                description=desc,
                config_patch={"backends_add": cli_name},
                recommended=is_rec,
            )
        )
    backend_opts.append(
        _option(
            "openai",
            "OpenAI-Compatible HTTP Endpoint",
            description="Stdlib HTTP /chat/completions endpoint.",
            config_patch={"backends_add": "openai"},
            recommended=bool(api_base),
        )
    )

    questions: list[dict[str, Any]] = [
        {
            "id": "persona_pack",
            "question": "Which reviewer persona pack should inspect this work?",
            "is_multi_select": False,
            "options": _sort_recommended_first(pack_opts),
        },
        {
            "id": "backends",
            "question": "Which worker backends should run the review stages?",
            "is_multi_select": True,
            "options": _sort_recommended_first(backend_opts),
        },
    ]

    target_backends = (
        list(selected_backends)
        if selected_backends is not None
        else (available_clis[:2] if available_clis else ["agy"])
    )
    for backend_name in target_backends:
        key = backend_name.strip().lower()
        if key not in ("agy", "claude", "codex", "openai"):
            continue
        if discover_live_models:
            found = discovery.discover_models(
                backend=key,
                api_base=api_base,
                timeout_seconds=5.0,
            ).get(key, [])
        else:
            found = [
                discovery.ModelInfo(
                    backend=key,
                    model_id="default",
                    display_name=f"{key} default model",
                    supported_efforts=("low", "medium", "high"),
                    default_effort="medium",
                    source="offline_default",
                    is_user_default=True,
                )
            ]

        model_opts: list[dict[str, Any]] = []
        efforts_seen: list[str] = []
        for idx, model_info in enumerate(found[:8]):
            is_rec = model_info.is_user_default or (
                idx == 0 and not any(m.is_user_default for m in found[:8])
            )
            vision_tag = "vision" if model_info.supports_vision else "text-only"
            model_opts.append(
                _option(
                    model_info.model_id,
                    f"{model_info.display_name} [{vision_tag}]",
                    description=model_info.notes
                    or f"Source: {model_info.source}",
                    config_patch={f"backend_models.{key}": model_info.model_id},
                    recommended=is_rec,
                )
            )
            for eff in model_info.supported_efforts:
                if eff not in efforts_seen:
                    efforts_seen.append(eff)

        if model_opts:
            questions.append(
                {
                    "id": f"model_{key}",
                    "question": f"Select model for {key} backend:",
                    "is_multi_select": False,
                    "options": _sort_recommended_first(model_opts),
                }
            )
        if efforts_seen:
            default_eff = (
                "medium" if "medium" in efforts_seen else efforts_seen[0]
            )
            eff_opts = [
                _option(
                    eff,
                    f"{eff} (timeout {config.timeout_for_effort(eff)}s)",
                    config_patch={f"backend_efforts.{key}": eff},
                    recommended=(eff == default_eff),
                )
                for eff in efforts_seen
            ]
            questions.append(
                {
                    "id": f"effort_{key}",
                    "question": f"Select reasoning effort for {key} backend:",
                    "is_multi_select": False,
                    "options": _sort_recommended_first(eff_opts),
                }
            )

    return {
        "round": 2,
        "title": "Personas & Model Backends",
        "questions": questions,
    }


def _build_round_3(
    *,
    default_cite_policy: str,
    default_scoring_mode: str,
    assets_dir: pathlib.Path | None,
) -> dict[str, Any]:
    """Builds Round 3: verification, citation policy, scoring, and cutoff."""
    resolved = profiles.resolve_profile(assets_dir=assets_dir)
    all_rubrics = dict(resolved["public_rubrics"])
    all_rubrics.update(resolved["private_rubrics"])

    verify_opts = [
        _option(
            "cite_check",
            "Citation Integrity Audit (via cite-check)",
            description="Existence, retractions, and claim-support grounding.",
            config_patch={"enable_cite_check": True},
            recommended=True,
        ),
        _option(
            "visuals",
            "Multimodal Figure & Table Audit",
            description="Renders pages/figures and checks text consistency.",
            config_patch={"enable_visuals": True},
            recommended=True,
        ),
        _option(
            "code_audit",
            "Companion-Code & SymPy Seam Audit",
            description="Checks equations, hyperparameters, and leakage seams.",
            config_patch={"enable_code_audit": True},
            recommended=True,
        ),
        _option(
            "external_literature",
            "Topical Literature & Baseline Scout",
            description="Cutoff-enforced OpenAlex/arXiv baseline discovery.",
            config_patch={"enable_external_literature": True},
            recommended=True,
        ),
    ]

    cite_opts = [
        _option(
            "exploratory",
            "Exploratory (External Manuscript)",
            description=(
                "Does not penalize absent cite-check export receipts on "
                "third-party papers."
            ),
            config_patch={"cite_policy": "exploratory"},
            recommended=(default_cite_policy == "exploratory"),
        ),
        _option(
            "submission-ready",
            "Submission-Ready (Own Draft)",
            description="Full strict cite-check verification for your draft.",
            config_patch={"cite_policy": "submission-ready"},
            recommended=(default_cite_policy == "submission-ready"),
        ),
    ]

    scoring_opts = [
        _option(
            "evidence_first",
            "Default 6-Level Descriptive Score + Confidence (Venue-Adaptable)",
            description=(
                "Venue-agnostic 1-6 descriptive assessment and evidence-based "
                "confidence without a fixed journal/conference rubric."
            ),
            config_patch={"include_scoring": False, "rubric": None},
            recommended=(default_scoring_mode != "opt_in_rubric"),
        )
    ]
    for stem in sorted(all_rubrics):
        scoring_opts.append(
            _option(
                f"rubric:{stem}",
                f"Opt-in Calibrated Rubric: {stem}",
                description=(
                    "Post-ledger calibrated scoring with consistency lint."
                ),
                config_patch={"include_scoring": True, "rubric": stem},
                recommended=False,
            )
        )

    cutoff_opts = [
        _option(
            "none",
            "No temporal cutoff (current literature)",
            description="Use all published works available up to today.",
            config_patch={"cutoff_date": None},
            recommended=True,
        ),
        _option(
            "submission_date",
            "Enforce manuscript cutoff date via override",
            description=(
                "Pass cutoff_date='YYYY-MM-DD' in configure_review overrides "
                "for anti-leakage evaluation."
            ),
            config_patch={"require_cutoff_override": True},
            recommended=False,
        ),
    ]

    return {
        "round": 3,
        "title": "Verification, Citations & Scoring",
        "questions": [
            {
                "id": "verification_modules",
                "question": "Which verification modules should be active?",
                "is_multi_select": True,
                "options": _sort_recommended_first(verify_opts),
            },
            {
                "id": "citation_policy",
                "question": "Which cite-check audit policy fits this document?",
                "is_multi_select": False,
                "options": _sort_recommended_first(cite_opts),
            },
            {
                "id": "scoring_mode",
                "question": (
                    "Should the review stay non-scoring or add a rubric?"
                ),
                "is_multi_select": False,
                "options": _sort_recommended_first(scoring_opts),
            },
            {
                "id": "temporal_cutoff",
                "question": "Apply a historical literature cutoff date?",
                "is_multi_select": False,
                "options": _sort_recommended_first(cutoff_opts),
            },
        ],
    }


def get_review_questionnaire(
    doc_path: str | None = None,
    *,
    round_number: int | None = None,
    selected_backends: list[str] | None = None,
    doc_type: str | None = None,
    mode: str | None = None,
    api_base: str | None = None,
    assets_dir: pathlib.Path | None = None,
    discover_live_models: bool = True,
) -> dict[str, Any]:
    """Builds the declarative 3-round ``<ask-user>`` questionnaire payload.

    Args:
        doc_path: Optional path to the manuscript being reviewed.
        round_number: Optional single round filter (``1``, ``2``, or ``3``).
        selected_backends: Backends chosen in Round 2 for model sub-questions.
        doc_type: Optional document type hint.
        mode: Optional operating mode hint.
        api_base: Optional OpenAI-compatible API base URL for model discovery.
        assets_dir: Optional public assets directory override.
        discover_live_models: Whether to probe local CLI/HTTP discovery.

    Returns:
        Structured dictionary with ``rounds``, ``detected_outer_harness``,
        ``harness_rendering_hints``, and ``profile_summary``.
    """
    if round_number is not None and round_number not in (1, 2, 3):
        raise exceptions.ConfigError(
            f"round_number must be 1, 2, or 3; got {round_number!r}."
        )

    resolved = profiles.resolve_profile(assets_dir=assets_dir)
    defaults = resolved["values"].get("defaults") or {}
    cli_profiles = resolved["values"].get("cli_profiles") or {}

    eff_doc_type = doc_type or config.DEFAULT_DOC_TYPE
    if eff_doc_type not in config.VALID_DOC_TYPES:
        eff_doc_type = config.DEFAULT_DOC_TYPE
    eff_mode = (
        mode or str(defaults.get("operating_mode") or config.DEFAULT_MODE)
    ).lower()
    if eff_mode not in config.VALID_MODES:
        eff_mode = config.DEFAULT_MODE
    eff_exec = str(defaults.get("execution_mode") or "hybrid").lower()
    if eff_exec == "nested_cli":
        eff_exec = "multi_cli"
    eff_cite = str(
        defaults.get("citation_policy") or config.DEFAULT_CITE_POLICY
    )
    eff_scoring = str(defaults.get("scoring_mode") or "evidence_first")
    eff_format = str(
        defaults.get("review_format") or config.DEFAULT_REVIEW_FORMAT
    ).lower()
    if eff_format not in config.VALID_REVIEW_FORMATS:
        eff_format = config.DEFAULT_REVIEW_FORMAT

    all_rounds = [
        _build_round_1(
            default_doc_type=eff_doc_type,
            default_mode=eff_mode,
            default_exec_mode=eff_exec,
            default_review_format=eff_format,
            cli_profiles=cli_profiles if isinstance(cli_profiles, dict) else {},
        ),
        _build_round_2(
            doc_type=eff_doc_type,
            selected_backends=selected_backends,
            api_base=api_base,
            assets_dir=assets_dir,
            discover_live_models=discover_live_models,
        ),
        _build_round_3(
            default_cite_policy=eff_cite,
            default_scoring_mode=eff_scoring,
            assets_dir=assets_dir,
        ),
    ]
    selected_rounds = (
        [r for r in all_rounds if r["round"] == round_number]
        if round_number is not None
        else all_rounds
    )

    harness = detect_outer_harness()
    return {
        "ok": True,
        "schema_version": "1.0.0",
        "doc_path": doc_path,
        "detected_outer_harness": harness,
        "harness_rendering_hints": get_harness_rendering_hints(harness),
        "profile_summary": {
            "source": resolved["source"],
            "linked": resolved["linked"],
            "private_persona_packs": sorted(resolved["private_persona_packs"]),
            "private_rubrics": sorted(resolved["private_rubrics"]),
        },
        "rounds": selected_rounds,
    }


def _strip_rec_prefix(text: str) -> str:
    """Strips a leading ``(Recommended)`` prefix and normalizes whitespace."""
    cleaned = text.strip()
    if cleaned.lower().startswith(_RECOMMENDED_PREFIX.lower()):
        cleaned = cleaned[len(_RECOMMENDED_PREFIX) :].strip()
    return cleaned


def _match_option(
    raw_choice: str,
    options: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Matches a user selection by id, full label, or prefix-stripped label."""
    needle = _strip_rec_prefix(str(raw_choice)).lower()
    if not needle:
        return None
    for opt in options:
        opt_id = str(opt["id"]).strip().lower()
        full_label = str(opt["label"]).strip().lower()
        stripped_label = _strip_rec_prefix(str(opt["label"])).lower()
        if needle in (opt_id, full_label, stripped_label):
            return opt
    return None


def _apply_dotted_override(
    target: dict[str, Any],
    dotted_key: str,
    value: Any,
) -> None:
    """Applies a dotted override path (e.g. ``extra.anonymize``) to a dict."""
    parts = [p.strip() for p in dotted_key.split(".") if p.strip()]
    if not parts:
        return
    cursor: dict[str, Any] = target
    for key in parts[:-1]:
        existing = cursor.get(key)
        if not isinstance(existing, dict):
            existing = {}
            cursor[key] = existing
        cursor = existing
    cursor[parts[-1]] = value


def _estimate_doc_tokens_from_file(doc_path: pathlib.Path | str) -> int:
    """Estimates manuscript token count without running full PDF parsing."""
    path = pathlib.Path(doc_path).expanduser()
    if not path.is_file():
        return 6000
    try:
        if path.suffix.lower() in (".tex", ".md", ".markdown", ".txt"):
            raw_txt = path.read_text(encoding="utf-8", errors="replace")
            words = len(raw_txt.split())
            return max(200, int(words * 1.35))
        size_bytes = path.stat().st_size
        return max(1000, min(60_000, int(size_bytes / 12)))
    except OSError:
        return 6000


def configure_review(
    run_dir: pathlib.Path | str,
    doc_path: pathlib.Path | str,
    *,
    selections: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    profile: str | None = None,
    save_as_profile: str | None = None,
    dry_run: bool = False,
    doc_tokens: int | None = None,
    assets_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolves questionnaire selections into a validated ``run_config.json``.

    Args:
        run_dir: Destination run directory.
        doc_path: Path to the manuscript under review.
        selections: Mapping from question ID to chosen option ID, label, or
            list of choices (for multi-select questions).
        overrides: Optional dotted-path overrides (e.g. ``cutoff_date``,
            ``code_repo_path``, ``anonymize``).
        profile: Optional saved ``cli_profiles`` preset name from profile.yaml.
        save_as_profile: Optional name under which to record backend preset.
        dry_run: When ``True``, computes config & cost estimate without writing
            ``run_config.json``.
        doc_tokens: Optional precomputed manuscript token count.
        assets_dir: Optional public assets directory override.

    Returns:
        Dictionary containing ``ok``, ``dry_run``, ``run_config``,
        ``cost_estimate``, ``effective_summary``, ``launch_summary_lines``,
        and ``cli_command``.

    Raises:
        ConfigError: If resolved mode, doc_type, citation policy, cutoff_date,
            or rubric is invalid.
    """
    resolved_prof = profiles.resolve_profile(assets_dir=assets_dir)
    defaults = resolved_prof["values"].get("defaults") or {}
    cli_profiles = resolved_prof["values"].get("cli_profiles") or {}

    state: dict[str, Any] = {
        "doc_type": config.DEFAULT_DOC_TYPE,
        "mode": str(defaults.get("operating_mode") or config.DEFAULT_MODE),
        "execution_mode": str(defaults.get("execution_mode") or "hybrid"),
        "persona_pack": None,
        "cite_policy": str(
            defaults.get("citation_policy") or config.DEFAULT_CITE_POLICY
        ),
        "include_scoring": (
            str(defaults.get("scoring_mode") or "") == "opt_in_rubric"
        ),
        "rubric": defaults.get("default_rubric"),
        "review_format": str(
            defaults.get("review_format") or config.DEFAULT_REVIEW_FORMAT
        ),
        "custom_format_instructions": defaults.get(
            "custom_format_instructions"
        ),
        "enable_visuals": bool(defaults.get("enable_visuals", True)),
        "enable_code_audit": bool(defaults.get("enable_code_audit", True)),
        "enable_cite_check": True,
        "enable_external_literature": True,
        "anonymize": False,
        "cutoff_date": None,
        "code_repo_path": None,
        "bib_path": None,
        "backends_selected": [],
        "backend_models": {},
        "backend_efforts": {},
        "saved_profile": profile,
        "extra": {},
    }

    menu = get_review_questionnaire(
        doc_path=str(doc_path),
        assets_dir=assets_dir,
        discover_live_models=False,
    )
    questions_by_id: dict[str, dict[str, Any]] = {}
    for rnd in menu["rounds"]:
        for question in rnd["questions"]:
            questions_by_id[question["id"]] = question

    if selections:
        for q_id, raw_val in selections.items():
            if raw_val is None:
                continue
            question = questions_by_id.get(q_id)
            choices = (
                list(raw_val)
                if isinstance(raw_val, (list, tuple))
                else [raw_val]
            )
            if q_id == "verification_modules":
                state["enable_cite_check"] = False
                state["enable_visuals"] = False
                state["enable_code_audit"] = False
                state["enable_external_literature"] = False
            for choice in choices:
                matched = (
                    _match_option(str(choice), question["options"])
                    if question is not None
                    else None
                )
                if matched is not None:
                    for p_key, p_val in matched["config_patch"].items():
                        if p_key == "backends_add":
                            if p_val not in state["backends_selected"]:
                                state["backends_selected"].append(p_val)
                        elif "." in p_key:
                            _apply_dotted_override(state, p_key, p_val)
                        else:
                            state[p_key] = p_val
                else:
                    clean_choice = _strip_rec_prefix(str(choice))
                    if q_id.startswith("model_"):
                        bname = q_id[len("model_") :]
                        state["backend_models"][bname] = clean_choice
                    elif q_id.startswith("effort_"):
                        bname = q_id[len("effort_") :]
                        state["backend_efforts"][bname] = clean_choice
                    elif q_id == "operating_mode":
                        state["mode"] = clean_choice.lower()
                    elif q_id == "review_format":
                        lowered = clean_choice.lower()
                        if lowered in config.VALID_REVIEW_FORMATS:
                            state["review_format"] = lowered
                        else:
                            state["review_format"] = "custom"
                            state["custom_format_instructions"] = clean_choice
                    elif q_id in state:
                        state[q_id] = clean_choice

    # Apply saved CLI profile preset if requested.
    preset_name = state.get("saved_profile")
    preset_backends: list[models.BackendSpec] = []
    if preset_name:
        if (
            not isinstance(cli_profiles, dict)
            or preset_name not in cli_profiles
        ):
            raise exceptions.ConfigError(
                f"Saved CLI profile {preset_name!r} not found in profile.yaml.",
                details={"profile": preset_name},
            )
        preset = cli_profiles[preset_name]
        if isinstance(preset, dict):
            for b_item in preset.get("backends") or []:
                if isinstance(b_item, dict) and b_item.get("backend"):
                    b_eff = b_item.get("effort")
                    preset_backends.append(
                        models.BackendSpec(
                            backend=str(b_item["backend"]),
                            model=b_item.get("model"),
                            effort=b_eff,
                            api_base=b_item.get("api_base"),
                            timeout_seconds=config.timeout_for_effort(b_eff),
                        )
                    )

    if overrides:
        for dotted_key, override_val in overrides.items():
            if "." in dotted_key:
                _apply_dotted_override(state, dotted_key, override_val)
            else:
                state[dotted_key] = override_val

    # Normalize & validate key settings.
    doc_type = str(state["doc_type"]).strip().lower()
    if doc_type not in config.VALID_DOC_TYPES:
        raise exceptions.ConfigError(
            f"Invalid doc_type {doc_type!r}; expected one of "
            f"{config.VALID_DOC_TYPES}."
        )
    mode = config.get_mode_budget(str(state["mode"])).mode

    raw_exec = str(state["execution_mode"]).strip().lower()
    if raw_exec == "multi_cli":
        exec_mode_canonical: models.ExecutionMode = "nested_cli"
        exec_mode_schema = "multi_cli"
    elif raw_exec in ("host_native", "nested_cli", "hybrid"):
        exec_mode_canonical = raw_exec  # type: ignore[assignment]
        exec_mode_schema = "multi_cli" if raw_exec == "nested_cli" else raw_exec
    else:
        raise exceptions.ConfigError(
            f"Invalid execution_mode {raw_exec!r}; expected host_native, "
            "multi_cli/nested_cli, or hybrid."
        )

    cite_policy = str(state["cite_policy"]).strip().lower()
    if cite_policy not in config.VALID_CITE_POLICIES:
        raise exceptions.ConfigError(
            f"Invalid cite_policy {cite_policy!r}; expected one of "
            f"{config.VALID_CITE_POLICIES}."
        )

    raw_format = str(
        state.get("review_format") or config.DEFAULT_REVIEW_FORMAT
    ).strip()
    custom_fmt_instr = state.get("custom_format_instructions")
    if raw_format.lower() in config.VALID_REVIEW_FORMATS:
        review_format = raw_format.lower()
    elif " " in raw_format or len(raw_format) >= 24:
        review_format = "custom"
        if not custom_fmt_instr:
            custom_fmt_instr = raw_format
    else:
        raise exceptions.ConfigError(
            f"Invalid review_format {raw_format!r}; expected one of "
            f"{config.VALID_REVIEW_FORMATS} or a custom format description."
        )
    if custom_fmt_instr is not None:
        cleaned_instr = str(custom_fmt_instr).strip()
        custom_fmt_instr = cleaned_instr or None
        if custom_fmt_instr and review_format == "default":
            review_format = "custom"

    cutoff_date = state.get("cutoff_date")
    if cutoff_date is not None:
        cutoff_str = str(cutoff_date).strip()
        if not cutoff_str:
            cutoff_date = None
        elif not _ISO_DATE_RE.match(cutoff_str):
            raise exceptions.ConfigError(
                f"cutoff_date must be YYYY-MM-DD, got {cutoff_str!r}."
            )
        else:
            cutoff_date = cutoff_str

    include_scoring = bool(state.get("include_scoring", False))
    rubric = state.get("rubric")
    if include_scoring and rubric:
        if (
            profiles.resolve_rubric_path(str(rubric), assets_dir=assets_dir)
            is None
        ):
            raise exceptions.ConfigError(
                f"Requested scoring rubric {rubric!r} not found.",
                details={"rubric": rubric},
            )

    backends: list[models.BackendSpec] = list(preset_backends)
    if not backends:
        for bname in state["backends_selected"]:
            if bname == "host_native":
                continue
            b_model = state["backend_models"].get(bname)
            b_eff = state["backend_efforts"].get(bname, config.DEFAULT_EFFORT)
            backends.append(
                models.BackendSpec(
                    backend=bname,
                    model=b_model,
                    effort=b_eff,
                    timeout_seconds=config.timeout_for_effort(b_eff),
                )
            )

    persona_pack = str(state.get("persona_pack") or doc_type)
    extra_meta = dict(state.get("extra") or {})
    extra_meta.update(
        {
            "execution_mode_schema": exec_mode_schema,
            "enable_visuals": bool(state["enable_visuals"]),
            "enable_code_audit": bool(state["enable_code_audit"]),
            "enable_cite_check": bool(state["enable_cite_check"]),
            "enable_external_literature": bool(
                state["enable_external_literature"]
            ),
            "save_as_profile": save_as_profile,
        }
    )

    review_cfg = models.ReviewConfig(
        run_dir=str(pathlib.Path(run_dir).expanduser()),
        doc_path=str(pathlib.Path(doc_path).expanduser()),
        doc_type=doc_type,
        mode=mode,
        execution_mode=exec_mode_canonical,
        persona_pack=persona_pack,
        code_repo_path=(
            str(pathlib.Path(state["code_repo_path"]).expanduser())
            if state.get("code_repo_path")
            else None
        ),
        bib_path=(
            str(pathlib.Path(state["bib_path"]).expanduser())
            if state.get("bib_path")
            else None
        ),
        cutoff_date=cutoff_date,
        cite_policy=cite_policy,
        include_scoring=include_scoring,
        rubric=str(rubric) if rubric else None,
        review_format=review_format,
        custom_format_instructions=custom_fmt_instr,
        anonymize=bool(state.get("anonymize", False)),
        backends=backends,
        profile_source=resolved_prof["source"],
        extra=extra_meta,
    )

    est_tokens = (
        int(doc_tokens)
        if doc_tokens is not None
        else _estimate_doc_tokens_from_file(doc_path)
    )
    cost_estimate = config.estimate_run_budget(
        mode,
        doc_tokens=est_tokens,
        has_visuals=bool(state["enable_visuals"]),
        has_code=bool(state["enable_code_audit"] and review_cfg.code_repo_path),
        include_scoring=include_scoring,
    )

    config_path: str | None = None
    if not dry_run:
        persistence.ensure_run_dir(run_dir)
        written = persistence.atomic_write_json(
            persistence.run_file_path(run_dir, "run_config"),
            review_cfg,
        )
        config_path = str(written)

    launch_lines = [
        (
            f"Target: {pathlib.Path(doc_path).name} ({doc_type}) | "
            f"Mode: {mode} ({exec_mode_schema}) | Pack: {persona_pack} | "
            f"Format: {review_format}"
        ),
        (
            f"Checks: cite-check={cite_policy}, "
            f"visuals={extra_meta['enable_visuals']}, "
            f"code={extra_meta['enable_code_audit']}, "
            f"scoring={rubric if include_scoring else 'off'}"
        ),
        (
            f"Budget: ~{cost_estimate['estimated_total_calls']} calls "
            f"(ceiling {cost_estimate['hard_call_ceiling']}), "
            f"est. {cost_estimate['wall_clock_range_s'][0]}-"
            f"{cost_estimate['wall_clock_range_s'][1]}s"
        ),
    ]

    cli_cmd = (
        f"python harness/deep-review/mcp/server.py call configure_review "
        f'\'{{"run_dir": "{review_cfg.run_dir}", '
        f'"doc_path": "{review_cfg.doc_path}"}}\''
    )

    return {
        "ok": True,
        "dry_run": dry_run,
        "config_path": config_path,
        "run_config": review_cfg.to_dict(),
        "cost_estimate": cost_estimate,
        "effective_summary": " | ".join(launch_lines),
        "launch_summary_lines": launch_lines,
        "cli_command": cli_cmd,
    }
