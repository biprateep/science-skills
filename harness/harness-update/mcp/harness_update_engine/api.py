"""Static 14-tool registry, dual-SDK MCP stdio server, and CLI JSON dispatcher.

Exposes the complete ``harness-update`` engine over two identical interfaces:

  python3 server.py                          # MCP stdio server (mcp 1.x or 2.x)
  python3 server.py list                     # list registered tools
  python3 server.py call <tool> '<json>'     # CLI JSON mode (no mcp required)
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import importlib
import json
import pathlib
import sys
from typing import Any

from harness_update_engine import config
from harness_update_engine import diagnose
from harness_update_engine import exceptions
from harness_update_engine import harvester
from harness_update_engine import llm_adapter
from harness_update_engine import models
from harness_update_engine import patcher
from harness_update_engine import redactor
from harness_update_engine import verifier_gate

_OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("mcp", "mcp"),
    ("yaml", "pyyaml"),
    ("tomlkit", "tomlkit"),
)


def _mcp_sdk_info() -> dict[str, Any]:
    """Detects installed ``mcp`` SDK generation (2.x or 1.x)."""
    for module_name, attr_name, generation in (
        ("mcp.server", "MCPServer", 2),
        ("mcp.server.fastmcp", "FastMCP", 1),
    ):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        if hasattr(module, attr_name):
            return {
                "installed": True,
                "generation": generation,
                "class_name": attr_name,
            }
    return {"installed": False, "generation": None, "class_name": None}


def _detect_optional_deps() -> dict[str, bool]:
    """Reports availability of optional Python runtime dependencies."""
    status: dict[str, bool] = {}
    for import_name, label in _OPTIONAL_MODULES:
        try:
            importlib.import_module(import_name)
            status[label] = True
        except ImportError:
            status[label] = False
    return status


def _error_payload(error: Exception) -> dict[str, Any]:
    """Formats a typed engine or input error as a JSON-safe response dict."""
    if isinstance(error, exceptions.HarnessUpdateError):
        return {
            "ok": False,
            "error": str(error),
            "error_detail": error.to_dict(),
        }
    return {"ok": False, "error": str(error)}


# ---------------------------------------------------------------------------
# 14 Public MCP / CLI Tools
# ---------------------------------------------------------------------------


def ping() -> dict[str, Any]:
    """Checks server health, shared LLM backends, and optional deps."""
    disc = llm_adapter.discover_available_backends()
    return {
        "ok": True,
        "server": config.SERVER_NAME,
        "version": config.PACKAGE_VERSION,
        "schema_version": config.SCHEMA_VERSION,
        "python": sys.version.split()[0],
        "mcp_sdk": _mcp_sdk_info(),
        "backends": disc["backends"],
        "available_cli_backends": disc["available_cli_backends"],
        "shared_llm_available": disc["shared_llm_available"],
        "optional_deps": _detect_optional_deps(),
        "tools": list(TOOLS),
    }


def discover_backends(
    backend: str | None = None,
    include_live: bool = False,
    probe_auth: bool = False,
) -> dict[str, Any]:
    """Discovers CLI/HTTP/mock backends via ``shared.llm_backends``."""
    try:
        info = llm_adapter.discover_available_backends(
            backend=backend,
            include_live=include_live,
            probe_auth=probe_auth,
        )
        return {"ok": True, **info}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def discover_targets(
    repo_root: str | None = None,
    include_repo_surfaces: bool = True,
) -> dict[str, Any]:
    """Discovers skills via ``harness/*/SKILL.md`` and ``maintenance.json``."""
    try:
        targets = config.discover_targets(
            repo_root=repo_root,
            include_repo_surfaces=include_repo_surfaces,
        )
        protected = config.collect_protected_stores(repo_root=repo_root)
        return {
            "ok": True,
            "repo_root": str(config.resolve_repo_root(repo_root)),
            "target_count": len(targets),
            "targets": [t.to_dict() for t in targets],
            "protected_external_stores": [str(p) for p in protected],
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def init_workspace(
    workspace_path: str | None = None,
    name: str | None = None,
    role: str = "project",
    source: str = "mcp",
    enabled: bool = True,
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Idempotently registers a workspace in ``workspaces.json``."""
    try:
        ws = workspace_path or str(pathlib.Path.cwd())
        entry, path = config.register_workspace(
            ws,
            name=name,
            role=role,
            source=source,
            enabled=enabled,
            home=maintenance_home,
            repo_root=repo_root,
        )
        return {
            "ok": True,
            "workspaces_path": str(path),
            "workspace": entry.to_dict(),
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def record_signal(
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
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Records one redacted maintenance signal outside git."""
    try:
        res = harvester.record_signal(
            target=target,
            summary=summary,
            evidence=evidence,
            severity=severity,
            source=source,
            harness=harness,
            workspace=workspace,
            target_type=target_type,
            session_id=session_id,
            runner_exit=runner_exit,
            flags=flags,
            home=maintenance_home,
            repo_root=repo_root,
        )
        return {"ok": True, **res}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def harvest_signals(
    repo_root: str | None = None,
    maintenance_home: str | None = None,
    target_filter: Sequence[str] = (),
    context_files: Sequence[str] = (),
    context_text: str = "",
    chat_logs: Sequence[str] = (),
    examples: Sequence[str] = (),
    include_transcripts: bool = True,
    include_eval_runs: bool = True,
    include_git_log: bool = True,
    include_status_cmds: bool = False,
) -> dict[str, Any]:
    """Runs Stage 1 harvesting across user context and allowlisted logs."""
    try:
        res = harvester.harvest_signals(
            repo_root=repo_root,
            home=maintenance_home,
            target_filter=target_filter,
            context_files=context_files,
            context_text=context_text,
            chat_logs=chat_logs,
            examples=examples,
            include_transcripts=include_transcripts,
            include_eval_runs=include_eval_runs,
            include_git_log=include_git_log,
            include_status_cmds=include_status_cmds,
        )
        return {"ok": True, **res}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def diagnose_signals(
    signals: Sequence[Mapping[str, Any]],
    target_mode: str = "skill",
    targets: Sequence[str] = (),
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Runs Stage 2 diagnosis, 7-class taxonomy, and boundary isolation."""
    try:
        if target_mode not in config.VALID_TARGET_MODES:
            raise exceptions.ConfigError(
                f"Unsupported target_mode {target_mode!r}.",
                details={"target_mode": target_mode},
            )
        res = diagnose.diagnose_signals(
            signals,
            target_mode=target_mode,
            targets=targets,
            home=maintenance_home,
            repo_root=repo_root,
        )
        return {"ok": True, **res}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def prepare_update_packets(
    diagnoses: Sequence[Mapping[str, Any]],
    target_mode: str = "skill",
    stalled: bool = False,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Builds Stage 3 proposer packets (Hybrid Router + group packet)."""
    try:
        packets = diagnose.build_update_packets(
            diagnoses,
            target_mode=target_mode,
            stalled=stalled,
            repo_root=repo_root,
        )
        return {
            "ok": True,
            "packet_count": len(packets),
            "packets": [pkt.to_dict() for pkt in packets],
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def run_update_stage(
    packets: Sequence[Mapping[str, Any]],
    execution_mode: str = "hybrid",
    backend: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    roster: Sequence[Mapping[str, Any]] | None = None,
    dry_run: bool = False,
    max_workers: int = 4,
    mock_responses: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Executes prepared Stage 3 packets via ``shared.llm_backends``."""
    try:
        entries = llm_adapter.normalize_roster(
            roster,
            backend_override=backend,
            model_override=model,
            effort_override=effort,
            dry_run=dry_run,
        )
        results, tripped = llm_adapter.execute_packets(
            packets,
            entries,
            execution_mode=execution_mode,
            max_workers=max_workers,
            mock_responses=mock_responses,
        )
        return {
            "ok": True,
            "execution_mode": execution_mode,
            "completed": len(results),
            "results": [res.to_dict() for res in results],
            "circuit_breaker_events": tripped,
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def verify_candidate(
    worktree_path: str,
    targets: Sequence[str],
    base_repo: str | None = None,
    run_subprocesses: bool = True,
    k_probes: Sequence[Mapping[str, Any]] = (),
    maintenance_home: str | None = None,
) -> dict[str, Any]:
    """Runs Stage 4a Tier 1 deterministic gates and Tier 2 replay."""
    try:
        base = config.resolve_repo_root(base_repo)
        tier1 = verifier_gate.run_tier1_verification(
            base_repo=base,
            worktree_path=worktree_path,
            targets=targets,
            run_subprocesses=run_subprocesses,
        )
        tier2 = verifier_gate.run_tier2_regression_replay(
            worktree_path=worktree_path,
            targets=targets,
            k_probes=k_probes,
            home=maintenance_home,
            repo_root=base,
        )
        return {
            "ok": bool(tier1["ok"] and tier2["ok"]),
            "tier1_verification": tier1,
            "tier2_replay": tier2,
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def run_adversarial_breaker(
    worktree_path: str,
    targets: Sequence[str],
    patcher_family: str,
    roster: Sequence[Mapping[str, Any]] | None = None,
    patch_mode: str = "Capability",
    self_update: bool = False,
    breaker_responses: Sequence[Mapping[str, Any] | str] | None = None,
    disputed: bool = False,
    max_repair_cycles: int = config.MAX_BREAKER_REPAIR_CYCLES,
    strict_cross_family: bool = True,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Runs Stage 4b Cross-Model Adversarial Breaker Gate."""
    try:
        effective_roster = roster or [
            {
                "name": "mock-cross",
                "backend": "mock",
                "model": "mock-cross",
                "family": (
                    "openai" if patcher_family != "openai" else "anthropic"
                ),
            }
        ]
        report = verifier_gate.run_adversarial_breaker(
            worktree_path=worktree_path,
            targets=targets,
            patcher_family=patcher_family,
            roster=effective_roster,
            patch_mode=patch_mode,
            self_update=self_update,
            breaker_responses=breaker_responses,
            disputed=disputed,
            max_repair_cycles=max_repair_cycles,
            strict_cross_family=strict_cross_family,
            repo_root=repo_root,
        )
        return {"ok": True, "stage4b_breaker": report.to_dict()}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def record_ruling(
    proposal_id: str,
    decision: str,
    note: str = "",
    targets: Sequence[str] = (),
    defect_class: str = "",
    summary: str = "",
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Records a Mode A human ruling (``adopt | test | hold | reject``)."""
    try:
        norm = decision.strip().lower()
        if norm not in config.VALID_RULINGS:
            raise exceptions.ConfigError(
                f"Invalid ruling {decision!r}; expected one of "
                f"{config.VALID_RULINGS}.",
                details={"decision": decision},
            )
        base = config.maintenance_home(
            override=maintenance_home, repo_root=repo_root, create=True
        )
        decided_at = config.utc_now_iso()
        ruling_rec = {
            "proposal_id": proposal_id,
            "ruling": norm,
            "note": note,
            "targets": list(targets),
            "decided_at": decided_at,
        }
        config.append_jsonl(base / "rulings.jsonl", ruling_rec)

        prop_json = base / "proposals" / proposal_id / "proposal.json"
        if prop_json.is_file():
            data = config.read_json(prop_json, {})
            if isinstance(data, Mapping):
                updated = dict(data)
                updated["human_ruling"] = {
                    "status": "decided",
                    "ruling": norm,
                    "note": note,
                    "decided_at": decided_at,
                }
                config.atomic_write_json(prop_json, updated)
                if not targets:
                    targets = list(updated.get("targets") or ())
                if not defect_class:
                    defect_class = str(updated.get("defect_class") or "")

        rejected_recorded = False
        if norm == "reject":
            fp = diagnose.cluster_fingerprint(
                targets or ["unknown"],
                defect_class or "unknown",
                summary or proposal_id,
            )
            diagnose.append_rejected_ledger(
                fingerprint=fp,
                targets=targets or ["unknown"],
                summary=summary or proposal_id,
                note=note,
                proposal_id=proposal_id,
                home=base,
                repo_root=repo_root,
            )
            rejected_recorded = True
        return {
            "ok": True,
            "ruling": ruling_rec,
            "rejected_ledger_updated": rejected_recorded,
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def meta_replay_check(
    cases: Sequence[Mapping[str, Any]] | None = None,
    candidate_rules: Mapping[str, str] | None = None,
    baseline_alignment: float = 0.0,
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Runs Pilot 5a Meta-Replay gate against frozen historical rulings."""
    try:
        res = patcher.run_meta_replay_check(
            cases=cases,
            candidate_rules=candidate_rules,
            baseline_alignment=baseline_alignment,
            home=maintenance_home,
            repo_root=repo_root,
        )
        return {"ok": True, "meta_replay": res}
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


def _render_proposal_markdown(proposal: models.ProposalRecord) -> str:
    """Renders a concise human-reviewable ``proposal.md`` summary."""
    t_str = ", ".join(f"`{t}`" for t in proposal.targets)
    t1_ok = proposal.tier1_verification.get("ok", False)
    t2_ok = proposal.tier2_replay.get("ok", False)
    brk = proposal.stage4b_breaker
    brk_status = brk.get("status", "SKIPPED")
    p_fam = brk.get("patcher_family", "n/a")
    b_fam = brk.get("breaker_family", "n/a")
    refl_v = proposal.tier3_reflection.get("verdict", "NO_ENTRY")
    red_cnt = proposal.redaction_audit.get("redactions_applied", 0)
    leak_cnt = proposal.redaction_audit.get("forbidden_leak_hits", 0)
    lines = [
        f"# Harness-Update Proposal: `{proposal.proposal_id}`",
        "",
        f"- **Created:** `{proposal.created_at}`",
        f"- **Target Mode:** `{proposal.target_mode}`",
        f"- **Targets:** {t_str}",
        f"- **Defect Class:** `{proposal.defect_class}`",
        (
            f"- **Patch Mode / Arm:** `{proposal.patch_mode}` / "
            f"`{proposal.proposer_arm}`"
        ),
        f"- **Decision:** `{proposal.decision}`",
        (
            f"- **Governance:** `{proposal.governance_mode}` "
            f"(human approval required: `{proposal.requires_human_approval}`)"
        ),
        (
            f"- **Self-Update:** `{proposal.self_update}` "
            f"(recursion depth: `{proposal.recursion_depth}`)"
        ),
        f"- **Worktree Branch:** `{proposal.worktree_branch or 'n/a'}`",
        (
            f"- **EvoDAG Node:** `{proposal.evodag_node_id or 'n/a'}` "
            f"(parent: `{proposal.parent_node_id or 'n/a'}`)"
        ),
        "",
        "## Changed Files",
    ]
    if proposal.changed_files:
        lines.extend(f"- `{rel}`" for rel in proposal.changed_files)
    else:
        lines.append("- *(none)*")
    lines.extend(["", "## Added Append-Only Regression Tests"])
    if proposal.added_regression_tests:
        lines.extend(f"- `{rel}`" for rel in proposal.added_regression_tests)
    else:
        lines.append("- *(none)*")
    lines.extend(
        [
            "",
            "## Verification & Safety Summary",
            f"- **Tier 1 Offline Gates:** `ok={t1_ok}`",
            f"- **Tier 2 All-History Replay:** `ok={t2_ok}`",
            (
                f"- **Stage 4b Adversarial Breaker:** `{brk_status}` "
                f"(patcher=`{p_fam}`, breaker=`{b_fam}`)"
            ),
            f"- **Tier 3 Experience Reflector:** `{refl_v}`",
            (
                f"- **Redaction Audit:** `{red_cnt}` redactions, "
                f"`{leak_cnt}` leak hits"
            ),
            "",
            "## Mode A Human Ruling Required",
            "Run `harness_update.py ruling --proposal-id "
            f"{proposal.proposal_id} --decision adopt|test|hold|reject`.",
            "",
        ]
    )
    return "\n".join(lines)


def export_proposal(
    target_mode: str,
    targets: Sequence[str],
    defect_class: str,
    patch_mode: str,
    proposer_arm: str,
    decision: str,
    worktree_branch: str = "",
    evodag_node_id: str = "",
    parent_node_id: str = "",
    changed_files: Sequence[str] = (),
    added_regression_tests: Sequence[str] = (),
    line_budget_report: Mapping[str, Any] | None = None,
    tier1_verification: Mapping[str, Any] | None = None,
    tier2_replay: Mapping[str, Any] | None = None,
    stage4b_breaker: Mapping[str, Any] | None = None,
    tier3_reflection: Mapping[str, Any] | None = None,
    redaction_audit: Mapping[str, Any] | None = None,
    self_update: bool = False,
    recursion_depth: int = 0,
    proposal_id: str | None = None,
    maintenance_home: str | None = None,
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Exports redacted ``proposal.json`` and ``proposal.md`` outside git."""
    try:
        base = config.maintenance_home(
            override=maintenance_home, repo_root=repo_root, create=True
        )
        stamp = config.utc_now_iso()
        slug = hashlib.sha1(
            f"{stamp}|{'-'.join(targets)}|{defect_class}".encode()
        ).hexdigest()[:8]
        pid = proposal_id or f"prop-{stamp[:10].replace('-', '')}-{slug}"
        breaker_payload = (
            dict(stage4b_breaker)
            if stage4b_breaker is not None
            else {
                "status": "SKIPPED",
                "patcher_family": "",
                "breaker_family": "",
                "repair_cycles": 0,
                "graduated_tests": [],
                "adjudication": None,
            }
        )
        reflection_payload = (
            dict(tier3_reflection)
            if tier3_reflection is not None
            else {"verdict": "NO_ENTRY", "notes": ""}
        )
        red_audit = (
            dict(redaction_audit)
            if redaction_audit is not None
            else {"redactions_applied": 0, "forbidden_leak_hits": 0}
        )
        proposal = models.ProposalRecord(
            proposal_id=pid,
            created_at=stamp,
            target_mode=target_mode,
            targets=list(targets),
            defect_class=defect_class,
            patch_mode=patch_mode,
            proposer_arm=proposer_arm,
            decision=decision,
            requires_human_approval=True,
            self_update=self_update or ("harness-update" in targets),
            recursion_depth=recursion_depth,
            worktree_branch=worktree_branch,
            evodag_node_id=evodag_node_id,
            parent_node_id=parent_node_id,
            changed_files=list(changed_files),
            added_regression_tests=list(added_regression_tests),
            line_budget_report=dict(line_budget_report or {}),
            tier1_verification=dict(tier1_verification or {}),
            tier2_replay=dict(tier2_replay or {}),
            stage4b_breaker=breaker_payload,
            tier3_reflection=reflection_payload,
            redaction_audit=red_audit,
        )
        red = redactor.default_redactor()
        raw_dict = proposal.to_dict()
        redacted_dict, count, _ = red.redact_value(raw_dict)
        redacted_dict["redaction_audit"]["redactions_applied"] = (
            int(redacted_dict["redaction_audit"].get("redactions_applied", 0))
            + count
        )
        serialized = json.dumps(redacted_dict, ensure_ascii=False)
        red.assert_zero_leaks(serialized, context=f"proposal:{pid}")
        redacted_dict["redaction_audit"]["forbidden_leak_hits"] = 0

        md_text, md_count, _ = red.redact_text(
            _render_proposal_markdown(proposal)
        )
        red.assert_zero_leaks(md_text, context=f"proposal_md:{pid}")
        redacted_dict["redaction_audit"]["redactions_applied"] += md_count

        out_dir = base / "proposals" / pid
        json_path = out_dir / "proposal.json"
        md_path = out_dir / "proposal.md"
        config.atomic_write_json(json_path, redacted_dict)
        config.atomic_write_text(md_path, md_text)
        return {
            "ok": True,
            "proposal_id": pid,
            "proposal_json_path": str(json_path),
            "proposal_md_path": str(md_path),
            "proposal": redacted_dict,
        }
    except (exceptions.HarnessUpdateError, ValueError, OSError) as exc:
        return _error_payload(exc)


# ---------------------------------------------------------------------------
# Static 14-Tool Registry & Dual MCP / CLI Dispatchers
# ---------------------------------------------------------------------------

TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "ping": ping,
    "discover_backends": discover_backends,
    "discover_targets": discover_targets,
    "init_workspace": init_workspace,
    "record_signal": record_signal,
    "harvest_signals": harvest_signals,
    "diagnose_signals": diagnose_signals,
    "prepare_update_packets": prepare_update_packets,
    "run_update_stage": run_update_stage,
    "verify_candidate": verify_candidate,
    "run_adversarial_breaker": run_adversarial_breaker,
    "record_ruling": record_ruling,
    "meta_replay_check": meta_replay_check,
    "export_proposal": export_proposal,
}


def dispatch(
    tool_name: str,
    arguments: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatches a registered tool call by name with JSON kwargs."""
    if tool_name not in TOOLS:
        available = ", ".join(TOOLS)
        return {
            "ok": False,
            "error": (
                f"Unknown tool {tool_name!r}; expected one of: {available}"
            ),
        }
    kwargs = dict(arguments) if arguments is not None else {}
    try:
        return TOOLS[tool_name](**kwargs)
    except TypeError as error:
        return {
            "ok": False,
            "error": f"Invalid arguments for {tool_name!r}: {error}",
        }


def create_mcp_server() -> Any:
    """Instantiates and registers all 14 tools on ``mcp`` 2.x or 1.x."""
    for module_name, attr_name in (
        ("mcp.server", "MCPServer"),
        ("mcp.server.fastmcp", "FastMCP"),
    ):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        server_cls = getattr(module, attr_name, None)
        if server_cls is not None:
            app = server_cls(config.SERVER_NAME)
            for fn in TOOLS.values():
                app.tool()(fn)
            return app
    raise exceptions.HarnessUpdateError(
        "The `mcp` package is not installed. Run mcp/setup_mcp.sh, or use "
        "CLI mode: server.py call <tool> '<json>'",
        code="mcp_unavailable",
    )


def run_mcp_server() -> None:
    """Runs the ``harness-update`` MCP stdio server."""
    try:
        app = create_mcp_server()
    except exceptions.HarnessUpdateError as error:
        sys.exit(str(error))
    app.run()


def _usage_text() -> str:
    """Returns concise CLI usage text listing all 14 registered tools."""
    names = "\n  ".join(TOOLS)
    return (
        "usage: server.py                      (MCP stdio server)\n"
        "       server.py list                 (list tool names)\n"
        "       server.py call <tool> '<json>' (invoke one tool)\n\n"
        f"tools:\n  {names}"
    )


def run_cli(argv: Sequence[str]) -> int:
    """Executes one tool call in zero-MCP CLI JSON mode."""
    if not argv or argv[0] in ("-h", "--help"):
        print(_usage_text())
        return 0
    if argv[0] == "list":
        print(json.dumps({"ok": True, "tools": list(TOOLS)}, indent=2))
        return 0
    if argv[0] != "call":
        print(_usage_text(), file=sys.stderr)
        return 1
    if len(argv) < 2 or argv[1] not in TOOLS:
        unknown = argv[1] if len(argv) >= 2 else "(none)"
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"Unknown tool {unknown!r}",
                    "tools": list(TOOLS),
                },
                indent=2,
            )
        )
        return 1
    tool_name = argv[1]
    raw_args = argv[2] if len(argv) >= 3 else "{}"
    try:
        parsed_args = json.loads(raw_args)
    except json.JSONDecodeError as exc:
        print(
            json.dumps(
                {"ok": False, "error": f"Invalid JSON arguments: {exc}"},
                indent=2,
            )
        )
        return 1
    if not isinstance(parsed_args, Mapping):
        print(
            json.dumps(
                {"ok": False, "error": "Tool arguments must be a JSON object."},
                indent=2,
            )
        )
        return 1
    result = dispatch(tool_name, parsed_args)
    print(json.dumps(models.to_jsonable(result), indent=2, ensure_ascii=False))
    return 0 if result.get("ok") else 1
