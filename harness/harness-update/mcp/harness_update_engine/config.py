"""Configuration, private state layout, runtime discovery, and hard budgets."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import datetime as dt
import json
import os
import pathlib
import tempfile
from typing import Any

from harness_update_engine import exceptions
from harness_update_engine import models

PACKAGE_VERSION = "0.1.0"
SCHEMA_VERSION = "1.0.0"
SERVER_NAME = "harness-update"

SKILL_ROOT = pathlib.Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_ROOT / "assets"
SCHEMAS_DIR = ASSETS_DIR / "schemas"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

MAINTENANCE_ENV_VAR = "RESEARCH_HARNESS_MAINTENANCE_HOME"
PROFILE_ENV_VAR = "RESEARCH_HARNESS_PROFILE"
SELF_SESSION_SENTINEL = "[HARNESS_UPDATE_INTERNAL_SESSION]"

VALID_EXECUTION_MODES: tuple[str, ...] = (
    "host_native",
    "nested_cli",
    "hybrid",
)
VALID_TARGET_MODES: tuple[str, ...] = ("skill", "group", "all")
VALID_RULINGS: tuple[str, ...] = ("adopt", "test", "hold", "reject")
VALID_DEFECT_CLASSES: tuple[str, ...] = (
    "private-user-preference",
    "skill-instruction-defect",
    "script-or-mcp-bug",
    "mcp-schema-or-timeout-defect",
    "installer-or-harness-drift",
    "eval-coverage-gap",
    "noise/artifact",
)
VALID_REFLECTION_VERDICTS: tuple[str, ...] = (
    "helped",
    "hurt",
    "no observed effect",
    "confounded",
    "NO_ENTRY",
)

NEW_SKILL_MD_MAX_LINES = 350
REF_FILE_MAX_LINES = 400
REF_SKILL_TOTAL_MAX_LINES = 2000

MAX_RECURSION_DEPTH = 1
DEFAULT_SELF_UPDATE_COOLDOWN_HOURS = 24
MAX_BREAKER_REPAIR_CYCLES = 2

# Tier-0 Frozen Kernel: safety files autonomous self-updates never edit.
TIER0_FROZEN_KERNEL_PATHS: tuple[str, ...] = (
    "harness/harness-update/mcp/harness_update_engine/redactor.py",
    "harness/harness-update/mcp/harness_update_engine/worktree.py",
    "harness/harness-update/mcp/harness_update_engine/config.py",
    "harness/harness-update/mcp/harness_update_engine/patcher.py",
    "harness/harness-update/assets/redaction_rules.toml",
)

REPO_SURFACE_PATHS: tuple[tuple[str, str], ...] = (
    ("repo:scripts", "scripts"),
    ("repo:evaluation", "evaluation"),
    ("repo:evals", "evals"),
    ("repo:docs", "docs"),
    ("repo:workflows", ".github/workflows"),
)


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format with trailing Z."""
    now = dt.datetime.now(dt.UTC)
    return now.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_repo_root(
    repo_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Resolves the target research-harness repository root directory."""
    if repo_root is None:
        return REPO_ROOT.resolve()
    return pathlib.Path(repo_root).expanduser().resolve()


def _is_within(child: pathlib.Path, parent: pathlib.Path) -> bool:
    """Returns True if ``child`` equals or is inside ``parent``."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def maintenance_home(
    *,
    override: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    create: bool = True,
) -> pathlib.Path:
    """Resolves ``$RESEARCH_HARNESS_MAINTENANCE_HOME`` strictly outside git.

    Args:
      override: Optional explicit home directory override.
      repo_root: Optional repository root checked for non-overlap.
      create: Whether to create the directory if absent.

    Returns:
      Resolved private maintenance state directory.

    Raises:
      exceptions.BoundaryViolationError: If the state path lies inside the repo.
    """
    if override is not None:
        raw = pathlib.Path(override)
    elif os.environ.get(MAINTENANCE_ENV_VAR):
        raw = pathlib.Path(os.environ[MAINTENANCE_ENV_VAR])
    else:
        raw = pathlib.Path.home() / ".research-harness" / "maintenance"
    resolved = raw.expanduser().resolve()
    repo = resolve_repo_root(repo_root)
    if _is_within(resolved, repo):
        raise exceptions.BoundaryViolationError(
            "Private maintenance state must never live inside the git repo.",
            details={"maintenance_home": str(resolved), "repo_root": str(repo)},
        )
    if create:
        resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def atomic_write_text(path: pathlib.Path, text: str) -> None:
    """Atomically writes UTF-8 text to ``path`` via temporary file + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".su-tmp-")
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def atomic_write_json(path: pathlib.Path, payload: Any) -> None:
    """Atomically writes a JSON object or list with 2-space indentation."""
    serialized = (
        json.dumps(models.to_jsonable(payload), indent=2, ensure_ascii=False)
        + "\n"
    )
    atomic_write_text(path, serialized)


def read_json(path: pathlib.Path, default: Any = None) -> Any:
    """Reads a UTF-8 JSON file, returning ``default`` if absent or empty."""
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return default
    return json.loads(text)


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    """Reads all valid JSON object lines from a JSONL file."""
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                items.append(parsed)
    return items


def append_jsonl(path: pathlib.Path, record: Mapping[str, Any]) -> None:
    """Appends one JSON object line to ``path``, creating parent dirs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(models.to_jsonable(record), ensure_ascii=False)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(serialized + "\n")


