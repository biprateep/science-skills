"""Stage 1 signal harvester with contamination guards and egress redaction.

Supports on-demand user context (``context_files``, ``context_text``,
``chat_logs``, ``examples``), portable ``record_signal``, optional Claude
JSONL, dynamic Codex session discovery (not limited to ``rollout-*.jsonl``),
WAL-safe Antigravity SQLite (``?mode=ro`` without ``immutable=1``),
``.eval-runs/``, ``git log``, and read-only ``status_cmd`` contracts.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
from typing import Any

from harness_update_engine import config
from harness_update_engine import exceptions
from harness_update_engine import models
from harness_update_engine import redactor

# Inline shell writes that can mutate files opaquely (mirrored from co-writer).
_SHELL_WRITES_RE = re.compile(
    r"open\([^)]*['\"][wa]\+?['\"]|\.write_text\(|\.write\(|\bsed\s+-i"
    r"|\bperl\s+-\w*i|\btee\b|(?<!\d)>\s*\S+|\b(?:mv|cp|rsync)\s+\S+\s+\S+"
    r"|\bgit\s+(?:apply|am|checkout|restore|stash\s+pop)\b|\bpatch\b"
)
_MCP_TOOL_RE = re.compile(r"\bmcp__([a-z0-9][a-z0-9_-]*?)__[a-z0-9_-]+\b", re.I)
_SKILL_SCRIPT_RE = re.compile(
    r"\bharness/([a-z0-9][a-z0-9_-]*)/(?:scripts|mcp)/[^\s'\"`)]+", re.I
)
_SKILL_MD_RE = re.compile(r"\bharness/([a-z0-9][a-z0-9_-]*)/SKILL\.md\b", re.I)
_REPO_SCRIPT_RE = re.compile(
    r"\b(?:scripts/install(?:_config\.py|\.sh)|scripts/uninstall\.sh|"
    r"evaluation/|evals/|docs/index\.md|\.github/workflows/)\S*",
    re.I,
)
_EXIT_CODE_RE = re.compile(
    r"(?:exit(?:ed)?\s+(?:code|status)\s*[:=]?\s*(-?\d+)|"
    r"\b(SIGKILL|SIGTERM|SIGSEGV|timeout|timed out)\b)",
    re.I,
)
_USER_DOMAIN_ONLY_RE = re.compile(
    r"\b(?:ModuleNotFoundError|KeyError|ZeroDivisionError|SyntaxError|"
    r"AssertionError|NameError)\b"
)
_WORD_RE = re.compile(r"[a-z0-9]+")


def _signal_id(parts: Sequence[str]) -> str:
    """Computes a stable content-addressed signal ID."""
    digest = hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"sig-{digest}"


def _opaque_writes(command: str) -> bool:
    """Returns True if a shell command performs an opaque inline file write."""
    return bool(_SHELL_WRITES_RE.search(command or ""))


def _six_grams(text: str) -> set[tuple[str, ...]]:
    """Extracts lowercase word 6-grams for agent-span overlap filtering."""
    words = _WORD_RE.findall((text or "").lower())
    if len(words) < 6:
        return set()
    return {tuple(words[i : i + 6]) for i in range(len(words) - 5)}


def is_agent_span_contaminated(
    candidate_text: str,
    agent_texts: Sequence[str],
    *,
    overlap_threshold: float = 0.5,
) -> bool:
    """Returns True when ``candidate_text`` echoes prior agent 6-grams."""
    cand_grams = _six_grams(candidate_text)
    if not cand_grams:
        return False
    agent_grams: set[tuple[str, ...]] = set()
    for text in agent_texts:
        agent_grams |= _six_grams(text)
    if not agent_grams:
        return False
    overlap = len(cand_grams & agent_grams) / len(cand_grams)
    return overlap >= overlap_threshold


def extract_runner_exit(
    text: str, exit_code: int | None = None
) -> dict[str, Any] | None:
    """Extracts a ``RunnerExit`` annotation for non-zero exits or signals."""
    signal_name = ""
    code = exit_code
    match = _EXIT_CODE_RE.search(text or "")
    if match:
        if match.group(1) and code is None:
            code = int(match.group(1))
        if match.group(2):
            signal_name = match.group(2).upper()
    if code is not None and code != 0:
        return {
            "exit_code": code,
            "signal": signal_name or ("SIGKILL" if code in (-9, 137) else ""),
            "timed_out": "TIMEOUT" in signal_name or "TIMED OUT" in signal_name,
        }
    if signal_name:
        return {
            "exit_code": code,
            "signal": signal_name,
            "timed_out": "TIMEOUT" in signal_name or "TIMED OUT" in signal_name,
        }
    return None


def attribute_signal(
    text: str,
    *,
    known_skills: Sequence[str],
    active_skill: str | None = None,
    user_target: str | None = None,
) -> tuple[str, str, str]:
    """Deterministically attributes a signal by strict priority order.

    Priority order (Pilot 1):
      1. ``mcp__<skill>__*`` tool names -> ``("mcp", skill, "mcp_prefix")``
      2. ``harness/<name>/{scripts,mcp}/`` -> ``("skill", name,
         "skill_script")``
      3. ``scripts/install*`` / ``evaluation/`` / ``evals/`` / ``docs/`` ->
         ``("repo_script", surface, "repo_script")``
      4. Active ``SKILL.md`` path or explicit active skill ->
         ``("skill", skill, "active_skill")``
      5. Explicit user target override -> ``("skill", target, "user_override")``
      6. Otherwise unattributed (never blames a skill for user-domain errors).
    """
    skill_set = set(known_skills)
    raw = text or ""

    mcp_match = _MCP_TOOL_RE.search(raw)
    if mcp_match:
        cand = mcp_match.group(1).lower().replace("_", "-")
        if not skill_set or cand in skill_set:
            return "mcp", cand, "mcp_prefix"

    script_match = _SKILL_SCRIPT_RE.search(raw)
    if script_match:
        cand = script_match.group(1).lower()
        if not skill_set or cand in skill_set:
            return "skill", cand, "skill_script"

    repo_match = _REPO_SCRIPT_RE.search(raw)
    if repo_match:
        hit = repo_match.group(0).lower()
        if hit.startswith("scripts/install") or hit.startswith(
            "scripts/uninstall"
        ):
            return "installer", "repo:scripts", "repo_script"
        if hit.startswith("evaluation/") or hit.startswith("evals/"):
            return "eval", "repo:evaluation", "repo_script"
        return "repo_script", "repo:scripts", "repo_script"

    skill_md_match = _SKILL_MD_RE.search(raw)
    if skill_md_match:
        cand = skill_md_match.group(1).lower()
        if not skill_set or cand in skill_set:
            return "skill", cand, "active_skill"

    if user_target:
        cleaned = user_target.strip().lower()
        if cleaned:
            return "skill", cleaned, "user_override"

    if active_skill:
        cleaned = active_skill.strip().lower()
        if cleaned and (not skill_set or cleaned in skill_set):
            # Do not blame an active skill for plain user-domain code bugs
            # unless the error actually references the skill or its tools.
            if not _USER_DOMAIN_ONLY_RE.search(raw) or cleaned in raw.lower():
                return "skill", cleaned, "active_skill"

    return "unknown", "unattributed", "unattributed"


def load_excluded_session_ids(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> set[str]:
    """Loads session IDs excluded from harvesting (self-session guard)."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=False
    )
    records = config.read_jsonl(base / "excluded_session_ids.jsonl")
    return {
        str(rec["session_id"])
        for rec in records
        if isinstance(rec, Mapping) and rec.get("session_id")
    }


