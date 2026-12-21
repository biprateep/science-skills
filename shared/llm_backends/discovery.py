# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Live model, effort, vision, and non-interactive auth discovery."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import datetime
import importlib
import inspect
import json
import os
import pathlib
import re
import shutil
import subprocess
from typing import Any
import urllib.error
import urllib.request

from shared.llm_backends import base
from shared.llm_backends import registry

VALID_EFFORTS: frozenset[str] = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
)
_EFFORT_ORDER: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)
_AGY_CLAUDE_EFFORTS: tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_TWO_COLUMN_RE = re.compile(r"^(\S+)\s{2,}(.+)$")
_MODEL_EFFORT_SUFFIX_RE = re.compile(
    r"-(low|medium|high|xhigh|max)$",
    re.IGNORECASE,
)
_DISPLAY_EFFORT_SUFFIX_RE = re.compile(
    r"\s*\((low|medium|high|xhigh|max)\)$",
    re.IGNORECASE,
)
_STRIPPED_ENV_KEYS: frozenset[str] = frozenset(
    {
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_SSE_PORT",
        "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS",
        "AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX",
        "CODEX_SANDBOX_NETWORK_DISABLED",
        "CODEX_CI",
        "CODEX_MANAGED_BY_NPM",
    }
)
_STRIPPED_ENV_PREFIXES: tuple[str, ...] = (
    "CLAUDE_CODE_",
    "ANTIGRAVITY_",
    "CODEX_SANDBOX",
)
_PRESERVED_ENV_KEYS: frozenset[str] = frozenset({"ANTIGRAVITY_APP_DATA_DIR"})

_CLAUDE_PUBLIC_ALIASES: tuple[
    tuple[str, str, str | None, str | None, str], ...
] = (
    (
        "default",
        "Claude Code default",
        None,
        None,
        "Clears override and uses the CLI or account default model.",
    ),
    (
        "opus",
        "Claude Opus (alias)",
        "medium",
        "frontier",
        "Official stable Opus alias.",
    ),
    (
        "sonnet",
        "Claude Sonnet (alias)",
        "high",
        "medium",
        "Official stable Sonnet alias.",
    ),
    (
        "haiku",
        "Claude Haiku (alias)",
        "medium",
        "fast",
        "Official stable Haiku alias.",
    ),
    (
        "opusplan",
        "Claude OpusPlan (alias)",
        "high",
        "frontier",
        "Uses Opus for planning and Sonnet for execution.",
    ),
    (
        "opus[1m]",
        "Claude Opus 1M context (alias)",
        "medium",
        "frontier",
        "Official 1M-context Opus alias.",
    ),
    (
        "sonnet[1m]",
        "Claude Sonnet 1M context (alias)",
        "high",
        "medium",
        "Official 1M-context Sonnet alias.",
    ),
)

_CODEX_PUBLIC_FALLBACK: tuple[
    tuple[str, str, tuple[str, ...], str, str, str], ...
] = (
    (
        "gpt-5.4",
        "GPT-5.4",
        ("minimal", "low", "medium", "high", "xhigh"),
        "medium",
        "frontier",
        "Official public Codex fallback entry.",
    ),
    (
        "gpt-5.3-codex",
        "GPT-5.3 Codex",
        ("minimal", "low", "medium", "high", "xhigh"),
        "medium",
        "medium",
        "Official public Codex fallback entry.",
    ),
    (
        "gpt-5.2-codex",
        "GPT-5.2 Codex",
        ("minimal", "low", "medium", "high", "xhigh"),
        "medium",
        "medium",
        "Official public Codex fallback entry.",
    ),
    (
        "gpt-5.1-codex-mini",
        "GPT-5.1 Codex Mini",
        ("minimal", "low", "medium", "high"),
        "medium",
        "fast",
        "Official public Codex fallback entry.",
    ),
)

_EFFORT_TIMEOUT_SECONDS: Mapping[str, int] = {
    "none": 120,
    "minimal": 120,
    "low": 120,
    "medium": 180,
    "high": 240,
    "xhigh": 300,
    "max": 300,
    "ultra": 300,
}

_VISION_POSITIVE_TOKENS: tuple[str, ...] = (
    "gemini",
    "claude",
    "opus",
    "sonnet",
    "haiku",
    "gpt-4o",
    "gpt-4.1",
    "gpt-5",
    "o3",
    "o4",
    "vl",
    "vision",
    "pixtral",
    "llava",
    "internvl",
    "qwen2.5-vl",
    "qwen3-vl",
)
_VISION_NEGATIVE_TOKENS: tuple[str, ...] = (
    "coder",
    "embed",
    "embedding",
    "rerank",
    "deepseek-r1",
    "deepseek-v3",
    "text-only",
)
_CLI_DEFAULT_EXECUTABLES: Mapping[str, str] = {
    "agy": "agy",
    "claude": "claude",
    "codex": "codex",
}
_CLI_AUTH_PROBE_COMMANDS: Mapping[str, tuple[str, ...]] = {
    "agy": ("usage",),
    "claude": ("auth", "status"),
    "codex": ("login", "status"),
}
_AUTH_OK_MARKERS: tuple[str, ...] = (
    "logged in",
    "authenticated",
    "signed in",
    "active session",
    "valid",
    "limit remaining",
    '"loggedin": true',
    '"authenticated": true',
)


