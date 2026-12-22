"""Static 14-tool registry, MCP stdio server, and CLI JSON dispatcher.

Exposes the complete ``deep-review`` engine over two identical interfaces:

  python3 server.py                          # MCP stdio server (mcp 1.x or 2.x)
  python3 server.py call <tool> '<json>'     # CLI JSON mode (no mcp required)
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import importlib
import json
import pathlib
import shutil
import sys
from typing import Any

from deep_review_engine import cite_bridge
from deep_review_engine import code_audit
from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import ingest
from deep_review_engine import ledger
from deep_review_engine import literature_search
from deep_review_engine import llm
from deep_review_engine import models
from deep_review_engine import persistence
from deep_review_engine import profiles
from deep_review_engine import prompts
from deep_review_engine import questionnaire
from deep_review_engine import segmentation
from deep_review_engine import synthesis
from deep_review_engine import triage
from deep_review_engine import visuals

_CLI_BACKENDS: tuple[str, ...] = ("agy", "claude", "codex")
_OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("mcp", "mcp"),
    ("yaml", "pyyaml"),
    ("tomlkit", "tomlkit"),
    ("pypdf", "pypdf"),
    ("pypdfium2", "pypdfium2"),
    ("PIL", "pillow"),
    ("sympy", "sympy"),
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


def _detect_backends() -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Checks PATH and non-interactive auth status for supported CLI tools."""
    detected: dict[str, dict[str, Any]] = {}
    available_cli: list[str] = []
    for name in _CLI_BACKENDS:
        exe = shutil.which(name)
        is_avail = exe is not None
        auth_ok: bool | None = None
        auth_status = "missing_executable"
        auth_message = f"CLI binary not found: {name}"
        if is_avail:
            available_cli.append(name)
            try:
                auth_ok, auth_status, auth_message = llm.probe_backend_auth(
                    name,
                    executable=exe,
                    timeout_seconds=2.5,
                )
            except Exception as exc:  # noqa: BLE001
                auth_ok = None
                auth_status = "probe_failed"
                auth_message = str(exc)[:200]
        detected[name] = {
            "type": "cli",
            "available": is_avail,
            "path": exe,
            "authenticated": auth_ok,
            "auth_status": auth_status,
            "auth_message": auth_message,
        }
    detected["openai"] = {"type": "http", "available": True, "path": None}
    detected["mock"] = {"type": "mock", "available": True, "path": None}
    return detected, available_cli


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


def _read_optional_json(path: pathlib.Path) -> dict[str, Any] | None:
    """Reads a JSON object file when present, else returns None."""
    if not path.is_file():
        return None
    loaded = persistence.read_json(path)
    return loaded if isinstance(loaded, dict) else None


def _load_doc_map_model(run_dir: pathlib.Path) -> models.DocumentMap | None:
    """Reconstructs a ``DocumentMap`` dataclass from ``document_map.json``."""
    raw = _read_optional_json(
        persistence.run_file_path(run_dir, "document_map")
    )
    if raw is None:
        return None
    sections: list[models.SectionCoord] = []
    for sec in raw.get("sections") or ():
        if not isinstance(sec, Mapping):
            continue
        sec_idx = int(sec.get("section_index", 0))
        paragraphs: list[models.ParagraphCoord] = []
        for para in sec.get("paragraphs") or ():
            if not isinstance(para, Mapping):
                continue
            para_idx = int(para.get("paragraph_index", 0))
            sentences = [
                models.SentenceCoord(
                    section_index=int(s.get("section_index", sec_idx)),
                    paragraph_index=int(s.get("paragraph_index", para_idx)),
                    sentence_index=int(s.get("sentence_index", 0)),
                    coord_id=str(s.get("coord_id", "")),
                    text=str(s.get("text", "")),
                    start_line=int(s.get("start_line", 1)),
                    end_line=int(s.get("end_line", 1)),
                    char_start=int(s.get("char_start", 0)),
                    char_end=int(s.get("char_end", 0)),
                    page=s.get("page"),
                )
                for s in (para.get("sentences") or ())
                if isinstance(s, Mapping)
            ]
            paragraphs.append(
                models.ParagraphCoord(
                    section_index=int(para.get("section_index", sec_idx)),
                    paragraph_index=para_idx,
                    coord_id=str(para.get("coord_id", "")),
                    text=str(para.get("text", "")),
                    start_line=int(para.get("start_line", 1)),
                    end_line=int(para.get("end_line", 1)),
                    page=para.get("page"),
                    sentences=sentences,
                    is_equation_heavy=bool(
                        para.get("is_equation_heavy", False)
                    ),
                    figure_refs=[
                        str(x) for x in (para.get("figure_refs") or ())
                    ],
                    table_refs=[str(x) for x in (para.get("table_refs") or ())],
                    equation_refs=[
                        str(x) for x in (para.get("equation_refs") or ())
                    ],
                    appendix_refs=[
                        str(x) for x in (para.get("appendix_refs") or ())
                    ],
                    citations=[str(x) for x in (para.get("citations") or ())],
                )
            )
        sections.append(
            models.SectionCoord(
                section_index=sec_idx,
                title=str(sec.get("title", "")),
                level=int(sec.get("level", 1)),
                is_appendix=bool(sec.get("is_appendix", False)),
                start_line=int(sec.get("start_line", 1)),
                end_line=int(sec.get("end_line", 1)),
                start_page=sec.get("start_page"),
                end_page=sec.get("end_page"),
                paragraphs=paragraphs,
                word_count=int(sec.get("word_count", 0)),
                math_density=float(sec.get("math_density", 0.0)),
                source_file=sec.get("source_file"),
            )
        )
    injection_warnings = [
        models.InjectionWarning(
            warning_id=str(w.get("warning_id", "")),
            category=str(w.get("category", "")),
            severity=w.get("severity", "MAJOR"),
            reason=str(w.get("reason", "")),
            snippet=str(w.get("snippet", "")),
            page=w.get("page"),
            start_line=w.get("start_line"),
            end_line=w.get("end_line"),
            source_file=w.get("source_file"),
        )
        for w in (raw.get("injection_warnings") or ())
        if isinstance(w, Mapping)
    ]
    source_format = str(raw.get("source_format", "txt"))
    if source_format not in ("tex", "pdf", "md", "txt"):
        source_format = "txt"
    return models.DocumentMap(
        doc_path=str(raw.get("doc_path", "")),
        source_format=source_format,  # type: ignore[arg-type]
        title=str(raw.get("title", "")),
        total_lines=int(raw.get("total_lines", 0)),
        total_pages=raw.get("total_pages"),
        total_words=int(raw.get("total_words", 0)),
        estimated_tokens=int(raw.get("estimated_tokens", 0)),
        content_sha256=str(raw.get("content_sha256", "")),
        sections=sections,
        source_files=[str(x) for x in (raw.get("source_files") or ())],
        embedded_uris=[str(x) for x in (raw.get("embedded_uris") or ())],
        injection_warnings=injection_warnings,
        normalized_text=str(raw.get("normalized_text", "")),
        warnings=[str(x) for x in (raw.get("warnings") or ())],
        line_numbering=(
            dict(raw["line_numbering"])
            if isinstance(raw.get("line_numbering"), Mapping)
            else {}
        ),
    )


