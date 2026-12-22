"""Offline Pilot 3 (coupled groups) and Pilot 4 (line budgets) tests."""

from __future__ import annotations

import pathlib
import sys

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from harness_update_engine import config  # noqa: E402
from harness_update_engine import diagnose  # noqa: E402
from harness_update_engine import models  # noqa: E402
from harness_update_engine import patcher  # noqa: E402
from harness_update_engine import verifier_gate  # noqa: E402


def test_pilot3_coupled_group_single_packet_ownership_and_confounded_reflector(
    tmp_path: pathlib.Path,
) -> None:
    """--group emits one shared packet, catches dupes, reflects confounded."""
    maint = tmp_path / "maint"
    sigs = [
        models.SignalRecord(
            signal_id="sig-g1",
            timestamp="2026-12-16T00:00:00Z",
            source="user_context",
            harness="manual",
            workspace="",
            target_type="skill",
            target="co-writer",
            attribution_rule="user_override",
            severity="feedback",
            summary="co-writer missed register_claims handoff to cite-check",
            evidence="workflow gap between co-writer and cite-check",
            flags=["user_supplied"],
        ),
        models.SignalRecord(
            signal_id="sig-g2",
            timestamp="2026-12-16T00:00:00Z",
            source="user_context",
            harness="manual",
            workspace="",
            target_type="skill",
            target="cite-check",
            attribution_rule="user_override",
            severity="feedback",
            summary="cite-check expects register_claims from co-writer",
            evidence="cross-skill alignment needed",
            flags=["user_supplied"],
        ),
    ]
    diag = diagnose.diagnose_signals(
        sigs,
        target_mode="group",
        targets=["co-writer", "cite-check"],
        home=maint,
    )
    assert diag["diagnosis_count"] == 1
    assert diag["diagnoses"][0]["patch_mode"] == "Group"
    assert sorted(diag["diagnoses"][0]["targets"]) == [
        "cite-check",
        "co-writer",
    ]

    pkts = diagnose.build_update_packets(diag["diagnoses"], target_mode="group")
    assert len(pkts) == 1
    assert pkts[0].stage == "patch_group"
    assert "single-owner placement" in pkts[0].system_prompt.lower()

    # Duplicate rule detector flags overlapping rules in sibling SKILL.md.
    dup_diff = (
        "+++ b/harness/code-style/SKILL.md\n"
        "+Always sync notebooks with jupytext --sync before ruff.\n"
        "+++ b/harness/jupytext/SKILL.md\n"
        "+Always sync notebooks with jupytext --sync before ruff.\n"
    )
    ownership = patcher.check_coupled_group_ownership(
        ["harness/code-style/SKILL.md", "harness/jupytext/SKILL.md"],
        dup_diff,
        targets=["code-style", "jupytext"],
    )
    assert ownership["ok"] is False
    assert len(ownership["duplicated_lines"]) == 1

    # Experience Reflector emits "confounded" for simultaneous edits.
    refl = verifier_gate.reflect_experience(
        targets=["co-writer", "cite-check"],
        before_error_rate=0.40,
        after_error_rate=0.10,
        isolated_probe=False,
        observations=10,
        home=maint,
    )
    assert refl["verdict"] == "confounded"
    assert refl["per_target_verdicts"] == {
        "cite-check": "confounded",
        "co-writer": "confounded",
    }

    # Single-skill improvement emits "helped"; no observations emits "NO_ENTRY".
    helped = verifier_gate.reflect_experience(
        targets=["cite-check"],
        before_error_rate=0.30,
        after_error_rate=0.10,
        observations=10,
    )
    assert helped["verdict"] == "helped"
    no_entry = verifier_gate.reflect_experience(
        targets=["cite-check"], observations=0
    )
    assert no_entry["verdict"] == "NO_ENTRY"


def test_pilot4_grandfathered_skill_and_reference_line_budgets(
    tmp_path: pathlib.Path,
) -> None:
    """Enforces grandfathered SKILL.md and references/ line budgets."""
    # New skill exceeding 350 lines fails.
    new_skill = tmp_path / "harness" / "new-skill"
    new_skill.mkdir(parents=True)
    (new_skill / "SKILL.md").write_text("line\n" * 360, encoding="utf-8")
    res_new_fail = config.check_line_budgets(new_skill, skill_md_before=0)
    assert res_new_fail.ok is False
    assert res_new_fail.skill_md_limit == 350

    # New skill at 340 lines passes.
    (new_skill / "SKILL.md").write_text("line\n" * 340, encoding="utf-8")
    res_new_ok = config.check_line_budgets(new_skill, skill_md_before=0)
    assert res_new_ok.ok is True

    # Grandfathered 437-line skill: 437 passes, 438 fails (non-increasing).
    legacy_skill = tmp_path / "harness" / "plot-style"
    legacy_skill.mkdir(parents=True)
    (legacy_skill / "SKILL.md").write_text("line\n" * 437, encoding="utf-8")
    assert (
        config.check_line_budgets(legacy_skill, skill_md_before=437).ok is True
    )

    (legacy_skill / "SKILL.md").write_text("line\n" * 438, encoding="utf-8")
    res_legacy_fail = config.check_line_budgets(
        legacy_skill, skill_md_before=437
    )
    assert res_legacy_fail.ok is False
    assert res_legacy_fail.skill_md_limit == 437

    # references/ > 400 lines per file fails; > 2,000 total lines fails.
    refs_dir = new_skill / "references"
    refs_dir.mkdir()
    (refs_dir / "too_long.md").write_text("ref\n" * 405, encoding="utf-8")
    res_ref_file = config.check_line_budgets(new_skill, skill_md_before=340)
    assert res_ref_file.ok is False

    (refs_dir / "too_long.md").unlink()
    for idx in range(6):
        (refs_dir / f"part_{idx}.md").write_text(
            "ref\n" * 350, encoding="utf-8"
        )
    res_ref_total = config.check_line_budgets(new_skill, skill_md_before=340)
    assert res_ref_total.ok is False
    assert res_ref_total.reference_total_lines == 2100


def test_tier2_all_history_regression_pool_and_tier3_telemetry(
    tmp_path: pathlib.Path,
) -> None:
    """Tier 2 replays all-history pool + k=1 probes; Tier 3 logs metrics."""
    maint = tmp_path / "maint"
    wt = tmp_path / "wt"
    (wt / "harness" / "cite-check").mkdir(parents=True)
    (wt / "harness" / "cite-check" / "SKILL.md").write_text(
        "# cite-check\nUse register_claims and verify DOIs.\n",
        encoding="utf-8",
    )
    verifier_gate.append_regression_pool_case(
        {
            "case_id": "hist-1",
            "target": "cite-check",
            "file": "harness/cite-check/SKILL.md",
            "must_contain": "register_claims",
        },
        home=maint,
    )
    verifier_gate.append_regression_pool_case(
        {
            "case_id": "hist-2",
            "target": "cite-check",
            "file": "harness/cite-check/SKILL.md",
            "must_contain": "verify DOIs",
        },
        home=maint,
    )
    t2 = verifier_gate.run_tier2_regression_replay(
        worktree_path=wt,
        targets=["cite-check"],
        k_probes=[
            {"probe_id": "p1", "base_score": 0.7, "candidate_score": 0.9}
        ],
        home=maint,
    )
    assert t2["ok"] is True
    assert t2["history_mode"] == "all_history"
    assert t2["pool_cases_total"] == 2
    assert t2["pool_passed"] == 2

    ev = verifier_gate.record_observational_telemetry(
        skill="cite-check", event_type="use", session_id="s1", home=maint
    )
    assert ev["event_type"] == "use"
