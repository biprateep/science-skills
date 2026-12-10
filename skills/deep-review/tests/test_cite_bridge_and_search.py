"""Unit tests for cite_bridge and thin cutoff-enforced literature_search."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from deep_review_engine import cite_bridge  # noqa: E402
from deep_review_engine import literature_search  # noqa: E402


def test_locate_sibling_cite_check_and_live_ping():
    cfg = cite_bridge.locate_cite_check()
    assert cfg is not None
    assert cfg.server_path.name == "server.py"
    assert cfg.server_path.is_file()

    bridge = cite_bridge.CiteCheckBridge(bridge_config=cfg)
    assert bridge.available is True
    ping_res = bridge.ping()
    assert ping_res.get("ok") is True
    assert ping_res.get("server") == "cite-check"


def test_cite_bridge_forward_compatible_extra_fields(monkeypatch, tmp_path):
    fake_server = tmp_path / "mcp" / "server.py"
    fake_server.parent.mkdir(parents=True)
    fake_server.write_text("# stub\n", encoding="utf-8")

    future_payload = {
        "ok": True,
        "verdict": "SUPPORTS",
        "evidence_tags": ["[s2, p4, sent3]"],
        "oa_source": "openalex_content_grobid",
        "new_v015_nested": {"confidence": 0.99, "extra": True},
    }

    def fake_run(cmd, timeout_seconds):
        assert cmd[2] == "call"
        assert cmd[3] == "find_passages"
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(future_payload),
            stderr="",
        )

    monkeypatch.setattr(cite_bridge, "_run_subprocess", fake_run)
    bridge = cite_bridge.CiteCheckBridge(skill_dir=tmp_path)
    result = bridge.find_passages("arXiv:2505.11855", ["claim 1"])
    assert result["ok"] is True
    assert result["evidence_tags"] == ["[s2, p4, sent3]"]
    assert result["oa_source"] == "openalex_content_grobid"
    assert result["new_v015_nested"]["confidence"] == 0.99


def test_cite_bridge_handles_missing_timeout_and_non_json(
    monkeypatch, tmp_path
):
    missing_bridge = cite_bridge.CiteCheckBridge(skill_dir=tmp_path / "absent")
    # Force unavailable even if sibling exists in repo by setting config=None.
    missing_bridge.config = None
    res_missing = missing_bridge.ping()
    assert res_missing["ok"] is False
    assert res_missing["available"] is False

    fake_server = tmp_path / "mcp" / "server.py"
    fake_server.parent.mkdir(parents=True)
    fake_server.write_text("# stub\n", encoding="utf-8")
    bridge = cite_bridge.CiteCheckBridge(skill_dir=tmp_path)

    def raise_timeout(cmd, timeout_seconds):
        raise subprocess.TimeoutExpired(cmd, timeout_seconds)

    monkeypatch.setattr(cite_bridge, "_run_subprocess", raise_timeout)
    res_timeout = bridge.verify_bib("refs.bib")
    assert res_timeout["ok"] is False
    assert res_timeout["timeout"] is True

    def bad_output(cmd, timeout_seconds):
        return subprocess.CompletedProcess(
            cmd, 1, stdout="not json", stderr="boom"
        )

    monkeypatch.setattr(cite_bridge, "_run_subprocess", bad_output)
    res_bad = bridge.extract_cites("paper.tex")
    assert res_bad["ok"] is False
    assert "boom" in res_bad["error"]


def test_decode_inverted_index_and_cutoff_validation():
    abstract = literature_search.decode_inverted_index(
        {"We": [0], "propose": [1], "a": [2, 5], "fast": [3], "method": [4]}
    )
    assert abstract == "We propose a fast method a"
    assert literature_search.decode_inverted_index(None) == ""
    assert literature_search.normalize_cutoff_date("2025") == "2025-12-31"
    assert literature_search.normalize_cutoff_date("2025-06-15") == "2025-06-15"
    assert literature_search.normalize_cutoff_date(None) is None
    with pytest.raises(ValueError):
        literature_search.normalize_cutoff_date("15-06-2025")


def test_search_openalex_enforces_cutoff_and_citation_expansion(monkeypatch):
    seen_urls = []

    def fake_get(url, provider, headers=None, timeout_seconds=15.0):
        seen_urls.append(url)
        return json.dumps(
            {
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.1000/pre",
                        "display_name": "Valid Pre-Cutoff Paper",
                        "publication_year": 2024,
                        "publication_date": "2024-05-01",
                        "cited_by_count": 42,
                        "abstract_inverted_index": {"Valid": [0], "paper": [1]},
                        "authorships": [{"author": {"display_name": "A. Doe"}}],
                        "primary_location": {
                            "source": {"display_name": "ICML"}
                        },
                    },
                    {
                        "id": "https://openalex.org/W2",
                        "doi": "https://doi.org/10.1000/leak",
                        "display_name": "Post-Cutoff Leak",
                        "publication_year": 2026,
                        "publication_date": "2026-02-01",
                        "cited_by_count": 999,
                    },
                ]
            }
        )

    monkeypatch.setattr(literature_search, "_http_get_text", fake_get)
    works = literature_search.search_openalex(
        query="automated peer review",
        cutoff_date="2025-06-01",
        sort="citations",
        seed_openalex_id="W999",
    )
    assert len(works) == 1
    assert works[0]["title"] == "Valid Pre-Cutoff Paper"
    assert works[0]["abstract"] == "Valid paper"
    assert works[0]["cited_by_count"] == 42
    assert works[0]["verified_via_cite_check"] is False
    assert "to_publication_date%3A2025-06-01" in seen_urls[0]
    assert "cites%3AW999" in seen_urls[0]
    assert "sort=cited_by_count%3Adesc" in seen_urls[0]


def test_search_arxiv_and_offline_gap_marker(monkeypatch):
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2401.00001v1</id>
        <title>Pre-cutoff ArXiv Paper</title>
        <summary>Compact summary text.</summary>
        <published>2024-01-10T00:00:00Z</published>
        <author><name>Jane Smith</name></author>
      </entry>
      <entry>
        <id>http://arxiv.org/abs/2609.99999v1</id>
        <title>Post-cutoff ArXiv Leak</title>
        <summary>Should be dropped.</summary>
        <published>2026-09-01T00:00:00Z</published>
        <author><name>Future Author</name></author>
      </entry>
    </feed>"""

    monkeypatch.setattr(
        literature_search,
        "_http_get_text",
        lambda url, provider, headers=None, timeout_seconds=15.0: xml,
    )
    entries = literature_search.search_arxiv(
        "peer review", cutoff_date="2025-01-01"
    )
    assert len(entries) == 1
    assert entries[0]["arxiv_id"] == "2401.00001v1"

    def fail_net(*args, **kwargs):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(literature_search, "_http_get_text", fail_net)
    offline = literature_search.run_topical_search(
        mode="topical",
        queries=["peer review"],
        cutoff_date="2025-01-01",
    )
    assert offline["ok"] is False
    assert offline["count"] == 0
    assert "[UNVERIFIED" in offline["unverified_gap"]


def test_verify_suggestions_delegates_to_cite_bridge(monkeypatch, tmp_path):
    fake_server = tmp_path / "mcp" / "server.py"
    fake_server.parent.mkdir(parents=True)
    fake_server.write_text("# stub\n", encoding="utf-8")
    bridge = cite_bridge.CiteCheckBridge(skill_dir=tmp_path)

    def fake_call(tool_name, arguments=None, timeout_seconds=None):
        assert tool_name == "resolve_citation"
        return {
            "ok": True,
            "results": [
                {
                    "identifier": "arXiv:2505.11855",
                    "resolved": True,
                    "title": "SPOT",
                },
                {"identifier": "doi:10.9999/fake", "resolved": False},
            ],
        }

    monkeypatch.setattr(bridge, "call_tool", fake_call)
    res = literature_search.verify_suggestions(
        ["arXiv:2505.11855", "doi:10.9999/fake"],
        bridge=bridge,
    )
    assert res["ok"] is False
    assert len(res["verified"]) == 1
    assert res["unresolved"] == ["doi:10.9999/fake"]
