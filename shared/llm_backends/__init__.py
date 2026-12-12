# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Shared stdlib-only multi-CLI and HTTP LLM backend layer."""

from __future__ import annotations

from collections.abc import Sequence
import concurrent.futures

from shared.llm_backends import base
from shared.llm_backends import cli_engines
from shared.llm_backends import discovery
from shared.llm_backends import ensemble
from shared.llm_backends import exceptions
from shared.llm_backends import mock_engine
from shared.llm_backends import openai_engine
from shared.llm_backends import registry

AGY_STREAM_JSON_THRESHOLD_BYTES = cli_engines.AGY_STREAM_JSON_THRESHOLD_BYTES
AgyCLIEngine = cli_engines.AgyCLIEngine
AuthCircuitBreaker = base.AuthCircuitBreaker
BackendAuthError = exceptions.BackendAuthError
BackendAvailability = discovery.BackendAvailability
BackendConfig = base.BackendConfig
BackendConfigError = exceptions.BackendConfigError
BackendDiscoveryError = exceptions.BackendDiscoveryError
BackendExecutionError = exceptions.BackendExecutionError
BackendPool = ensemble.BackendPool
BackendQuotaError = exceptions.BackendQuotaError
BackendRegistration = registry.BackendRegistration
BackendSpec = base.BackendSpec
BaseCLIEngine = cli_engines.BaseCLIEngine
CircuitTripRecord = base.CircuitTripRecord
ClaudeCLIEngine = cli_engines.ClaudeCLIEngine
CodexCLIEngine = cli_engines.CodexCLIEngine
DEFAULT_SYSTEM_PROMPT = base.DEFAULT_SYSTEM_PROMPT
EnsembleRouter = ensemble.EnsembleRouter
LLMBackendError = exceptions.LLMBackendError
LLMEngine = base.LLMEngine
LLMRequest = base.LLMRequest
LLMResponse = base.LLMResponse
MockLLMEngine = mock_engine.MockLLMEngine
ModelInfo = discovery.ModelInfo
OpenAICompatibleEngine = openai_engine.OpenAICompatibleEngine
RateLimitError = exceptions.RateLimitError
VALID_EFFORTS = discovery.VALID_EFFORTS

build_sanitized_env = cli_engines.build_sanitized_env
canonical_family = base.canonical_family
create_engine = registry.create_engine
discover_agy_models = discovery.discover_agy_models
discover_backends = discovery.discover_backends
discover_claude_models = discovery.discover_claude_models
discover_codex_models = discovery.discover_codex_models
discover_models = discovery.discover_models
discover_openai_models = discovery.discover_openai_models
extract_cli_response_text = cli_engines.extract_cli_response_text
get_backend_discoverer = registry.get_backend_discoverer
get_backend_factory = registry.get_backend_factory
get_backend_registration = registry.get_backend_registration
infer_supports_vision = discovery.infer_supports_vision
list_registered_backends = registry.list_registered_backends
model_id_encodes_effort = discovery.model_id_encodes_effort
parse_agy_models_output = discovery.parse_agy_models_output
parse_codex_stderr_usage = cli_engines.parse_codex_stderr_usage
probe_backend_auth = discovery.probe_backend_auth
recommended_timeout_for_effort = discovery.recommended_timeout_for_effort
register_backend = registry.register_backend
resolve_backend_name = registry.resolve_backend_name
resolve_effort_for_backend = discovery.resolve_effort_for_backend
unregister_backend = registry.unregister_backend


def _create_mock_engine(
    backend_config: base.BackendConfig,
    *,
    circuit_breaker: base.AuthCircuitBreaker | None = None,
) -> base.LLMEngine:
    """Factory adapter instantiating ``MockLLMEngine`` from a config."""
    return mock_engine.MockLLMEngine(
        backend_config=backend_config,
        circuit_breaker=circuit_breaker,
    )


def _register_builtin_backends() -> tuple[registry.BackendRegistration, ...]:
    """Registers the built-in CLI, HTTP, and mock LLM backends."""
    return (
        registry.register_backend(
            "agy",
            cli_engines.AgyCLIEngine,
            discoverer=discovery.discover_agy_models,
            description="Google Antigravity CLI backend.",
        ),
        registry.register_backend(
            "claude",
            cli_engines.ClaudeCLIEngine,
            discoverer=discovery.discover_claude_models,
            description="Anthropic Claude Code CLI backend.",
        ),
        registry.register_backend(
            "codex",
            cli_engines.CodexCLIEngine,
            discoverer=discovery.discover_codex_models,
            description="OpenAI Codex CLI backend.",
        ),
        registry.register_backend(
            "openai",
            openai_engine.OpenAICompatibleEngine,
            discoverer=discovery.discover_openai_models,
            aliases=("openai_compatible", "vllm", "ollama"),
            description="OpenAI-compatible HTTP chat completions backend.",
        ),
        registry.register_backend(
            "mock",
            _create_mock_engine,
            description="Deterministic offline mock backend for tests.",
        ),
    )


_BUILTIN_REGISTRATIONS = _register_builtin_backends()


def run_parallel_requests(
    items: Sequence[tuple[LLMEngine, LLMRequest]],
    max_workers: int = 4,
) -> list[LLMResponse]:
    """Executes ``(engine, request)`` pairs concurrently, preserving order.

    Args:
      items: Sequence of ``(engine, request)`` tuples to invoke.
      max_workers: Maximum concurrent worker threads (clamped to ``>= 1``).

    Returns:
      List of :class:`LLMResponse` objects aligned 1-to-1 with ``items``.
    """
    if not items:
        return []
    workers = max(1, min(int(max_workers), len(items)))
    if workers == 1:
        return [engine.generate(req) for engine, req in items]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(engine.generate, req) for engine, req in items
        ]
        return [future.result() for future in futures]


__all__ = [
    "AGY_STREAM_JSON_THRESHOLD_BYTES",
    "AgyCLIEngine",
    "AuthCircuitBreaker",
    "BackendAuthError",
    "BackendAvailability",
    "BackendConfig",
    "BackendConfigError",
    "BackendDiscoveryError",
    "BackendExecutionError",
    "BackendPool",
    "BackendQuotaError",
    "BackendRegistration",
    "BackendSpec",
    "BaseCLIEngine",
    "CircuitTripRecord",
    "ClaudeCLIEngine",
    "CodexCLIEngine",
    "DEFAULT_SYSTEM_PROMPT",
    "EnsembleRouter",
    "LLMBackendError",
    "LLMEngine",
    "LLMRequest",
    "LLMResponse",
    "MockLLMEngine",
    "ModelInfo",
    "OpenAICompatibleEngine",
    "RateLimitError",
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
    "get_backend_discoverer",
    "get_backend_factory",
    "get_backend_registration",
    "infer_supports_vision",
    "list_registered_backends",
    "model_id_encodes_effort",
    "parse_agy_models_output",
    "parse_codex_stderr_usage",
    "probe_backend_auth",
    "recommended_timeout_for_effort",
    "register_backend",
    "resolve_backend_name",
    "resolve_effort_for_backend",
    "run_parallel_requests",
    "unregister_backend",
]
