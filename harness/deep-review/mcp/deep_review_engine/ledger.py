"""Candidate validation, polymorphic anchor checking, clustering, and ledger.

Implements:
- Deterministic polymorphic anchor verification across ``text_lines``,
  ``pdf_page``, ``code_file``, ``figure_or_table``, and ``document_wide``.
- Specificity contract linting (anchor + ``failure_mechanism`` +
  ``minimal_fix``).
- Candidate deduplication/clustering into ``F-NNN`` IDs with full provenance.
- Domain-grouped Batched Skeptical Verifier planning hard-capped by
  ``config.MODE_BUDGETS[mode].max_verifier_batches`` (1 / 4 / 6).
- Verifier verdict ingestion into canonical ``ledger.json`` matching
  ``assets/schemas/review_ledger.schema.json``.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import persistence

_SEVERITY_ORDER: dict[str, int] = {
    "CRITICAL": 0,
    "MAJOR": 1,
    "MINOR": 2,
    "SUGGESTION": 3,
}

_VALID_SCHEMA_SEVERITIES: frozenset[str] = frozenset(_SEVERITY_ORDER)

_DOMAIN_BY_CATEGORY: dict[str, str] = {
    "proof_or_math_error": "math_method_code",
    "method_or_assumption_flaw": "math_method_code",
    "code_equation_mismatch": "math_method_code",
    "statistical_or_uq_flaw": "stats_empirical_visual",
    "empirical_or_baseline_gap": "stats_empirical_visual",
    "figure_table_contradiction": "stats_empirical_visual",
    "novelty_or_prior_art_omission": "novelty_citations",
    "citation_integrity": "novelty_citations",
    "claim_exceeds_evidence": "stats_empirical_visual",
    "prerequisite_or_definition_gap": "clarity_structure",
    "internal_inconsistency_or_promise": "clarity_structure",
    "duplication_or_balance": "clarity_structure",
    "layout_or_hygiene": "clarity_structure",
    "prompt_injection_or_integrity": "mixed",
}

_INJECTION_SIGNAL_MAP: dict[str, str] = {
    "tiny_font": "hidden_or_tiny_font",
    "zero_opacity_or_offpage": "hidden_or_tiny_font",
    "hidden_white_text": "white_on_white_text",
    "imperative_prompt_injection": "imperative_reviewer_override",
    "invisible_unicode": "invisible_unicode_or_comment",
    "comment_directive": "invisible_unicode_or_comment",
}


def _norm_ws(text: str) -> str:
    """Normalizes internal whitespace for tolerant verbatim substring checks."""
    return re.sub(r"\s+", " ", text).strip()


_CODE_LINE_PREFIX_RE = re.compile(r"(?:^|\s)L\d{3,5}:\s*")


def _strip_code_line_prefixes(quote: str) -> str:
    """Strips optional ``L0001: `` prefixes copied from numbered code blocks."""
    return _norm_ws(_CODE_LINE_PREFIX_RE.sub(" ", quote))


def _normalize_severity(raw: Any) -> str:
    """Normalizes severity aliases (e.g. NIT -> SUGGESTION)."""
    val = str(raw or "MINOR").strip().upper()
    if val == "NIT":
        return "SUGGESTION"
    if val in _VALID_SCHEMA_SEVERITIES:
        return val
    return "MINOR"


def _token_set(text: str) -> set[str]:
    """Extracts lowercase alphanumeric tokens >= 3 chars for clustering."""
    return {tok for tok in re.findall(r"[a-z0-9]{3,}", text.lower())}


def _jaccard(left: set[str], right: set[str]) -> float:
    """Computes Jaccard similarity between two token sets."""
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def verify_anchor(
    anchor: dict[str, Any],
    *,
    doc_map: dict[str, Any] | None = None,
    visual_manifest: dict[str, Any] | None = None,
    code_manifest: dict[str, Any] | None = None,
    repo_path: pathlib.Path | str | None = None,
) -> tuple[bool, str, str]:
    """Deterministically verifies a candidate finding anchor by location_type.

    Args:
        anchor: Anchor mapping matching ``candidate_finding.schema.json``.
        doc_map: Parsed ``document_map.json`` dictionary.
        visual_manifest: Parsed ``visual_manifest.json`` dictionary.
        code_manifest: Parsed ``code_audit_manifest.json`` dictionary.
        repo_path: Optional companion-code repository path for direct file
            substring checks.

    Returns:
        Tuple ``(verified, validation_mode, reason)`` where ``validation_mode``
        is one of ``verbatim_substring``, ``visual_manifest``, ``code_span``,
        ``claim_sentence``, or ``unverified``.
    """
    loc_type = str(
        anchor.get("location_type") or anchor.get("kind") or "text_lines"
    ).strip()
    quote = _norm_ws(
        str(
            anchor.get("exact_quote")
            or anchor.get("quote")
            or anchor.get("claim_sentence")
            or ""
        )
    )
    if not quote:
        return False, "unverified", "Anchor exact_quote is empty."

    norm_doc = _norm_ws(str((doc_map or {}).get("normalized_text") or ""))

    if loc_type in ("text_lines", "pdf_page"):
        if not norm_doc:
            return False, "unverified", "Document text unavailable for check."
        if quote in norm_doc or quote.lower() in norm_doc.lower():
            return (
                True,
                "verbatim_substring",
                "Exact quote matched manuscript text.",
            )
        return (
            False,
            "unverified",
            f"Quote not found verbatim in manuscript: {quote[:80]!r}",
        )

    if loc_type == "document_wide":
        if not norm_doc:
            return False, "unverified", "Document text unavailable for check."
        if quote in norm_doc or quote.lower() in norm_doc.lower():
            return (
                True,
                "claim_sentence",
                "Document-wide claim sentence matched manuscript text.",
            )
        return (
            False,
            "unverified",
            f"Claim sentence not found in manuscript: {quote[:80]!r}",
        )

    if loc_type == "figure_or_table":
        fig_id = str(anchor.get("figure_or_table_id") or "").strip()
        assets = (visual_manifest or {}).get("assets") or []
        matched_asset: dict[str, Any] | None = None
        for asset in assets:
            a_id = str(asset.get("asset_id") or "").strip()
            a_label = str(asset.get("label") or "").strip()
            if fig_id and fig_id.lower() in (a_id.lower(), a_label.lower()):
                matched_asset = asset
                break
        if matched_asset is None:
            return (
                False,
                "unverified",
                f"figure_or_table_id {fig_id!r} not found in visual_manifest.",
            )
        caption = _norm_ws(str(matched_asset.get("caption") or ""))
        label = _norm_ws(str(matched_asset.get("label") or ""))
        if (
            (caption and quote.lower() in caption.lower())
            or (label and quote.lower() in label.lower())
            or (norm_doc and quote.lower() in norm_doc.lower())
        ):
            return (
                True,
                "visual_manifest",
                f"Validated against visual_manifest asset {fig_id!r}.",
            )
        return (
            False,
            "unverified",
            f"Quote did not match caption/text for visual asset {fig_id!r}.",
        )

    if loc_type == "code_file":
        file_rel = str(
            anchor.get("file_path") or anchor.get("code_file") or ""
        ).strip()
        eff_repo = (
            repo_path
            if repo_path is not None
            else (code_manifest or {}).get("repo_path")
        )
        code_quote = _strip_code_line_prefixes(quote) or quote
        if eff_repo is not None:
            root = pathlib.Path(str(eff_repo)).expanduser().resolve()
            candidates_to_check: list[pathlib.Path] = []
            if root.is_file():
                candidates_to_check.append(root)
            elif file_rel:
                direct = (root / file_rel).resolve()
                try:
                    direct.relative_to(root)
                    if direct.is_file():
                        candidates_to_check.append(direct)
                except ValueError:
                    pass
                if not candidates_to_check:
                    for rel in (code_manifest or {}).get("scanned_files") or []:
                        rel_str = str(rel)
                        if (
                            rel_str == file_rel
                            or rel_str.endswith(f"/{file_rel}")
                            or pathlib.Path(rel_str).name == file_rel
                        ):
                            alt = (root / rel_str).resolve()
                            try:
                                alt.relative_to(root)
                                if alt.is_file():
                                    candidates_to_check.append(alt)
                            except ValueError:
                                continue
            for candidate in candidates_to_check:
                try:
                    raw_code = candidate.read_text(
                        encoding="utf-8",
                        errors="replace",
                    )
                except OSError:
                    continue
                code_text = _norm_ws(raw_code)
                if (
                    quote in code_text
                    or quote.lower() in code_text.lower()
                    or code_quote in code_text
                    or code_quote.lower() in code_text.lower()
                ):
                    return (
                        True,
                        "code_span",
                        f"Matched verbatim in code file "
                        f"{file_rel or candidate.name}.",
                    )
        # Fallback to code_audit_manifest symbol/seam snippets.
        for sym in (code_manifest or {}).get("symbols") or []:
            snip = _norm_ws(str(sym.get("snippet") or ""))
            if snip and (
                quote.lower() in snip.lower()
                or code_quote.lower() in snip.lower()
            ):
                return (
                    True,
                    "code_span",
                    f"Matched code_audit_manifest symbol {sym.get('name')!r}.",
                )
        for seam in (code_manifest or {}).get("seam_candidates") or []:
            ev = _norm_ws(str(seam.get("evidence") or ""))
            if ev and (
                quote.lower() in ev.lower() or code_quote.lower() in ev.lower()
            ):
                return (
                    True,
                    "code_span",
                    f"Matched code_audit_manifest seam {seam.get('seam_id')}.",
                )
        return (
            False,
            "unverified",
            f"Code quote not found in {file_rel or 'companion code'}.",
        )

    return False, "unverified", f"Unknown anchor location_type {loc_type!r}."


def lint_candidate_finding(candidate: dict[str, Any]) -> list[str]:
    """Validates a candidate finding against the specificity contract.

    Args:
        candidate: Candidate finding dictionary.

    Returns:
        List of violation messages (empty list when valid).
    """
    errors: list[str] = []
    anchor = candidate.get("anchor")
    if not isinstance(anchor, dict):
        errors.append("Missing anchor object.")
    else:
        quote = str(
            anchor.get("exact_quote") or anchor.get("quote") or ""
        ).strip()
        if not quote:
            errors.append("Anchor exact_quote must be non-empty.")

    claim = str(candidate.get("claim_under_review") or "").strip()
    if len(claim) < 10:
        errors.append("claim_under_review must be at least 10 characters.")

    mechanism = str(candidate.get("failure_mechanism") or "").strip()
    if len(mechanism) < 20:
        errors.append("failure_mechanism must be at least 20 characters.")

    fix = str(candidate.get("minimal_fix") or "").strip()
    if len(fix) < 15:
        errors.append("minimal_fix must be at least 15 characters.")

    title = str(candidate.get("title") or "").strip()
    if len(title) < 8:
        errors.append("title must be at least 8 characters.")

    evidence = candidate.get("evidence")
    if (
        not isinstance(evidence, dict)
        or not str(evidence.get("summary") or "").strip()
    ):
        errors.append("evidence.summary must be non-empty.")

    return errors


def _has_unverified_external_refs(candidate: dict[str, Any]) -> bool:
    """Returns True if external_literature refs lack cite-check verification."""
    ev = candidate.get("evidence")
    if not isinstance(ev, dict):
        return False
    if str(ev.get("evidence_type") or "") != "external_literature":
        return False
    refs = ev.get("references") or []
    if not refs:
        return True
    return not any(
        bool(ref.get("verified_via_cite_check"))
        for ref in refs
        if isinstance(ref, dict)
    )


def _cluster_key_match(
    cluster: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    """Determines whether a candidate belongs to an existing finding cluster."""
    if cluster["category"] != candidate.get("category"):
        return False
    c_anchor = cluster["anchor"]
    n_anchor = candidate.get("anchor") or {}

    c_fig = str(c_anchor.get("figure_or_table_id") or "").strip().lower()
    n_fig = str(n_anchor.get("figure_or_table_id") or "").strip().lower()
    if c_fig and n_fig and c_fig == n_fig:
        return True

    c_quote = _norm_ws(str(c_anchor.get("exact_quote") or "")).lower()
    n_quote = _norm_ws(str(n_anchor.get("exact_quote") or "")).lower()
    if c_quote and n_quote and (c_quote in n_quote or n_quote in c_quote):
        return True

    c_tokens = _token_set(f"{cluster['title']} {c_quote}")
    n_tokens = _token_set(f"{candidate.get('title', '')} {n_quote}")
    return _jaccard(c_tokens, n_tokens) >= 0.45


def _build_verifier_batches(
    clusters: list[dict[str, Any]],
    *,
    mode: str,
    batch_size: int | None = None,
) -> list[dict[str, Any]]:
    """Groups clusters into domain verifier batches capped by MODE_BUDGETS."""
    if not clusters:
        return []
    budget = config.get_mode_budget(mode)
    max_batches = budget.max_verifier_batches
    target_size = max(
        1,
        batch_size
        if batch_size is not None
        else budget.findings_per_verifier_batch,
    )

    by_domain: dict[str, list[dict[str, Any]]] = {}
    for cluster in clusters:
        domain = _DOMAIN_BY_CATEGORY.get(cluster["category"], "mixed")
        by_domain.setdefault(domain, []).append(cluster)

    raw_batches: list[tuple[str, list[dict[str, Any]]]] = []
    for domain, items in sorted(by_domain.items()):
        for idx in range(0, len(items), target_size):
            raw_batches.append((domain, items[idx : idx + target_size]))

    # Enforce hard batch ceiling by merging smallest overflow batches.
    while len(raw_batches) > max_batches:
        raw_batches.sort(key=lambda pair: len(pair[1]))
        d1, items1 = raw_batches.pop(0)
        d2, items2 = raw_batches.pop(0)
        merged_domain = d1 if d1 == d2 else "mixed"
        raw_batches.append((merged_domain, items1 + items2))

    batches: list[dict[str, Any]] = []
    for idx, (domain, items) in enumerate(raw_batches, start=1):
        batches.append(
            {
                "batch_id": f"vb_{idx:02d}",
                "domain_group": domain,
                "finding_ids": [item["cluster_id"] for item in items],
                "findings": items,
            }
        )
    return batches


def validate_and_cluster_findings(
    candidates: list[dict[str, Any]],
    *,
    mode: str = config.DEFAULT_MODE,
    doc_map: dict[str, Any] | None = None,
    visual_manifest: dict[str, Any] | None = None,
    code_manifest: dict[str, Any] | None = None,
    repo_path: pathlib.Path | str | None = None,
    strict_anchors: bool = True,
    batch_size: int | None = None,
) -> dict[str, Any]:
    """Validates anchors, lints specificity, clusters to F-NNN, and batches.

    Args:
        candidates: List of raw ``CandidateFinding`` dicts from finder stages.
        mode: Operating mode governing ``max_verifier_batches`` cap.
        doc_map: Parsed ``document_map.json`` dictionary.
        visual_manifest: Parsed ``visual_manifest.json`` dictionary.
        code_manifest: Parsed ``code_audit_manifest.json`` dictionary.
        repo_path: Optional companion-code path.
        strict_anchors: When ``True``, rejects candidates whose anchors fail
            verification.
        batch_size: Optional verifier batch size override.

    Returns:
        Dictionary with ``valid_candidates``, ``rejected_candidates``,
        ``clusters``, ``verifier_batches``, and ``anchor_stats``.
    """
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    anchor_verified_count = 0
    anchor_failed_count = 0

    for idx, raw in enumerate(candidates, start=1):
        cand = dict(raw)
        cand.setdefault("finding_id", f"cand_{idx:03d}")
        cand["severity"] = _normalize_severity(cand.get("severity"))
        lint_errs = lint_candidate_finding(cand)

        anchor = cand.get("anchor")
        verified, val_mode, reason = (
            verify_anchor(
                anchor,
                doc_map=doc_map,
                visual_manifest=visual_manifest,
                code_manifest=code_manifest,
                repo_path=repo_path,
            )
            if isinstance(anchor, dict)
            else (False, "unverified", "Missing anchor dict.")
        )
        if verified:
            anchor_verified_count += 1
        else:
            anchor_failed_count += 1
            if strict_anchors:
                lint_errs.append(f"Anchor verification failed: {reason}")

        if lint_errs:
            rejected.append(
                {
                    "finding_id": cand["finding_id"],
                    "title": cand.get("title", ""),
                    "reasons": lint_errs,
                }
            )
            continue

        cand["_anchor_verified"] = verified
        cand["_anchor_validation_mode"] = val_mode
        valid.append(cand)

    # Deduplicate & cluster valid candidates.
    clusters: list[dict[str, Any]] = []
    for cand in valid:
        placed = False
        for cluster in clusters:
            if _cluster_key_match(cluster, cand):
                agent = str(
                    cand.get("source_agent") or cand.get("persona") or "worker"
                )
                if agent not in cluster["raising_agents"]:
                    cluster["raising_agents"].append(agent)
                fid = str(cand["finding_id"])
                if fid not in cluster["member_finding_ids"]:
                    cluster["member_finding_ids"].append(fid)
                if (
                    _SEVERITY_ORDER[cand["severity"]]
                    < _SEVERITY_ORDER[cluster["severity"]]
                ):
                    cluster["severity"] = cand["severity"]
                placed = True
                break
        if not placed:
            agent = str(
                cand.get("source_agent") or cand.get("persona") or "worker"
            )
            clusters.append(
                {
                    "cluster_id": "",
                    "severity": cand["severity"],
                    "category": str(
                        cand.get("category") or "method_or_assumption_flaw"
                    ),
                    "title": str(cand["title"]),
                    "anchor": dict(cand["anchor"]),
                    "claim_under_review": str(cand["claim_under_review"]),
                    "failure_mechanism": str(cand["failure_mechanism"]),
                    "evidence": dict(cand["evidence"]),
                    "minimal_fix": str(cand["minimal_fix"]),
                    "suggested_edit": cand.get("suggested_edit"),
                    "raising_agents": [agent],
                    "member_finding_ids": [str(cand["finding_id"])],
                    "anchor_verified": bool(cand["_anchor_verified"]),
                    "anchor_validation_mode": str(
                        cand["_anchor_validation_mode"]
                    ),
                    "unverified_external_refs": _has_unverified_external_refs(
                        cand
                    ),
                }
            )

    clusters.sort(key=lambda c: _SEVERITY_ORDER[c["severity"]])
    for idx, cluster in enumerate(clusters, start=1):
        cluster["cluster_id"] = f"F-{idx:03d}"

    batches = _build_verifier_batches(
        clusters,
        mode=mode,
        batch_size=batch_size,
    )

    return {
        "valid_candidates": [
            {k: v for k, v in c.items() if not k.startswith("_")} for c in valid
        ],
        "rejected_candidates": rejected,
        "clusters": clusters,
        "verifier_batches": batches,
        "anchor_stats": {
            "total": len(candidates),
            "verified": anchor_verified_count,
            "failed": anchor_failed_count,
            "rejected": len(rejected),
            "clustered": len(clusters),
            "verifier_batch_count": len(batches),
        },
    }


def _map_injection_warnings(
    doc_map: dict[str, Any] | None,
) -> list[dict[str, str]]:
    """Maps DocumentMap injection warnings to review_ledger schema items."""
    mapped: list[dict[str, str]] = []
    for warn in (doc_map or {}).get("injection_warnings") or []:
        if not isinstance(warn, dict):
            continue
        cat = str(warn.get("category") or "")
        signal = _INJECTION_SIGNAL_MAP.get(cat, "imperative_reviewer_override")
        page = warn.get("page")
        line = warn.get("start_line")
        loc_parts: list[str] = []
        if page is not None:
            loc_parts.append(f"page {page}")
        if line is not None:
            loc_parts.append(f"line {line}")
        location = ", ".join(loc_parts) if loc_parts else "document"
        excerpt = str(warn.get("snippet") or warn.get("reason") or "")[:400]
        mapped.append(
            {
                "location": location,
                "signal_type": signal,
                "excerpt": excerpt,
            }
        )
    return mapped


def apply_verifier_results(
    run_dir: pathlib.Path | str,
    clusters: list[dict[str, Any]],
    verifier_batches_results: list[dict[str, Any]],
    *,
    doc_map: dict[str, Any] | None = None,
    run_config: dict[str, Any] | None = None,
    audit_coverage: dict[str, Any] | None = None,
    disagreements: list[dict[str, Any]] | None = None,
    unverified_gaps: list[str] | None = None,
    summary_of_work: str | None = None,
) -> dict[str, Any]:
    """Applies Skeptical Verifier decisions and writes canonical ledger.json.

    Args:
        run_dir: Run directory where ``ledger.json`` is atomically written.
        clusters: Clustered findings returned by
            ``validate_and_cluster_findings``.
        verifier_batches_results: List of ``VerifierBatchResult`` dictionaries.
        doc_map: Optional parsed ``document_map.json``.
        run_config: Optional parsed ``run_config.json``.
        audit_coverage: Optional coverage dictionary overrides.
        disagreements: Optional preserved persona disagreement records.
        unverified_gaps: Optional explicit ``[UNVERIFIED]`` gap notes.
        summary_of_work: Optional neutral summary of the reviewed work.

    Returns:
        Schema-compliant ``ReviewLedger`` dictionary written to ``ledger.json``.

    Raises:
        LedgerError: If a verifier verdict is invalid.
    """
    decision_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    for batch in verifier_batches_results:
        b_id = str(batch.get("batch_id") or "vb_01")
        for dec in batch.get("decisions") or []:
            fid = str(dec.get("finding_id") or "").strip()
            if fid:
                decision_by_id[fid] = (b_id, dec)

    verified_findings: list[dict[str, Any]] = []
    refuted_count = 0

    for cluster in clusters:
        cid = str(cluster["cluster_id"])
        matched = decision_by_id.get(cid)
        if matched is None:
            for member_id in cluster.get("member_finding_ids") or []:
                if member_id in decision_by_id:
                    matched = decision_by_id[member_id]
                    break

        if matched is None:
            verdict = "UNVERIFIABLE"
            batch_id = "vb_00"
            final_sev = _normalize_severity(cluster["severity"])
            disproof = (
                "No verifier decision returned; retained as UNVERIFIABLE "
                "pending explicit Skeptical Verifier review."
            )
            tool_ran = "none"
            rationale = (
                "Cluster did not receive a verifier batch decision and is "
                "marked UNVERIFIABLE rather than silently confirmed."
            )
        else:
            batch_id, dec = matched
            verdict = str(dec.get("verdict") or "UNVERIFIABLE").strip().upper()
            if verdict not in (
                "CONFIRMED",
                "DOWNGRADED",
                "REFUTED",
                "UNVERIFIABLE",
            ):
                raise exceptions.LedgerError(
                    f"Invalid verifier verdict {verdict!r} for {cid}."
                )
            if verdict == "REFUTED":
                refuted_count += 1
                continue
            final_sev = _normalize_severity(
                dec.get("final_severity") or cluster["severity"]
            )
            disproof = str(
                dec.get("disproof_attempt")
                or "Considered charitable author defense."
            )
            tool_ran = str(dec.get("tool_check_ran") or "none")
            rationale = str(
                dec.get("rationale") or "Verified against source anchor."
            )

        orig_sev = _normalize_severity(cluster["severity"])
        # Gate: unverified external literature cannot stay CRITICAL.
        if final_sev == "CRITICAL" and bool(
            cluster.get("unverified_external_refs")
        ):
            final_sev = "MAJOR"
            verdict = "DOWNGRADED"
            rationale = (
                f"{rationale} Downgraded from CRITICAL because external "
                "references were not verified via cite-check."
            )

        sev_adjusted_from = orig_sev if final_sev != orig_sev else None
        verified_findings.append(
            {
                "cluster_id": cid,
                "verdict": verdict,
                "final_severity": final_sev,
                "category": cluster["category"],
                "title": cluster["title"],
                "anchor": cluster["anchor"],
                "claim_under_review": cluster["claim_under_review"],
                "failure_mechanism": cluster["failure_mechanism"],
                "evidence": cluster["evidence"],
                "minimal_fix": cluster["minimal_fix"],
                "suggested_edit": cluster.get("suggested_edit"),
                "raising_agents": list(cluster["raising_agents"]),
                "member_finding_ids": list(cluster["member_finding_ids"]),
                "verification": {
                    "verifier_batch_id": batch_id,
                    "anchor_verified": bool(cluster.get("anchor_verified")),
                    "anchor_validation_mode": str(
                        cluster.get("anchor_validation_mode") or "unverified"
                    ),
                    "disproof_attempt": disproof,
                    "tool_check_ran": tool_ran,
                    "severity_adjusted_from": sev_adjusted_from,
                    "rationale": rationale,
                },
            }
        )

    verified_findings.sort(
        key=lambda f: (_SEVERITY_ORDER[f["final_severity"]], f["cluster_id"])
    )

    cfg = run_config or {}
    dmap = doc_map or {}
    exec_mode = str(
        (cfg.get("extra") or {}).get("execution_mode_schema")
        or cfg.get("execution_mode")
        or "hybrid"
    )
    if exec_mode == "nested_cli":
        exec_mode = "multi_cli"

    cov = dict(audit_coverage or {})
    default_coverage = {
        "segments_reviewed": int(cov.get("segments_reviewed", 0)),
        "segments_total": int(cov.get("segments_total", 0)),
        "personas_completed": list(cov.get("personas_completed") or []),
        "visual_pages_checked": int(cov.get("visual_pages_checked", 0)),
        "code_files_checked": int(cov.get("code_files_checked", 0)),
        "cite_check_status": str(
            cov.get("cite_check_status") or "skipped_no_cites"
        ),
        "external_search_status": str(
            cov.get("external_search_status") or "skipped_fast_mode"
        ),
        "verifier_batches_run": int(
            cov.get("verifier_batches_run", len(verifier_batches_results))
        ),
    }

    title = str(dmap.get("title") or "the reviewed manuscript")
    summary = summary_of_work or (
        f"Technical audit of {title} covering "
        f"{default_coverage['segments_reviewed']}/"
        f"{default_coverage['segments_total']} planned segment(s) with "
        f"{len(verified_findings)} verified finding(s) and {refuted_count} "
        "refuted candidate(s)."
    )

    fingerprint = str(dmap.get("content_sha256") or "00000000")[:64]
    if len(fingerprint) < 8:
        fingerprint = fingerprint.ljust(8, "0")

    ledger: dict[str, Any] = {
        "schema_version": "1.0.0",
        "document_fingerprint": fingerprint,
        "doc_type": str(cfg.get("doc_type") or config.DEFAULT_DOC_TYPE),
        "operating_mode": str(cfg.get("mode") or config.DEFAULT_MODE),
        "execution_mode": exec_mode,
        "cutoff_date": cfg.get("cutoff_date"),
        "summary_of_work": summary,
        "audit_coverage": default_coverage,
        "verified_findings": verified_findings,
        "refuted_candidates_count": refuted_count,
        "disagreements": list(disagreements or []),
        "unverified_gaps": list(unverified_gaps or []),
        "injection_warnings": _map_injection_warnings(dmap),
    }
    if isinstance(dmap.get("line_numbering"), dict) and dmap["line_numbering"]:
        ledger["line_numbering"] = dict(dmap["line_numbering"])

    rdir = persistence.ensure_run_dir(run_dir)
    persistence.locked_write_json(
        persistence.run_file_path(rdir, "ledger"),
        ledger,
    )
    return ledger
