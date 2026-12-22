"""Regression tests for deep-review v0.2: Claude config, PDF lines, format."""

from __future__ import annotations

import pathlib
import sys

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from deep_review_engine import api  # noqa: E402
from deep_review_engine import config  # noqa: E402
from deep_review_engine import ingest  # noqa: E402
from deep_review_engine import pdf_line_numbers  # noqa: E402
from deep_review_engine import persistence  # noqa: E402
from deep_review_engine import questionnaire  # noqa: E402
from deep_review_engine import synthesis  # noqa: E402
from deep_review_engine.llm import discovery  # noqa: E402


def _make_pdf(path: pathlib.Path, page_lines: list[list[str]]) -> pathlib.Path:
    pypdf_mod = pytest.importorskip("pypdf")
    generic = pytest.importorskip("pypdf.generic")

    writer = pypdf_mod.PdfWriter()
    font_dict = generic.DictionaryObject(
        {
            generic.NameObject("/Type"): generic.NameObject("/Font"),
            generic.NameObject("/Subtype"): generic.NameObject("/Type1"),
            generic.NameObject("/BaseFont"): generic.NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font_dict)

    for lines in page_lines:
        page = writer.add_blank_page(width=612, height=792)
        page[generic.NameObject("/Resources")] = generic.DictionaryObject(
            {
                generic.NameObject("/Font"): generic.DictionaryObject(
                    {generic.NameObject("/F1"): font_ref}
                )
            }
        )
        ops = ["BT", "/F1 10 Tf"]
        y = 740
        for line in lines:
            esc = (
                line.replace("\\", "\\\\")
                .replace("(", "\\(")
                .replace(")", "\\)")
            )
            ops.append(f"1 0 0 1 72 {y} Tm ({esc}) Tj")
            y -= 16
        ops.append("ET")
        stream = generic.DecodedStreamObject()
        stream.set_data(("\n".join(ops) + "\n").encode("latin-1"))
        page[generic.NameObject("/Contents")] = writer._add_object(stream)

    with path.open("wb") as handle:
        writer.write(handle)
    return path


def test_resolve_stage_engine_uses_run_config_backends_list():
    run_cfg = {
        "mode": "standard",
        "backends": [
            {
                "backend": "claude",
                "model": "sonnet",
                "effort": "high",
                "timeout_seconds": 240,
            }
        ],
    }
    engine = api._resolve_stage_engine(
        run_cfg,
        backend=None,
        model=None,
        effort=None,
        api_base=None,
        supports_vision=None,
        mock_responses=None,
        dry_run=False,
    )
    assert engine.backend_type == "claude"
    assert engine.model_id == "sonnet"


def test_questionnaire_asks_review_format_and_captures_custom_text(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("RESEARCH_HARNESS_PROFILE", str(tmp_path / "no_prof"))
    monkeypatch.delenv("DEEP_REVIEW_PROFILE_DIR", raising=False)
    doc = tmp_path / "paper.md"
    doc.write_text("# Title\n\n## 1 Intro\nBody text here.\n", encoding="utf-8")

    menu = questionnaire.get_review_questionnaire(
        str(doc),
        round_number=1,
        discover_live_models=False,
    )
    q_ids = [q["id"] for q in menu["rounds"][0]["questions"]]
    assert "review_format" in q_ids
    fmt_q = next(
        q for q in menu["rounds"][0]["questions"] if q["id"] == "review_format"
    )
    assert fmt_q["options"][0]["id"] == "default"
    assert fmt_q["options"][0]["label"].startswith("(Recommended) ")
    assert all(opt["id"].lower() != "other" for opt in fmt_q["options"])

    # Free-text custom review format typed by user maps cleanly to custom.
    custom_text = (
        "One-line verdict, then 3 bullet strengths and numbered issues"
    )
    cfg = questionnaire.configure_review(
        tmp_path / "run_custom",
        doc,
        selections={"review_format": custom_text},
        dry_run=True,
    )
    assert cfg["run_config"]["review_format"] == "custom"
    assert cfg["run_config"]["custom_format_instructions"] == custom_text


def test_questionnaire_round2_flags_unauthenticated_claude(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("RESEARCH_HARNESS_PROFILE", str(tmp_path / "no_prof"))
    monkeypatch.delenv("DEEP_REVIEW_PROFILE_DIR", raising=False)
    monkeypatch.setattr(
        questionnaire,
        "_detect_available_cli_backends",
        lambda: ["claude", "codex"],
    )
    monkeypatch.setattr(
        discovery,
        "probe_backend_auth",
        lambda name, **kw: (
            (False, "unauthenticated", "Claude login expired; run login.")
            if name == "claude"
            else (True, "ok", "Logged in")
        ),
    )
    monkeypatch.setattr(
        discovery,
        "discover_models",
        lambda backend=None, **kw: {
            backend or "codex": [
                discovery.ModelInfo(
                    backend=backend or "codex",
                    model_id="default",
                    display_name="Default",
                    supported_efforts=("medium",),
                    default_effort="medium",
                    source="test",
                    is_user_default=True,
                )
            ]
        },
    )
    menu = questionnaire.get_review_questionnaire(
        round_number=2,
        selected_backends=["codex"],
        discover_live_models=True,
    )
    b_q = next(
        q for q in menu["rounds"][0]["questions"] if q["id"] == "backends"
    )
    claude_opt = next(o for o in b_q["options"] if o["id"] == "claude")
    codex_opt = next(o for o in b_q["options"] if o["id"] == "codex")
    assert claude_opt["recommended"] is False
    assert "unauthenticated" in claude_opt["label"].lower()
    assert codex_opt["recommended"] is True


def test_pdf_detects_printed_line_numbers_and_strips_margin_digits(tmp_path):
    # Also tests pypdfium2 U+FFFE hyphenation splitting.
    pages = [
        (
            1,
            "1 Abstract title line one\n"
            "2 Second title line\n"
            "3 Understanding galaxy evolution requires measurements\n"
            "4 Learning cross-modal repre\ufffe5 sentations between spectra\n"
            "6 We construct a dataset of galaxies and quasars\n"
            "7 Additional evaluation line seven for testing\n"
            "8 Final summary line eight on page one\n",
        )
    ]
    res = pdf_line_numbers.detect_printed_line_numbers(pages)
    assert res["has_printed_line_numbers"] is True
    assert res["mode"] == "printed"
    assert res["detected_count"] >= 7
    texts = [t for t, _, _ in res["mapped_lines"]]
    nums = [n for _, n, _ in res["mapped_lines"]]
    assert all("\ufffe" not in t for t in texts)
    assert "repre-" in texts[3]
    assert texts[4].startswith("sentations")
    assert nums[:8] == [1, 2, 3, 4, 5, 6, 7, 8]

    # Full PDF ingest on a printed-line-number PDF skips superimposition.
    pdf_path = _make_pdf(
        tmp_path / "printed.pdf",
        [
            [
                "1 Introduction to Photometric Redshifts",
                "2 We study post-hoc ensemble estimators on real surveys.",
                "3 Prior work compares template and machine-learning codes.",
                "4 We evaluate five heterogeneous estimators on DP1 data.",
                "5 Reliability weighting reduces scatter and outlier rate.",
                "6 Section two describes the experimental setup in detail.",
                "7 Section three presents the empirical benchmark results.",
            ]
        ],
    )
    run_dir = tmp_path / "run_printed"
    dmap = ingest.ingest_document(pdf_path, run_dir=run_dir)
    assert dmap.line_numbering["has_printed_line_numbers"] is True
    assert dmap.line_numbering["mode"] == "printed"
    assert dmap.line_numbering["numbered_pdf_path"] is None
    assert not (run_dir / "numbered_manuscript.pdf").exists()


def test_pdf_superimposes_line_numbers_when_absent(tmp_path):
    pdf_path = _make_pdf(
        tmp_path / "unnumbered.pdf",
        [
            [
                "1 Introduction",
                "Photometric redshifts are critical for wide-field surveys.",
                "We compare five distinct estimators on Rubin DP1 catalogs.",
                "Results show lower scatter across the benchmark sample.",
            ]
        ],
    )
    orig_bytes = pdf_path.read_bytes()
    run_dir = tmp_path / "run_unnumbered"
    dmap = ingest.ingest_document(pdf_path, run_dir=run_dir)

    assert dmap.line_numbering["has_printed_line_numbers"] is False
    assert dmap.line_numbering["mode"] == "superimposed"
    numbered_path = pathlib.Path(dmap.line_numbering["numbered_pdf_path"])
    assert numbered_path.is_file()
    assert numbered_path.name == "numbered_manuscript.pdf"
    # Original input PDF must never be modified.
    assert pdf_path.read_bytes() == orig_bytes
    assert dmap.line_numbering["lines_stamped"] >= 3


def test_default_referee_format_6level_score_confidence_and_sections(tmp_path):
    run_dir = tmp_path / "ref_run"
    persistence.ensure_run_dir(run_dir)
    ledger = {
        "schema_version": "1.0.0",
        "document_fingerprint": "1234567890abcdef",
        "doc_type": "paper",
        "operating_mode": "standard",
        "execution_mode": "hybrid",
        "cutoff_date": None,
        "summary_of_work": (
            "This paper benchmarks post-hoc ensemble methods for photometric "
            "redshift estimation on Rubin Observatory DP1 data."
        ),
        "strengths": [
            "Evaluates five genuinely heterogeneous base photo-z estimators."
        ],
        "weaknesses": [
            "Outcome-conditioned PIT uniformity testing is statistically "
            "invalid."
        ],
        "line_numbering": {
            "has_printed_line_numbers": True,
            "mode": "printed",
            "numbering_scope": "continuous",
        },
        "audit_coverage": {
            "segments_reviewed": 4,
            "segments_total": 4,
            "personas_completed": ["method_theory_skeptic"],
            "visual_pages_checked": 10,
            "code_files_checked": 0,
            "cite_check_status": "ran_exploratory",
            "external_search_status": "ran_live_apis",
            "verifier_batches_run": 2,
        },
        "verified_findings": [
            {
                "cluster_id": "F-001",
                "verdict": "CONFIRMED",
                "final_severity": "CRITICAL",
                "category": "statistical_or_uq_flaw",
                "title": "Invalid outcome-conditioned PIT test on z_spec < 0.5",
                "anchor": {
                    "location_type": "text_lines",
                    "file_path": None,
                    "section_label": "Section 3.4",
                    "page_number": 15,
                    "first_line": 1543,
                    "last_line": 1554,
                    "coordinate_tag": "s8.p2.sent1",
                    "figure_or_table_id": None,
                    "exact_quote": "PIT distributions consistent with uniform",
                    "prefix": None,
                    "suffix": None,
                },
                "claim_under_review": "Table 2 tests PIT uniformity on z<0.5.",
                "failure_mechanism": (
                    "Conditioning on realized target z_spec < 0.5 breaks "
                    "PIT uniformity even for an exact Bayes-optimal CDF."
                ),
                "evidence": {
                    "evidence_type": "internal_derivation",
                    "summary": "Analytical KS derivation verified.",
                    "references": [],
                },
                "minimal_fix": "Use predictor-defined subsets z_phot < 0.5.",
                "suggested_edit": None,
                "raising_agents": ["method_theory_skeptic"],
                "member_finding_ids": ["c1"],
                "verification": {
                    "verifier_batch_id": "vb_01",
                    "anchor_verified": True,
                    "anchor_validation_mode": "verbatim_substring",
                    "disproof_attempt": "Checked global vs subset PIT.",
                    "tool_check_ran": "python_sympy",
                    "severity_adjusted_from": None,
                    "rationale": "Theorem violation confirmed.",
                },
            },
            {
                "cluster_id": "F-002",
                "verdict": "CONFIRMED",
                "final_severity": "MINOR",
                "category": "layout_or_hygiene",
                "title": "Typo in section pointer and clipped Fig. 6 error bar",
                "anchor": {
                    "location_type": "text_lines",
                    "file_path": None,
                    "section_label": "Section 3.5",
                    "page_number": 17,
                    "first_line": 1785,
                    "last_line": 1791,
                    "coordinate_tag": "s9.p4.sent2",
                    "figure_or_table_id": None,
                    "exact_quote": "(Section 3.2)",
                    "prefix": None,
                    "suffix": None,
                },
                "claim_under_review": "Pointer refers to Section 3.2.",
                "failure_mechanism": (
                    "Points to Section 3.2 instead of Section 3.3 and Fig. 6 "
                    "clips the lower error bar at -0.100."
                ),
                "evidence": {
                    "evidence_type": "visual_inspection",
                    "summary": "Confirmed on p. 17 and Fig. 6.",
                    "references": [],
                },
                "minimal_fix": "Change Section 3.2 to Section 3.3; widen ylim.",
                "suggested_edit": None,
                "raising_agents": ["clarity_prerequisite_reader"],
                "member_finding_ids": ["c2"],
                "verification": {
                    "verifier_batch_id": "vb_02",
                    "anchor_verified": True,
                    "anchor_validation_mode": "verbatim_substring",
                    "disproof_attempt": "Checked section numbering.",
                    "tool_check_ran": "visual_recheck",
                    "severity_adjusted_from": None,
                    "rationale": "Confirmed localized typo.",
                },
            },
        ],
        "refuted_candidates_count": 1,
        "disagreements": [],
        "unverified_gaps": ["No companion code repository was supplied."],
        "injection_warnings": [],
    }
    persistence.atomic_write_json(
        persistence.run_file_path(run_dir, "ledger"), ledger
    )

    out = synthesis.synthesize_report(run_dir)
    assert out["ok"] is True
    assert out["review_format"] == "default"

    ov = out["overview_assessment"]
    assert 1 <= ov["score"] <= 3  # Fatal-flaw ceiling for confirmed CRITICAL
    assert ov["label"] in {lbl for _, lbl, _ in config.OVERVIEW_SCORE_SCALE}
    assert 1 <= ov["confidence_score"] <= 5
    assert "No companion code repository" in ov["confidence_rationale"]

    md = persistence.read_text(out["review_path"])
    # Verify exact user-requested section ordering!
    idx_sum = md.index("## Summary")
    idx_str = md.index("### Strengths")
    idx_wk = md.index("### Weaknesses")
    idx_ov = md.index("## Overview Assessment")
    idx_maj = md.index("## Major Concerns")
    idx_min = md.index("## Minor Concerns")
    idx_app = md.index("## Verification Coverage Appendix")
    assert idx_sum < idx_str < idx_wk < idx_ov < idx_maj < idx_min < idx_app
    # Thematic heading + section & line numbers present!
    assert "### Mathematical & Statistical Rigor" in md
    assert "Section 3.4, p. 15, Lines 1543–1554" in md
    assert "Section 3.5, p. 17, Lines 1785–1791" in md
    assert "printed continuous PDF line numbers" in md

    # Legacy technical_ledger mode remains available on opt-in.
    legacy = synthesis.synthesize_report(
        run_dir, review_format="technical_ledger"
    )
    legacy_md = persistence.read_text(legacy["review_path"])
    assert "## Critical Findings (1)" in legacy_md
