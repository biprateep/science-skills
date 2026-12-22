# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Backward-compatible re-export shim for ``shared.llm_backends.base``."""

from __future__ import annotations

from deep_review_engine import exceptions as _dr_exc  # noqa: F401
from shared.llm_backends import base as _shared_base

AUTH_ERROR_PATTERNS = _shared_base.AUTH_ERROR_PATTERNS
AuthCircuitBreaker = _shared_base.AuthCircuitBreaker
BackendConfig = _shared_base.BackendConfig
BackendSpec = _shared_base.BackendSpec
CircuitTripRecord = _shared_base.CircuitTripRecord
DEFAULT_SYSTEM_PROMPT = _shared_base.DEFAULT_SYSTEM_PROMPT
HARD_QUOTA_PATTERNS = _shared_base.HARD_QUOTA_PATTERNS
LLMEngine = _shared_base.LLMEngine
LLMRequest = _shared_base.LLMRequest
LLMResponse = _shared_base.LLMResponse
RATE_LIMIT_PATTERNS = _shared_base.RATE_LIMIT_PATTERNS
TRANSIENT_ERROR_PATTERNS = _shared_base.TRANSIENT_ERROR_PATTERNS

canonical_family = _shared_base.canonical_family
compute_backoff_delay = _shared_base.compute_backoff_delay
is_auth_error_message = _shared_base.is_auth_error_message
is_hard_quota_message = _shared_base.is_hard_quota_message
is_rate_limit_message = _shared_base.is_rate_limit_message
is_transient_error_message = _shared_base.is_transient_error_message
normalize_openai_strict_schema = _shared_base.normalize_openai_strict_schema
try_parse_json = _shared_base.try_parse_json

__all__ = [
    "AUTH_ERROR_PATTERNS",
    "AuthCircuitBreaker",
    "BackendConfig",
    "BackendSpec",
    "CircuitTripRecord",
    "DEFAULT_SYSTEM_PROMPT",
    "HARD_QUOTA_PATTERNS",
    "LLMEngine",
    "LLMRequest",
    "LLMResponse",
    "RATE_LIMIT_PATTERNS",
    "TRANSIENT_ERROR_PATTERNS",
    "canonical_family",
    "compute_backoff_delay",
    "is_auth_error_message",
    "is_hard_quota_message",
    "is_rate_limit_message",
    "is_transient_error_message",
    "normalize_openai_strict_schema",
    "try_parse_json",
]
