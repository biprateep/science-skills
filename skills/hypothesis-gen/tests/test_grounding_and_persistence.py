"""Tests for literature grounding, cite-check filtering, data EDA, and I/O."""

from __future__ import annotations

import pathlib
import sys
from typing import Any

import pytest

_MCP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

from hypothesis_engine import exceptions  # noqa: E402
from hypothesis_engine import grounding  # noqa: E402
from hypothesis_engine import models  # noqa: E402
from hypothesis_engine import persistence  # noqa: E402


class _FakeCiteBridge(grounding.CiteCheckBridge):
    """Offline stub for CiteCheckBridge verifying a controlled set of IDs."""

    def __init__(self, valid_ids: set[str]) -> None:
        super().__init__(bridge_config=None)
        self._valid_ids = valid_ids

    @property
    def available(self) -> bool:
        return True

    def resolve_citation(self, identifier: Any) -> dict[str, Any]:
        ident = str(identifier)
        if ident in self._valid_ids:
            return {"ok": True, "status": "verified", "identifier": ident}
        return {"ok": False, "status": "not_found", "error": "unregistered"}


def test_atomic_persistence_and_jsonl_checkpoints(
    tmp_path: pathlib.Path,
) -> None:
    """Atomic JSON/JSONL writes, appends, and traversal guards work cleanly."""
    run_dir = persistence.ensure_run_dir(tmp_path / "run_01")
    jsonl_path = run_dir / "checkpoints" / "stage_gen.jsonl"
    persistence.atomic_write_jsonl(jsonl_path, [{"step": 1}, {"step": 2}])
    persistence.append_jsonl(jsonl_path, {"step": 3})
    loaded = persistence.read_jsonl(jsonl_path)
    assert [row["step"] for row in loaded] == [1, 2, 3]

    with pytest.raises(exceptions.PersistenceError):
        persistence.ensure_run_subdir(run_dir, "../escape")
    with pytest.raises(exceptions.PersistenceError):
        persistence.run_file_path(run_dir, "../../etc/passwd")


def test_cutoff_enforcement_and_zero_unverified_citations() -> None:
    """Cutoff filters post-cutoff papers and strips unverified citations."""
    papers = [
        {
            "identifier": "arXiv:2404.04326",
            "title": "Pre-cutoff Verified Paper",
            "year": 2024,
            "publication_date": "2024-04-06",
            "verified_via_cite_check": False,
        },
        {
            "identifier": "arXiv:2599.99999",
            "title": "Hallucinated Unverified Paper",
            "year": 2024,
            "publication_date": "2024-05-01",
            "verified_via_cite_check": False,
        },
        {
            "identifier": "doi:10.1038/post-cutoff",
            "title": "Post-cutoff Future Paper",
            "year": 2026,
            "publication_date": "2026-06-01",
            "verified_via_cite_check": True,
        },
    ]
    bridge = _FakeCiteBridge({"arXiv:2404.04326"})
    result = grounding.run_grounding_pipeline(
        queries=["hypothesis generation"],
        domain_adapter="general",
        cutoff_date="2025-01-01",
        offline=True,
        mock_papers=papers,
        verify_citations=True,
        bridge=bridge,
    )
    assert len(result["verified_citations"]) == 1
    assert result["verified_citations"][0]["identifier"] == "arXiv:2404.04326"
    assert result["verified_citations"][0]["verified_via_cite_check"] is True
    # Post-cutoff paper excluded during ingestion; hallucinated paper rejected.
    assert len(result["rejected_citations"]) == 1
    assert (
        result["rejected_citations"][0]["identifier"] == "arXiv:2599.99999"
    )


def test_decode_openalex_inverted_index() -> None:
    """OpenAlex inverted-index reconstruction restores original word order."""
    inverted = {"Dark": [0], "matter": [1], "halos": [2], "cool": [3]}
    assert grounding.decode_inverted_index(inverted) == "Dark matter halos cool"


def test_safe_tabular_eda_csv_and_json(tmp_path: pathlib.Path) -> None:
    """Tabular EDA accurately computes stats and Pearson correlations."""
    csv_path = tmp_path / "discovery.csv"
    csv_path.write_text(
        "temp_k,rate,regime\n"
        "100,2.0,low\n"
        "200,4.0,low\n"
        "300,6.0,mid\n"
        "400,8.0,high\n"
        "500,10.0,high\n",
        encoding="utf-8",
    )
    summary = grounding.summarize_tabular_dataset(csv_path)
    assert summary["rows_scanned"] == 5
    assert summary["column_count"] == 3
    assert summary["columns"]["temp_k"]["kind"] == "numeric"
    assert summary["columns"]["temp_k"]["mean"] == 300.0
    assert summary["columns"]["regime"]["kind"] == "categorical"
    assert summary["top_correlations"][0]["pearson_r"] == 1.0

    # Invalid cutoff format raises ValidationError.
    with pytest.raises(exceptions.ValidationError):
        models.validate_cutoff_date("2025/01/01")
