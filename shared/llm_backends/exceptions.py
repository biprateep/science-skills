# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Typed exception hierarchy for the shared LLM backend layer."""

from __future__ import annotations

from typing import Any


class LLMBackendError(Exception):
    """Base exception for all CLI, HTTP, and registry LLM backend failures."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        code: str = "llm_backend_error",
        retriable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes the error with structured code, backend, and details.

        Args:
          message: Human-readable failure description.
          backend: Optional backend identifier where the failure occurred.
          code: Machine-readable error code.
          retriable: Whether retrying the operation may succeed.
          details: Optional extra structured error context.
        """
        super().__init__(message)
        merged = dict(details) if details else {}
        if backend is not None:
            merged.setdefault("backend", backend)
        merged.setdefault("retriable", retriable)
        self.code = code
        self.backend = backend
        self.retriable = retriable
        self.details: dict[str, Any] = merged

    def to_dict(self) -> dict[str, Any]:
        """Serializes this exception into a JSON-safe error payload.

        Returns:
          Dictionary with error_type, code, message, and details.
        """
        return {
            "error_type": type(self).__name__,
            "code": self.code,
            "message": str(self),
            "details": dict(self.details),
        }


class BackendConfigError(LLMBackendError, ValueError):
    """Invalid backend identifier, specification, or configuration value."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendConfigError."""
        super().__init__(
            message,
            backend=backend,
            code="backend_config_error",
            retriable=False,
            details=details,
        )


class BackendDiscoveryError(LLMBackendError):
    """Failure to discover or route to an eligible healthy LLM backend."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendDiscoveryError."""
        super().__init__(
            message,
            backend=backend,
            code="backend_discovery_error",
            retriable=False,
            details=details,
        )


class BackendExecutionError(LLMBackendError):
    """Subprocess or HTTP execution failure for an LLM backend call."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retriable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendExecutionError."""
        super().__init__(
            message,
            backend=backend,
            code="backend_execution_error",
            retriable=retriable,
            details=details,
        )


class BackendAuthError(LLMBackendError):
    """Authentication or login failure for an LLM backend."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendAuthError (non-retriable to prevent spam)."""
        super().__init__(
            message,
            backend=backend,
            code="backend_auth_error",
            retriable=False,
            details=details,
        )


class RateLimitError(LLMBackendError):
    """Rate-limit or throttling error signaled by an LLM backend."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retry_after_seconds: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes RateLimitError with optional retry-after hint."""
        merged = dict(details) if details else {}
        if retry_after_seconds is not None:
            merged["retry_after_seconds"] = retry_after_seconds
        super().__init__(
            message,
            backend=backend,
            code="rate_limit_error",
            retriable=True,
            details=merged,
        )
        self.retry_after_seconds = retry_after_seconds


class BackendQuotaError(RateLimitError):
    """Exhausted quota, billing cap, or persistent rate-limit failure."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retry_after_seconds: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes BackendQuotaError."""
        super().__init__(
            message,
            backend=backend,
            retry_after_seconds=retry_after_seconds,
            details=details,
        )
        self.code = "backend_quota_error"
