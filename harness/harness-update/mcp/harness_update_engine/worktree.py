"""Isolated git worktree management and content-addressed EvoDAG lineage."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import pathlib
import shutil
import subprocess
import tempfile
from typing import Any

from harness_update_engine import config
from harness_update_engine import exceptions
from harness_update_engine import models


def _run_git(
    repo: pathlib.Path, args: Sequence[str], *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Runs a git command inside ``repo``."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise exceptions.WorktreeError(
            f"git {' '.join(args)} failed: {proc.stderr.strip()}",
            details={
                "repo": str(repo),
                "args": list(args),
                "returncode": proc.returncode,
                "stderr": proc.stderr.strip(),
            },
        )
    return proc


def short_sandbox_dir(
    label: str, *, base_dir: pathlib.Path | None = None
) -> pathlib.Path:
    """Returns a short ``sb-<sha1[:12]>`` path so AF_UNIX sockets stay valid."""
    digest = hashlib.sha1(label.encode("utf-8")).hexdigest()[:12]
    root = (
        base_dir
        if base_dir is not None
        else pathlib.Path(tempfile.gettempdir())
    )
    return root / f"sb-{digest}"


def head_commit(repo_root: str | pathlib.Path) -> str:
    """Returns the current HEAD commit SHA of ``repo_root``."""
    repo = config.resolve_repo_root(repo_root)
    return _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()


def create_worktree(
    repo_root: str | pathlib.Path,
    *,
    label: str,
    base_ref: str = "HEAD",
    worktree_parent: pathlib.Path | None = None,
) -> tuple[pathlib.Path, str]:
    """Creates a genuine isolated ``git worktree`` with a short sandbox path."""
    repo = config.resolve_repo_root(repo_root)
    stamp = config.utc_now_iso().replace(":", "").replace("-", "")
    unique_key = f"{label}-{stamp}-{head_commit(repo)[:8]}"
    wt_path = short_sandbox_dir(unique_key, base_dir=worktree_parent)
    branch = f"su/{wt_path.name}"
    if wt_path.exists():
        shutil.rmtree(wt_path)
    _run_git(
        repo,
        ["worktree", "add", "-b", branch, str(wt_path), base_ref],
    )
    return wt_path, branch


def remove_worktree(
    repo_root: str | pathlib.Path,
    worktree_path: str | pathlib.Path,
    *,
    branch: str | None = None,
) -> None:
    """Removes a git worktree and optionally deletes its temporary branch."""
    repo = config.resolve_repo_root(repo_root)
    wt = pathlib.Path(worktree_path).resolve()
    _run_git(repo, ["worktree", "remove", "--force", str(wt)], check=False)
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)
    _run_git(repo, ["worktree", "prune"], check=False)
    if branch:
        _run_git(repo, ["branch", "-D", branch], check=False)


def apply_file_edits(
    worktree_path: str | pathlib.Path,
    edits: Mapping[str, str],
    *,
    repo_root: str | pathlib.Path | None = None,
) -> list[str]:
    """Applies relative file edits strictly inside ``worktree_path``.

    Enforces two boundaries:
      1. Path traversal outside ``worktree_path`` is forbidden.
      2. Paths inside any declared ``owned_external_stores`` are forbidden.
    """
    wt = pathlib.Path(worktree_path).resolve()
    written: list[str] = []
    for rel_path, content in edits.items():
        clean = rel_path.strip().lstrip("/")
        if not clean or ".." in pathlib.Path(clean).parts:
            raise exceptions.BoundaryViolationError(
                f"Unsafe relative edit path: {rel_path!r}",
                details={"path": rel_path},
            )
        dest = (wt / clean).resolve()
        try:
            dest.relative_to(wt)
        except ValueError as exc:
            raise exceptions.BoundaryViolationError(
                f"Edit escapes worktree boundary: {rel_path!r}",
                details={"path": rel_path, "worktree": str(wt)},
            ) from exc
        config.assert_write_allowed(dest, repo_root=repo_root)
        config.atomic_write_text(dest, content)
        written.append(clean)
    return sorted(written)


def worktree_changed_files(worktree_path: str | pathlib.Path) -> list[str]:
    """Lists all modified and untracked relative file paths in a worktree."""
    wt = pathlib.Path(worktree_path).resolve()
    proc = _run_git(wt, ["status", "--porcelain"])
    files: list[str] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        if rel:
            files.append(rel)
    return sorted(set(files))


def worktree_diff(worktree_path: str | pathlib.Path) -> str:
    """Returns unified git diff including newly created untracked files."""
    wt = pathlib.Path(worktree_path).resolve()
    tracked = _run_git(wt, ["diff", "HEAD"]).stdout
    untracked_proc = _run_git(
        wt, ["ls-files", "--others", "--exclude-standard"]
    )
    parts = [tracked] if tracked else []
    for rel in sorted(untracked_proc.stdout.splitlines()):
        fpath = wt / rel
        if not fpath.is_file():
            continue
        lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        body = "\n".join(f"+{ln}" for ln in lines)
        parts.append(
            f"diff --git a/{rel} b/{rel}\n"
            f"new file mode 100644\n"
            f"--- /dev/null\n"
            f"+++ b/{rel}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n"
            f"{body}\n"
        )
    return "\n".join(parts)


def compute_tree_hash(worktree_path: str | pathlib.Path) -> str:
    """Computes a content-addressed SHA-256 digest of HEAD + worktree diff."""
    wt = pathlib.Path(worktree_path).resolve()
    head = head_commit(wt)
    diff_text = worktree_diff(wt)
    payload = f"{head}\n{diff_text}".encode()
    return hashlib.sha256(payload).hexdigest()


def record_evodag_node(
    *,
    worktree_path: str | pathlib.Path,
    branch: str,
    targets: Sequence[str],
    proposer_arm: str,
    patch_mode: str,
    parent_id: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> models.EvoDAGNode:
    """Appends one content-addressed ``EvoDAG`` node to ``evodag.jsonl``."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=True
    )
    wt = pathlib.Path(worktree_path).resolve()
    tree_hash = compute_tree_hash(wt)
    parent = parent_id or f"base-{head_commit(wt)[:12]}"
    node = models.EvoDAGNode(
        node_id=f"node-{tree_hash[:12]}",
        parent_id=parent,
        created_at=config.utc_now_iso(),
        targets=list(targets),
        branch=branch,
        worktree_path=str(wt),
        tree_hash=tree_hash,
        proposer_arm=proposer_arm,
        patch_mode=patch_mode,
        changed_files=worktree_changed_files(wt),
        metadata=dict(metadata) if metadata else {},
    )
    config.append_jsonl(base / "evodag.jsonl", node.to_dict())
    return node


def load_evodag(
    *,
    home: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Loads all recorded EvoDAG lineage nodes."""
    base = config.maintenance_home(
        override=home, repo_root=repo_root, create=False
    )
    return config.read_jsonl(base / "evodag.jsonl")