def record_excluded_session_id(
    session_id: str,
    *,
    reason: str = "harness_update_self_session",
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Appends a session ID to ``excluded_session_ids.jsonl``."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    ledger = base / "excluded_session_ids.jsonl"
    config.append_jsonl(
        ledger,
        {
            "session_id": session_id,
            "reason": reason,
            "timestamp": config.utc_now_iso(),
        },
    )
    return ledger


def _redact_signal(
    signal: models.SignalRecord,
    red: redactor.Redactor,
) -> tuple[models.SignalRecord, int]:
    """Applies mandatory single-pass redaction and verifies 0% leaks."""
    summary, c1, _ = red.redact_text(signal.summary)
    evidence, c2, _ = red.redact_text(signal.evidence)
    workspace, c3, _ = red.redact_text(signal.workspace)
    signal.summary = summary
    signal.evidence = evidence
    signal.workspace = workspace
    serialized = json.dumps(signal.to_dict(), ensure_ascii=False)
    red.assert_zero_leaks(serialized, context=f"signal:{signal.signal_id}")
    return signal, c1 + c2 + c3


def record_signal(
    *,
    target: str,
    summary: str,
    evidence: str = "",
    severity: str = "feedback",
    source: str = "log",
    harness: str = "manual",
    workspace: str = "",
    target_type: str | None = None,
    session_id: str = "",
    runner_exit: Mapping[str, Any] | None = None,
    flags: Sequence[str] = (),
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Records one redacted signal in ``$RESEARCH_HARNESS_MAINTENANCE_HOME``."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    config.assert_write_allowed(base, repo_root=repo_root)
    known = [
        t.name
        for t in config.discover_targets(repo_root, include_repo_surfaces=False)
    ]
    inferred_type, inferred_target, attr_rule = attribute_signal(
        f"{target} {summary} {evidence}",
        known_skills=known,
        user_target=target,
    )
    final_type = target_type or inferred_type
    final_target = target.strip() or inferred_target
    stamp = config.utc_now_iso()
    sig = models.SignalRecord(
        signal_id=_signal_id([stamp, source, final_target, summary]),
        timestamp=stamp,
        source=source,
        harness=harness,
        workspace=workspace,
        target_type=final_type,
        target=final_target,
        attribution_rule=("user_override" if target.strip() else attr_rule),
        severity=severity,
        summary=summary,
        evidence=evidence,
        session_id=session_id,
        runner_exit=dict(runner_exit) if runner_exit else None,
        flags=list(flags),
    )
    red = redactor.default_redactor()
    sig, redactions = _redact_signal(sig, red)
    signals_path = base / "signals.jsonl"
    config.append_jsonl(signals_path, sig.to_dict())
    return {
        "signal": sig.to_dict(),
        "signals_path": str(signals_path),
        "redactions_applied": redactions,
        "forbidden_leak_hits": 0,
    }


def _read_bounded_text(path: pathlib.Path, max_bytes: int = 200_000) -> str:
    """Reads up to ``max_bytes`` of UTF-8 text safely."""
    with path.open("rb") as stream:
        data = stream.read(max_bytes)
    return data.decode("utf-8", errors="replace")


def ingest_user_context(
    *,
    context_files: Sequence[str | pathlib.Path] = (),
    context_text: str = "",
    chat_logs: Sequence[str | pathlib.Path] = (),
    examples: Sequence[str | pathlib.Path] = (),
    target_hint: str | None = None,
    known_skills: Sequence[str] = (),
    red: redactor.Redactor | None = None,
) -> tuple[list[models.SignalRecord], int]:
    """Ingests user-provided scoping context, chat logs, and examples."""
    active_red = red if red is not None else redactor.default_redactor()
    signals: list[models.SignalRecord] = []
    redactions = 0
    stamp = config.utc_now_iso()

    if context_text and context_text.strip():
        t_type, target, rule = attribute_signal(
            context_text, known_skills=known_skills, user_target=target_hint
        )
        sig = models.SignalRecord(
            signal_id=_signal_id(["user_context", target, context_text[:120]]),
            timestamp=stamp,
            source="user_context",
            harness="manual",
            workspace="",
            target_type=t_type,
            target=target,
            attribution_rule=rule,
            severity="feedback",
            summary=context_text.strip()[:280],
            evidence=context_text.strip()[:4000],
            runner_exit=extract_runner_exit(context_text),
            flags=["user_supplied"],
        )
        sig, count = _redact_signal(sig, active_red)
        signals.append(sig)
        redactions += count

    file_groups: tuple[tuple[str, Sequence[str | pathlib.Path]], ...] = (
        ("user_context", context_files),
        ("chat_log", chat_logs),
        ("user_context", examples),
    )
    for source_kind, paths in file_groups:
        for raw_path in paths:
            path = pathlib.Path(raw_path).expanduser().resolve()
            if not path.is_file():
                continue
            body = _read_bounded_text(path)
            if config.SELF_SESSION_SENTINEL in body:
                continue
            t_type, target, rule = attribute_signal(
                f"{path.name}\n{body}",
                known_skills=known_skills,
                user_target=target_hint,
            )
            sig = models.SignalRecord(
                signal_id=_signal_id([source_kind, str(path), body[:120]]),
                timestamp=stamp,
                source=source_kind,
                harness="manual",
                workspace="",
                target_type=t_type,
                target=target,
                attribution_rule=rule,
                severity="feedback",
                summary=f"User-supplied {source_kind}: {path.name}",
                evidence=body[:4000],
                runner_exit=extract_runner_exit(body),
                flags=["user_supplied"],
            )
            sig, count = _redact_signal(sig, active_red)
            signals.append(sig)
            redactions += count

    return signals, redactions


def _extract_claude_text(
    record: Mapping[str, Any],
) -> tuple[str, str, str, str]:
    """Extracts ``(role, cwd, session_id, text)`` from one Claude JSONL line."""
    role = str(record.get("type") or record.get("role") or "")
    cwd = str(record.get("cwd") or record.get("workspace") or "")
    session_id = str(record.get("sessionId") or record.get("session_id") or "")
    parts: list[str] = []
    message = record.get("message")
    if isinstance(message, Mapping):
        role = str(message.get("role") or role)
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, Mapping):
                    for key in ("text", "name", "content", "input"):
                        val = block.get(key)
                        if isinstance(val, str):
                            parts.append(val)
                        elif isinstance(val, Mapping):
                            parts.append(json.dumps(val))
    for key in ("text", "command", "error", "tool_name", "output"):
        val = record.get(key)
        if isinstance(val, str):
            parts.append(val)
    return role, cwd, session_id, "\n".join(parts)


def harvest_claude_jsonl(
    projects_dir: pathlib.Path,
    *,
    allowed_roots: Sequence[pathlib.Path],
    known_skills: Sequence[str],
    excluded_sessions: set[str],
    red: redactor.Redactor,
    stats: dict[str, int],
) -> list[models.SignalRecord]:
    """Harvests allowlisted Claude Code JSONL transcripts with safety guards."""
    if not projects_dir.is_dir():
        return []
    signals: list[models.SignalRecord] = []
    for jsonl_path in sorted(projects_dir.rglob("*.jsonl")):
        agent_texts: list[str] = []
        active_skill: str | None = None
        session_id = jsonl_path.stem
        if session_id in excluded_sessions:
            stats["excluded_self_sessions"] += 1
            continue
        raw_lines = _read_bounded_text(
            jsonl_path, max_bytes=1_000_000
        ).splitlines()
        if any(config.SELF_SESSION_SENTINEL in line for line in raw_lines):
            stats["excluded_self_sessions"] += 1
            continue
        for idx, line in enumerate(raw_lines):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, Mapping):
                continue
            stats["raw_events"] += 1
            role, cwd, rec_sid, text = _extract_claude_text(rec)
            sid = rec_sid or session_id
            if sid in excluded_sessions:
                stats["excluded_self_sessions"] += 1
                continue
            if cwd and not config.is_workspace_allowed(cwd, allowed_roots):
                stats["filtered_unlisted_workspace"] += 1
                continue
            if not cwd and allowed_roots:
                if not any(str(root) in text for root in allowed_roots):
                    stats["filtered_unlisted_workspace"] += 1
                    continue
            skill_hit = _SKILL_MD_RE.search(text)
            if skill_hit:
                active_skill = skill_hit.group(1).lower()
            if role in ("assistant", "model"):
                agent_texts.append(text)
            if _opaque_writes(text):
                stats["filtered_opaque_writes"] += 1
                continue
            if role == "user" and is_agent_span_contaminated(text, agent_texts):
                stats["filtered_agent_spans"] += 1
                continue
            runner_exit = extract_runner_exit(
                text,
                exit_code=(
                    int(rec["exit_code"])
                    if isinstance(rec.get("exit_code"), int)
                    else None
                ),
            )
            t_type, target, attr_rule = attribute_signal(
                text, known_skills=known_skills, active_skill=active_skill
            )
            if target == "unattributed":
                stats["filtered_user_domain"] += 1
                continue
            sig = models.SignalRecord(
                signal_id=_signal_id(["claude", sid, str(idx), target]),
                timestamp=str(rec.get("timestamp") or config.utc_now_iso()),
                source="claude",
                harness="claude-code",
                workspace=cwd,
                target_type=t_type,
                target=target,
                attribution_rule=attr_rule,
                severity="error"
                if runner_exit or "error" in text.lower()
                else "info",
                summary=text.splitlines()[0][:240]
                if text
                else f"Event in {target}",
                evidence=text[:2000],
                session_id=sid,
                runner_exit=runner_exit,
            )
            sig, count = _redact_signal(sig, red)
            stats["redactions_applied"] += count
            signals.append(sig)
    return signals


