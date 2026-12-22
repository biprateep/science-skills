#!/usr/bin/env python3
"""Public dual-mode MCP stdio and CLI JSON entrypoint for deep-review."""

from __future__ import annotations

import pathlib
import sys

# Ensure script, symlink, and importlib entrypoints use the adjacent package.
_PACKAGE_ROOT = pathlib.Path(__file__).resolve().parent
_loaded = sys.modules.get("deep_review_engine")
if _loaded is not None:
    _origin = getattr(_loaded, "__file__", None)
    if (
        not _origin
        or pathlib.Path(_origin).resolve().parent
        != _PACKAGE_ROOT / "deep_review_engine"
    ):
        raise ImportError(
            "a different deep_review_engine checkout is already imported"
        )
if str(_PACKAGE_ROOT) not in sys.path[:1]:
    sys.path.insert(0, str(_PACKAGE_ROOT))

from deep_review_engine import api  # noqa: E402
from deep_review_engine import config  # noqa: E402

VERSION = config.PACKAGE_VERSION
TOOLS = api.TOOLS
dispatch = api.dispatch
ping = api.TOOLS["ping"]
list_models = api.TOOLS["list_models"]
get_review_questionnaire = api.TOOLS["get_review_questionnaire"]
configure_review = api.TOOLS["configure_review"]
ingest_document = api.TOOLS["ingest_document"]
render_visuals = api.TOOLS["render_visuals"]
audit_code_seams = api.TOOLS["audit_code_seams"]
run_cite_audit = api.TOOLS["run_cite_audit"]
run_external_search = api.TOOLS["run_external_search"]
prepare_stage_packets = api.TOOLS["prepare_stage_packets"]
run_review_stage = api.TOOLS["run_review_stage"]
validate_ledger = api.TOOLS["validate_ledger"]
synthesize_report = api.TOOLS["synthesize_report"]
triage_finding = api.TOOLS["triage_finding"]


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
