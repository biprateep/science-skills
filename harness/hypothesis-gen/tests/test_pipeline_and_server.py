"""End-to-end offline pipeline tests (B0..B3-ensemble) and CLI/MCP checks."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

_MCP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

from hypothesis_engine import api  # noqa: E402
from hypothesis_engine import persistence  # noqa: E402


def test_full_b3_ensemble_offline_pipeline_and_non_destructive_lineage(
    tmp_path: pathlib.Path,
) -> None:
    """Runs B0->B1->B2->B3-ensemble offline with multi-family mock roster."""
    run_dir = str(tmp_path / "b3_ensemble_run")
    data_csv = tmp_path / "obs.csv"
    data_csv.write_text(
        "redshift,sfr,metallicity\n"
        "0.5,1.2,8.7\n"
        "1.0,2.5,8.4\n"
        "1.5,3.8,8.1\n"
        "2.0,5.0,7.8\n",
        encoding="utf-8",
    )

    roster = [
        {
            "name": "claude-mock",
            "backend": "mock",
            "model": "claude-sonnet-4",
            "family": "anthropic",
            "tier": "frontier",
            "weight": 1.0,
        },
        {
            "name": "codex-mock",
            "backend": "mock",
            "model": "gpt-5-codex",
            "family": "openai",
            "tier": "frontier",
            "weight": 1.0,
        },
        {
            "name": "agy-mock",
            "backend": "mock",
            "model": "gemini-2.5-pro",
            "family": "google",
            "tier": "fast",
            "weight": 1.0,
        },
    ]

    # 1. Configure run (dry_run preview first, then persist).
    preview = api.configure_hypothesis_run(
        run_dir=run_dir,
        research_goal="Explain high-redshift metallicity turnover in star-forming galaxies.",
        mode="standard",
        execution_mode="hybrid",
        domain_adapter="astro_physics",
        dataset_paths=[str(data_csv)],
        cutoff_date="2025-12-31",
        backend_roster=roster,
        dry_run=True,
    )
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert preview["cost_estimate"]["side_swap_enabled"] is True

    cfg = api.configure_hypothesis_run(
        run_dir=run_dir,
        research_goal="Explain high-redshift metallicity turnover in star-forming galaxies.",
        mode="standard",
        execution_mode="hybrid",
        domain_adapter="astro_physics",
        dataset_paths=[str(data_csv)],
        cutoff_date="2025-12-31",
        backend_roster=roster,
        min_family_floor=0.2,
        max_rounds=2,
    )
    assert cfg["ok"] is True
    assert pathlib.Path(cfg["plan_config_path"]).is_file()

    # 2. B1: Grounding with verified mock papers + CSV EDA.
    ground = api.run_literature_grounding(
        run_dir=run_dir,
        offline=True,
        verify_citations=False,
        mock_papers=[
            {
                "identifier": "arXiv:2401.11111",
                "title": "JWST Metallicity Gradients at z>2",
                "authors": ["A. Astronomer"],
                "year": 2024,
                "publication_date": "2024-01-20",
                "venue": "ApJ",
                "verified_via_cite_check": True,
            },
            {
                "identifier": "arXiv:2402.22222",
                "title": "Unverified Hallucinated Preprint",
                "year": 2024,
                "publication_date": "2024-02-10",
                "verified_via_cite_check": False,
            },
        ],
    )
    assert ground["ok"] is True
    assert len(ground["verified_citations"]) == 1
    assert len(ground["data_summary"]) == 1
    assert ground["data_summary"][0]["rows_scanned"] == 4

    # 3. Generation stage across heterogeneous families + unverified cite strip.
    prep_gen = api.prepare_stage_packets(
        run_dir=run_dir, stage="generation", round_index=1, max_packets=4
    )
    assert prep_gen["ok"] is True
    assert prep_gen["packet_count"] == 4

    gen_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="generation", round_index=1
    )
    assert gen_res["ok"] is True
    assert gen_res["completed"] == 4
    assert gen_res["recorded_summary"]["recorded_count"] == 4

    # Inject one canary card + one unverified citation to verify hard guards.
    canary_rec = api.record_stage_outputs(
        run_dir=run_dir,
        stage="generation",
        round_index=1,
        source="mock",
        outputs=[
            {
                "title": "Already-published canary hypothesis",
                "statement": "Restates existing JWST baseline verbatim.",
                "generator_family": "anthropic",
                "citations": [
                    {
                        "identifier": "arXiv:2401.11111",
                        "title": "JWST Metallicity Gradients at z>2",
                        "verified_via_cite_check": False,
                    },
                    {
                        "identifier": "arXiv:9999.99999",
                        "title": "Fabricated Citation",
                        "verified_via_cite_check": False,
                    },
                ],
            }
        ],
    )
    assert canary_rec["ok"] is True
    # arXiv:2401.11111 promoted via verified corpus; 9999.99999 stripped!
    assert canary_rec["stripped_unverified_citations"] == 1

    # 4. B2: Cross-family Reflection + Canary Rejection.
    ref_prep = api.prepare_stage_packets(
        run_dir=run_dir, stage="reflection", round_index=1
    )
    assert ref_prep["ok"] is True
    ref_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="reflection", round_index=1
    )
    assert ref_res["ok"] is True
    assert any(r["cross_family"] for r in ref_res["results"])

    # Explicitly reject the canary H-005 as already published.
    canary_ref = api.record_stage_outputs(
        run_dir=run_dir,
        stage="reflection",
        round_index=1,
        source="codex",
        outputs=[
            {
                "hypothesis_id": "H-005",
                "tier": "full_literature_review",
                "verdict": "REJECT",
                "already_published_flag": True,
                "summary": "Canary restates arXiv:2401.11111.",
            }
        ],
    )
    assert canary_ref["ok"] is True
    mem_after_ref = persistence.load_context_memory(run_dir)
    assert mem_after_ref["hypotheses"]["H-005"]["status"] == "CANARY_REJECTED"

    # 5. Proximity Graph & Side-Swapped Match Scheduling + BT MLE.
    prox = api.compute_proximity_graph(run_dir=run_dir)
    assert prox["ok"] is True
    assert prox["hypothesis_count"] == 4  # H-005 excluded (CANARY_REJECTED)

    sched = api.schedule_matches(
        run_dir=run_dir, round_index=1, max_pairs=4, enforce_side_swap=True
    )
    assert sched["ok"] is True
    assert sched["match_count"] == sched["pair_count"] * 2

    rank_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="ranking", round_index=1
    )
    assert rank_res["ok"] is True
    assert rank_res["completed"] == sched["match_count"]

    bt = api.fit_bradley_terry(run_dir=run_dir, n_bootstrap=50, seed=42)
    assert bt["ok"] is True
    assert bt["converged"] is True
    assert len(bt["rankings"]) == 4

    # 6. B3: Meta-Review + Supervisor + Non-Destructive Evolution.
    meta_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="meta_review", round_index=1
    )
    assert meta_res["ok"] is True

    sup = api.supervisor_step(run_dir=run_dir, round_index=1)
    assert sup["ok"] is True
    assert sup["recommended_action"] == "continue_evolution"
    fam_weights = sup["next_allocation"]["family_weights"]
    assert all(w >= 0.2 for w in fam_weights.values())

    evo_prep = api.prepare_stage_packets(
        run_dir=run_dir,
        stage="evolution",
        round_index=2,
        operators=["grounding_enhancement", "combination"],
        max_packets=2,
    )
    assert evo_prep["ok"] is True
    evo_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="evolution", round_index=2
    )
    assert evo_res["ok"] is True
    assert evo_res["completed"] == 2

    # Verify non-destructive lineage: original H-001..H-004 still exist AND
    # evolved children H-006, H-007 carry non-empty parent_ids!
    mem_final = persistence.load_context_memory(run_dir)
    for orig_id in ("H-001", "H-002", "H-003", "H-004"):
        assert orig_id in mem_final["hypotheses"]
    evolved_cards = [
        h
        for h in mem_final["hypotheses"].values()
        if h.get("generation_mode") == "evolution"
    ]
    assert len(evolved_cards) == 2
    assert all(len(c["parent_ids"]) >= 1 for c in evolved_cards)

    # 7. Contrastive Experiments, Research Overview, and co-scientist Handoff.
    con_res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="contrastive_experiments", round_index=2
    )
    assert con_res["ok"] is True

    overview = api.synthesize_research_overview(run_dir=run_dir, top_k=5)
    assert overview["ok"] is True
    assert pathlib.Path(overview["overview_md_path"]).is_file()
    assert pathlib.Path(overview["overview_json_path"]).is_file()

    handoff = api.export_co_scientist_handoff(run_dir=run_dir, top_k=5)
    assert handoff["ok"] is True
    assert handoff["schema_version"] == "1.0.0"
    h_doc = handoff["handoff"]
    assert h_doc["producer"] == "hypothesis-gen"
    assert h_doc["ranking_method"] == "bradley_terry_mle_side_swapped"
    assert isinstance(h_doc["co_scientist_import_notes"], str)
    assert h_doc["co_scientist_import_notes"]
    assert len(h_doc["lineage_edges"]) >= 2
    assert all(
        c["verified_via_cite_check"] is True
        for c in h_doc["verified_bibliography"]
    )


def test_host_native_mode_and_server_cli(tmp_path: pathlib.Path) -> None:
    """host_native mode returns packets for host execution; CLI works offline."""
    run_dir = str(tmp_path / "host_native_run")
    cfg = api.configure_hypothesis_run(
        run_dir=run_dir,
        research_goal="Test host-native mode.",
        mode="fast",
        execution_mode="host_native",
    )
    assert cfg["ok"] is True
    res = api.run_hypothesis_stage(
        run_dir=run_dir, stage="generation", round_index=1
    )
    assert res["ok"] is True
    assert res["execution_mode"] == "host_native"
    assert len(res["packets"]) >= 1

    # CLI smoke checks via subprocess.
    server_py = str(_MCP_ROOT / "server.py")
    ping_proc = subprocess.run(
        [sys.executable, server_py, "call", "ping", "{}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ping_proc.returncode == 0
    ping_json = json.loads(ping_proc.stdout)
    assert ping_json["ok"] is True
    assert ping_json["server"] == "hypothesis-gen"
    assert len(ping_json["tools"]) == 13

    bad_proc = subprocess.run(
        [sys.executable, server_py, "call", "does_not_exist", "{}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_proc.returncode == 1


def test_ablation_b0_b1_b2_and_setup_dry_run(tmp_path: pathlib.Path) -> None:
    """Verifies B0, B1, and B2 offline configurations plus setup --dry-run."""
    # B0: single-shot fast generation only.
    b0_dir = str(tmp_path / "b0")
    assert api.configure_hypothesis_run(
        run_dir=b0_dir, research_goal="B0 goal", mode="fast", max_rounds=1
    )["ok"]
    assert api.prepare_stage_packets(
        run_dir=b0_dir, stage="generation", max_packets=1
    )["ok"]
    b0_gen = api.run_hypothesis_stage(
        run_dir=b0_dir, stage="generation", backend="mock"
    )
    assert b0_gen["ok"] is True
    assert b0_gen["completed"] == 1
    assert api.synthesize_research_overview(run_dir=b0_dir, top_k=1)["ok"]

    # B1: grounding + multi-mode generation.
    b1_dir = str(tmp_path / "b1")
    assert api.configure_hypothesis_run(
        run_dir=b1_dir, research_goal="B1 goal", mode="fast", max_rounds=1
    )["ok"]
    assert api.run_literature_grounding(
        run_dir=b1_dir, offline=True, verify_citations=False, mock_papers=[]
    )["ok"]
    assert api.prepare_stage_packets(
        run_dir=b1_dir, stage="generation", max_packets=3
    )["ok"]
    assert api.run_hypothesis_stage(
        run_dir=b1_dir, stage="generation", backend="mock"
    )["completed"] == 3

    # B2: + reflection + proximity + side-swapped Bradley-Terry tournament.
    assert api.run_hypothesis_stage(
        run_dir=b1_dir, stage="reflection", backend="mock"
    )["ok"]
    assert api.compute_proximity_graph(run_dir=b1_dir)["ok"]
    sched = api.schedule_matches(
        run_dir=b1_dir, round_index=1, max_pairs=2, enforce_side_swap=True
    )
    assert sched["ok"] is True
    assert api.run_hypothesis_stage(
        run_dir=b1_dir, stage="ranking", backend="mock"
    )["completed"] == sched["match_count"]
    bt = api.fit_bradley_terry(run_dir=b1_dir, n_bootstrap=20)
    assert bt["ok"] is True
    assert bt["converged"] is True

    # setup_mcp.sh --dry-run exits cleanly without touching host configs.
    setup_sh = str(_MCP_ROOT / "setup_mcp.sh")
    dry_proc = subprocess.run(
        ["bash", setup_sh, "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_proc.returncode == 0
    assert "Dry run" in dry_proc.stdout