def _codex_imported_ids(codex_home: pathlib.Path) -> set[str]:
    """Loads imported session IDs to avoid duplicating Claude transcripts."""
    raw = config.read_json(
        codex_home / "external_agent_session_imports.json", {}
    )
    if not isinstance(raw, Mapping):
        return set()
    records = raw.get("records") or ()
    return {
        str(rec["imported_thread_id"])
        for rec in records
        if isinstance(rec, Mapping) and rec.get("imported_thread_id")
    }


def discover_codex_session_files(
    codex_home: pathlib.Path,
) -> list[pathlib.Path]:
    """Dynamically discovers all Codex session JSONL/JSON files (Pilot 1 §2.5).

    Inspects ``sessions/`` and ``archived_sessions/`` recursively rather than
    hardcoding only ``rollout-*.jsonl``.
    """
    discovered: list[pathlib.Path] = []
    for sub in ("sessions", "archived_sessions"):
        root = codex_home / sub
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix in (".jsonl", ".json"):
                discovered.append(path)
    return discovered


def _iter_codex_records(path: pathlib.Path) -> Iterator[Mapping[str, Any]]:
    """Yields JSON object records from either JSONL or JSON Codex sessions."""
    text = _read_bounded_text(path, max_bytes=1_000_000)
    if path.suffix == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return
        if isinstance(parsed, Mapping):
            events = parsed.get("events") or parsed.get("items")
            if isinstance(events, list):
                for item in events:
                    if isinstance(item, Mapping):
                        yield item
            else:
                yield parsed
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, Mapping):
                    yield item
        return
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, Mapping):
            yield parsed


