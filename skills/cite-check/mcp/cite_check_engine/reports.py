"""Pure Markdown and inert HTML report rendering."""

import html
import json
import os
import re
from typing import Any


def _corrections_markdown(report: dict[str, Any]) -> str:
    """Render actionable findings while preserving exact quoted strings."""
    policy = report.get("policy")
    if policy not in ("exploratory", "submission-ready"):
        policy = "invalid"
    lines = [
        "# Citation correction report",
        "",
        (
            f"Policy: {policy}; submission ready: "
            f"{report.get('submission_ready', False)}."
        ),
        (
            "Proposals are unapproved drafts, not verified repl"
            "acements. No edits were applied."
        ),
        "",
    ]
    for item in report.get("corrections", []):
        location = item["location"]
        lines += [
            f"## {item['type']} — {item['finding_id'][:12]}",
            "",
            (
                f"Occurrence: {item['occurrence_id'] or 'unknown'}; "
                f"atom: {item['atom_id'] or 'none'}"
            ),
            "",
        ]
        # JSON string blocks preserve whitespace and cannot open raw HTML.
        for label, value in (
            ("Location", location),
            ("Bibliography locations", item["bibliography_locations"]),
            ("Assertion", item["assertion"]),
            ("Original sentence", item["claim"]),
            ("Context", item["context"]),
            ("Finding", item["detail"]),
            ("Publication status", item.get("publication_status")),
            ("Evidence", item["source_evidence"]),
            ("Unapproved proposal", item["proposed_correction"]),
        ):
            if value is not None:
                encoded = json.dumps(value, ensure_ascii=False, indent=2)
                fence = "`" * max(
                    3,
                    max(
                        (
                            len(match[0]) + 1
                            for match in re.finditer(r"`+", encoded)
                        ),
                        default=3,
                    ),
                )
                lines += [f"{label}:", f"{fence}json", encoded, fence, ""]
        lines += [item["next_action"]["instruction"], ""]
    return "\n".join(lines) + "\n"

_BIBLIOGRAPHY_FINDING_TYPES = frozenset(
    {
        "existence",
        "provenance",
        "publication-status",
        "undefined-cite",
        "uncited-entry",
        "duplicate-key",
        "bib-parse",
        "missing-bib",
        "unreadable-bib",
        "no-bib",
        "verify-error",
        "inline-bibliography-unverified",
        "printed-reference-unverified",
    }
)

_CLAIM_FINDING_TYPES = frozenset(
    {
        "support",
        "support-missing",
        "support-stale",
        "support-basis",
        "support-quality",
        "support-invalid",
        "decomposition-stale",
        "uncited-atom",
    }
)

_REPORT_CSP = (
    "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'"
)

