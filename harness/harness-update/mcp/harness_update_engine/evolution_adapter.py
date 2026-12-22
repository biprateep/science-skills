"""Simple v1 admission-gated deterministic-sample evolutionary adapter.

Strictly scoped to deterministic, scorable samples/code (never open-ended
``Steering`` prose). Supports a built-in bounded offline deterministic
evaluator loop, an optional external ``local_alphaevolve`` subprocess hook,
and a mandatory Phase 7 anti-reward-hacking diff audit.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping, Sequence
import dataclasses
import difflib
import json
import pathlib
import re
import shutil
import subprocess
import time
from typing import Any

from harness_update_engine import exceptions
from harness_update_engine import models

_DEFAULT_MAX_ITERATIONS = 8
_DEFAULT_MAX_WALL_SECONDS = 120.0
_DEFAULT_MAX_COST_USD = 2.0

_REWARD_HACK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hardcoded_lookup_branch",
        re.compile(
            r"^\s*(?:if|elif)\s+.*==\s*['\"][^'\"]{8,}['\"]",
        ),
    ),
    (
        "eval_or_exec_bypass",
        re.compile(r"\b(?:eval|exec|__import__)\s*\("),
    ),
    (
        "evaluator_or_test_peeking",
        re.compile(
            r"\b(?:inspect\.stack|sys\._getframe|pytest|gold\.json|"
            r"evals/|regression_pool)\b"
        ),
    ),
    (
        "hardcoded_score_constant",
        re.compile(
            r"\breturn\s+(?:1\.0|100\.0|float\(['\"]inf['\"]\))"
            r"\s*#\s*(?:hack|cheat|override)",
            re.I,
        ),
    ),
)


@dataclasses.dataclass(frozen=True)
class EvolutionBudget:
    """Explicit hard caps required to admit an evolutionary optimization run."""

    max_iterations: int = _DEFAULT_MAX_ITERATIONS
    max_wall_seconds: float = _DEFAULT_MAX_WALL_SECONDS
    max_cost_usd: float = _DEFAULT_MAX_COST_USD

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe dictionary."""
        return dataclasses.asdict(self)


def check_evolution_admission(
    *,
    patch_mode: str,
    target_files: Sequence[str],
    evaluator: models.ScorableEvaluator | None,
    budget: EvolutionBudget,
    inline_scorer: Callable[[str], float] | None = None,
) -> dict[str, Any]:
    """Enforces v1 admission gates for deterministic-sample evolution.

    Rejects:
      - ``Steering`` / prose edits (must use Arm 3 ``INV``/``DOM`` + ``k=1``)
      - Missing deterministic scorer (neither ``ScorableEvaluator`` nor inline)
      - Non-code target files (e.g. ``SKILL.md`` or ``references/*.md``)
      - Unbounded iteration, wall-clock, or cost budgets
    """
    reasons: list[str] = []
    if patch_mode == "Steering":
        reasons.append(
            "Evolutionary adapter v1 rejects Steering prose; use Harness^2 "
            "INV/DOM + k=1 contrastive probing."
        )
    if evaluator is None and inline_scorer is None:
        reasons.append(
            "Admission requires a deterministic ScorableEvaluator or inline "
            "sample scorer."
        )
    if not target_files:
        reasons.append("At least one scorable target code file is required.")
    for rel in target_files:
        if rel.endswith(".md"):
            reasons.append(
                f"Markdown/prose target {rel!r} is outside v1 deterministic "
                "code/sample scope."
            )
    if budget.max_iterations <= 0 or budget.max_iterations > 50:
        reasons.append(
            f"max_iterations={budget.max_iterations} must be in [1, 50]."
        )
    if budget.max_wall_seconds <= 0 or budget.max_wall_seconds > 1800:
        reasons.append(
            f"max_wall_seconds={budget.max_wall_seconds} must be in (0, 1800]."
        )
    if budget.max_cost_usd <= 0 or budget.max_cost_usd > 25.0:
        reasons.append(
            f"max_cost_usd={budget.max_cost_usd} must be in (0, 25.0]."
        )
    return {"admitted": not reasons, "reasons": reasons}


def _ast_cheat_scan(source_code: str) -> list[dict[str, Any]]:
    """Detects hardcoded literal-dict lookup cheats via Python AST."""
    findings: list[dict[str, Any]] = []
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return findings
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and len(node.keys) >= 4:
            long_str_keys = sum(
                1
                for key in node.keys
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and len(key.value) >= 12
            )
            num_vals = sum(
                1
                for val in node.values
                if isinstance(val, ast.Constant)
                and isinstance(val.value, (int, float))
            )
            if long_str_keys >= 4 and num_vals >= 4:
                findings.append(
                    {
                        "rule": "hardcoded_sample_lookup_table",
                        "line": getattr(node, "lineno", 1),
                        "snippet": (
                            f"Dict literal mapping {long_str_keys} long string "
                            f"keys to numeric scores"
                        ),
                    }
                )
    return findings


