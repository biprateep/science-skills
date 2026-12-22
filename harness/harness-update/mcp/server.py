#!/usr/bin/env python3
"""Public dual-mode MCP stdio and CLI JSON entrypoint for harness-update."""

from __future__ import annotations

import pathlib
import sys

# Ensure script, symlink, and importlib entrypoints use the adjacent package.
_PACKAGE_ROOT = pathlib.Path(__file__).resolve().parent
_loaded = sys.modules.get("harness_update_engine")
if _loaded is not None:
    _origin = getattr(_loaded, "__file__", None)
    if (
        not _origin
        or pathlib.Path(_origin).resolve().parent
        != _PACKAGE_ROOT / "harness_update_engine"
    ):
        raise ImportError(
            "a different harness_update_engine checkout is already imported"
        )
if str(_PACKAGE_ROOT) not in sys.path[:1]:
    sys.path.insert(0, str(_PACKAGE_ROOT))

from harness_update_engine import api  # noqa: E402
from harness_update_engine import config  # noqa: E402

VERSION = config.PACKAGE_VERSION
TOOLS = api.TOOLS
dispatch = api.dispatch
ping = api.TOOLS["ping"]
discover_backends = api.TOOLS["discover_backends"]
discover_targets = api.TOOLS["discover_targets"]
init_workspace = api.TOOLS["init_workspace"]
record_signal = api.TOOLS["record_signal"]
harvest_signals = api.TOOLS["harvest_signals"]
diagnose_signals = api.TOOLS["diagnose_signals"]
prepare_update_packets = api.TOOLS["prepare_update_packets"]
run_update_stage = api.TOOLS["run_update_stage"]
verify_candidate = api.TOOLS["verify_candidate"]
run_adversarial_breaker = api.TOOLS["run_adversarial_breaker"]
record_ruling = api.TOOLS["record_ruling"]
meta_replay_check = api.TOOLS["meta_replay_check"]
export_proposal = api.TOOLS["export_proposal"]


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
