"""Persona pack discovery, frontmatter parsing, and mode/capability filtering.

Resolution precedence (PR #67 private-profile aware):
1. Explicit ``persona_dir`` override.
2. Private profile pack under ``$DEEP_REVIEW_PROFILE_DIR/personas/<pack>/`` or
   ``$RESEARCH_HARNESS_PROFILE/deep-review/personas/<pack>/`` (respecting
   ``pack.yaml`` ``mode: replace | extend``).
3. Public generic worldview archetypes under
   ``harness/deep-review/assets/personas/<doc_type>/*.md``.
"""

from __future__ import annotations

import dataclasses
import importlib
import pathlib
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import persistence
from deep_review_engine import profiles


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


yaml: Any = _optional_import("yaml")

_REQUIRED_CODE_VALUES: frozenset[str] = frozenset(
    {"true", "required", "required_if_present"}
)


@dataclasses.dataclass
class PersonaSpec:
    """Parsed persona definition with frontmatter metadata and body prompt."""

    persona_id: str
    name: str
    doc_type: str
    archetype: str
    authority_domain: str
    modes: tuple[str, ...]
    requires_dossier: tuple[str, ...]
    requires_visuals: bool | str
    requires_code: bool | str
    out_of_scope: tuple[str, ...]
    body: str
    source: str
    file_path: str
    missing_capabilities: list[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serializes the persona specification to a JSON-safe dictionary."""
        return {
            "id": self.persona_id,
            "name": self.name,
            "doc_type": self.doc_type,
            "archetype": self.archetype,
            "authority_domain": self.authority_domain,
            "modes": list(self.modes),
            "requires_dossier": list(self.requires_dossier),
            "requires_visuals": self.requires_visuals,
            "requires_code": self.requires_code,
            "out_of_scope": list(self.out_of_scope),
            "body": self.body,
            "source": self.source,
            "file_path": self.file_path,
            "missing_capabilities": list(self.missing_capabilities),
        }


def _split_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Splits YAML frontmatter and Markdown body from a persona file."""
    if not raw_text.startswith("---"):
        return {}, raw_text.strip()
    parts = raw_text.split("---", 2)
    if len(parts) < 3:
        return {}, raw_text.strip()
    frontmatter_raw = parts[1]
    body = parts[2].strip()
    if yaml is None:
        raise exceptions.ProfileError(
            "PyYAML is required to parse persona frontmatter."
        )
    try:
        parsed = yaml.safe_load(frontmatter_raw) or {}
    except yaml.YAMLError as exc:
        raise exceptions.ProfileError(
            f"Invalid YAML frontmatter in persona file: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise exceptions.ProfileError(
            "Persona YAML frontmatter must be a mapping."
        )
    return parsed, body


def _as_str_tuple(raw: Any) -> tuple[str, ...]:
    """Normalizes a scalar or sequence into a tuple of stripped strings."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        cleaned = raw.strip()
        return (cleaned,) if cleaned else ()
    if isinstance(raw, (list, tuple)):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    return ()


def _normalize_requirement(raw: Any) -> bool | str:
    """Normalizes boolean or string capability flags from frontmatter."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
        return low
    return False


def parse_persona_file(
    path: pathlib.Path | str,
    *,
    source: str = "public",
    default_doc_type: str = config.DEFAULT_DOC_TYPE,
) -> PersonaSpec:
    """Parses a single Markdown persona file with YAML frontmatter.

    Args:
        path: Path to the persona ``.md`` file.
        source: Provenance label (``"explicit"``, ``"private"``, ``"public"``).
        default_doc_type: Fallback doc_type when frontmatter omits it.

    Returns:
        Parsed ``PersonaSpec`` object.

    Raises:
        ProfileError: If the file cannot be read or frontmatter is invalid.
    """
    file_path = pathlib.Path(path).expanduser().resolve()
    try:
        raw_text = persistence.read_text(file_path)
    except exceptions.PersistenceError as exc:
        raise exceptions.ProfileError(
            f"Failed to read persona file {file_path}: {exc}",
            details={"path": str(file_path)},
        ) from exc

    meta, body = _split_frontmatter(raw_text)
    persona_id = str(meta.get("id") or file_path.stem).strip()
    name = str(meta.get("name") or persona_id.replace("_", " ").title()).strip()
    doc_type = str(meta.get("doc_type") or default_doc_type).strip()
    archetype = str(meta.get("archetype") or "").strip()
    authority = str(meta.get("authority_domain") or "general_review").strip()
    modes = tuple(m.lower() for m in _as_str_tuple(meta.get("modes")))
    if not modes:
        modes = config.VALID_MODES
    requires_dossier = _as_str_tuple(meta.get("requires_dossier"))
    requires_visuals = _normalize_requirement(meta.get("requires_visuals"))
    requires_code = _normalize_requirement(meta.get("requires_code"))
    out_of_scope = _as_str_tuple(meta.get("out_of_scope"))

    return PersonaSpec(
        persona_id=persona_id,
        name=name,
        doc_type=doc_type,
        archetype=archetype,
        authority_domain=authority,
        modes=modes,
        requires_dossier=requires_dossier,
        requires_visuals=requires_visuals,
        requires_code=requires_code,
        out_of_scope=out_of_scope,
        body=body,
        source=source,
        file_path=str(file_path),
    )


def _load_dir_personas(
    directory: pathlib.Path,
    *,
    source: str,
    default_doc_type: str,
) -> list[PersonaSpec]:
    """Loads all ``*.md`` persona files in ``directory`` in sorted order."""
    if not directory.is_dir():
        return []
    specs: list[PersonaSpec] = []
    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        if entry.is_file() and entry.suffix.lower() == ".md":
            specs.append(
                parse_persona_file(
                    entry,
                    source=source,
                    default_doc_type=default_doc_type,
                )
            )
    return specs


def _merge_personas(
    base: list[PersonaSpec],
    overlay: list[PersonaSpec],
) -> list[PersonaSpec]:
    """Merges private overlay personas onto public personas by persona_id."""
    by_id: dict[str, PersonaSpec] = {spec.persona_id: spec for spec in base}
    order: list[str] = [spec.persona_id for spec in base]
    for spec in overlay:
        if spec.persona_id not in by_id:
            order.append(spec.persona_id)
        by_id[spec.persona_id] = spec
    return [by_id[pid] for pid in order]


def _requires_code(spec: PersonaSpec) -> bool:
    """Returns whether a persona strictly requires companion code."""
    if spec.requires_code is True:
        return True
    if isinstance(spec.requires_code, str):
        return spec.requires_code.lower() in _REQUIRED_CODE_VALUES
    return False


def _requires_external_dossier(spec: PersonaSpec) -> bool:
    """Returns whether a persona relies primarily on external lit dossier."""
    req = set(spec.requires_dossier)
    return "domain_narrative" in req and "novelty_qa" in req


def _filter_personas(
    specs: list[PersonaSpec],
    *,
    operating_mode: str,
    enable_visuals: bool,
    enable_code: bool,
    enable_dossier: bool,
    apply_budget_cap: bool,
) -> list[PersonaSpec]:
    """Filters personas by mode and capability flags with safe fallbacks."""
    budget = config.get_mode_budget(operating_mode)
    mode_matched = [
        spec for spec in specs if not spec.modes or operating_mode in spec.modes
    ]
    candidates = mode_matched if mode_matched else list(specs)

    filtered: list[PersonaSpec] = []
    deferred_visual: list[PersonaSpec] = []
    deferred_dossier: list[PersonaSpec] = []

    for spec in candidates:
        if not enable_code and _requires_code(spec):
            continue
        if not enable_visuals and spec.requires_visuals is True:
            deferred_visual.append(spec)
            continue
        if not enable_dossier and _requires_external_dossier(spec):
            deferred_dossier.append(spec)
            continue
        missing: list[str] = []
        if not enable_visuals and spec.requires_visuals == "optional":
            missing.append("visuals")
        if not enable_code and spec.requires_code == "optional":
            missing.append("code_audit")
        if not enable_dossier and spec.requires_dossier:
            missing.append("dossier")
        spec.missing_capabilities = missing
        filtered.append(spec)

    if not filtered:
        for spec in deferred_visual:
            spec.missing_capabilities = ["visuals"]
            filtered.append(spec)
    if not filtered:
        for spec in deferred_dossier:
            spec.missing_capabilities = ["dossier"]
            filtered.append(spec)

    if apply_budget_cap and len(filtered) > budget.max_personas:
        return filtered[: budget.max_personas]
    return filtered


def load_persona_pack(
    doc_type: str = config.DEFAULT_DOC_TYPE,
    *,
    operating_mode: str = config.DEFAULT_MODE,
    persona_pack: str | None = None,
    persona_dir: pathlib.Path | str | None = None,
    enable_visuals: bool = True,
    enable_code: bool = True,
    enable_dossier: bool = True,
    apply_budget_cap: bool = True,
    assets_dir: pathlib.Path | None = None,
) -> list[PersonaSpec]:
    """Loads and filters a persona pack following PR #67 precedence.

    Args:
        doc_type: Manuscript type (``paper``, ``grant``, ``book_chapter``,
            ``faculty_app``).
        operating_mode: Operating mode (``fast``, ``standard``,
            ``exhaustive``).
        persona_pack: Optional pack selector (e.g. ``paper`` or
            ``private:faculty_app``).
        persona_dir: Explicit directory override containing ``*.md`` personas.
        enable_visuals: Whether visual audit assets are enabled.
        enable_code: Whether companion-code auditing is enabled.
        enable_dossier: Whether external literature dossier is enabled.
        apply_budget_cap: Whether to cap count to ``MODE_BUDGETS`` max.
        assets_dir: Optional public assets directory override.

    Returns:
        Ordered list of active ``PersonaSpec`` objects.

    Raises:
        ProfileError: If an explicit directory is missing or yields zero
            personas.
    """
    norm_mode = config.get_mode_budget(operating_mode).mode
    public_assets = assets_dir or config.ASSETS_DIR

    if persona_dir is not None:
        explicit = pathlib.Path(persona_dir).expanduser()
        if not explicit.is_dir():
            raise exceptions.ProfileError(
                f"Explicit persona_dir does not exist: {explicit}",
                details={"persona_dir": str(explicit)},
            )
        raw_specs = _load_dir_personas(
            explicit,
            source="explicit",
            default_doc_type=doc_type,
        )
        if not raw_specs:
            raise exceptions.ProfileError(
                f"No persona .md files found in {explicit}",
                details={"persona_dir": str(explicit)},
            )
        return _filter_personas(
            raw_specs,
            operating_mode=norm_mode,
            enable_visuals=enable_visuals,
            enable_code=enable_code,
            enable_dossier=enable_dossier,
            apply_budget_cap=apply_budget_cap,
        )

    resolved = profiles.resolve_profile(assets_dir=public_assets)
    priv_packs = resolved["private_persona_packs"]
    pub_packs = resolved["public_persona_packs"]
    overrides = resolved["values"].get("persona_overrides") or {}

    requested = (persona_pack or "").strip()
    is_explicit_private = requested.startswith("private:")
    clean_pack = (
        requested[len("private:") :].strip()
        if is_explicit_private
        else requested
    )

    if not clean_pack:
        override_name = overrides.get(doc_type)
        clean_pack = str(override_name).strip() if override_name else doc_type

    use_private = (
        is_explicit_private
        or (clean_pack in priv_packs and clean_pack != doc_type)
        or (
            clean_pack == doc_type
            and clean_pack in priv_packs
            and bool(overrides.get(doc_type))
        )
    )

    if is_explicit_private and clean_pack not in priv_packs:
        raise exceptions.ProfileError(
            f"Private persona pack {requested!r} not found in profile.",
            details={"persona_pack": requested},
        )

    specs: list[PersonaSpec] = []
    if use_private and clean_pack in priv_packs:
        pack_info = priv_packs[clean_pack]
        priv_specs = [
            parse_persona_file(
                fpath,
                source="private",
                default_doc_type=doc_type,
            )
            for fpath in pack_info["files"]
        ]
        pack_mode = str(pack_info.get("mode", "extend")).lower()
        base_pack_name = str(
            pack_info.get("metadata", {}).get("base_pack") or doc_type
        )
        if pack_mode == "replace":
            specs = priv_specs
        else:
            pub_info = pub_packs.get(base_pack_name) or pub_packs.get(doc_type)
            base_specs = (
                [
                    parse_persona_file(
                        fpath,
                        source="public",
                        default_doc_type=doc_type,
                    )
                    for fpath in pub_info["files"]
                ]
                if pub_info
                else []
            )
            specs = _merge_personas(base_specs, priv_specs)
    else:
        pub_info = pub_packs.get(clean_pack) or pub_packs.get(doc_type)
        if pub_info is None:
            raise exceptions.ProfileError(
                f"Persona pack {clean_pack!r} not found in public or private "
                "assets.",
                details={"persona_pack": clean_pack, "doc_type": doc_type},
            )
        specs = [
            parse_persona_file(
                fpath,
                source="public",
                default_doc_type=doc_type,
            )
            for fpath in pub_info["files"]
        ]

    return _filter_personas(
        specs,
        operating_mode=norm_mode,
        enable_visuals=enable_visuals,
        enable_code=enable_code,
        enable_dossier=enable_dossier,
        apply_budget_cap=apply_budget_cap,
    )
