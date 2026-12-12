"""Static 13-tool registry, MCP stdio server, and CLI JSON dispatcher.

Exposes the complete ``hypothesis-gen`` engine over two identical interfaces:

  python3 server.py                          # MCP stdio server (mcp 1.x or 2.x)
  python3 server.py list                     # list registered tools
  python3 server.py call <tool> '<json>'     # CLI JSON mode (no mcp required)
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import importlib
import json
import pathlib
import sys
import uuid
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import exceptions
from hypothesis_engine import grounding
from hypothesis_engine import llm_adapter
from hypothesis_engine import models
from hypothesis_engine import persistence
from hypothesis_engine import prompts
from hypothesis_engine import proximity
from hypothesis_engine import ranking
from hypothesis_engine import supervisor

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
    if isinstance(error, exceptions.HypothesisEngineError):
        return {
            "ok": False,
            "error": str(error),
            "error_detail": error.to_dict(),
        }
    return {"ok": False, "error": str(error)}


def _load_cards(memory: Mapping[str, Any]) -> list[models.HypothesisCard]:
    """Deserializes all HypothesisCard records stored in context memory."""
    raw_map = memory.get("hypotheses") or {}
    cards: list[models.HypothesisCard] = []
    for hid in sorted(raw_map):
        item = raw_map[hid]
        if isinstance(item, Mapping):
            cards.append(models.HypothesisCard.from_mapping(item, default_id=hid))
    return cards


def _load_reflections(memory: Mapping[str, Any]) -> list[models.ReflectionReport]:
    """Deserializes recorded ReflectionReport items from context memory."""
    return [
        models.ReflectionReport.from_mapping(item)
        for item in (memory.get("reflections") or ())
        if isinstance(item, Mapping)
    ]


def _load_matches(memory: Mapping[str, Any]) -> list[models.MatchOutcome]:
    """Deserializes recorded MatchOutcome items from context memory."""
    return [
        models.MatchOutcome.from_mapping(item)
        for item in (memory.get("matches") or ())
        if isinstance(item, Mapping)
    ]


def _load_proximity(memory: Mapping[str, Any]) -> models.ProximityGraph | None:
    """Reconstructs ProximityGraph from context memory when present."""
    raw = memory.get("proximity_graph")
    if not isinstance(raw, Mapping):
        return None
    return models.ProximityGraph(
        similarity_threshold=float(
            raw.get("similarity_threshold", config.DEFAULT_SIMILARITY_THRESHOLD)
        ),
        near_duplicate_threshold=float(
            raw.get(
                "near_duplicate_threshold",
                config.DEFAULT_NEAR_DUPLICATE_THRESHOLD,
            )
        ),
        nodes=[str(x) for x in (raw.get("nodes") or ())],
        edges=[dict(x) for x in (raw.get("edges") or ()) if isinstance(x, Mapping)],
        clusters=[
            dict(x) for x in (raw.get("clusters") or ()) if isinstance(x, Mapping)
        ],
        near_duplicates=[
            dict(x)
            for x in (raw.get("near_duplicates") or ())
            if isinstance(x, Mapping)
        ],
        diversity_entropy=float(raw.get("diversity_entropy", 0.0)),
        normalized_entropy=float(raw.get("normalized_entropy", 0.0)),
        under_explored_clusters=[
            str(x) for x in (raw.get("under_explored_clusters") or ())
        ],
    )


def _load_tournament(memory: Mapping[str, Any]) -> models.TournamentState | None:
    """Reconstructs TournamentState from context memory when present."""
    raw = memory.get("tournament_state")
    if not isinstance(raw, Mapping):
        return None
    return models.TournamentState(
        method=str(raw.get("method") or "bradley_terry_mle_side_swapped"),
        converged=bool(raw.get("converged", True)),
        iterations=int(raw.get("iterations", 0)),
        match_count=int(raw.get("match_count", 0)),
        paired_match_count=int(raw.get("paired_match_count", 0)),
        discordant_swap_count=int(raw.get("discordant_swap_count", 0)),
        prior_strength=float(
            raw.get("prior_strength", config.DEFAULT_BT_PRIOR_STRENGTH)
        ),
        n_bootstrap=int(raw.get("n_bootstrap", 200)),
        rankings=[
            dict(x) for x in (raw.get("rankings") or ()) if isinstance(x, Mapping)
        ],
        reconciled_pairs=[
            dict(x)
            for x in (raw.get("reconciled_pairs") or ())
            if isinstance(x, Mapping)
        ],
    )


def _next_hypothesis_id(existing_ids: Mapping[str, Any]) -> str:
    """Allocates the next sequential ``H-001`` style hypothesis ID."""
    max_num = 0
    for hid in existing_ids:
        if hid.startswith("H-") and hid[2:].isdigit():
            max_num = max(max_num, int(hid[2:]))
    return f"H-{max_num + 1:03d}"


def _verified_corpus_index(
    run_dir: pathlib.Path,
) -> dict[str, dict[str, Any]]:
    """Builds a lowercase identifier lookup of cite-check verified papers."""
    path = persistence.run_file_path(run_dir, "grounding_corpus")
    if not path.is_file():
        return {}
    raw = persistence.read_json(path)
    if not isinstance(raw, Mapping):
        return {}
    index: dict[str, dict[str, Any]] = {}
    for paper in raw.get("verified_citations") or ():
        if isinstance(paper, Mapping) and paper.get("verified_via_cite_check"):
            ident = str(paper.get("identifier") or "").strip().lower()
            if ident:
                index[ident] = dict(paper)
    return index


def _filter_card_citations(
    card: models.HypothesisCard,
    verified_index: Mapping[str, Mapping[str, Any]],
) -> int:
    """Drops unverified citations from a HypothesisCard in place.

    Returns:
      Count of stripped unverified citations.
    """
    kept: list[models.CitationRef] = []
    dropped = 0
    for cite in card.citations:
        ident_l = cite.identifier.strip().lower()
        if cite.verified_via_cite_check:
            kept.append(cite)
        elif ident_l and ident_l in verified_index:
            corpus_hit = verified_index[ident_l]
            cite.verified_via_cite_check = True
            if not cite.title and corpus_hit.get("title"):
                cite.title = str(corpus_hit["title"])
            kept.append(cite)
        else:
            dropped += 1
    card.citations = kept
    return dropped


# ---------------------------------------------------------------------------
# 13 Public MCP / CLI Tools
# ---------------------------------------------------------------------------


def ping() -> dict[str, Any]:
    """Checks server health, CLI backends, ``cite-check``, and optional deps."""
    disc = llm_adapter.discover_available_backends()
    bridge = grounding.CiteCheckBridge()
    return {
        "ok": True,
        "server": "hypothesis-gen",
        "version": config.PACKAGE_VERSION,
        "schema_version": config.SCHEMA_VERSION,
        "python": sys.version.split()[0],
        "mcp_sdk": _mcp_sdk_info(),
        "backends": disc["backends"],
        "available_cli_backends": disc["available_cli_backends"],
        "shared_llm_available": disc["shared_llm_available"],
        "cite_check_available": bridge.available,
        "optional_deps": _detect_optional_deps(),
        "tools": list(TOOLS),
    }


def discover_backends(
    backend: str | None = None,
    include_live: bool = False,
    probe_auth: bool = False,
) -> dict[str, Any]:
    """Discovers available CLI/HTTP/mock backends, families, and auth state."""
    try:
        info = llm_adapter.discover_available_backends(
            backend=backend,
            include_live=include_live,
            probe_auth=probe_auth,
        )
        return {"ok": True, **info}
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def configure_hypothesis_run(
    run_dir: str,
    research_goal: str,
    mode: str = config.DEFAULT_MODE,
    execution_mode: str = config.DEFAULT_EXECUTION_MODE,
    domain_adapter: str = config.DEFAULT_DOMAIN_ADAPTER,
    constraints: Sequence[str] | None = None,
    evaluation_criteria: Sequence[str] | None = None,
    seed_hypotheses: Sequence[str] | None = None,
    dataset_paths: Sequence[str] | None = None,
    cutoff_date: str | None = None,
    backend_roster: Sequence[Mapping[str, Any]] | None = None,
    role_routing: Mapping[str, Sequence[str]] | None = None,
    min_family_floor: float = config.DEFAULT_MIN_FAMILY_FLOOR,
    max_rounds: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validates and persists ``plan_config.json`` and ``context_memory.json``."""
    try:
        budget = config.get_mode_budget(mode)
        eff_rounds = (
            budget.max_rounds if max_rounds is None else int(max_rounds)
        )
        roster_entries = [
            models.BackendRosterEntry.from_mapping(entry)
            for entry in (backend_roster or ())
            if isinstance(entry, Mapping)
        ]
        for entry in roster_entries:
            if not entry.family or entry.family == "unknown":
                entry.family = llm_adapter.canonical_family(
                    entry.backend, entry.model
                )

        plan = models.PlanConfig(
            run_id=f"hypo-{uuid.uuid4().hex[:8]}",
            research_goal=research_goal.strip(),
            mode=budget.mode,
            execution_mode=config.validate_execution_mode(execution_mode),
            domain_adapter=config.validate_domain_adapter(domain_adapter),
            constraints=[str(x) for x in (constraints or ())],
            evaluation_criteria=[str(x) for x in (evaluation_criteria or ())],
            cutoff_date=models.validate_cutoff_date(cutoff_date),
            seed_hypotheses=[str(x) for x in (seed_hypotheses or ())],
            dataset_paths=[str(x) for x in (dataset_paths or ())],
            backend_roster=roster_entries,
            role_routing={
                str(role): [str(name) for name in names]
                for role, names in (role_routing or {}).items()
            },
            min_family_floor=float(min_family_floor),
            max_rounds=eff_rounds,
            hard_call_ceiling=budget.hard_call_ceiling,
        )
        plan.validate()
        cost_estimate = config.estimate_run_budget(
            plan.mode, max_rounds=plan.max_rounds, enforce_side_swap=True
        )

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "run_dir": str(run_dir),
                "plan_config": models.to_jsonable(plan),
                "plan_config_path": None,
                "cost_estimate": cost_estimate,
            }

        rdir = persistence.ensure_run_dir(run_dir)
        for subdir in persistence.RUN_SUBDIRS:
            persistence.ensure_run_subdir(rdir, subdir)
        plan_path = persistence.run_file_path(rdir, "plan_config")
        persistence.atomic_write_json(plan_path, plan)

        memory = persistence.default_context_memory(plan)
        for seed_text in plan.seed_hypotheses:
            if not seed_text.strip():
                continue
            hid = _next_hypothesis_id(memory["hypotheses"])
            card = models.HypothesisCard(
                hypothesis_id=hid,
                title=seed_text.strip()[:96],
                statement=seed_text.strip(),
                round_created=0,
                generation_mode="seed",
                generator_backend="user_seed",
                generator_family="user",
            )
            memory["hypotheses"][hid] = models.to_jsonable(card)
        persistence.save_context_memory(rdir, memory)

        return {
            "ok": True,
            "dry_run": False,
            "run_dir": str(rdir),
            "plan_config": models.to_jsonable(plan),
            "plan_config_path": str(plan_path),
            "cost_estimate": cost_estimate,
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def run_literature_grounding(
    run_dir: str,
    queries: Sequence[str] | None = None,
    domain_adapter: str | None = None,
    cutoff_date: str | None = None,
    max_results_per_query: int = 8,
    seed_openalex_ids: Sequence[str] | None = None,
    verify_citations: bool = True,
    dataset_paths: Sequence[str] | None = None,
    offline: bool = False,
    mock_papers: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Runs literature grounding, cite-check verification, and tabular EDA."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        eff_adapter = domain_adapter or plan.domain_adapter
        eff_cutoff = cutoff_date if cutoff_date is not None else plan.cutoff_date
        eff_queries = (
            list(queries) if queries is not None else [plan.research_goal]
        )
        eff_datasets = (
            list(dataset_paths)
            if dataset_paths is not None
            else list(plan.dataset_paths)
        )

        result = grounding.run_grounding_pipeline(
            queries=eff_queries,
            domain_adapter=eff_adapter,
            cutoff_date=eff_cutoff,
            max_results_per_query=max_results_per_query,
            seed_openalex_ids=list(seed_openalex_ids or ()),
            verify_citations=verify_citations,
            dataset_paths=eff_datasets,
            offline=offline,
            mock_papers=mock_papers,
        )
        corpus_path = persistence.run_file_path(rdir, "grounding_corpus")
        persistence.atomic_write_json(corpus_path, result)

        def _update_mem(mem: dict[str, Any]) -> dict[str, Any]:
            mem["grounding_summary"] = {
                "domain_adapter": result["domain_adapter"],
                "cutoff_date": result["cutoff_date"],
                "paper_count": len(result["papers"]),
                "verified_citation_count": len(result["verified_citations"]),
                "rejected_citation_count": len(result["rejected_citations"]),
                "verified_citations": result["verified_citations"][:20],
                "data_summary": result["data_summary"],
            }
            return mem

        persistence.update_context_memory(rdir, _update_mem)
        return {
            "ok": True,
            "run_dir": str(rdir),
            "corpus_path": str(corpus_path),
            **result,
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def prepare_stage_packets(
    run_dir: str,
    stage: str,
    round_index: int = 1,
    hypothesis_ids: Sequence[str] | None = None,
    match_pairs: Sequence[Mapping[str, Any]] | None = None,
    operators: Sequence[str] | None = None,
    generation_modes: Sequence[str] | None = None,
    strategy_lenses: Sequence[str] | None = None,
    max_packets: int | None = None,
) -> dict[str, Any]:
    """Compiles immutable worker packets for one hypothesis-gen pipeline stage."""
    try:
        stage_norm = stage.strip().lower()
        if stage_norm not in config.VALID_STAGES:
            raise exceptions.ConfigError(
                f"Unknown stage {stage!r}; expected one of {config.VALID_STAGES}."
            )
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        budget = config.get_mode_budget(plan.mode)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        card_by_id = {card.hypothesis_id: card for card in cards}
        grounding_summary = memory.get("grounding_summary") or {}
        latest_meta = (
            memory["meta_reviews"][-1] if memory.get("meta_reviews") else None
        )

        packets: list[dict[str, Any]] = []
        if stage_norm == "generation":
            modes = list(generation_modes or config.GENERATION_MODES)
            lenses: list[str | None] = (
                list(strategy_lenses)
                if strategy_lenses is not None
                else list(config.STRATEGY_LENSES)
            )
            count = (
                max_packets
                if max_packets is not None
                else budget.initial_hypotheses
            )
            existing_titles = [card.title for card in cards]
            for idx in range(max(1, int(count))):
                mode_name = modes[idx % len(modes)]
                lens_name = lenses[idx % len(lenses)] if lenses else None
                packets.append(
                    prompts.build_generation_packet(
                        packet_id=f"gen-r{round_index:02d}-{idx + 1:03d}",
                        round_index=round_index,
                        plan=plan,
                        generation_mode=mode_name,
                        strategy_lens=lens_name,
                        grounding_summary=grounding_summary,
                        meta_review=latest_meta,
                        existing_titles=existing_titles,
                    )
                )

        elif stage_norm == "reflection":
            target_cards = (
                [card_by_id[hid] for hid in hypothesis_ids if hid in card_by_id]
                if hypothesis_ids is not None
                else [card for card in cards if card.status == "ACTIVE"]
            )
            if max_packets is not None:
                target_cards = target_cards[: int(max_packets)]
            for idx, card in enumerate(target_cards, start=1):
                packets.append(
                    prompts.build_reflection_packet(
                        packet_id=f"ref-r{round_index:02d}-{idx:03d}",
                        round_index=round_index,
                        plan=plan,
                        card=card,
                        tiers=budget.reflection_tiers,
                        grounding_summary=grounding_summary,
                        meta_review=latest_meta,
                    )
                )

        elif stage_norm == "ranking":
            pairs = list(match_pairs or ())
            if not pairs:
                sched_path = (
                    persistence.ensure_run_subdir(rdir, "schedules")
                    / f"match_schedule_r{round_index:02d}.json"
                )
                if sched_path.is_file():
                    raw_sched = persistence.read_json(sched_path)
                    if isinstance(raw_sched, Mapping):
                        pairs = list(raw_sched.get("pairs") or ())
            if not pairs:
                fams = sorted(
                    {entry.family for entry in plan.backend_roster if entry.family}
                )
                pairs = ranking.schedule_tournament_matches(
                    cards,
                    proximity_graph=_load_proximity(memory),
                    existing_matches=_load_matches(memory),
                    round_index=round_index,
                    max_pairs=budget.matches_per_round,
                    multi_turn_top_k=budget.multi_turn_top_k,
                    enforce_side_swap=True,
                    available_families=fams,
                )
            if max_packets is not None:
                pairs = pairs[: int(max_packets)]
            for idx, match_spec in enumerate(pairs, start=1):
                hid_a = str(match_spec.get("hypothesis_a_id") or "")
                hid_b = str(match_spec.get("hypothesis_b_id") or "")
                if hid_a not in card_by_id or hid_b not in card_by_id:
                    continue
                packets.append(
                    prompts.build_ranking_packet(
                        packet_id=f"rnk-r{round_index:02d}-{idx:03d}",
                        round_index=round_index,
                        plan=plan,
                        match_spec=match_spec,
                        card_a=card_by_id[hid_a],
                        card_b=card_by_id[hid_b],
                        grounding_summary=grounding_summary,
                    )
                )

        elif stage_norm == "evolution":
            active = sorted(
                [card for card in cards if card.status == "ACTIVE"],
                key=lambda card: (-(card.bt_score or 0.0), card.hypothesis_id),
            )
            ops = list(operators or config.EVOLUTION_OPERATORS)
            count = (
                max_packets
                if max_packets is not None
                else budget.evolutions_per_round
            )
            refs = memory.get("reflections") or []
            for idx in range(min(int(count), len(ops))):
                if not active:
                    break
                op_name = ops[idx % len(ops)]
                if op_name == "combination" and len(active) >= 2:
                    parents = [active[0], active[min(1 + idx, len(active) - 1)]]
                else:
                    parents = [active[idx % len(active)]]
                parent_ids = {p.hypothesis_id for p in parents}
                rel_refs = [
                    ref
                    for ref in refs
                    if isinstance(ref, Mapping)
                    and ref.get("hypothesis_id") in parent_ids
                ]
                packets.append(
                    prompts.build_evolution_packet(
                        packet_id=f"evo-r{round_index:02d}-{idx + 1:03d}",
                        round_index=round_index,
                        plan=plan,
                        operator=op_name,
                        parent_cards=parents,
                        reflections=rel_refs,
                        meta_review=latest_meta,
                        grounding_summary=grounding_summary,
                    )
                )

        elif stage_norm == "meta_review":
            packets.append(
                prompts.build_meta_review_packet(
                    packet_id=f"meta-r{round_index:02d}-001",
                    round_index=round_index,
                    plan=plan,
                    reflections=memory.get("reflections") or [],
                    matches=memory.get("matches") or [],
                    proximity_graph=memory.get("proximity_graph"),
                )
            )

        elif stage_norm == "contrastive_experiments":
            active = sorted(
                [card for card in cards if card.status == "ACTIVE"],
                key=lambda card: (-(card.bt_score or 0.0), card.hypothesis_id),
            )
            pair_limit = int(max_packets) if max_packets is not None else 2
            pair_candidates: list[tuple[models.HypothesisCard, models.HypothesisCard]] = []
            for idx in range(min(len(active) - 1, pair_limit)):
                pair_candidates.append((active[idx], active[idx + 1]))
            for idx, (card_a, card_b) in enumerate(pair_candidates, start=1):
                packets.append(
                    prompts.build_contrastive_experiment_packet(
                        packet_id=f"con-r{round_index:02d}-{idx:03d}",
                        round_index=round_index,
                        plan=plan,
                        card_a=card_a,
                        card_b=card_b,
                    )
                )

        elif stage_norm == "research_overview":
            packets.append(
                {
                    "packet_id": f"ovr-r{round_index:02d}-001",
                    "stage": "research_overview",
                    "role": "overview_synthesizer",
                    "round_index": round_index,
                    "compute_tier": "frontier",
                    "system_prompt": prompts.SYSTEM_PROMPT,
                    "user_prompt": (
                        f"Synthesize Research Overview for: {plan.research_goal}"
                    ),
                    "metadata": {"round_index": round_index},
                }
            )

        pkt_dir = persistence.ensure_run_subdir(rdir, "packets")
        pkt_path = pkt_dir / f"stage_{stage_norm}_r{round_index:02d}.json"
        persistence.atomic_write_json(
            pkt_path,
            {
                "stage": stage_norm,
                "round_index": round_index,
                "packets": packets,
            },
        )
        return {
            "ok": True,
            "run_dir": str(rdir),
            "stage": stage_norm,
            "round_index": round_index,
            "packet_count": len(packets),
            "packets": packets,
            "packets_path": str(pkt_path),
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def record_stage_outputs(
    run_dir: str,
    stage: str,
    outputs: Sequence[Mapping[str, Any]],
    round_index: int = 1,
    source: str = "host_native",
) -> dict[str, Any]:
    """Validates and persists stage outputs to JSONL checkpoints & memory."""
    try:
        stage_norm = stage.strip().lower()
        if stage_norm not in config.VALID_STAGES:
            raise exceptions.ConfigError(
                f"Unknown stage {stage!r}; expected one of {config.VALID_STAGES}."
            )
        rdir = persistence.ensure_run_dir(run_dir)
        verified_index = _verified_corpus_index(rdir)
        ckpt_dir = persistence.ensure_run_subdir(rdir, "checkpoints")
        ckpt_path = ckpt_dir / f"stage_{stage_norm}_r{round_index:02d}.jsonl"

        recorded = 0
        rejected: list[dict[str, Any]] = []
        stripped_citations = 0

        def _apply(memory: dict[str, Any]) -> dict[str, Any]:
            nonlocal recorded, stripped_citations
            memory["current_round"] = max(
                int(memory.get("current_round", 0)), int(round_index)
            )
            for idx, item in enumerate(outputs):
                if not isinstance(item, Mapping):
                    rejected.append({"index": idx, "reason": "not_a_mapping"})
                    continue
                if stage_norm in ("generation", "evolution"):
                    raw_cards = (
                        item.get("hypotheses")
                        if isinstance(item.get("hypotheses"), list)
                        else [item]
                    )
                    for raw_card in raw_cards:
                        if not isinstance(raw_card, Mapping):
                            rejected.append(
                                {"index": idx, "reason": "invalid_card"}
                            )
                            continue
                        merged = dict(raw_card)
                        merged.setdefault("round_created", round_index)
                        merged.setdefault("generator_backend", source)
                        if not merged.get("generator_family"):
                            merged["generator_family"] = (
                                llm_adapter.canonical_family(
                                    str(merged.get("generator_backend"))
                                )
                            )
                        # Enforce non-destructive lineage: never overwrite parent.
                        desired_id = str(merged.get("hypothesis_id") or "").strip()
                        if not desired_id or desired_id in memory["hypotheses"]:
                            desired_id = _next_hypothesis_id(
                                memory["hypotheses"]
                            )
                        merged["hypothesis_id"] = desired_id
                        if stage_norm == "evolution":
                            merged["generation_mode"] = "evolution"
                        try:
                            card = models.HypothesisCard.from_mapping(
                                merged, default_id=desired_id
                            )
                        except exceptions.ValidationError as err:
                            rejected.append(
                                {"index": idx, "reason": str(err)}
                            )
                            continue
                        stripped_citations += _filter_card_citations(
                            card, verified_index
                        )
                        memory["hypotheses"][card.hypothesis_id] = (
                            models.to_jsonable(card)
                        )
                        recorded += 1

                elif stage_norm == "reflection":
                    raw_rep = dict(item)
                    raw_rep.setdefault("round_index", round_index)
                    raw_rep.setdefault("critic_backend", source)
                    if not raw_rep.get("critic_family"):
                        raw_rep["critic_family"] = llm_adapter.canonical_family(
                            str(raw_rep.get("critic_backend"))
                        )
                    report = models.ReflectionReport.from_mapping(raw_rep)
                    hid = report.hypothesis_id
                    if hid in memory["hypotheses"]:
                        card_dict = memory["hypotheses"][hid]
                        card_fam = str(
                            card_dict.get("generator_family") or "unknown"
                        )
                        if (
                            report.critic_family != "unknown"
                            and card_fam != "unknown"
                            and report.critic_family != card_fam
                        ):
                            report.cross_family = True
                        card_dict["reflection_verdict"] = report.verdict
                        if (
                            report.already_published_flag
                            or report.fatally_flawed_flag
                        ):
                            card_dict["status"] = "CANARY_REJECTED"
                        elif report.verdict == "REJECT":
                            card_dict["status"] = "PRUNED"
                        # Update sub-assumption statuses when reported.
                        res_by_id = {
                            str(res.get("assumption_id")): res
                            for res in report.sub_assumption_results
                            if isinstance(res, Mapping)
                            and res.get("assumption_id")
                        }
                        for assump in card_dict.get("sub_assumptions") or ():
                            aid = str(assump.get("assumption_id") or "")
                            if aid in res_by_id:
                                assump["status"] = str(
                                    res_by_id[aid].get("status")
                                    or assump.get("status")
                                ).upper()
                                if res_by_id[aid].get("verification_note"):
                                    assump["verification_note"] = str(
                                        res_by_id[aid]["verification_note"]
                                    )
                    memory["reflections"].append(models.to_jsonable(report))
                    recorded += 1

                elif stage_norm == "ranking":
                    raw_match = dict(item)
                    raw_match.setdefault("round_index", round_index)
                    raw_match.setdefault("judge_backend", source)
                    if not raw_match.get("judge_family"):
                        raw_match["judge_family"] = (
                            llm_adapter.canonical_family(
                                str(raw_match.get("judge_backend"))
                            )
                        )
                    try:
                        outcome = models.MatchOutcome.from_mapping(raw_match)
                    except exceptions.ValidationError as err:
                        rejected.append({"index": idx, "reason": str(err)})
                        continue
                    memory["matches"].append(models.to_jsonable(outcome))
                    recorded += 1

                elif stage_norm == "meta_review":
                    meta_state = models.MetaReviewState(
                        round_index=round_index,
                        recurring_strengths=[
                            str(x)
                            for x in (item.get("recurring_strengths") or ())
                        ],
                        recurring_weaknesses=[
                            str(x)
                            for x in (item.get("recurring_weaknesses") or ())
                        ],
                        missing_directions=[
                            str(x)
                            for x in (item.get("missing_directions") or ())
                        ],
                        generation_directives=[
                            str(x)
                            for x in (item.get("generation_directives") or ())
                        ],
                        reflection_directives=[
                            str(x)
                            for x in (item.get("reflection_directives") or ())
                        ],
                        summary=str(item.get("summary") or ""),
                    )
                    memory["meta_reviews"].append(
                        models.to_jsonable(meta_state)
                    )
                    recorded += 1

                elif stage_norm == "contrastive_experiments":
                    raw_exps = (
                        item.get("discriminating_experiments")
                        if isinstance(
                            item.get("discriminating_experiments"), list
                        )
                        else [item]
                    )
                    for raw_exp in raw_exps:
                        if not isinstance(raw_exp, Mapping):
                            continue
                        exp = models.DiscriminatingExperiment.from_mapping(
                            raw_exp,
                            default_id=f"DE-{len(memory['discriminating_experiments']) + 1:03d}",
                        )
                        memory["discriminating_experiments"].append(
                            models.to_jsonable(exp)
                        )
                        recorded += 1
                else:
                    recorded += 1

            memory["stage_checkpoints"].append(
                {
                    "stage": stage_norm,
                    "round_index": round_index,
                    "source": source,
                    "recorded_count": recorded,
                    "checkpoint_path": str(ckpt_path),
                    "timestamp": models.utc_now_iso(),
                }
            )
            return memory

        updated = persistence.update_context_memory(rdir, _apply)
        persistence.atomic_write_jsonl(ckpt_path, list(outputs))
        return {
            "ok": True,
            "run_dir": str(rdir),
            "stage": stage_norm,
            "round_index": round_index,
            "checkpoint_path": str(ckpt_path),
            "recorded_count": recorded,
            "rejected_count": len(rejected),
            "rejected_items": rejected,
            "stripped_unverified_citations": stripped_citations,
            "state_summary": {
                "hypothesis_count": len(updated["hypotheses"]),
                "reflection_count": len(updated["reflections"]),
                "match_count": len(updated["matches"]),
                "meta_review_count": len(updated["meta_reviews"]),
                "discriminating_experiment_count": len(
                    updated["discriminating_experiments"]
                ),
            },
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def run_hypothesis_stage(
    run_dir: str,
    stage: str,
    round_index: int = 1,
    backend: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    api_base: str | None = None,
    backend_roster: Sequence[Mapping[str, Any]] | None = None,
    max_workers: int = 4,
    mock_responses: Sequence[str] | None = None,
    dry_run: bool = False,
    auto_record: bool = True,
) -> dict[str, Any]:
    """Executes prepared stage packets via multi-CLI/HTTP ensemble or mock."""
    try:
        stage_norm = stage.strip().lower()
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        pkt_path = (
            persistence.ensure_run_subdir(rdir, "packets")
            / f"stage_{stage_norm}_r{round_index:02d}.json"
        )
        if not pkt_path.is_file():
            prepared = prepare_stage_packets(
                run_dir=str(rdir), stage=stage_norm, round_index=round_index
            )
            if not prepared.get("ok"):
                return prepared
            packets = list(prepared.get("packets") or ())
        else:
            raw_pkts = persistence.read_json(pkt_path)
            packets = list(raw_pkts.get("packets") or ())

        if (
            plan.execution_mode == "host_native"
            and backend is None
            and backend_roster is None
            and not dry_run
        ):
            return {
                "ok": True,
                "run_dir": str(rdir),
                "stage": stage_norm,
                "round_index": round_index,
                "execution_mode": "host_native",
                "total": len(packets),
                "completed": 0,
                "failed": 0,
                "packets": packets,
                "message": (
                    "host_native mode: execute packets via host subagents and "
                    "submit outputs with record_stage_outputs."
                ),
            }

        eff_roster = llm_adapter.normalize_roster(
            backend_roster if backend_roster is not None else plan.backend_roster,
            backend_override=backend,
            model_override=model,
            effort_override=effort,
            api_base_override=api_base,
            dry_run=dry_run,
        )
        dispatch_results, cb_events = llm_adapter.execute_stage_packets(
            packets,
            eff_roster,
            max_workers=max_workers,
            mock_responses=mock_responses,
        )

        # Track calls used in context memory.
        persistence.update_context_memory(
            rdir,
            lambda mem: {
                **mem,
                "calls_used": int(mem.get("calls_used", 0))
                + len(dispatch_results),
            },
        )

        ckpt_dir = persistence.ensure_run_subdir(rdir, "checkpoints")
        raw_ckpt_path = (
            ckpt_dir / f"raw_{stage_norm}_r{round_index:02d}.jsonl"
        )
        persistence.atomic_write_jsonl(
            raw_ckpt_path, [res.to_dict() for res in dispatch_results]
        )

        parsed_outputs: list[dict[str, Any]] = []
        failed = 0
        for pkt, res in zip(packets, dispatch_results):
            if res.error or not isinstance(res.parsed_json, Mapping):
                failed += 1
                continue
            payload = dict(res.parsed_json)
            if stage_norm in ("generation", "evolution"):
                hyps = payload.get("hypotheses")
                if isinstance(hyps, list):
                    for item in hyps:
                        if isinstance(item, dict):
                            item.setdefault("generator_backend", res.backend_name)
                            item.setdefault("generator_family", res.family)
                else:
                    payload.setdefault("generator_backend", res.backend_name)
                    payload.setdefault("generator_family", res.family)
            elif stage_norm == "reflection":
                payload.setdefault("critic_backend", res.backend_name)
                payload.setdefault("critic_family", res.family)
                payload.setdefault("cross_family", res.cross_family)
            elif stage_norm == "ranking":
                meta = pkt.get("metadata") or {}
                payload.setdefault("order_direction", meta.get("order_direction", "AB"))
                payload.setdefault("multi_turn", meta.get("multi_turn", False))
                payload.setdefault("judge_backend", res.backend_name)
                payload.setdefault("judge_family", res.family)
                payload.setdefault("cross_family", res.cross_family)
            parsed_outputs.append(payload)

        recorded_summary: dict[str, Any] | None = None
        if auto_record and parsed_outputs:
            recorded_summary = record_stage_outputs(
                run_dir=str(rdir),
                stage=stage_norm,
                outputs=parsed_outputs,
                round_index=round_index,
                source=eff_roster[0].backend,
            )

        return {
            "ok": True,
            "run_dir": str(rdir),
            "stage": stage_norm,
            "round_index": round_index,
            "total": len(dispatch_results),
            "completed": len(dispatch_results) - failed,
            "failed": failed,
            "circuit_breaker_events": cb_events,
            "checkpoint_path": str(raw_ckpt_path),
            "recorded_summary": recorded_summary,
            "results": [res.to_dict() for res in dispatch_results],
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def compute_proximity_graph(
    run_dir: str,
    similarity_threshold: float = config.DEFAULT_SIMILARITY_THRESHOLD,
    near_duplicate_threshold: float = config.DEFAULT_NEAR_DUPLICATE_THRESHOLD,
    semantic_overrides: Sequence[Mapping[str, Any]] | None = None,
    active_only: bool = True,
) -> dict[str, Any]:
    """Computes TF-IDF/semantic proximity graph, clusters, duplicates, entropy."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        if active_only:
            cards = [card for card in cards if card.status == "ACTIVE"]

        graph = proximity.build_proximity_graph(
            cards,
            similarity_threshold=similarity_threshold,
            near_duplicate_threshold=near_duplicate_threshold,
            semantic_overrides=semantic_overrides,
        )
        graph_path = persistence.run_file_path(rdir, "proximity_graph")
        persistence.atomic_write_json(graph_path, graph)

        dup_ids = {str(item["duplicate_id"]) for item in graph.near_duplicates}
        cluster_by_hid: dict[str, str] = {}
        for cluster in graph.clusters:
            for mid in cluster["member_ids"]:
                cluster_by_hid[str(mid)] = str(cluster["cluster_id"])

        def _update(mem: dict[str, Any]) -> dict[str, Any]:
            mem["proximity_graph"] = models.to_jsonable(graph)
            for hid, card_dict in mem["hypotheses"].items():
                if hid in cluster_by_hid:
                    card_dict["cluster_id"] = cluster_by_hid[hid]
                if hid in dup_ids and card_dict.get("status") == "ACTIVE":
                    card_dict["status"] = "NEAR_DUPLICATE"
            return mem

        persistence.update_context_memory(rdir, _update)
        return {
            "ok": True,
            "run_dir": str(rdir),
            "hypothesis_count": len(graph.nodes),
            "edge_count": len(graph.edges),
            "cluster_count": len(graph.clusters),
            "near_duplicates": graph.near_duplicates,
            "diversity_entropy": graph.diversity_entropy,
            "normalized_entropy": graph.normalized_entropy,
            "under_explored_clusters": graph.under_explored_clusters,
            "proximity_graph": models.to_jsonable(graph),
            "graph_path": str(graph_path),
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def schedule_matches(
    run_dir: str,
    round_index: int = 1,
    max_pairs: int | None = None,
    top_k_focus: int = config.DEFAULT_TOP_K_FOCUS,
    enforce_side_swap: bool = True,
    available_families: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Schedules side-swapped, cross-family tournament matches for a round."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        budget = config.get_mode_budget(plan.mode)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        eff_fams = (
            list(available_families)
            if available_families is not None
            else sorted(
                {entry.family for entry in plan.backend_roster if entry.family}
            )
        )
        pairs = ranking.schedule_tournament_matches(
            cards,
            proximity_graph=_load_proximity(memory),
            existing_matches=_load_matches(memory),
            round_index=round_index,
            max_pairs=(
                int(max_pairs)
                if max_pairs is not None
                else budget.matches_per_round
            ),
            top_k_focus=top_k_focus,
            multi_turn_top_k=budget.multi_turn_top_k,
            enforce_side_swap=enforce_side_swap,
            available_families=eff_fams,
        )
        sched_dir = persistence.ensure_run_subdir(rdir, "schedules")
        sched_path = sched_dir / f"match_schedule_r{round_index:02d}.json"
        unique_pair_keys = {item["pair_key"] for item in pairs}
        persistence.atomic_write_json(
            sched_path,
            {
                "round_index": round_index,
                "pair_count": len(unique_pair_keys),
                "match_count": len(pairs),
                "enforce_side_swap": enforce_side_swap,
                "pairs": pairs,
            },
        )
        return {
            "ok": True,
            "run_dir": str(rdir),
            "round_index": round_index,
            "pair_count": len(unique_pair_keys),
            "match_count": len(pairs),
            "pairs": pairs,
            "schedule_path": str(sched_path),
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def fit_bradley_terry(
    run_dir: str,
    matches: Sequence[Mapping[str, Any]] | None = None,
    n_bootstrap: int = 200,
    seed: int = 42,
    prior_strength: float = config.DEFAULT_BT_PRIOR_STRENGTH,
    max_iter: int = 500,
    tol: float = 1e-8,
) -> dict[str, Any]:
    """Fits order-invariant Bradley-Terry MLE scores and bootstrap 95% CIs."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        active_ids = [
            card.hypothesis_id for card in cards if card.status == "ACTIVE"
        ]
        if matches is not None:
            match_objs = [
                models.MatchOutcome.from_mapping(item) for item in matches
            ]
        else:
            match_objs = _load_matches(memory)

        state = ranking.fit_bradley_terry_mle(
            active_ids,
            match_objs,
            n_bootstrap=n_bootstrap,
            seed=seed,
            prior_strength=prior_strength,
            max_iter=max_iter,
            tol=tol,
        )
        state_path = persistence.run_file_path(rdir, "tournament_state")
        persistence.atomic_write_json(state_path, state)

        rank_by_id = {str(row["hypothesis_id"]): row for row in state.rankings}

        def _update(mem: dict[str, Any]) -> dict[str, Any]:
            mem["tournament_state"] = models.to_jsonable(state)
            if matches is not None:
                mem["matches"] = [models.to_jsonable(m) for m in match_objs]
            for hid, row in rank_by_id.items():
                if hid in mem["hypotheses"]:
                    mem["hypotheses"][hid]["bt_score"] = row["bt_score"]
                    mem["hypotheses"][hid]["elo_display"] = row["elo_display"]
                    mem["hypotheses"][hid]["bt_ci_low"] = row["bt_ci_low"]
                    mem["hypotheses"][hid]["bt_ci_high"] = row["bt_ci_high"]
            return mem

        persistence.update_context_memory(rdir, _update)
        return {
            "ok": True,
            "run_dir": str(rdir),
            "converged": state.converged,
            "iterations": state.iterations,
            "match_count": state.match_count,
            "paired_match_count": state.paired_match_count,
            "discordant_swap_count": state.discordant_swap_count,
            "rankings": state.rankings,
            "tournament_state": models.to_jsonable(state),
            "state_path": str(state_path),
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def supervisor_step(
    run_dir: str,
    round_index: int | None = None,
) -> dict[str, Any]:
    """Computes yield telemetry and recommends next adaptive compute step."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        memory = persistence.load_context_memory(rdir)
        eff_round = (
            int(round_index)
            if round_index is not None
            else int(memory.get("current_round", 0))
        )
        step = supervisor.run_supervisor_step(
            plan,
            _load_cards(memory),
            _load_reflections(memory),
            _load_tournament(memory),
            _load_proximity(memory),
            current_round=eff_round,
            calls_used=int(memory.get("calls_used", 0)),
        )
        persistence.update_context_memory(
            rdir,
            lambda mem: {
                **mem,
                "telemetry_history": [*mem.get("telemetry_history", []), step],
            },
        )
        return {"ok": True, "run_dir": str(rdir), **step}
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def _select_top_hypotheses(
    cards: Sequence[models.HypothesisCard],
    top_k: int,
) -> list[models.HypothesisCard]:
    """Returns top-K active hypotheses ordered by Bradley-Terry score."""
    active = [card for card in cards if card.status == "ACTIVE"]
    active.sort(
        key=lambda card: (
            0 if card.bt_score is not None else 1,
            -(card.bt_score or 0.0),
            card.hypothesis_id,
        )
    )
    return active[: max(1, int(top_k))]


def _collect_verified_bibliography(
    cards: Sequence[models.HypothesisCard],
    corpus_index: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Collects deduplicated ``verified_via_cite_check == True`` citations."""
    seen: set[str] = set()
    bib: list[dict[str, Any]] = []
    for card in cards:
        for cite in card.citations:
            if not cite.verified_via_cite_check:
                continue
            key = cite.identifier.strip().lower()
            if key and key not in seen:
                seen.add(key)
                bib.append(models.to_jsonable(cite))
    for key, paper in sorted(corpus_index.items()):
        if key not in seen:
            seen.add(key)
            bib.append(
                {
                    "identifier": paper.get("identifier", ""),
                    "title": paper.get("title", ""),
                    "authors": list(paper.get("authors") or ()),
                    "year": paper.get("year"),
                    "venue": paper.get("venue", ""),
                    "verified_via_cite_check": True,
                }
            )
    return bib


def _build_discriminating_experiments(
    top_cards: Sequence[models.HypothesisCard],
    recorded_exps: Sequence[Mapping[str, Any]],
    include_pairs: bool,
) -> list[dict[str, Any]]:
    """Returns recorded discriminating experiments or deterministic fallbacks."""
    if recorded_exps:
        return [dict(item) for item in recorded_exps]
    if not include_pairs or len(top_cards) < 2:
        return []
    generated: list[dict[str, Any]] = []
    for idx in range(min(2, len(top_cards) - 1)):
        card_a = top_cards[idx]
        card_b = top_cards[idx + 1]
        pred_a = (
            card_a.falsification_tests[0].prediction
            if card_a.falsification_tests
            else card_a.statement
        )
        pred_b = (
            card_b.falsification_tests[0].prediction
            if card_b.falsification_tests
            else card_b.statement
        )
        generated.append(
            models.to_jsonable(
                models.DiscriminatingExperiment(
                    experiment_id=f"DE-{idx + 1:03d}",
                    hypothesis_a_id=card_a.hypothesis_id,
                    hypothesis_b_id=card_b.hypothesis_id,
                    distinguishing_prediction_a=pred_a,
                    distinguishing_prediction_b=pred_b,
                    protocol=(
                        f"Run paired intervention separating "
                        f"{card_a.hypothesis_id} and {card_b.hypothesis_id}."
                    ),
                    decision_rule=(
                        f"Favor {card_a.hypothesis_id} if prediction A holds "
                        f"and prediction B is falsified, and vice versa."
                    ),
                )
            )
        )
    return generated


def _render_overview_markdown(
    plan: models.PlanConfig,
    top_cards: Sequence[models.HypothesisCard],
    discriminating: Sequence[Mapping[str, Any]],
    verified_bib: Sequence[Mapping[str, Any]],
    telemetry: Mapping[str, Any],
) -> str:
    """Renders the structured Research Overview markdown deliverable."""
    lines = [
        f"# Research Overview — {plan.run_id}",
        "",
        f"**Research Goal:** {plan.research_goal}",
        f"**Domain Adapter:** `{plan.domain_adapter}` | **Mode:** `{plan.mode}`"
        f" | **Cutoff:** `{plan.cutoff_date or 'none'}`",
        "",
        "## Ranked Hypothesis Portfolio (Bradley-Terry MLE)",
        "",
        "| Rank | ID | Title | BT Score | Elo | 95% CI (BT) | Family | Operator / Mode |",
        "|---:|---|---|---:|---:|---|---|---|",
    ]
    for rank, card in enumerate(top_cards, start=1):
        bt = f"{card.bt_score:.3f}" if card.bt_score is not None else "n/a"
        elo = (
            f"{card.elo_display:.1f}" if card.elo_display is not None else "n/a"
        )
        ci = (
            f"[{card.bt_ci_low:.3f}, {card.bt_ci_high:.3f}]"
            if card.bt_ci_low is not None and card.bt_ci_high is not None
            else "n/a"
        )
        origin = card.operator or card.generation_mode
        lines.append(
            f"| {rank} | `{card.hypothesis_id}` | {card.title} | {bt} | "
            f"{elo} | {ci} | `{card.generator_family}` | `{origin}` |"
        )

    lines.extend(["", "## Detailed Hypothesis Cards & Falsification Tests", ""])
    for card in top_cards:
        lines.append(f"### {card.hypothesis_id}: {card.title}")
        lines.append(f"- **Statement:** {card.statement}")
        if card.mechanism:
            lines.append(f"- **Mechanism:** {card.mechanism}")
        if card.parent_ids:
            lines.append(f"- **Lineage Parents:** {', '.join(card.parent_ids)}")
        if card.sub_assumptions:
            lines.append("- **Sub-Assumptions:**")
            for assump in card.sub_assumptions:
                lines.append(
                    f"  - `{assump.assumption_id}` [{assump.status}]: "
                    f"{assump.text}"
                )
        if card.falsification_tests:
            lines.append("- **POPPER Falsification Tests:**")
            for test in card.falsification_tests:
                lines.append(
                    f"  - `{test.test_id}`: predicts *{test.prediction}* — "
                    f"falsified if *{test.falsifying_outcome}*"
                )
        lines.append("")

    if discriminating:
        lines.extend(["## Crucial Discriminating Experiments", ""])
        for exp in discriminating:
            lines.append(
                f"- **{exp['experiment_id']}** "
                f"(`{exp['hypothesis_a_id']}` vs `{exp['hypothesis_b_id']}`): "
                f"{exp['protocol']} Decision rule: {exp['decision_rule']}"
            )
        lines.append("")

    lines.extend(
        [
            "## Supervisor Telemetry & Diversity",
            "",
            f"- Total hypotheses: {telemetry.get('total_hypotheses', 0)} "
            f"(active: {telemetry.get('active_hypotheses', 0)})",
            f"- Clusters: {telemetry.get('cluster_count', 0)} | "
            f"Normalized Shannon entropy: "
            f"{telemetry.get('normalized_entropy', 0.0):.3f}",
            f"- Verified bibliography entries: {len(verified_bib)}",
            "",
        ]
    )
    return "\n".join(lines)


def _collect_lineage_edges(
    cards: Sequence[models.HypothesisCard],
) -> list[dict[str, Any]]:
    """Collects non-destructive parent-to-child evolution lineage edges."""
    edges: list[dict[str, Any]] = []
    for card in cards:
        for pid in card.parent_ids:
            edges.append(
                {
                    "parent_id": pid,
                    "child_id": card.hypothesis_id,
                    "operator": card.operator or card.generation_mode,
                }
            )
    return edges


def synthesize_research_overview(
    run_dir: str,
    top_k: int = 5,
    include_contrastive_pairs: bool = True,
) -> dict[str, Any]:
    """Synthesizes ``research_overview.md`` and ``research_overview.json``."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        top_cards = _select_top_hypotheses(cards, top_k=top_k)
        telemetry = supervisor.compute_yield_telemetry(
            cards,
            _load_reflections(memory),
            _load_tournament(memory),
            _load_proximity(memory),
        )
        discriminating = _build_discriminating_experiments(
            top_cards,
            memory.get("discriminating_experiments") or (),
            include_pairs=include_contrastive_pairs,
        )
        verified_bib = _collect_verified_bibliography(
            cards, _verified_corpus_index(rdir)
        )
        lineage_edges = _collect_lineage_edges(cards)

        overview_payload = {
            "schema_version": config.SCHEMA_VERSION,
            "run_id": plan.run_id,
            "research_goal": plan.research_goal,
            "domain_adapter": plan.domain_adapter,
            "cutoff_date": plan.cutoff_date,
            "top_hypotheses": [models.to_jsonable(c) for c in top_cards],
            "discriminating_experiments": discriminating,
            "verified_bibliography": verified_bib,
            "lineage_edges": lineage_edges,
            "telemetry": telemetry,
        }
        md_text = _render_overview_markdown(
            plan, top_cards, discriminating, verified_bib, telemetry
        )
        md_path = persistence.run_file_path(rdir, "research_overview_md")
        json_path = persistence.run_file_path(rdir, "research_overview_json")
        persistence.atomic_write_text(md_path, md_text)
        persistence.atomic_write_json(json_path, overview_payload)
        return {
            "ok": True,
            "run_dir": str(rdir),
            "overview_md_path": str(md_path),
            "overview_json_path": str(json_path),
            "top_hypotheses": overview_payload["top_hypotheses"],
            "discriminating_experiments": discriminating,
            "summary": {
                "top_count": len(top_cards),
                "verified_citation_count": len(verified_bib),
                "lineage_edge_count": len(lineage_edges),
                "normalized_entropy": telemetry["normalized_entropy"],
            },
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


def export_co_scientist_handoff(
    run_dir: str,
    top_k: int = 5,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Exports versioned ``hypothesis_handoff.json`` for ``co-scientist``."""
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        plan = persistence.load_plan_config(rdir)
        memory = persistence.load_context_memory(rdir)
        cards = _load_cards(memory)
        top_cards = _select_top_hypotheses(cards, top_k=top_k)
        prox = _load_proximity(memory)
        telemetry = supervisor.compute_yield_telemetry(
            cards,
            _load_reflections(memory),
            _load_tournament(memory),
            prox,
        )
        discriminating = _build_discriminating_experiments(
            top_cards,
            memory.get("discriminating_experiments") or (),
            include_pairs=True,
        )
        verified_bib = _collect_verified_bibliography(
            cards, _verified_corpus_index(rdir)
        )
        lineage_edges = _collect_lineage_edges(cards)

        handoff = models.HypothesisHandoff(
            run_id=plan.run_id,
            research_goal=plan.research_goal,
            domain_adapter=plan.domain_adapter,
            cutoff_date=plan.cutoff_date,
            top_hypotheses=[models.to_jsonable(c) for c in top_cards],
            discriminating_experiments=discriminating,
            verified_bibliography=verified_bib,
            proximity_summary={
                "cluster_count": len(prox.clusters) if prox else 0,
                "diversity_entropy": prox.diversity_entropy if prox else 0.0,
                "normalized_entropy": prox.normalized_entropy if prox else 0.0,
                "near_duplicate_count": (
                    len(prox.near_duplicates) if prox else 0
                ),
            },
            lineage_edges=lineage_edges,
            telemetry_summary=telemetry,
            co_scientist_import_notes=[
                "Ingest top_hypotheses and discriminating_experiments at "
                "co-scientist Phase 3 Design Gate.",
                "All entries in verified_bibliography passed cite-check.",
            ],
        )
        dest = (
            pathlib.Path(output_path).expanduser().resolve()
            if output_path is not None
            else persistence.run_file_path(rdir, "hypothesis_handoff")
        )
        persistence.atomic_write_json(dest, handoff)
        return {
            "ok": True,
            "run_dir": str(rdir),
            "handoff_path": str(dest),
            "schema_version": handoff.schema_version,
            "hypothesis_count": len(top_cards),
            "handoff": models.to_jsonable(handoff),
        }
    except (exceptions.HypothesisEngineError, ValueError, OSError) as exc:
        return _error_payload(exc)


# ---------------------------------------------------------------------------
# Static 13-Tool Registry & Dual MCP / CLI Dispatchers
# ---------------------------------------------------------------------------

TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "ping": ping,
    "discover_backends": discover_backends,
    "configure_hypothesis_run": configure_hypothesis_run,
    "run_literature_grounding": run_literature_grounding,
    "prepare_stage_packets": prepare_stage_packets,
    "run_hypothesis_stage": run_hypothesis_stage,
    "record_stage_outputs": record_stage_outputs,
    "compute_proximity_graph": compute_proximity_graph,
    "schedule_matches": schedule_matches,
    "fit_bradley_terry": fit_bradley_terry,
    "supervisor_step": supervisor_step,
    "synthesize_research_overview": synthesize_research_overview,
    "export_co_scientist_handoff": export_co_scientist_handoff,
}


def dispatch(
    tool_name: str,
    arguments: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatches a registered tool call by name with JSON-serializable kwargs."""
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
    """Instantiates and registers all 13 tools on ``mcp`` 2.x or 1.x."""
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
            app = server_cls("hypothesis-gen")
            for fn in TOOLS.values():
                app.tool()(fn)
            return app
    raise exceptions.HypothesisEngineError(
        "The `mcp` package is not installed. Run mcp/setup_mcp.sh, or use "
        "CLI mode: server.py call <tool> '<json>'",
        code="mcp_unavailable",
    )


def run_mcp_server() -> None:
    """Runs the ``hypothesis-gen`` MCP stdio server."""
    try:
        app = create_mcp_server()
    except exceptions.HypothesisEngineError as error:
        sys.exit(str(error))
    app.run()


def _usage_text() -> str:
    """Returns concise CLI usage text listing all 13 registered tools."""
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
