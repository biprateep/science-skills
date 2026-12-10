# ---
# jupyter:
#   jupytext:
#     formats: py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
# ---

# %%
"""Static public tool registry and CLI/MCP adapters."""

from collections.abc import Callable, Sequence
import importlib
import json
import sys
from typing import Any

from cite_check_engine import acquisition as _engine_acquisition
from cite_check_engine import admin as _engine_admin
from cite_check_engine import audit as _engine_audit
from cite_check_engine import bibliography as _engine_bibliography
from cite_check_engine import discovery as _engine_discovery
from cite_check_engine import evidence as _engine_evidence
from cite_check_engine import jobs as _engine_jobs
from cite_check_engine import manuscripts as _engine_manuscripts
from cite_check_engine import reporting as _engine_reporting
from cite_check_engine import resolution as _engine_resolution

# %%
TOOLS: dict[str, Callable[..., Any]] = {
    "register_input": _engine_manuscripts.register_input,
    "ping": _engine_admin.ping,
    "resolve_citation": _engine_resolution.resolve_citation,
    "search_citation": _engine_discovery.search_citation,
    "fetch_bibtex": _engine_bibliography.fetch_bibtex,
    "bib_add": _engine_bibliography.bib_add,
    "verify_bib": _engine_bibliography.verify_bib,
    "lint_bib": _engine_bibliography.lint_bib,
    "extract_cites": _engine_manuscripts.extract_cites,
    "register_claims": _engine_evidence.register_claims,
    "fetch_text": _engine_acquisition.fetch_text,
    "find_passages": _engine_evidence.find_passages,
    "record_support": _engine_evidence.record_support,
    "ledger_read": _engine_evidence.ledger_read,
    "audit": _engine_audit.audit,
    "correction_report": _engine_reporting.correction_report,
    "verification_job": _engine_jobs.verification_job,
}


def _load_mcp_server_class() -> Any:
    """Resolve the MCP 2.x or 1.x server class lazily without top-level SDK."""
    try:
        server_mod = importlib.import_module("mcp.server")
        server_cls = getattr(server_mod, "MCPServer", None)
        if server_cls is not None:
            return server_cls
    except ImportError:
        pass
    try:
        fastmcp_mod = importlib.import_module("mcp.server.fastmcp")
        server_cls = getattr(fastmcp_mod, "FastMCP", None)
        if server_cls is not None:
            return server_cls
    except ImportError:
        pass
    sys.exit(
        "The `mcp` package is not installed. Run mcp/setup_mcp.sh, or use "
        "CLI mode: server.py call <tool> '<json>'"
    )


def _run_mcp_server() -> None:
    """Register all public engine tools on the MCP server and start stdio."""
    server_cls = _load_mcp_server_class()
    app = server_cls("cite-check")
    for fn in TOOLS.values():
        app.tool()(fn)
    app.run()


def _run_cli(argv: Sequence[str]) -> None:
    """Dispatch `keys` or `call <tool> '<json>'` invocations from the CLI."""
    if argv and argv[0] == "keys":
        _engine_admin._run_keys(argv[1:])  # noqa: SLF001 - package internal
        return
    if not argv or argv[0] in ("-h", "--help") or argv[0] != "call":
        names = "\n  ".join(TOOLS)
        sys.exit(
            "usage: server.py                      (MCP stdio server)\n"
            "       server.py call <tool> '<json-args>'\n"
            "       server.py keys list|set <name>|delete <name>|"
            "test ads|github|semanticscholar   (API keys)\n\n"
            f"tools:\n  {names}"
        )
    if len(argv) < 2 or argv[1] not in TOOLS:
        requested = argv[1] if len(argv) > 1 else "(none)"
        sys.exit(f"unknown tool {requested!r} — one of: {', '.join(TOOLS)}")
    try:
        kwargs = json.loads(argv[2]) if len(argv) > 2 else {}
    except json.JSONDecodeError as exc:
        sys.exit(f"invalid JSON args: {exc}")
    result = TOOLS[argv[1]](**kwargs)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if isinstance(result, dict) and (
        result.get("error")
        or result.get("ok") is False
        or result.get("resolved") is False
        or result.get("recorded") is False
        or (argv[1] == "fetch_bibtex" and not result.get("bibtex"))
    ):
        sys.exit(1)
