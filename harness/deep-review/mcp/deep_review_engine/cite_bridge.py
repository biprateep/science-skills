"""Forward-compatible CLI subprocess bridge to ``harness/cite-check/``.

Delegates 100% of citation extraction, bibliographic existence/retraction
verification, official BibTeX retrieval, OA full-text acquisition, claim-support
grounding, and suggested-citation verification to the sibling ``cite-check``
toolbox without importing or modifying ``harness/cite-check/`` internals.

Responses from ``cite-check`` are parsed permissively (unknown/new keys are
preserved verbatim) so concurrent upgrades to ``cite-check`` drop in without
breaking ``deep-review``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import contextlib
import dataclasses
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
from typing import Any

_DEFAULT_TIMEOUT_SECONDS = 120.0
_CITE_CHECK_DIR_ENV = "CITE_CHECK_SKILL_DIR"


@dataclasses.dataclass(frozen=True)
class CiteCheckBridgeConfig:
    """Resolved paths and execution settings for the ``cite-check`` bridge.

    Attributes:
      skill_dir: Resolved path to ``harness/cite-check/``.
      server_path: Resolved path to ``harness/cite-check/mcp/server.py``.
      python_bin: Preferred Python interpreter (toolbox venv if present, else
        ``sys.executable``).
      timeout_seconds: Subprocess wall-clock timeout per tool call in seconds.
    """

    skill_dir: pathlib.Path
    server_path: pathlib.Path
    python_bin: pathlib.Path
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS


def locate_cite_check(
    skill_dir: pathlib.Path | str | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
) -> CiteCheckBridgeConfig | None:
    """Locates the sibling ``cite-check`` skill server and preferred Python.

    Lookup order:
      1. Explicit ``skill_dir`` argument.
      2. ``CITE_CHECK_SKILL_DIR`` environment variable.
      3. Sibling ``<skills_root>/cite-check`` relative to this file.

    Args:
      skill_dir: Optional explicit path to the ``cite-check`` skill directory.
      timeout_seconds: Default subprocess timeout in seconds.

    Returns:
      A :class:`CiteCheckBridgeConfig` if ``mcp/server.py`` exists, else
      ``None``.
    """
    candidates: list[pathlib.Path] = []
    if skill_dir is not None:
        candidates.append(pathlib.Path(skill_dir).expanduser())
    env_dir = os.environ.get(_CITE_CHECK_DIR_ENV, "").strip()
    if env_dir:
        candidates.append(pathlib.Path(env_dir).expanduser())
    # .../harness/deep-review/mcp/deep_review_engine/cite_bridge.py
    skills_root = pathlib.Path(__file__).resolve().parents[3]
    candidates.append(skills_root / "cite-check")

    for candidate in candidates:
        resolved = candidate.resolve()
        server_path = resolved / "mcp" / "server.py"
        if server_path.is_file():
            venv_py = resolved / "mcp" / ".venv" / "bin" / "python"
            python_bin = (
                venv_py if venv_py.is_file() else pathlib.Path(sys.executable)
            )
            return CiteCheckBridgeConfig(
                skill_dir=resolved,
                server_path=server_path,
                python_bin=python_bin,
                timeout_seconds=timeout_seconds,
            )
    return None


def _terminate_process_group(pid: int) -> None:
    """Sends SIGTERM then SIGKILL to a child process group."""
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
    time.sleep(0.5)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


def _run_subprocess(
    command: Sequence[str],
    timeout_seconds: float,
) -> subprocess.CompletedProcess[str]:
    """Runs a subprocess in its own process group with clean timeout cleanup."""
    process = subprocess.Popen(
        list(command),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _terminate_process_group(process.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.communicate(timeout=2.0)
        raise
    return subprocess.CompletedProcess(
        args=list(command),
        returncode=process.returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _parse_permissive_json(stdout: str) -> dict[str, Any] | None:
    """Decodes JSON stdout permissively, preserving all unknown keys."""
    stripped = stdout.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict):
        return parsed
    return {"data": parsed}


def _drop_none(params: Mapping[str, Any]) -> dict[str, Any]:
    """Returns a shallow copy omitting keys whose value is ``None``."""
    return {key: value for key, value in params.items() if value is not None}


class CiteCheckBridge:
    """Thin, forward-compatible CLI wrapper around ``cite-check``.

    Attributes:
      config: Resolved :class:`CiteCheckBridgeConfig`, or ``None`` if
        ``cite-check`` is not installed beside this skill.
    """

    def __init__(
        self,
        skill_dir: pathlib.Path | str | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        bridge_config: CiteCheckBridgeConfig | None = None,
    ) -> None:
        """Initializes the ``cite-check`` bridge.

        Args:
          skill_dir: Optional explicit path to ``harness/cite-check``.
          timeout_seconds: Default wall-clock timeout per CLI call in seconds.
          bridge_config: Optional pre-resolved config (overrides discovery).
        """
        self.config = (
            bridge_config
            if bridge_config is not None
            else locate_cite_check(
                skill_dir=skill_dir,
                timeout_seconds=timeout_seconds,
            )
        )

    @property
    def available(self) -> bool:
        """Whether ``harness/cite-check/mcp/server.py`` was located."""
        return self.config is not None

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Invokes one ``cite-check`` tool in CLI JSON mode.

        Preserves every field returned by ``cite-check`` (including newly added
        keys from concurrent upgrades) and attaches ``_bridge`` diagnostics when
        the bridge itself encounters a transport or parse failure.

        Args:
          tool_name: Public ``cite-check`` tool name (e.g., ``"ping"``,
            ``"verify_bib"``).
          arguments: Optional keyword-argument mapping serialized as JSON.
          timeout_seconds: Optional per-call timeout override in seconds.

        Returns:
          Parsed dictionary response from ``cite-check``, or a structured error
          dictionary with ``ok: False`` if unavailable, timed out, or malformed.
        """
        if self.config is None:
            return {
                "ok": False,
                "available": False,
                "error": (
                    "cite-check toolbox not found; install harness/cite-check "
                    "or set CITE_CHECK_SKILL_DIR."
                ),
                "tool": tool_name,
            }

        payload = json.dumps(
            dict(arguments) if arguments is not None else {},
            ensure_ascii=False,
        )
        command = [
            str(self.config.python_bin),
            str(self.config.server_path),
            "call",
            tool_name,
            payload,
        ]
        effective_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.config.timeout_seconds
        )
        try:
            completed = _run_subprocess(command, effective_timeout)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": (
                    f"cite-check tool {tool_name!r} timed out after "
                    f"{effective_timeout:.1f}s"
                ),
                "tool": tool_name,
                "timeout": True,
            }
        except OSError as error:
            return {
                "ok": False,
                "error": f"Failed to execute cite-check {tool_name!r}: {error}",
                "tool": tool_name,
            }

        parsed = _parse_permissive_json(completed.stdout)
        if parsed is not None:
            result = dict(parsed)
            result.setdefault("ok", completed.returncode == 0)
            result["_bridge_returncode"] = completed.returncode
            if completed.stderr.strip():
                result["_bridge_stderr"] = completed.stderr.strip()[:1000]
            return result

        stderr_snippet = completed.stderr.strip()[:600]
        stdout_snippet = completed.stdout.strip()[:600]
        detail = stderr_snippet or stdout_snippet or "no output"
        return {
            "ok": False,
            "error": (
                f"cite-check tool {tool_name!r} returned non-JSON "
                f"(exit {completed.returncode}): {detail}"
            ),
            "tool": tool_name,
            "_bridge_returncode": completed.returncode,
        }

    def ping(self) -> dict[str, Any]:
        """Checks ``cite-check`` health, version, and configured registries."""
        return self.call_tool("ping")

    def extract_cites(self, tex_path: str) -> dict[str, Any]:
        """Extracts manuscript citation occurrences and context sentences."""
        return self.call_tool("extract_cites", {"tex_path": tex_path})

    def verify_bib(
        self,
        bib_path: str,
        keys: Sequence[str] | None = None,
        tex_path: str | None = None,
    ) -> dict[str, Any]:
        """Verifies bibliography identities against official registries."""
        args = _drop_none(
            {
                "bib_path": bib_path,
                "keys": list(keys) if keys is not None else None,
                "tex_path": tex_path,
            }
        )
        return self.call_tool("verify_bib", args)

    def lint_bib(
        self,
        bib_path: str,
        keys: Sequence[str] | None = None,
        verify: bool = False,
    ) -> dict[str, Any]:
        """Runs advisory metadata lint checks on a ``.bib`` file."""
        args = _drop_none(
            {
                "bib_path": bib_path,
                "keys": list(keys) if keys is not None else None,
                "verify": verify,
            }
        )
        return self.call_tool("lint_bib", args)

    def verification_job(
        self,
        tex_path: str,
        bib_path: str | None = None,
        job_id: str | None = None,
        operation: str | None = None,
        budget: Mapping[str, Any] | None = None,
        priorities: Sequence[Mapping[str, Any]] | None = None,
        search_unresolved: bool | None = None,
    ) -> dict[str, Any]:
        """Runs or resumes a budgeted ``cite-check`` verification job."""
        args = _drop_none(
            {
                "tex_path": tex_path,
                "bib_path": bib_path,
                "job_id": job_id,
                "operation": operation,
                "budget": dict(budget) if budget is not None else None,
                "priorities": (
                    [dict(item) for item in priorities]
                    if priorities is not None
                    else None
                ),
                "search_unresolved": search_unresolved,
            }
        )
        return self.call_tool("verification_job", args)

    def resolve_citation(
        self,
        identifier: str | Sequence[str],
    ) -> dict[str, Any]:
        """Resolves one or more paper/repo identifiers via ``cite-check``."""
        value: str | list[str] = (
            identifier if isinstance(identifier, str) else list(identifier)
        )
        return self.call_tool("resolve_citation", {"identifier": value})

    def fetch_text(
        self,
        identifier: str,
        pdf_path: str | None = None,
        text_path: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        """Acquires cited paper or repository text via ``cite-check``."""
        args = _drop_none(
            {
                "identifier": identifier,
                "pdf_path": pdf_path,
                "text_path": text_path,
                "version": version,
            }
        )
        return self.call_tool("fetch_text", args)

    def find_passages(
        self,
        identifier: str,
        claims: Sequence[str],
        version: str | None = None,
    ) -> dict[str, Any]:
        """Retrieves candidate passages from a cited source for claims."""
        args = _drop_none(
            {
                "identifier": identifier,
                "claims": list(claims),
                "version": version,
            }
        )
        return self.call_tool("find_passages", args)

    def register_claims(
        self,
        tex_path: str,
        sentence_id: str,
        atoms: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Registers an atomic claim partition for a citing sentence."""
        return self.call_tool(
            "register_claims",
            {
                "tex_path": tex_path,
                "sentence_id": sentence_id,
                "atoms": [dict(atom) for atom in atoms],
            },
        )

    def record_support(
        self,
        workdir: str,
        key: str,
        claim: str,
        verdict: str,
        identifier: str,
        quotes: Sequence[str] | None = None,
        note: str | None = None,
        judge: str | None = None,
        context: str | None = None,
        version: str | None = None,
        tex_path: str | None = None,
        occurrence_id: str | None = None,
        atom_id: str | None = None,
        proposed_correction: str | None = None,
    ) -> dict[str, Any]:
        """Records an independent claim-support judgment in the ledger."""
        args = _drop_none(
            {
                "workdir": workdir,
                "key": key,
                "claim": claim,
                "verdict": verdict,
                "identifier": identifier,
                "quotes": list(quotes) if quotes is not None else None,
                "note": note,
                "judge": judge,
                "context": context,
                "version": version,
                "tex_path": tex_path,
                "occurrence_id": occurrence_id,
                "atom_id": atom_id,
                "proposed_correction": proposed_correction,
            }
        )
        return self.call_tool("record_support", args)

    def audit(
        self,
        tex_path: str,
        bib_path: str | None = None,
        policy: str = "exploratory",
        verify: bool = True,
        require_support: bool = False,
    ) -> dict[str, Any]:
        """Runs ``cite-check``'s audit gate under the requested policy."""
        args = _drop_none(
            {
                "tex_path": tex_path,
                "bib_path": bib_path,
                "policy": policy,
                "verify": verify,
                "require_support": require_support,
            }
        )
        return self.call_tool("audit", args)

    def correction_report(
        self,
        tex_path: str,
        bib_path: str | None = None,
        annotated: bool = False,
    ) -> dict[str, Any]:
        """Generates an actionable ``cite-check`` correction report."""
        args = _drop_none(
            {
                "tex_path": tex_path,
                "bib_path": bib_path,
                "annotated": annotated,
            }
        )
        return self.call_tool("correction_report", args)