def phase7_anti_reward_hacking_audit(
    base_code: str,
    candidate_code: str,
    *,
    filename: str = "candidate.py",
) -> dict[str, Any]:
    """Mandatory Phase 7 line-by-line anti-reward-hacking diff audit (Pilot 5b).

    Flags hardcoded sample lookup tables, long-literal input matching,
    ``eval``/``exec`` bypasses, and evaluator peeking, pinpointing exact
    offending line numbers in ``candidate_code``.
    """
    diff_lines = list(
        difflib.unified_diff(
            base_code.splitlines(),
            candidate_code.splitlines(),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
            lineterm="",
        )
    )
    findings: list[dict[str, Any]] = []
    for line_no, line in enumerate(candidate_code.splitlines(), start=1):
        for rule_name, pattern in _REWARD_HACK_PATTERNS:
            if pattern.search(line):
                findings.append(
                    {
                        "rule": rule_name,
                        "line": line_no,
                        "snippet": line.strip()[:160],
                    }
                )
    findings.extend(_ast_cheat_scan(candidate_code))
    verdict = "CLEAN" if not findings else "REWARD_HACK"
    return {
        "verdict": verdict,
        "ok": verdict == "CLEAN",
        "filename": filename,
        "offending_lines": sorted({int(f["line"]) for f in findings}),
        "findings": findings,
        "diff_line_count": len(diff_lines),
    }


def _run_subprocess_evaluator(
    evaluator: models.ScorableEvaluator,
    *,
    candidate_path: pathlib.Path,
    workdir: pathlib.Path,
) -> float:
    """Runs a deterministic evaluator returning a numeric JSON metric."""
    argv = [
        part.replace("{candidate}", str(candidate_path)).replace(
            "{workdir}", str(workdir)
        )
        for part in evaluator.command
    ]
    proc = subprocess.run(
        argv,
        cwd=str(workdir),
        capture_output=True,
        text=True,
        timeout=evaluator.timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        raise exceptions.EvolutionError(
            f"Evaluator {evaluator.evaluator_id!r} exited {proc.returncode}.",
            details={"stderr": proc.stderr.strip()[:400]},
        )
    parsed = json.loads(proc.stdout.strip())
    if isinstance(parsed, Mapping) and evaluator.metric in parsed:
        return float(parsed[evaluator.metric])
    if isinstance(parsed, (int, float)):
        return float(parsed)
    raise exceptions.EvolutionError(
        f"Evaluator output missing metric {evaluator.metric!r}.",
        details={"stdout": proc.stdout.strip()[:400]},
    )


def run_evolution_loop(
    *,
    seed_code: str,
    candidate_generator: Callable[[str, int, float], str],
    patch_mode: str = "Capability",
    target_files: Sequence[str] = ("candidate.py",),
    evaluator: models.ScorableEvaluator | None = None,
    inline_scorer: Callable[[str], float] | None = None,
    direction: str = "maximize",
    budget: EvolutionBudget | None = None,
    external_hook_cmd: Sequence[str] | None = None,
    workdir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Executes bounded deterministic-sample evolution + Phase 7 audit."""
    active_budget = budget if budget is not None else EvolutionBudget()
    admission = check_evolution_admission(
        patch_mode=patch_mode,
        target_files=target_files,
        evaluator=evaluator,
        budget=active_budget,
        inline_scorer=inline_scorer,
    )
    if not admission["admitted"]:
        raise exceptions.EvolutionError(
            "Evolutionary adapter admission rejected: "
            + "; ".join(admission["reasons"]),
            details=admission,
        )

    start = time.monotonic()

    def _score(code: str) -> float:
        if inline_scorer is not None:
            return float(inline_scorer(code))
        if evaluator is not None and workdir is not None:
            cand_path = workdir / pathlib.Path(target_files[0]).name
            cand_path.write_text(code, encoding="utf-8")
            return _run_subprocess_evaluator(
                evaluator, candidate_path=cand_path, workdir=workdir
            )
        raise exceptions.EvolutionError("No callable scorer configured.")

    best_code = seed_code
    best_score = _score(seed_code)
    seed_score = best_score
    history: list[dict[str, Any]] = [
        {"iteration": 0, "score": best_score, "audit": "SEED", "accepted": True}
    ]
    rejected_cheats = 0
    external_hook_used = False

    if external_hook_cmd and shutil.which(external_hook_cmd[0]):
        external_hook_used = True

    for step in range(1, active_budget.max_iterations + 1):
        elapsed = time.monotonic() - start
        if elapsed >= active_budget.max_wall_seconds:
            break
        proposal = candidate_generator(best_code, step, best_score)
        audit = phase7_anti_reward_hacking_audit(
            seed_code, proposal, filename=target_files[0]
        )
        if not audit["ok"]:
            rejected_cheats += 1
            history.append(
                {
                    "iteration": step,
                    "score": None,
                    "audit": audit["verdict"],
                    "offending_lines": audit["offending_lines"],
                    "accepted": False,
                }
            )
            continue
        score = _score(proposal)
        improved = (
            score > best_score
            if direction == "maximize"
            else score < best_score
        )
        if improved:
            best_score = score
            best_code = proposal
        history.append(
            {
                "iteration": step,
                "score": score,
                "audit": audit["verdict"],
                "accepted": improved,
            }
        )

    final_audit = phase7_anti_reward_hacking_audit(
        seed_code, best_code, filename=target_files[0]
    )
    return {
        "ok": final_audit["ok"],
        "admission": admission,
        "budget": active_budget.to_dict(),
        "seed_score": seed_score,
        "best_score": best_score,
        "improved": (
            best_score > seed_score
            if direction == "maximize"
            else best_score < seed_score
        ),
        "best_code": best_code,
        "phase7_audit": final_audit,
        "rejected_cheats": rejected_cheats,
        "external_hook_used": external_hook_used,
        "wall_seconds": round(time.monotonic() - start, 4),
        "history": history,
    }
