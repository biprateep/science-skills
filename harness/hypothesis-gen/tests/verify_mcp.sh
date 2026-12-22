#!/usr/bin/env bash
# ==============================================================================
# Smoke-test the hypothesis-gen MCP toolbox (CLI JSON mode + dual-SDK check).
#
#   bash tests/verify_mcp.sh
#
# Offline checks validate:
# - MCP SDK 1.x (FastMCP) or 2.x (MCPServer) tool registration (all 13 tools)
# - Full CLI JSON pipeline with mock backend (zero network / zero tokens)
# - Bradley-Terry ranking, proximity graph, supervisor, overview, and handoff
# - Unknown-tool non-zero exit code
# ==============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER="$HERE/../mcp/server.py"

if [ -n "${HYPOTHESIS_GEN_TEST_PYTHON:-}" ]; then
    PY="$HYPOTHESIS_GEN_TEST_PYTHON"
elif [ -x "$HERE/../mcp/.venv/bin/python" ]; then
    PY="$HERE/../mcp/.venv/bin/python"
else
    PY="$(command -v python3)"
fi

if [ ! -x "$PY" ] || [ -d "$PY" ]; then
    echo "Test python must name an executable path: $PY" >&2
    exit 2
fi

W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT
RUN_DIR="$W/run"

PASS=0
FAIL=0
check() {
    local name="$1" expected="$2"; shift 2
    "$@" >"$W/last.json" 2>"$W/last.err"
    local got=$?
    if [ "$got" -eq "$expected" ]; then
        echo "PASS  $name"
        PASS=$((PASS + 1))
    else
        echo "FAIL  $name (exit $got, expected $expected)"
        FAIL=$((FAIL + 1))
        head -c 600 "$W/last.json" "$W/last.err" 2>/dev/null | sed 's/^/      /'
    fi
}
expect() {
    if "$PY" -c "import json,sys; r=json.load(open(sys.argv[1])); sys.exit(0 if ($1) else 1)" "$W/last.json" 2>/dev/null; then
        echo "PASS  $2"
        PASS=$((PASS + 1))
    else
        echo "FAIL  $2 ($1)"
        FAIL=$((FAIL + 1))
        head -c 400 "$W/last.json" 2>/dev/null | sed 's/^/      /'
    fi
}

check "ping" 0 "$PY" "$SERVER" call ping '{}'
expect 'r["ok"] is True and r["server"] == "hypothesis-gen" and len(r["tools"]) == 13' "ping: healthy with 13 tools"

check "unknown tool fails non-zero" 1 "$PY" "$SERVER" call no_such_tool '{}'

check "dual-SDK MCP server registration" 0 "$PY" - "$SERVER" <<'PYEOF'
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(sys.argv[1]))
import server

assert len(server.TOOLS) == 13, f"expected 13 tools, got {len(server.TOOLS)}"
server_cls = None
for mod_name, cls_name in (
    ("mcp.server", "MCPServer"),
    ("mcp.server.fastmcp", "FastMCP"),
):
    try:
        mod = importlib.import_module(mod_name)
    except ImportError:
        continue
    server_cls = getattr(mod, cls_name, None)
    if server_cls is not None:
        break

if server_cls is not None:
    app = server_cls("hypothesis-gen")
    for fn in server.TOOLS.values():
        app.tool()(fn)
PYEOF

check "discover_backends offline" 0 "$PY" "$SERVER" call discover_backends '{}'
expect 'r["ok"] is True and "mock" in r["backends"]' "discover_backends: lists mock backend"

check "configure_hypothesis_run dry_run" 0 "$PY" "$SERVER" call configure_hypothesis_run \
    "{\"run_dir\": \"$RUN_DIR\", \"research_goal\": \"Test smoke hypothesis goal\", \"mode\": \"fast\", \"dry_run\": true}"
expect 'r["ok"] is True and r["dry_run"] is True and "cost_estimate" in r' "configure_hypothesis_run: dry_run estimate"

