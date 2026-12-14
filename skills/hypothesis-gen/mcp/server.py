#!/usr/bin/env python3
"""Public dual-mode MCP stdio and CLI JSON entrypoint for hypothesis-gen."""

from __future__ import annotations

import pathlib
import sys

# Ensure script, symlink, and importlib entrypoints use the adjacent package.
_PACKAGE_ROOT = pathlib.Path(__file__).resolve().parent
_loaded = sys.modules.get("hypothesis_engine")
if _loaded is not None:
    _origin = getattr(_loaded, "__file__", None)
    if (
        not _origin
        or pathlib.Path(_origin).resolve().parent
        != _PACKAGE_ROOT / "hypothesis_engine"
    ):
        raise ImportError(
            "a different hypothesis_engine checkout is already imported"
        )
if str(_PACKAGE_ROOT) not in sys.path[:1]:
    sys.path.insert(0, str(_PACKAGE_ROOT))

from hypothesis_engine import api  # noqa: E402
from hypothesis_engine import config  # noqa: E402

VERSION = config.PACKAGE_VERSION
TOOLS = api.TOOLS
dispatch = api.dispatch
ping = api.TOOLS["ping"]
discover_backends = api.TOOLS["discover_backends"]
configure_hypothesis_run = api.TOOLS["configure_hypothesis_run"]
run_literature_grounding = api.TOOLS["run_literature_grounding"]
prepare_stage_packets = api.TOOLS["prepare_stage_packets"]
run_hypothesis_stage = api.TOOLS["run_hypothesis_stage"]
record_stage_outputs = api.TOOLS["record_stage_outputs"]
compute_proximity_graph = api.TOOLS["compute_proximity_graph"]
schedule_matches = api.TOOLS["schedule_matches"]
fit_bradley_terry = api.TOOLS["fit_bradley_terry"]
supervisor_step = api.TOOLS["supervisor_step"]
synthesize_research_overview = api.TOOLS["synthesize_research_overview"]
export_co_scientist_handoff = api.TOOLS["export_co_scientist_handoff"]


def main() -> int:
    """Dispatches CLI arguments or launches the MCP stdio server.

    Returns:
      Exit status code in CLI mode (``0`` on success, ``1`` on failure).
    """
    if len(sys.argv) > 1:
        return api.run_cli(sys.argv[1:])
    api.run_mcp_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