def _error_payload(error: Exception) -> dict[str, Any]:
    """Formats a typed engine or input error as a JSON-safe response dict."""
    if isinstance(error, exceptions.DeepReviewError):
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
    """Checks server health, CLI backends, ``cite-check``, deps, and profile.

    Returns:
      JSON-safe status dictionary for ``deep-review``.
    """
    backends, available_cli = _detect_backends()
    bridge = cite_bridge.CiteCheckBridge()
    mcp_info = _mcp_sdk_info()
    deps = _detect_optional_deps()
    try:
        profile_info = profiles.resolve_profile()
        profile_source = profile_info.get("source", "example")
        private_dir = profile_info.get("private_dir")
    except exceptions.DeepReviewError:
        profile_source = "example"
        private_dir = None

    return {
        "ok": True,
        "server": "deep-review",
        "version": config.PACKAGE_VERSION,
        "python": sys.version.split()[0],
        "mcp_installed": mcp_info["installed"],
        "mcp_sdk": mcp_info,
        "detected_outer_harness": questionnaire.detect_outer_harness(),
        "available_cli_backends": available_cli,
        "backends": backends,
        "cite_check_available": bridge.available,
        "cite_check_path": (
            str(bridge.config.server_path) if bridge.config else None
        ),
        "dependencies": deps,
        "pdf_renderer": (
            "pypdfium2"
            if deps.get("pypdfium2")
            else ("pdftoppm" if shutil.which("pdftoppm") else "none")
        ),
        "profile_source": profile_source,
        "private_profile_dir": private_dir,
        "tools": list(TOOLS),
    }


def list_models(
    backend: str | None = None,
    api_base: str | None = None,
) -> dict[str, Any]:
    """Discovers live models, supported efforts, and vision flags per backend.

    Args:
      backend: Optional single backend filter (``agy``, ``claude``, ``codex``,
        or ``openai``).
      api_base: Optional OpenAI-compatible HTTP endpoint URL.

    Returns:
      Dictionary with ``ok``, ``backend_filter``, ``api_base``, and ``models``.
    """
    try:
        discovered = llm.discover_models(backend=backend, api_base=api_base)
    except ValueError as error:
        return _error_payload(error)
    serialized = {
        name: [item.to_dict() for item in items]
        for name, items in discovered.items()
    }
    return {
        "ok": True,
        "backend_filter": backend,
        "api_base": api_base,
        "models": serialized,
    }