check "configure_hypothesis_run persist" 0 "$PY" "$SERVER" call configure_hypothesis_run \
    "{\"run_dir\": \"$RUN_DIR\", \"research_goal\": \"Test smoke hypothesis goal\", \"mode\": \"fast\", \"execution_mode\": \"hybrid\"}"
expect 'r["ok"] is True and r["dry_run"] is False' "configure_hypothesis_run: persisted plan_config.json"

check "run_literature_grounding offline" 0 "$PY" "$SERVER" call run_literature_grounding \
    "{\"run_dir\": \"$RUN_DIR\", \"offline\": true, \"verify_citations\": false, \"mock_papers\": [{\"identifier\": \"arXiv:2404.04326\", \"title\": \"HypoGeniC\", \"year\": 2024, \"verified_via_cite_check\": true}]}"
expect 'r["ok"] is True and len(r["verified_citations"]) == 1' "run_literature_grounding: 1 verified paper"

check "prepare_stage_packets generation" 0 "$PY" "$SERVER" call prepare_stage_packets \
    "{\"run_dir\": \"$RUN_DIR\", \"stage\": \"generation\", \"round_index\": 1, \"max_packets\": 3}"
expect 'r["ok"] is True and r["packet_count"] == 3' "prepare_stage_packets: 3 generation packets"

check "run_hypothesis_stage generation (mock)" 0 "$PY" "$SERVER" call run_hypothesis_stage \
    "{\"run_dir\": \"$RUN_DIR\", \"stage\": \"generation\", \"round_index\": 1, \"backend\": \"mock\"}"
expect 'r["ok"] is True and r["completed"] == 3' "run_hypothesis_stage: generated 3 hypotheses"

check "compute_proximity_graph" 0 "$PY" "$SERVER" call compute_proximity_graph \
    "{\"run_dir\": \"$RUN_DIR\"}"
expect 'r["ok"] is True and r["hypothesis_count"] == 3' "compute_proximity_graph: 3 nodes"

check "schedule_matches (side-swapped)" 0 "$PY" "$SERVER" call schedule_matches \
    "{\"run_dir\": \"$RUN_DIR\", \"round_index\": 1, \"max_pairs\": 2, \"enforce_side_swap\": true}"
expect 'r["ok"] is True and r["match_count"] == 4' "schedule_matches: 2 pairs = 4 side-swapped matches"

check "run_hypothesis_stage ranking (mock)" 0 "$PY" "$SERVER" call run_hypothesis_stage \
    "{\"run_dir\": \"$RUN_DIR\", \"stage\": \"ranking\", \"round_index\": 1, \"backend\": \"mock\"}"
expect 'r["ok"] is True and r["completed"] == 4' "run_hypothesis_stage: ran 4 ranking matches"

check "fit_bradley_terry" 0 "$PY" "$SERVER" call fit_bradley_terry \
    "{\"run_dir\": \"$RUN_DIR\", \"n_bootstrap\": 30}"
expect 'r["ok"] is True and r["converged"] is True and len(r["rankings"]) == 3' "fit_bradley_terry: converged BT rankings"

check "supervisor_step" 0 "$PY" "$SERVER" call supervisor_step \
    "{\"run_dir\": \"$RUN_DIR\", \"round_index\": 1}"
expect 'r["ok"] is True and "recommended_action" in r' "supervisor_step: returned adaptive recommendation"

check "synthesize_research_overview" 0 "$PY" "$SERVER" call synthesize_research_overview \
    "{\"run_dir\": \"$RUN_DIR\", \"top_k\": 3}"
expect 'r["ok"] is True and r["overview_md_path"].endswith("research_overview.md")' "synthesize_research_overview: wrote overview"

check "export_co_scientist_handoff" 0 "$PY" "$SERVER" call export_co_scientist_handoff \
    "{\"run_dir\": \"$RUN_DIR\", \"top_k\": 3}"
expect 'r["ok"] is True and r["schema_version"] == "1.0.0"' "export_co_scientist_handoff: wrote schema 1.0.0 handoff"

echo ""
echo "$PASS passed, $FAIL failed"
exit $((FAIL > 0))