@dataclasses.dataclass(frozen=True)
class ModelInfo:
    """Metadata describing a discovered model across supported LLM backends.

    Attributes:
      backend: Backend identifier (``"agy"``, ``"claude"``, ``"codex"``, or
        ``"openai"``).
      model_id: Model identifier or alias accepted by the backend.
      display_name: Human-readable model name.
      supported_efforts: Ordered tuple of accepted reasoning effort levels.
      default_effort: Vendor or user default effort level, or ``None``.
      source: Provenance tag (e.g., ``"agy_cli"``, ``"codex_cache"``,
        ``"claude_aliases"``, ``"openai_api"``, or ``"fallback"``).
      recommended_tier: Suggested tier (``"fast"``, ``"medium"``,
        ``"frontier"``) or ``None``.
      effort_variants: Mapping from effort level to effort-bound model ID.
      is_user_default: Whether this entry matches the user's configured default.
      supports_vision: Whether the model is expected to accept image inputs.
      notes: Concise vendor or source notes.
    """

    backend: str
    model_id: str
    display_name: str
    supported_efforts: tuple[str, ...]
    default_effort: str | None
    source: str
    recommended_tier: str | None = None
    effort_variants: dict[str, str] = dataclasses.field(default_factory=dict)
    is_user_default: bool = False
    supports_vision: bool = True
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serializes this model descriptor into a JSON-safe dictionary."""
        return {
            "backend": self.backend,
            "model_id": self.model_id,
            "display_name": self.display_name,
            "supported_efforts": list(self.supported_efforts),
            "default_effort": self.default_effort,
            "source": self.source,
            "recommended_tier": self.recommended_tier,
            "effort_variants": dict(self.effort_variants),
            "is_user_default": bool(self.is_user_default),
            "supports_vision": bool(self.supports_vision),
            "notes": self.notes,
        }


@dataclasses.dataclass(frozen=True)
class BackendAvailability:
    """Result of probing one backend's executable, auth state, and models.

    Attributes:
      backend: Canonical backend name.
      available: Whether the backend is ready for live calls.
      executable: Resolved CLI binary path, if applicable.
      authenticated: Pre-flight auth result, or ``None`` if probing skipped.
      auth_status: Machine-readable status (``"ok"``, ``"unauthenticated"``,
        ``"quota_exhausted"``, ``"missing_executable"``, ``"probe_failed"``,
        or ``"skipped"``).
      auth_message: Concise diagnostic note from the pre-flight probe.
      models: Discovered :class:`ModelInfo` entries for this backend.
      family: Default canonical model family for this backend.
    """

    backend: str
    available: bool
    executable: str | None
    authenticated: bool | None
    auth_status: str
    auth_message: str
    models: tuple[ModelInfo, ...] = ()
    family: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        """Serializes this availability report into a JSON-safe dictionary."""
        return {
            "backend": self.backend,
            "available": bool(self.available),
            "executable": self.executable,
            "authenticated": self.authenticated,
            "auth_status": self.auth_status,
            "auth_message": self.auth_message,
            "models": [model.to_dict() for model in self.models],
            "family": self.family,
        }


def infer_supports_vision(
    backend: str,
    model_id: str,
    display_name: str = "",
) -> bool:
    """Infers whether a discovered model likely supports multimodal images.

    Args:
      backend: Backend identifier.
      model_id: Model identifier string.
      display_name: Optional human-readable model name.

    Returns:
      True if the backend/model is expected to accept image inputs.
    """
    backend_key = backend.strip().lower()
    combined = f"{model_id} {display_name}".lower()
    if any(token in combined for token in _VISION_NEGATIVE_TOKENS):
        return False
    if backend_key in {"agy", "claude", "codex"}:
        return True
    return any(token in combined for token in _VISION_POSITIVE_TOKENS)


def model_id_encodes_effort(model_id: str | None) -> bool:
    """Returns whether ``model_id`` carries an explicit effort suffix."""
    if not model_id:
        return False
    return _MODEL_EFFORT_SUFFIX_RE.search(model_id.strip()) is not None


def resolve_effort_for_backend(
    backend: str,
    effort: str | None,
) -> str | None:
    """Normalizes and clamps an effort level for a specific backend.

    Args:
      backend: Target backend name.
      effort: Requested effort level or ``"default"`` / ``None``.

    Returns:
      Backend-compatible effort string, or ``None`` for vendor default.

    Raises:
      ValueError: If ``effort`` is not a recognized reasoning effort level.
    """
    if effort is None:
        return None
    normalized = effort.strip().lower()
    if not normalized or normalized == "default":
        return None
    if normalized not in VALID_EFFORTS:
        raise ValueError(
            f"Unsupported effort level {effort!r}; expected 'default' or one "
            f"of {sorted(VALID_EFFORTS)}."
        )
    backend_key = backend.strip().lower()
    if backend_key in {"agy", "claude"}:
        if normalized == "ultra":
            return "max"
        if normalized in {"minimal", "none"}:
            return "low"
        return normalized
    return normalized


def recommended_timeout_for_effort(effort: str | None) -> int:
    """Returns a recommended LLM call timeout in seconds for an effort level."""
    if effort is None:
        return 180
    normalized = effort.strip().lower()
    if not normalized or normalized == "default":
        return 180
    return _EFFORT_TIMEOUT_SECONDS.get(normalized, 180)


def _sort_efforts(efforts: Sequence[str]) -> tuple[str, ...]:
    """Orders effort strings canonically from lowest to highest."""
    rank = {name: idx for idx, name in enumerate(_EFFORT_ORDER)}
    unique = list(dict.fromkeys(e.strip().lower() for e in efforts if e))
    unique.sort(key=lambda item: (rank.get(item, len(_EFFORT_ORDER)), item))
    return tuple(unique)


def _infer_tier(model_id: str, display_name: str) -> str | None:
    """Infers a generic routing tier from common public model naming cues."""
    combined = f"{model_id} {display_name}".lower()
    if any(token in combined for token in ("flash", "mini", "haiku", "lite")):
        return "fast"
    if any(token in combined for token in ("opus", "pro", "frontier")):
        return "frontier"
    if any(token in combined for token in ("sonnet", "codex", "balanced")):
        return "medium"
    return None


def _build_discovery_env() -> dict[str, str]:
    """Builds a non-interactive sanitized env for read-only CLI probes."""
    sanitized: dict[str, str] = {}
    for key, value in os.environ.items():
        if key in _PRESERVED_ENV_KEYS:
            sanitized[key] = value
            continue
        if key in _STRIPPED_ENV_KEYS or key.startswith(_STRIPPED_ENV_PREFIXES):
            continue
        sanitized[key] = value
    sanitized["BROWSER"] = "false"
    return sanitized


def _extract_agy_variant(
    model_id: str,
    display_name: str,
) -> tuple[str, str, str | None]:
    """Splits an ``agy`` model entry into ``(base_id, base_name, effort)``."""
    id_match = _MODEL_EFFORT_SUFFIX_RE.search(model_id)
    name_match = _DISPLAY_EFFORT_SUFFIX_RE.search(display_name)
    if id_match is not None:
        effort = id_match.group(1).lower()
    elif name_match is not None:
        effort = name_match.group(1).lower()
    else:
        return model_id, display_name, None
    base_id = model_id[: id_match.start()] if id_match is not None else model_id
    base_name = (
        display_name[: name_match.start()].strip()
        if name_match is not None
        else display_name
    )
    return base_id, base_name, effort


def _clean_agy_lines(stdout: str) -> list[tuple[str, str]]:
    """Strips carriage-return spinners and parses two-column ``agy`` rows."""
    rows: list[tuple[str, str]] = []
    for raw_line in stdout.splitlines():
        segment = raw_line.split("\r")[-1]
        cleaned = _ANSI_ESCAPE_RE.sub("", segment).strip()
        if not cleaned or "fetching available models" in cleaned.lower():
            continue
        match = _TWO_COLUMN_RE.match(cleaned)
        if match is not None:
            rows.append((match.group(1).strip(), match.group(2).strip()))
    return rows


def _build_agy_model_info(entry: Mapping[str, Any]) -> ModelInfo:
    """Converts one grouped ``agy`` table entry into a ``ModelInfo``."""
    variants: dict[str, str] = dict(entry["variants"])
    if variants:
        efforts = _sort_efforts(list(variants))
        default_effort: str | None = (
            "medium"
            if "medium" in variants
            else ("high" if "high" in variants else efforts[0])
        )
    else:
        efforts = _AGY_CLAUDE_EFFORTS
        default_effort = None
    model_id = str(entry["model_id"])
    display_name = str(entry["display_name"])
    return ModelInfo(
        backend="agy",
        model_id=model_id,
        display_name=display_name,
        supported_efforts=efforts,
        default_effort=default_effort,
        source="agy_cli",
        recommended_tier=_infer_tier(model_id, display_name),
        effort_variants=variants,
        supports_vision=infer_supports_vision("agy", model_id, display_name),
    )


def parse_agy_models_output(stdout: str) -> list[ModelInfo]:
    """Parses stdout from ``agy models`` into grouped ``ModelInfo`` entries."""
    grouped: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for model_id, display_name in _clean_agy_lines(stdout):
        base_id, base_name, effort = _extract_agy_variant(
            model_id, display_name
        )
        key = model_id if effort is None else base_id
        if key not in grouped:
            order.append(key)
            grouped[key] = {
                "model_id": key,
                "display_name": display_name if effort is None else base_name,
                "variants": {},
            }
        if effort is not None:
            grouped[key]["variants"][effort] = model_id
    return [_build_agy_model_info(grouped[key]) for key in order]


def _read_json_mapping(path: pathlib.Path) -> Mapping[str, Any]:
    """Reads a JSON object file, returning an empty dict if missing/invalid."""
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return loaded if isinstance(loaded, Mapping) else {}


def _read_optional_str(mapping: Mapping[str, Any], key: str) -> str | None:
    """Extracts a stripped non-empty string value from a mapping."""
    raw = mapping.get(key)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _parse_toml_mapping(raw_text: str) -> Mapping[str, Any]:
    """Parses TOML text using stdlib ``tomllib`` (3.11+) or regex fallback."""
    try:
        tomllib = importlib.import_module("tomllib")
    except ImportError:
        tomllib = None
    if tomllib is not None:
        try:
            parsed = tomllib.loads(raw_text)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, Mapping) else {}

    fallback: dict[str, str] = {}
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            break
        match = re.match(r'^([A-Za-z0-9_-]+)\s*=\s*"([^"]+)"', line)
        if match is not None:
            fallback[match.group(1)] = match.group(2)
    return fallback


def _annotate_agy_defaults(
    discovered: Sequence[ModelInfo],
    user_model: str | None,
) -> list[ModelInfo]:
    """Marks the user's configured default model in a parsed ``agy`` list."""
    if not user_model:
        return list(discovered)
    annotated: list[ModelInfo] = []
    for item in discovered:
        is_match = (
            item.model_id == user_model
            or user_model in item.effort_variants.values()
        )
        annotated.append(
            dataclasses.replace(item, is_user_default=is_match)
            if is_match
            else item
        )
    return annotated


