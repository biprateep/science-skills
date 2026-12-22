"""Tests for PR #67 private profile resolution and symlink safety."""

from __future__ import annotations

import pathlib
import sys

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from deep_review_engine import exceptions  # noqa: E402
from deep_review_engine import persistence  # noqa: E402
from deep_review_engine import profiles  # noqa: E402


def _make_public_assets(root: pathlib.Path) -> pathlib.Path:
    assets = root / "assets"
    (assets / "personas" / "paper").mkdir(parents=True)
    (assets / "rubrics").mkdir(parents=True)
    persistence.atomic_write_yaml(
        assets / "profile.example.yaml",
        {
            "default_mode": "standard",
            "default_persona_pack": "paper",
            "defaults": {"cite_policy": "exploratory", "anonymize": False},
        },
    )
    (assets / "personas" / "paper" / "method_skeptic.md").write_text(
        "# Method Skeptic\n",
        encoding="utf-8",
    )
    persistence.atomic_write_yaml(
        assets / "rubrics" / "iclr_neurips.yaml",
        {"venue": "ICLR Public"},
    )
    return assets


def test_profile_fallback_to_example_when_no_private_dir(
    tmp_path,
    monkeypatch,
):
    assets = _make_public_assets(tmp_path)
    monkeypatch.delenv("DEEP_REVIEW_PROFILE_DIR", raising=False)
    monkeypatch.setenv(
        "RESEARCH_HARNESS_PROFILE",
        str(tmp_path / "does_not_exist"),
    )

    resolved = profiles.resolve_profile(assets_dir=assets)
    assert resolved["source"] == "example"
    assert resolved["linked"] is False
    assert resolved["resolved_dir"] is None
    assert resolved["values"]["default_mode"] == "standard"
    assert "paper" in resolved["public_persona_packs"]
    assert resolved["private_persona_packs"] == {}

    rubric = profiles.resolve_rubric_path("iclr_neurips", assets_dir=assets)
    assert rubric == assets / "rubrics" / "iclr_neurips.yaml"


def test_profile_precedence_and_layering(tmp_path, monkeypatch):
    assets = _make_public_assets(tmp_path)

    shared_root = tmp_path / "shared_profile"
    shared_dr = shared_root / "deep-review"
    (shared_dr / "personas" / "faculty_app").mkdir(parents=True)
    (shared_dr / "rubrics").mkdir(parents=True)
    persistence.atomic_write_yaml(
        shared_dr / "profile.yaml",
        {
            "default_mode": "exhaustive",
            "defaults": {"anonymize": True},
        },
    )
    persistence.atomic_write_yaml(
        shared_dr / "personas" / "faculty_app" / "pack.yaml",
        {"mode": "replace"},
    )
    (shared_dr / "personas" / "faculty_app" / "committee_a.md").write_text(
        "# Private Committee A\n",
        encoding="utf-8",
    )
    persistence.atomic_write_yaml(
        shared_dr / "rubrics" / "iclr_neurips.yaml",
        {"venue": "Private Override"},
    )

    monkeypatch.delenv("DEEP_REVIEW_PROFILE_DIR", raising=False)
    monkeypatch.setenv("RESEARCH_HARNESS_PROFILE", str(shared_root))

    resolved = profiles.resolve_profile(assets_dir=assets)
    assert resolved["source"] == "private"
    assert resolved["linked"] is False
    assert resolved["values"]["default_mode"] == "exhaustive"
    assert resolved["values"]["defaults"]["cite_policy"] == "exploratory"
    assert resolved["values"]["defaults"]["anonymize"] is True
    assert "faculty_app" in resolved["private_persona_packs"]
    assert resolved["private_persona_packs"]["faculty_app"]["mode"] == "replace"

    catalog = profiles.list_persona_packs(assets_dir=assets)
    assert "paper" in catalog
    assert "private:faculty_app" in catalog
    assert catalog["private:faculty_app"]["source"] == "private"

    rubric = profiles.resolve_rubric_path("iclr_neurips", assets_dir=assets)
    assert rubric == shared_dr / "rubrics" / "iclr_neurips.yaml"

    # Explicit $DEEP_REVIEW_PROFILE_DIR takes highest precedence.
    direct_dir = tmp_path / "direct_override"
    direct_dir.mkdir()
    persistence.atomic_write_yaml(
        direct_dir / "profile.yaml",
        {"default_mode": "fast"},
    )
    monkeypatch.setenv("DEEP_REVIEW_PROFILE_DIR", str(direct_dir))
    override_resolved = profiles.resolve_profile(assets_dir=assets)
    assert override_resolved["values"]["default_mode"] == "fast"
    assert override_resolved["profile_dir"] == str(direct_dir)


def test_profile_is_linked_handles_symlinked_shared_root(
    tmp_path,
    monkeypatch,
):
    assets = _make_public_assets(tmp_path)
    real_shared = tmp_path / "real_shared"
    (real_shared / "deep-review").mkdir(parents=True)
    persistence.atomic_write_yaml(
        real_shared / "deep-review" / "profile.yaml",
        {"default_mode": "fast"},
    )

    link_shared = tmp_path / "linked_shared"
    link_shared.symlink_to(real_shared)

    monkeypatch.delenv("DEEP_REVIEW_PROFILE_DIR", raising=False)
    monkeypatch.setenv("RESEARCH_HARNESS_PROFILE", str(link_shared))

    resolved = profiles.resolve_profile(assets_dir=assets)
    assert resolved["source"] == "private"
    assert resolved["linked"] is True
    assert resolved["resolved_dir"] == str(
        (real_shared / "deep-review").resolve()
    )


def test_profile_malformed_yaml_raises_profile_error(tmp_path, monkeypatch):
    assets = _make_public_assets(tmp_path)
    bad_dir = tmp_path / "bad_profile"
    bad_dir.mkdir()
    (bad_dir / "profile.yaml").write_text("- not-a-mapping\n", encoding="utf-8")

    monkeypatch.setenv("DEEP_REVIEW_PROFILE_DIR", str(bad_dir))
    with pytest.raises(exceptions.ProfileError):
        profiles.resolve_profile(assets_dir=assets)
