"""Unit and concurrency tests for the deep_review_engine.llm package."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import urllib.request

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from deep_review_engine import exceptions  # noqa: E402
from deep_review_engine import llm  # noqa: E402
from deep_review_engine.llm import base  # noqa: E402
from deep_review_engine.llm import cli_engines  # noqa: E402
from deep_review_engine.llm import discovery  # noqa: E402
from deep_review_engine.llm import mock_engine  # noqa: E402
from deep_review_engine.llm import openai_engine  # noqa: E402


def _make_tiny_png(path: pathlib.Path) -> pathlib.Path:
    # Minimal valid 1x1 PNG header + IDAT + IEND bytes (no PIL needed).
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    path.write_bytes(png_bytes)
    return path


def test_build_sanitized_env_strips_parent_vars_preserves_auth():
    raw_env = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "ANTIGRAVITY_APP_DATA_DIR": "/home/tester/.gemini/antigravity",
        "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "abc",
        "CODEX_THREAD_ID": "t1",
        "CODEX_SANDBOX_NETWORK_DISABLED": "1",
        "OPENAI_API_KEY": "sk-test",
    }
    clean = cli_engines.build_sanitized_env(
        extra_env={"CUSTOM_VAR": "ok"},
        base_env=raw_env,
    )
    assert clean["PATH"] == "/usr/bin"
    assert (
        clean["ANTIGRAVITY_APP_DATA_DIR"] == "/home/tester/.gemini/antigravity"
    )
    assert clean["OPENAI_API_KEY"] == "sk-test"
    assert clean["CUSTOM_VAR"] == "ok"
    for forbidden in (
        "ANTIGRAVITY_LS_ADDRESS",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX_NETWORK_DISABLED",
    ):
        assert forbidden not in clean


def test_extract_cli_response_text_handles_all_envelopes():
    agy_json = json.dumps(
        {
            "status": "SUCCESS",
            "response": '{"verdict":"CONFIRMED"}',
            "structured_output": {"verdict": "CONFIRMED"},
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }
    )
    text, meta = cli_engines.extract_cli_response_text(agy_json)
    assert json.loads(text) == {"verdict": "CONFIRMED"}
    assert meta["envelope_format"] == "structured_output"
    assert meta["usage"]["input_tokens"] == 100

    agy_stream = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "c1"}),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "text_delta": '{"ok": ',
                    },
                }
            ),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_type": "agent_response",
                        "text_delta": "true}",
                        "usage": {"input_tokens": 500, "output_tokens": 10},
                    },
                }
            ),
        ]
    )
    stream_text, stream_meta = cli_engines.extract_cli_response_text(agy_stream)
    assert json.loads(stream_text) == {"ok": True}
    assert stream_meta["envelope_format"] == "ndjson"
    assert stream_meta["usage"]["input_tokens"] == 500

    schema = {
        "type": "object",
        "properties": {"finding_id": {"type": "string"}},
        "required": ["finding_id"],
    }
    direct_json = json.dumps({"finding_id": "F-001"})
    d_text, d_meta = cli_engines.extract_cli_response_text(
        direct_json, json_schema=schema
    )
    assert json.loads(d_text) == {"finding_id": "F-001"}
    assert d_meta["envelope_format"] == "structured_json"


def test_agy_routes_over_32kb_prompt_via_stream_json_stdin(monkeypatch):
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        captured["cmd"] = cmd
        captured["stdin"] = kwargs.get("input")
        captured["cwd_mode"] = os.stat(cwd).st_mode & 0o777
        schema_idx = cmd.index("--json-schema") + 1
        captured["schema_exists"] = pathlib.Path(cmd[schema_idx]).is_file()
        ndjson = "\n".join(
            [
                json.dumps({"event": "init"}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "structured_output": {"findings": ["F-001"]},
                            "usage": {"input_tokens": 12000},
                        },
                    }
                ),
            ]
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=ndjson, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    cfg = base.BackendConfig(
        backend="agy",
        model="gemini-3.1-pro-high",
        effort="high",
        timeout_seconds=120,
    )
    engine = cli_engines.AgyCLIEngine(cfg)
    big_prompt = "Audit this paper.\n" + ("word " * 8000)
    assert (
        len(big_prompt.encode("utf-8"))
        > cli_engines.AGY_STREAM_JSON_THRESHOLD_BYTES
    )

    resp = engine.generate(
        base.LLMRequest(
            prompt=big_prompt,
            system_prompt="Be strict.",
            json_schema={
                "type": "object",
                "properties": {"findings": {"type": "array"}},
                "required": ["findings"],
            },
        )
    )
    assert resp.parsed_json == {"findings": ["F-001"]}
    assert resp.usage["input_tokens"] == 12000
    assert "--input-format" in captured["cmd"]
    assert "stream-json" in captured["cmd"]
    assert "-p" not in captured["cmd"]
    # Effort omitted because model ID already encodes -high.
    assert "--effort" not in captured["cmd"]
    assert captured["schema_exists"] is True
    assert captured["cwd_mode"] == 0o555
    stdin_obj = json.loads(captured["stdin"].strip())
    assert stdin_obj["event"] == "user"
    assert stdin_obj["message"]["role"] == "user"
    assert "Be strict." in stdin_obj["message"]["content"]
    assert "Do NOT call any tools" in stdin_obj["message"]["content"]


def test_agy_strips_null_bytes_and_adds_no_tool_directive(monkeypatch):
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        captured["cmd"] = cmd
        captured["stdin"] = kwargs.get("input")
        out = json.dumps({"status": "SUCCESS", "result": '{"ok": true}'})
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.AgyCLIEngine(base.BackendConfig(backend="agy"))
    resp = engine.generate(
        base.LLMRequest(
            prompt="Check Eq. (1)\x00 with null\x00 bytes.",
            system_prompt="Review\x00 carefully.",
        )
    )
    assert resp.parsed_json == {"ok": True}
    p_idx = captured["cmd"].index("-p") + 1
    prompt_arg = captured["cmd"][p_idx]
    assert "\x00" not in prompt_arg
    assert "Check Eq. (1) with null bytes." in prompt_arg
    assert "Do NOT call any tools, shell commands, file readers" in prompt_arg
    assert "answer directly in one turn with JSON only." in prompt_arg


def test_agy_multimodal_staging_and_vision_fallback(monkeypatch, tmp_path):
    img = _make_tiny_png(tmp_path / "fig1.png")
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        captured["cmd"] = cmd
        add_idx = cmd.index("--add-dir") + 1
        vis_dir = pathlib.Path(cmd[add_idx])
        captured["vis_mode"] = os.stat(vis_dir).st_mode & 0o777
        captured["staged_files"] = [p.name for p in vis_dir.iterdir()]
        out = json.dumps(
            {"status": "SUCCESS", "structured_output": {"color": "red"}}
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.AgyCLIEngine(base.BackendConfig(backend="agy"))
    resp = engine.generate(
        base.LLMRequest(
            prompt="Check figure 1.",
            image_paths=(img,),
        )
    )
    assert resp.needs_host_vision is False
    assert resp.parsed_json == {"color": "red"}
    assert captured["vis_mode"] == 0o555
    assert captured["staged_files"] == ["img_00_fig1.png"]

    # Vision disabled: returns needs_host_vision without running a subprocess.
    no_vis_engine = cli_engines.AgyCLIEngine(
        base.BackendConfig(backend="agy", supports_vision=False)
    )
    fallback = no_vis_engine.generate(
        base.LLMRequest(prompt="Check figure 1.", image_paths=(img,))
    )
    assert fallback.needs_host_vision is True
    assert fallback.envelope_format == "host_vision"


def test_claude_cli_isolation_schema_and_multimodal(monkeypatch, tmp_path):
    img = _make_tiny_png(tmp_path / "plot.png")
    calls = []

    def fake_run(cmd, cwd, env, **kwargs):
        calls.append((cmd, kwargs.get("input")))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {"result": '{"ok": true}', "usage": {"output_tokens": 5}}
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.ClaudeCLIEngine(
        base.BackendConfig(backend="claude", model="sonnet", effort="ultra")
    )

    # 1) Plain text, no schema -> --tools "" --max-turns 1, ultra->max clamp.
    engine.generate(base.LLMRequest(prompt="Review intro."))
    cmd0, stdin0 = calls[0]
    assert "--tools" in cmd0 and cmd0[cmd0.index("--tools") + 1] == ""
    assert cmd0[cmd0.index("--max-turns") + 1] == "1"
    assert cmd0[cmd0.index("--effort") + 1] == "max"
    assert stdin0 == "Review intro."

    # 2) Schema -> --disallowedTools ... --max-turns 2 --json-schema
    #    with recursive stripping of Draft 2020-12 $schema / $id meta-keys.
    engine.generate(
        base.LLMRequest(
            prompt="Review proof.",
            json_schema={
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": "https://example.local/wrapper.schema.json",
                "type": "object",
                "properties": {
                    "ok": {"type": "boolean"},
                    "findings": {
                        "type": "array",
                        "items": {
                            "$schema": (
                                "https://json-schema.org/draft/2020-12/schema"
                            ),
                            "$id": "https://example.local/item.schema.json",
                            "type": "object",
                        },
                    },
                },
            },
        )
    )
    cmd1, _ = calls[1]
    assert "--disallowedTools" in cmd1
    assert cmd1[cmd1.index("--max-turns") + 1] == "2"
    assert "--json-schema" in cmd1
    schema_payload = json.loads(cmd1[cmd1.index("--json-schema") + 1])
    assert "$schema" not in schema_payload
    assert "$id" not in schema_payload
    item_schema = schema_payload["properties"]["findings"]["items"]
    assert "$schema" not in item_schema
    assert "$id" not in item_schema

    # 3) Multimodal -> --allowedTools Read --add-dir ... --max-turns 3
    engine.generate(base.LLMRequest(prompt="Inspect plot.", image_paths=(img,)))
    cmd2, stdin2 = calls[2]
    assert (
        "--allowedTools" in cmd2
        and cmd2[cmd2.index("--allowedTools") + 1] == "Read"
    )
    assert "--add-dir" in cmd2
    assert cmd2[cmd2.index("--max-turns") + 1] == "3"
    assert "img_00_plot.png" in stdin2


def test_codex_cli_ephemeral_home_output_file_and_images(monkeypatch, tmp_path):
    img = _make_tiny_png(tmp_path / "table.png")
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = env
        captured["stdin"] = kwargs.get("input")
        out_path = pathlib.Path(cmd[cmd.index("--output-last-message") + 1])
        out_path.write_text('{"verdict":"REFUTED"}', encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.CodexCLIEngine(
        base.BackendConfig(
            backend="codex", model="gpt-5.3-codex", effort="high"
        )
    )
    resp = engine.generate(
        base.LLMRequest(
            prompt="Audit table.",
            json_schema={
                "type": "object",
                "properties": {"verdict": {"type": "string"}},
            },
            image_paths=(img,),
        )
    )
    assert resp.parsed_json == {"verdict": "REFUTED"}
    assert resp.envelope_format == "output_last_message"
    assert "CODEX_HOME" in captured["env"]
    assert "-i" in captured["cmd"]
    assert "--output-schema" in captured["cmd"]
    assert captured["cmd"][-1] == "-"


def test_normalize_openai_strict_schema_for_codex_and_openai(monkeypatch):
    schema_dir = (
        pathlib.Path(__file__).resolve().parents[1] / "assets" / "schemas"
    )
    cand_schema = json.loads(
        (schema_dir / "candidate_finding.schema.json").read_text(
            encoding="utf-8"
        )
    )
    wrapped = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": ["findings"],
        "properties": {
            "findings": {"type": "array", "items": cand_schema},
            "optional_note": {"type": "string", "minLength": 1},
        },
    }
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        schema_path = pathlib.Path(cmd[cmd.index("--output-schema") + 1])
        captured["schema"] = json.loads(schema_path.read_text(encoding="utf-8"))
        out_path = pathlib.Path(cmd[cmd.index("--output-last-message") + 1])
        out_path.write_text(
            '{"findings": [], "optional_note": null}', encoding="utf-8"
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.CodexCLIEngine(
        base.BackendConfig(backend="codex", model="gpt-5.3-codex")
    )
    resp = engine.generate(
        base.LLMRequest(prompt="Audit paper.", json_schema=wrapped)
    )
    assert resp.parsed_json == {"findings": [], "optional_note": None}

    norm = captured["schema"]
    assert "$schema" not in norm
    assert norm["additionalProperties"] is False
    assert set(norm["required"]) == {"findings", "optional_note"}
    assert norm["properties"]["optional_note"]["type"] == ["string", "null"]
    assert "minLength" not in norm["properties"]["optional_note"]

    cand_norm = norm["properties"]["findings"]["items"]
    assert "$schema" not in cand_norm and "$id" not in cand_norm
    assert "suggested_edit" in cand_norm["required"]
    anchor_norm = cand_norm["properties"]["anchor"]
    assert anchor_norm["additionalProperties"] is False
    assert set(anchor_norm["required"]) == set(anchor_norm["properties"].keys())
    assert "file_path" in anchor_norm["required"]
    assert anchor_norm["properties"]["file_path"]["type"] == ["string", "null"]
    assert "minimum" not in anchor_norm["properties"]["page_number"]


def test_cli_retries_and_rate_limit_classification(monkeypatch):
    attempts = {"n": 0}

    def fake_run(cmd, cwd, env, **kwargs):
        attempts["n"] += 1
        if attempts["n"] < 2:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="HTTP 429 rate limit exceeded"
            )
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"response": "recovered"}), stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.AgyCLIEngine(
        base.BackendConfig(
            backend="agy",
            max_retries=2,
            retry_base_delay_seconds=0.0,
            retry_max_delay_seconds=0.0,
        )
    )
    resp = engine.generate(base.LLMRequest(prompt="test"))
    assert resp.text == "recovered"
    assert resp.metadata["attempts"] == 2

    def always_rate_limited(*args, **kwargs):
        return subprocess.CompletedProcess(
            ["agy"], 1, stdout="", stderr="quota exceeded 429"
        )

    monkeypatch.setattr(subprocess, "run", always_rate_limited)
    with pytest.raises(exceptions.RateLimitError):
        engine.generate(base.LLMRequest(prompt="test"))


def test_thread_safety_stress_concurrent_workers(monkeypatch):
    def fake_run(cmd, cwd, env, **kwargs):
        prompt_text = cmd[cmd.index("-p") + 1]
        marker = prompt_text.split("REQ_ID=")[1].split()[0]
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"response": json.dumps({"echo": marker})}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    shared_agy = cli_engines.AgyCLIEngine(base.BackendConfig(backend="agy"))
    shared_mock = mock_engine.MockLLMEngine(
        responder=lambda req: json.dumps({"echo": req.metadata["req_id"]})
    )

    items = []
    for i in range(16):
        req_id = f"worker_{i:02d}"
        req = base.LLMRequest(
            prompt=f"REQ_ID={req_id} inspect segment",
            system_prompt=f"System role {req_id}",
            effort="low" if i % 2 == 0 else "medium",
            metadata={"req_id": req_id},
        )
        engine = shared_agy if i % 2 == 0 else shared_mock
        items.append((engine, req))

    responses = llm.run_parallel_requests(items, max_workers=8)
    assert len(responses) == 16
    for i, resp in enumerate(responses):
        expected = f"worker_{i:02d}"
        assert resp.parsed_json == {"echo": expected}
        assert resp.metadata["request_metadata"]["req_id"] == expected


def test_openai_engine_multimodal_json_schema_and_fallback(
    monkeypatch, tmp_path
):
    img = _make_tiny_png(tmp_path / "chart.png")
    sent_bodies = []

    class _FakeResp:
        def __init__(self, payload):
            self._data = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None):
        sent_bodies.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp(
            {
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": '{"mismatch": true}'}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 8},
            }
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    engine = openai_engine.OpenAICompatibleEngine(
        base.BackendConfig(
            backend="openai",
            api_base="http://localhost:8000/v1",
            model="gpt-4o-mini",
        )
    )
    resp = engine.generate(
        base.LLMRequest(
            prompt="Compare chart vs caption.",
            json_schema={
                "type": "object",
                "properties": {"mismatch": {"type": "boolean"}},
            },
            image_paths=(img,),
        )
    )
    assert resp.parsed_json == {"mismatch": True}
    assert resp.needs_host_vision is False
    user_parts = sent_bodies[0]["messages"][1]["content"]
    assert user_parts[1]["type"] == "image_url"
    assert user_parts[1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    assert sent_bodies[0]["response_format"]["type"] == "json_schema"

    # Text-only OpenAI model returns needs_host_vision=True without HTTP call.
    text_only = openai_engine.OpenAICompatibleEngine(
        base.BackendConfig(
            backend="openai",
            model="Qwen/Qwen2.5-Coder-32B-Instruct",
        )
    )
    assert text_only.supports_vision is False
    vis_fallback = text_only.generate(
        base.LLMRequest(prompt="Compare chart.", image_paths=(img,))
    )
    assert vis_fallback.needs_host_vision is True


def test_discovery_tomlkit_python310_and_agy_parsing(tmp_path):
    codex_dir = tmp_path / "codex_home"
    codex_dir.mkdir()
    (codex_dir / "config.toml").write_text(
        'model = "gpt-5.3-codex"\nmodel_reasoning_effort = "high"\n',
        encoding="utf-8",
    )
    (codex_dir / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    {
                        "slug": "gpt-5.3-codex",
                        "display_name": "GPT-5.3 Codex",
                        "visibility": "list",
                        "priority": 1,
                        "default_reasoning_level": "medium",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "high"},
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    codex_models = discovery.discover_codex_models(codex_home=codex_dir)
    assert len(codex_models) == 1
    assert codex_models[0].model_id == "gpt-5.3-codex"
    assert codex_models[0].is_user_default is True
    assert codex_models[0].supported_efforts == ("low", "high")

    agy_stdout = (
        "\rFetching available models...\n"
        "gemini-3.1-pro-low     Gemini 3.1 Pro (low)\n"
        "gemini-3.1-pro-high    Gemini 3.1 Pro (high)\n"
    )
    agy_models = discovery.parse_agy_models_output(agy_stdout)
    assert len(agy_models) == 1
    assert agy_models[0].model_id == "gemini-3.1-pro"
    assert agy_models[0].effort_variants == {
        "low": "gemini-3.1-pro-low",
        "high": "gemini-3.1-pro-high",
    }
    assert discovery.recommended_timeout_for_effort("xhigh") == 300
    assert discovery.resolve_effort_for_backend("agy", "minimal") == "low"
