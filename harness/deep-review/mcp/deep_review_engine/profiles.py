"""PR #67 private profile loader for deep-review.

Resolution precedence (zero hardcoded personal paths):
1. ``$DEEP_REVIEW_PROFILE_DIR`` (explicit skill-specific override)
2. ``$RESEARCH_HARNESS_PROFILE/deep-review/`` (shared private profile root)
3. ``~/.research-harness/profile/deep-review/`` (default shared private root)

Inside the private profile directory:
- ``profile.yaml``: personal defaults merged over ``profile.example.yaml``
- ``personas/<pack>/*.md``: private persona packs (with optional ``pack.yaml``)
- ``rubrics/*.yaml``: optional private venue/committee scoring rubrics
"""

from __future__ import annotations

import os
import pathlib
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import persistence

PRIVATE_SUBFOLDER = "deep-review"
PROFILE_FILENAME = "profile.yaml"


def shared_profile_root() -> pathlib.Path:
    """Returns the shared private profile root directory (may not exist)."""
    override = os.environ.get("RESEARCH_HARNESS_PROFILE", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    return pathlib.Path.home() / ".research-harness" / "profile"


def private_profile_dir() -> pathlib.Path:
    """Returns the active deep-review private profile directory path.

    Checks ``$DEEP_REVIEW_PROFILE_DIR`` first, then
    ``$RESEARCH_HARNESS_PROFILE/deep-review/``, then
    ``~/.research-harness/profile/deep-review/``.

    Returns:
        ``pathlib.Path`` to the deep-review private profile folder (which may
        not exist on disk).
    """
    direct = os.environ.get("DEEP_REVIEW_PROFILE_DIR", "").strip()
    if direct:
        return pathlib.Path(direct).expanduser()
    return shared_profile_root() / PRIVATE_SUBFOLDER


def is_linked(path: pathlib.Path) -> bool:
    """Returns whether ``path`` reaches its directory through a symlink.

    Matches the symlink-safe check used across research-harness (true for a
    direct symlink and for a subfolder inside a symlinked shared profile).

    Args:
        path: Directory or file path to test.

    Returns:
        ``True`` if ``path`` exists and resolves to a different location than
        its absolute path.
    """
    return path.exists() and path.resolve() != path.absolute()


def deep_merge(
    base: dict[str, Any],
    override: dict[str, Any],
) -> dict[str, Any]:
    """Recursively merges ``override`` into a shallow copy of ``base``.

    Args:
        base: Default mapping.
        override: Higher-precedence mapping.

    Returns:
        New merged dictionary without mutating inputs.
    """
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def _load_yaml_mapping(path: pathlib.Path) -> dict[str, Any]:
    """Loads a YAML file and verifies its top-level value is a mapping."""
    if not path.is_file():
        return {}
    try:
        parsed = persistence.read_yaml(path)
    except exceptions.PersistenceError as exc:
        raise exceptions.ProfileError(
            f"Failed to load profile YAML {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise exceptions.ProfileError(
            f"Expected YAML mapping in {path}, got {type(parsed).__name__}.",
            details={"path": str(path)},
        )
    return parsed


def _discover_persona_packs(root: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Discovers ``<pack>/*.md`` persona directories under ``root``."""
    packs: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return packs
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        md_files = sorted(
            str(p)
            for p in entry.iterdir()
            if p.is_file() and p.suffix.lower() == ".md"
        )
        if not md_files:
            continue
        pack_meta_path = entry / "pack.yaml"
        pack_meta = (
            _load_yaml_mapping(pack_meta_path)
            if pack_meta_path.is_file()
            else {}
        )
        mode = str(pack_meta.get("mode", "extend")).strip().lower()
        if mode not in ("extend", "replace"):
            mode = "extend"
        packs[entry.name] = {
            "pack_dir": str(entry),
            "mode": mode,
            "files": md_files,
            "metadata": pack_meta,
        }
    return packs


def _discover_rubrics(root: pathlib.Path) -> dict[str, str]:
    """Discovers ``*.yaml`` and ``*.yml`` rubric files under ``root``."""
    rubrics: dict[str, str] = {}
    if not root.is_dir():
        return rubrics
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        if entry.suffix.lower() in (".yaml", ".yml"):
            rubrics[entry.stem] = str(entry)
    return rubrics


def resolve_profile(
    *,
    assets_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolves active deep-review profile, personas, and rubrics.

    Args:
        assets_dir: Optional override for public assets directory (defaults to
            ``config.ASSETS_DIR``).

    Returns:
        Dictionary containing ``source`` (``"private"`` or ``"example"``),
        ``profile_dir``, ``resolved_dir``, ``profile_file``, ``linked``,
        ``values``, ``private_persona_packs``, ``public_persona_packs``,
        ``private_rubrics``, and ``public_rubrics``.
    """
    public_assets = assets_dir or config.ASSETS_DIR
    example_file = public_assets / "profile.example.yaml"
    example_values = _load_yaml_mapping(example_file)

    priv_dir = private_profile_dir()
    priv_profile_file = priv_dir / PROFILE_FILENAME
    priv_personas = _discover_persona_packs(priv_dir / "personas")
    priv_rubrics = _discover_rubrics(priv_dir / "rubrics")
    pub_personas = _discover_persona_packs(public_assets / "personas")
    pub_rubrics = _discover_rubrics(public_assets / "rubrics")

    has_private_profile = priv_profile_file.is_file()
    has_private_content = (
        has_private_profile or bool(priv_personas) or bool(priv_rubrics)
    )

    if has_private_profile:
        private_values = _load_yaml_mapping(priv_profile_file)
        merged_values = deep_merge(example_values, private_values)
        source = "private"
        active_file: str | None = str(priv_profile_file)
    elif has_private_content:
        merged_values = dict(example_values)
        source = "private"
        active_file = str(example_file) if example_file.is_file() else None
    else:
        merged_values = dict(example_values)
        source = "example"
        active_file = str(example_file) if example_file.is_file() else None

    return {
        "source": source,
        "profile_dir": str(priv_dir),
        "resolved_dir": str(priv_dir.resolve()) if priv_dir.exists() else None,
        "profile_file": active_file,
        "linked": is_linked(priv_dir),
        "values": merged_values,
        "private_persona_packs": priv_personas,
        "public_persona_packs": pub_personas,
        "private_rubrics": priv_rubrics,
        "public_rubrics": pub_rubrics,
    }


def list_persona_packs(
    *,
    assets_dir: pathlib.Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Lists all public and private persona packs without hiding defaults.

    Public packs are keyed by their pack name (e.g. ``paper``). Private packs
    are additionally exposed under ``private:<pack>`` so the interactive
    questionnaire can offer explicit private selection.

    Args:
        assets_dir: Optional override for public assets directory.

    Returns:
        Mapping of selectable pack key to pack descriptor dictionary.
    """
    resolved = resolve_profile(assets_dir=assets_dir)
    catalog: dict[str, dict[str, Any]] = {}
    for pack_name, info in resolved["public_persona_packs"].items():
        catalog[pack_name] = {
            **info,
            "source": "public",
            "pack_name": pack_name,
        }
    for pack_name, info in resolved["private_persona_packs"].items():
        catalog[f"private:{pack_name}"] = {
            **info,
            "source": "private",
            "pack_name": pack_name,
        }
    return catalog


def resolve_rubric_path(
    rubric_name: str,
    *,
    assets_dir: pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Resolves a rubric identifier to its YAML file path.

    Private rubrics take precedence over public rubrics of the same stem.

    Args:
        rubric_name: Rubric stem (e.g. ``iclr_neurips``) or explicit path.
        assets_dir: Optional override for public assets directory.

    Returns:
        Matching ``pathlib.Path`` if found, else ``None``.
    """
    cleaned = rubric_name.strip()
    if not cleaned:
        return None
    explicit = pathlib.Path(cleaned).expanduser()
    if explicit.is_file():
        return explicit

    stem = pathlib.Path(cleaned).stem
    resolved = resolve_profile(assets_dir=assets_dir)
    if stem in resolved["private_rubrics"]:
        return pathlib.Path(resolved["private_rubrics"][stem])
    if stem in resolved["public_rubrics"]:
        return pathlib.Path(resolved["public_rubrics"][stem])
    return None
