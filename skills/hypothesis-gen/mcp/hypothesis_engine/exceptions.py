"""Typed exception hierarchy for the hypothesis-gen engine.

Every invalid configuration, persistence failure, grounding error, ranking
issue, or backend failure raises a specific structured exception.
"""

from __future__ import annotations

from typing import Any


class HypothesisEngineError(Exception):
    """Base exception for all hypothesis-gen engine failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "hypothesis_engine_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes the error with a structured code and detail mapping."""
        super().__init__(message)
        self.code = code
        self.details: dict[str, Any] = dict(details) if details else {}

    def to_dict(self) -> dict[str, Any]:
        """Serializes the exception to a JSON-safe error dictionary."""
        return {
            "error_type": type(self).__name__,
            "code": self.code,
            "message": str(self),
            "details": self.details,
        }


class ConfigError(HypothesisEngineError):
    """Raised when plan configuration, mode, or routing budgets are invalid."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ConfigError."""
        super().__init__(message, code="config_error", details=details)


class ValidationError(HypothesisEngineError):
    """Raised when a hypothesis card, match, or handoff fails validation."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ValidationError."""
        super().__init__(message, code="validation_error", details=details)


class PersistenceError(HypothesisEngineError):
    """Raised when reading or atomically writing run artifacts fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes PersistenceError."""
        super().__init__(message, code="persistence_error", details=details)


class GroundingError(HypothesisEngineError):
    """Raised when literature grounding, cite-check, or data EDA fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes GroundingError."""
        super().__init__(message, code="grounding_error", details=details)


class RankingError(HypothesisEngineError):
    """Raised when match scheduling or Bradley-Terry MLE fitting fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes RankingError."""
        super().__init__(message, code="ranking_error", details=details)


class BackendError(HypothesisEngineError):
    """Raised when an LLM backend or ensemble routing call fails."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retriable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendError with optional backend name and retry hint."""
        merged = dict(details) if details else {}
        if backend is not None:
            merged.setdefault("backend", backend)
        merged.setdefault("retriable", retriable)
        super().__init__(message, code="backend_error", details=merged)
        self.backend = backend
        self.retriable = retriable
