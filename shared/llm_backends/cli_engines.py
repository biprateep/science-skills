# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Thread-safe CLI LLM backends (agy, claude, codex) with pure-API isolation."""

from __future__ import annotations

import abc
from collections.abc import Iterator, Mapping, Sequence
import contextlib
import dataclasses
import json
import logging
import os
import pathlib
import random
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any

from shared.llm_backends import base
from shared.llm_backends import discovery
from shared.llm_backends import exceptions

_LOGGER = logging.getLogger(__name__)
_STDLIB_SUBPROCESS_RUN = subprocess.run

AGY_STREAM_JSON_THRESHOLD_BYTES = 32_768

_TEXT_ENVELOPE_KEYS: tuple[str, ...] = (
    "result",
    "response",
    "text",
    "content",
    "output",
    "message",
)
_FINAL_NDJSON_TYPES: frozenset[str] = frozenset(
    {
        "result",
        "response",
        "final",
        "assistant",
        "message",
        "item.completed",
        "turn.completed",
    }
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
_CLAUDE_DISALLOWED_ALL = (
    "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch,NotebookEdit,Task,Agent"
)
_CLAUDE_DISALLOWED_EXCEPT_READ = (
    "Bash,Edit,Write,Glob,Grep,WebFetch,WebSearch,NotebookEdit,Task,Agent"
)
_NUM_RE = r"[0-9](?:[0-9,_]*[0-9])?"
_CODEX_TOKENS_HEADER_RE = re.compile(
    rf"tokens\s+used\b(?:\s*[:=]\s*|\s*\n\s*|\s+)({_NUM_RE})",
    re.IGNORECASE,
)
_CODEX_BREAKDOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "input_tokens",
        re.compile(
            rf"(?:\binput(?:_tokens)?\s*[:=]\s*({_NUM_RE})|"
            rf"({_NUM_RE})\s+input(?:\s+tokens)?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "cached_input_tokens",
        re.compile(
            rf"(?:\bcached(?:_input_tokens)?\s*[:=]\s*({_NUM_RE})|"
            rf"({_NUM_RE})\s+cached(?:\s+input)?(?:\s+tokens)?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "output_tokens",
        re.compile(
            rf"(?:\boutput(?:_tokens)?\s*[:=]\s*({_NUM_RE})|"
            rf"({_NUM_RE})\s+output(?:\s+tokens)?\b)",
            re.IGNORECASE,
        ),
    ),
)


@dataclasses.dataclass(frozen=True)
class _AttemptSpec:
    """Immutable per-attempt command, stdin, env, and output-file settings."""

    command: list[str]
    stdin_text: str | None = None
    extra_env: Mapping[str, str] | None = None
    output_file: pathlib.Path | None = None


def _should_strip_env_key(key: str) -> bool:
    """Returns whether an env key belongs to a parent agent session."""
    if key in _PRESERVED_ENV_KEYS:
        return False
    if key in _STRIPPED_ENV_KEYS:
        return True
    return key.startswith(_STRIPPED_ENV_PREFIXES)


def build_sanitized_env(
    extra_env: Mapping[str, str] | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Builds a subprocess environment stripped of parent-agent session vars.

    Always sets ``BROWSER=false`` by default so nested CLI subprocesses cannot
    launch interactive OAuth browser tabs (can still be overridden explicitly
    via ``extra_env``).

    Args:
      extra_env: Optional key-value overrides applied after sanitization.
      base_env: Source environment mapping; defaults to ``os.environ``.

    Returns:
      Sanitized environment dictionary suitable for ``subprocess``.
    """
    source = os.environ if base_env is None else base_env
    sanitized = {
        key: value
        for key, value in source.items()
        if not _should_strip_env_key(key)
    }
    sanitized["BROWSER"] = "false"
    if extra_env is not None:
        sanitized.update(extra_env)
    return sanitized


def _parse_int_token(raw: str) -> int:
    """Converts a comma- or underscore-formatted integer token to ``int``."""
    return int(raw.replace(",", "").replace("_", ""))


def parse_codex_stderr_usage(stderr: str) -> dict[str, int]:
    """Parses ``codex exec`` stderr ``tokens used`` telemetry into usage dict.

    Supports both multi-line (``tokens used\\n12,345``) and single-line
    (``tokens used: 12,345 (input: 10,000, cached: 2,000, output: 2,345)``)
    formats emitted by OpenAI Codex CLI.

    Args:
      stderr: Raw standard error text captured from ``codex exec``.

    Returns:
      Dictionary containing ``total_tokens`` and any parsed token breakdown
      keys, or an empty dict if no token summary is present.
    """
    if not stderr:
        return {}
    header_match = _CODEX_TOKENS_HEADER_RE.search(stderr)
    if header_match is None:
        return {}
    usage: dict[str, int] = {
        "total_tokens": _parse_int_token(header_match.group(1))
    }
    tail = stderr[header_match.start() : header_match.end() + 200]
    for field_name, pattern in _CODEX_BREAKDOWN_PATTERNS:
        found = pattern.search(tail)
        if found is not None:
            raw_num = found.group(1) or found.group(2)
            if raw_num:
                usage[field_name] = _parse_int_token(raw_num)
    return usage


def _extract_from_content_list(items: Sequence[Any]) -> str | None:
    """Extracts concatenated text from a list of content blocks."""
    parts: list[str] = []
    for item in items:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, Mapping):
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
            else:
                nested = item.get("content")
                if isinstance(nested, str):
                    parts.append(nested)
    joined = "\n".join(part for part in parts if part)
    return joined if joined else None


def _matches_schema_top_level(
    obj: Mapping[str, Any],
    json_schema: Mapping[str, Any] | None,
) -> bool:
    """Returns True if ``obj`` looks like a direct match to ``json_schema``."""
    if not isinstance(json_schema, Mapping):
        return False
    required = json_schema.get("required")
    if isinstance(required, Sequence) and not isinstance(required, str):
        if required and all(str(field) in obj for field in required):
            return True
    properties = json_schema.get("properties")
    if isinstance(properties, Mapping) and properties:
        overlap = [key for key in obj if key in properties]
        if overlap and len(overlap) == len(obj):
            return True
    return False


def _extract_usage(obj: Mapping[str, Any]) -> dict[str, Any]:
    """Extracts a usage telemetry mapping from an envelope if present."""
    raw_usage = obj.get("usage")
    if isinstance(raw_usage, Mapping):
        return dict(raw_usage)
    return {}


def _unwrap_envelope_field(
    key: str,
    value: Any,
    metadata: dict[str, Any],
    json_schema: Mapping[str, Any] | None,
) -> tuple[str | None, dict[str, Any]]:
    """Extracts response text from one named JSON envelope field."""
    if isinstance(value, str):
        metadata["envelope_format"] = "json"
        metadata["envelope_key"] = key
        return value, metadata
    if isinstance(value, Mapping):
        nested_text, nested_meta = _unwrap_json_object(
            value, json_schema=json_schema
        )
        if nested_text is not None:
            metadata.update(nested_meta)
            return nested_text, metadata
    if isinstance(value, list):
        joined = _extract_from_content_list(value)
        if joined is not None:
            metadata["envelope_format"] = "json"
            metadata["envelope_key"] = key
            return joined, metadata
    return None, metadata


def _unwrap_nested_fields(
    obj: Mapping[str, Any],
    metadata: dict[str, Any],
    json_schema: Mapping[str, Any] | None,
) -> tuple[str | None, dict[str, Any]]:
    """Extracts text from ``item``, ``step_update``, or standard text keys."""
    nested_item = obj.get("item")
    if isinstance(nested_item, Mapping):
        nested_text, nested_meta = _unwrap_json_object(
            nested_item, json_schema=json_schema
        )
        if nested_text is not None:
            metadata.update(nested_meta)
            return nested_text, metadata

    step_update = obj.get("step_update")
    if isinstance(step_update, Mapping):
        step_usage = _extract_usage(step_update)
        if step_usage:
            metadata["usage"] = step_usage
        delta = step_update.get("text_delta")
        if isinstance(delta, str) and delta:
            metadata["envelope_format"] = "ndjson"
            return delta, metadata

    for key in _TEXT_ENVELOPE_KEYS:
        if key in obj and obj[key] is not None:
            text, updated_meta = _unwrap_envelope_field(
                key, obj[key], metadata, json_schema
            )
            if text is not None:
                return text, updated_meta
    return None, metadata


def _unwrap_json_object(
    obj: Mapping[str, Any],
    json_schema: Mapping[str, Any] | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Extracts response text and envelope metadata from one JSON object."""
    metadata: dict[str, Any] = {
        key: value
        for key, value in obj.items()
        if key not in _TEXT_ENVELOPE_KEYS
        and key not in ("structured_output", "item", "step_update")
    }
    usage = _extract_usage(obj)
    if usage:
        metadata["usage"] = usage

    if obj.get("status") == "ERROR" and obj.get("error"):
        metadata["is_error"] = True

    if _matches_schema_top_level(obj, json_schema):
        return json.dumps(obj, ensure_ascii=False), {
            "envelope_format": "structured_json",
            "usage": usage,
        }

    structured = obj.get("structured_output")
    if isinstance(structured, Mapping):
        metadata["envelope_format"] = "structured_output"
        return json.dumps(structured, ensure_ascii=False), metadata
    if isinstance(structured, str) and structured.strip():
        metadata["envelope_format"] = "structured_output"
        return structured, metadata

    return _unwrap_nested_fields(obj, metadata, json_schema)


def _parse_ndjson_events(stdout: str) -> list[dict[str, Any]]:
    """Parses line-delimited JSON objects from stdout."""
    events: list[dict[str, Any]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, dict):
            return []
        events.append(parsed)
    return events


def _collect_ndjson_usage(
    events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Extracts the latest usage dict from an NDJSON stream."""
    merged: dict[str, Any] = {}
    for event in events:
        usage = _extract_usage(event)
        if usage:
            merged.update(usage)
        step = event.get("step_update")
        if isinstance(step, Mapping):
            step_usage = _extract_usage(step)
            if step_usage:
                merged.update(step_usage)
    return merged


def _unwrap_ndjson_events(
    events: Sequence[Mapping[str, Any]],
    json_schema: Mapping[str, Any] | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Extracts the final result text and usage from an NDJSON event stream."""
    stream_usage = _collect_ndjson_usage(events)
    for event in reversed(events):
        event_kind = str(event.get("event") or event.get("type") or "").lower()
        if event_kind in _FINAL_NDJSON_TYPES or "result" in event:
            text, meta = _unwrap_json_object(event, json_schema=json_schema)
            if stream_usage and not meta.get("usage"):
                meta["usage"] = stream_usage
            if text is not None and text.strip():
                meta["envelope_format"] = "ndjson"
                meta["ndjson_event_count"] = len(events)
                return text, meta
            if meta.get("is_error") is True:
                raw_res = event.get("result")
                err_text = str(
                    event.get("error")
                    or (
                        raw_res.get("error")
                        if isinstance(raw_res, Mapping)
                        else ""
                    )
                )
                meta["envelope_format"] = "ndjson"
                meta["ndjson_event_count"] = len(events)
                return err_text, meta

    delta_parts: list[str] = []
    merged_meta: dict[str, Any] = {}
    if stream_usage:
        merged_meta["usage"] = stream_usage
    for event in events:
        text, meta = _unwrap_json_object(event, json_schema=json_schema)
        if meta.get("usage"):
            merged_meta["usage"] = meta["usage"]
        if text is not None:
            delta_parts.append(text)
    if delta_parts:
        merged_meta["envelope_format"] = "ndjson"
        merged_meta["ndjson_event_count"] = len(events)
        return "".join(delta_parts), merged_meta
    if stream_usage:
        return None, merged_meta
    return None, {}


def extract_cli_response_text(
    stdout: str,
    json_schema: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Unwraps response text from CLI JSON, NDJSON, or plain-text stdout."""
    stripped = stdout.strip()
    if not stripped:
        return "", {"envelope_format": "empty"}

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, dict):
        text, metadata = _unwrap_json_object(parsed, json_schema=json_schema)
        if text is not None:
            return text, metadata
        return stripped, {"envelope_format": "json_fallback", **metadata}
    if isinstance(parsed, list):
        dict_events = [item for item in parsed if isinstance(item, dict)]
        if dict_events:
            text, metadata = _unwrap_ndjson_events(
                dict_events, json_schema=json_schema
            )
            if text is not None:
                return text, metadata

    ndjson_events = _parse_ndjson_events(stripped)
    if ndjson_events:
        text, metadata = _unwrap_ndjson_events(
            ndjson_events, json_schema=json_schema
        )
        if text is not None:
            return text, metadata
        if metadata.get("usage"):
            return "", {"envelope_format": "ndjson_usage_only", **metadata}

    return stripped, {"envelope_format": "plain_text"}


def _restore_tree_writable(root: pathlib.Path) -> None:
    """Restores owner write permissions on a temp directory before cleanup."""
    try:
        os.chmod(root, 0o700)
    except OSError:
        return
    for dirpath, dirnames, filenames in os.walk(root):
        current = pathlib.Path(dirpath)
        for dirname in dirnames:
            with contextlib.suppress(OSError):
                os.chmod(current / dirname, 0o700)
        for filename in filenames:
            target = current / filename
            if target.is_symlink():
                continue
            with contextlib.suppress(OSError):
                os.chmod(target, 0o600)


@contextlib.contextmanager
def _isolated_cli_workspace() -> Iterator[tuple[pathlib.Path, pathlib.Path]]:
    """Creates an empty read-only ``0o555`` cwd and sibling writable helper dir.

    Yields:
      Tuple ``(cwd_path, helper_dir)`` where ``cwd_path`` is empty and
      ``0o555``, and ``helper_dir`` is ``0o700``.
    """
    with tempfile.TemporaryDirectory(prefix="llm_backend_cli_") as root:
        root_path = pathlib.Path(root)
        cwd_path = root_path / "cwd"
        helper_dir = root_path / "helper"
        cwd_path.mkdir(mode=0o700)
        helper_dir.mkdir(mode=0o700)
        with contextlib.suppress(OSError):
            os.chmod(cwd_path, 0o555)
        try:
            yield cwd_path, helper_dir
        finally:
            _restore_tree_writable(cwd_path)
            _restore_tree_writable(helper_dir)


def _stage_readonly_images(
    image_paths: Sequence[pathlib.Path],
    helper_dir: pathlib.Path,
) -> tuple[pathlib.Path, list[pathlib.Path]]:
    """Copies requested image files into a read-only ``0o555`` visuals dir."""
    visuals_dir = helper_dir / "visuals"
    visuals_dir.mkdir(mode=0o700, exist_ok=True)
    staged: list[pathlib.Path] = []
    for idx, raw_path in enumerate(image_paths):
        src = pathlib.Path(raw_path).expanduser().resolve()
        if not src.is_file():
            raise exceptions.BackendExecutionError(
                f"Multimodal image file not found: {src}"
            )
        dest_name = f"img_{idx:02d}_{src.name}"
        dest = visuals_dir / dest_name
        shutil.copy2(src, dest)
        with contextlib.suppress(OSError):
            os.chmod(dest, 0o444)
        staged.append(dest)
    with contextlib.suppress(OSError):
        os.chmod(visuals_dir, 0o555)
    return visuals_dir, staged


def _terminate_process_group(pid: int) -> None:
    """Sends SIGTERM, waits 0.5s, then sends SIGKILL to a process group."""
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
    time.sleep(0.5)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


def _run_with_process_group(
    command: Sequence[str],
    cwd: pathlib.Path,
    timeout_seconds: int,
    env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Runs a command in its own process group with clean timeout teardown."""
    process_env = dict(env) if env is not None else None
    if subprocess.run is not _STDLIB_SUBPROCESS_RUN:
        return subprocess.run(
            list(command),
            cwd=str(cwd),
            env=process_env,
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            start_new_session=True,
        )

    process = subprocess.Popen(
        list(command),
        cwd=str(cwd),
        env=process_env,
        stdin=subprocess.PIPE if stdin_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(
            input=stdin_text,
            timeout=timeout_seconds,
        )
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


def _strip_null_bytes(text: str) -> str:
    """Strips embedded NUL bytes that cannot be passed in subprocess argv."""
    return text.replace("\x00", "")


def _strip_schema_meta_keys(value: Any) -> Any:
    """Recursively drops Draft 2020-12 ``$schema`` and ``$id`` for AJV CLIs."""
    if isinstance(value, Mapping):
        return {
            key: _strip_schema_meta_keys(subvalue)
            for key, subvalue in value.items()
            if key not in ("$schema", "$id")
        }
    if isinstance(value, (list, tuple)):
        return [_strip_schema_meta_keys(item) for item in value]
    return value


def _render_command_template(
    template: Sequence[str],
    executable: str,
    prompt: str,
    model: str | None,
    effort: str | None,
    timeout_seconds: int,
    json_schema: str,
    schema_file: str,
    extra_args: Sequence[str],
) -> list[str]:
    """Renders a user-configured CLI command template with placeholders."""
    replacements = {
        "{executable}": executable,
        "{prompt}": _strip_null_bytes(prompt),
        "{model}": model or "",
        "{effort}": effort or "",
        "{timeout}": str(timeout_seconds),
        "{json_schema}": json_schema,
        "{schema_file}": schema_file,
    }
    rendered: list[str] = []
    for token in template:
        updated = token
        for placeholder, value in replacements.items():
            if placeholder in updated:
                updated = updated.replace(placeholder, value)
        rendered.append(updated)
    if extra_args:
        rendered.extend(extra_args)
    return rendered


def _prepare_ephemeral_codex_home(helper_dir: pathlib.Path) -> pathlib.Path:
    """Creates an isolated CODEX_HOME with zero MCPs and symlinked auth."""
    codex_home = helper_dir / "codex_home"
    codex_home.mkdir(mode=0o700, exist_ok=True)
    config_file = codex_home / "config.toml"
    config_file.write_text(
        "# Ephemeral isolated Codex config (no global MCP servers)\n",
        encoding="utf-8",
    )
    real_auth = pathlib.Path.home() / ".codex" / "auth.json"
    auth_link = codex_home / "auth.json"
    if real_auth.exists() and not auth_link.exists():
        with contextlib.suppress(OSError):
            auth_link.symlink_to(real_auth)
    return codex_home


def _extract_nonzero_error_text(stdout: str, stderr: str) -> str:
    """Extracts readable error text from JSON envelopes and stderr."""
    parts: list[str] = []
    raw_out = stdout.strip()
    if raw_out.startswith("{"):
        try:
            payload = json.loads(raw_out)
        except (json.JSONDecodeError, ValueError):
            payload = None
        if isinstance(payload, Mapping):
            for key in ("result", "error", "message"):
                val = payload.get(key)
                if isinstance(val, str) and val.strip():
                    parts.append(val.strip())
                    break
                if isinstance(val, Mapping):
                    nested = val.get("message") or val.get("detail")
                    if isinstance(nested, str) and nested.strip():
                        parts.append(nested.strip())
                        break
    if stderr.strip():
        parts.append(stderr.strip())
    if raw_out and not parts:
        parts.append(raw_out)
    elif raw_out and raw_out not in parts[0]:
        parts.append(raw_out)
    return "\n".join(parts).strip()


class BaseCLIEngine(base.LLMEngine):
    """Thread-safe base engine for isolated CLI-backed LLM workers.

    Every ``generate(request)`` call receives an immutable ``LLMRequest`` and
    executes inside a fresh read-only ``0o555`` working directory with a
    sibling ``0o700`` helper directory, stripped parent-session environment
    variables with ``BROWSER=false``, batch auth/quota circuit breaking,
    process-group timeout teardown, and thread-local jitter RNG.
    """

    def __init__(
        self,
        backend_config: base.BackendConfig,
        default_executable: str,
        seed: int = 42,
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
    ) -> None:
        """Initializes the CLI engine.

        Args:
          backend_config: Immutable backend configuration.
          default_executable: Default CLI binary name when not overridden.
          seed: Base seed used to derive thread-local jitter RNGs.
          circuit_breaker: Optional batch-shared auth/quota circuit breaker.
        """
        self._config = backend_config
        self._default_executable = default_executable
        self._seed = seed
        self._circuit_breaker = circuit_breaker
        self._thread_local = threading.local()
        self._rate_limit_lock = threading.Lock()
        self._cooldown_until: float = 0.0

    @property
    def name(self) -> str:
        """The engine identifier."""
        if self._config.name:
            return self._config.name
        if self._config.model:
            return f"{self._config.backend}:{self._config.model}"
        return self._config.backend

    @property
    def backend_type(self) -> str:
        """The canonical backend identifier."""
        return self._config.backend.strip().lower()

    @property
    def model_id(self) -> str:
        """The configured default model identifier."""
        return self._config.model or ""

    @property
    def executable(self) -> str:
        """The CLI binary path or command name."""
        if self._config.executable is not None:
            return self._config.executable
        return self._default_executable

    @property
    def supports_vision(self) -> bool:
        """Whether this CLI backend supports multimodal image inspection."""
        if self._config.supports_vision is not None:
            return self._config.supports_vision
        if self._config.command_template is not None:
            return False
        return discovery.infer_supports_vision(
            self._config.backend,
            self._config.model or "",
        )

    def _effective_system_prompt(self, request: base.LLMRequest) -> str:
        """Resolves the active system prompt for ``request``."""
        if request.system_prompt:
            return request.system_prompt
        if self._config.system_prompt:
            return self._config.system_prompt
        return base.DEFAULT_SYSTEM_PROMPT

    def _effective_model(self, request: base.LLMRequest) -> str | None:
        """Resolves the model identifier, treating ``'default'`` as None."""
        raw = request.model if request.model is not None else self._config.model
        if raw is None:
            return None
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() == "default":
            return None
        return cleaned

    def _effective_timeout(self, request: base.LLMRequest) -> int:
        """Resolves the per-call timeout in seconds."""
        if request.timeout_seconds is not None and request.timeout_seconds > 0:
            return int(request.timeout_seconds)
        return self._config.timeout_seconds

    def _effective_effort(self, request: base.LLMRequest) -> str | None:
        """Resolves and clamps the backend-specific effort level."""
        raw_effort = (
            request.effort
            if request.effort is not None
            else self._config.effort
        )
        return discovery.resolve_effort_for_backend(
            self._config.backend, raw_effort
        )

    def _get_thread_rng(self) -> random.Random:
        """Returns a thread-local RNG so parallel workers never share state."""
        rng = getattr(self._thread_local, "rng", None)
        if rng is None:
            tid = threading.get_ident()
            rng = random.Random(self._seed ^ (tid & 0xFFFFFFFF))
            self._thread_local.rng = rng
        return rng

    def _wait_for_cooldown(self) -> None:
        """Sleeps if another worker thread recently hit a rate limit."""
        with self._rate_limit_lock:
            remaining = self._cooldown_until - time.monotonic()
        if remaining > 0.0:
            time.sleep(remaining)

    def _sleep_before_retry(
        self,
        attempt: int,
        reason: str,
        *,
        is_rate_limit: bool = False,
    ) -> None:
        """Logs a retry warning, updates shared cooldown, and sleeps."""
        delay = base.compute_backoff_delay(
            attempt=attempt,
            base_delay_seconds=self._config.retry_base_delay_seconds,
            max_delay_seconds=self._config.retry_max_delay_seconds,
            rng=self._get_thread_rng(),
        )
        if is_rate_limit and delay > 0.0:
            with self._rate_limit_lock:
                self._cooldown_until = max(
                    self._cooldown_until,
                    time.monotonic() + delay,
                )
        _LOGGER.warning(
            "CLI engine %s retry %d/%d after %.2fs (%s)",
            self.name,
            attempt + 1,
            self._config.max_retries,
            delay,
            reason,
        )
        if delay > 0.0:
            time.sleep(delay)

    def _trip_breaker(self, kind: str, reason: str) -> None:
        """Trips the attached circuit breaker for this backend if present."""
        if self._circuit_breaker is not None:
            self._circuit_breaker.trip(
                self.backend_type, kind=kind, reason=reason
            )

    def _render_template(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> list[str] | None:
        """Renders ``command_template`` when configured, else returns None."""
        if self._config.command_template is None:
            return None
        schema_str = ""
        schema_file = ""
        if request.json_schema is not None:
            schema_str = json.dumps(
                dict(request.json_schema), ensure_ascii=False
            )
            schema_path = helper_dir / "schema.json"
            schema_path.write_text(schema_str, encoding="utf-8")
            schema_file = str(schema_path)
        return _render_command_template(
            template=self._config.command_template,
            executable=self.executable,
            prompt=request.prompt,
            model=self._effective_model(request),
            effort=self._effective_effort(request),
            timeout_seconds=self._effective_timeout(request),
            json_schema=schema_str,
            schema_file=schema_file,
            extra_args=self._config.extra_args,
        )

    @abc.abstractmethod
    def _prepare_attempt(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> _AttemptSpec:
        """Builds command, stdin, env overrides, and output file for one try."""

    def _extract_stderr_usage(self, stderr: str) -> dict[str, Any]:
        """Optional hook for subclasses to parse usage telemetry from stderr."""
        del stderr
        return {}

    def _merge_usage(
        self,
        metadata: dict[str, Any],
        stderr: str,
    ) -> None:
        """Merges stderr token telemetry into ``metadata['usage']``."""
        stderr_usage = self._extract_stderr_usage(stderr)
        if not stderr_usage:
            return
        existing = metadata.get("usage")
        merged = dict(existing) if isinstance(existing, Mapping) else {}
        for key, value in stderr_usage.items():
            merged.setdefault(key, value)
        metadata["usage"] = merged

    def _handle_nonzero_exit(
        self,
        completed: subprocess.CompletedProcess[str],
        attempt: int,
    ) -> None:
        """Raises typed errors, trips circuit breaker, or sleeps to retry."""
        combined = _extract_nonzero_error_text(
            completed.stdout, completed.stderr
        )
        snippet = combined[:600]
        message = (
            f"CLI engine {self.name!r} failed with exit code "
            f"{completed.returncode}: {snippet}"
        )
        if base.is_auth_error_message(combined):
            self._trip_breaker("auth", snippet or message)
            raise exceptions.BackendAuthError(message, backend=self.name)
        if base.is_hard_quota_message(combined):
            self._trip_breaker("quota", snippet or message)
            raise exceptions.BackendQuotaError(message, backend=self.name)

        is_rate_limited = base.is_rate_limit_message(combined)
        is_transient = (
            is_rate_limited
            or completed.returncode < 0
            or base.is_transient_error_message(combined)
        )
        if is_transient and attempt < self._config.max_retries:
            self._sleep_before_retry(
                attempt,
                f"exit code {completed.returncode}",
                is_rate_limit=is_rate_limited,
            )
            return
        if is_rate_limited:
            self._trip_breaker("quota", snippet or message)
            raise exceptions.BackendQuotaError(message, backend=self.name)
        raise exceptions.BackendExecutionError(
            message,
            backend=self.name,
            retriable=is_transient,
        )

    def _handle_error_envelope(
        self,
        error_msg: str,
        attempt: int,
    ) -> None:
        """Handles a JSON error envelope returned with exit code 0."""
        if base.is_auth_error_message(error_msg):
            self._trip_breaker("auth", error_msg[:400])
            raise exceptions.BackendAuthError(
                f"CLI engine {self.name!r} auth error: {error_msg[:400]}",
                backend=self.name,
            )
        if base.is_hard_quota_message(error_msg):
            self._trip_breaker("quota", error_msg[:400])
            raise exceptions.BackendQuotaError(
                f"CLI engine {self.name!r} quota exhausted: {error_msg[:400]}",
                backend=self.name,
            )
        is_rate = base.is_rate_limit_message(error_msg)
        if (
            is_rate or base.is_transient_error_message(error_msg)
        ) and attempt < self._config.max_retries:
            self._sleep_before_retry(
                attempt, "envelope error", is_rate_limit=is_rate
            )
            return
        if is_rate:
            self._trip_breaker("quota", error_msg[:400])
            raise exceptions.BackendQuotaError(
                f"CLI engine {self.name!r} rate limited: {error_msg[:400]}",
                backend=self.name,
            )
        raise exceptions.BackendExecutionError(
            f"CLI engine {self.name!r} returned error envelope: "
            f"{error_msg[:400]}",
            backend=self.name,
        )

    def _parse_completed_output(
        self,
        completed: subprocess.CompletedProcess[str],
        request: base.LLMRequest,
        attempt: int,
        output_file: pathlib.Path | None = None,
    ) -> tuple[str, dict[str, Any]] | None:
        """Validates CLI output and unwraps stdout; returns None on retry."""
        if completed.returncode != 0:
            self._handle_nonzero_exit(completed, attempt)
            return None

        if output_file is not None and output_file.is_file():
            file_text = output_file.read_text(encoding="utf-8").strip()
            if file_text:
                _, stdout_meta = extract_cli_response_text(
                    completed.stdout, json_schema=request.json_schema
                )
                meta: dict[str, Any] = {
                    "envelope_format": "output_last_message"
                }
                if stdout_meta.get("usage"):
                    meta["usage"] = stdout_meta["usage"]
                self._merge_usage(meta, completed.stderr)
                return file_text, meta

        text, metadata = extract_cli_response_text(
            completed.stdout, json_schema=request.json_schema
        )
        self._merge_usage(metadata, completed.stderr)
        if metadata.get("is_error") is True:
            self._handle_error_envelope(text or completed.stderr, attempt)
            return None
        if not text.strip():
            if attempt < self._config.max_retries:
                self._sleep_before_retry(attempt, "empty stdout")
                return None
            raise exceptions.BackendExecutionError(
                f"CLI engine {self.name!r} returned empty output",
                backend=self.name,
                retriable=True,
            )
        return text, metadata

    def _build_env_for_attempt(
        self,
        extra_env: Mapping[str, str] | None,
    ) -> dict[str, str]:
        """Builds a sanitized or inherited env with ``BROWSER=false``."""
        if self._config.isolate_harness:
            return build_sanitized_env(extra_env=extra_env)
        merged = dict(os.environ)
        merged["BROWSER"] = "false"
        if extra_env is not None:
            merged.update(extra_env)
        return merged

    def _execute_attempt(
        self,
        request: base.LLMRequest,
        timeout_seconds: int,
        attempt: int,
    ) -> tuple[str, dict[str, Any]] | None:
        """Runs one isolated CLI attempt; returns None when retry is needed."""
        if self._circuit_breaker is not None:
            self._circuit_breaker.check(self.backend_type)
        self._wait_for_cooldown()
        with _isolated_cli_workspace() as (temp_cwd, helper_dir):
            spec = self._prepare_attempt(request, helper_dir)
            env = self._build_env_for_attempt(spec.extra_env)
            try:
                completed = _run_with_process_group(
                    command=spec.command,
                    cwd=temp_cwd,
                    timeout_seconds=timeout_seconds,
                    env=env,
                    stdin_text=spec.stdin_text,
                )
            except (FileNotFoundError, PermissionError) as error:
                raise exceptions.BackendExecutionError(
                    f"CLI executable unavailable for {self.name!r}: "
                    f"{spec.command[0]!r}",
                    backend=self.name,
                ) from error
            except subprocess.TimeoutExpired as error:
                if attempt < self._config.max_retries:
                    self._sleep_before_retry(
                        attempt, f"timeout after {timeout_seconds}s"
                    )
                    return None
                raise exceptions.BackendExecutionError(
                    f"CLI engine {self.name!r} timed out after "
                    f"{timeout_seconds}s",
                    backend=self.name,
                    retriable=True,
                ) from error

            return self._parse_completed_output(
                completed,
                request,
                attempt,
                output_file=spec.output_file,
            )

    def _build_response(
        self,
        response_text: str,
        metadata: dict[str, Any],
        request: base.LLMRequest,
        model_id: str,
        attempt: int,
        start_time: float,
    ) -> base.LLMResponse:
        """Builds the final normalized ``LLMResponse`` from parsed output."""
        usage = (
            dict(metadata.pop("usage"))
            if isinstance(metadata.get("usage"), Mapping)
            else {}
        )
        envelope_format = str(metadata.get("envelope_format", "plain_text"))
        metadata["attempts"] = attempt + 1
        if request.metadata:
            metadata["request_metadata"] = dict(request.metadata)
        return base.LLMResponse(
            text=response_text,
            parsed_json=base.try_parse_json(response_text),
            model=model_id,
            backend=self.name,
            envelope_format=envelope_format,
            usage=usage,
            metadata=metadata,
            needs_host_vision=False,
            latency_seconds=time.monotonic() - start_time,
        )

    def generate(self, request: base.LLMRequest) -> base.LLMResponse:
        """Executes the CLI in an isolated workspace for ``request``."""
        model_id = self._effective_model(request) or ""
        if request.image_paths and not self.supports_vision:
            return base.LLMResponse(
                text="",
                parsed_json=None,
                model=model_id,
                backend=self.name,
                envelope_format="host_vision",
                usage={},
                metadata={
                    "reason": "backend does not support multimodal images",
                    "image_paths": [str(path) for path in request.image_paths],
                },
                needs_host_vision=True,
                latency_seconds=0.0,
            )
        if self._circuit_breaker is not None:
            self._circuit_breaker.check(self.backend_type)

        timeout_seconds = self._effective_timeout(request)
        start_time = time.monotonic()

        for attempt in range(self._config.max_retries + 1):
            outcome = self._execute_attempt(request, timeout_seconds, attempt)
            if outcome is not None:
                return self._build_response(
                    outcome[0],
                    outcome[1],
                    request,
                    model_id,
                    attempt,
                    start_time,
                )

        raise exceptions.BackendExecutionError(
            f"CLI engine {self.name!r} exhausted all retries",
            backend=self.name,
            retriable=True,
        )


class AgyCLIEngine(BaseCLIEngine):
    """CLI backend backed by Google Antigravity ``agy``.

    Executes inside an empty ``0o555`` read-only cwd to prevent workspace-tool
    loops on pure-API calls, and routes prompts above
    ``AGY_STREAM_JSON_THRESHOLD_BYTES`` (32 KiB) over stdin using NDJSON
    ``--input-format stream-json --output-format stream-json``.
    """

    def __init__(
        self,
        backend_config: base.BackendConfig,
        seed: int = 42,
        stream_json_threshold_bytes: int = AGY_STREAM_JSON_THRESHOLD_BYTES,
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
    ) -> None:
        """Initializes the Antigravity CLI engine."""
        super().__init__(
            backend_config=backend_config,
            default_executable="agy",
            seed=seed,
            circuit_breaker=circuit_breaker,
        )
        self._stream_threshold = max(0, int(stream_json_threshold_bytes))

    def _compose_prompt(
        self,
        request: base.LLMRequest,
        staged_images: Sequence[pathlib.Path],
    ) -> str:
        """Combines system prompt, user prompt, and tool-usage hints."""
        parts: list[str] = []
        sys_prompt = _strip_null_bytes(
            self._effective_system_prompt(request)
        ).strip()
        if sys_prompt:
            parts.append(
                f"<system_instructions>\n{sys_prompt}\n</system_instructions>"
            )
        parts.append(_strip_null_bytes(request.prompt))
        if staged_images:
            lines = [
                "Inspect the staged read-only image file(s) using `view_file`:"
            ]
            lines.extend(f"- {path}" for path in staged_images)
            parts.append("\n".join(lines))
        else:
            parts.append(
                "Do NOT call any tools, shell commands, file readers, or web "
                "search; answer directly in one turn with JSON only."
            )
        return _strip_null_bytes("\n\n".join(parts))

    def _append_agy_options(
        self,
        command: list[str],
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
        visuals_dir: pathlib.Path | None,
    ) -> None:
        """Appends isolation, model, effort, timeout, and schema flags."""
        command.append("--disable-slash-commands")
        if self._config.isolate_harness:
            command.append("--sandbox")
        if visuals_dir is not None:
            command.extend(["--add-dir", str(visuals_dir)])

        model_id = self._effective_model(request)
        if model_id:
            command.extend(["--model", model_id])
        resolved_effort = self._effective_effort(request)
        if resolved_effort and not discovery.model_id_encodes_effort(model_id):
            command.extend(["--effort", resolved_effort])

        timeout_s = self._effective_timeout(request)
        if timeout_s > 0:
            command.extend(["--print-timeout", f"{timeout_s}s"])

        if request.json_schema is not None:
            schema_path = helper_dir / "schema.json"
            schema_path.write_text(
                json.dumps(dict(request.json_schema), ensure_ascii=False),
                encoding="utf-8",
            )
            command.extend(["--json-schema", str(schema_path)])

        command.extend(["--log-file", str(helper_dir / "agy.log")])
        if self._config.extra_args:
            command.extend(self._config.extra_args)

    def _prepare_attempt(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> _AttemptSpec:
        """Builds ``agy`` argv and optional ``stream-json`` stdin payload."""
        templated = self._render_template(request, helper_dir)
        if templated is not None:
            return _AttemptSpec(command=templated)

        visuals_dir: pathlib.Path | None = None
        staged_images: list[pathlib.Path] = []
        if request.image_paths:
            visuals_dir, staged_images = _stage_readonly_images(
                request.image_paths, helper_dir
            )

        effective_prompt = self._compose_prompt(request, staged_images)
        use_stream_json = (
            len(effective_prompt.encode("utf-8")) > self._stream_threshold
        )

        command = [self.executable]
        stdin_text: str | None = None
        if use_stream_json:
            command.extend(
                [
                    "--input-format",
                    "stream-json",
                    "--output-format",
                    "stream-json",
                ]
            )
            stdin_text = (
                json.dumps(
                    {
                        "event": "user",
                        "message": {
                            "role": "user",
                            "content": effective_prompt,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        else:
            command.extend(["-p", effective_prompt, "--output-format", "json"])

        self._append_agy_options(command, request, helper_dir, visuals_dir)
        return _AttemptSpec(command=command, stdin_text=stdin_text)


class ClaudeCLIEngine(BaseCLIEngine):
    """CLI backend backed by Claude Code ``claude``."""

    def __init__(
        self,
        backend_config: base.BackendConfig,
        seed: int = 42,
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
    ) -> None:
        """Initializes the Claude Code CLI engine."""
        super().__init__(
            backend_config=backend_config,
            default_executable="claude",
            seed=seed,
            circuit_breaker=circuit_breaker,
        )

    def _append_isolation_flags(
        self,
        command: list[str],
        request: base.LLMRequest,
        has_images: bool,
        has_schema: bool,
    ) -> None:
        """Appends Claude harness-isolation and tool-restriction flags."""
        command.extend(
            [
                "--system-prompt",
                self._effective_system_prompt(request),
                "--strict-mcp-config",
                "--setting-sources",
                "",
                "--disable-slash-commands",
                "--no-session-persistence",
            ]
        )
        if has_images:
            command.extend(
                [
                    "--allowedTools",
                    "Read",
                    "--disallowedTools",
                    _CLAUDE_DISALLOWED_EXCEPT_READ,
                    "--max-turns",
                    "3",
                ]
            )
        elif has_schema:
            command.extend(
                [
                    "--disallowedTools",
                    _CLAUDE_DISALLOWED_ALL,
                    "--max-turns",
                    "2",
                ]
            )
        else:
            command.extend(["--tools", "", "--max-turns", "1"])

    def _prepare_attempt(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> _AttemptSpec:
        """Prepares isolated ``claude`` argv and stdin prompt delivery."""
        templated = self._render_template(request, helper_dir)
        if templated is not None:
            return _AttemptSpec(command=templated)

        visuals_dir: pathlib.Path | None = None
        staged_images: list[pathlib.Path] = []
        if request.image_paths:
            visuals_dir, staged_images = _stage_readonly_images(
                request.image_paths, helper_dir
            )

        has_schema = request.json_schema is not None
        command = [self.executable, "-p", "--output-format", "json"]
        if self._config.isolate_harness:
            self._append_isolation_flags(
                command, request, bool(staged_images), has_schema
            )
        if visuals_dir is not None:
            command.extend(["--add-dir", str(visuals_dir)])

        model_id = self._effective_model(request)
        if model_id:
            command.extend(["--model", model_id])
        resolved_effort = self._effective_effort(request)
        if resolved_effort:
            command.extend(["--effort", resolved_effort])
        if has_schema and request.json_schema is not None:
            sanitized_schema = _strip_schema_meta_keys(request.json_schema)
            command.extend(
                [
                    "--json-schema",
                    json.dumps(sanitized_schema, ensure_ascii=False),
                ]
            )
        if self._config.extra_args:
            command.extend(self._config.extra_args)

        stdin_prompt = _strip_null_bytes(request.prompt)
        if staged_images:
            img_block = "\n".join(
                [
                    "",
                    "Inspect these staged read-only image file(s) with `Read`:",
                    *(f"- {path}" for path in staged_images),
                ]
            )
            stdin_prompt = f"{stdin_prompt}\n{img_block}"

        return _AttemptSpec(command=command, stdin_text=stdin_prompt)


class CodexCLIEngine(BaseCLIEngine):
    """CLI backend backed by OpenAI ``codex exec`` with stderr usage parsing."""

    def __init__(
        self,
        backend_config: base.BackendConfig,
        seed: int = 42,
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
    ) -> None:
        """Initializes the OpenAI Codex CLI engine."""
        super().__init__(
            backend_config=backend_config,
            default_executable="codex",
            seed=seed,
            circuit_breaker=circuit_breaker,
        )

    def _extract_stderr_usage(self, stderr: str) -> dict[str, Any]:
        """Parses ``tokens used`` telemetry emitted on stderr by Codex CLI."""
        return parse_codex_stderr_usage(stderr)

    def _prepare_codex_files(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> tuple[
        dict[str, str] | None,
        pathlib.Path,
        pathlib.Path,
        pathlib.Path,
        list[pathlib.Path],
    ]:
        """Prepares isolated CODEX_HOME, instructions, schema, and images."""
        extra_env: dict[str, str] | None = None
        sys_file = helper_dir / "system.txt"
        schema_file = helper_dir / "schema.json"
        last_file = helper_dir / "last.txt"

        if self._config.isolate_harness:
            codex_home = _prepare_ephemeral_codex_home(helper_dir)
            extra_env = {"CODEX_HOME": str(codex_home)}
            sys_file.write_text(
                self._effective_system_prompt(request), encoding="utf-8"
            )

        staged_images: list[pathlib.Path] = []
        if request.image_paths:
            _, staged_images = _stage_readonly_images(
                request.image_paths, helper_dir
            )

        if request.json_schema is not None:
            strict_schema = base.normalize_openai_strict_schema(
                request.json_schema
            )
            schema_file.write_text(
                json.dumps(strict_schema, ensure_ascii=False), encoding="utf-8"
            )
        return extra_env, sys_file, schema_file, last_file, staged_images

    def _prepare_attempt(
        self,
        request: base.LLMRequest,
        helper_dir: pathlib.Path,
    ) -> _AttemptSpec:
        """Writes isolated Codex helper files and prepares ``codex exec``."""
        templated = self._render_template(request, helper_dir)
        if templated is not None:
            return _AttemptSpec(command=templated)

        extra_env, sys_file, schema_file, last_file, staged_images = (
            self._prepare_codex_files(request, helper_dir)
        )
        command = [
            self.executable,
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            "read-only",
            "--json",
        ]
        if self._config.isolate_harness:
            command.extend(
                [
                    "-c",
                    "project_doc_max_bytes=0",
                    "-c",
                    "features.shell_tool=false",
                    "-c",
                    'web_search="disabled"',
                    "-c",
                    f'model_instructions_file="{sys_file}"',
                ]
            )
        model_id = self._effective_model(request)
        if model_id:
            command.extend(["--model", model_id])
        resolved_effort = self._effective_effort(request)
        if resolved_effort:
            command.extend(
                ["-c", f'model_reasoning_effort="{resolved_effort}"']
            )
        for staged_path in staged_images:
            command.extend(["-i", str(staged_path)])
        if request.json_schema is not None:
            command.extend(["--output-schema", str(schema_file)])
        command.extend(["--output-last-message", str(last_file)])
        if self._config.extra_args:
            command.extend(self._config.extra_args)
        command.append("-")

        return _AttemptSpec(
            command=command,
            stdin_text=_strip_null_bytes(request.prompt),
            extra_env=extra_env,
            output_file=last_file,
        )
