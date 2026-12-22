"""On-demand self-updating engine for research-harness (Issue #9)."""

from __future__ import annotations

from harness_update_engine import config

__version__ = config.PACKAGE_VERSION

__all__ = ["__version__", "config"]
