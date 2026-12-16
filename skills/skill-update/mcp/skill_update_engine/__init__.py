"""On-demand self-updating engine for science-skills (Issue #9)."""

from __future__ import annotations

from skill_update_engine import config

__version__ = config.PACKAGE_VERSION

__all__ = ["__version__", "config"]