def _run_agy_models_command(
    executable: str,
    timeout_seconds: float,
) -> str | None:
    """Executes ``agy models`` non-interactively and returns stdout or None."""
    try:
        completed = subprocess.run(
            [executable, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=_build_discovery_env(),
        )
    except (subprocess.SubprocessError, OSError):
        return None
    return completed.stdout if completed.returncode == 0 else None


def discover_agy_models(
    executable: str = "agy",
    timeout_seconds: float = 15.0,
    settings_path: pathlib.Path | None = None,
) -> list[ModelInfo]:
    """Discovers available Antigravity CLI models via ``agy models``."""
    cfg_path = (
        settings_path
        if settings_path is not None
        else pathlib.Path.home()
        / ".gemini"
        / "antigravity-cli"
        / "settings.json"
    )
    settings = _read_json_mapping(cfg_path)
    user_model = _read_optional_str(settings, "model")
    user_effort = _read_optional_str(settings, "effort")

    stdout = _run_agy_models_command(executable, timeout_seconds)
    if stdout is not None:
        parsed = parse_agy_models_output(stdout)
        if parsed:
            return _annotate_agy_defaults(parsed, user_model)

    return [
        ModelInfo(
            backend="agy",
            model_id="default",
            display_name="Antigravity CLI default",
            supported_efforts=_AGY_CLAUDE_EFFORTS,
            default_effort=user_effort.lower() if user_effort else None,
            source="fallback",
            is_user_default=True,
            supports_vision=True,
            notes="Uses the active agy CLI default model.",
        )
    ]


def _read_codex_config_defaults(
    codex_dir: pathlib.Path,
) -> tuple[str | None, str | None]:
    """Reads user default ``(model, model_reasoning_effort)`` from TOML."""
    config_path = codex_dir / "config.toml"
    if not config_path.is_file():
        return None, None
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError:
        return None, None
    parsed = _parse_toml_mapping(raw_text)
    return (
        _read_optional_str(parsed, "model"),
        _read_optional_str(parsed, "model_reasoning_effort"),
    )


def _parse_codex_cache_entry(
    entry: Mapping[str, Any],
    user_model: str | None,
) -> ModelInfo | None:
    """Converts one visible ``models_cache.json`` record into ``ModelInfo``."""
    slug = _read_optional_str(entry, "slug")
    if slug is None:
        return None
    display_name = _read_optional_str(entry, "display_name") or slug
    raw_default = _read_optional_str(entry, "default_reasoning_level")
    default_effort = raw_default.lower() if raw_default else None
    raw_levels = entry.get("supported_reasoning_levels")
    extracted: list[str] = []
    if isinstance(raw_levels, Sequence) and not isinstance(raw_levels, str):
        for item in raw_levels:
            if isinstance(item, Mapping):
                level = _read_optional_str(item, "effort")
                if level is not None:
                    extracted.append(level)
            elif isinstance(item, str) and item.strip():
                extracted.append(item.strip())
    return ModelInfo(
        backend="codex",
        model_id=slug,
        display_name=display_name,
        supported_efforts=_sort_efforts(extracted),
        default_effort=default_effort,
        source="codex_cache",
        recommended_tier=_infer_tier(slug, display_name),
        is_user_default=(user_model == slug),
        supports_vision=infer_supports_vision("codex", slug, display_name),
        notes=str(entry.get("description") or "").strip(),
    )


def _codex_fallback_models(
    user_model: str | None,
    user_effort: str | None,
) -> list[ModelInfo]:
    """Returns official public Codex fallback models when no cache exists."""
    fallbacks: list[ModelInfo] = []
    for row in _CODEX_PUBLIC_FALLBACK:
        slug, display, efforts, default_eff, tier, notes = row
        fallbacks.append(
            ModelInfo(
                backend="codex",
                model_id=slug,
                display_name=display,
                supported_efforts=efforts,
                default_effort=default_eff,
                source="fallback",
                recommended_tier=tier,
                is_user_default=(user_model == slug),
                supports_vision=infer_supports_vision("codex", slug, display),
                notes=notes,
            )
        )
    if user_model and not any(item.is_user_default for item in fallbacks):
        fallbacks.insert(
            0,
            ModelInfo(
                backend="codex",
                model_id=user_model,
                display_name=f"{user_model} (configured default)",
                supported_efforts=_EFFORT_ORDER,
                default_effort=user_effort.lower() if user_effort else "medium",
                source="codex_config",
                recommended_tier=_infer_tier(user_model, user_model),
                is_user_default=True,
                supports_vision=infer_supports_vision(
                    "codex", user_model, user_model
                ),
                notes="Configured in Codex config.toml.",
            ),
        )
    return fallbacks


def _resolve_dir(
    override: pathlib.Path | None,
    env_var: str,
    default_subdir: str,
) -> pathlib.Path:
    """Resolves a CLI config directory from override, env var, or home."""
    if override is not None:
        return pathlib.Path(override)
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return pathlib.Path(env_val).expanduser()
    return pathlib.Path.home() / default_subdir


def discover_codex_models(
    codex_home: pathlib.Path | None = None,
) -> list[ModelInfo]:
    """Discovers Codex CLI models from local cache and config files."""
    codex_dir = _resolve_dir(codex_home, "CODEX_HOME", ".codex")
    user_model, user_effort = _read_codex_config_defaults(codex_dir)
    cache_data = _read_json_mapping(codex_dir / "models_cache.json")
    raw_models = cache_data.get("models")
    if isinstance(raw_models, list):
        visible: list[tuple[int, int, Mapping[str, Any]]] = []
        for idx, item in enumerate(raw_models):
            if not isinstance(item, Mapping):
                continue
            if "visibility" in item and item.get("visibility") != "list":
                continue
            raw_priority = item.get("priority", 9999)
            priority = (
                int(raw_priority) if isinstance(raw_priority, int) else 9999
            )
            visible.append((priority, idx, item))
        visible.sort(key=lambda pair: (pair[0], pair[1]))
        parsed = [
            info
            for _, _, item in visible
            if (info := _parse_codex_cache_entry(item, user_model)) is not None
        ]
        if parsed:
            return parsed

    return _codex_fallback_models(user_model, user_effort)


def _build_claude_alias_entries(
    user_model: str | None,
) -> tuple[list[ModelInfo], bool]:
    """Builds official Claude Code alias entries and reports user match."""
    entries: list[ModelInfo] = []
    matched_user = False
    for alias, display, default_eff, tier, notes in _CLAUDE_PUBLIC_ALIASES:
        is_default = (
            user_model.lower() == alias.lower()
            if user_model is not None
            else alias == "default"
        )
        matched_user = matched_user or is_default
        entries.append(
            ModelInfo(
                backend="claude",
                model_id=alias,
                display_name=display,
                supported_efforts=_AGY_CLAUDE_EFFORTS,
                default_effort=default_eff,
                source="claude_aliases",
                recommended_tier=tier,
                is_user_default=is_default,
                supports_vision=True,
                notes=notes,
            )
        )
    return entries, matched_user


def discover_claude_models(
    claude_config_dir: pathlib.Path | None = None,
) -> list[ModelInfo]:
    """Discovers Claude Code CLI aliases and active user settings."""
    claude_dir = _resolve_dir(claude_config_dir, "CLAUDE_CONFIG_DIR", ".claude")
    settings = _read_json_mapping(claude_dir / "settings.json")
    user_model = _read_optional_str(settings, "model")
    raw_effort = _read_optional_str(settings, "effortLevel")
    user_effort = raw_effort.lower() if raw_effort else None

    results, matched_user = _build_claude_alias_entries(user_model)
    if user_model is not None and not matched_user:
        results.insert(
            0,
            ModelInfo(
                backend="claude",
                model_id=user_model,
                display_name=f"{user_model} (active settings)",
                supported_efforts=_AGY_CLAUDE_EFFORTS,
                default_effort=user_effort,
                source="claude_settings",
                recommended_tier=_infer_tier(user_model, user_model),
                is_user_default=True,
                supports_vision=True,
                notes="Active model from Claude Code settings.json.",
            ),
        )
    return results


def _parse_openai_models_payload(payload: Any) -> list[ModelInfo]:
    """Parses OpenAI ``/models`` JSON payload into ``ModelInfo`` entries."""
    raw_data = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(raw_data, list):
        return []
    discovered: list[ModelInfo] = []
    for entry in raw_data:
        if not isinstance(entry, Mapping):
            continue
        model_id = _read_optional_str(entry, "id")
        if model_id is None:
            continue
        discovered.append(
            ModelInfo(
                backend="openai",
                model_id=model_id,
                display_name=model_id,
                supported_efforts=(),
                default_effort=None,
                source="openai_api",
                recommended_tier=_infer_tier(model_id, model_id),
                supports_vision=infer_supports_vision(
                    "openai", model_id, model_id
                ),
            )
        )
    return discovered


def discover_openai_models(
    api_base: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    timeout_seconds: float = 3.0,
) -> list[ModelInfo]:
    """Queries an OpenAI-compatible ``/models`` endpoint for models."""
    if not api_base or not api_base.strip():
        return []
    url = f"{api_base.strip().rstrip('/')}/models"
    headers = {"Accept": "application/json"}
    api_key = os.environ.get(api_key_env, "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (
        urllib.error.URLError,
        OSError,
        TimeoutError,
        json.JSONDecodeError,
        ValueError,
    ):
        return []
    return _parse_openai_models_payload(payload)


def _invoke_discoverer(
    discoverer: registry.BackendDiscoverer,
    *,
    api_base: str | None,
    timeout_seconds: float,
) -> list[ModelInfo]:
    """Calls a registered discoverer with only the keyword args it accepts."""
    sig = inspect.signature(discoverer)
    params = sig.parameters
    accepts_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    kwargs: dict[str, Any] = {}
    if accepts_kw or "api_base" in params:
        kwargs["api_base"] = api_base
    if accepts_kw or "timeout_seconds" in params:
        kwargs["timeout_seconds"] = timeout_seconds
    return list(discoverer(**kwargs))


def _discover_single_backend(
    key: str,
    api_base: str | None,
    timeout_seconds: float,
) -> tuple[str, list[ModelInfo]]:
    """Discovers models for one backend name or registered custom provider."""
    openai_timeout = min(timeout_seconds, 3.0)
    if key == "agy":
        return "agy", discover_agy_models(timeout_seconds=timeout_seconds)
    if key == "claude":
        return "claude", discover_claude_models()
    if key == "codex":
        return "codex", discover_codex_models()
    if key in {"openai", "openai_compatible", "vllm", "ollama"}:
        return "openai", discover_openai_models(
            api_base=api_base, timeout_seconds=openai_timeout
        )
    if key in registry.list_registered_backends():
        disc = registry.get_backend_discoverer(key)
        if disc is None:
            return key, []
        return key, _invoke_discoverer(
            disc, api_base=api_base, timeout_seconds=timeout_seconds
        )
    raise ValueError(f"Unsupported backend for discovery: {key!r}")


def discover_models(
    backend: str | None = None,
    api_base: str | None = None,
    timeout_seconds: float = 15.0,
) -> dict[str, list[ModelInfo]]:
    """Discovers available models across one or all supported LLM backends."""
    if backend is not None:
        canonical, models = _discover_single_backend(
            backend.strip().lower(), api_base, timeout_seconds
        )
        return {canonical: models}

    openai_timeout = min(timeout_seconds, 3.0)
    results: dict[str, list[ModelInfo]] = {
        "agy": discover_agy_models(timeout_seconds=timeout_seconds),
        "claude": discover_claude_models(),
        "codex": discover_codex_models(),
        "openai": discover_openai_models(
            api_base=api_base,
            timeout_seconds=openai_timeout,
        ),
    }
    for name in registry.list_registered_backends():
        if name in results or name == "mock":
            continue
        disc = registry.get_backend_discoverer(name)
        if disc is not None:
            results[name] = _invoke_discoverer(
                disc, api_base=api_base, timeout_seconds=timeout_seconds
            )
    return results


def _parse_iso_utc(raw_timestamp: str) -> datetime.datetime | None:
    """Parses an ISO-8601 timestamp string into a UTC-aware ``datetime``."""
    text = raw_timestamp.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


def _classify_claude_auth_json(
    stdout: str,
    circuit_breaker: base.AuthCircuitBreaker | None,
) -> tuple[bool, str, str] | None:
    """Inspects ``claude auth status`` JSON including ``loginExpiresAt``."""
    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, Mapping):
        return None
    if "loggedIn" not in payload:
        return None
    logged_in = bool(payload.get("loggedIn"))
    if not logged_in:
        msg = "Claude CLI is not logged in; run `claude auth login` to sign in."
        if circuit_breaker is not None:
            circuit_breaker.trip("claude", kind="auth", reason=msg)
        return False, "unauthenticated", msg
    raw_expires = payload.get("loginExpiresAt")
    if isinstance(raw_expires, str) and raw_expires.strip():
        expires_at = _parse_iso_utc(raw_expires)
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if expires_at is not None and expires_at <= now_utc:
            msg = (
                f"Claude CLI login expired at {raw_expires.strip()}; "
                "run `claude auth login` to sign in again."
            )
            if circuit_breaker is not None:
                circuit_breaker.trip("claude", kind="auth", reason=msg)
            return False, "unauthenticated", msg
    auth_method = str(payload.get("authMethod") or "claude").strip()
    return True, "ok", f"Claude CLI authenticated ({auth_method})"