_REPORT_CSS = (
    "body{font:15px/1.5 system-ui,-apple-system,sans-serif;max-width:1180px;"
    "margin:2em auto;padding:0 1em;color:#1f2937;background:#fff}"
    "h1,h2,h3,h4{margin-top:1.1em;color:#111827}"
    "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f8fafc;"
    "border:1px solid #e2e8f0;border-radius:6px;padding:.85em;margin:.5em 0}"
    "a{color:#7c2d12}"
    ".notice{background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;"
    "padding:.75em 1em;margin:1em 0}"
    ".metrics-grid{display:grid;"
    "grid-template-columns:repeat(auto-fit,minmax(130px,1fr));"
    "gap:.75em;margin:1em 0}"
    ".metric-card{border:1px solid #d1d5db;border-radius:8px;padding:.75em;"
    "background:#f9fafb;display:flex;flex-direction:column;gap:.25em}"
    ".metric-card.nonzero-critical{border-color:#dc2626;background:#fef2f2}"
    ".metric-card.nonzero-warn{border-color:#d97706;background:#fffbeb}"
    ".metric-label{font-size:11px;font-weight:700;letter-spacing:.04em;"
    "color:#4b5563;text-transform:uppercase}"
    ".metric-value{font-size:24px;font-weight:700;color:#111827}"
    ".coverage-grid{display:grid;"
    "grid-template-columns:repeat(auto-fit,minmax(220px,1fr));"
    "gap:.75em;margin:1em 0 1.5em}"
    ".coverage-card{border:1px solid #cbd5e1;border-radius:8px;padding:.75em;"
    "background:#f8fafc}"
    ".coverage-title{font-size:12px;font-weight:700;text-transform:uppercase;"
    "color:#334155;margin:0 0 .35em}"
    ".coverage-stat{font-size:14px;margin:.15em 0}"
    ".view-tabs{margin:1.5em 0}"
    ".tab-radio{position:absolute;opacity:0;pointer-events:none}"
    ".tab-bar{display:flex;flex-wrap:wrap;gap:.5em;margin:0 0 1em;"
    "border-bottom:2px solid #e5e7eb;padding-bottom:.65em}"
    ".tab-label{cursor:pointer;padding:.45em .95em;border-radius:6px;"
    "border:1px solid #d1d5db;background:#f9fafb;font-weight:600;"
    "font-size:14px;color:#374151}"
    "#view-all:checked~.tab-bar label[for='view-all'],"
    "#view-bib:checked~.tab-bar label[for='view-bib'],"
    "#view-claims:checked~.tab-bar label[for='view-claims']{"
    "background:#1f2937;color:#fff;border-color:#1f2937}"
    "#view-bib:checked~.findings-list .finding:not(.finding-bib){display:none}"
    "#view-claims:checked~.findings-list "
    ".finding:not(.finding-claim){display:none}"
    ".finding{border:1px solid #e5e7eb;border-left:4px solid #a64b00;"
    "border-radius:6px;padding:1em 1.25em;margin:1em 0;background:#fff}"
    ".finding-bib{border-left-color:#1d4ed8}"
    ".finding-claim{border-left-color:#b45309}"
    ".finding-header{display:flex;flex-wrap:wrap;align-items:center;"
    "gap:.5em;margin-bottom:.5em}"
    ".finding-header h2{margin:0;font-size:18px}"
    ".pill{display:inline-block;padding:.15em .55em;border-radius:999px;"
    "font-size:12px;font-weight:700;background:#e5e7eb;color:#1f2937}"
    ".pill-critical{background:#fee2e2;color:#991b1b}"
    ".pill-warn{background:#fef3c7;color:#92400e}"
    ".pill-info{background:#dbeafe;color:#1e40af}"
    ".comparison-grid{display:grid;"
    "grid-template-columns:repeat(auto-fit,minmax(320px,1fr));"
    "gap:1em;margin:.85em 0}"
    ".comparison-pane{border:1px solid #e2e8f0;border-radius:6px;"
    "padding:.85em;background:#fcfcfd}"
    ".comparison-claim{border-top:3px solid #d97706}"
    ".comparison-evidence{border-top:3px solid #2563eb}"
    ".comparison-pane h3{margin:0 0 .5em;font-size:14px;"
    "text-transform:uppercase;letter-spacing:.03em;color:#334155}"
    ".coord-badges{display:flex;flex-wrap:wrap;gap:.35em;margin:.35em 0}"
    ".coord-badge{display:inline-block;padding:.15em .5em;border-radius:4px;"
    "background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8;"
    "font:12px ui-monospace,SFMono-Regular,Menlo,monospace;font-weight:600}"
    ".muted{color:#6b7280;font-size:14px}"
    ".line{display:block}.marked{background:#fff1c9}"
    ".number{color:#666;display:inline-block;min-width:4em}"
    ".badge{font:12px system-ui;margin-right:1em}"
)


def _esc(value: Any) -> str:
    """Escape any value for safe inert HTML text or attribute insertion."""
    return html.escape(str(value), quote=True)


def _finding_category(item: dict[str, Any]) -> str:
    """Classify a finding into bibliography, claims, or other."""
    kind = str(item.get("type") or "")
    if kind in _BIBLIOGRAPHY_FINDING_TYPES:
        return "bibliography"
    if kind in _CLAIM_FINDING_TYPES:
        return "claims"
    return "other"


def _format_coord_tag(tag: Any) -> str | None:
    """Format a coordinate tag [s, p, sent] or [s, p] as a display label."""
    if isinstance(tag, (list, tuple)) and len(tag) in (2, 3):
        if all(type(part) is int for part in tag):
            return "(" + ", ".join(str(part) for part in tag) + ")"
    if isinstance(tag, dict):
        sec = tag.get("section", tag.get("s"))
        para = tag.get("paragraph", tag.get("p"))
        sent = tag.get("sentence", tag.get("sent"))
        if type(sec) is int and type(para) is int:
            if type(sent) is int:
                return f"({sec}, {para}, {sent})"
            return f"({sec}, {para})"
    return None


