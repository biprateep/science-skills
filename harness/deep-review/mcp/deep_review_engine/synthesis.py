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

_MAJOR_THEME_MAP: dict[str, str] = {
    "method_or_assumption_flaw": "Methodology & Experimental Design",
    "empirical_or_baseline_gap": "Methodology & Experimental Design",
    "code_equation_mismatch": "Methodology & Experimental Design",
    "proof_or_math_error": "Mathematical & Statistical Rigor",
    "statistical_or_uq_flaw": "Mathematical & Statistical Rigor",
    "novelty_or_prior_art_omission": "Literature, Novelty & Citations",
    "citation_integrity": "Literature, Novelty & Citations",
    "claim_exceeds_evidence": "Claims, Scope & Evidence",
    "figure_table_contradiction": "Figures, Tables & Reproducibility",
    "reproducibility_gap": "Figures, Tables & Reproducibility",
    "prerequisite_or_definition_gap": "Clarity, Framing & Integrity",
    "internal_inconsistency_or_promise": "Clarity, Framing & Integrity",
    "duplication_or_balance": "Clarity, Framing & Integrity",
    "layout_or_hygiene": "Figures, Tables & Reproducibility",
    "prompt_injection_or_integrity": "Security & Manuscript Integrity",
}

_THEME_ORDER: tuple[str, ...] = (
    "Security & Manuscript Integrity",
    "Mathematical & Statistical Rigor",
    "Methodology & Experimental Design",
    "Claims, Scope & Evidence",
    "Literature, Novelty & Citations",
    "Figures, Tables & Reproducibility",
    "Clarity, Framing & Integrity",
    "Other Major Concerns",
)

_OVERVIEW_BY_SCORE: dict[int, tuple[str, str]] = {
    score: (label, desc) for score, label, desc in config.OVERVIEW_SCORE_SCALE
}


def _clean_prose(text: str) -> str:
    """Removes PDF extraction artifacts (e.g. U+FFFE) and normalizes spaces."""
    cleaned = text.replace("\ufffe", "-").replace("\u00ad", "")
    return " ".join(cleaned.split()).strip()


def _format_location_ref(anchor: dict[str, Any]) -> str:
    """Formats a concise section/page/line reference string for an anchor."""
    parts: list[str] = []
    sec = str(anchor.get("section_label") or "").strip()
    if sec and sec.lower() != "n/a":
        parts.append(sec)
    fig_id = str(anchor.get("figure_or_table_id") or "").strip()
    if fig_id and fig_id.lower() not in sec.lower():
        parts.append(fig_id)
    page_no = anchor.get("page_number")
    if page_no is not None:
        parts.append(f"p. {page_no}")
    first_line = anchor.get("first_line")
    last_line = anchor.get("last_line")
    if first_line is not None and last_line is not None:
        if int(first_line) == int(last_line):
            parts.append(f"Line {int(first_line)}")
        else:
            parts.append(f"Lines {int(first_line)}–{int(last_line)}")
    elif first_line is not None:
        parts.append(f"Line {int(first_line)}")
    elif anchor.get("file_path"):
        parts.append(str(anchor["file_path"]))
    return ", ".join(parts) if parts else "Document-wide"


def _minor_sort_key(finding: dict[str, Any]) -> tuple[int, int, str, str]:
    """Orders minor concerns cleanly in manuscript reading order."""
    anchor = finding.get("anchor") or {}
    page = anchor.get("page_number")
    line = anchor.get("first_line")
    return (
        int(page) if isinstance(page, int) else 999999,
        int(line) if isinstance(line, int) else 999999,
        str(anchor.get("section_label") or ""),
        str(finding.get("cluster_id") or ""),
    )


