# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Backward-compatible re-export shim for ``shared.llm_backends``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# Importing exceptions first ensures the repo root is on sys.path so
# shared.llm_backends resolves cleanly in both pytest and MCP .venv runtimes.
from deep_review_engine import exceptions
from shared import llm_backends as _shared_llm

AGY_STREAM_JSON_THRESHOLD_BYTES = _shared_llm.AGY_STREAM_JSON_THRESHOLD_BYTES
AgyCLIEngine = _shared_llm.AgyCLIEngine
AuthCircuitBreaker = _shared_llm.AuthCircuitBreaker
BackendAvailability = _shared_llm.BackendAvailability
BackendConfig = _shared_llm.BackendConfig
BackendPool = _shared_llm.BackendPool
BackendSpec = _shared_llm.BackendSpec
BaseCLIEngine = _shared_llm.BaseCLIEngine
ClaudeCLIEngine = _shared_llm.ClaudeCLIEngine
CodexCLIEngine = _shared_llm.CodexCLIEngine
DEFAULT_SYSTEM_PROMPT = _shared_llm.DEFAULT_SYSTEM_PROMPT
EnsembleRouter = _shared_llm.EnsembleRouter
LLMEngine = _shared_llm.LLMEngine
LLMRequest = _shared_llm.LLMRequest
LLMResponse = _shared_llm.LLMResponse
MockLLMEngine = _shared_llm.MockLLMEngine
ModelInfo = _shared_llm.ModelInfo
OpenAICompatibleEngine = _shared_llm.OpenAICompatibleEngine
VALID_EFFORTS = _shared_llm.VALID_EFFORTS

build_sanitized_env = _shared_llm.build_sanitized_env
canonical_family = _shared_llm.canonical_family
discover_agy_models = _shared_llm.discover_agy_models
discover_backends = _shared_llm.discover_backends
discover_claude_models = _shared_llm.discover_claude_models
discover_codex_models = _shared_llm.discover_codex_models
discover_models = _shared_llm.discover_models
discover_openai_models = _shared_llm.discover_openai_models
extract_cli_response_text = _shared_llm.extract_cli_response_text
get_backend_factory = _shared_llm.get_backend_factory
infer_supports_vision = _shared_llm.infer_supports_vision
list_registered_backends = _shared_llm.list_registered_backends
model_id_encodes_effort = _shared_llm.model_id_encodes_effort
parse_agy_models_output = _shared_llm.parse_agy_models_output
parse_codex_stderr_usage = _shared_llm.parse_codex_stderr_usage
probe_backend_auth = _shared_llm.probe_backend_auth
recommended_timeout_for_effort = _shared_llm.recommended_timeout_for_effort
register_backend = _shared_llm.register_backend
resolve_effort_for_backend = _shared_llm.resolve_effort_for_backend


def create_engine(
    backend_config: BackendConfig | BackendSpec | Mapping[str, Any],
    seed: int = 42,
    *,
    circuit_breaker: AuthCircuitBreaker | None = None,
) -> LLMEngine:
    """Instantiates an ``LLMEngine``, mapping config errors to ConfigError."""
    try:
        return _shared_llm.create_engine(
            backend_config,
            seed=seed,
            circuit_breaker=circuit_breaker,
        )
    except exceptions.BackendConfigError as error:
        raise exceptions.ConfigError(
            str(error), details=dict(error.details)
        ) from error


def run_parallel_requests(
    items: Sequence[tuple[LLMEngine, LLMRequest]],
    max_workers: int = 4,
) -> list[LLMResponse]:
    """Executes requests concurrently, wrapping backend errors for review."""
    try:
        return _shared_llm.run_parallel_requests(items, max_workers=max_workers)
    except exceptions.LLMBackendError as error:
        raise exceptions.wrap_llm_error(error) from error


__all__ = [
    "AGY_STREAM_JSON_THRESHOLD_BYTES",
    "AgyCLIEngine",
    "AuthCircuitBreaker",
    "BackendAvailability",
    "BackendConfig",
    "BackendPool",
    "BackendSpec",
    "BaseCLIEngine",
    "ClaudeCLIEngine",
    "CodexCLIEngine",
    "DEFAULT_SYSTEM_PROMPT",
    "EnsembleRouter",
    "LLMEngine",
    "LLMRequest",
    "LLMResponse",
    "MockLLMEngine",
    "ModelInfo",
    "OpenAICompatibleEngine",
    "VALID_EFFORTS",
    "build_sanitized_env",
    "canonical_family",
    "create_engine",
    "discover_agy_models",
    "discover_backends",
    "discover_claude_models",
    "discover_codex_models",
    "discover_models",
    "discover_openai_models",
    "extract_cli_response_text",
    "get_backend_factory",
    "infer_supports_vision",
    "list_registered_backends",
    "model_id_encodes_effort",
    "parse_agy_models_output",
    "parse_codex_stderr_usage",
    "probe_backend_auth",
    "recommended_timeout_for_effort",
    "register_backend",
    "resolve_effort_for_backend",
    "run_parallel_requests",
]