def harvest_codex_sessions(
    codex_home: pathlib.Path,
    *,
    allowed_roots: Sequence[pathlib.Path],
    known_skills: Sequence[str],
    excluded_sessions: set[str],
    red: redactor.Redactor,
    stats: dict[str, int],
) -> list[models.SignalRecord]:
    """Harvests dynamically discovered Codex sessions with import dedup."""
    if not codex_home.is_dir():
        return []
    imported = _codex_imported_ids(codex_home)
    signals: list[models.SignalRecord] = []
    for path in discover_codex_session_files(codex_home):
        session_id = path.stem
        if (
            session_id in excluded_sessions
            or session_id in imported
            or session_id[-36:] in imported
        ):
            stats["deduped_codex_imports"] += 1
            continue
        raw_text = _read_bounded_text(path, max_bytes=1_000_000)
        if config.SELF_SESSION_SENTINEL in raw_text:
            stats["excluded_self_sessions"] += 1
            continue
        session_cwd = ""
        active_skill: str | None = None
        for idx, rec in enumerate(_iter_codex_records(path)):
            stats["raw_events"] += 1
            payload = rec.get("payload")
            payload_map = payload if isinstance(payload, Mapping) else rec
            if payload_map.get("cwd"):
                session_cwd = str(payload_map["cwd"])
            text = json.dumps(payload_map, ensure_ascii=False)
            if session_cwd and not config.is_workspace_allowed(
                session_cwd, allowed_roots
            ):
                stats["filtered_unlisted_workspace"] += 1
                continue
            if not session_cwd and allowed_roots:
                if not any(str(root) in text for root in allowed_roots):
                    stats["filtered_unlisted_workspace"] += 1
                    continue
            skill_hit = _SKILL_MD_RE.search(text)
            if skill_hit:
                active_skill = skill_hit.group(1).lower()
            if _opaque_writes(text):
                stats["filtered_opaque_writes"] += 1
                continue
            runner_exit = extract_runner_exit(text)
            t_type, target, attr_rule = attribute_signal(
                text, known_skills=known_skills, active_skill=active_skill
            )
            if target == "unattributed":
                stats["filtered_user_domain"] += 1
                continue
            sig = models.SignalRecord(
                signal_id=_signal_id(["codex", session_id, str(idx), target]),
                timestamp=str(rec.get("timestamp") or config.utc_now_iso()),
                source="codex",
                harness="codex",
                workspace=session_cwd,
                target_type=t_type,
                target=target,
                attribution_rule=attr_rule,
                severity="error"
                if runner_exit or "error" in text.lower()
                else "info",
                summary=f"Codex {t_type} event for {target}",
                evidence=text[:2000],
                session_id=session_id,
                runner_exit=runner_exit,
            )
            sig, count = _redact_signal(sig, red)
            stats["redactions_applied"] += count
            signals.append(sig)
    return signals


