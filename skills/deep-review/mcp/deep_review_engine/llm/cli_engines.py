# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Backward-compatible shim for ``shared.llm_backends.cli_engines``."""

from __future__ import annotations

from deep_review_engine import exceptions as _dr_exc  # noqa: F401
from shared.llm_backends import cli_engines as _shared_cli

AGY_STREAM_JSON_THRESHOLD_BYTES = _shared_cli.AGY_STREAM_JSON_THRESHOLD_BYTES
AgyCLIEngine = _shared_cli.AgyCLIEngine
BaseCLIEngine = _shared_cli.BaseCLIEngine
ClaudeCLIEngine = _shared_cli.ClaudeCLIEngine
CodexCLIEngine = _shared_cli.CodexCLIEngine
build_sanitized_env = _shared_cli.build_sanitized_env
extract_cli_response_text = _shared_cli.extract_cli_response_text
parse_codex_stderr_usage = _shared_cli.parse_codex_stderr_usage

__all__ = [
    "AGY_STREAM_JSON_THRESHOLD_BYTES",
    "AgyCLIEngine",
    "BaseCLIEngine",
    "ClaudeCLIEngine",
    "CodexCLIEngine",
    "build_sanitized_env",
    "extract_cli_response_text",
    "parse_codex_stderr_usage",
]
