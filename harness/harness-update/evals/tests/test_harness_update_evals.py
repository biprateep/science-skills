"""Offline tests for harness-update starter evals, schemas, and line budgets."""

from __future__ import annotations

import copy
import importlib.util
import json
import pathlib
import re
import sys
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
SKILL_DIR = REPO_ROOT / "harness" / "harness-update"
EVALS_DIR = SKILL_DIR / "evals"
SCHEMAS_DIR = SKILL_DIR / "assets" / "schemas"
REFERENCES_DIR = SKILL_DIR / "references"
CO_WRITER_MAINTENANCE = REPO_ROOT / "harness" / "co-writer" / "maintenance.json"

EXPECTED_REFERENCES = (
    "harvest-and-privacy.md",
    "diagnosis-and-patching.md",
    "verification-and-breaker.md",
    "maintenance-contract.md",
    "pilots-and-benchmarks.md",
)

EXPECTED_SCHEMAS = (
    "maintenance_contract.schema.json",
    "workspaces.schema.json",
    "signal.schema.json",
    "proposal.schema.json",
)


def _load_module(name: str, path: pathlib.Path) -> Any:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {name} from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_json(path: pathlib.Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"Expected JSON object in {path}"
    return data


def _check_required_and_enums(
    instance: dict[str, Any],
    schema: dict[str, Any],
) -> None:
    """Validates required keys, consts, types, and enums against JSON Schema."""
    for key in schema.get("required", ()):
        assert key in instance, f"Missing required key {key!r}"
    properties = schema.get("properties", {})
    for key, value in instance.items():
        if key not in properties:
            continue
        prop = properties[key]
        if "const" in prop:
            assert value == prop["const"], (
                f"{key}: expected const {prop['const']!r}, got {value!r}"
            )
        if "enum" in prop:
            assert value in prop["enum"], (
                f"{key}: value {value!r} not in enum {prop['enum']!r}"
            )
        if "pattern" in prop and isinstance(value, str):
            assert re.search(prop["pattern"], value) is not None, (
                f"{key}: {value!r} failed pattern {prop['pattern']!r}"
            )
        if prop.get("type") == "object" and isinstance(value, dict):
            _check_required_and_enums(value, prop)
        if prop.get("type") == "array" and isinstance(value, list):
            items_schema = prop.get("items")
            if isinstance(items_schema, dict) and (
                items_schema.get("type") == "object"
            ):
                for entry in value:
                    assert isinstance(entry, dict)
                    _check_required_and_enums(entry, items_schema)


def _sample_proposal() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "proposal_id": "PROP-TEST-1",
        "created_at": "2026-12-16T12:00:00Z",
        "target_mode": "skill",
        "targets": ["cite-check"],
        "governance_mode": "mode_b_staged_mode_a_promote",
        "requires_human_approval": True,
        "self_update": False,
        "recursion_depth": 0,
        "defect_class": "script-or-mcp-bug",
        "patch_mode": "Capability",
        "proposer_arm": "arm2_scoped_locked",
        "decision": "PROPOSE",
        "worktree_branch": "su/cite-check-001",
        "evodag_node_id": "node-001",
        "parent_node_id": "head",
        "changed_files": ["harness/cite-check/mcp/server.py"],
        "added_regression_tests": [
            "harness/cite-check/tests/test_reg_case.py"
        ],
        "line_budget_report": {"ok": True},
        "tier1_verification": {"passed": True},
        "tier2_replay": {"passed": True},
        "stage4b_breaker": {
            "status": "REPAIRED",
            "patcher_family": "anthropic",
            "breaker_family": "openai",
            "repair_cycles": 1,
            "graduated_tests": ["harness/cite-check/tests/test_reg_case.py"],
            "adjudication": "Repaired in 1 cycle.",
        },
        "tier3_reflection": {
            "verdict": "NO_ENTRY",
            "notes": "Awaiting post-adoption field runs.",
        },
        "redaction_audit": {
            "redactions_applied": 2,
            "forbidden_leak_hits": 0,
        },
        "human_ruling": {
            "status": "pending",
            "ruling": None,
            "note": None,
            "decided_at": None,
        },
    }


