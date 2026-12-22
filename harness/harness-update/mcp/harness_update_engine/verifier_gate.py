"""Stage 4a 3-tier verification, Reflector, and Stage 4b Breaker Gate."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from harness_update_engine import config
from harness_update_engine import exceptions
from harness_update_engine import llm_adapter
from harness_update_engine import models
from harness_update_engine import patcher
from harness_update_engine import redactor
from harness_update_engine import worktree

_LINE_NUM_PROOF_RE = re.compile(
    r"(?:[A-Za-z0-9_./-]+\.[a-z0-9]+(?::|\s+line\s+)\d+|\bL\d+\b)",
    re.I,
)


def _run_cmd(
    argv: Sequence[str],
    *,
    cwd: pathlib.Path,
    env: Mapping[str, str] | None = None,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Runs a subprocess verification check and captures structured status."""
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            list(argv),
            cwd=str(cwd),
            env=merged_env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "command": list(argv),
            "stdout": proc.stdout[-1200:],
            "stderr": proc.stderr[-1200:],
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "returncode": -1,
            "command": list(argv),
            "stdout": "",
            "stderr": str(exc),
        }


def _resolve_worktree_mcp_env(
    base_repo: pathlib.Path,
    worktree_path: pathlib.Path,
    target: models.DiscoveredTarget,
) -> dict[str, str]:
    """Forwards ``*_TEST_PYTHON`` when ``requirements.txt`` is unchanged."""
    base_req = base_repo / target.path / "mcp" / "requirements.txt"
    cand_req = worktree_path / target.path / "mcp" / "requirements.txt"
    unchanged = (
        base_req.is_file()
        and cand_req.is_file()
        and base_req.read_text(encoding="utf-8")
        == cand_req.read_text(encoding="utf-8")
    )
    if not unchanged:
        return {}
    primary_py = base_repo / target.path / "mcp" / ".venv" / "bin" / "python"
    if not primary_py.is_file():
        return {}
    env_var = (
        target.contract.test_python_env
        if target.contract is not None and target.contract.test_python_env
        else f"{target.name.upper().replace('-', '_')}_TEST_PYTHON"
    )
    return {env_var: str(primary_py)}


