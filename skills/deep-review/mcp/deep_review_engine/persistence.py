"""Atomic persistence and canonical run-directory layout for deep-review."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
import importlib
import json
import os
import pathlib
import tempfile
from typing import Any

from deep_review_engine import exceptions
from deep_review_engine import models


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


fcntl: Any = _optional_import("fcntl")
yaml: Any = _optional_import("yaml")

RUN_FILES: dict[str, str] = {
    "run_config": "run_config.json",
    "document_map": "document_map.json",
    "segments": "segments.json",
    "visual_manifest": "visual_manifest.json",
    "code_audit_manifest": "code_audit_manifest.json",
    "ledger": "ledger.json",
    "review": "review.md",
    "anchored_comments": "anchored_comments.json",
    "scorecard": "scorecard.json",
    "triage_state": "triage_state.json",
}

RUN_SUBDIRS: tuple[str, ...] = ("packets", "checkpoints", "visuals")


def ensure_run_dir(run_dir: pathlib.Path | str) -> pathlib.Path:
    """Creates the run directory if needed and returns its resolved path.

    Args:
        run_dir: Path to the review run output directory.

    Returns:
        Created ``pathlib.Path`` for the run directory.

    Raises:
        PersistenceError: If the directory cannot be created.
    """
    path = pathlib.Path(run_dir).expanduser()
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
    """Ensures a canonical run subdirectory exists.

    Args:
        run_dir: Run directory path.
        subdir: Subdirectory name (e.g. ``packets``, ``checkpoints``,
            ``visuals``).

    Returns:
        Path to the ensured subdirectory.
    """
    base = ensure_run_dir(run_dir)
    target = base / subdir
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
    """Returns the canonical file path for a named run artifact.

    Args:
        run_dir: Run directory path.
        artifact_key: Logical key in ``RUN_FILES`` or an explicit filename.

    Returns:
        Full ``pathlib.Path`` inside ``run_dir``.
    """
    filename = RUN_FILES.get(artifact_key, artifact_key)
    return pathlib.Path(run_dir).expanduser() / filename


@contextlib.contextmanager
def file_lock(lock_path: pathlib.Path | str) -> Iterator[None]:
    """Acquires an exclusive advisory lock around critical file updates.

    Args:
        lock_path: Path to the lock file to acquire.

    Yields:
        None while holding the exclusive lock.
    """
    target = pathlib.Path(lock_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a+", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_write_bytes(path: pathlib.Path | str, data: bytes) -> pathlib.Path:
    """Atomically writes raw bytes using temp file + fsync + os.replace.

    Args:
        path: Destination file path.
        data: Byte payload to write.

    Returns:
        Destination ``pathlib.Path``.

    Raises:
        PersistenceError: If writing, syncing, or replacing fails.
    """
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
    """Atomically writes UTF-8 text using temp file + fsync + os.replace.

    Args:
        path: Destination file path.
        content: Text content to persist.
        encoding: Character encoding (default UTF-8).

    Returns:
        Destination ``pathlib.Path``.
    """
    return atomic_write_bytes(path, content.encode(encoding))


def atomic_write_json(
    path: pathlib.Path | str,
    payload: Any,
    *,
    indent: int = 2,
    sort_keys: bool = False,
) -> pathlib.Path:
    """Atomically writes a strict JSON document (``allow_nan=False``).

    Args:
        path: Destination JSON file path.
        payload: Dataclass, dict, list, or primitive to serialize.
        indent: Pretty-print indentation spaces.
        sort_keys: Whether to sort dictionary keys alphabetically.

    Returns:
        Destination ``pathlib.Path``.

    Raises:
        PersistenceError: If JSON serialization or disk write fails.
    """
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


def atomic_write_yaml(
    path: pathlib.Path | str,
    payload: Any,
) -> pathlib.Path:
    """Atomically writes a YAML document using PyYAML safe_dump.

    Args:
        path: Destination YAML file path.
        payload: Dataclass, mapping, or sequence to serialize.

    Returns:
        Destination ``pathlib.Path``.

    Raises:
        PersistenceError: If PyYAML is unavailable or serialization fails.
    """
    if yaml is None:
        raise exceptions.PersistenceError(
            "PyYAML is required to write YAML artifacts.",
            details={"path": str(path)},
        )
    normalized = models.to_jsonable(payload)
    try:
        rendered = yaml.safe_dump(
            normalized,
            sort_keys=False,
            allow_unicode=True,
        )
    except yaml.YAMLError as exc:
        raise exceptions.PersistenceError(
            f"Failed to serialize YAML for {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    return atomic_write_text(path, rendered)


def locked_write_json(
    path: pathlib.Path | str,
    payload: Any,
    *,
    indent: int = 2,
) -> pathlib.Path:
    """Writes JSON atomically while holding a sibling advisory file lock.

    Args:
        path: Destination JSON file path.
        payload: Data to serialize.
        indent: Pretty-print indentation spaces.

    Returns:
        Destination ``pathlib.Path``.
    """
    dest = pathlib.Path(path)
    lock_path = dest.parent / f".{dest.name}.lock"
    with file_lock(lock_path):
        return atomic_write_json(dest, payload, indent=indent)


def locked_update_json(
    path: pathlib.Path | str,
    updater: Callable[[Any], Any],
    *,
    default: Any = None,
) -> Any:
    """Performs a locked read-modify-write update on a JSON file.

    Args:
        path: Target JSON file path.
        updater: Callable receiving current parsed data (or ``default`` if file
            does not exist) and returning updated data to persist.
        default: Initial value passed to ``updater`` when file is missing.

    Returns:
        The updated JSON-serializable payload written to disk.
    """
    dest = pathlib.Path(path)
    lock_path = dest.parent / f".{dest.name}.lock"
    with file_lock(lock_path):
        current = read_json(dest) if dest.is_file() else default
        updated = updater(current)
        atomic_write_json(dest, updated)
        return updated


def read_text(path: pathlib.Path | str, *, encoding: str = "utf-8") -> str:
    """Reads UTF-8 text from disk, raising PersistenceError on I/O error.

    Args:
        path: Source file path.
        encoding: Text encoding.

    Returns:
        File contents as string.

    Raises:
        PersistenceError: If the file cannot be read.
    """
    src = pathlib.Path(path)
    try:
        return src.read_text(encoding=encoding)
    except OSError as exc:
        raise exceptions.PersistenceError(
            f"Failed to read text file {src}: {exc}",
            details={"path": str(src)},
        ) from exc


def read_json(path: pathlib.Path | str) -> Any:
    """Reads and parses a JSON file from disk.

    Args:
        path: Source JSON file path.

    Returns:
        Parsed JSON value.

    Raises:
        PersistenceError: If reading or JSON parsing fails.
    """
    src = pathlib.Path(path)
    raw = read_text(src)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise exceptions.PersistenceError(
            f"Invalid JSON in {src}: {exc}",
            details={"path": str(src)},
        ) from exc


def read_yaml(path: pathlib.Path | str) -> Any:
    """Reads and parses a YAML file using ``yaml.safe_load``.

    Args:
        path: Source YAML file path.

    Returns:
        Parsed YAML structure.

    Raises:
        PersistenceError: If PyYAML is unavailable or parsing fails.
    """
    if yaml is None:
        raise exceptions.PersistenceError(
            "PyYAML is required to read YAML artifacts.",
            details={"path": str(path)},
        )
    src = pathlib.Path(path)
    raw = read_text(src)
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise exceptions.PersistenceError(
            f"Invalid YAML in {src}: {exc}",
            details={"path": str(src)},
        ) from exc