def get_review_questionnaire(
    doc_path: str | None = None,
    round_number: int | None = None,
    selected_backends: Sequence[str] | None = None,
    doc_type: str | None = None,
    mode: str | None = None,
    api_base: str | None = None,
    discover_live_models: bool = True,
) -> dict[str, Any]:
    """Builds the declarative 3-round agent-native ``<ask-user>`` menu.

    Args:
      doc_path: Optional path to the manuscript under review.
      round_number: Optional single round filter (``1``, ``2``, or ``3``).
      selected_backends: Optional Round 1 backends scoping Round 2 models.
      doc_type: Optional document type hint.
      mode: Optional operating mode hint.
      api_base: Optional OpenAI-compatible HTTP endpoint URL.
      discover_live_models: Whether Round 2 runs live model discovery.

    Returns:
      Harness-neutral questionnaire dictionary with rendering hints.
    """
    try:
        return questionnaire.get_review_questionnaire(
            doc_path=doc_path,
            round_number=round_number,
            selected_backends=(
                list(selected_backends)
                if selected_backends is not None
                else None
            ),
            doc_type=doc_type,
            mode=mode,
            api_base=api_base,
            discover_live_models=discover_live_models,
        )
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def configure_review(
    run_dir: str,
    doc_path: str,
    selections: Mapping[str, Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    profile: str | None = None,
    save_as_profile: str | None = None,
    dry_run: bool = False,
    doc_tokens: int | None = None,
) -> dict[str, Any]:
    """Resolves questionnaire choices, computes cost estimate, writes config.

    Args:
      run_dir: Run artifact directory.
      doc_path: Path to the manuscript under review.
      selections: Optional mapping of question IDs to chosen IDs or labels.
      overrides: Optional dotted or nested overrides.
      profile: Optional saved profile name.
      save_as_profile: Optional profile name to save.
      dry_run: If True, validates and returns ``cost_estimate`` without writes.
      doc_tokens: Optional estimated token count for budget sizing.

    Returns:
      Dictionary containing ``ok``, ``run_config``, ``cost_estimate``,
      ``effective_summary``, and ``cli_command``.
    """
    try:
        return questionnaire.configure_review(
            run_dir=run_dir,
            doc_path=doc_path,
            selections=dict(selections) if selections is not None else None,
            overrides=dict(overrides) if overrides is not None else None,
            profile=profile,
            save_as_profile=save_as_profile,
            dry_run=dry_run,
            doc_tokens=doc_tokens,
        )
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def ingest_document(
    run_dir: str,
    doc_path: str,
    doc_type: str | None = None,
    anonymize: bool = False,
    mode: str | None = None,
    segment_budget: int | None = None,
    overlap_paragraphs: int = config.DEFAULT_SEGMENT_OVERLAP_PARAGRAPHS,
) -> dict[str, Any]:
    """Ingests a manuscript, scans prompt injections, and plans PAT segments.

    Args:
      run_dir: Target run directory for ``document_map.json`` and
        ``segments.json``.
      doc_path: Path to ``.tex``, ``.pdf``, ``.md``, or ``.txt`` file.
      doc_type: Optional document type label recorded in response metadata.
      anonymize: Whether to strip author/affiliation headers.
      mode: Optional operating mode override; defaults to ``run_config.json``
        or ``"standard"``.
      segment_budget: Optional override for maximum PAT segments.
      overlap_paragraphs: Overlapping paragraphs between adjacent segments.

    Returns:
      Structured summary with paths, coordinate stats, segments, and any
      prompt-injection warnings.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        cfg = _read_optional_json(persistence.run_file_path(rdir, "run_config"))
        eff_mode = mode or str((cfg or {}).get("mode") or config.DEFAULT_MODE)
        eff_doc_type = doc_type or str(
            (cfg or {}).get("doc_type") or config.DEFAULT_DOC_TYPE
        )
        doc_map = ingest.ingest_document(
            doc_path,
            run_dir=rdir,
            anonymize=anonymize,
        )
        seg_plan = segmentation.plan_segments(
            doc_map,
            mode=eff_mode,
            segment_budget=segment_budget,
            overlap_paragraphs=overlap_paragraphs,
            run_dir=rdir,
        )
        return {
            "ok": True,
            "run_dir": str(rdir),
            "doc_type": eff_doc_type,
            "mode": eff_mode,
            "document_map_path": str(
                persistence.run_file_path(rdir, "document_map")
            ),
            "segments_path": str(persistence.run_file_path(rdir, "segments")),
            "source_format": doc_map.source_format,
            "title": doc_map.title,
            "document_fingerprint": doc_map.content_sha256,
            "total_lines": doc_map.total_lines,
            "total_pages": doc_map.total_pages,
            "total_words": doc_map.total_words,
            "estimated_tokens": doc_map.estimated_tokens,
            "section_count": len(doc_map.sections),
            "segment_count": len(seg_plan.segments),
            "line_numbering": dict(doc_map.line_numbering),
            "numbered_pdf_path": doc_map.line_numbering.get(
                "numbered_pdf_path"
            ),
            "injection_warnings": [
                warning.to_dict() for warning in doc_map.injection_warnings
            ],
            "segments": seg_plan.to_dict(),
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def render_visuals(
    run_dir: str,
    doc_path: str,
    pages: Sequence[int] | None = None,
    dpi: int = config.DEFAULT_DPI,
    max_images: int = config.DEFAULT_MAX_VISUAL_IMAGES,
) -> dict[str, Any]:
    """Extracts and renders PDF visuals into ``visual_manifest.json``.

    Args:
      run_dir: Run directory for rendered PNGs and manifest.
      doc_path: Path to manuscript (PDF, LaTeX, or Markdown).
      pages: Optional 1-indexed page numbers to render.
      dpi: Rendering DPI (default 160).
      max_images: Maximum rendered image files.

    Returns:
      Dictionary with ``ok``, ``visual_manifest_path``, and ``manifest``.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        doc_map = _load_doc_map_model(rdir)
        manifest = visuals.extract_and_render_visuals(
            doc_path=doc_path,
            run_dir=rdir,
            doc_map=doc_map,
            pages=list(pages) if pages is not None else None,
            dpi=dpi,
            max_images=max_images,
        )
        return {
            "ok": True,
            "run_dir": str(rdir),
            "visual_manifest_path": str(
                persistence.run_file_path(rdir, "visual_manifest")
            ),
            "asset_count": len(manifest.assets),
            "manifest": manifest.to_dict(),
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def audit_code_seams(
    run_dir: str,
    repo_path: str,
    math_checks: Sequence[Mapping[str, Any]] | None = None,
    max_files: int = 200,
) -> dict[str, Any]:
    """Audits companion code symbols/equations against the ingested manuscript.

    Args:
      run_dir: Run directory for ``code_audit_manifest.json``.
      repo_path: Path to companion code directory or script.
      math_checks: Optional deterministic symbolic/dimensional checks.
      max_files: Maximum source files to scan.

    Returns:
      Dictionary with ``ok``, ``code_audit_manifest_path``, and ``manifest``.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        doc_map = _load_doc_map_model(rdir)
        manifest = code_audit.audit_code_seams(
            repo_path=repo_path,
            run_dir=rdir,
            doc_map=doc_map,
            math_checks=(
                [dict(item) for item in math_checks]
                if math_checks is not None
                else None
            ),
            max_files=max_files,
        )
        return {
            "ok": True,
            "run_dir": str(rdir),
            "code_audit_manifest_path": str(
                persistence.run_file_path(rdir, "code_audit_manifest")
            ),
            "seam_count": len(manifest.seam_candidates),
            "math_check_count": len(manifest.math_checks),
            "manifest": manifest.to_dict(),
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def run_cite_audit(
    run_dir: str,
    tex_path: str,
    bib_path: str | None = None,
    mode: str = "audit",
    policy: str = config.DEFAULT_CITE_POLICY,
    verify: bool = True,
    require_support: bool = False,
    job_id: str | None = None,
    budget: Mapping[str, Any] | None = None,
    priorities: Sequence[Mapping[str, Any]] | None = None,
    annotated: bool = False,
) -> dict[str, Any]:
    """Delegates citation auditing strictly to sibling ``cite-check``.

    Args:
      run_dir: Run directory where ``cite_audit.json`` is persisted.
      tex_path: Path to manuscript file (TeX, Markdown, or PDF).
      bib_path: Optional ``.bib`` path.
      mode: ``"audit"``, ``"extract_cites"``, ``"verify_bib"``, ``"lint_bib"``,
        ``"verification_job"``, or ``"correction_report"``.
      policy: ``"exploratory"`` (default for external papers) or
        ``"submission-ready"`` (for authored drafts).
      verify: Whether ``audit``/``lint_bib`` resolves registry identities.
      require_support: Whether ``audit`` requires claim-support verdicts.
      job_id: Optional job ID for ``verification_job``.
      budget: Optional budget mapping for ``verification_job``.
      priorities: Optional prioritized occurrences/atoms for verification jobs.
      annotated: Whether ``correction_report`` writes an annotated copy.

    Returns:
      Forward-compatible dictionary wrapping ``cite-check``'s output.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        bridge = cite_bridge.CiteCheckBridge()
        if not bridge.available:
            return {
                "ok": False,
                "available": False,
                "error": (
                    "cite-check toolbox unavailable; install harness/cite-check"
                ),
                "unverified_gap": ("[UNVERIFIED — REQUIRES CITE-CHECK AUDIT]"),
            }
        action = mode.strip().lower()
        if action == "extract_cites":
            res = bridge.extract_cites(tex_path)
        elif action == "verify_bib":
            if not bib_path:
                raise exceptions.ConfigError(
                    "bib_path is required when mode='verify_bib'."
                )
            res = bridge.verify_bib(bib_path=bib_path, tex_path=tex_path)
        elif action == "lint_bib":
            if not bib_path:
                raise exceptions.ConfigError(
                    "bib_path is required when mode='lint_bib'."
                )
            res = bridge.lint_bib(bib_path=bib_path, verify=verify)
        elif action == "verification_job":
            res = bridge.verification_job(
                tex_path=tex_path,
                bib_path=bib_path,
                job_id=job_id,
                budget=budget,
                priorities=priorities,
            )
        elif action == "correction_report":
            res = bridge.correction_report(
                tex_path=tex_path,
                bib_path=bib_path,
                annotated=annotated,
            )
        elif action == "audit":
            res = bridge.audit(
                tex_path=tex_path,
                bib_path=bib_path,
                policy=policy,
                verify=verify,
                require_support=require_support,
            )
        else:
            raise exceptions.ConfigError(
                f"Unsupported cite audit mode: {mode!r}"
            )

        out_path = rdir / "cite_audit.json"
        persistence.atomic_write_json(out_path, res)
        return {
            **res,
            "mode": action,
            "policy": policy,
            "cite_audit_path": str(out_path),
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def run_external_search(
    run_dir: str | None = None,
    mode: str = "topical",
    queries: Sequence[str] | None = None,
    cutoff_date: str | None = None,
    seed_ids: Sequence[str] | None = None,
    max_results: int = 10,
    verify_identifiers: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Runs cutoff-enforced topical discovery or verifies suggested citations.

    Args:
      run_dir: Optional run directory to persist discovery output.
      mode: ``"topical"``, ``"baselines"``, ``"history"``,
        ``"expand_citations"``, or ``"verify_suggestions"``.
      queries: Free-text topic queries.
      cutoff_date: Optional ``YYYY`` or ``YYYY-MM-DD`` temporal cutoff.
      seed_ids: OpenAlex work IDs for ``expand_citations``.
      max_results: Per-query maximum results.
      verify_identifiers: Identifiers to verify via ``cite-check`` when
        ``mode="verify_suggestions"``.

    Returns:
      Structured discovery or verification dictionary.
    """
    try:
        normalized = mode.strip().lower()
        if normalized == "verify_suggestions":
            result = literature_search.verify_suggestions(
                verify_identifiers or ()
            )
        else:
            result = literature_search.run_topical_search(
                mode=normalized,
                queries=queries,
                cutoff_date=cutoff_date,
                seed_ids=seed_ids,
                max_results=max_results,
            )
        if run_dir is not None:
            rdir = persistence.ensure_run_dir(run_dir)
            out_path = rdir / f"external_search_{normalized}.json"
            persistence.atomic_write_json(out_path, result)
            result = {**result, "output_path": str(out_path)}
        return result
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def prepare_stage_packets(
    run_dir: str,
    stage: str,
    batch_size: int | None = None,
    extra_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compiles immutable quarantined worker packets for any review stage.

    Args:
      run_dir: Run directory containing ingested artifacts.
      stage: Stage name in ``prompts.STAGE_NAMES``.
      batch_size: Optional verifier batch-size override.
      extra_context: Optional stage-specific context mapping.

    Returns:
      Dictionary with ``ok``, ``stage``, ``packet_count``, ``packets_path``,
      and ``packets``.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        merged_extra = dict(extra_context) if extra_context is not None else {}
        if stage == "skeptical_verifier" and not merged_extra.get(
            "verifier_batches"
        ):
            saved_batches = _read_optional_json(rdir / "verifier_batches.json")
            if saved_batches and isinstance(
                saved_batches.get("verifier_batches"), list
            ):
                merged_extra["verifier_batches"] = saved_batches[
                    "verifier_batches"
                ]
        return prompts.prepare_stage_packets(
            run_dir=rdir,
            stage=stage,
            batch_size=batch_size,
            extra_context=merged_extra or None,
        )
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def _resolve_stage_engine(
    run_config: Mapping[str, Any] | None,
    *,
    backend: str | None,
    model: str | None,
    effort: str | None,
    api_base: str | None,
    supports_vision: bool | None,
    mock_responses: Sequence[str] | None,
    dry_run: bool,
) -> llm.LLMEngine:
    """Constructs the stage ``LLMEngine`` from overrides or ``run_config``."""
    cfg = run_config or {}
    cfg_backends = [
        item
        for item in (cfg.get("backends") or ())
        if isinstance(item, Mapping) and item.get("backend")
    ]
    matched_spec: Mapping[str, Any] = {}
    if backend is not None:
        req_b = str(backend).strip().lower()
        for spec in cfg_backends:
            if str(spec.get("backend") or "").strip().lower() == req_b:
                matched_spec = spec
                break
        raw_backend = "mock" if dry_run else str(backend)
    elif dry_run:
        raw_backend = "mock"
    elif cfg.get("backend"):
        raw_backend = str(cfg["backend"])
    elif cfg_backends:
        matched_spec = cfg_backends[0]
        raw_backend = str(matched_spec["backend"])
    else:
        raw_backend = "agy"

    eff_effort = (
        effort
        if effort is not None
        else (
            cfg.get("effort")
            if cfg.get("effort") is not None
            else matched_spec.get("effort")
        )
    )
    eff_model = (
        model
        if model is not None
        else (
            cfg.get("model")
            if cfg.get("model") is not None
            else matched_spec.get("model")
        )
    )
    eff_api_base = (
        api_base
        if api_base is not None
        else (
            cfg.get("api_base")
            if cfg.get("api_base") is not None
            else matched_spec.get("api_base")
        )
    )
    timeout_s = llm.recommended_timeout_for_effort(
        str(eff_effort) if eff_effort is not None else None
    )
    backend_cfg = llm.BackendConfig(
        backend=str(raw_backend),
        model=str(eff_model) if eff_model is not None else None,
        effort=str(eff_effort) if eff_effort is not None else None,
        timeout_seconds=timeout_s,
        api_base=str(eff_api_base) if eff_api_base is not None else None,
        supports_vision=supports_vision,
        mock_responses=(
            tuple(str(item) for item in mock_responses)
            if mock_responses is not None
            else ()
        ),
    )
    return llm.create_engine(backend_cfg)


def run_review_stage(
    run_dir: str,
    stage: str,
    backend: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    api_base: str | None = None,
    max_workers: int = 4,
    supports_vision: bool | None = None,
    mock_responses: Sequence[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Executes prepared stage packets via nested CLI/HTTP workers in parallel.

    Args:
      run_dir: Run directory containing prepared stage packets.
      stage: Stage name in ``prompts.STAGE_NAMES``.
      backend: Optional backend override (``agy``, ``claude``, ``codex``,
        ``openai``, or ``mock``).
      model: Optional model identifier override.
      effort: Optional reasoning effort override.
      api_base: Optional OpenAI-compatible HTTP endpoint URL.
      max_workers: Concurrent worker thread count.
      supports_vision: Optional explicit multimodal capability override.
      mock_responses: Optional scripted responses when using ``mock`` backend.
      dry_run: If True, runs offline against ``MockLLMEngine``.

    Returns:
      Dictionary summarizing completed packets, checkpoint path, results, and
      any packets requiring host-native vision (``needs_host_vision_packets``).
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        packets_path = rdir / "packets" / f"stage_{stage}.json"
        if not packets_path.is_file():
            prepared = prepare_stage_packets(run_dir=str(rdir), stage=stage)
            if not prepared.get("ok"):
                return prepared
            packets = list(prepared.get("packets") or ())
        else:
            raw_packets = persistence.read_json(packets_path)
            packets = (
                list(raw_packets.get("packets") or ())
                if isinstance(raw_packets, Mapping)
                else []
            )

        run_cfg = _read_optional_json(
            persistence.run_file_path(rdir, "run_config")
        )
        engine = _resolve_stage_engine(
            run_cfg,
            backend=backend,
            model=model,
            effort=effort,
            api_base=api_base,
            supports_vision=supports_vision,
            mock_responses=mock_responses,
            dry_run=dry_run,
        )

        work_items: list[tuple[llm.LLMEngine, llm.LLMRequest]] = []
        for pkt in packets:
            img_paths = tuple(
                pathlib.Path(str(p))
                for p in (pkt.get("image_paths") or ())
                if p
            )
            req = llm.LLMRequest(
                prompt=str(pkt.get("user_prompt") or ""),
                system_prompt=str(
                    pkt.get("system_prompt") or llm.DEFAULT_SYSTEM_PROMPT
                ),
                json_schema=pkt.get("json_schema"),
                image_paths=img_paths,
                timeout_seconds=pkt.get("timeout_seconds"),
                effort=pkt.get("effort"),
                metadata={
                    "packet_id": pkt.get("packet_id"),
                    "stage": stage,
                    "role": pkt.get("role"),
                    **(pkt.get("metadata") or {}),
                },
            )
            work_items.append((engine, req))

        responses = llm.run_parallel_requests(
            work_items, max_workers=max_workers
        )
        results: list[dict[str, Any]] = []
        host_vision_packets: list[dict[str, Any]] = []
        for pkt, resp in zip(packets, responses):
            entry = {
                "packet_id": pkt.get("packet_id"),
                "role": pkt.get("role"),
                "response": resp.to_dict(),
            }
            results.append(entry)
            if resp.needs_host_vision:
                host_vision_packets.append(
                    {
                        "packet_id": pkt.get("packet_id"),
                        "role": pkt.get("role"),
                        "image_paths": list(pkt.get("image_paths") or ()),
                    }
                )

        ckpt_dir = persistence.ensure_run_subdir(rdir, "checkpoints")
        ckpt_path = ckpt_dir / f"stage_{stage}.json"
        checkpoint_payload = {
            "stage": stage,
            "backend": engine.name,
            "total": len(packets),
            "completed": len(results) - len(host_vision_packets),
            "needs_host_vision_count": len(host_vision_packets),
            "results": results,
        }
        persistence.atomic_write_json(ckpt_path, checkpoint_payload)
        return {
            "ok": True,
            "stage": stage,
            "backend": engine.name,
            "checkpoint_path": str(ckpt_path),
            "total": len(packets),
            "completed": len(results) - len(host_vision_packets),
            "needs_host_vision_count": len(host_vision_packets),
            "needs_host_vision_packets": host_vision_packets,
            "results": results,
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def _collect_candidates_from_checkpoints(
    run_dir: pathlib.Path,
) -> list[dict[str, Any]]:
    """Extracts candidate findings from saved finder-stage checkpoints."""
    ckpt_dir = run_dir / "checkpoints"
    if not ckpt_dir.is_dir():
        return []
    collected: list[dict[str, Any]] = []
    for path in sorted(ckpt_dir.glob("stage_*.json")):
        if path.name in {
            "stage_skeptical_verifier.json",
            "stage_synthesis.json",
            "stage_opt_in_scoring.json",
        }:
            continue
        raw = _read_optional_json(path)
        if not raw:
            continue
        for item in raw.get("results") or ():
            if not isinstance(item, Mapping):
                continue
            resp = item.get("response") or {}
            parsed = (
                resp.get("parsed_json") if isinstance(resp, Mapping) else None
            )
            if isinstance(parsed, Mapping) and isinstance(
                parsed.get("findings"), list
            ):
                for finding in parsed["findings"]:
                    if isinstance(finding, Mapping):
                        collected.append(dict(finding))
            elif isinstance(parsed, Mapping) and "finding_id" in parsed:
                collected.append(dict(parsed))
    return collected


def _collect_verifier_results_from_checkpoint(
    run_dir: pathlib.Path,
) -> list[dict[str, Any]]:
    """Extracts verifier batch outputs from ``stage_skeptical_verifier``."""
    raw = _read_optional_json(
        run_dir / "checkpoints" / "stage_skeptical_verifier.json"
    )
    if not raw:
        return []
    batches: list[dict[str, Any]] = []
    for item in raw.get("results") or ():
        if not isinstance(item, Mapping):
            continue
        resp = item.get("response") or {}
        parsed = resp.get("parsed_json") if isinstance(resp, Mapping) else None
        if isinstance(parsed, Mapping) and isinstance(
            parsed.get("decisions"), list
        ):
            batches.append(dict(parsed))
    return batches


def validate_ledger(
    run_dir: str,
    candidates: Sequence[Mapping[str, Any]] | None = None,
    verifier_results: Sequence[Mapping[str, Any]] | None = None,
    mode: str | None = None,
    strict_anchors: bool = True,
    batch_size: int | None = None,
    repo_path: str | None = None,
    audit_coverage: Mapping[str, Any] | None = None,
    disagreements: Sequence[Mapping[str, Any]] | None = None,
    unverified_gaps: Sequence[str] | None = None,
    summary_of_work: str | None = None,
    write_ledger: bool = True,
) -> dict[str, Any]:
    """Validates anchors/contracts, clusters candidates, builds ``ledger.json``.

    Args:
      run_dir: Run directory holding ingested artifacts and checkpoints.
      candidates: Optional explicit candidate findings; auto-collected from
        stage checkpoints if omitted.
      verifier_results: Optional Skeptical Verifier batch decisions; auto-loaded
        from ``checkpoints/stage_skeptical_verifier.json`` when present.
      mode: Optional operating mode override.
      strict_anchors: Whether anchor mismatches reject candidate findings.
      batch_size: Optional verifier batch size override.
      repo_path: Optional companion repo path for ``code_file`` anchor checks.
      audit_coverage: Optional audit coverage summary fields.
      disagreements: Optional preserved persona disagreements.
      unverified_gaps: Optional explicit offline/inaccessible verification gaps.
      summary_of_work: Optional custom manuscript summary.
      write_ledger: Whether to persist ``ledger.json`` immediately.

    Returns:
      Dictionary containing clustering stats, ``verifier_batches``, and (when
      ``write_ledger=True``) the written ``ledger`` and ``verified_findings``.
    """
    try:
        rdir = persistence.ensure_run_dir(run_dir)
        run_cfg = _read_optional_json(
            persistence.run_file_path(rdir, "run_config")
        )
        doc_map = _read_optional_json(
            persistence.run_file_path(rdir, "document_map")
        )
        vis_manifest = _read_optional_json(
            persistence.run_file_path(rdir, "visual_manifest")
        )
        code_manifest = _read_optional_json(
            persistence.run_file_path(rdir, "code_audit_manifest")
        )
        eff_mode = mode or str(
            (run_cfg or {}).get("mode") or config.DEFAULT_MODE
        )
        eff_repo = repo_path or (run_cfg or {}).get("code_dir")

        resolved_candidates = (
            [dict(item) for item in candidates]
            if candidates is not None
            else _collect_candidates_from_checkpoints(rdir)
        )
        clustered = ledger.validate_and_cluster_findings(
            resolved_candidates,
            mode=eff_mode,
            doc_map=doc_map,
            visual_manifest=vis_manifest,
            code_manifest=code_manifest,
            repo_path=eff_repo,
            strict_anchors=strict_anchors,
            batch_size=batch_size,
        )
        batches_path = rdir / "verifier_batches.json"
        persistence.atomic_write_json(
            batches_path,
            {
                "mode": eff_mode,
                "verifier_batches": clustered["verifier_batches"],
            },
        )

        resolved_verifiers = (
            [dict(item) for item in verifier_results]
            if verifier_results is not None
            else _collect_verifier_results_from_checkpoint(rdir)
        )

        written_ledger: dict[str, Any] | None = None
        if write_ledger:
            written_ledger = ledger.apply_verifier_results(
                run_dir=rdir,
                clusters=clustered["clusters"],
                verifier_batches_results=resolved_verifiers,
                doc_map=doc_map,
                run_config=run_cfg,
                audit_coverage=(
                    dict(audit_coverage) if audit_coverage is not None else None
                ),
                disagreements=(
                    [dict(item) for item in disagreements]
                    if disagreements is not None
                    else None
                ),
                unverified_gaps=(
                    list(unverified_gaps)
                    if unverified_gaps is not None
                    else None
                ),
                summary_of_work=summary_of_work,
            )

        return {
            "ok": True,
            "run_dir": str(rdir),
            "mode": eff_mode,
            "valid_count": len(clustered["valid_candidates"]),
            "rejected_count": len(clustered["rejected_candidates"]),
            "rejected_candidates": clustered["rejected_candidates"],
            "cluster_count": len(clustered["clusters"]),
            "verifier_batch_count": len(clustered["verifier_batches"]),
            "verifier_batches": clustered["verifier_batches"],
            "verifier_batches_path": str(batches_path),
            "anchor_stats": clustered["anchor_stats"],
            "ledger_path": (
                str(persistence.run_file_path(rdir, "ledger"))
                if written_ledger is not None
                else None
            ),
            "verified_findings": (
                written_ledger["verified_findings"]
                if written_ledger is not None
                else []
            ),
            "ledger": written_ledger,
        }
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def synthesize_report(
    run_dir: str,
    include_scoring: bool = False,
    rubric_name: str | None = None,
    persona_scores: Sequence[Mapping[str, Any]] | None = None,
    max_comments: int = config.DEFAULT_MAX_ANCHORED_COMMENTS,
    review_format: str | None = None,
    custom_format_instructions: str | None = None,
) -> dict[str, Any]:
    """Synthesizes ``review.md``, ``anchored_comments.json``, and scorecard.

    Args:
      run_dir: Run directory containing verified ``ledger.json``.
      include_scoring: Whether to compute opt-in post-ledger venue scorecard.
      rubric_name: Optional venue rubric slug (default ``"iclr_neurips"``).
      persona_scores: Optional persona score inputs for scorecard computation.
      max_comments: Maximum anchored comments (default 300).
      review_format: Output format (``"default"``, ``"technical_ledger"``, or
        ``"custom"``); defaults to ``run_config.json`` or ``"default"``.
      custom_format_instructions: Optional user-provided format layout guide.

    Returns:
      Dictionary with ``ok``, ``review_path``, ``anchored_comments_path``,
      ``scorecard_path``, ``comment_count``, ``severity_counts``,
      ``overview_assessment``, ``review_format``, and ``scorecard``.
    """
    try:
        return synthesis.synthesize_report(
            run_dir=run_dir,
            include_scoring=include_scoring,
            rubric_name=rubric_name,
            persona_scores=(
                [dict(item) for item in persona_scores]
                if persona_scores is not None
                else None
            ),
            max_comments=max_comments,
            review_format=review_format,
            custom_format_instructions=custom_format_instructions,
        )
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


def triage_finding(
    run_dir: str,
    finding_id: str,
    action: str,
    rationale: str = "",
    evidence_note: str = "",
    artifact_ref: str | None = None,
    revised_doc_path: str | None = None,
) -> dict[str, Any]:
    """Applies a stateful HITL triage action to a verified finding.

    Args:
      run_dir: Run directory containing ``ledger.json``.
      finding_id: Verified finding ``cluster_id`` (e.g., ``"F-001"``).
      action: ``"accept"``, ``"mark_fixed"``, ``"dispute"``, ``"defer"``, or
        ``"wont_fix"``.
      rationale: Optional short explanation.
      evidence_note: Concrete evidence required to substantiate a dispute.
      artifact_ref: Optional artifact/diff reference supporting a dispute.
      revised_doc_path: Optional revised manuscript path for diff-aware scope.

    Returns:
      Updated triage entry and ``resulting_state`` (anti-sycophancy transitions
      unsubstantiated disputes to ``DISPUTED_UNSUBSTANTIATED``).
    """
    try:
        return triage.apply_triage_action(
            run_dir=run_dir,
            finding_id=finding_id,
            action=action,
            rationale=rationale,
            evidence_note=evidence_note,
            artifact_ref=artifact_ref,
            revised_doc_path=revised_doc_path,
        )
    except (exceptions.DeepReviewError, ValueError, OSError) as error:
        return _error_payload(error)


# ---------------------------------------------------------------------------
# Static 14-Tool Registry & Dispatchers
# ---------------------------------------------------------------------------

TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "ping": ping,
    "list_models": list_models,
    "get_review_questionnaire": get_review_questionnaire,
    "configure_review": configure_review,
    "ingest_document": ingest_document,
    "render_visuals": render_visuals,
    "audit_code_seams": audit_code_seams,
    "run_cite_audit": run_cite_audit,
    "run_external_search": run_external_search,
    "prepare_stage_packets": prepare_stage_packets,
    "run_review_stage": run_review_stage,
    "validate_ledger": validate_ledger,
    "synthesize_report": synthesize_report,
    "triage_finding": triage_finding,
}


def dispatch(
    tool_name: str,
    arguments: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatches a public tool call by name with JSON-serializable kwargs.

    Args:
      tool_name: Registered tool name in :data:`TOOLS`.
      arguments: Optional keyword-argument mapping.

    Returns:
      Tool response dictionary with boolean ``ok`` key.
    """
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
    """Instantiates and registers all 14 tools on ``mcp`` 2.x or 1.x.

    Returns:
      Configured ``MCPServer`` or ``FastMCP`` instance.

    Raises:
      exceptions.DeepReviewError: If the optional ``mcp`` SDK is not installed.
    """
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
            app = server_cls("deep-review")
            for fn in TOOLS.values():
                app.tool()(fn)
            return app
    raise exceptions.DeepReviewError(
        "The `mcp` package is not installed. Run mcp/setup_mcp.sh, or use "
        "CLI mode: server.py call <tool> '<json>'",
        code="mcp_unavailable",
    )


def run_mcp_server() -> None:
    """Runs the ``deep-review`` MCP stdio server."""
    try:
        app = create_mcp_server()
    except exceptions.DeepReviewError as error:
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
    """Executes one tool call in zero-MCP CLI JSON mode.

    Args:
      argv: CLI arguments after the script name.

    Returns:
      Exit status (``0`` on success, ``1`` on failure or invalid usage).
    """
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
            f"unknown tool {unknown!r} — one of: {', '.join(TOOLS)}",
            file=sys.stderr,
        )
        return 1
    try:
        raw_kwargs = json.loads(argv[2]) if len(argv) >= 3 else {}
    except json.JSONDecodeError as error:
        print(f"invalid JSON args: {error}", file=sys.stderr)
        return 1
    if not isinstance(raw_kwargs, dict):
        print("tool arguments must decode to a JSON object", file=sys.stderr)
        return 1

    result = dispatch(argv[1], raw_kwargs)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if result.get("ok") is not False else 1