def _classify_cli_auth_probe(
    backend: str,
    completed: subprocess.CompletedProcess[str],
    circuit_breaker: base.AuthCircuitBreaker | None,
) -> tuple[bool, str, str]:
    """Classifies subprocess output from a non-interactive CLI auth probe."""
    if backend == "claude" and completed.stdout.strip().startswith("{"):
        claude_verdict = _classify_claude_auth_json(
            completed.stdout, circuit_breaker
        )
        if claude_verdict is not None:
            return claude_verdict
    combined = f"{completed.stdout}\n{completed.stderr}".strip()
    lowered = combined.lower()
    snippet = combined[:240]
    if base.is_hard_quota_message(combined):
        if circuit_breaker is not None:
            circuit_breaker.trip(backend, kind="quota", reason=snippet)
        return False, "quota_exhausted", snippet or "quota exhausted"
    if base.is_auth_error_message(combined):
        if circuit_breaker is not None:
            circuit_breaker.trip(backend, kind="auth", reason=snippet)
        return False, "unauthenticated", snippet or "not authenticated"
    if completed.returncode == 0:
        if any(marker in lowered for marker in _AUTH_OK_MARKERS):
            return True, "ok", snippet or "authenticated"
        return True, "ok", snippet or "auth probe succeeded"
    if circuit_breaker is not None:
        circuit_breaker.trip(
            backend,
            kind="auth",
            reason=snippet or f"exit code {completed.returncode}",
        )
    return (
        False,
        "unauthenticated",
        snippet or f"auth probe exited with code {completed.returncode}",
    )


