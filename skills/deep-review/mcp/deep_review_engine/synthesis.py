"""Anti-committee-soup synthesis, anchored comments, and opt-in scorecards.

Compiles a verified ``ledger.json`` into:
- ``review.md``: structured dialectic report preserving orthogonal persona
  attributions, disagreements, prompt-injection alerts, and explicit
  Verification Coverage Appendix (never certifying AI prose/voice).
- ``anchored_comments.json``: up to 300 W3C ``TextQuoteSelector`` / line / PDF
  anchored review comments for downstream annotation viewers.
- ``scorecard.json`` (opt-in only): post-ledger calibrated venue scorecard
  enforcing rubric fatal-flaw ceilings and score-rationale consistency lint.
"""

from __future__ import annotations

import pathlib
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import persistence
from deep_review_engine import profiles

_SEVERITY_SECTIONS: tuple[tuple[str, str], ...] = (
    ("CRITICAL", "Critical Findings"),
    ("MAJOR", "Major Findings"),
    ("MINOR", "Minor Findings"),
    ("SUGGESTION", "Suggestions"),
)


def _select_triage_band(
    score: float,
    triage_bands: list[dict[str, Any]],
) -> str:
    """Selects the highest matching rubric triage band for ``score``."""
    ordered = sorted(
        triage_bands,
        key=lambda b: float(b.get("min_score", 0.0)),
        reverse=True,
    )
    for band in ordered:
        if score >= float(band.get("min_score", 0.0)):
            return str(band.get("band") or "Unspecified")
    if ordered:
        return str(ordered[-1].get("band") or "Reject")
    return "Unspecified"


def _derive_baseline_persona_scores(
    ledger: dict[str, Any],
    rubric: dict[str, Any],
) -> list[dict[str, Any]]:
    """Derives a conservative deterministic baseline scorecard from ledger."""
    scale_min = float(rubric.get("scale_min", 1))
    scale_max = float(rubric.get("scale_max", 10))
    span = max(1.0, scale_max - scale_min)
    rules = rubric.get("consistency_rules") or {}

    findings = ledger.get("verified_findings") or []
    criticals = [
        f
        for f in findings
        if f.get("verdict") == "CONFIRMED"
        and f.get("final_severity") == "CRITICAL"
    ]
    majors = [
        f
        for f in findings
        if f.get("verdict") == "CONFIRMED"
        and f.get("final_severity") == "MAJOR"
    ]
    minors = [
        f
        for f in findings
        if f.get("final_severity") in ("MINOR", "SUGGESTION")
    ]

    penalty = 0.35 * len(criticals) + 0.14 * len(majors) + 0.03 * len(minors)
    raw_overall = max(
        scale_min,
        round(scale_max - min(0.85, penalty) * span, 2),
    )
    if criticals and "max_overall_if_confirmed_critical" in rules:
        raw_overall = min(
            raw_overall,
            float(rules["max_overall_if_confirmed_critical"]),
        )
    if len(majors) >= 3 and "max_overall_if_three_or_more_major" in rules:
        raw_overall = min(
            raw_overall,
            float(rules["max_overall_if_three_or_more_major"]),
        )

    cited_ids = [
        str(f["cluster_id"])
        for f in (criticals + majors + minors)[:10]
        if f.get("cluster_id")
    ]
    dims: dict[str, float] = {}
    for dim in rubric.get("dimensions") or []:
        d_id = str(dim["id"])
        d_min = float(dim.get("scale_min", scale_min))
        d_max = float(dim.get("scale_max", scale_max))
        frac = (raw_overall - scale_min) / span
        dims[d_id] = round(d_min + frac * (d_max - d_min), 2)
    if not dims:
        dims["overall"] = raw_overall

    band = _select_triage_band(raw_overall, rubric.get("triage_bands") or [])
    rationale = (
        f"Post-ledger score grounded in {len(criticals)} confirmed CRITICAL, "
        f"{len(majors)} confirmed MAJOR, and {len(minors)} MINOR/SUGGESTION "
        f"finding(s)."
    )
    if cited_ids:
        rationale = f"{rationale} Key ledger IDs: {', '.join(cited_ids)}."

    return [
        {
            "persona_id": "ledger_calibrated_panel",
            "dimensions": dims,
            "overall_score": raw_overall,
            "confidence": 4 if findings else 3,
            "triage_band": band,
            "cited_ledger_ids": cited_ids,
            "rationale": rationale,
        }
    ]


