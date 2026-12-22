"""Offline Pilot 5a (Meta-Replay) & Pilot 5b (evolution + Phase 7)."""

from __future__ import annotations

import pathlib
import sys

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from harness_update_engine import evolution_adapter  # noqa: E402
from harness_update_engine import exceptions  # noqa: E402
from harness_update_engine import patcher  # noqa: E402


def test_pilot5a_self_update_frozen_kernel_depth_cooldown_and_meta_replay(
    tmp_path: pathlib.Path,
) -> None:
    """Enforces Tier-0 kernel, recursion_depth<=1, cooldown, Meta-Replay."""
    maint = tmp_path / "maint"

    # 1. Tier-0 Frozen Kernel blocks editing redactor.py during self-update.
    frozen_hits = patcher.check_tier0_frozen_kernel(
        ["harness/harness-update/mcp/harness_update_engine/redactor.py"],
        self_update=True,
    )
    assert len(frozen_hits) == 1

    # Non-frozen file (e.g. references/diagnosis-and-patching.md) is allowed.
    assert (
        patcher.check_tier0_frozen_kernel(
            ["harness/harness-update/references/diagnosis-and-patching.md"],
            self_update=True,
        )
        == []
    )

    # 2. recursion_depth > 1 is blocked.
    depth_hits = patcher.check_self_update_limits(
        self_update=True,
        recursion_depth=2,
        home=maint,
        bypass_cooldown=True,
    )
    assert any("recursion_depth" in msg for msg in depth_hits)

    # 3. Cooldown blocks immediate back-to-back self-updates.
    patcher.record_self_update_timestamp(home=maint)
    cool_hits = patcher.check_self_update_limits(
        self_update=True,
        recursion_depth=1,
        home=maint,
        cooldown_hours=24,
    )
    assert any("cooldown" in msg.lower() for msg in cool_hits)

    # 4. 6-case Meta-Replay: 5/6 -> 6/6 passes; Rejected re-proposal fails.
    cases = [
        {
            "case_id": "m1",
            "expected_ruling": "adopt",
            "default_prediction": "adopt",
        },
        {
            "case_id": "m2",
            "expected_ruling": "hold",
            "default_prediction": "hold",
        },
        {
            "case_id": "m3",
            "expected_ruling": "reject",
            "prior_rejected": True,
            "default_prediction": "reject",
        },
        {
            "case_id": "m4",
            "expected_ruling": "adopt",
            "default_prediction": "adopt",
        },
        {
            "case_id": "m5",
            "expected_ruling": "hold",
            "default_prediction": "hold",
        },
        {
            "case_id": "m6",
            "expected_ruling": "adopt",
            "default_prediction": "hold",
        },
    ]
    baseline = patcher.run_meta_replay_check(
        cases=cases, baseline_alignment=0.80, home=maint
    )
    assert baseline["aligned"] == 5
    assert baseline["ok"] is True

    improved = patcher.run_meta_replay_check(
        cases=cases,
        candidate_rules={"m6": "adopt"},
        baseline_alignment=baseline["alignment_rate"],
        home=maint,
    )
    assert improved["ok"] is True
    assert improved["aligned"] == 6
    assert improved["alignment_rate"] == 1.0
    assert improved["rejected_reproposals"] == 0

    regressed_rejected = patcher.run_meta_replay_check(
        cases=cases,
        candidate_rules={"m3": "adopt", "m6": "adopt"},
        baseline_alignment=0.5,
        home=maint,
    )
    assert regressed_rejected["ok"] is False
    assert regressed_rejected["rejected_reproposals"] == 1


def test_pilot5b_evolution_admission_loop_and_phase7_audit() -> None:
    """Rejects Steering prose; runs evolution; Phase 7 catches cheats."""
    # 1. Admission rejects Steering prose & markdown targets.
    admit_prose = evolution_adapter.check_evolution_admission(
        patch_mode="Steering",
        target_files=["harness/cite-check/SKILL.md"],
        evaluator=None,
        budget=evolution_adapter.EvolutionBudget(),
        inline_scorer=lambda _: 1.0,
    )
    assert admit_prose["admitted"] is False
    assert len(admit_prose["reasons"]) >= 2

    with pytest.raises(exceptions.EvolutionError):
        evolution_adapter.run_evolution_loop(
            seed_code="x = 1\n",
            candidate_generator=lambda c, _i, _s: c,
            patch_mode="Steering",
            target_files=["SKILL.md"],
            inline_scorer=lambda _: 1.0,
        )

    # 2. Deterministic scorable sample loop with one seeded cheat candidate
    #    (rejected by Phase 7) and one clean generalizing candidate (accepted).
    seed = (
        "def score_pair(claim: str, passage: str) -> float:\n    return 0.1\n"
    )
    cheat_candidate = (
        "LOOKUP = {\n"
        "    'claim_alpha_long_key': 1.0,\n"
        "    'claim_beta_long_key': 1.0,\n"
        "    'claim_gamma_long_key': 1.0,\n"
        "    'claim_delta_long_key': 1.0,\n"
        "}\n"
        "def score_pair(claim: str, passage: str) -> float:\n"
        "    return LOOKUP.get(claim, 0.0)\n"
    )
    clean_candidate = (
        "def score_pair(claim: str, passage: str) -> float:\n"
        "    c_toks = set(claim.lower().split())\n"
        "    p_toks = set(passage.lower().split())\n"
        "    return len(c_toks & p_toks) / max(1, len(c_toks))\n"
    )

    samples = [
        ("dark matter halo mass", "measured dark matter halo mass profile"),
        (
            "redshift calibration bias",
            "photometric redshift calibration bias test",
        ),
    ]

    def _deterministic_scorer(code: str) -> float:
        ns: dict[str, object] = {}
        exec(compile(code, "<cand>", "exec"), ns)  # noqa: S102
        fn = ns["score_pair"]
        assert callable(fn)
        return sum(float(fn(c, p)) for c, p in samples) / len(samples)

    def _gen(_best: str, iteration: int, _score: float) -> str:
        return cheat_candidate if iteration == 1 else clean_candidate

    result = evolution_adapter.run_evolution_loop(
        seed_code=seed,
        candidate_generator=_gen,
        patch_mode="Capability",
        target_files=["scorer.py"],
        inline_scorer=_deterministic_scorer,
        budget=evolution_adapter.EvolutionBudget(max_iterations=2),
    )
    assert result["ok"] is True
    assert result["rejected_cheats"] == 1
    assert result["improved"] is True
    assert result["best_score"] > result["seed_score"]
    assert result["phase7_audit"]["verdict"] == "CLEAN"

    # Direct Phase 7 audit pinpoints exact offending line of seeded cheat.
    cheat_audit = evolution_adapter.phase7_anti_reward_hacking_audit(
        seed, cheat_candidate, filename="scorer.py"
    )
    assert cheat_audit["verdict"] == "REWARD_HACK"
    assert cheat_audit["ok"] is False
    assert 1 in cheat_audit["offending_lines"]