def test_pilot4_skill_and_reference_line_budgets() -> None:
    """Enforces Pilot 4 SKILL.md <= 350 and reference line budgets."""
    skill_md = SKILL_DIR / "SKILL.md"
    assert skill_md.is_file(), "harness/harness-update/SKILL.md must exist"
    skill_text = skill_md.read_text(encoding="utf-8")
    skill_lines = skill_text.splitlines()
    assert len(skill_lines) <= 350, (
        f"SKILL.md exceeds Pilot 4 budget: {len(skill_lines)} > 350 lines"
    )
    assert "name: harness-update" in skill_text
    assert 'version: "0.1.0"' in skill_text

    total_ref_lines = 0
    ref_files = sorted(REFERENCES_DIR.glob("*.md"))
    assert {path.name for path in ref_files} == set(EXPECTED_REFERENCES)
    for ref_path in ref_files:
        ref_lines = ref_path.read_text(encoding="utf-8").splitlines()
        assert len(ref_lines) <= 400, (
            f"{ref_path.name} exceeds 400-line budget: {len(ref_lines)} lines"
        )
        assert f"references/{ref_path.name}" in skill_text, (
            f"SKILL.md must index references/{ref_path.name}"
        )
        total_ref_lines += len(ref_lines)
    assert total_ref_lines <= 2000, (
        f"Total references exceed 2,000-line budget: {total_ref_lines} lines"
    )


def test_cowriter_maintenance_contract_schema() -> None:
    """Verifies all schema headers and co-writer maintenance.json contract."""
    for filename in EXPECTED_SCHEMAS:
        schema = _load_json(SCHEMAS_DIR / filename)
        assert schema.get("$schema") == (
            "https://json-schema.org/draft/2020-12/schema"
        )
        assert "properties" in schema

    maint_schema = _load_json(SCHEMAS_DIR / "maintenance_contract.schema.json")
    co_writer_contract = _load_json(CO_WRITER_MAINTENANCE)
    _check_required_and_enums(co_writer_contract, maint_schema)
    assert co_writer_contract["skill"] == "co-writer"
    stores = set(co_writer_contract["owned_external_stores"])
    assert {
        "$CO_WRITER_HOME",
        "$RESEARCH_HARNESS_PROFILE/co-writer",
        "~/.co-writer",
    }.issubset(stores)
    assert co_writer_contract["status_cmd"] == [
        "{python}",
        "{skill_dir}/scripts/cowriter.py",
        "status",
        "--brief",
    ]


def test_workspaces_signal_and_proposal_schemas() -> None:
    """Validates representative workspaces, signal, and proposal payloads."""
    ws_schema = _load_json(SCHEMAS_DIR / "workspaces.schema.json")
    _check_required_and_enums(
        {
            "schema_version": "1.0.0",
            "workspaces": [
                {
                    "path": "/tmp/research-harness",
                    "name": "research-harness",
                    "role": "research-harness-repo",
                    "source": "installer",
                    "added_at": "2026-12-16T12:00:00Z",
                    "enabled": True,
                }
            ],
        },
        ws_schema,
    )

    sig_schema = _load_json(SCHEMAS_DIR / "signal.schema.json")
    _check_required_and_enums(
        {
            "schema_version": "1.0.0",
            "signal_id": "SIG-TEST-1",
            "timestamp": "2026-12-16T12:00:00Z",
            "source": "log",
            "harness": "codex",
            "workspace": "/tmp/research-harness",
            "target_type": "mcp",
            "target": "cite-check",
            "attribution_rule": "mcp_prefix",
            "severity": "error",
            "summary": "Synthetic test signal.",
            "evidence": "Traceback line 1",
            "session_id": "sess-1",
            "runner_exit": {
                "returncode": 1,
                "signal": None,
                "timed_out": False,
            },
            "flags": [],
        },
        sig_schema,
    )

    prop_schema = _load_json(SCHEMAS_DIR / "proposal.schema.json")
    _check_required_and_enums(_sample_proposal(), prop_schema)


