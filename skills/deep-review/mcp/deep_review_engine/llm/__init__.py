# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Thread-safe multi-CLI and HTTP LLM backend layer for Deep Review."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import concurrent.futures
from typing import Any

from deep_review_engine import exceptions
from deep_review_engine.llm import base
from deep_review_engine.llm import cli_engines
from deep_review_engine.llm import discovery
from deep_review_engine.llm import mock_engine
from deep_review_engine.llm import openai_engine

AGY_STREAM_JSON_THRESHOLD_BYTES = cli_engines.AGY_STREAM_JSON_THRESHOLD_BYTES
AgyCLIEngine = cli_engines.AgyCLIEngine
BackendConfig = base.BackendConfig
BaseCLIEngine = cli_engines.BaseCLIEngine
ClaudeCLIEngine = cli_engines.ClaudeCLIEngine
CodexCLIEngine = cli_engines.CodexCLIEngine
DEFAULT_SYSTEM_PROMPT = base.DEFAULT_SYSTEM_PROMPT
LLMEngine = base.LLMEngine
LLMRequest = base.LLMRequest
LLMResponse = base.LLMResponse
MockLLMEngine = mock_engine.MockLLMEngine
ModelInfo = discovery.ModelInfo
OpenAICompatibleEngine = openai_engine.OpenAICompatibleEngine
VALID_EFFORTS = discovery.VALID_EFFORTS
build_sanitized_env = cli_engines.build_sanitized_env
discover_agy_models = discovery.discover_agy_models
discover_claude_models = discovery.discover_claude_models
discover_codex_models = discovery.discover_codex_models
discover_models = discovery.discover_models
discover_openai_models = discovery.discover_openai_models
extract_cli_response_text = cli_engines.extract_cli_response_text
infer_supports_vision = discovery.infer_supports_vision
model_id_encodes_effort = discovery.model_id_encodes_effort
parse_agy_models_output = discovery.parse_agy_models_output
recommended_timeout_for_effort = discovery.recommended_timeout_for_effort
resolve_effort_for_backend = discovery.resolve_effort_for_backend

__all__ = [
    "AGY_STREAM_JSON_THRESHOLD_BYTES",
    "AgyCLIEngine",
    "BackendConfig",
    "BaseCLIEngine",
    "ClaudeCLIEngine",
    "CodexCLIEngine",
    "DEFAULT_SYSTEM_PROMPT",
    "LLMEngine",
    "LLMRequest",
    "LLMResponse",
    "MockLLMEngine",
    "ModelInfo",
    "OpenAICompatibleEngine",
    "VALID_EFFORTS",
    "build_sanitized_env",
    "create_engine",
    "discover_agy_models",
    "discover_claude_models",
    "discover_codex_models",
    "discover_models",
    "discover_openai_models",
    "extract_cli_response_text",
    "infer_supports_vision",
    "model_id_encodes_effort",
    "parse_agy_models_output",
    "recommended_timeout_for_effort",
    "resolve_effort_for_backend",
    "run_parallel_requests",
]


def create_engine(
    backend_config: BackendConfig | Mapping[str, Any],
    seed: int = 42,
) -> LLMEngine:
    """Instantiates a thread-safe ``LLMEngine`` from a backend config.

    Args:
      backend_config: A :class:`BackendConfig` or raw configuration mapping.
      seed: Base random seed for thread-local retry jitter RNGs.

    Returns:
      Initialized :class:`LLMEngine` instance.

    Raises:
      exceptions.ConfigError: If ``backend_config.backend`` is unsupported.
    """
    cfg = (
        backend_config
        if isinstance(backend_config, BackendConfig)
        else BackendConfig.from_mapping(backend_config)
    )
    backend = cfg.backend.strip().lower()
    if backend == "agy":
        return cli_engines.AgyCLIEngine(cfg, seed=seed)
    if backend == "claude":
        return cli_engines.ClaudeCLIEngine(cfg, seed=seed)
    if backend == "codex":
        return cli_engines.CodexCLIEngine(cfg, seed=seed)
    if backend in {"openai", "openai_compatible", "vllm", "ollama"}:
        return openai_engine.OpenAICompatibleEngine(cfg, seed=seed)
    if backend == "mock":
        return mock_engine.MockLLMEngine(backend_config=cfg)
    raise exceptions.ConfigError(
        f"Unsupported LLM backend: {cfg.backend!r}",
        details={"backend": cfg.backend},
    )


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
