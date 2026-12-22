"""Typed exception hierarchy for the harness-update engine."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class HarnessUpdateError(Exception):
    """Base error raised by the harness-update engine."""

    default_code = "harness_update_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """Initializes the error with a machine-readable code and metadata.

        Args:
          message: Human-readable explanation of the failure.
          code: Optional machine-readable error code override.
          details: Optional JSON-serializable diagnostic metadata.
        """
        super().__init__(message)
        self.code = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details else {}

    def to_dict(self) -> dict[str, Any]:
        """Serializes this exception into a JSON-safe payload."""
        return {
            "code": self.code,
            "message": str(self),
            "details": self.details,
        }


class ConfigError(HarnessUpdateError):
    """Raised when configuration, contract, or target resolution fails."""

    default_code = "config_error"


class BoundaryViolationError(HarnessUpdateError):
    """Raised when an operation attempts to cross a write or safety boundary."""

    default_code = "boundary_violation"


class RedactionLeakError(HarnessUpdateError):
    """Raised when egress redaction verification detects remaining leaks."""

    default_code = "redaction_leak"


class HarvestError(HarnessUpdateError):
    """Raised when Stage 1 signal harvesting fails."""

    default_code = "harvest_error"


class DiagnosisError(HarnessUpdateError):
    """Raised when Stage 2 diagnosis or clustering fails."""

    default_code = "diagnosis_error"


class WorktreeError(HarnessUpdateError):
    """Raised when git worktree creation, diffing, or cleanup fails."""

    default_code = "worktree_error"


class PatchSafetyError(HarnessUpdateError):
    """Raised when Stage 3 patch safety gates block a candidate change."""

    default_code = "patch_safety_error"


class VerificationError(HarnessUpdateError):
    """Raised when Stage 4a verification gates fail unexpectedly."""

    default_code = "verification_error"


class BreakerError(HarnessUpdateError):
    """Raised when Stage 4b cross-model adversarial breaker constraints fail."""

    default_code = "breaker_error"


class EvolutionError(HarnessUpdateError):
    """Raised when the admission-gated evolutionary adapter rejects a run."""

    default_code = "evolution_error"


class BackendError(HarnessUpdateError):
    """Raised when an LLM backend invocation or routing step fails."""

    default_code = "backend_error"