def run_tier1_verification(
    *,
    base_repo: str | pathlib.Path,
    worktree_path: str | pathlib.Path,
    targets: Sequence[str],
    run_subprocesses: bool = True,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Executes Stage 4a Tier 1 offline deterministic verification gates."""
    base = config.resolve_repo_root(base_repo)
    wt = pathlib.Path(worktree_path).resolve()
    py = python_exe or sys.executable
    changed = worktree.worktree_changed_files(wt)
    diff_text = worktree.worktree_diff(wt)
    checks: dict[str, Any] = {}

    # 1. Line budgets (Pilot 4)
    budgets: dict[str, Any] = {}
    budgets_ok = True
    for name in targets:
        sdir = wt / "harness" / name
        if not (sdir / "SKILL.md").is_file():
            continue
        base_md = base / "harness" / name / "SKILL.md"
        before = (
            len(base_md.read_text(encoding="utf-8").splitlines())
            if base_md.is_file()
            else 0
        )
        res = config.check_line_budgets(sdir, skill_md_before=before)
        budgets[name] = res.to_dict()
        if not res.ok:
            budgets_ok = False
    checks["line_budgets"] = {"ok": budgets_ok, "harness": budgets}

    # 2. AGENTS.md citation lint & anti-cheating diff scan & 0% leak check
    checks["citation_lint"] = patcher.lint_agents_citations(diff_text, changed)
    anti_cheat = patcher.scan_anti_cheating_diff(diff_text)
    checks["anti_cheating"] = {"ok": not anti_cheat, "findings": anti_cheat}
    leak_audit = redactor.default_redactor().verify_zero_leaks(diff_text)
    checks["egress_redaction"] = leak_audit

    if run_subprocesses:
        # 3. evaluation validate --require-coverage
        if (wt / "evaluation").is_dir():
            checks["evaluation_validate"] = _run_cmd(
                [py, "-m", "evaluation", "validate", "--require-coverage"],
                cwd=wt,
            )

        discovered = {
            t.name: t
            for t in config.discover_targets(wt, include_repo_surfaces=True)
        }
        # 4. Target pytest, eval replay, and worktree-safe verify_mcp.sh
        for name in targets:
            info = discovered.get(name)
            if info is None:
                continue
            if info.has_evals:
                checks[f"eval_replay:{name}"] = _run_cmd(
                    [
                        py,
                        "-m",
                        "evaluation",
                        "run",
                        "--runner",
                        "replay",
                        "--skill",
                        name,
                        "--repeats",
                        "1",
                    ],
                    cwd=wt,
                )
            test_dirs: list[str] = []
            if (wt / info.path / "tests").is_dir():
                test_dirs.append(f"{info.path}/tests")
            if (wt / info.path / "evals" / "tests").is_dir():
                test_dirs.append(f"{info.path}/evals/tests")
            if test_dirs:
                checks[f"pytest:{name}"] = _run_cmd(
                    [
                        py,
                        "-m",
                        "pytest",
                        "--import-mode=importlib",
                        "-q",
                        *test_dirs,
                    ],
                    cwd=wt,
                )
            verify_sh = wt / info.path / "tests" / "verify_mcp.sh"
            if info.has_mcp and verify_sh.is_file():
                env_fwd = _resolve_worktree_mcp_env(base, wt, info)
                checks[f"verify_mcp:{name}"] = _run_cmd(
                    ["bash", str(verify_sh)],
                    cwd=wt,
                    env=env_fwd,
                )

        # 5. ruff / code-style on changed Python files
        changed_py = [
            rel
            for rel in changed
            if rel.endswith(".py") and (wt / rel).is_file()
        ]
        if changed_py:
            style_script = wt / "harness/code-style/scripts/check_code_style.py"
            if style_script.is_file():
                checks["code_style"] = _run_cmd(
                    [py, str(style_script), *changed_py], cwd=wt
                )
            if shutil.which("ruff"):
                checks["ruff"] = _run_cmd(
                    ["ruff", "check", *changed_py], cwd=wt
                )

        # 6. docs/tests if docs/ or SKILL.md changed
        if (wt / "docs" / "tests").is_dir() and any(
            rel.startswith("docs/") or rel.endswith("/SKILL.md")
            for rel in changed
        ):
            checks["docs_tests"] = _run_cmd(
                [
                    py,
                    "-m",
                    "pytest",
                    "--import-mode=importlib",
                    "-q",
                    "docs/tests",
                ],
                cwd=wt,
            )

    overall_ok = all(bool(item.get("ok")) for item in checks.values())
    return {
        "ok": overall_ok,
        "tier": 1,
        "checks": checks,
        "changed_files": changed,
    }


def append_regression_pool_case(
    case: Mapping[str, Any],
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Appends one historical replay case to ``regression_pool/cases.jsonl``."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    pool_file = base / "regression_pool" / "cases.jsonl"
    record = dict(case)
    record.setdefault("added_at", config.utc_now_iso())
    config.append_jsonl(pool_file, record)
    return pool_file


def run_tier2_regression_replay(
    *,
    worktree_path: str | pathlib.Path,
    targets: Sequence[str],
    k_probes: Sequence[Mapping[str, Any]] = (),
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Runs Tier 2 all-history ``regression_pool/`` replay + ``k=1`` probes.

    Accumulates ALL historical replay cases rather than current-round only
    (Dream-RSI Table 2 invariant).
    """
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=False
    )
    wt = pathlib.Path(worktree_path).resolve()
    py = python_exe or sys.executable
    pool_cases = config.read_jsonl(base / "regression_pool" / "cases.jsonl")
    target_set = {t.lower() for t in targets}
    relevant = [
        c
        for c in pool_cases
        if not target_set
        or str(c.get("target") or "").lower() in target_set
        or not c.get("target")
    ]

    passed = 0
    failed = 0
    results: list[dict[str, Any]] = []
    for idx, case in enumerate(relevant):
        cid = str(case.get("case_id") or f"reg-{idx + 1}")
        cmd = case.get("command")
        if isinstance(cmd, list) and cmd:
            argv = [
                str(part).replace("{python}", py).replace("{worktree}", str(wt))
                for part in cmd
            ]
            res = _run_cmd(argv, cwd=wt, timeout_s=60)
            ok = bool(res["ok"])
        else:
            must_contain = str(case.get("must_contain") or "")
            rel_file = str(case.get("file") or "")
            if rel_file and (wt / rel_file).is_file():
                text = (wt / rel_file).read_text(
                    encoding="utf-8", errors="replace"
                )
                ok = must_contain in text
            else:
                ok = True
        if ok:
            passed += 1
        else:
            failed += 1
        results.append({"case_id": cid, "ok": ok})

    # Optional k=1 contrastive probe evaluation (base vs candidate scores).
    probe_results: list[dict[str, Any]] = []
    probe_ok = True
    for idx, probe in enumerate(k_probes):
        base_score = float(probe.get("base_score", 0.0))
        cand_score = float(probe.get("candidate_score", 0.0))
        delta = round(cand_score - base_score, 6)
        improved = delta >= 0.0
        if not improved:
            probe_ok = False
        probe_results.append(
            {
                "probe_id": str(probe.get("probe_id") or f"k1-{idx + 1}"),
                "base_score": base_score,
                "candidate_score": cand_score,
                "delta": delta,
                "ok": improved,
            }
        )

    return {
        "ok": failed == 0 and probe_ok,
        "tier": 2,
        "history_mode": "all_history",
        "pool_cases_total": len(relevant),
        "pool_passed": passed,
        "pool_failed": failed,
        "case_results": results,
        "k1_probes": probe_results,
    }