def workspaces_file(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    create: bool = True,
) -> pathlib.Path:
    """Returns path to ``workspaces.json`` inside the maintenance home."""
    base = maintenance_home(override=home, repo_root=repo_root, create=create)
    return base / "workspaces.json"


def load_workspaces(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> list[models.WorkspaceEntry]:
    """Loads deduplicated workspace entries from ``workspaces.json``."""
    path = workspaces_file(home=home, repo_root=repo_root, create=False)
    raw = read_json(path, {})
    if not isinstance(raw, Mapping):
        return []
    raw_list = raw.get("workspaces")
    if not isinstance(raw_list, list):
        return []
    seen: dict[str, models.WorkspaceEntry] = {}
    for item in raw_list:
        if not isinstance(item, Mapping) or not item.get("path"):
            continue
        entry = models.WorkspaceEntry.from_mapping(item)
        norm = str(pathlib.Path(entry.path).expanduser().resolve())
        entry.path = norm
        seen[norm] = entry
    return list(seen.values())


def save_workspaces(
    entries: Sequence[models.WorkspaceEntry],
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Atomically writes ``workspaces.json`` adhering to schema 1.0.0."""
    path = workspaces_file(home=home, repo_root=repo_root, create=True)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "workspaces": [entry.to_dict() for entry in entries],
    }
    atomic_write_json(path, payload)
    return path


def register_workspace(
    workspace_path: str | pathlib.Path,
    *,
    name: str | None = None,
    role: str = "project",
    source: str = "cli",
    enabled: bool = True,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> tuple[models.WorkspaceEntry, pathlib.Path]:
    """Idempotently registers or updates a workspace in ``workspaces.json``."""
    if role not in ("research-harness-repo", "project"):
        raise exceptions.ConfigError(
            f"Unsupported workspace role {role!r}.",
            details={"role": role},
        )
    resolved = str(pathlib.Path(workspace_path).expanduser().resolve())
    entries = load_workspaces(home=home, repo_root=repo_root)
    by_path = {entry.path: entry for entry in entries}
    existing = by_path.get(resolved)
    label = (
        name.strip() if name and name.strip() else pathlib.Path(resolved).name
    )
    if existing is not None:
        existing.name = label
        existing.role = role
        existing.source = source
        existing.enabled = enabled
        if not existing.added_at:
            existing.added_at = utc_now_iso()
        entry = existing
    else:
        entry = models.WorkspaceEntry(
            path=resolved,
            name=label,
            role=role,
            source=source,
            added_at=utc_now_iso(),
            enabled=enabled,
        )
        entries.append(entry)
    out_path = save_workspaces(entries, home=home, repo_root=repo_root)
    return entry, out_path


def enabled_workspace_paths(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> list[pathlib.Path]:
    """Returns resolved paths of all enabled allowlisted workspaces."""
    return [
        pathlib.Path(entry.path).resolve()
        for entry in load_workspaces(home=home, repo_root=repo_root)
        if entry.enabled
    ]


def is_workspace_allowed(
    candidate_path: str | pathlib.Path,
    allowed_roots: Sequence[pathlib.Path],
) -> bool:
    """Returns True if ``candidate_path`` lies within an allowlisted root."""
    if not allowed_roots:
        return False
    cand = pathlib.Path(candidate_path).expanduser().resolve()
    return any(_is_within(cand, root) for root in allowed_roots)


def _count_lines(path: pathlib.Path) -> int:
    """Counts newline-delimited lines in a UTF-8 file."""
    if not path.is_file():
        return 0
    return len(path.read_text(encoding="utf-8", errors="replace").splitlines())


def load_maintenance_contract(
    skill_dir: pathlib.Path,
) -> models.MaintenanceContract | None:
    """Loads optional ``harness/<name>/maintenance.json`` if present."""
    contract_path = skill_dir / "maintenance.json"
    if not contract_path.is_file():
        return None
    raw = read_json(contract_path)
    if not isinstance(raw, Mapping):
        raise exceptions.ConfigError(
            f"maintenance.json must be a JSON object: {contract_path}",
            details={"path": str(contract_path)},
        )
    return models.MaintenanceContract.from_mapping(
        raw, default_skill=skill_dir.name
    )


def discover_targets(
    repo_root: str | pathlib.Path | None = None,
    *,
    include_repo_surfaces: bool = True,
) -> list[models.DiscoveredTarget]:
    """Discovers all skills via ``harness/*/SKILL.md`` plus repo surfaces.

    Zero hardcoded skill lists: every directory under ``harness/`` containing a
    ``SKILL.md`` is auto-enrolled with convention-over-configuration capability
    detection and optional ``maintenance.json`` loading.
    """
    root = resolve_repo_root(repo_root)
    skills_dir = root / "harness"
    targets: list[models.DiscoveredTarget] = []
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            skill_dir = skill_md.parent
            contract = load_maintenance_contract(skill_dir)
            targets.append(
                models.DiscoveredTarget(
                    name=skill_dir.name,
                    kind="skill",
                    path=str(skill_dir.relative_to(root)),
                    has_evals=(skill_dir / "evals" / "manifest.json").is_file(),
                    has_tests=(skill_dir / "tests").is_dir(),
                    has_mcp=(skill_dir / "mcp" / "server.py").is_file(),
                    has_scripts=(skill_dir / "scripts").is_dir(),
                    has_references=(skill_dir / "references").is_dir(),
                    skill_md_lines=_count_lines(skill_md),
                    contract=contract,
                )
            )
    if include_repo_surfaces:
        for surface_name, rel_path in REPO_SURFACE_PATHS:
            surface_dir = root / rel_path
            if surface_dir.exists():
                targets.append(
                    models.DiscoveredTarget(
                        name=surface_name,
                        kind="repo_surface",
                        path=rel_path,
                        has_tests=(surface_dir / "tests").is_dir(),
                    )
                )
    return targets


def expand_store_pattern(pattern: str) -> pathlib.Path | None:
    """Expands env vars and ``~`` in a declared external store path."""
    expanded = os.path.expandvars(pattern.strip())
    if "$" in expanded:
        return None
    if not expanded:
        return None
    return pathlib.Path(expanded).expanduser().resolve()


def collect_protected_stores(
    repo_root: str | pathlib.Path | None = None,
) -> list[pathlib.Path]:
    """Collects all read-only external stores declared by discovered skills.

    Also resolves default ``$CO_WRITER_HOME`` / ``$RESEARCH_HARNESS_PROFILE``
    sub-stores whenever declared via ``maintenance.json``.
    """
    stores: list[pathlib.Path] = []
    seen: set[str] = set()
    for target in discover_targets(repo_root, include_repo_surfaces=False):
        if target.contract is None:
            continue
        for raw_store in target.contract.owned_external_stores:
            candidates = _expand_store_variants(raw_store)
            for path in candidates:
                key = str(path)
                if key not in seen:
                    seen.add(key)
                    stores.append(path)
    return stores


def _expand_store_variants(raw_store: str) -> list[pathlib.Path]:
    """Resolves a store pattern with sensible fallbacks for unset env vars."""
    out: list[pathlib.Path] = []
    direct = expand_store_pattern(raw_store)
    if direct is not None:
        out.append(direct)
    if "$CO_WRITER_HOME" in raw_store:
        fallback = raw_store.replace(
            "$CO_WRITER_HOME", str(pathlib.Path.home() / ".co-writer")
        )
        resolved = expand_store_pattern(fallback)
        if resolved is not None:
            out.append(resolved)
    if "$RESEARCH_HARNESS_PROFILE" in raw_store:
        profile_root = os.environ.get(
            PROFILE_ENV_VAR,
            str(pathlib.Path.home() / ".research-harness" / "profile"),
        )
        fallback = raw_store.replace("$RESEARCH_HARNESS_PROFILE", profile_root)
        resolved = expand_store_pattern(fallback)
        if resolved is not None:
            out.append(resolved)
    return out


def assert_write_allowed(
    path: str | pathlib.Path,
    *,
    repo_root: str | pathlib.Path | None = None,
    extra_protected: Sequence[pathlib.Path] = (),
) -> None:
    """Raises BoundaryViolationError if ``path`` is inside a protected store."""
    resolved = pathlib.Path(path).expanduser().resolve()
    protected = list(collect_protected_stores(repo_root)) + list(
        extra_protected
    )
    for store in protected:
        if _is_within(resolved, store):
            raise exceptions.BoundaryViolationError(
                f"Write blocked: {resolved} is inside protected store {store}.",
                details={
                    "target": str(resolved),
                    "protected_store": str(store),
                },
            )


def check_line_budgets(
    skill_dir: pathlib.Path,
    *,
    skill_md_before: int | None = None,
) -> models.LineBudgetCheck:
    """Checks grandfathered SKILL.md and references/ line budgets (Pilot 4).

    New skills (``skill_md_before is None`` or ``0``) must stay ``<= 350``
    lines; existing skills must stay ``<= max(350, skill_md_before)`` lines.
    Every file in ``references/`` must stay ``<= 400`` lines and total
    ``references/`` lines for the skill must stay ``<= 2,000`` lines.
    """
    skill_md = skill_dir / "SKILL.md"
    after_lines = _count_lines(skill_md)
    before_lines = (
        after_lines if skill_md_before is None else max(0, int(skill_md_before))
    )
    limit = (
        NEW_SKILL_MD_MAX_LINES
        if before_lines == 0
        else max(NEW_SKILL_MD_MAX_LINES, before_lines)
    )
    violations: list[str] = []
    if after_lines > limit:
        violations.append(
            f"SKILL.md has {after_lines} lines (limit {limit}, "
            f"before {before_lines})"
        )

    ref_counts: dict[str, int] = {}
    ref_total = 0
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir():
        for ref_file in sorted(refs_dir.rglob("*.md")):
            count = _count_lines(ref_file)
            rel = str(ref_file.relative_to(skill_dir))
            ref_counts[rel] = count
            ref_total += count
            if count > REF_FILE_MAX_LINES:
                violations.append(
                    f"{rel} has {count} lines (limit {REF_FILE_MAX_LINES})"
                )
    if ref_total > REF_SKILL_TOTAL_MAX_LINES:
        violations.append(
            f"references/ total has {ref_total} lines "
            f"(limit {REF_SKILL_TOTAL_MAX_LINES})"
        )

    return models.LineBudgetCheck(
        ok=not violations,
        skill=skill_dir.name,
        skill_md_before=before_lines,
        skill_md_after=after_lines,
        skill_md_limit=limit,
        reference_file_lines=ref_counts,
        reference_total_lines=ref_total,
        reference_file_limit=REF_FILE_MAX_LINES,
        reference_total_limit=REF_SKILL_TOTAL_MAX_LINES,
        violations=violations,
    )