def _collect_coord_tags(
    item: dict[str, Any],
    evidence: dict[str, Any] | None,
) -> list[str]:
    """Collect unique formatted (s, p, sent) coordinate badges for a finding."""
    raw_tags: list[Any] = []
    for source in (item, evidence or {}):
        if isinstance(source.get("evidence_tags"), list):
            raw_tags.extend(source["evidence_tags"])
        if isinstance(source.get("tags"), list):
            raw_tags.extend(source["tags"])
    if evidence and isinstance(evidence.get("quotes"), list):
        for quote in evidence["quotes"]:
            if not isinstance(quote, dict):
                continue
            for key in ("tag", "evidence_tag"):
                if key in quote:
                    raw_tags.append(quote[key])
            for key in ("tags", "evidence_tags"):
                if isinstance(quote.get(key), list):
                    raw_tags.extend(quote[key])
    formatted: list[str] = []
    for tag in raw_tags:
        label = _format_coord_tag(tag)
        if label and label not in formatted:
            formatted.append(label)
    return formatted


def _metric_counts(report: dict[str, Any]) -> dict[str, int]:
    """Compute exact summary counts across publication, existence and claims."""
    corrections = [
        item
        for item in report.get("corrections", [])
        if isinstance(item, dict)
    ]
    pub_status = report.get("publication_status")
    retracted_keys: set[str] = set()
    if isinstance(pub_status, dict):
        for key, info in pub_status.items():
            if isinstance(info, dict) and info.get("state") == "RETRACTED":
                retracted_keys.add(str(key))
    retracted_from_findings = 0
    for item in corrections:
        if (
            item.get("type") == "publication-status"
            and item.get("status") == "RETRACTED"
        ):
            key = item.get("key")
            if isinstance(key, str) and key:
                retracted_keys.add(key)
            else:
                retracted_from_findings += 1
    retracted = len(retracted_keys) + retracted_from_findings

    existence_counts = report.get("existence_counts")
    if isinstance(existence_counts, dict):
        mismatch = int(existence_counts.get("MISMATCH", 0) or 0)
        not_found = int(existence_counts.get("NOT_FOUND", 0) or 0)
    else:
        mismatch = sum(
            1
            for item in corrections
            if item.get("type") == "existence"
            and item.get("status") == "MISMATCH"
        )
        not_found = sum(
            1
            for item in corrections
            if item.get("type") == "existence"
            and item.get("status") == "NOT_FOUND"
        )

    support_counts = report.get("support_counts")
    if isinstance(support_counts, dict):
        contradicts = int(support_counts.get("CONTRADICTS", 0) or 0)
        unsupported = int(support_counts.get("UNSUPPORTED", 0) or 0)
        partial = int(support_counts.get("PARTIAL", 0) or 0)
        unverifiable = int(support_counts.get("UNVERIFIABLE", 0) or 0)
    else:
        contradicts = sum(
            1 for item in corrections if item.get("verdict") == "CONTRADICTS"
        )
        unsupported = sum(
            1 for item in corrections if item.get("verdict") == "UNSUPPORTED"
        )
        partial = sum(
            1 for item in corrections if item.get("verdict") == "PARTIAL"
        )
        unverifiable = sum(
            1 for item in corrections if item.get("verdict") == "UNVERIFIABLE"
        )

    return {
        "RETRACTED": retracted,
        "MISMATCH": mismatch,
        "NOT_FOUND": not_found,
        "CONTRADICTS": contradicts,
        "UNSUPPORTED": unsupported,
        "PARTIAL": partial,
        "UNVERIFIABLE": unverifiable,
    }


