"""Stateful human-in-the-loop finding triage with anti-sycophancy guards.

Cleanly separates user input actions (``accept``, ``mark_fixed``, ``dispute``,
``defer``, ``wont_fix``) from persisted disposition states (``OPEN``,
``ACCEPTED``, ``FIXED``, ``DISPUTED``, ``DISPUTED_UNSUBSTANTIATED``,
``DEFERRED``, ``WONTFIX``), persisting schema-compliant ``triage_state.json``.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re
from typing import Any

from deep_review_engine import exceptions
from deep_review_engine import persistence

VALID_TRIAGE_ACTIONS: frozenset[str] = frozenset(
    {"accept", "mark_fixed", "dispute", "defer", "wont_fix"}
)

_ACTION_ALIASES: dict[str, str] = {
    "fix": "mark_fixed",
    "fixed": "mark_fixed",
    "wontfix": "wont_fix",
    "won't_fix": "wont_fix",
}

_SIMPLE_ACTION_TO_STATE: dict[str, str] = {
    "accept": "ACCEPTED",
    "mark_fixed": "FIXED",
    "defer": "DEFERRED",
    "wont_fix": "WONTFIX",
}

_MIN_DISPUTE_EVIDENCE_CHARS = 10


def _utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 Z format."""
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _norm_ws(text: str) -> str:
    """Collapses whitespace for revised-document diff checking."""
    return re.sub(r"\s+", " ", text).strip()


def _normalize_action(raw_action: str) -> str:
    """Normalizes and validates a triage input action."""
    key = raw_action.strip().lower()
    key = _ACTION_ALIASES.get(key, key)
    if key not in VALID_TRIAGE_ACTIONS:
        raise exceptions.TriageError(
            f"Invalid triage action {raw_action!r}; expected one of "
            f"{sorted(VALID_TRIAGE_ACTIONS)}.",
            details={"action": raw_action},
        )
    return key


def _compute_re_review_scope(
    finding: dict[str, Any],
    revised_doc_path: pathlib.Path | str | None,
) -> dict[str, Any] | None:
    """Checks whether a finding's anchor quote changed in a revised file."""
    if revised_doc_path is None:
        return None
    rev_path = pathlib.Path(revised_doc_path).expanduser()
    if not rev_path.is_file():
        return {
            "revised_doc_path": str(rev_path),
            "file_exists": False,
            "quote_still_present": None,
            "re_review_recommended": True,
            "note": "Revised file not found on disk; manual re-check needed.",
        }
    anchor = finding.get("anchor") or {}
    quote = _norm_ws(str(anchor.get("exact_quote") or ""))
    rev_text = _norm_ws(rev_path.read_text(encoding="utf-8", errors="replace"))
    still_present = bool(quote) and (quote.lower() in rev_text.lower())
    return {
        "revised_doc_path": str(rev_path),
        "file_exists": True,
        "quote_still_present": still_present,
        "re_review_recommended": not still_present,
        "note": (
            "Anchor quote changed or removed in revised manuscript; target "
            "section should be re-verified."
            if not still_present
            else "Anchor quote still appears verbatim in revised manuscript."
        ),
    }


