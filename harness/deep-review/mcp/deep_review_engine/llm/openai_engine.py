# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Backward-compatible shim for ``shared.llm_backends.openai_engine``."""

from __future__ import annotations

from deep_review_engine import exceptions as _dr_exc  # noqa: F401
from shared.llm_backends import openai_engine as _shared_openai

OpenAICompatibleEngine = _shared_openai.OpenAICompatibleEngine

__all__ = [
    "OpenAICompatibleEngine",
]