def _render_summary_cards(report: dict[str, Any]) -> list[str]:
    """Render metric summary cards and coverage axes as static HTML."""
    counts = _metric_counts(report)
    critical = {"RETRACTED", "MISMATCH", "NOT_FOUND", "CONTRADICTS"}
    parts = [
        '<section aria-label="Summary metrics">',
        '<div class="metrics-grid">',
    ]
    for label, value in counts.items():
        extra = ""
        if value > 0:
            extra = (
                " nonzero-critical"
                if label in critical
                else " nonzero-warn"
            )
        parts.append(
            f'<div class="metric-card{extra}" data-metric="{_esc(label)}">'
            f'<span class="metric-label">{_esc(label)}</span>'
            f'<span class="metric-value">{value}</span>'
            "</div>"
        )
    parts.append("</div>")

    coverage = report.get("coverage")
    if isinstance(coverage, dict) and coverage:
        parts.append('<div class="coverage-grid">')
        for axis_name in ("existence", "provenance", "support"):
            axis = coverage.get(axis_name)
            if not isinstance(axis, dict):
                continue
            assessed = axis.get("assessed", 0)
            expected = axis.get("expected")
            expected_str = "unknown" if expected is None else str(expected)
            verified = axis.get("verified", 0)
            parts.append(
                f'<div class="coverage-card" '
                f'data-coverage-axis="{_esc(axis_name)}">'
                f'<h3 class="coverage-title">{_esc(axis_name)} coverage</h3>'
                f'<p class="coverage-stat">Assessed: '
                f"<strong>{_esc(assessed)} / {_esc(expected_str)}</strong></p>"
                f'<p class="coverage-stat">Verified: '
                f"<strong>{_esc(verified)}</strong></p>"
                "</div>"
            )
        parts.append("</div>")
    parts.append("</section>")
    return parts


def _render_quote_block(quote: dict[str, Any]) -> str:
    """Render one verbatim source quote with optional coordinate tag badge."""
    tags: list[str] = []
    for key in ("tag", "evidence_tag"):
        if key in quote:
            label = _format_coord_tag(quote[key])
            if label and label not in tags:
                tags.append(label)
    for key in ("tags", "evidence_tags"):
        if isinstance(quote.get(key), list):
            for entry in quote[key]:
                label = _format_coord_tag(entry)
                if label and label not in tags:
                    tags.append(label)
    badges = ""
    if tags:
        badges = (
            '<div class="coord-badges">'
            + "".join(
                f'<span class="coord-badge">{_esc(tag)}</span>' for tag in tags
            )
            + "</div>"
        )
    source_text = quote.get("source_text", "")
    return (
        f'<div class="evidence-item">{badges}'
        f"<pre>{_esc(source_text)}</pre></div>"
    )


def _render_claim_comparison(
    item: dict[str, Any],
    evidence: dict[str, Any] | None,
) -> list[str]:
    """Render side-by-side disputed manuscript claim vs cited-paper evidence."""
    parts = ['<div class="comparison-grid">']
    parts.append('<div class="comparison-pane comparison-claim">')
    parts.append("<h3>Disputed manuscript claim</h3>")
    assertion = item.get("assertion")
    claim = item.get("claim")
    context = item.get("context")
    if assertion is not None:
        parts.append(f"<h4>Disputed assertion</h4><pre>{_esc(assertion)}</pre>")
    if claim is not None and claim != assertion:
        parts.append(f"<h4>Original sentence</h4><pre>{_esc(claim)}</pre>")
    elif claim is not None and assertion is None:
        parts.append(f"<h4>Original sentence</h4><pre>{_esc(claim)}</pre>")
    if context is not None:
        parts.append(f"<h4>Context</h4><pre>{_esc(context)}</pre>")
    parts.append("</div>")

    parts.append('<div class="comparison-pane comparison-evidence">')
    parts.append("<h3>Source evidence</h3>")
    if evidence:
        parts.append(
            "<p>Bibliographic attribution: "
            + _esc(evidence.get("attribution", "unverified"))
            + "</p>"
        )
        coord_tags = _collect_coord_tags(item, evidence)
        if coord_tags:
            parts.append(
                '<div class="coord-badges">'
                + "".join(
                    f'<span class="coord-badge">{_esc(tag)}</span>'
                    for tag in coord_tags
                )
                + "</div>"
            )
        quotes = evidence.get("quotes") or []
        for quote in quotes:
            if isinstance(quote, dict):
                parts.append(_render_quote_block(quote))
    else:
        parts.append(
            '<p class="muted">No verified verbatim source evidence attached.'
            "</p>"
        )
    parts.append("</div>")
    parts.append("</div>")
    return parts