def apply_triage_action(
    run_dir: pathlib.Path | str,
    finding_id: str,
    action: str,
    *,
    rationale: str = "",
    evidence_note: str = "",
    artifact_ref: str | None = None,
    ledger: dict[str, Any] | None = None,
    revised_doc_path: pathlib.Path | str | None = None,
) -> dict[str, Any]:
    """Applies a triage action to a verified finding and persists state.

    Anti-sycophancy guard: a ``dispute`` without concrete ``evidence_note``
    (>= 10 characters) or ``artifact_ref`` (or ``revised_doc_path``) is
    recorded as ``DISPUTED_UNSUBSTANTIATED`` rather than silently dismissed.

    Args:
        run_dir: Run directory containing ``ledger.json`` and
            ``triage_state.json``.
        finding_id: Canonical ledger ``cluster_id`` (e.g. ``F-001``).
        action: User input action (``accept``, ``mark_fixed``, ``dispute``,
            ``defer``, ``wont_fix``).
        rationale: Short user explanation recorded in triage history.
        evidence_note: Verifiable technical counter-evidence supporting a
            dispute.
        artifact_ref: Optional file path, diff ref, or URL backing a dispute.
        ledger: Optional pre-loaded ``ReviewLedger`` dict.
        revised_doc_path: Optional path to a revised manuscript for diff-aware
            re-review scope calculation.

    Returns:
        Dictionary with ``ok``, ``cluster_id``, ``action``,
        ``resulting_state``, ``anti_sycophancy_triggered``, ``re_review_scope``,
        ``triage_state_path``, and ``item``.

    Raises:
        TriageError: If ``finding_id`` is not in ``ledger.json`` or ``action``
            is invalid.
    """
    norm_action = _normalize_action(action)
    rdir = persistence.ensure_run_dir(run_dir)

    if ledger is None:
        ledger_path = persistence.run_file_path(rdir, "ledger")
        if not ledger_path.is_file():
            raise exceptions.TriageError(
                f"Cannot triage finding: missing {ledger_path}."
            )
        loaded = persistence.read_json(ledger_path)
        if not isinstance(loaded, dict):
            raise exceptions.TriageError("ledger.json must be a JSON object.")
        ledger = loaded

    findings_by_id = {
        str(item["cluster_id"]): item
        for item in (ledger.get("verified_findings") or [])
        if item.get("cluster_id")
    }
    cluster_id = finding_id.strip()
    if cluster_id not in findings_by_id:
        raise exceptions.TriageError(
            f"Finding {cluster_id!r} not found in ledger.json.",
            details={"finding_id": cluster_id},
        )
    finding = findings_by_id[cluster_id]

    clean_evidence = evidence_note.strip()
    clean_ref = artifact_ref.strip() if isinstance(artifact_ref, str) else None
    if clean_ref == "":
        clean_ref = None
    if clean_ref is None and revised_doc_path is not None:
        clean_ref = str(pathlib.Path(revised_doc_path).expanduser())

    anti_sycophancy_triggered = False
    if norm_action == "dispute":
        has_concrete_evidence = (
            len(clean_evidence) >= _MIN_DISPUTE_EVIDENCE_CHARS
            or clean_ref is not None
        )
        if has_concrete_evidence:
            resulting_state = "DISPUTED"
        else:
            resulting_state = "DISPUTED_UNSUBSTANTIATED"
            anti_sycophancy_triggered = True
    else:
        resulting_state = _SIMPLE_ACTION_TO_STATE[norm_action]

    combined_rationale = rationale.strip() or clean_evidence
    if anti_sycophancy_triggered and not combined_rationale:
        combined_rationale = (
            "Dispute lacked verifiable evidence_note or artifact_ref; "
            "recorded as DISPUTED_UNSUBSTANTIATED."
        )
    elif not combined_rationale:
        combined_rationale = f"User applied action '{norm_action}'."

    now_iso = _utc_now_iso()
    fingerprint = str(ledger.get("document_fingerprint") or "00000000")
    triage_path = persistence.run_file_path(rdir, "triage_state")

    history_entry = {
        "timestamp": now_iso,
        "action": norm_action,
        "resulting_state": resulting_state,
        "rationale": combined_rationale,
        "evidence_ref": clean_ref,
    }

    def _update(existing: Any) -> dict[str, Any]:
        has_valid_items = isinstance(existing, dict) and isinstance(
            existing.get("items"),
            list,
        )
        doc: dict[str, Any] = (
            dict(existing)
            if has_valid_items
            else {
                "schema_version": "1.0.0",
                "document_fingerprint": fingerprint,
                "updated_at": now_iso,
                "items": [],
            }
        )
        items_by_id: dict[str, dict[str, Any]] = {
            str(it["cluster_id"]): dict(it) for it in doc["items"]
        }
        # Seed any uninitialized verified findings as OPEN.
        for cid in sorted(findings_by_id):
            if cid not in items_by_id:
                items_by_id[cid] = {
                    "cluster_id": cid,
                    "state": "OPEN",
                    "last_action": None,
                    "history": [],
                }
        entry = items_by_id[cluster_id]
        entry["state"] = resulting_state
        entry["last_action"] = norm_action
        entry["history"] = list(entry.get("history") or []) + [history_entry]
        items_by_id[cluster_id] = entry

        doc["schema_version"] = "1.0.0"
        doc["document_fingerprint"] = fingerprint
        doc["updated_at"] = now_iso
        doc["items"] = [items_by_id[cid] for cid in sorted(items_by_id)]
        return doc

    updated_doc = persistence.locked_update_json(
        triage_path,
        _update,
        default=None,
    )
    updated_item = next(
        it for it in updated_doc["items"] if it["cluster_id"] == cluster_id
    )
    re_review_scope = _compute_re_review_scope(finding, revised_doc_path)

    return {
        "ok": True,
        "cluster_id": cluster_id,
        "action": norm_action,
        "resulting_state": resulting_state,
        "anti_sycophancy_triggered": anti_sycophancy_triggered,
        "re_review_scope": re_review_scope,
        "triage_state_path": str(triage_path),
        "item": updated_item,
    }