def record_observational_telemetry(
    *,
    skill: str,
    event_type: str,
    session_id: str = "",
    error: bool = False,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Records Tier 3 observational ``use|view|patch|reused_gen`` telemetry."""
    if event_type not in ("use", "view", "patch", "reused_gen"):
        raise exceptions.ConfigError(
            f"Unsupported telemetry event_type {event_type!r}.",
            details={"event_type": event_type},
        )
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    entry = {
        "timestamp": config.utc_now_iso(),
        "skill": skill,
        "event_type": event_type,
        "session_id": session_id,
        "error": error,
    }
    config.append_jsonl(base / "telemetry.jsonl", entry)
    return entry


def reflect_experience(
    *,
    targets: Sequence[str],
    before_error_rate: float | None = None,
    after_error_rate: float | None = None,
    isolated_probe: bool = False,
    observations: int = 0,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Tier 3 Experience Reflector (``Harness^2`` + Pilot 3 invariant).

    Emits ``helped | hurt | no observed effect | confounded | NO_ENTRY``.
    Simultaneous multi-target edits without isolated probing MUST emit
    ``confounded`` (Pilot 3 locked rule).
    """
    unique_targets = sorted({t.strip() for t in targets if t.strip()})
    if len(unique_targets) > 1 and not isolated_probe:
        verdict = "confounded"
        per_target = {t: "confounded" for t in unique_targets}
        notes = (
            "Multiple coupled skills edited simultaneously without isolated "
            "per-skill probes; attribution is confounded."
        )
    elif observations == 0 and (
        before_error_rate is None or after_error_rate is None
    ):
        verdict = "NO_ENTRY"
        per_target = {t: "NO_ENTRY" for t in unique_targets}
        notes = "Insufficient post-adoption observations; recording NO_ENTRY."
    else:
        before = float(before_error_rate or 0.0)
        after = float(after_error_rate or 0.0)
        delta = after - before
        if delta <= -0.05:
            verdict = "helped"
            notes = f"Error rate decreased by {abs(delta):.3f}."
        elif delta >= 0.05:
            verdict = "hurt"
            notes = f"Error rate increased by {delta:.3f}; rollback candidate."
        else:
            verdict = "no observed effect"
            notes = f"Error rate delta {delta:+.3f} within noise band."
        per_target = {t: verdict for t in unique_targets}

    entry = {
        "timestamp": config.utc_now_iso(),
        "targets": unique_targets,
        "verdict": verdict,
        "per_target_verdicts": per_target,
        "notes": notes,
        "isolated_probe": isolated_probe,
        "observations": observations,
    }
    if verdict != "NO_ENTRY" and home is not None:
        base = config.maintenance_home(
            override=home, repo_root=repo_root, create=True
        )
        config.append_jsonl(base / "experience_log.jsonl", entry)
    return entry


def requires_adversarial_breaker(
    *, patch_mode: str, targets: Sequence[str], self_update: bool = False
) -> bool:
    """Returns True when Stage 4b Adversarial Breaker is mandatory."""
    return (
        self_update
        or patch_mode in ("Capability", "Group", "Evolutionary")
        or len(targets) > 1
    )


def _execute_repro_test(
    *,
    worktree_path: pathlib.Path,
    repro_test_code: str,
    repro_command: str,
    python_exe: str,
) -> dict[str, Any]:
    """Executes a breaker repro test or command inside ``worktree_path``."""
    if repro_test_code.strip():
        with tempfile.TemporaryDirectory(prefix="su-repro-") as tmpdir:
            test_file = pathlib.Path(tmpdir) / "test_breaker_repro.py"
            test_file.write_text(repro_test_code, encoding="utf-8")
            res = _run_cmd(
                [python_exe, "-m", "pytest", "-q", str(test_file)],
                cwd=worktree_path,
                timeout_s=60,
            )
            return {
                "executed": True,
                "failed_on_candidate": not res["ok"],
                "returncode": res["returncode"],
                "output": (res["stdout"] + "\n" + res["stderr"]).strip()[-800:],
            }
    if repro_command.strip():
        res = _run_cmd(
            ["bash", "-lc", repro_command],
            cwd=worktree_path,
            timeout_s=60,
        )
        return {
            "executed": True,
            "failed_on_candidate": not res["ok"],
            "returncode": res["returncode"],
            "output": (res["stdout"] + "\n" + res["stderr"]).strip()[-800:],
        }
    return {
        "executed": False,
        "failed_on_candidate": False,
        "returncode": 0,
        "output": "",
    }


def _has_valid_contract_proof(proof: str) -> bool:
    """Checks that a non-executable proof cites a concrete file and line."""
    return bool(proof and _LINE_NUM_PROOF_RE.search(proof))


def _graduate_repro_test(
    *,
    worktree_path: pathlib.Path,
    target: str,
    repro_test_code: str,
    cycle: int,
) -> str | None:
    """Graduates a breaker repro test to append-only ``test_reg_*.py``."""
    if not repro_test_code.strip():
        return None
    slug = hashlib.sha1(repro_test_code.encode("utf-8")).hexdigest()[:8]
    rel = f"harness/{target}/tests/test_reg_breaker_{cycle}_{slug}.py"
    dest = worktree_path / rel
    config.atomic_write_text(dest, repro_test_code)
    return rel


def run_adversarial_breaker(
    *,
    worktree_path: str | pathlib.Path,
    targets: Sequence[str],
    patcher_family: str,
    roster: Sequence[models.BackendRosterEntry | Mapping[str, Any]],
    patch_mode: str = "Capability",
    self_update: bool = False,
    breaker_responses: Sequence[Mapping[str, Any] | str] | None = None,
    repair_callback: Callable[[dict[str, Any], int], Mapping[str, str]]
    | None = None,
    disputed: bool = False,
    max_repair_cycles: int = config.MAX_BREAKER_REPAIR_CYCLES,
    strict_cross_family: bool = True,
    python_exe: str | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> models.BreakerReport:
    """Executes Stage 4b Cross-Model Adversarial Breaker Gate (Pilot 6).

    Invariants enforced:
      1. Breaker MUST come from a different canonical model family than
         ``patcher_family`` (via ``shared.llm_backends.EnsembleRouter``
         ``pick_cross_family``).
      2. Every ``BLOCK`` requires either a verified executable failing repro
         test/command OR a line-numbered contract proof.
      3. Up to ``max_repair_cycles`` (default 2) repair cycles are supported;
         verified repro tests that pass after repair graduate to append-only
         ``harness/<target>/tests/test_reg_breaker_*.py``.
      4. Disputed blocks run 2-model cross-family consensus or escalate cleanly
         to Mode A human adjudication (``status="DISPUTED"``).
    """
    wt = pathlib.Path(worktree_path).resolve()
    py = python_exe or sys.executable
    entries = llm_adapter.normalize_roster(roster)
    router = llm_adapter.build_router(entries)

    # Enforce cross-family selection against patcher_family.
    breaker_spec = llm_adapter.pick_cross_family_spec(
        router,
        exclude_family=patcher_family,
        allow_same_family_fallback=not strict_cross_family,
    )
    breaker_family = str(breaker_spec.resolved_family)
    cross_enforced = breaker_family != patcher_family
    if strict_cross_family and not cross_enforced:
        raise exceptions.BreakerError(
            "Stage 4b Breaker requires a distinct canonical model family.",
            details={
                "patcher_family": patcher_family,
                "breaker_family": breaker_family,
            },
        )

    diff_text = worktree.worktree_diff(wt)
    findings: list[dict[str, Any]] = []
    graduated: list[str] = []
    cycles_used = 0

    def _invoke_breaker(
        cycle_idx: int, exclude_fams: Sequence[str]
    ) -> tuple[dict[str, Any], str]:
        if breaker_responses is not None and cycle_idx < len(breaker_responses):
            raw = breaker_responses[cycle_idx]
            parsed = (
                dict(raw) if isinstance(raw, Mapping) else json.loads(str(raw))
            )
            fam = str(parsed.get("breaker_family") or breaker_family)
            return parsed, fam

        pkt = {
            "packet_id": f"breaker-c{cycle_idx}",
            "stage": "breaker",
            "role": "adversarial_breaker",
            "targets": list(targets),
            "system_prompt": (
                f"{config.SELF_SESSION_SENTINEL}\n"
                "Adversarial Breaker: break this candidate diff with an "
                "executable failing pytest test/command or a line-numbered "
                "contract violation, or return PASS."
            ),
            "user_prompt": (
                f"Targets: {', '.join(targets)}\n"
                f"Patch mode: {patch_mode} (self_update={self_update})\n\n"
                f"Diff:\n{diff_text[:12000]}"
            ),
            "metadata": {
                "exclude_family": (
                    exclude_fams[0] if exclude_fams else patcher_family
                ),
                "strict_cross_family": strict_cross_family,
                "patch_mode": patch_mode,
                "self_update": self_update,
            },
        }
        results, _ = llm_adapter.execute_packets(
            [pkt], entries, execution_mode="nested_cli", max_workers=1
        )
        res = results[0]
        payload = (
            dict(res.parsed_json)
            if isinstance(res.parsed_json, Mapping)
            else {"verdict": "PASS", "summary": res.text}
        )
        return payload, res.family

    capped_cycles = min(
        max(0, int(max_repair_cycles)), config.MAX_BREAKER_REPAIR_CYCLES
    )
    last_payload: dict[str, Any] = {}
    status = "PASS"

    for cycle in range(capped_cycles + 1):
        payload, fam = _invoke_breaker(cycle, [patcher_family])
        last_payload = payload
        verdict = str(payload.get("verdict") or "PASS").strip().upper()
        repro_code = str(payload.get("repro_test_code") or "")
        repro_cmd = str(payload.get("repro_command") or "")
        contract_proof = str(payload.get("contract_proof") or "")

        if verdict != "BLOCK":
            status = "REPAIRED" if cycles_used > 0 else "PASS"
            findings.append({"cycle": cycle, "family": fam, "verdict": "PASS"})
            break

        exec_check = _execute_repro_test(
            worktree_path=wt,
            repro_test_code=repro_code,
            repro_command=repro_cmd,
            python_exe=py,
        )
        has_proof = _has_valid_contract_proof(contract_proof)
        substantiated = bool(exec_check["failed_on_candidate"] or has_proof)
        findings.append(
            {
                "cycle": cycle,
                "family": fam,
                "verdict": "BLOCK",
                "substantiated": substantiated,
                "repro_execution": exec_check,
                "has_contract_proof": has_proof,
                "summary": str(payload.get("summary") or ""),
            }
        )
        if not substantiated:
            status = "DISPUTED"
            break

        # Disputed false-positive check via 2-model consensus / Mode A triage.
        if disputed:
            second_fams = [
                f
                for f in router.available_families()
                if f not in (patcher_family, breaker_family)
            ]
            adjudication: dict[str, Any]
            if second_fams:
                second_payload, second_fam = _invoke_breaker(
                    cycle + 1, [patcher_family, breaker_family]
                )
                second_verdict = (
                    str(second_payload.get("verdict") or "PASS").strip().upper()
                )
                if second_verdict == "BLOCK":
                    adjudication = {
                        "mode": "two_model_consensus",
                        "second_family": second_fam,
                        "second_verdict": "BLOCK",
                        "outcome": "CONFIRMED_BLOCK",
                    }
                    status = "BLOCK"
                else:
                    adjudication = {
                        "mode": "mode_a_human_adjudication",
                        "second_family": second_fam,
                        "second_verdict": second_verdict,
                        "outcome": "DISPUTED_SPLIT",
                    }
                    status = "DISPUTED"
            else:
                adjudication = {
                    "mode": "mode_a_human_adjudication",
                    "second_family": None,
                    "outcome": "AWAITING_HUMAN_ADJUDICATION",
                }
                status = "DISPUTED"
            return models.BreakerReport(
                status=status,
                patcher_family=patcher_family,
                breaker_family=breaker_family,
                cross_family_enforced=cross_enforced,
                repair_cycles=cycles_used,
                repro_command=repro_cmd,
                repro_test_code=repro_code,
                contract_proof=contract_proof,
                graduated_tests=graduated,
                adjudication=adjudication,
                findings=findings,
            )

        if repair_callback is None or cycle >= capped_cycles:
            status = "BLOCK"
            break

        # Attempt bounded repair and re-run the breaker's failing repro.
        cycles_used += 1
        repair_edits = repair_callback(payload, cycles_used)
        if repair_edits:
            worktree.apply_file_edits(wt, repair_edits, repo_root=repo_root)
        post_check = _execute_repro_test(
            worktree_path=wt,
            repro_test_code=repro_code,
            repro_command=repro_cmd,
            python_exe=py,
        )
        if exec_check["executed"] and not post_check["failed_on_candidate"]:
            primary_target = targets[0] if targets else "harness-update"
            grad = _graduate_repro_test(
                worktree_path=wt,
                target=primary_target,
                repro_test_code=repro_code,
                cycle=cycles_used,
            )
            if grad is not None:
                graduated.append(grad)
            diff_text = worktree.worktree_diff(wt)
            if breaker_responses is not None and (cycle + 1) >= len(
                breaker_responses
            ):
                status = "REPAIRED"
                break
        else:
            status = "BLOCK"

    return models.BreakerReport(
        status=status,
        patcher_family=patcher_family,
        breaker_family=breaker_family,
        cross_family_enforced=cross_enforced,
        repair_cycles=cycles_used,
        repro_command=str(last_payload.get("repro_command") or ""),
        repro_test_code=str(last_payload.get("repro_test_code") or ""),
        contract_proof=str(last_payload.get("contract_proof") or ""),
        graduated_tests=graduated,
        adjudication=None,
        findings=findings,
    )
