#!/usr/bin/env python3
"""Friendly on-demand CLI wrapper for the harness-update engine.

Subcommands::

    harness_update.py init    [--workspace PATH] [--name NAME]
                            [--role research-harness-repo|project]
    harness_update.py log     --target TARGET --summary TEXT [--evidence TEXT]
                            [--severity error|warning|info|feedback]
                            [--workspace PATH] [--harness NAME]
                            [--target-type TYPE]
    harness_update.py status  [--json]
    harness_update.py update  (--harness NAME | --group H1,H2,... | --all)
                            [--context-file PATH ...] [--chat-log PATH ...]
                            [--context-text TEXT] [--example PATH ...]
                            [--mode host_native|nested_cli|hybrid]
                            [--backend NAME] [--breaker-backend NAME]
                            [--dry-run] [--json]
    harness_update.py ruling  --proposal-id ID --decision adopt|test|hold|reject
                            [--note TEXT] [--json]
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import pathlib
import sys
from typing import Any

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path[:1]:
    sys.path.insert(0, str(_MCP_DIR))

from harness_update_engine import api  # noqa: E402
from harness_update_engine import config  # noqa: E402
from harness_update_engine import models  # noqa: E402


def _emit(payload: dict[str, Any], *, as_json: bool) -> int:
    """Prints JSON or concise human-readable status and returns exit code."""
    if as_json:
        print(
            json.dumps(
                models.to_jsonable(payload), indent=2, ensure_ascii=False
            )
        )
    elif payload.get("ok"):
        summary = payload.get("message") or json.dumps(
            models.to_jsonable(payload), indent=2, ensure_ascii=False
        )
        print(summary)
    else:
        print(
            f"error: {payload.get('error', 'unknown error')}", file=sys.stderr
        )
    return 0 if payload.get("ok") else 1


def _cmd_init(args: argparse.Namespace) -> int:
    """Handles ``harness_update.py init``."""
    res = api.init_workspace(
        workspace_path=args.workspace,
        name=args.name,
        role=args.role,
        source="cli",
        maintenance_home=args.home,
        repo_root=args.repo,
    )
    return _emit(res, as_json=True)


def _cmd_log(args: argparse.Namespace) -> int:
    """Handles ``harness_update.py log``."""
    res = api.record_signal(
        target=args.target,
        summary=args.summary,
        evidence=args.evidence or "",
        severity=args.severity,
        source="log",
        harness=args.harness,
        workspace=args.workspace or "",
        target_type=args.target_type,
        maintenance_home=args.home,
        repo_root=args.repo,
    )
    return _emit(res, as_json=True)


def _cmd_status(args: argparse.Namespace) -> int:
    """Handles ``harness_update.py status``."""
    base = config.maintenance_home(
        override=args.home, repo_root=args.repo, create=False
    )
    workspaces = config.load_workspaces(home=args.home, repo_root=args.repo)
    targets = config.discover_targets(repo_root=args.repo)
    signals = config.read_jsonl(base / "signals.jsonl")
    rulings = config.read_jsonl(base / "rulings.jsonl")
    rejected = config.read_jsonl(base / "rejected_ledger.jsonl")
    payload = {
        "ok": True,
        "maintenance_home": str(base),
        "workspaces_count": len(workspaces),
        "workspaces": [w.to_dict() for w in workspaces],
        "discovered_targets": len(targets),
        "recorded_signals": len(signals),
        "rulings_count": len(rulings),
        "rejected_ledger_count": len(rejected),
    }
    return _emit(payload, as_json=args.json or True)


def _resolve_update_targets(
    args: argparse.Namespace,
) -> tuple[str, list[str]]:
    """Resolves target flags into ``(target_mode, targets)``."""
    if args.skill:
        return "skill", [args.skill.strip()]
    if args.group:
        items = [s.strip() for s in args.group.split(",") if s.strip()]
        return "group", items
    discovered = config.discover_targets(
        repo_root=args.repo, include_repo_surfaces=False
    )
    return "all", [t.name for t in discovered]


def _cmd_update(args: argparse.Namespace) -> int:
    """Handles ``harness_update.py update`` (Stages 1-3 + proposal)."""
    target_mode, targets = _resolve_update_targets(args)
    harvest = api.harvest_signals(
        repo_root=args.repo,
        maintenance_home=args.home,
        target_filter=targets if target_mode != "all" else (),
        context_files=args.context_file or (),
        context_text=args.context_text or "",
        chat_logs=args.chat_log or (),
        examples=args.example or (),
        include_transcripts=not args.no_transcripts,
        include_eval_runs=True,
        include_git_log=not args.no_git_log,
    )
    if not harvest.get("ok"):
        return _emit(harvest, as_json=True)

    diag = api.diagnose_signals(
        harvest["signals"],
        target_mode=target_mode,
        targets=targets,
        maintenance_home=args.home,
        repo_root=args.repo,
    )
    if not diag.get("ok"):
        return _emit(diag, as_json=True)

    pkts = api.prepare_update_packets(
        diag["diagnoses"],
        target_mode=target_mode,
        repo_root=args.repo,
    )
    if not pkts.get("ok"):
        return _emit(pkts, as_json=True)

    stage_out = api.run_update_stage(
        pkts["packets"],
        execution_mode=args.mode,
        backend=args.backend,
        dry_run=args.dry_run,
    )
    if not stage_out.get("ok"):
        return _emit(stage_out, as_json=True)

    primary_diag = diag["diagnoses"][0] if diag["diagnoses"] else None
    exported = None
    if primary_diag is not None:
        exported = api.export_proposal(
            target_mode=target_mode,
            targets=primary_diag["targets"],
            defect_class=primary_diag["defect_class"],
            patch_mode=primary_diag["patch_mode"],
            proposer_arm=(
                pkts["packets"][0]["proposer_arm"]
                if pkts["packets"]
                else "arm2_scoped_locked"
            ),
            decision=primary_diag["decision"],
            redaction_audit=harvest["redaction_audit"],
            self_update="harness-update" in primary_diag["targets"],
            recursion_depth=1
            if "harness-update" in primary_diag["targets"]
            else 0,
            maintenance_home=args.home,
            repo_root=args.repo,
        )

    summary = {
        "ok": True,
        "target_mode": target_mode,
        "targets": targets,
        "breaker_backend": args.breaker_backend,
        "harvest_signal_count": harvest["signal_count"],
        "redaction_audit": harvest["redaction_audit"],
        "diagnosis_count": diag["diagnosis_count"],
        "diagnoses": diag["diagnoses"],
        "packet_count": pkts["packet_count"],
        "stage_completed": stage_out["completed"],
        "proposal": exported,
    }
    return _emit(summary, as_json=args.json or True)


def _cmd_ruling(args: argparse.Namespace) -> int:
    """Handles ``harness_update.py ruling``."""
    res = api.record_ruling(
        proposal_id=args.proposal_id,
        decision=args.decision,
        note=args.note or "",
        maintenance_home=args.home,
        repo_root=args.repo,
    )
    return _emit(res, as_json=args.json or True)


def build_parser() -> argparse.ArgumentParser:
    """Builds the CLI argument parser for ``harness_update.py``."""
    parser = argparse.ArgumentParser(
        prog="harness_update.py",
        description=(
            "On-demand harness-update maintenance CLI for research-harness."
        ),
    )
    parser.add_argument(
        "--home",
        default=None,
        help="Override $RESEARCH_HARNESS_MAINTENANCE_HOME directory.",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Override research-harness repository root.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init", help="Register a workspace in workspaces.json."
    )
    p_init.add_argument(
        "--workspace", default=None, help="Workspace path (default cwd)."
    )
    p_init.add_argument("--name", default=None, help="Display label.")
    p_init.add_argument(
        "--role",
        choices=("research-harness-repo", "project"),
        default="project",
        help="Workspace role.",
    )
    p_init.set_defaults(handler=_cmd_init)

    p_log = sub.add_parser("log", help="Record a redacted maintenance signal.")
    p_log.add_argument(
        "--target", required=True, help="Target skill or surface."
    )
    p_log.add_argument(
        "--summary", required=True, help="Concise issue summary."
    )
    p_log.add_argument(
        "--evidence", default="", help="Supporting error or trace."
    )
    p_log.add_argument(
        "--severity",
        choices=("error", "warning", "info", "feedback"),
        default="feedback",
    )
    p_log.add_argument("--workspace", default="", help="Workspace path.")
    p_log.add_argument(
        "--harness", default="manual", help="Source harness name."
    )
    p_log.add_argument(
        "--target-type", default=None, help="Target type override."
    )
    p_log.set_defaults(handler=_cmd_log)

    p_status = sub.add_parser(
        "status", help="Inspect maintenance store status."
    )
    p_status.add_argument(
        "--json", action="store_true", help="Emit JSON output."
    )
    p_status.set_defaults(handler=_cmd_status)

    p_upd = sub.add_parser(
        "update", help="Run on-demand harness-update pipeline."
    )
    grp = p_upd.add_mutually_exclusive_group(required=True)
    grp.add_argument(
        "--harness",
        "--skill",
        dest="skill",
        help="Single target harness name (incl. harness-update).",
    )
    grp.add_argument("--group", help="Comma-separated coupled skill group.")
    grp.add_argument(
        "--all", action="store_true", help="All discovered skills."
    )
    p_upd.add_argument(
        "--context-file",
        action="append",
        default=[],
        help="User-provided context file (repeatable).",
    )
    p_upd.add_argument(
        "--chat-log",
        action="append",
        default=[],
        help="User-provided chat log export (repeatable).",
    )
    p_upd.add_argument(
        "--context-text",
        default="",
        help="Inline user-provided scoping description.",
    )
    p_upd.add_argument(
        "--example",
        action="append",
        default=[],
        help="User-provided example file (repeatable).",
    )
    p_upd.add_argument(
        "--mode",
        choices=config.VALID_EXECUTION_MODES,
        default="hybrid",
        help="Execution mode.",
    )
    p_upd.add_argument(
        "--backend", default=None, help="Proposer backend override."
    )
    p_upd.add_argument(
        "--breaker-backend",
        default=None,
        help="Stage 4b Adversarial Breaker backend override.",
    )
    p_upd.add_argument(
        "--dry-run", action="store_true", help="Use offline mock mode."
    )
    p_upd.add_argument(
        "--no-transcripts",
        action="store_true",
        help="Skip scanning local harness transcript directories.",
    )
    p_upd.add_argument(
        "--no-git-log",
        action="store_true",
        help="Skip git log harvesting.",
    )
    p_upd.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_upd.set_defaults(handler=_cmd_update)

    p_rule = sub.add_parser(
        "ruling", help="Record Mode A human promotion ruling."
    )
    p_rule.add_argument(
        "--proposal-id", required=True, help="Proposal identifier."
    )
    p_rule.add_argument(
        "--decision",
        required=True,
        choices=config.VALID_RULINGS,
        help="Human promotion decision.",
    )
    p_rule.add_argument("--note", default="", help="Optional rationale note.")
    p_rule.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_rule.set_defaults(handler=_cmd_ruling)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``harness_update.py``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
