"""Atomic JSON/JSONL persistence and resumable context memory layout."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
import contextlib
import importlib
import json
import os
import pathlib
import tempfile
from typing import Any

from hypothesis_engine import config
from hypothesis_engine import exceptions
from hypothesis_engine import models


def _optional_import(module_name: str) -> Any:
    """Imports an optional module, returning None if unavailable."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


_FCNTL: Any = _optional_import("fcntl")

RUN_FILES: dict[str, str] = {
    "plan_config": "plan_config.json",
    "context_memory": "context_memory.json",
    "grounding_corpus": "grounding_corpus.json",
    "proximity_graph": "proximity_graph.json",
    "tournament_state": "tournament_state.json",
    "research_overview_md": "research_overview.md",
    "research_overview_json": "research_overview.json",
    "hypothesis_handoff": "hypothesis_handoff.json",
}

RUN_SUBDIRS: tuple[str, ...] = ("packets", "checkpoints", "schedules")


def ensure_run_dir(run_dir: pathlib.Path | str) -> pathlib.Path:
    """Validates and creates a run directory safely, returning its path.

    Args:
      run_dir: Destination run directory path.

    Returns:
      Resolved ``pathlib.Path`` of the ensured directory.

    Raises:
      exceptions.PersistenceError: If the path is empty, points to an existing
        regular file, or cannot be created.
    """
    raw = str(run_dir).strip()
    if not raw:
        raise exceptions.PersistenceError("run_dir must be a non-empty path.")
    path = pathlib.Path(raw).expanduser().resolve()
    if path.exists() and not path.is_dir():
        raise exceptions.PersistenceError(
            f"run_dir path exists and is not a directory: {path}",
            details={"run_dir": str(path)},
        )
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise exceptions.PersistenceError(
            f"Failed to create run directory {path}: {exc}",
            details={"run_dir": str(path)},
        ) from exc
    return path


def ensure_run_subdir(
    run_dir: pathlib.Path | str,
    subdir: str,
) -> pathlib.Path:
    """Ensures a canonical run subdirectory exists without path traversal."""
    base = ensure_run_dir(run_dir)
    if "/" in subdir or "\\" in subdir or ".." in subdir:
        raise exceptions.PersistenceError(
            f"Invalid subdirectory name: {subdir!r}",
            details={"subdir": subdir},
        )
    target = (base / subdir).resolve()
    if target.parent != base:
        raise exceptions.PersistenceError(
            f"Subdirectory escaped run_dir: {subdir!r}",
            details={"run_dir": str(base), "subdir": subdir},
        )
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise exceptions.PersistenceError(
            f"Failed to create run subdirectory {target}: {exc}",
            details={"path": str(target)},
        ) from exc
    return target


def run_file_path(
    run_dir: pathlib.Path | str,
    artifact_key: str,
) -> pathlib.Path:
    """Returns the canonical path for a named artifact inside ``run_dir``."""
    base = pathlib.Path(run_dir).expanduser().resolve()
    filename = RUN_FILES.get(artifact_key, artifact_key)
    target = (base / filename).resolve()
    if base not in target.parents and target != base:
        raise exceptions.PersistenceError(
            f"Artifact path escapes run_dir: {artifact_key!r}",
            details={"run_dir": str(base), "artifact_key": artifact_key},
        )
    return target


@contextlib.contextmanager
def file_lock(lock_path: pathlib.Path | str) -> Iterator[None]:
    """Acquires an exclusive advisory lock around critical file updates.

    Args:
      lock_path: Path to the advisory lock file.

    Yields:
      None while holding the exclusive lock.
    """
    target = pathlib.Path(lock_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a+", encoding="utf-8") as handle:
        if _FCNTL is not None:
            _FCNTL.flock(handle.fileno(), _FCNTL.LOCK_EX)
        try:
            yield
        finally:
            if _FCNTL is not None:
                _FCNTL.flock(handle.fileno(), _FCNTL.LOCK_UN)


def atomic_write_bytes(path: pathlib.Path | str, data: bytes) -> pathlib.Path:
    """Atomically writes raw bytes using temp file + fsync + os.replace."""
    dest = pathlib.Path(path)
    tmp_path: pathlib.Path | None = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            prefix=f".{dest.name}.",
            suffix=".tmp",
            dir=str(dest.parent),
        )
        tmp_path = pathlib.Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        os.replace(tmp_path, dest)
        tmp_path = None
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise exceptions.PersistenceError(
            f"Atomic write failed for {dest}: {exc}",
            details={"path": str(dest)},
        ) from exc
    return dest


def atomic_write_text(
    path: pathlib.Path | str,
    content: str,
    *,
    encoding: str = "utf-8",
) -> pathlib.Path:
    """Atomically writes UTF-8 text."""
    return atomic_write_bytes(path, content.encode(encoding))