def _probe_openai_auth(
    api_base: str | None,
    api_key_env: str,
    timeout_seconds: float,
    circuit_breaker: base.AuthCircuitBreaker | None,
) -> tuple[bool, str, str]:
    """Probes an OpenAI-compatible HTTP endpoint non-interactively."""
    if not api_base or not api_base.strip():
        has_key = bool(os.environ.get(api_key_env, "").strip())
        if has_key:
            return True, "ok", f"{api_key_env} is set"
        return False, "unauthenticated", f"No api_base and {api_key_env} unset"
    url = f"{api_base.strip().rstrip('/')}/models"
    headers = {"Accept": "application/json"}
    api_key = os.environ.get(api_key_env, "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=min(timeout_seconds, 5.0)):
            return True, "ok", f"Reachable: {url}"
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            msg = f"HTTP {error.code} from {url}"
            if circuit_breaker is not None:
                circuit_breaker.trip("openai", kind="auth", reason=msg)
            return False, "unauthenticated", msg
        return False, "probe_failed", f"HTTP {error.code} from {url}"
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        return False, "probe_failed", str(error)[:240]


def probe_backend_auth(
    backend: str,
    *,
    executable: str | None = None,
    api_base: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    timeout_seconds: float = 10.0,
    circuit_breaker: base.AuthCircuitBreaker | None = None,
) -> tuple[bool, str, str]:
    """Runs a single non-interactive pre-flight auth probe with BROWSER=false.

    Args:
      backend: Backend name (``"agy"``, ``"claude"``, ``"codex"``,
        ``"openai"``, ``"mock"``, or a registered custom backend).
      executable: Optional explicit CLI binary path.
      api_base: Optional OpenAI-compatible base URL.
      api_key_env: Environment variable holding an HTTP bearer token.
      timeout_seconds: Maximum probe duration in seconds.
      circuit_breaker: Optional breaker to trip if auth or quota fails.

    Returns:
      Tuple ``(authenticated, auth_status, message)``.
    """
    key = backend.strip().lower()
    if key == "mock":
        return True, "ok", "mock backend ready"
    if key in {"openai", "openai_compatible", "vllm", "ollama"}:
        return _probe_openai_auth(
            api_base, api_key_env, timeout_seconds, circuit_breaker
        )
    if key not in _CLI_AUTH_PROBE_COMMANDS:
        return True, "skipped", f"no built-in auth probe for {key!r}"

    binary_name = executable or _CLI_DEFAULT_EXECUTABLES[key]
    resolved_bin = shutil.which(binary_name)
    if resolved_bin is None:
        return (
            False,
            "missing_executable",
            f"CLI binary not found: {binary_name}",
        )

    cmd = [resolved_bin, *_CLI_AUTH_PROBE_COMMANDS[key]]
    try:
        completed = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=_build_discovery_env(),
        )
    except (subprocess.SubprocessError, OSError) as error:
        return False, "probe_failed", str(error)[:240]
    return _classify_cli_auth_probe(key, completed, circuit_breaker)