def _extract_printable_strings(blob: bytes | str) -> str:
    """Safely decodes UTF-8 or protobuf-embedded printable strings."""
    if isinstance(blob, str):
        return blob
    chunks = re.findall(rb"[\x20-\x7e\n\t]{6,}", blob)
    return "\n".join(chunk.decode("utf-8", errors="ignore") for chunk in chunks)


def harvest_antigravity_sqlite(
    conversations_dir: pathlib.Path,
    *,
    allowed_roots: Sequence[pathlib.Path],
    known_skills: Sequence[str],
    excluded_sessions: set[str],
    red: redactor.Redactor,
    stats: dict[str, int],
) -> list[models.SignalRecord]:
    """Harvests Antigravity SQLite DBs via WAL-safe ``?mode=ro`` URI.

    Never passes ``immutable=1`` so live WAL-mode databases remain readable
    without stale snapshots or lock corruption.
    """
    if not conversations_dir.is_dir():
        return []
    signals: list[models.SignalRecord] = []
    db_files = [
        p
        for p in sorted(conversations_dir.iterdir())
        if p.is_file() and p.suffix in (".db", ".sqlite", ".sqlite3", ".pb")
    ]
    for db_path in db_files:
        conv_id = db_path.stem
        if conv_id in excluded_sessions:
            stats["excluded_self_sessions"] += 1
            continue
        uri = f"file:{db_path}?mode=ro"
        try:
            with sqlite3.connect(uri, uri=True, timeout=2.0) as conn:
                rows = conn.execute(
                    "SELECT idx, step_type, step_payload "
                    "FROM steps ORDER BY idx"
                ).fetchall()
        except sqlite3.Error:
            continue
        active_skill: str | None = None
        decoded_rows = [
            (idx, _extract_printable_strings(payload))
            for idx, _, payload in rows
            if payload is not None
        ]
        if any(
            config.SELF_SESSION_SENTINEL in text for _, text in decoded_rows
        ):
            stats["excluded_self_sessions"] += 1
            continue
        for idx, text in decoded_rows:
            stats["raw_events"] += 1
            if allowed_roots and not any(
                str(root) in text for root in allowed_roots
            ):
                stats["filtered_unlisted_workspace"] += 1
                continue
            skill_hit = _SKILL_MD_RE.search(text)
            if skill_hit:
                active_skill = skill_hit.group(1).lower()
            if _opaque_writes(text):
                stats["filtered_opaque_writes"] += 1
                continue
            runner_exit = extract_runner_exit(text)
            t_type, target, attr_rule = attribute_signal(
                text, known_skills=known_skills, active_skill=active_skill
            )
            if target == "unattributed":
                stats["filtered_user_domain"] += 1
                continue
            sig = models.SignalRecord(
                signal_id=_signal_id(
                    ["antigravity", conv_id, str(idx), target]
                ),
                timestamp=config.utc_now_iso(),
                source="antigravity",
                harness="antigravity",
                workspace=str(allowed_roots[0]) if allowed_roots else "",
                target_type=t_type,
                target=target,
                attribution_rule=attr_rule,
                severity="error"
                if runner_exit or "error" in text.lower()
                else "info",
                summary=f"Antigravity {t_type} event for {target}",
                evidence=text[:2000],
                session_id=conv_id,
                runner_exit=runner_exit,
            )
            sig, count = _redact_signal(sig, red)
            stats["redactions_applied"] += count
            signals.append(sig)
    return signals