def compute_overview_assessment(ledger: dict[str, Any]) -> dict[str, Any]:
    """Computes the 6-level descriptive overview score and evidence confidence.

    Enforces post-ledger consistency rules so confirmed CRITICAL or widespread
    MAJOR defects cannot receive an unqualified direct-accept rating, and
    estimates confidence strictly from the verification evidence actually used
    and any explicit ``[UNVERIFIED]`` coverage gaps.

    Args:
        ledger: Verified ``ReviewLedger`` dictionary.

    Returns:
        Dictionary with ``score`` (1-6), ``label``, ``description``,
        ``rationale``, ``confidence_score`` (1-5), ``confidence_label``,
        ``confidence_rationale``, ``evidence_used``, and ``evidence_gaps``.
    """
    findings = ledger.get("verified_findings") or []
    confirmed_criticals = [
        f
        for f in findings
        if f.get("verdict") == "CONFIRMED"
        and f.get("final_severity") == "CRITICAL"
    ]
    confirmed_majors = [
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

    # Determine post-ledger ceiling and default descriptive score (1..6).
    n_crit = len(confirmed_criticals)
    n_maj = len(confirmed_majors)
    n_min = len(minors)

    if n_crit >= 3 or (n_crit >= 2 and n_maj >= 5):
        derived_score = 1
        ceiling = 2
    elif n_crit >= 2:
        derived_score = 2
        ceiling = 3
    elif n_crit == 1:
        derived_score = 3 if n_maj <= 4 else 2
        ceiling = 3
    elif n_maj >= 4:
        derived_score = 3
        ceiling = 3
    elif n_maj >= 1:
        derived_score = 3 if n_maj >= 2 else 4
        ceiling = 4
    elif n_min >= 3:
        derived_score = 4
        ceiling = 5
    else:
        derived_score = 5
        ceiling = 6

    provided = ledger.get("overview_assessment")
    if isinstance(provided, dict) and isinstance(provided.get("score"), int):
        raw_score = max(1, min(6, int(provided["score"])))
        final_score = min(raw_score, ceiling)
        rationale = str(provided.get("rationale") or "").strip()
        if raw_score > ceiling:
            rationale = (
                f"{rationale} (Capped from {raw_score}/6 to {final_score}/6 "
                f"due to {n_crit} confirmed critical and {n_maj} major "
                "findings.)"
            ).strip()
    else:
        final_score = derived_score
        rationale = ""

    label, desc = _OVERVIEW_BY_SCORE[final_score]
    if not rationale:
        if n_crit == 0 and n_maj == 0:
            rationale = (
                f"No critical or major flaws were verified ({n_min} minor "
                "localized item(s) identified)."
            )
        else:
            rationale = (
                f"Grounded in {n_crit} verified critical, {n_maj} major, and "
                f"{n_min} minor finding(s) from the post-verification ledger."
            )

    # Estimate confidence strictly from evidence actually used to judge paper.
    cov = ledger.get("audit_coverage") or {}
    gaps = [str(g).strip() for g in (ledger.get("unverified_gaps") or []) if g]
    evidence_used: list[str] = []
    evidence_gaps: list[str] = list(gaps)

    seg_rev = int(cov.get("segments_reviewed", 0) or 0)
    seg_tot = int(cov.get("segments_total", 0) or 0)
    vis_pages = int(cov.get("visual_pages_checked", 0) or 0)
    code_files = int(cov.get("code_files_checked", 0) or 0)
    cite_stat = str(cov.get("cite_check_status") or "")
    ext_stat = str(cov.get("external_search_status") or "")
    batches = int(cov.get("verifier_batches_run", 0) or 0)

    points = 1.0
    if seg_tot > 0 and seg_rev >= seg_tot:
        points += 1.0
        evidence_used.append(
            f"full-manuscript segmented review ({seg_rev}/{seg_tot} segments)"
        )
    elif seg_rev > 0:
        points += 0.5
        evidence_used.append(
            f"partial segmented review ({seg_rev}/{max(seg_rev, seg_tot)})"
        )
    if vis_pages > 0:
        points += 0.75
        evidence_used.append(f"visual inspection of {vis_pages} page(s)")
    if cite_stat in ("ran_exploratory", "ran_submission_ready"):
        points += 0.75
        evidence_used.append(f"citation verification ({cite_stat})")
    elif cite_stat == "blocked_unavailable":
        evidence_gaps.append("citation verification was unavailable")
    if ext_stat == "ran_live_apis":
        points += 0.75
        evidence_used.append("live external literature & baseline search")
    elif ext_stat == "offline_unverified":
        evidence_gaps.append("live external literature search did not run")
    if code_files > 0:
        points += 0.75
        evidence_used.append(
            f"companion-code inspection ({code_files} file(s))"
        )
    if batches > 0:
        evidence_used.append(f"{batches} skeptical-verifier disproof batch(es)")

    if findings:
        anchored = sum(
            1
            for f in findings
            if (f.get("verification") or {}).get("anchor_verified")
        )
        if anchored == len(findings):
            evidence_used.append(
                f"100% deterministic anchor match ({anchored}/{len(findings)})"
            )
        elif anchored < len(findings):
            points -= 0.5
            evidence_gaps.append(
                f"{len(findings) - anchored} finding(s) lacked exact anchor"
            )

    # Deduplicate evidence_gaps while preserving order.
    dedup_gaps: list[str] = []
    for item in evidence_gaps:
        if item and item not in dedup_gaps:
            dedup_gaps.append(item)

    if dedup_gaps:
        points -= min(1.5, 0.35 * len(dedup_gaps))

    conf_score = max(1, min(5, int(round(points))))
    if isinstance(provided, dict) and isinstance(
        provided.get("confidence_score"), int
    ):
        conf_score = max(1, min(5, int(provided["confidence_score"])))
    conf_label = config.CONFIDENCE_LEVELS[conf_score]

    if (
        isinstance(provided, dict)
        and str(provided.get("confidence_rationale") or "").strip()
    ):
        conf_rationale = str(provided["confidence_rationale"]).strip()
    else:
        used_str = (
            ", ".join(evidence_used)
            if evidence_used
            else "manuscript text inspection"
        )
        if dedup_gaps:
            gap_str = "; ".join(dedup_gaps[:3])
            conf_rationale = (
                f"Based on {used_str}. Tempered by unverified gaps: {gap_str}."
            )
        else:
            conf_rationale = f"Based on {used_str}, with no major audit gaps."

    return {
        "score": final_score,
        "label": label,
        "description": desc,
        "rationale": rationale,
        "confidence_score": conf_score,
        "confidence_label": conf_label,
        "confidence_rationale": conf_rationale,
        "evidence_used": evidence_used,
        "evidence_gaps": dedup_gaps,
    }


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


def _render_technical_ledger_markdown(
    ledger: dict[str, Any],
    *,
    scorecard: dict[str, Any] | None = None,
) -> str:
    """Renders the legacy technical Claim-Evidence-Risk ledger report."""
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


def _line_numbering_note(
    ledger: dict[str, Any],
    doc_map: dict[str, Any] | None,
) -> str:
    """Builds a concise reader note explaining line-number references."""
    ln = ledger.get("line_numbering") or (doc_map or {}).get("line_numbering")
    if not isinstance(ln, dict) or not ln:
        return ""
    mode = str(ln.get("mode") or "")
    scope = str(ln.get("numbering_scope") or "continuous")
    if mode == "printed" or ln.get("has_printed_line_numbers"):
        scope_label = "per-page" if scope == "per_page" else "continuous"
        return (
            f"*Line references below match the manuscript's printed "
            f"{scope_label} PDF line numbers.*"
        )
    if mode == "superimposed" and ln.get("numbered_pdf_path"):
        num_path = pathlib.Path(str(ln["numbered_pdf_path"]))
        return (
            f"*The original PDF had no printed line numbers; line references "
            f"below match the superimposed margin line numbers in "
            f"`{num_path.name}` (`{num_path}`).*"
        )
    return ""


def _render_default_referee_markdown(
    ledger: dict[str, Any],
    *,
    overview: dict[str, Any],
    scorecard: dict[str, Any] | None = None,
    doc_map: dict[str, Any] | None = None,
    custom_format_instructions: str | None = None,
) -> str:
    """Renders the clean, readable Default Referee Report Markdown."""
    doc_title = str((doc_map or {}).get("title") or "").strip()
    heading = f"# Peer Review: {doc_title}" if doc_title else "# Peer Review"
    lines: list[str] = [heading, ""]

    ln_note = _line_numbering_note(ledger, doc_map)
    if ln_note:
        lines.extend([ln_note, ""])

    if custom_format_instructions:
        lines.extend(
            [
                f"> **Requested Custom Format:** "
                f"{_clean_prose(custom_format_instructions)}",
                "",
            ]
        )

    # 1. Short Summary (about, strengths, weaknesses)
    lines.extend(
        [
            "## Summary",
            "",
            _clean_prose(str(ledger.get("summary_of_work") or "")),
            "",
        ]
    )

    findings = ledger.get("verified_findings") or []
    major_items = [
        f for f in findings if f.get("final_severity") in ("CRITICAL", "MAJOR")
    ]
    minor_items = [
        f
        for f in findings
        if f.get("final_severity") in ("MINOR", "SUGGESTION")
    ]

    strengths = [
        _clean_prose(str(s))
        for s in (ledger.get("strengths") or [])
        if str(s).strip()
    ]
    weaknesses = [
        _clean_prose(str(w))
        for w in (ledger.get("weaknesses") or [])
        if str(w).strip()
    ]
    if not weaknesses and major_items:
        weaknesses = [
            f"{_clean_prose(str(item.get('title') or ''))} "
            f"({_format_location_ref(item.get('anchor') or {})})."
            for item in major_items[:5]
        ]

    lines.extend(["### Strengths", ""])
    if strengths:
        for item in strengths:
            lines.append(f"- {item}")
    else:
        lines.append(
            "- See the summary and detailed findings below for verified "
            "contributions."
        )
    lines.append("")

    lines.extend(["### Weaknesses", ""])
    if weaknesses:
        for item in weaknesses:
            lines.append(f"- {item}")
    else:
        lines.append("- No major structural weaknesses verified.")
    lines.append("")

    # 2. Meaningful 6-Level Overview Score + Evidence-Based Confidence
    lines.extend(
        [
            "## Overview Assessment",
            "",
            f"- **Overview Score:** **{overview['score']} / 6 — "
            f"{overview['label']}**",
            f"  - *{overview['description']}* "
            "(Venue-agnostic descriptive scale; adapt acceptance threshold to "
            "the target journal or conference.)",
            f"  - **Rationale:** {_clean_prose(overview['rationale'])}",
            f"- **Confidence:** **{overview['confidence_score']} / 5 "
            f"({overview['confidence_label']})** — "
            f"{_clean_prose(overview['confidence_rationale'])}",
            "",
        ]
    )

    # Security callout if prompt injection detected
    inj = ledger.get("injection_warnings") or []
    if inj:
        lines.extend(
            [
                "> **Security Alert — Hidden Text / Prompt-Injection Signals "
                "Detected:**",
            ]
        )
        for item in inj:
            sig_type = item.get("signal_type")
            sig_loc = item.get("location")
            excerpt = _clean_prose(str(item.get("excerpt") or ""))
            lines.append(f"> - **[{sig_type}]** ({sig_loc}): `{excerpt}`")
        lines.append("")

    # 3. Thematically arranged Major Concerns (always citing sections/lines)
    lines.extend(["## Major Concerns", ""])
    if not major_items:
        lines.extend(["None identified.", ""])
    else:
        themed: dict[str, list[dict[str, Any]]] = {}
        for item in major_items:
            cat = str(item.get("category") or "")
            theme = _MAJOR_THEME_MAP.get(cat, "Other Major Concerns")
            themed.setdefault(theme, []).append(item)

        ordered_themes = [t for t in _THEME_ORDER if t in themed]
        for extra_theme in sorted(themed):
            if extra_theme not in ordered_themes:
                ordered_themes.append(extra_theme)

        for theme in ordered_themes:
            bucket = themed[theme]
            lines.extend([f"### {theme}", ""])
            for idx, item in enumerate(bucket, start=1):
                anchor = item.get("anchor") or {}
                loc = _format_location_ref(anchor)
                crit_tag = (
                    " *(Critical)*"
                    if item.get("final_severity") == "CRITICAL"
                    else ""
                )
                cid = str(item.get("cluster_id") or "")
                title = _clean_prose(str(item.get("title") or ""))
                mech = _clean_prose(str(item.get("failure_mechanism") or ""))
                fix = _clean_prose(str(item.get("minimal_fix") or ""))
                lines.append(
                    f"{idx}. **{title}**{crit_tag} *({loc} · `{cid}`)*"
                )
                lines.append(f"   {mech}")
                lines.append(f"   **Recommendation:** {fix}")
                lines.append("")

    # 4. Detailed Minor Concerns (localized text/typo/grammar/clarity/figure)
    lines.extend(["## Minor Concerns", ""])
    if not minor_items:
        lines.extend(["None identified.", ""])
    else:
        for idx, item in enumerate(
            sorted(minor_items, key=_minor_sort_key), start=1
        ):
            anchor = item.get("anchor") or {}
            loc = _format_location_ref(anchor)
            cid = str(item.get("cluster_id") or "")
            title = _clean_prose(str(item.get("title") or ""))
            mech = _clean_prose(str(item.get("failure_mechanism") or ""))
            fix = _clean_prose(str(item.get("minimal_fix") or ""))
            lines.append(
                f"{idx}. **{loc}** (`{cid}`) — **{title}:** {mech} "
                f"*Suggested fix:* {fix}"
            )
        lines.append("")

    # 5. End-of-report Verification Coverage Appendix (uncluttered main body)
    lines.extend(["---", "", "## Verification Coverage Appendix", ""])

    disagreements = ledger.get("disagreements") or []
    if disagreements:
        lines.extend(["### Preserved Reviewer Disagreements", ""])
        for dis in disagreements:
            lines.append(f"- **{dis.get('topic', 'Disagreement')}**")
            for pos in dis.get("positions") or []:
                lines.append(
                    f"  - *{pos.get('persona_id')}* ({pos.get('stance')}): "
                    f"{_clean_prose(str(pos.get('reasoning') or ''))}"
                )
            arb = _clean_prose(str(dis.get("arbitration_recommendation") or ""))
            lines.append(f"  - *Arbitration:* {arb}")
        lines.append("")

    gaps = ledger.get("unverified_gaps") or []
    if gaps:
        lines.extend(["### Unverified Coverage Gaps", ""])
        for gap in gaps:
            lines.append(f"- [UNVERIFIED] {_clean_prose(str(gap))}")
        lines.append("")

    if scorecard is not None:
        lines.extend(
            [
                "### Opt-In Venue Scorecard (Post-Ledger)",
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


def _render_review_markdown(
    ledger: dict[str, Any],
    *,
    scorecard: dict[str, Any] | None = None,
    review_format: str = config.DEFAULT_REVIEW_FORMAT,
    custom_format_instructions: str | None = None,
    doc_map: dict[str, Any] | None = None,
    overview: dict[str, Any] | None = None,
) -> str:
    """Renders ``review.md`` in the requested format (referee or ledger)."""
    fmt = (review_format or config.DEFAULT_REVIEW_FORMAT).strip().lower()
    if fmt == "technical_ledger":
        return _render_technical_ledger_markdown(ledger, scorecard=scorecard)
    eff_overview = (
        overview
        if overview is not None
        else compute_overview_assessment(ledger)
    )
    return _render_default_referee_markdown(
        ledger,
        overview=eff_overview,
        scorecard=scorecard,
        doc_map=doc_map,
        custom_format_instructions=custom_format_instructions,
    )


def synthesize_report(
    run_dir: pathlib.Path | str,
    *,
    ledger: dict[str, Any] | None = None,
    include_scoring: bool = False,
    rubric_name: str | None = None,
    persona_scores: list[dict[str, Any]] | None = None,
    max_comments: int = config.DEFAULT_MAX_ANCHORED_COMMENTS,
    assets_dir: pathlib.Path | None = None,
    review_format: str | None = None,
    custom_format_instructions: str | None = None,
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
        review_format: Output layout (``"default"``, ``"technical_ledger"``,
            or ``"custom"``); defaults to ``run_config.json`` or ``"default"``.
        custom_format_instructions: Optional user-provided layout instructions.

    Returns:
        Summary dictionary with artifact paths, severity counts,
        ``overview_assessment``, ``review_format``, and optional ``scorecard``.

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

    run_cfg_path = persistence.run_file_path(rdir, "run_config")
    run_cfg = (
        persistence.read_json(run_cfg_path) if run_cfg_path.is_file() else {}
    )
    if not isinstance(run_cfg, dict):
        run_cfg = {}

    doc_map_path = persistence.run_file_path(rdir, "document_map")
    doc_map = (
        persistence.read_json(doc_map_path) if doc_map_path.is_file() else None
    )
    if not isinstance(doc_map, dict):
        doc_map = None

    eff_format = (
        (
            review_format
            or str(run_cfg.get("review_format") or config.DEFAULT_REVIEW_FORMAT)
        )
        .strip()
        .lower()
    )
    eff_custom_instr = (
        custom_format_instructions
        if custom_format_instructions is not None
        else run_cfg.get("custom_format_instructions")
    )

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

    overview = compute_overview_assessment(ledger)
    review_md = _render_review_markdown(
        ledger,
        scorecard=scorecard,
        review_format=eff_format,
        custom_format_instructions=(
            str(eff_custom_instr) if eff_custom_instr else None
        ),
        doc_map=doc_map,
        overview=overview,
    )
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
        "review_format": eff_format,
        "overview_assessment": overview,
        "scorecard": scorecard,
    }