def _availability_for_backend(
    backend: str,
    *,
    api_base: str | None,
    api_key_env: str,
    probe_auth: bool,
    timeout_seconds: float,
    circuit_breaker: base.AuthCircuitBreaker | None,
) -> BackendAvailability:
    """Collects executable, auth probe, and model list for one backend."""
    key = backend.strip().lower()
    binary_name = _CLI_DEFAULT_EXECUTABLES.get(key)
    resolved_bin = shutil.which(binary_name) if binary_name else None

    if binary_name and resolved_bin is None:
        auth_ok, status, message = (
            False,
            "missing_executable",
            f"CLI binary not found: {binary_name}",
        )
        authenticated: bool | None = False if probe_auth else None
    elif probe_auth:
        auth_ok, status, message = probe_backend_auth(
            key,
            executable=binary_name,
            api_base=api_base,
            api_key_env=api_key_env,
            timeout_seconds=min(timeout_seconds, 10.0),
            circuit_breaker=circuit_breaker,
        )
        authenticated = auth_ok
    else:
        auth_ok, status, message = True, "skipped", "auth probe skipped"
        authenticated = None

    models: tuple[ModelInfo, ...] = ()
    if key != "mock" and (auth_ok or not probe_auth):
        if binary_name is None or resolved_bin is not None:
            try:
                _, found = _discover_single_backend(
                    key, api_base, timeout_seconds
                )
                models = tuple(found)
            except ValueError:
                models = ()

    available = bool(auth_ok) and (
        binary_name is None or resolved_bin is not None
    )
    return BackendAvailability(
        backend=key,
        available=available,
        executable=resolved_bin,
        authenticated=authenticated,
        auth_status=status,
        auth_message=message,
        models=models,
        family=base.canonical_family(key),
    )