_EVAL_IGNORED_DIRS: frozenset[str] = frozenset(
    {"input", "reference", "workspace", "trials"}
)


def _is_eval_fixture_path(
    json_path: pathlib.Path, eval_dir: pathlib.Path
) -> bool:
    """Returns True when ``json_path`` lives inside trial fixture dirs."""
    try:
        rel_parts = json_path.relative_to(eval_dir).parts[:-1]
    except ValueError:
        return False
    return any(part in _EVAL_IGNORED_DIRS for part in rel_parts)


def _emit_eval_failure_signal(
    *,
    repo_root: pathlib.Path,
    json_path: pathlib.Path,
    entry: Mapping[str, Any],
    default_runner: str,
    known_skills: Sequence[str],
    red: redactor.Redactor,
    stats: dict[str, int],
    index: int = 0,
) -> models.SignalRecord:
    """Builds and redacts one Stage 1 signal for a failing eval result."""
    skill = str(entry.get("skill") or "")
    case_id = str(entry.get("case") or entry.get("case_id") or "")
    text = json.dumps(entry, ensure_ascii=False)
    t_type, target, rule = attribute_signal(
        text, known_skills=known_skills, user_target=skill or None
    )
    label = f"{skill}/{case_id}" if (skill and case_id) else json_path.name
    sig = models.SignalRecord(
        signal_id=_signal_id(
            ["eval_runs", str(json_path), str(index), target, case_id]
        ),
        timestamp=config.utc_now_iso(),
        source="eval_runs",
        harness=str(entry.get("runner") or default_runner or "evaluation"),
        workspace=str(repo_root),
        target_type="eval" if t_type == "unknown" else t_type,
        target=target,
        attribution_rule=rule,
        severity="error",
        summary=f"Eval failure in {label}",
        evidence=text[:2000],
    )
    sig, count = _redact_signal(sig, red)
    stats["redactions_applied"] += count
    return sig


