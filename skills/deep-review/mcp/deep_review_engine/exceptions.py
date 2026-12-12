"""Typed exception hierarchy for the deep-review engine.

Every blocked check, configuration error, or backend failure raises a specific
exception rather than silently passing. LLM backend exception classes are
re-exported from ``shared.llm_backends.exceptions`` for full compatibility
across skills.
"""

from __future__ import annotations

import pathlib
import sys
from typing import Any


def _ensure_repo_root_on_path() -> pathlib.Path | None:
    """Adds the repository root containing ``shared/llm_backends`` to path."""
    here = pathlib.Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "shared" / "llm_backends").is_dir():
            root_str = str(parent)
            if root_str not in sys.path:
                sys.path.insert(0, root_str)
            return parent
    return None


_REPO_ROOT = _ensure_repo_root_on_path()

from shared.llm_backends import (  # noqa: E402
    exceptions as shared_llm_exceptions,
)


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
    """Invalid review configuration or mode budget."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ConfigError."""
        super().__init__(message, code="config_error", details=details)


class ProfileError(DeepReviewError):
    """Private or example profile loading failure."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes ProfileError."""
        super().__init__(message, code="profile_error", details=details)


class PersistenceError(DeepReviewError):
    """Failure reading or atomically writing run artifacts."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes PersistenceError."""
        super().__init__(message, code="persistence_error", details=details)


class IngestError(DeepReviewError):
    """Manuscript ingestion or parsing failure."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes IngestError."""
        super().__init__(message, code="ingest_error", details=details)


class SegmentationError(DeepReviewError):
    """Failure satisfying PAT segment coverage invariants."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes SegmentationError."""
        super().__init__(message, code="segmentation_error", details=details)


class VisualRenderError(DeepReviewError):
    """Hard failure during visual extraction or page rendering."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes VisualRenderError."""
        super().__init__(message, code="visual_render_error", details=details)


class CodeAuditError(DeepReviewError):
    """Invalid companion-code audit inputs or execution failure."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes CodeAuditError."""
        super().__init__(message, code="code_audit_error", details=details)


# Re-exported shared LLM backend exceptions so callers and tests catching
# either deep_review_engine.exceptions.* or shared.llm_backends.exceptions.*
# observe identical exception types.
LLMBackendError = shared_llm_exceptions.LLMBackendError
BackendConfigError = shared_llm_exceptions.BackendConfigError
BackendDiscoveryError = shared_llm_exceptions.BackendDiscoveryError
BackendExecutionError = shared_llm_exceptions.BackendExecutionError
BackendAuthError = shared_llm_exceptions.BackendAuthError
RateLimitError = shared_llm_exceptions.RateLimitError
BackendQuotaError = shared_llm_exceptions.BackendQuotaError


class DeepReviewLLMError(
    DeepReviewError, shared_llm_exceptions.LLMBackendError
):
    """Deep-review wrapper combining DeepReviewError and LLMBackendError."""

    def __init__(
        self,
        source: shared_llm_exceptions.LLMBackendError,
    ) -> None:
        """Initializes wrapper preserving the original error attributes."""
        shared_llm_exceptions.LLMBackendError.__init__(
            self,
            str(source),
            backend=source.backend,
            code=source.code,
            retriable=source.retriable,
            details=dict(source.details),
        )


class DeepReviewRateLimitError(
    DeepReviewError, shared_llm_exceptions.BackendQuotaError
):
    """Deep-review wrapper combining ``DeepReviewError`` and quota errors."""

    def __init__(
        self,
        source: shared_llm_exceptions.RateLimitError,
    ) -> None:
        """Initializes wrapper preserving rate-limit attributes."""
        shared_llm_exceptions.BackendQuotaError.__init__(
            self,
            str(source),
            backend=source.backend,
            retry_after_seconds=source.retry_after_seconds,
            details=dict(source.details),
        )
        self.code = source.code


class DeepReviewAuthError(
    DeepReviewError, shared_llm_exceptions.BackendAuthError
):
    """Deep-review wrapper combining ``DeepReviewError`` and auth errors."""

    def __init__(
        self,
        source: shared_llm_exceptions.BackendAuthError,
    ) -> None:
        """Initializes wrapper preserving auth error attributes."""
        shared_llm_exceptions.BackendAuthError.__init__(
            self,
            str(source),
            backend=source.backend,
            details=dict(source.details),
        )


def wrap_llm_error(
    error: shared_llm_exceptions.LLMBackendError,
) -> DeepReviewError:
    """Wraps a shared ``LLMBackendError`` so ``DeepReviewError`` catches it."""
    if isinstance(error, DeepReviewError):
        return error
    if isinstance(error, shared_llm_exceptions.BackendAuthError):
        return DeepReviewAuthError(error)
    if isinstance(error, shared_llm_exceptions.RateLimitError):
        return DeepReviewRateLimitError(error)
    return DeepReviewLLMError(error)


class CiteBridgeError(DeepReviewError):
    """Failure delegating to the cite-check bridge."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes CiteBridgeError."""
        super().__init__(message, code="cite_bridge_error", details=details)


class LiteratureSearchError(DeepReviewError):
    """Failure during topical literature search."""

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
    """Failure during ledger contract validation or anchor checks."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes LedgerError."""
        super().__init__(message, code="ledger_error", details=details)


class TriageError(DeepReviewError):
    """Invalid triage state transition or finding lookup."""

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initializes TriageError."""
        super().__init__(message, code="triage_error", details=details)
