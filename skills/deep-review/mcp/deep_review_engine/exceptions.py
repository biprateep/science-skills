"""Typed exception hierarchy for the deep-review engine.

Every blocked check, configuration error, or backend failure raises a specific
exception rather than silently passing.
"""

from __future__ import annotations

from typing import Any


class DeepReviewError(Exception):
    """Base exception for all deep-review engine failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "deep_review_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes the error with a structured code and detail dict."""
        super().__init__(message)
        self.code = code
        self.details: dict[str, Any] = dict(details) if details else {}

    def to_dict(self) -> dict[str, Any]:
        """Serializes the exception to a JSON-safe error payload."""
        return {
            "error_type": type(self).__name__,
            "code": self.code,
            "message": str(self),
            "details": self.details,
        }


class ConfigError(DeepReviewError):
    """Raised when review configuration or mode budgets are invalid."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ConfigError."""
        super().__init__(message, code="config_error", details=details)


class ProfileError(DeepReviewError):
    """Raised when private or example profile loading fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ProfileError."""
        super().__init__(message, code="profile_error", details=details)


class PersistenceError(DeepReviewError):
    """Raised when reading or atomically writing run artifacts fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes PersistenceError."""
        super().__init__(message, code="persistence_error", details=details)


class IngestError(DeepReviewError):
    """Raised when manuscript ingestion or parsing fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes IngestError."""
        super().__init__(message, code="ingest_error", details=details)


class SegmentationError(DeepReviewError):
    """Raised when PAT segment planning cannot satisfy coverage invariants."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes SegmentationError."""
        super().__init__(message, code="segmentation_error", details=details)


class VisualRenderError(DeepReviewError):
    """Raised when visual extraction or rendering encounters a hard error."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes VisualRenderError."""
        super().__init__(message, code="visual_render_error", details=details)


class CodeAuditError(DeepReviewError):
    """Raised when companion-code auditing fails on invalid inputs."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes CodeAuditError."""
        super().__init__(message, code="code_audit_error", details=details)


class LLMBackendError(DeepReviewError):
    """Raised when a nested CLI or HTTP LLM backend call fails."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retriable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes LLMBackendError with backend name and retry hint."""
        merged = dict(details) if details else {}
        if backend is not None:
            merged.setdefault("backend", backend)
        merged.setdefault("retriable", retriable)
        super().__init__(message, code="llm_backend_error", details=merged)
        self.backend = backend
        self.retriable = retriable


class RateLimitError(LLMBackendError):
    """Raised when an LLM backend signals rate limiting or quota throttling."""

    def __init__(
        self,
        message: str,
        *,
        backend: str | None = None,
        retry_after_seconds: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes RateLimitError with optional retry-after seconds."""
        merged = dict(details) if details else {}
        if retry_after_seconds is not None:
            merged["retry_after_seconds"] = retry_after_seconds
        super().__init__(
            message,
            backend=backend,
            retriable=True,
            details=merged,
        )
        self.code = "rate_limit_error"
        self.retry_after_seconds = retry_after_seconds


class CiteBridgeError(DeepReviewError):
    """Raised when delegating to the cite-check bridge fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes CiteBridgeError."""
        super().__init__(message, code="cite_bridge_error", details=details)


class LiteratureSearchError(DeepReviewError):
    """Raised when topical literature search fails."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes LiteratureSearchError."""
        super().__init__(
            message,
            code="literature_search_error",
            details=details,
        )


class LedgerError(DeepReviewError):
    """Raised when ledger contract validation or anchor checks fail."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes LedgerError."""
        super().__init__(message, code="ledger_error", details=details)


class TriageError(DeepReviewError):
    """Raised when an invalid triage transition or lookup is requested."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes TriageError."""
        super().__init__(message, code="triage_error", details=details)