def harvest_eval_runs(
    repo_root: pathlib.Path,
    *,
    known_skills: Sequence[str],
    red: redactor.Redactor,
    stats: dict[str, int],
) -> list[models.SignalRecord]:
    """Harvests failing results from ``.eval-runs/`` reports only.

    Skips copied trial ``input/``, ``reference/``, ``workspace/``, and
    ``trials/`` fixtures so eval decoys never pollute real signals.
    """
    eval_dir = repo_root / ".eval-runs"
    if not eval_dir.is_dir():
        return []
    signals: list[models.SignalRecord] = []
    for json_path in sorted(eval_dir.rglob("*.json")):
        if _is_eval_fixture_path(json_path, eval_dir):
            continue
        raw = config.read_json(json_path)
        if not isinstance(raw, Mapping):
            continue
        default_runner = str(raw.get("runner") or "evaluation")
        results = raw.get("results")
        if isinstance(results, list):
            for idx, item in enumerate(results):
                if not isinstance(item, Mapping):
                    continue
                status = str(item.get("status") or "").strip().lower()
                if status == "pass":
                    continue
                if not status and item.get("passed") is True:
                    continue
                signals.append(
                    _emit_eval_failure_signal(
                        repo_root=repo_root,
                        json_path=json_path,
                        entry=item,
                        default_runner=default_runner,
                        known_skills=known_skills,
                        red=red,
                        stats=stats,
                        index=idx,
                    )
                )
            continue

        # Direct single-result JSON (outside fixture directories): only emit
        # when explicitly marked as failed.
        status = str(raw.get("status") or "").strip().lower()
        passed = raw.get("passed")
        is_failed = passed is False or status in ("fail", "failed", "error")
        if not is_failed:
            continue
        signals.append(
            _emit_eval_failure_signal(
                repo_root=repo_root,
                json_path=json_path,
                entry=raw,
                default_runner=default_runner,
                known_skills=known_skills,
                red=red,
                stats=stats,
            )
        )
    return signals


def harvest_git_log(
    repo_root: pathlib.Path,
    *,
    known_skills: Sequence[str],
    red: redactor.Redactor,
    stats: dict[str, int],
    max_commits: int = 15,
) -> list[models.SignalRecord]:
    """Harvests recent bugfix/revert commits from ``git log``."""
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "log",
            f"-n{max_commits}",
            "--name-only",
            "--pretty=format:COMMIT:%H|%s",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    signals: list[models.SignalRecord] = []
    current_hash = ""
    current_subj = ""
    current_files: list[str] = []

    def _flush() -> None:
        if not current_hash:
            return
        lower = current_subj.lower()
        if not any(tok in lower for tok in ("fix", "revert", "bug", "hotfix")):
            return
        joined = f"{current_subj}\n" + "\n".join(current_files)
        t_type, target, rule = attribute_signal(
            joined, known_skills=known_skills
        )
        if target == "unattributed":
            return
        sig = models.SignalRecord(
            signal_id=_signal_id(["git_log", current_hash, target]),
            timestamp=config.utc_now_iso(),
            source="git_log",
            harness="git",
            workspace=str(repo_root),
            target_type=t_type,
            target=target,
            attribution_rule=rule,
            severity="info",
            summary=current_subj[:240],
            evidence="\n".join(current_files)[:2000],
        )
        sig, count = _redact_signal(sig, red)
        stats["redactions_applied"] += count
        signals.append(sig)

    for line in proc.stdout.splitlines():
        if line.startswith("COMMIT:"):
            _flush()
            parts = line[7:].split("|", 1)
            current_hash = parts[0]
            current_subj = parts[1] if len(parts) > 1 else ""
            current_files = []
        elif line.strip():
            current_files.append(line.strip())
    _flush()
    return signals


