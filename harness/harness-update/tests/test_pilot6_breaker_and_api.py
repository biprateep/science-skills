"""Offline Pilot 6 (Stage 4b Cross-Model Breaker) & 14-tool API / CLI tests."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
_SCRIPT = (
    pathlib.Path(__file__).resolve().parents[1] / "scripts" / "harness_update.py"
)
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from harness_update_engine import api  # noqa: E402
from harness_update_engine import exceptions  # noqa: E402
from harness_update_engine import llm_adapter  # noqa: E402
from harness_update_engine import verifier_gate  # noqa: E402


def _init_breaker_repo(repo: pathlib.Path) -> None:
    """Creates a minimal git repo with a subtle edge-case bug for Pilot 6."""
    (repo / "harness" / "demo-skill" / "scripts").mkdir(parents=True)
    (repo / "harness" / "demo-skill" / "tests").mkdir(parents=True)
    (repo / "harness" / "demo-skill" / "SKILL.md").write_text(
        "# demo-skill\n", encoding="utf-8"
    )
    # Subtle edge bug: fails on whitespace-only JSON input.
    (repo / "harness" / "demo-skill" / "scripts" / "reader.py").write_text(
        "import json\n"
        "def read_obj(text: str) -> dict:\n"
        "    if not text:\n"
        "        return {}\n"
        "    return json.loads(text)\n",
        encoding="utf-8",
    )
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Test User"],
        ["git", "add", "."],
        ["git", "commit", "-m", "init"],
    ):
        subprocess.run(cmd, cwd=str(repo), check=True, capture_output=True)


def test_pilot6_cross_family_enforcement_repair_and_graduation(
    tmp_path: pathlib.Path,
) -> None:
    """Breaker enforces cross-family, repairs bug, and graduates test."""
    repo = tmp_path / "repo"
    _init_breaker_repo(repo)

    # 1. Strict cross-family MUST reject when only patcher's family exists.
    same_family_roster = [
        {
            "name": "claude-only",
            "backend": "mock",
            "model": "claude-opus",
            "family": "anthropic",
        }
    ]
    with pytest.raises(exceptions.BreakerError):
        verifier_gate.run_adversarial_breaker(
            worktree_path=repo,
            targets=["demo-skill"],
            patcher_family="anthropic",
            roster=same_family_roster,
            strict_cross_family=True,
        )

    # 2. Cross-family breaker (openai vs patcher anthropic) catches subtle edge
    #    bug with executable repro test; repairer fixes in 1 cycle; repro test
    #    graduates to append-only harness/demo-skill/tests/test_reg_breaker_*.py.
    multi_roster = [
        {
            "name": "p-claude",
            "backend": "mock",
            "model": "claude-opus",
            "family": "anthropic",
        },
        {
            "name": "b-codex",
            "backend": "mock",
            "model": "gpt-6.2",
            "family": "openai",
        },
        {
            "name": "b-agy",
            "backend": "mock",
            "model": "gemini-4",
            "family": "google",
        },
    ]
    repro_code = (
        "import pathlib, sys\n"
        f"sys.path.insert(0, {str(repo / 'harness/demo-skill/scripts')!r})\n"
        "import importlib, reader\n"
        "importlib.reload(reader)\n"
        "def test_whitespace_only_json() -> None:\n"
        "    assert reader.read_obj('   \\n  ') == {}\n"
    )
    # Note: execute repro against candidate worktree using relative import path.
    repro_code_portable = (
        "import importlib, pathlib, sys\n"
        "p = pathlib.Path.cwd() / 'harness/demo-skill/scripts'\n"
        "sys.path.insert(0, str(p))\n"
        "import reader\n"
        "importlib.reload(reader)\n"
        "def test_whitespace_only_json() -> None:\n"
        "    assert reader.read_obj('   \\n  ') == {}\n"
    )
    _ = repro_code

    def _repair(_finding: dict, _cycle: int) -> dict[str, str]:
        return {
            "harness/demo-skill/scripts/reader.py": (
                "import json\n"
                "def read_obj(text: str) -> dict:\n"
                "    if not text.strip():\n"
                "        return {}\n"
                "    return json.loads(text)\n"
            )
        }

    report = verifier_gate.run_adversarial_breaker(
        worktree_path=repo,
        targets=["demo-skill"],
        patcher_family="anthropic",
        roster=multi_roster,
        breaker_responses=[
            {
                "verdict": "BLOCK",
                "summary": "Whitespace-only string crashes read_obj.",
                "repro_test_code": repro_code_portable,
            },
            {"verdict": "PASS", "summary": "Repair resolves edge case."},
        ],
        repair_callback=_repair,
        repo_root=repo,
    )
    assert report.status == "REPAIRED"
    assert report.cross_family_enforced is True
    assert report.breaker_family != "anthropic"
    assert report.repair_cycles == 1
    assert len(report.graduated_tests) == 1
    assert report.graduated_tests[0].startswith(
        "harness/demo-skill/tests/test_reg_breaker_"
    )
    assert (repo / report.graduated_tests[0]).is_file()

    # 3. Disputed false-positive control: 2nd cross-family model says PASS ->
    #    escalates to Mode A human adjudication ("DISPUTED").
    disputed_report = verifier_gate.run_adversarial_breaker(
        worktree_path=repo,
        targets=["demo-skill"],
        patcher_family="anthropic",
        roster=multi_roster,
        breaker_responses=[
            {
                "verdict": "BLOCK",
                "summary": "Debatable contract interpretation",
                "contract_proof": (
                    "harness/demo-skill/scripts/reader.py:3 contract note"
                ),
            },
            {"verdict": "PASS", "summary": "Clean false-positive control."},
        ],
        disputed=True,
        repo_root=repo,
    )
    assert disputed_report.status == "DISPUTED"
    assert disputed_report.adjudication is not None
    assert disputed_report.adjudication["mode"] == "mode_a_human_adjudication"


def test_shared_llm_import_zero_deep_review_coupling_and_cli_wrapper(
    tmp_path: pathlib.Path,
) -> None:
    """Verifies shared.llm_backends import, 14 tools, & harness_update.py CLI."""
    # Direct import of shared.llm_backends; zero deep_review_engine coupling
    # verified in a fresh subprocess so earlier test suites cannot pollute it.
    shared = llm_adapter.load_shared_llm_backends()
    assert hasattr(shared, "EnsembleRouter")
    assert hasattr(shared, "AuthCircuitBreaker")
    isolation_code = (
        f"import sys; sys.path.insert(0, {str(_MCP_DIR)!r}); "
        "from harness_update_engine import llm_adapter; "
        "llm_adapter.load_shared_llm_backends(); "
        "assert 'deep_review_engine' not in sys.modules"
    )
    iso = subprocess.run(
        [sys.executable, "-c", isolation_code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert iso.returncode == 0, f"stderr={iso.stderr}"
    assert len(api.TOOLS) == 14

    maint = tmp_path / "maint"
    ws = tmp_path / "user_project"
    ws.mkdir()
    ctx_file = tmp_path / "notes.md"
    ctx_file.write_text(
        "harness/cite-check/mcp/server.py TypeError on malformed BibTeX entry\n",
        encoding="utf-8",
    )

    def _run_cli(*cli_args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(_SCRIPT), "--home", str(maint), *cli_args],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"stderr={proc.stderr} stdout={proc.stdout}"
        )
        return json.loads(proc.stdout)

    init_out = _run_cli("init", "--workspace", str(ws), "--name", "my-proj")
    assert init_out["ok"] is True

    log_out = _run_cli(
        "log",
        "--target",
        "cite-check",
        "--summary",
        "Traceback in harness/cite-check/mcp/server.py",
        "--severity",
        "error",
    )
    assert log_out["ok"] is True

    status_out = _run_cli("status", "--json")
    assert status_out["workspaces_count"] == 1
    assert status_out["recorded_signals"] == 1

    upd_out = _run_cli(
        "update",
        "--skill",
        "cite-check",
        "--context-file",
        str(ctx_file),
        "--context-text",
        "Check cite-check server.py crash",
        "--dry-run",
        "--no-transcripts",
        "--no-git-log",
        "--json",
    )
    assert upd_out["ok"] is True
    assert upd_out["proposal"]["ok"] is True
    prop_id = upd_out["proposal"]["proposal_id"]

    ruling_out = _run_cli(
        "ruling",
        "--proposal-id",
        prop_id,
        "--decision",
        "hold",
        "--note",
        "reviewing in Mode A",
        "--json",
    )
    assert ruling_out["ok"] is True
    assert ruling_out["ruling"]["ruling"] == "hold"
