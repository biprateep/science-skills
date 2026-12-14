# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Backward-compatible re-export shim for ``shared.llm_backends.discovery``."""

from __future__ import annotations

from deep_review_engine import exceptions as _dr_exc  # noqa: F401
from shared.llm_backends import discovery as _shared_discovery

BackendAvailability = _shared_discovery.BackendAvailability
ModelInfo = _shared_discovery.ModelInfo
VALID_EFFORTS = _shared_discovery.VALID_EFFORTS
discover_agy_models = _shared_discovery.discover_agy_models
discover_backends = _shared_discovery.discover_backends
discover_claude_models = _shared_discovery.discover_claude_models
discover_codex_models = _shared_discovery.discover_codex_models
discover_models = _shared_discovery.discover_models
discover_openai_models = _shared_discovery.discover_openai_models
infer_supports_vision = _shared_discovery.infer_supports_vision
model_id_encodes_effort = _shared_discovery.model_id_encodes_effort
parse_agy_models_output = _shared_discovery.parse_agy_models_output
probe_backend_auth = _shared_discovery.probe_backend_auth
recommended_timeout_for_effort = (
    _shared_discovery.recommended_timeout_for_effort
)
resolve_effort_for_backend = _shared_discovery.resolve_effort_for_backend

__all__ = [
    "BackendAvailability",
    "ModelInfo",
    "VALID_EFFORTS",
    "discover_agy_models",
    "discover_backends",
    "discover_claude_models",
    "discover_codex_models",
    "discover_models",
    "discover_openai_models",
    "infer_supports_vision",
    "model_id_encodes_effort",
    "parse_agy_models_output",
    "probe_backend_auth",
    "recommended_timeout_for_effort",
    "resolve_effort_for_backend",
]