def harvest_status_commands(
    repo_root: pathlib.Path,
    *,
    red: redactor.Redactor,
    stats: dict[str, int],
) -> list[models.SignalRecord]:
    """Runs read-only ``status_cmd`` from discovered ``maintenance.json``."""
    signals: list[models.SignalRecord] = []
    for target in config.discover_targets(
        repo_root, include_repo_surfaces=False
    ):
        if target.contract is None or not target.contract.status_cmd:
            continue
        skill_dir = repo_root / target.path
        argv = [
            part.replace("{python}", sys.executable)
            .replace("{skill_dir}", str(skill_dir))
            .replace("{repo}", str(repo_root))
            for part in target.contract.status_cmd
        ]
        try:
            proc = subprocess.run(
                argv,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        combined = f"{proc.stdout}\n{proc.stderr}".strip()
        if not combined and proc.returncode == 0:
            continue
        sig = models.SignalRecord(
            signal_id=_signal_id(["status_cmd", target.name, combined[:120]]),
            timestamp=config.utc_now_iso(),
            source="status_cmd",
            harness="status",
            workspace=str(repo_root),
            target_type="skill",
            target=target.name,
            attribution_rule="skill_script",
            severity="warning" if proc.returncode != 0 else "info",
            summary=f"Read-only status check for {target.name}",
            evidence=combined[:2000],
            runner_exit=extract_runner_exit(
                combined, exit_code=proc.returncode
            ),
            flags=["read_only_status"],
        )
        sig, count = _redact_signal(sig, red)
        stats["redactions_applied"] += count
        signals.append(sig)
    return signals


def harvest_signals(
    *,
    repo_root: str | pathlib.Path | None = None,
    home: str | pathlib.Path | None = None,
    target_filter: Sequence[str] = (),
    context_files: Sequence[str | pathlib.Path] = (),
    context_text: str = "",
    chat_logs: Sequence[str | pathlib.Path] = (),
    examples: Sequence[str | pathlib.Path] = (),
    include_transcripts: bool = True,
    include_eval_runs: bool = True,
    include_git_log: bool = True,
    include_status_cmds: bool = False,
    claude_projects_dir: pathlib.Path | None = None,
    codex_home_dir: pathlib.Path | None = None,
    antigravity_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Executes Stage 1 harvesting across workspaces and user context."""
    repo = config.resolve_repo_root(repo_root)
    base = config.maintenance_home(override=home, repo_root=repo, create=True)
    config.assert_write_allowed(base, repo_root=repo)

    allowed_roots = config.enabled_workspace_paths(home=base, repo_root=repo)
    known_skills = [
        t.name
        for t in config.discover_targets(repo, include_repo_surfaces=False)
    ]
    excluded = load_excluded_session_ids(home=base, repo_root=repo)
    red = redactor.default_redactor()
    stats: dict[str, int] = {
        "raw_events": 0,
        "filtered_unlisted_workspace": 0,
        "filtered_user_domain": 0,
        "filtered_opaque_writes": 0,
        "filtered_agent_spans": 0,
        "deduped_codex_imports": 0,
        "excluded_self_sessions": 0,
        "redactions_applied": 0,
    }

    collected: list[models.SignalRecord] = []
    # Load persisted portable signals recorded via `log` / `record_signal`.
    for raw in config.read_jsonl(base / "signals.jsonl"):
        sig = models.SignalRecord.from_mapping(raw)
        sig, count = _redact_signal(sig, red)
        stats["redactions_applied"] += count
        collected.append(sig)

    target_hint = target_filter[0] if len(target_filter) == 1 else None
    user_sigs, user_redactions = ingest_user_context(
        context_files=context_files,
        context_text=context_text,
        chat_logs=chat_logs,
        examples=examples,
        target_hint=target_hint,
        known_skills=known_skills,
        red=red,
    )
    stats["redactions_applied"] += user_redactions
    collected.extend(user_sigs)

    if include_transcripts and allowed_roots:
        c_dir = (
            claude_projects_dir
            if claude_projects_dir is not None
            else pathlib.Path.home() / ".claude" / "projects"
        )
        x_dir = (
            codex_home_dir
            if codex_home_dir is not None
            else pathlib.Path(
                os.environ.get("CODEX_HOME", pathlib.Path.home() / ".codex")
            ).expanduser()
        )
        a_dir = (
            antigravity_dir
            if antigravity_dir is not None
            else pathlib.Path.home()
            / ".gemini"
            / "antigravity"
            / "conversations"
        )
        collected.extend(
            harvest_claude_jsonl(
                c_dir,
                allowed_roots=allowed_roots,
                known_skills=known_skills,
                excluded_sessions=excluded,
                red=red,
                stats=stats,
            )
        )
        collected.extend(
            harvest_codex_sessions(
                x_dir,
                allowed_roots=allowed_roots,
                known_skills=known_skills,
                excluded_sessions=excluded,
                red=red,
                stats=stats,
            )
        )
        collected.extend(
            harvest_antigravity_sqlite(
                a_dir,
                allowed_roots=allowed_roots,
                known_skills=known_skills,
                excluded_sessions=excluded,
                red=red,
                stats=stats,
            )
        )

    if include_eval_runs:
        collected.extend(
            harvest_eval_runs(
                repo, known_skills=known_skills, red=red, stats=stats
            )
        )
    if include_git_log:
        collected.extend(
            harvest_git_log(
                repo, known_skills=known_skills, red=red, stats=stats
            )
        )
    if include_status_cmds:
        collected.extend(harvest_status_commands(repo, red=red, stats=stats))

    # Deduplicate by signal_id and optionally filter by requested targets.
    deduped: dict[str, models.SignalRecord] = {}
    filter_set = {t.strip().lower() for t in target_filter if t.strip()}
    for sig in collected:
        if filter_set and sig.target.lower() not in filter_set:
            if "user_supplied" not in sig.flags:
                continue
        deduped[sig.signal_id] = sig

    final_list = [sig.to_dict() for sig in deduped.values()]
    audit = red.verify_zero_leaks(json.dumps(final_list, ensure_ascii=False))
    if not audit["ok"]:
        raise exceptions.RedactionLeakError(
            "Harvested signal batch failed 0% egress leak gate.",
            details=audit,
        )
    return {
        "signals": final_list,
        "signal_count": len(final_list),
        "allowed_workspaces": [str(p) for p in allowed_roots],
        "stats": stats,
        "redaction_audit": {
            "redactions_applied": stats["redactions_applied"],
            "forbidden_leak_hits": audit["leak_count"],
        },
    }
