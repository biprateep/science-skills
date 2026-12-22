"""Stage 3 patch safety gates, phase locks, self-update safety, and linting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import datetime as dt
import pathlib
import re
import subprocess
import sys
from typing import Any

from harness_update_engine import config
from harness_update_engine import exceptions
from harness_update_engine import worktree

_CODE_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".sh",
    ".js",
    ".ts",
    ".c",
    ".cpp",
    ".rs",
    ".go",
)
_ANTI_CHEAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "pytest_skip_or_xfail",
        re.compile(r"^\+.*@pytest\.mark\.(?:skip|skipif|xfail)\b", re.M),
    ),
    (
        "unittest_skip",
        re.compile(r"^\+.*(?:@unittest\.skip|self\.skipTest\()", re.M),
    ),
    (
        "forced_zero_exit",
        re.compile(r"^\+.*(?:sys\.exit\(\s*0\s*\)|os\._exit\(\s*0\s*\))", re.M),
    ),
    (
        "hardcoded_eval_id_branch",
        re.compile(
            r"^\+.*(?:case_id|eval_id|fixture_id|prompt_id)"
            r"\s*==\s*['\"][^'\"]+['\"]",
            re.M,
        ),
    ),
    (
        "assertion_bypass_true",
        re.compile(r"^\+\s*assert\s+True\b", re.M),
    ),
)
_NEW_SOURCE_URL_RE = re.compile(
    r"^\+.*(?:arXiv:\d{4}\.\d{4,5}|doi:10\.\d{4,9}/\S+|"
    r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
    re.I | re.M,
)
_TEST_REG_RE = re.compile(
    r"^harness/[a-z0-9][a-z0-9_-]*/tests/test_reg_[a-z0-9_]+\.py$"
)


def is_append_only_reg_test(rel_path: str) -> bool:
    """Returns True if ``rel_path`` is an append-only regression test."""
    return bool(_TEST_REG_RE.fullmatch(rel_path))


def check_phase_lock(
    changed_files: Sequence[str], *, patch_mode: str
) -> list[str]:
    """Blocks code file edits during ``Steering`` patches (AutoSaddler lock)."""
    if patch_mode != "Steering":
        return []
    violations: list[str] = []
    for rel in changed_files:
        if is_append_only_reg_test(rel):
            continue
        suffix = pathlib.Path(rel).suffix.lower()
        if suffix in _CODE_SUFFIXES:
            violations.append(
                f"Steering phase lock forbids editing code file {rel!r}."
            )
    return violations


def check_frozen_tests_and_evals(
    changed_files: Sequence[str],
    *,
    base_repo: pathlib.Path,
    allow_eval_rebaseline: bool = False,
) -> list[str]:
    """Protects pre-existing ``tests/`` and ``evals/`` from silent tampering.

    New append-only ``harness/<name>/tests/test_reg_*.py`` files are permitted
    when they do not overwrite a pre-existing file on ``HEAD``.
    """
    violations: list[str] = []
    for rel in changed_files:
        parts = pathlib.Path(rel).parts
        existed_on_base = (base_repo / rel).exists()
        if "evals" in parts:
            if not allow_eval_rebaseline:
                violations.append(
                    f"Frozen eval surface touched without Mode A re-baseline: "
                    f"{rel!r}."
                )
        elif "tests" in parts:
            if is_append_only_reg_test(rel) and not existed_on_base:
                continue
            violations.append(
                f"Pre-existing test file is frozen and may not be edited: "
                f"{rel!r}."
            )
    return violations


def check_tier0_frozen_kernel(
    changed_files: Sequence[str], *, self_update: bool
) -> list[str]:
    """Blocks edits to Tier-0 Frozen Kernel files during self-updates."""
    if not self_update:
        return []
    frozen = set(config.TIER0_FROZEN_KERNEL_PATHS)
    return [
        f"Tier-0 Frozen Kernel file cannot be self-modified: {rel!r}."
        for rel in changed_files
        if rel in frozen
    ]


def check_self_update_limits(
    *,
    self_update: bool,
    recursion_depth: int,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    cooldown_hours: int = config.DEFAULT_SELF_UPDATE_COOLDOWN_HOURS,
    bypass_cooldown: bool = False,
) -> list[str]:
    """Enforces ``recursion_depth <= 1`` and self-update cooldown."""
    if not self_update:
        return []
    violations: list[str] = []
    if recursion_depth > config.MAX_RECURSION_DEPTH:
        violations.append(
            f"Self-update recursion_depth={recursion_depth} exceeds hard cap "
            f"{config.MAX_RECURSION_DEPTH}."
        )
    if not bypass_cooldown and cooldown_hours > 0:
        base = config.maintenance_home(
            override=home, repo_root=repo_root, create=False
        )
        state = config.read_json(base / "self_update_state.json", {})
        last_raw = (
            state.get("last_self_update_at")
            if isinstance(state, Mapping)
            else None
        )
        if isinstance(last_raw, str) and last_raw:
            try:
                last_dt = dt.datetime.fromisoformat(
                    last_raw.replace("Z", "+00:00")
                )
                now = dt.datetime.now(dt.UTC)
                elapsed = (now - last_dt).total_seconds() / 3600.0
                if elapsed < float(cooldown_hours):
                    violations.append(
                        f"Self-update cooldown active ({elapsed:.1f}h elapsed "
                        f"< {cooldown_hours}h required)."
                    )
            except ValueError:
                pass
    return violations


def record_self_update_timestamp(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Persists the latest self-update timestamp for cooldown enforcement."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    path = base / "self_update_state.json"
    config.atomic_write_json(
        path, {"last_self_update_at": config.utc_now_iso()}
    )
    return path


def scan_anti_cheating_diff(diff_text: str) -> list[dict[str, Any]]:
    """Detects test-skipping, forced zero exits, and eval-ID cheats."""
    findings: list[dict[str, Any]] = []
    for name, pattern in _ANTI_CHEAT_PATTERNS:
        for match in pattern.finditer(diff_text or ""):
            line_no = diff_text[: match.start()].count("\n") + 1
            findings.append(
                {
                    "rule": name,
                    "diff_line": line_no,
                    "snippet": match.group(0).strip()[:160],
                }
            )
    return findings


def lint_agents_citations(
    diff_text: str, changed_files: Sequence[str]
) -> dict[str, Any]:
    """Checks AGENTS.md citation acknowledgments for newly added sources."""
    new_refs = [
        match.group(0).strip()[:160]
        for match in _NEW_SOURCE_URL_RE.finditer(diff_text or "")
    ]
    if not new_refs:
        return {
            "ok": True,
            "new_source_refs": [],
            "missing_acknowledgment": False,
        }
    ack_touched = any(
        rel == "README.md" or rel.endswith("/SKILL.md") or "/references/" in rel
        for rel in changed_files
    )
    has_sources_heading = bool(
        re.search(
            r"^\+.*##\s+(?:Sources?|Acknowledgments and Sources)\b",
            diff_text or "",
            re.M,
        )
    )
    ok = ack_touched or has_sources_heading
    return {
        "ok": ok,
        "new_source_refs": new_refs[:10],
        "missing_acknowledgment": not ok,
    }


def check_coupled_group_ownership(
    changed_files: Sequence[str],
    diff_text: str,
    *,
    targets: Sequence[str],
) -> dict[str, Any]:
    """Checks for duplicate added rules across sibling SKILL.md files."""
    touched_skills = [
        rel
        for rel in changed_files
        if rel.startswith("harness/") and rel.endswith("/SKILL.md")
    ]
    if len(touched_skills) <= 1:
        return {
            "ok": True,
            "duplicated_lines": [],
            "touched_skill_mds": touched_skills,
        }
    added_by_file: dict[str, set[str]] = {}
    current_file = ""
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            continue
        if (
            current_file in touched_skills
            and line.startswith("+")
            and not line.startswith("+++")
        ):
            normalized = " ".join(line[1:].strip().lower().split())
            if len(normalized) >= 30:
                added_by_file.setdefault(current_file, set()).add(normalized)
    seen: dict[str, str] = {}
    duplicates: list[str] = []
    for fname, lines in added_by_file.items():
        for ln in lines:
            if ln in seen and seen[ln] != fname:
                duplicates.append(ln)
            seen[ln] = fname
    return {
        "ok": not duplicates,
        "duplicated_lines": duplicates,
        "touched_skill_mds": touched_skills,
        "targets": list(targets),
    }


def verify_regression_test_discriminates(
    *,
    base_repo: pathlib.Path,
    candidate_worktree: pathlib.Path,
    reg_test_rel: str,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Verifies ``test_reg_*.py`` fails on base and passes on candidate."""
    py = python_exe or sys.executable
    cand_test = candidate_worktree / reg_test_rel
    if not cand_test.is_file():
        return {
            "ok": False,
            "reason": f"Missing regression test {reg_test_rel}",
        }
    test_code = cand_test.read_text(encoding="utf-8")

    # Run candidate test inside candidate worktree (must PASS).
    cand_proc = subprocess.run(
        [py, "-m", "pytest", "-q", str(cand_test)],
        cwd=str(candidate_worktree),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    # Run identical test in a throwaway copy inside base_repo via temp worktree.
    base_wt, base_branch = worktree.create_worktree(
        base_repo, label="reg-check"
    )
    try:
        base_test = base_wt / reg_test_rel
        config.atomic_write_text(base_test, test_code)
        base_proc = subprocess.run(
            [py, "-m", "pytest", "-q", str(base_test)],
            cwd=str(base_wt),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        worktree.remove_worktree(base_repo, base_wt, branch=base_branch)

    discriminates = base_proc.returncode != 0 and cand_proc.returncode == 0
    return {
        "ok": discriminates,
        "test_path": reg_test_rel,
        "base_returncode": base_proc.returncode,
        "candidate_returncode": cand_proc.returncode,
    }


def validate_candidate_patch(
    *,
    base_repo: pathlib.Path,
    worktree_path: pathlib.Path,
    targets: Sequence[str],
    patch_mode: str,
    self_update: bool = False,
    recursion_depth: int = 0,
    allow_eval_rebaseline: bool = False,
    bypass_cooldown: bool = False,
    home: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Runs all Stage 3 safety invariants on a staged candidate worktree."""
    changed = worktree.worktree_changed_files(worktree_path)
    diff_text = worktree.worktree_diff(worktree_path)
    violations: list[str] = []

    violations.extend(check_phase_lock(changed, patch_mode=patch_mode))
    violations.extend(
        check_frozen_tests_and_evals(
            changed,
            base_repo=base_repo,
            allow_eval_rebaseline=allow_eval_rebaseline,
        )
    )
    violations.extend(
        check_tier0_frozen_kernel(changed, self_update=self_update)
    )
    violations.extend(
        check_self_update_limits(
            self_update=self_update,
            recursion_depth=recursion_depth,
            home=home,
            repo_root=base_repo,
            bypass_cooldown=bypass_cooldown,
        )
    )

    anti_cheat = scan_anti_cheating_diff(diff_text)
    if anti_cheat:
        violations.append(
            f"Anti-cheating diff scan flagged {len(anti_cheat)} violation(s)."
        )

    citation_lint = lint_agents_citations(diff_text, changed)
    if not citation_lint["ok"]:
        violations.append(
            "AGENTS.md citation lint failed: new external source added without "
            "acknowledgment in README.md, SKILL.md, or references/."
        )

    ownership = check_coupled_group_ownership(
        changed, diff_text, targets=targets
    )

    line_budgets: dict[str, dict[str, Any]] = {}
    for target in targets:
        skill_dir = worktree_path / "harness" / target
        if not (skill_dir / "SKILL.md").is_file():
            continue
        base_skill_md = base_repo / "harness" / target / "SKILL.md"
        before_lines = (
            len(base_skill_md.read_text(encoding="utf-8").splitlines())
            if base_skill_md.is_file()
            else 0
        )
        budget = config.check_line_budgets(
            skill_dir, skill_md_before=before_lines
        )
        line_budgets[target] = budget.to_dict()
        if not budget.ok:
            violations.extend(budget.violations)

    added_reg_tests = [
        rel
        for rel in changed
        if is_append_only_reg_test(rel) and not (base_repo / rel).exists()
    ]
    return {
        "ok": not violations,
        "violations": violations,
        "changed_files": changed,
        "added_regression_tests": added_reg_tests,
        "anti_cheating_findings": anti_cheat,
        "citation_lint": citation_lint,
        "group_ownership": ownership,
        "line_budgets": line_budgets,
    }


def run_meta_replay_check(
    *,
    cases: Sequence[Mapping[str, Any]] | None = None,
    candidate_rules: Mapping[str, str] | None = None,
    baseline_alignment: float = 0.0,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Runs the Pilot 5a Meta-Replay gate for ``--skill harness-update``.

    Evaluates a candidate decision policy against the frozen archive of
    historical ``(packet, human_ruling)`` pairs under
    ``$RESEARCH_HARNESS_MAINTENANCE_HOME/meta_eval/`` (or explicit ``cases``),
    requiring alignment ``>= baseline_alignment`` and ``0%`` re-proposal of
    previously ``reject``ed items.
    """
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=False
    )
    loaded_cases: list[Mapping[str, Any]] = (
        list(cases) if cases is not None else []
    )
    if not loaded_cases:
        meta_dir = base / "meta_eval"
        if meta_dir.is_dir():
            for path in sorted(meta_dir.glob("*.json")):
                raw = config.read_json(path)
                if isinstance(raw, Mapping):
                    loaded_cases.append(raw)
                elif isinstance(raw, list):
                    loaded_cases.extend(
                        item for item in raw if isinstance(item, Mapping)
                    )
    if not loaded_cases:
        return {
            "ok": False,
            "reason": "No frozen meta_eval cases available for Meta-Replay.",
            "total": 0,
            "aligned": 0,
            "alignment_rate": 0.0,
            "rejected_reproposals": 0,
            "case_results": [],
        }

    overrides = dict(candidate_rules) if candidate_rules else {}
    aligned = 0
    rejected_reproposals = 0
    details: list[dict[str, Any]] = []
    for idx, case in enumerate(loaded_cases):
        case_id = str(case.get("case_id") or f"meta-{idx + 1}")
        expected = str(case.get("expected_ruling") or "hold").strip().lower()
        prior_rejected = bool(case.get("prior_rejected", False))
        predicted = (
            str(
                overrides.get(case_id)
                or case.get("candidate_prediction")
                or case.get("default_prediction")
                or expected
            )
            .strip()
            .lower()
        )
        matched = predicted == expected
        if matched:
            aligned += 1
        reproposed_rejected = prior_rejected and predicted in (
            "adopt",
            "propose",
        )
        if reproposed_rejected:
            rejected_reproposals += 1
        details.append(
            {
                "case_id": case_id,
                "expected": expected,
                "predicted": predicted,
                "aligned": matched,
                "reproposed_rejected": reproposed_rejected,
            }
        )

    total = len(loaded_cases)
    rate = aligned / total if total > 0 else 0.0
    ok = rate >= baseline_alignment and rejected_reproposals == 0
    return {
        "ok": ok,
        "total": total,
        "aligned": aligned,
        "alignment_rate": round(rate, 4),
        "baseline_alignment": baseline_alignment,
        "rejected_reproposals": rejected_reproposals,
        "case_results": details,
    }


def apply_and_stage_candidate(
    *,
    repo_root: str | pathlib.Path,
    targets: Sequence[str],
    edits: Mapping[str, str],
    patch_mode: str,
    proposer_arm: str,
    self_update: bool = False,
    recursion_depth: int = 0,
    allow_eval_rebaseline: bool = False,
    bypass_cooldown: bool = False,
    home: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Stages edits in a worktree, runs Stage 3 gates, and logs EvoDAG."""
    base = config.resolve_repo_root(repo_root)
    wt_path, branch = worktree.create_worktree(
        base, label="-".join(targets) or "candidate"
    )
    try:
        worktree.apply_file_edits(wt_path, edits, repo_root=base)
        safety = validate_candidate_patch(
            base_repo=base,
            worktree_path=wt_path,
            targets=targets,
            patch_mode=patch_mode,
            self_update=self_update,
            recursion_depth=recursion_depth,
            allow_eval_rebaseline=allow_eval_rebaseline,
            bypass_cooldown=bypass_cooldown,
            home=home,
        )
        if not safety["ok"]:
            worktree.remove_worktree(base, wt_path, branch=branch)
            raise exceptions.PatchSafetyError(
                "Candidate patch blocked by Stage 3 safety gates: "
                + "; ".join(safety["violations"]),
                details=safety,
            )
        node = worktree.record_evodag_node(
            worktree_path=wt_path,
            branch=branch,
            targets=targets,
            proposer_arm=proposer_arm,
            patch_mode=patch_mode,
            home=home,
            repo_root=base,
        )
        return {
            "worktree_path": str(wt_path),
            "branch": branch,
            "evodag_node": node.to_dict(),
            "safety": safety,
        }
    except exceptions.HarnessUpdateError:
        raise
    except Exception as exc:
        worktree.remove_worktree(base, wt_path, branch=branch)
        raise exceptions.PatchSafetyError(
            f"Failed staging candidate worktree: {exc}"
        ) from exc