def discover_backends(
    backends: Sequence[str] | None = None,
    *,
    api_base: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    probe_auth: bool = True,
    timeout_seconds: float = 15.0,
    circuit_breaker: base.AuthCircuitBreaker | None = None,
) -> dict[str, BackendAvailability]:
    """Discovers backend availability, models, and single pre-flight auth state.

    Executes at most one non-interactive auth probe per backend with
    ``BROWSER=false`` so unauthenticated CLIs never spawn browser login spam.

    Args:
      backends: Optional subset of backend names to probe; defaults to
        ``("agy", "claude", "codex", "openai")`` plus any custom registered
        backends (excluding ``"mock"``).
      api_base: Optional OpenAI-compatible endpoint base URL.
      api_key_env: Environment variable holding an HTTP bearer token.
      probe_auth: Whether to run the single non-interactive auth probe.
      timeout_seconds: Per-backend subprocess/HTTP timeout in seconds.
      circuit_breaker: Optional batch circuit breaker updated on auth/quota
        failures.

    Returns:
      Mapping from canonical backend name to :class:`BackendAvailability`.
    """
    if backends is None:
        targets = ["agy", "claude", "codex", "openai"]
        for registered in registry.list_registered_backends():
            if registered not in targets and registered != "mock":
                targets.append(registered)
    else:
        targets = list(dict.fromkeys(b.strip().lower() for b in backends if b))

    report: dict[str, BackendAvailability] = {}
    for name in targets:
        report[name] = _availability_for_backend(
            name,
            api_base=api_base,
            api_key_env=api_key_env,
            probe_auth=probe_auth,
            timeout_seconds=timeout_seconds,
            circuit_breaker=circuit_breaker,
        )
    return report