def compute_optional_scorecard(
    ledger: dict[str, Any],
    rubric_name: str,
    *,
    persona_scores: list[dict[str, Any]] | None = None,
    run_dir: pathlib.Path | str | None = None,
    assets_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Computes and consistency-lints an opt-in post-ledger venue scorecard.

    Args:
        ledger: Verified ``ReviewLedger`` dictionary.
        rubric_name: Rubric stem (e.g. ``iclr_neurips``) or YAML file path.
        persona_scores: Optional list of per-persona score dicts; if omitted,
            derives a conservative deterministic baseline from ``ledger``.
        run_dir: Optional run directory where ``scorecard.json`` is persisted.
        assets_dir: Optional public assets directory override.

    Returns:
        Schema-compliant ``OptionalVenueScorecard`` dictionary.

    Raises:
        ConfigError: If ``rubric_name`` cannot be resolved or parsed.
    """
    rubric_path = profiles.resolve_rubric_path(
        rubric_name,
        assets_dir=assets_dir,
    )
    if rubric_path is None:
        raise exceptions.ConfigError(
            f"Venue scoring rubric {rubric_name!r} not found.",
            details={"rubric_name": rubric_name},
        )
    rubric = persistence.read_yaml(rubric_path)
    if not isinstance(rubric, dict):
        raise exceptions.ConfigError(
            f"Rubric YAML {rubric_path} must be a mapping."
        )

    scale_min = float(rubric.get("scale_min", 1))
    scale_max = float(rubric.get("scale_max", 10))
    span = max(1e-6, scale_max - scale_min)
    rules = rubric.get("consistency_rules") or {}

    scores = (
        list(persona_scores)
        if persona_scores
        else _derive_baseline_persona_scores(ledger, rubric)
    )

    findings = ledger.get("verified_findings") or []
    valid_ids = {str(f["cluster_id"]) for f in findings if f.get("cluster_id")}
    fatal_cats = set(rules.get("fatal_categories") or [])
    confirmed_criticals = [
        f
        for f in findings
        if f.get("verdict") == "CONFIRMED"
        and f.get("final_severity") == "CRITICAL"
    ]
    confirmed_fatal_criticals = [
        f
        for f in confirmed_criticals
        if not fatal_cats or f.get("category") in fatal_cats
    ]
    confirmed_majors = [
        f
        for f in findings
        if f.get("verdict") == "CONFIRMED"
        and f.get("final_severity") == "MAJOR"
    ]

    warnings: list[str] = []
    crit_cap = rules.get("max_overall_if_confirmed_critical")
    major_cap = rules.get("max_overall_if_three_or_more_major")
    req_frac = float(rules.get("require_ledger_id_below_fraction", 0.70))
    flag_empty_reject = bool(
        rules.get("flag_reject_if_zero_critical_and_major", True)
    )
    low_threshold = scale_min + req_frac * span

    overall_values: list[float] = []
    for entry in scores:
        pid = str(entry.get("persona_id") or "unknown")
        overall = float(entry["overall_score"])
        overall_values.append(overall)
        cited = [str(cid) for cid in (entry.get("cited_ledger_ids") or [])]

        if overall < scale_min or overall > scale_max:
            warnings.append(
                f"Persona '{pid}' overall_score {overall} outside rubric "
                f"range [{scale_min}, {scale_max}]."
            )

        unknown_ids = [cid for cid in cited if cid not in valid_ids]
        if unknown_ids:
            warnings.append(
                f"Persona '{pid}' cites unknown ledger ID(s): {unknown_ids}."
            )

        if confirmed_fatal_criticals and crit_cap is not None:
            if overall > float(crit_cap):
                warnings.append(
                    f"Fatal-flaw ceiling violated by '{pid}': overall_score "
                    f"{overall} exceeds max {crit_cap} with "
                    f"{len(confirmed_fatal_criticals)} confirmed CRITICAL "
                    "finding(s)."
                )

        if len(confirmed_majors) >= 3 and major_cap is not None:
            if overall > float(major_cap):
                warnings.append(
                    f"Major-flaw ceiling violated by '{pid}': overall_score "
                    f"{overall} exceeds max {major_cap} with "
                    f"{len(confirmed_majors)} confirmed MAJOR finding(s)."
                )

        if overall < low_threshold and not cited:
            warnings.append(
                f"Persona '{pid}' gave low overall_score {overall} "
                f"(< {low_threshold:.2f}) without citing any F-NNN ledger ID."
            )

        triage_band = str(entry.get("triage_band") or "").lower()
        if (
            flag_empty_reject
            and not confirmed_criticals
            and not confirmed_majors
            and ("reject" in triage_band or "unfavorable" in triage_band)
        ):
            warnings.append(
                f"Persona '{pid}' assigned reject/unfavorable band "
                f"({entry.get('triage_band')}) despite zero confirmed "
                "CRITICAL/MAJOR findings."
            )

    composite = round(sum(overall_values) / max(1, len(overall_values)), 2)
    scorecard: dict[str, Any] = {
        "schema_version": "1.0.0",
        "rubric_id": str(rubric.get("rubric_id") or rubric_path.stem),
        "scale_min": scale_min,
        "scale_max": scale_max,
        "persona_scores": scores,
        "composite_mean": composite,
        "consistency_check_passed": len(warnings) == 0,
        "consistency_warnings": warnings,
    }

    if run_dir is not None:
        rdir = persistence.ensure_run_dir(run_dir)
        persistence.atomic_write_json(
            persistence.run_file_path(rdir, "scorecard"),
            scorecard,
        )

    return scorecard


def _build_anchored_comments(
    ledger: dict[str, Any],
    *,
    max_comments: int,
) -> list[dict[str, Any]]:
    """Compiles verified ledger findings into W3C-anchored comment items."""
    comments: list[dict[str, Any]] = []
    for idx, finding in enumerate(
        (ledger.get("verified_findings") or [])[: max(1, max_comments)],
        start=1,
    ):
        anchor = finding.get("anchor") or {}
        ver = finding.get("verification") or {}
        comments.append(
            {
                "comment_id": f"CMT-{idx:03d}",
                "cluster_id": finding["cluster_id"],
                "severity": finding["final_severity"],
                "verdict": finding["verdict"],
                "category": finding["category"],
                "title": finding["title"],
                "raising_agents": list(finding.get("raising_agents") or []),
                "body": (
                    f"{finding['failure_mechanism']}\n\n"
                    f"Minimal fix: {finding['minimal_fix']}"
                ),
                "minimal_fix": finding["minimal_fix"],
                "suggestedEdit": finding.get("suggested_edit"),
                "location": {
                    "location_type": anchor.get("location_type"),
                    "file_path": anchor.get("file_path"),
                    "section_label": anchor.get("section_label"),
                    "page_number": anchor.get("page_number"),
                    "first_line": anchor.get("first_line"),
                    "last_line": anchor.get("last_line"),
                    "coordinate_tag": anchor.get("coordinate_tag"),
                    "figure_or_table_id": anchor.get("figure_or_table_id"),
                },
                "selector": {
                    "type": "TextQuoteSelector",
                    "exact": anchor.get("exact_quote", ""),
                    "prefix": anchor.get("prefix"),
                    "suffix": anchor.get("suffix"),
                },
                "anchor_verified": bool(ver.get("anchor_verified")),
            }
        )
    return comments


def _render_review_markdown(
    ledger: dict[str, Any],
    *,
    scorecard: dict[str, Any] | None = None,
) -> str:
    """Renders the anti-committee-soup dialectic Markdown report."""
    lines: list[str] = [
        "# Deep Technical Review",
        "",
        "## Summary of Work",
        str(ledger.get("summary_of_work") or ""),
        "",
    ]

    inj = ledger.get("injection_warnings") or []
    if inj:
        lines.extend(
            [
                "## Security & Prompt-Injection Alerts",
                "",
                "Suspicious hidden text or imperative reviewer directives "
                "were detected during ingestion and quarantined:",
                "",
            ]
        )
        for item in inj:
            lines.append(
                f"- **[{item.get('signal_type')}]** ({item.get('location')}): "
                f"`{item.get('excerpt')}`"
            )
        lines.append("")

    findings = ledger.get("verified_findings") or []
    for sev, heading in _SEVERITY_SECTIONS:
        bucket = [f for f in findings if f.get("final_severity") == sev]
        lines.append(f"## {heading} ({len(bucket)})")
        lines.append("")
        if not bucket:
            lines.append("None found.")
            lines.append("")
            continue
        for item in bucket:
            anchor = item.get("anchor") or {}
            ver = item.get("verification") or {}
            ev = item.get("evidence") or {}
            agents = ", ".join(item.get("raising_agents") or [])
            lines.extend(
                [
                    f"### {item['cluster_id']}: {item['title']} "
                    f"[{item['final_severity']} / {item['verdict']}]",
                    f"- **Category:** `{item['category']}`",
                    f"- **Raised by:** {agents}",
                    f"- **Anchor:** {anchor.get('section_label', 'N/A')} "
                    f"(`{anchor.get('location_type', 'text_lines')}`)",
                    f"- **Quote:** > {anchor.get('exact_quote', '')}",
                    f"- **Claim under review:** {item['claim_under_review']}",
                    f"- **Failure mechanism:** {item['failure_mechanism']}",
                    f"- **Evidence ({ev.get('evidence_type', 'internal')}):** "
                    f"{ev.get('summary', '')}",
                    f"- **Minimal fix:** {item['minimal_fix']}",
                    f"- **Skeptical Verifier disproof attempt:** "
                    f"{ver.get('disproof_attempt', '')} "
                    f"(rationale: {ver.get('rationale', '')})",
                    "",
                ]
            )

    disagreements = ledger.get("disagreements") or []
    lines.append("## Preserved Persona Disagreements")
    lines.append("")
    if not disagreements:
        lines.append("No unresolved inter-persona disagreements recorded.")
        lines.append("")
    else:
        for dis in disagreements:
            lines.append(f"### {dis.get('topic', 'Disagreement')}")
            for pos in dis.get("positions") or []:
                lines.append(
                    f"- **{pos.get('persona_id')}** ({pos.get('stance')}): "
                    f"{pos.get('reasoning')}"
                )
            lines.append(
                f"- **Arbitration:** {dis.get('arbitration_recommendation')}"
            )
            lines.append("")

    gaps = ledger.get("unverified_gaps") or []
    lines.append("## Unverified Coverage Gaps")
    lines.append("")
    if not gaps:
        lines.append("None recorded.")
        lines.append("")
    else:
        for gap in gaps:
            lines.append(f"- [UNVERIFIED] {gap}")
        lines.append("")

    if scorecard is not None:
        lines.extend(
            [
                "## Opt-In Venue Scorecard (Post-Ledger)",
                "",
                f"- **Rubric:** `{scorecard['rubric_id']}` "
                f"(scale {scorecard['scale_min']}–{scorecard['scale_max']})",
                f"- **Composite mean:** {scorecard['composite_mean']}",
                f"- **Consistency check passed:** "
                f"{scorecard['consistency_check_passed']}",
                "",
            ]
        )
        for warning in scorecard.get("consistency_warnings") or []:
            lines.append(f"- **Consistency warning:** {warning}")
        if scorecard.get("consistency_warnings"):
            lines.append("")

    cov = ledger.get("audit_coverage") or {}
    lines.extend(
        [
            "## Verification Coverage Appendix",
            "",
            f"- **Operating / Execution Mode:** "
            f"`{ledger.get('operating_mode')}` / "
            f"`{ledger.get('execution_mode')}`",
            f"- **Segments Reviewed:** {cov.get('segments_reviewed', 0)} / "
            f"{cov.get('segments_total', 0)}",
            f"- **Personas Completed:** "
            f"{', '.join(cov.get('personas_completed') or []) or 'none'}",
            f"- **Visual Pages Checked:** {cov.get('visual_pages_checked', 0)}",
            f"- **Code Files Checked:** {cov.get('code_files_checked', 0)}",
            f"- **Cite-Check Status:** `{cov.get('cite_check_status')}`",
            f"- **External Search Status:** "
            f"`{cov.get('external_search_status')}`",
            f"- **Verifier Batches Run:** {cov.get('verifier_batches_run', 0)}",
            f"- **Refuted Candidates Filtered:** "
            f"{ledger.get('refuted_candidates_count', 0)}",
            "",
        ]
    )
    return "\n".join(lines)


def synthesize_report(
    run_dir: pathlib.Path | str,
    *,
    ledger: dict[str, Any] | None = None,
    include_scoring: bool = False,
    rubric_name: str | None = None,
    persona_scores: list[dict[str, Any]] | None = None,
    max_comments: int = config.DEFAULT_MAX_ANCHORED_COMMENTS,
    assets_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Synthesizes review.md, anchored_comments.json, and optional scorecard.

    Args:
        run_dir: Run directory containing ``ledger.json``.
        ledger: Optional pre-loaded ``ReviewLedger`` dict (loaded from
            ``ledger.json`` if omitted).
        include_scoring: Whether to compute post-ledger ``scorecard.json``.
        rubric_name: Rubric identifier required when ``include_scoring=True``.
        persona_scores: Optional explicit persona score records for scoring.
        max_comments: Maximum anchored comments to emit (default 300).
        assets_dir: Optional public assets directory override.

    Returns:
        Summary dictionary with artifact paths, severity counts, and optional
        scorecard.

    Raises:
        LedgerError: If ``ledger.json`` is missing or malformed.
    """
    rdir = persistence.ensure_run_dir(run_dir)
    if ledger is None:
        ledger_path = persistence.run_file_path(rdir, "ledger")
        if not ledger_path.is_file():
            raise exceptions.LedgerError(
                f"Cannot synthesize report: missing {ledger_path}."
            )
        loaded = persistence.read_json(ledger_path)
        if not isinstance(loaded, dict):
            raise exceptions.LedgerError("ledger.json must be a JSON object.")
        ledger = loaded

    scorecard: dict[str, Any] | None = None
    scorecard_path: str | None = None
    if include_scoring:
        eff_rubric = rubric_name or "iclr_neurips"
        scorecard = compute_optional_scorecard(
            ledger,
            eff_rubric,
            persona_scores=persona_scores,
            run_dir=rdir,
            assets_dir=assets_dir,
        )
        scorecard_path = str(persistence.run_file_path(rdir, "scorecard"))

    review_md = _render_review_markdown(ledger, scorecard=scorecard)
    review_path = persistence.atomic_write_text(
        persistence.run_file_path(rdir, "review"),
        review_md,
    )

    comments = _build_anchored_comments(ledger, max_comments=max_comments)
    comments_payload = {
        "schema_version": "1.0.0",
        "document_fingerprint": ledger.get("document_fingerprint", ""),
        "comment_count": len(comments),
        "comments": comments,
    }
    comments_path = persistence.atomic_write_json(
        persistence.run_file_path(rdir, "anchored_comments"),
        comments_payload,
    )

    counts = {
        sev: sum(
            1
            for f in (ledger.get("verified_findings") or [])
            if f.get("final_severity") == sev
        )
        for sev, _ in _SEVERITY_SECTIONS
    }

    return {
        "ok": True,
        "review_path": str(review_path),
        "anchored_comments_path": str(comments_path),
        "scorecard_path": scorecard_path,
        "comment_count": len(comments),
        "severity_counts": counts,
        "scorecard": scorecard,
    }