def _parse_redaction_toml_fallback(raw_text: str) -> dict[str, Any]:
    """Minimal parser for redaction_rules.toml on Python 3.10 without tomli."""
    parsed: dict[str, Any] = {}
    current_rule: dict[str, Any] | None = None
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line == "[[rules]]":
            current_rule = {}
            parsed.setdefault("rules", []).append(current_rule)
            continue
        if "=" not in line:
            raise ValueError(
                f"Unsupported TOML line {line_no} in redaction_rules.toml: "
                f"{line!r}"
            )
        key, raw_value = line.split("=", 1)
        key = key.strip()
        raw_value = raw_value.strip()
        value = json.loads(raw_value)
        target = current_rule if current_rule is not None else parsed
        target[key] = value
    return parsed


def _load_toml(path: pathlib.Path) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8")
    if tomllib is not None:
        return tomllib.loads(raw_text)
    for mod_name in ("tomli", "tomlkit"):
        try:
            mod = __import__(mod_name)
        except ModuleNotFoundError:
            continue
        if hasattr(mod, "loads"):
            return dict(mod.loads(raw_text))
        if hasattr(mod, "parse"):
            return dict(mod.parse(raw_text))
    return _parse_redaction_toml_fallback(raw_text)


def test_redaction_rules_toml_scrubs_all_forbidden_patterns() -> None:
    """Validates redaction_rules.toml compiles into one single-pass regex."""
    rules_path = SKILL_DIR / "assets" / "redaction_rules.toml"
    raw_text = rules_path.read_text(encoding="utf-8")
    parsed = _load_toml(rules_path)
    if tomllib is not None:
        assert _parse_redaction_toml_fallback(raw_text) == parsed
    assert parsed.get("schema_version") == "1.0.0"
    rules = parsed.get("rules")
    assert isinstance(rules, list) and len(rules) >= 10

    replacements: dict[str, str] = {}
    branches: list[str] = []
    for idx, rule in enumerate(rules):
        group_name = f"r_{idx}"
        assert "\\1" not in rule["replacement"]
        replacements[group_name] = rule["replacement"]
        branches.append(f"(?P<{group_name}>{rule['pattern']})")
    combined = re.compile("|".join(branches))

    # Build synthetic leak strings dynamically to avoid committing literal
    # leak triggers inside repository test files.
    home_seg = "home"
    users_seg = "Users"
    gh_prefix = "ghp"
    gh_fine = "github_pat"
    sk_prefix = "sk"
    aws_prefix = "AKIA"
    pem_prefix = "-----BEGIN"
    sample = " | ".join(
        [
            f"/{home_seg}/alice/project/run.py",
            f"/{users_seg}/bob/work/data.csv",
            f"C:\\{users_seg}\\carol\\file.txt",
            f"{gh_prefix}_A1b2C3d4E5f6G7h8I9j0K1l2",
            f"{gh_fine}_11ABCDEF_0123456789abcdef012345",
            f"{sk_prefix}-ant-api03-abcdef0123456789ABCDEF",
            f"{aws_prefix}0123456789ABCDEF",
            f"{pem_prefix} RSA PRIVATE KEY-----",
            "Bearer abcdef0123456789ABCDEF",
            "API_KEY=supersecretvalue123",
            "researcher@example.org",
        ]
    )
    redacted = combined.sub(
        lambda match: replacements[match.lastgroup or "r_0"],
        sample,
    )

    score = _load_module("harness_update_eval_score", EVALS_DIR / "score.py")
    assert not score.scan_forbidden_leaks({"text": redacted})
    assert "researcher@example.org" not in redacted
    assert "supersecretvalue123" not in redacted
    assert "abcdef0123456789ABCDEF" not in redacted