def _corrections_html(report: dict[str, Any], sources: dict[str, str]) -> str:
    """Render escaped findings linked to unchanged source-line text."""
    policy = report.get("policy")
    if policy not in ("exploratory", "submission-ready"):
        policy = "invalid"
    submission_ready = bool(report.get("submission_ready", False))
    corrections = list(report.get("corrections", []))
    bib_count = sum(
        1 for item in corrections if _finding_category(item) == "bibliography"
    )
    claim_count = sum(
        1 for item in corrections if _finding_category(item) == "claims"
    )
    blocks = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{_REPORT_CSP}">',
        "<title>Citation correction report</title>",
        f"<style>{_REPORT_CSS}</style>",
        "</head><body><h1>Citation correction report</h1>",
        (
            f'<div class="notice"><p>Policy: <strong>{_esc(policy)}</strong>; '
            f"submission ready: <strong>{_esc(submission_ready)}</strong>. "
            "No edits were applied. Proposed wording is unapproved and must "
            "be independently checked after application.</p></div>"
        ),
    ]
    blocks.extend(_render_summary_cards(report))
    blocks.extend(
        [
            '<div class="view-tabs" role="region" '
            'aria-label="Filter findings by category">',
            '<input class="tab-radio" type="radio" name="finding-view" '
            'id="view-all" checked>',
            '<input class="tab-radio" type="radio" name="finding-view" '
            'id="view-bib">',
            '<input class="tab-radio" type="radio" name="finding-view" '
            'id="view-claims">',
            '<div class="tab-bar">',
            f'<label class="tab-label" for="view-all">'
            f"All ({len(corrections)})</label>",
            f'<label class="tab-label" for="view-bib">'
            f"Bibliography ({bib_count})</label>",
            f'<label class="tab-label" for="view-claims">'
            f"Claims ({claim_count})</label>",
            "</div>",
            '<div class="findings-list">',
        ]
    )
    indices = {path: index for index, path in enumerate(sources)}
    line_findings: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in corrections:
        category = _finding_category(item)
        cat_class = (
            "finding-bib"
            if category == "bibliography"
            else "finding-claim"
            if category == "claims"
            else "finding-other"
        )
        finding_id = _esc(item["finding_id"])
        verdict = item.get("verdict")
        status = item.get("status")
        pill_parts = [f'<span class="pill pill-info">{_esc(category)}</span>']
        if verdict:
            pill_cls = (
                "pill-critical"
                if verdict in ("CONTRADICTS", "UNSUPPORTED")
                else "pill-warn"
            )
            pill_parts.append(
                f'<span class="pill {pill_cls}">{_esc(verdict)}</span>'
            )
        elif status:
            pill_cls = (
                "pill-critical"
                if status in ("RETRACTED", "MISMATCH", "NOT_FOUND")
                else "pill-warn"
            )
            pill_parts.append(
                f'<span class="pill {pill_cls}">{_esc(status)}</span>'
            )
        blocks += [
            f'<section class="finding {cat_class}" '
            f'data-category="{_esc(category)}" id="finding-{finding_id}">',
            '<div class="finding-header">'
            f"<h2>{_esc(item['type'])}</h2>"
            + "".join(pill_parts)
            + "</div>",
        ]
        locations = [("Manuscript", item["location"])] + [
            ("Bibliography", location)
            for location in item["bibliography_locations"]
        ]
        for label, location in locations:
            path, line = location["file"], location["line"]
            anchor = None
            if (
                path in indices
                and type(line) is int
                and 1 <= line <= len(sources[path].splitlines())
            ):
                anchor = f"source-{indices[path]}-line-{line}"
                line_findings.setdefault((path, line), []).append(item)
            where = _esc(
                f"{label}: {path or 'unknown location'}:"
                f"{line or 'unknown line'}"
            )
            blocks.append(
                f'<p><a href="#{anchor}">{where}</a></p>'
                if anchor
                else f"<p>{where}</p>"
            )
        evidence = item.get("source_evidence")
        if category == "claims" or evidence is not None:
            blocks.extend(_render_claim_comparison(item, evidence))
            detail_fields: tuple[tuple[str, Any], ...] = (
                ("Finding", item.get("detail")),
                ("Publication status", item.get("publication_status")),
                ("Next action", item["next_action"]["instruction"]),
            )
        else:
            detail_fields = (
                ("Disputed assertion", item.get("assertion")),
                ("Original sentence", item.get("claim")),
                ("Context", item.get("context")),
                ("Finding", item.get("detail")),
                ("Publication status", item.get("publication_status")),
                ("Next action", item["next_action"]["instruction"]),
            )
        for label, value in detail_fields:
            if value is not None:
                rendered = (
                    value
                    if isinstance(value, str)
                    else json.dumps(value, ensure_ascii=False, indent=2)
                )
                blocks.append(f"<h3>{_esc(label)}</h3><pre>{_esc(rendered)}</pre>")
        proposal = item.get("proposed_correction")
        if proposal:
            blocks.append("<h3>Unapproved judge-authored proposal</h3>")
            blocks.append(
                "<pre>"
                + _esc(json.dumps(proposal, ensure_ascii=False, indent=2))
                + "</pre>"
            )
        blocks += [
            (
                "<details><summary>Exact identifiers and evidence "
                "metadata</summary><pre>"
            ),
            _esc(json.dumps(item, ensure_ascii=False, indent=2)),
            "</pre></details></section>",
        ]
    blocks.append("</div></div>")
    for path, content in sources.items():
        index = indices[path]
        blocks += [f"<h2>{_esc(path)}</h2><pre>"]
        for number, line in enumerate(content.splitlines(keepends=True), 1):
            findings = line_findings.get((path, number), [])
            css = "line marked" if findings else "line"
            blocks.append(
                f'<span class="{css}" id="source-{index}-line-{number}">'
                f'<span class="number">{number}</span>'
            )
            for item in findings:
                finding_ref = _esc(item["finding_id"])
                blocks.append(
                    f'<a class="badge" href="#finding-{finding_ref}">'
                    f"{_esc(item['type'])}</a>"
                )
            blocks.append(
                '<code class="source-text">'
                + html.escape(line)
                + "</code></span>"
            )
        blocks.append("</pre>")
    blocks.append("</body></html>")
    return "".join(blocks)


