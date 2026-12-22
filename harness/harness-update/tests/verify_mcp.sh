#!/usr/bin/env bash
# ==============================================================================
# Smoke-test the harness-update MCP toolbox (CLI JSON mode + dual-SDK check).
#
#   bash tests/verify_mcp.sh
#
# Offline checks validate:
# - MCP SDK 1.x (FastMCP) or 2.x (MCPServer) tool registration (all 14 tools)
# - Full CLI JSON pipeline with mock backend (zero network / zero tokens)
# - Zero-hardcoded target discovery, workspaces.json, redaction, diagnosis,
#   packet prep, mock stage execution, Meta-Replay, proposal export, and ruling
# - Unknown-tool non-zero exit code
# ==============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER="$HERE/../mcp/server.py"

if [ -n "${HARNESS_UPDATE_TEST_PYTHON:-}" ]; then
    PY="$HARNESS_UPDATE_TEST_PYTHON"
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
MAINT_HOME="$W/maint"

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
expect 'r["ok"] is True and r["server"] == "harness-update" and len(r["tools"]) == 14' "ping: healthy with 14 tools"

check "unknown tool fails non-zero" 1 "$PY" "$SERVER" call no_such_tool '{}'

check "dual-SDK MCP server registration" 0 "$PY" - "$SERVER" <<'PYEOF'
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(sys.argv[1]))
import server

assert len(server.TOOLS) == 14, f"expected 14 tools, got {len(server.TOOLS)}"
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
    app = server_cls("harness-update")
    for fn in server.TOOLS.values():
        app.tool()(fn)
PYEOF

check "discover_backends offline" 0 "$PY" "$SERVER" call discover_backends '{}'
expect 'r["ok"] is True and r["shared_llm_available"] is True and "mock" in r["backends"]' "discover_backends: shared_llm + mock"

check "discover_targets dynamic" 0 "$PY" "$SERVER" call discover_targets '{}'
expect 'r["ok"] is True and r["target_count"] >= 9' "discover_targets: auto-discovers skills dynamically"

check "init_workspace" 0 "$PY" "$SERVER" call init_workspace \
    "{\"workspace_path\": \"$W/proj\", \"name\": \"smoke-proj\", \"role\": \"project\", \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["workspace"]["name"] == "smoke-proj"' "init_workspace: writes workspaces.json"

check "record_signal redacted" 0 "$PY" "$SERVER" call record_signal \
    "{\"target\": \"cite-check\", \"summary\": \"Traceback in bibliography.py for alice@example.com\", \"evidence\": \"OPENAI_API_KEY=sk-1234567890abcdef123456\", \"severity\": \"error\", \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["forbidden_leak_hits"] == 0 and r["redactions_applied"] >= 2' "record_signal: 0 leaks & redacted secrets"

check "harvest_signals" 0 "$PY" "$SERVER" call harvest_signals \
    "{\"maintenance_home\": \"$MAINT_HOME\", \"target_filter\": [\"cite-check\"], \"include_transcripts\": false, \"include_git_log\": false, \"context_text\": \"harness/cite-check/mcp/server.py TypeError on empty bib\"}"
expect 'r["ok"] is True and r["signal_count"] >= 2 and r["redaction_audit"]["forbidden_leak_hits"] == 0' "harvest_signals: ingested portable + user context"

SIGNALS_JSON="$("$PY" -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))['signals']))" "$W/last.json")"
check "diagnose_signals" 0 "$PY" "$SERVER" call diagnose_signals \
    "{\"signals\": $SIGNALS_JSON, \"target_mode\": \"skill\", \"targets\": [\"cite-check\"], \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["diagnosis_count"] >= 1 and r["diagnoses"][0]["defect_class"] == "script-or-mcp-bug"' "diagnose_signals: classified script-or-mcp-bug"

DIAGS_JSON="$("$PY" -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))['diagnoses']))" "$W/last.json")"
check "prepare_update_packets" 0 "$PY" "$SERVER" call prepare_update_packets \
    "{\"diagnoses\": $DIAGS_JSON, \"target_mode\": \"skill\"}"
expect 'r["ok"] is True and r["packet_count"] >= 1 and r["packets"][0]["proposer_arm"] == "arm2_scoped_locked"' "prepare_update_packets: Arm 2 for Capability"

PKTS_JSON="$("$PY" -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))['packets']))" "$W/last.json")"
check "run_update_stage mock" 0 "$PY" "$SERVER" call run_update_stage \
    "{\"packets\": $PKTS_JSON, \"execution_mode\": \"hybrid\", \"backend\": \"mock\"}"
expect 'r["ok"] is True and r["completed"] >= 1' "run_update_stage: completed mock dispatch"

check "meta_replay_check" 0 "$PY" "$SERVER" call meta_replay_check \
    "{\"cases\": [{\"case_id\": \"m1\", \"expected_ruling\": \"adopt\", \"candidate_prediction\": \"adopt\"}, {\"case_id\": \"m2\", \"expected_ruling\": \"reject\", \"prior_rejected\": true, \"candidate_prediction\": \"reject\"}], \"baseline_alignment\": 0.8, \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["meta_replay"]["ok"] is True and r["meta_replay"]["alignment_rate"] == 1.0' "meta_replay_check: 100% aligned & 0 rejected re-proposals"

check "export_proposal" 0 "$PY" "$SERVER" call export_proposal \
    "{\"target_mode\": \"skill\", \"targets\": [\"cite-check\"], \"defect_class\": \"script-or-mcp-bug\", \"patch_mode\": \"Capability\", \"proposer_arm\": \"arm2_scoped_locked\", \"decision\": \"PROPOSE\", \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["proposal"]["requires_human_approval"] is True and r["proposal"]["redaction_audit"]["forbidden_leak_hits"] == 0' "export_proposal: wrote proposal.json & proposal.md"

PROP_ID="$("$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))['proposal_id'])" "$W/last.json")"
check "record_ruling reject" 0 "$PY" "$SERVER" call record_ruling \
    "{\"proposal_id\": \"$PROP_ID\", \"decision\": \"reject\", \"note\": \"smoke test reject\", \"maintenance_home\": \"$MAINT_HOME\"}"
expect 'r["ok"] is True and r["rejected_ledger_updated"] is True' "record_ruling: updated proposal & Rejected ledger"

echo ""
echo "$PASS passed, $FAIL failed"
exit $((FAIL > 0))