def atomic_write_json(
    path: pathlib.Path | str,
    payload: Any,
    *,
    indent: int = 2,
    sort_keys: bool = False,
) -> pathlib.Path:
    """Atomically writes a strict JSON document (``allow_nan=False``)."""
    normalized = models.to_jsonable(payload)
    try:
        rendered = (
            json.dumps(
                normalized,
                indent=indent,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=sort_keys,
            )
            + "\n"
        )
    except (TypeError, ValueError) as exc:
        raise exceptions.PersistenceError(
            f"Failed to serialize JSON for {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    return atomic_write_text(path, rendered)


def atomic_write_jsonl(
    path: pathlib.Path | str,
    records: Sequence[Any],
) -> pathlib.Path:
    """Atomically writes a sequence of records as newline-delimited JSON."""
    lines: list[str] = []
    for record in records:
        normalized = models.to_jsonable(record)
        try:
            lines.append(
                json.dumps(normalized, ensure_ascii=False, allow_nan=False)
            )
        except (TypeError, ValueError) as exc:
            raise exceptions.PersistenceError(
                f"Failed to serialize JSONL record for {path}: {exc}",
                details={"path": str(path)},
            ) from exc
    content = "\n".join(lines) + ("\n" if lines else "")
    return atomic_write_text(path, content)


def append_jsonl(
    path: pathlib.Path | str,
    record: Any,
) -> pathlib.Path:
    """Appends one strict JSONL record atomically under an advisory lock."""
    dest = pathlib.Path(path)
    lock_path = dest.parent / f".{dest.name}.lock"
    existing = read_jsonl(dest) if dest.is_file() else []
    existing.append(models.to_jsonable(record))
    with file_lock(lock_path):
        return atomic_write_jsonl(dest, existing)


def read_text(path: pathlib.Path | str, *, encoding: str = "utf-8") -> str:
    """Reads UTF-8 text from disk."""
    src = pathlib.Path(path)
    try:
        return src.read_text(encoding=encoding)
    except OSError as exc:
        raise exceptions.PersistenceError(
            f"Failed to read text file {src}: {exc}",
            details={"path": str(src)},
        ) from exc


def read_json(path: pathlib.Path | str) -> Any:
    """Reads and parses a JSON file from disk."""
    src = pathlib.Path(path)
    raw = read_text(src)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise exceptions.PersistenceError(
            f"Invalid JSON in {src}: {exc}",
            details={"path": str(src)},
        ) from exc


def read_jsonl(path: pathlib.Path | str) -> list[Any]:
    """Reads a JSONL checkpoint file, skipping blank lines."""
    src = pathlib.Path(path)
    raw = read_text(src)
    records: list[Any] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            records.append(json.loads(stripped))
        except json.JSONDecodeError as exc:
            raise exceptions.PersistenceError(
                f"Invalid JSONL at {src}:{line_no}: {exc}",
                details={"path": str(src), "line": line_no},
            ) from exc
    return records


def default_context_memory(plan_config: models.PlanConfig) -> dict[str, Any]:
    """Constructs the initial resumable ``context_memory.json`` state."""
    return {
        "schema_version": config.SCHEMA_VERSION,
        "run_id": plan_config.run_id,
        "updated_at": models.utc_now_iso(),
        "current_round": 0,
        "calls_used": 0,
        "hypotheses": {},
        "reflections": [],
        "matches": [],
        "meta_reviews": [],
        "discriminating_experiments": [],
        "proximity_graph": None,
        "tournament_state": None,
        "grounding_summary": {},
        "telemetry_history": [],
        "stage_checkpoints": [],
    }


def load_context_memory(run_dir: pathlib.Path | str) -> dict[str, Any]:
    """Loads ``context_memory.json`` from ``run_dir``."""
    path = run_file_path(run_dir, "context_memory")
    if not path.is_file():
        raise exceptions.PersistenceError(
            f"context_memory.json not found in {run_dir}. "
            "Run configure_hypothesis_run first.",
            details={"run_dir": str(run_dir)},
        )
    loaded = read_json(path)
    if not isinstance(loaded, dict):
        raise exceptions.PersistenceError(
            f"context_memory.json must be a JSON object: {path}"
        )
    return loaded


def save_context_memory(
    run_dir: pathlib.Path | str,
    memory: Mapping[str, Any],
) -> pathlib.Path:
    """Atomically saves ``context_memory.json`` under an advisory lock."""
    path = run_file_path(run_dir, "context_memory")
    lock_path = path.parent / f".{path.name}.lock"
    payload = dict(memory)
    payload["updated_at"] = models.utc_now_iso()
    with file_lock(lock_path):
        return atomic_write_json(path, payload)


def update_context_memory(
    run_dir: pathlib.Path | str,
    updater: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Performs a locked read-modify-write update on ``context_memory.json``."""
    path = run_file_path(run_dir, "context_memory")
    lock_path = path.parent / f".{path.name}.lock"
    with file_lock(lock_path):
        current = load_context_memory(run_dir)
        updated = updater(current)
        updated["updated_at"] = models.utc_now_iso()
        atomic_write_json(path, updated)
        return updated


def load_plan_config(run_dir: pathlib.Path | str) -> models.PlanConfig:
    """Loads and validates ``plan_config.json`` from ``run_dir``."""
    path = run_file_path(run_dir, "plan_config")
    if not path.is_file():
        raise exceptions.PersistenceError(
            f"plan_config.json not found in {run_dir}. "
            "Run configure_hypothesis_run first.",
            details={"run_dir": str(run_dir)},
        )
    raw = read_json(path)
    if not isinstance(raw, Mapping):
        raise exceptions.PersistenceError(
            f"plan_config.json must be a JSON object: {path}"
        )
    return models.PlanConfig.from_mapping(raw)