def _audit_markdown(
    rep: dict[str, Any], ver: dict[str, Any], coverage: dict[str, Any]
) -> str:
    label = (
        "SUBMISSION READY"
        if rep["submission_ready"]
        else "EXPLORATORY PROGRESS"
        if rep["ok"]
        else "NEEDS ATTENTION"
    )
    lines = [
        f"# cite-check audit — {label}",
        "",
        f"- policy: `{rep['policy']}`",
        f"- input complete: {rep['input_complete']}; "
        f"assessment complete: {rep['complete']}",
        f"- submission ready: {rep['submission_ready']}",
        f"- manuscript: `{rep['tex']}`",
        f"- bib: {', '.join('`%s`' % b for b in rep['bibs']) or '(none)'}",
        f"- citation instances: {rep['n_instances']} over {rep['n_keys']} keys",
        f"- existence: {rep['existence_counts']}",
        f"- support: {rep['support_counts']} "
        f"(missing: {rep['support_missing']})",
        f"- checked: {rep['checked']}",
        "",
    ]
    lines += [
        "## Coverage",
        "",
        "| axis | assessed / expected | outcomes |",
        "|---|---|---|",
    ]
    for name, axis in rep["coverage"].items():
        lines.append(
            f"| {name} | {axis['assessed']} / {axis['expected']} | "
            f"{axis['counts']} |"
        )
    lines += [
        "",
        "Assessment includes negative and inaccessible outcomes; "
        "it is not a readiness claim. Provenance verification checks local "
        "export receipts, not registry signatures.",
        "",
    ]
    for title, items in (
        ("Failures", rep["failures"]),
        ("Warnings", rep["warnings"]),
    ):
        lines += [f"## {title} ({len(items)})", ""]
        for it in items:
            where = (
                f" ({os.path.basename(it['file'])}:{it.get('line', '—')})"
                if it.get("file")
                else ""
            )
            lines.append(
                f"- **{it['type']}** `{it.get('key', '')}`{where}: "
                f"{it.get('status') or it.get('verdict') or ''} "
                f"{it.get('detail') or ''}".rstrip()
            )
            if it.get("claim"):
                lines.append(f"  > {it['claim']}")
            if it.get("atom"):
                lines.append(f"  Atom `{it['atom_id']}`: {it['atom']}")
        lines.append("")
    lines += [
        "## Per key",
        "",
        "| key | existence | id | support verdicts |",
        "|---|---|---|---|",
    ]
    for key in sorted(coverage):
        v = ver.get(key, {})
        lines.append(
            f"| `{key}` | {v.get('status', '—')} | "
            f"{v.get('id', '')} | {coverage[key]} |"
        )
    return "\n".join(lines) + "\n"