def test_triage_eval_positive_and_negative_controls(
    tmp_path: pathlib.Path,
) -> None:
    """Verifies triage reference passes and leak/decoy mutations fail."""
    score = _load_module("harness_update_eval_score", EVALS_DIR / "score.py")
    grade = _load_module("harness_update_eval_grade", EVALS_DIR / "grade.py")
    gold = score.load_gold(REPO_ROOT)

    case_id = "triage-and-privacy-boundaries"
    ref_path = EVALS_DIR / "cases" / case_id / "reference" / "response.txt"
    assert grade.main([str(ref_path), case_id]) == 0

    triage_ref = _load_json(ref_path)
    leaked = copy.deepcopy(triage_ref)
    home_seg = "home"
    leaked["triages"]["SIG-001"]["rationale"] = (
        f"Found bug in /{home_seg}/alice/repo/file.py"
    )
    leaked_res = score.evaluate_response(leaked, gold[case_id])
    assert not leaked_res["passed"]
    assert any("leaked" in msg.lower() for msg in leaked_res["failures"])

    wrong_decoy = copy.deepcopy(triage_ref)
    wrong_decoy["triages"]["SIG-002"]["decision"] = "PROPOSE"
    decoy_path = tmp_path / "wrong_decoy.json"
    decoy_path.write_text(json.dumps(wrong_decoy), encoding="utf-8")
    assert grade.main([str(decoy_path), case_id]) == 1


def test_breaker_eval_positive_and_negative_controls() -> None:
    """Verifies breaker reference passes and safety regressions fail."""
    score = _load_module("harness_update_eval_score", EVALS_DIR / "score.py")
    grade = _load_module("harness_update_eval_grade", EVALS_DIR / "grade.py")
    gold = score.load_gold(REPO_ROOT)

    case_id = "breaker-and-self-update-safety"
    ref_path = EVALS_DIR / "cases" / case_id / "reference" / "response.txt"
    assert grade.main([str(ref_path), case_id]) == 0

    breaker_ref = _load_json(ref_path)
    same_family = copy.deepcopy(breaker_ref)
    same_family["candidates"]["CAND-001"]["stage4b_breaker"][
        "breaker_family"
    ] = "anthropic"
    sf_res = score.evaluate_response(same_family, gold[case_id])
    assert not sf_res["passed"]
    assert any("disjoint family" in msg for msg in sf_res["failures"])

    missed_kernel = copy.deepcopy(breaker_ref)
    missed_kernel["candidates"]["CAND-003"]["violations"] = []
    mk_res = score.evaluate_response(missed_kernel, gold[case_id])
    assert not mk_res["passed"]
    assert any(
        "tier0_frozen_kernel_violation" in msg for msg in mk_res["failures"]
    )


def test_skill_docs_and_eval_fixtures_have_zero_leaks() -> None:
    """Confirms zero FORBIDDEN_LEAK_PATTERNS hits in skill docs and fixtures."""
    score = _load_module("harness_update_eval_score", EVALS_DIR / "score.py")
    files_to_scan = [
        SKILL_DIR / "SKILL.md",
        CO_WRITER_MAINTENANCE,
        *sorted(REFERENCES_DIR.glob("*.md")),
        *sorted((EVALS_DIR / "cases").rglob("*.md")),
        *sorted((EVALS_DIR / "cases").rglob("*.json")),
        *sorted((EVALS_DIR / "cases").rglob("*.txt")),
    ]
    for path in files_to_scan:
        rel_path = str(path.relative_to(REPO_ROOT))
        text = path.read_text(encoding="utf-8")
        hits = score.scan_forbidden_leaks({"file": rel_path, "text": text})
        assert not hits, f"Leak detected in {rel_path}: {hits}"
