"""Comprehensive offline unit tests for ``shared.llm_backends``."""

from __future__ import annotations

import ast
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from shared import llm_backends
from shared.llm_backends import base
from shared.llm_backends import cli_engines
from shared.llm_backends import discovery
from shared.llm_backends import ensemble
from shared.llm_backends import exceptions
from shared.llm_backends import mock_engine
from shared.llm_backends import openai_engine
from shared.llm_backends import registry


def _make_tiny_png(path: pathlib.Path) -> pathlib.Path:
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    path.write_bytes(png_bytes)
    return path


def test_package_is_100_percent_stdlib_only():
    pkg_dir = pathlib.Path(llm_backends.__file__).resolve().parent
    for py_file in sorted(pkg_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert (
                        top in sys.stdlib_module_names or top == "shared"
                    ), f"Non-stdlib import {top!r} in {py_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert (
                    top in sys.stdlib_module_names or top == "shared"
                ), f"Non-stdlib import {top!r} in {py_file.name}"


def test_canonical_family_detection():
    assert base.canonical_family("claude", "sonnet") == "anthropic"
    assert base.canonical_family("agy", "claude-opus-4") == "anthropic"
    assert base.canonical_family("codex", "gpt-5.4") == "openai"
    assert base.canonical_family("openai", "o3-mini") == "openai"
    assert base.canonical_family("agy", "gemini-3.1-pro-high") == "google"
    assert base.canonical_family("agy") == "google"
    assert base.canonical_family("openai", "grok-4") == "xai"
    assert base.canonical_family("openai", "deepseek-r1") == "deepseek"
    assert base.canonical_family("openai", "llama-3.3-70b") == "meta"
    assert base.canonical_family("openai", "qwen3-coder") == "qwen"
    assert base.canonical_family("openai", "mistral-large") == "mistral"
    assert base.canonical_family("mock") == "mock"
    assert base.canonical_family("claude:opus") == "anthropic"
    assert base.canonical_family("custom_unknown", "my-model") == "unknown"


def test_registry_extensibility_and_custom_discoverer():
    class _EchoEngine(base.LLMEngine):
        def __init__(self, cfg: base.BackendConfig) -> None:
            self._cfg = cfg

        @property
        def name(self) -> str:
            return self._cfg.name or "custom_echo"

        def generate(self, request: base.LLMRequest) -> base.LLMResponse:
            return base.LLMResponse(
                text=f"ECHO:{request.prompt}",
                model=self._cfg.model or "echo-v1",
                backend=self.name,
            )

    def _custom_discover() -> list[discovery.ModelInfo]:
        return [
            discovery.ModelInfo(
                backend="custom_echo",
                model_id="echo-v1",
                display_name="Echo V1",
                supported_efforts=(),
                default_effort=None,
                source="custom",
            )
        ]

    try:
        registry.register_backend(
            "custom_echo",
            lambda cfg: _EchoEngine(cfg),
            discoverer=_custom_discover,
            aliases=("echo_alias",),
            description="Test custom SDK backend.",
        )
        assert "custom_echo" in registry.list_registered_backends()
        assert registry.resolve_backend_name("echo_alias") == "custom_echo"
        assert callable(registry.get_backend_factory("echo_alias"))

        engine = llm_backends.create_engine(
            {"backend": "echo_alias", "model": "echo-v1"}
        )
        resp = engine.generate(base.LLMRequest(prompt="hello"))
        assert resp.text == "ECHO:hello"
        assert resp.model == "echo-v1"

        models = discovery.discover_models(backend="custom_echo")
        assert len(models["custom_echo"]) == 1
        assert models["custom_echo"][0].model_id == "echo-v1"
    finally:
        assert registry.unregister_backend("custom_echo") is True
        assert "custom_echo" not in registry.list_registered_backends()

    with pytest.raises(exceptions.BackendConfigError):
        llm_backends.create_engine({"backend": "nonexistent_backend"})


def test_sanitized_env_sets_browser_false_and_strips_parent_vars():
    raw_env = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "BROWSER": "/usr/bin/firefox",
        "ANTIGRAVITY_APP_DATA_DIR": "/home/tester/.gemini/antigravity",
        "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "abc",
        "CODEX_THREAD_ID": "t1",
        "CODEX_SANDBOX_NETWORK_DISABLED": "1",
    }
    clean = cli_engines.build_sanitized_env(base_env=raw_env)
    assert clean["BROWSER"] == "false"
    assert (
        clean["ANTIGRAVITY_APP_DATA_DIR"] == "/home/tester/.gemini/antigravity"
    )
    for forbidden in (
        "ANTIGRAVITY_LS_ADDRESS",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CODEX_THREAD_ID",
        "CODEX_SANDBOX_NETWORK_DISABLED",
    ):
        assert forbidden not in clean


def test_auth_circuit_breaker_trips_once_and_prevents_browser_spam(monkeypatch):
    calls = {"count": 0, "browser_env": None}

    def fake_run(cmd, cwd, env, **kwargs):
        calls["count"] += 1
        calls["browser_env"] = env.get("BROWSER")
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="Error: Not logged in. Please log in via OAuth browser.",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    breaker = base.AuthCircuitBreaker()
    engine = cli_engines.ClaudeCLIEngine(
        base.BackendConfig(
            backend="claude",
            model="sonnet",
            max_retries=3,
            retry_base_delay_seconds=0.0,
            retry_max_delay_seconds=0.0,
        ),
        circuit_breaker=breaker,
    )

    with pytest.raises(exceptions.BackendAuthError):
        engine.generate(base.LLMRequest(prompt="first call"))

    # Auth error must NOT retry and must set BROWSER=false.
    assert calls["count"] == 1
    assert calls["browser_env"] == "false"
    assert breaker.is_tripped("claude") is True

    # Subsequent calls fail fast without spawning another subprocess.
    with pytest.raises(exceptions.BackendAuthError) as exc_info:
        engine.generate(base.LLMRequest(prompt="second call"))
    assert calls["count"] == 1
    assert exc_info.value.details.get("circuit_breaker_open") is True

    # Reset re-enables calls.
    breaker.reset("claude")
    assert breaker.is_tripped("claude") is False


def test_hard_quota_trips_breaker_without_retries(monkeypatch):
    calls = {"count": 0}

    def fake_run(cmd, cwd, env, **kwargs):
        calls["count"] += 1
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="API error: insufficient_quota — billing hard limit reached",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    breaker = base.AuthCircuitBreaker()
    engine = cli_engines.CodexCLIEngine(
        base.BackendConfig(
            backend="codex",
            max_retries=3,
            retry_base_delay_seconds=0.0,
            retry_max_delay_seconds=0.0,
        ),
        circuit_breaker=breaker,
    )

    with pytest.raises(exceptions.BackendQuotaError) as exc_info:
        engine.generate(base.LLMRequest(prompt="test"))
    assert isinstance(exc_info.value, exceptions.RateLimitError)
    assert calls["count"] == 1
    assert breaker.is_tripped("codex") is True
    trip = breaker.get_trip("codex")
    assert trip is not None and trip.kind == "quota"


def test_circuit_breaker_cooldown_expiry():
    breaker = base.AuthCircuitBreaker()
    breaker.trip(
        "agy", kind="quota", reason="short cooldown", cooldown_seconds=0.02
    )
    assert breaker.is_tripped("agy") is True
    time.sleep(0.04)
    assert breaker.is_tripped("agy") is False


def test_agy_empty_0o555_cwd_and_stream_json_over_32kb(monkeypatch):
    captured = {}

    def fake_run(cmd, cwd, env, **kwargs):
        cwd_path = pathlib.Path(cwd)
        captured["cmd"] = cmd
        captured["env"] = env
        captured["stdin"] = kwargs.get("input")
        captured["cwd_mode"] = os.stat(cwd_path).st_mode & 0o777
        captured["cwd_entries"] = list(cwd_path.iterdir())
        ndjson = "\n".join(
            [
                json.dumps({"event": "init"}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "structured_output": {"hypotheses": ["H-1"]},
                            "usage": {"input_tokens": 9000, "output_tokens": 50},
                        },
                    }
                ),
            ]
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=ndjson, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.AgyCLIEngine(
        base.BackendConfig(
            backend="agy",
            model="gemini-3.1-pro-high",
            effort="high",
        )
    )
    large_prompt = "Generate hypotheses.\n" + ("context " * 5000)
    assert (
        len(large_prompt.encode("utf-8"))
        > cli_engines.AGY_STREAM_JSON_THRESHOLD_BYTES
    )

    resp = engine.generate(base.LLMRequest(prompt=large_prompt))
    assert resp.parsed_json == {"hypotheses": ["H-1"]}
    assert resp.usage == {"input_tokens": 9000, "output_tokens": 50}
    assert captured["cwd_mode"] == 0o555
    assert captured["cwd_entries"] == []
    assert captured["env"]["BROWSER"] == "false"
    assert "--input-format" in captured["cmd"]
    assert "stream-json" in captured["cmd"]
    assert "-p" not in captured["cmd"]
    payload = json.loads(captured["stdin"].strip())
    assert payload["event"] == "user"
    assert payload["message"]["role"] == "user"


def test_codex_stderr_tokens_used_parsing_into_response_usage(monkeypatch):
    # Direct parser unit checks across real Codex stderr formats.
    assert cli_engines.parse_codex_stderr_usage("tokens used\n12,345\n") == {
        "total_tokens": 12345
    }
    assert cli_engines.parse_codex_stderr_usage(
        "tokens used: 9,800 (input: 7,500, cached: 1,200, output: 2,300)"
    ) == {
        "total_tokens": 9800,
        "input_tokens": 7500,
        "cached_input_tokens": 1200,
        "output_tokens": 2300,
    }
    assert cli_engines.parse_codex_stderr_usage("no usage info here") == {}

    # End-to-end CodexCLIEngine with --output-last-message and stderr summary.
    def fake_run(cmd, cwd, env, **kwargs):
        assert env["BROWSER"] == "false"
        out_path = pathlib.Path(cmd[cmd.index("--output-last-message") + 1])
        out_path.write_text('{"winner": "H-2"}', encoding="utf-8")
        stderr = "OpenAI Codex v0.x\ntokens used\n4,321\n"
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = cli_engines.CodexCLIEngine(
        base.BackendConfig(backend="codex", model="gpt-5.4")
    )
    resp = engine.generate(base.LLMRequest(prompt="Compare H-1 vs H-2."))
    assert resp.parsed_json == {"winner": "H-2"}
    assert resp.usage["total_tokens"] == 4321

    # Stdout NDJSON usage preserved while stderr fills missing total_tokens.
    def fake_run_with_ndjson(cmd, cwd, env, **kwargs):
        out_path = pathlib.Path(cmd[cmd.index("--output-last-message") + 1])
        out_path.write_text('{"winner": "H-1"}', encoding="utf-8")
        stdout = json.dumps(
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 300, "output_tokens": 120},
            }
        )
        return subprocess.CompletedProcess(
            cmd, 0, stdout=stdout, stderr="tokens used\n420\n"
        )

    monkeypatch.setattr(subprocess, "run", fake_run_with_ndjson)
    resp2 = engine.generate(base.LLMRequest(prompt="Compare again."))
    assert resp2.usage["input_tokens"] == 300
    assert resp2.usage["output_tokens"] == 120
    assert resp2.usage["total_tokens"] == 420


def test_preflight_auth_probe_and_discover_backends(monkeypatch):
    probe_calls: list[tuple[list[str], str | None]] = []

    def fake_which(name: str) -> str | None:
        return {"claude": "/usr/bin/claude", "codex": "/usr/bin/codex"}.get(
            name
        )

    def fake_run(cmd, **kwargs):
        probe_calls.append((cmd, (kwargs.get("env") or {}).get("BROWSER")))
        if "claude" in cmd[0]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="Logged in as researcher@lab.edu", stderr=""
            )
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="Not logged in. Run codex login."
        )

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(subprocess, "run", fake_run)

    breaker = base.AuthCircuitBreaker()
    report = discovery.discover_backends(
        backends=["claude", "codex", "agy"],
        probe_auth=True,
        circuit_breaker=breaker,
    )

    assert report["claude"].available is True
    assert report["claude"].authenticated is True
    assert report["claude"].auth_status == "ok"
    assert report["claude"].family == "anthropic"

    assert report["codex"].available is False
    assert report["codex"].authenticated is False
    assert report["codex"].auth_status == "unauthenticated"
    assert breaker.is_tripped("codex") is True

    assert report["agy"].available is False
    assert report["agy"].auth_status == "missing_executable"

    # Exactly one auth probe per installed CLI, always with BROWSER=false.
    assert len(probe_calls) == 2
    assert all(browser == "false" for _, browser in probe_calls)


def test_ensemble_router_weights_cross_family_failover_and_telemetry():
    specs = [
        base.BackendSpec(
            backend="claude",
            model="sonnet",
            weight=3.0,
            tier="frontier",
            name="claude-sonnet",
        ),
        base.BackendSpec(
            backend="codex",
            model="gpt-5.4",
            weight=1.0,
            tier="frontier",
            name="codex-gpt5",
        ),
        base.BackendSpec(
            backend="agy",
            model="gemini-3-flash",
            weight=2.0,
            tier="fast",
            name="agy-flash",
        ),
    ]

    def _make_mock(name: str, family: str, fail_error: Exception | None = None):
        def _responder(req: base.LLMRequest) -> str:
            if fail_error is not None:
                raise fail_error
            return json.dumps({"backend": name, "prompt": req.prompt})

        return mock_engine.MockLLMEngine(
            backend_config=base.BackendConfig(backend=name, name=name),
            responder=_responder,
            family=family,
        )

    engines = {
        "claude-sonnet": _make_mock("claude-sonnet", "anthropic"),
        "codex-gpt5": _make_mock("codex-gpt5", "openai"),
        "agy-flash": _make_mock("agy-flash", "google"),
    }
    router = ensemble.EnsembleRouter(specs, engines=engines)

    # 1) Weighted round-robin honors 3:1 ratio on frontier tier.
    picks = [router.select(tier="frontier").resolved_name for _ in range(8)]
    assert picks.count("claude-sonnet") == 6
    assert picks.count("codex-gpt5") == 2

    # 2) Cross-family selection strictly excludes the given family.
    for _ in range(6):
        picked = router.pick_cross_family(exclude_family="anthropic")
        assert picked.resolved_family != "anthropic"

    with pytest.raises(exceptions.BackendDiscoveryError):
        router.pick_cross_family(
            exclude_family=("anthropic", "openai", "google"),
            allow_same_family_fallback=False,
        )
    fallback_spec = router.pick_cross_family(
        exclude_family=("anthropic", "openai", "google"),
        allow_same_family_fallback=True,
    )
    assert fallback_spec.resolved_family in {"anthropic", "openai", "google"}

    # 3) Automatic failover when primary trips auth/quota breaker.
    failing_engines = {
        "claude-sonnet": _make_mock(
            "claude-sonnet",
            "anthropic",
            fail_error=exceptions.BackendAuthError(
                "OAuth expired", backend="claude"
            ),
        ),
        "codex-gpt5": _make_mock("codex-gpt5", "openai"),
        "agy-flash": _make_mock("agy-flash", "google"),
    }
    failover_router = ensemble.EnsembleRouter(specs, engines=failing_engines)
    resp = failover_router.generate(
        base.LLMRequest(prompt="Verify sub-assumption 1"),
        spec=specs[0],
    )
    assert resp.parsed_json["backend"] in {"codex-gpt5", "agy-flash"}
    assert resp.metadata["failover_attempts"] == 1
    assert failover_router.circuit_breaker.is_tripped("claude") is True

    # Next call skips tripped claude immediately (call_count stays 1).
    resp2 = failover_router.generate(
        base.LLMRequest(prompt="Verify sub-assumption 2"),
        tier="frontier",
    )
    assert resp2.metadata["routed_backend"] == "codex-gpt5"
    assert failing_engines["claude-sonnet"].call_count == 1

    # 4) Batch execution with per-item cross-family exclusion & telemetry.
    batch = failover_router.generate_batch(
        [
            base.LLMRequest(prompt="Rank A vs B"),
            base.LLMRequest(prompt="Rank C vs D"),
        ],
        exclude_families=["openai", "google"],
        max_workers=2,
    )
    assert batch[0].metadata["routed_family"] == "google"
    assert batch[1].metadata["routed_family"] == "openai"

    snap = failover_router.telemetry_snapshot()
    assert snap["total_failovers"] == 1
    assert snap["by_backend"]["claude-sonnet"]["auth_errors"] == 1
    assert snap["by_family"]["openai"]["successes"] >= 2
    assert "claude" in snap["tripped_backends"]


def test_openai_engine_auth_401_trips_breaker_and_vision_fallback(
    monkeypatch, tmp_path
):
    img = _make_tiny_png(tmp_path / "fig.png")
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            "Unauthorized",
            hdrs=None,
            fp=None,
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    breaker = base.AuthCircuitBreaker()
    engine = openai_engine.OpenAICompatibleEngine(
        base.BackendConfig(
            backend="openai",
            api_base="http://localhost:8000/v1",
            model="gpt-4o-mini",
            max_retries=2,
            retry_base_delay_seconds=0.0,
            retry_max_delay_seconds=0.0,
        ),
        circuit_breaker=breaker,
    )
    with pytest.raises(exceptions.BackendAuthError):
        engine.generate(base.LLMRequest(prompt="hello"))
    assert calls["n"] == 1
    assert breaker.is_tripped("openai") is True

    # Vision fallback returns host_vision without network call.
    text_only = openai_engine.OpenAICompatibleEngine(
        base.BackendConfig(backend="openai", model="Qwen/Qwen2.5-Coder-32B")
    )
    vis_resp = text_only.generate(
        base.LLMRequest(prompt="Read figure", image_paths=(img,))
    )
    assert vis_resp.needs_host_vision is True


def test_deep_review_shim_exception_compatibility(monkeypatch):
    mcp_dir = (
        pathlib.Path(__file__).resolve().parents[3]
        / "harness"
        / "deep-review"
        / "mcp"
    )
    if str(mcp_dir) not in sys.path:
        sys.path.insert(0, str(mcp_dir))

    from deep_review_engine import exceptions as dr_exceptions
    from deep_review_engine import llm as dr_llm

    with pytest.raises(dr_exceptions.ConfigError):
        dr_llm.create_engine({"backend": "does_not_exist"})

    def _boom(_req: base.LLMRequest) -> str:
        raise exceptions.BackendQuotaError("429 quota", backend="mock")

    bad_engine = mock_engine.MockLLMEngine(responder=_boom)
    with pytest.raises(dr_exceptions.DeepReviewError) as exc_info:
        dr_llm.run_parallel_requests(
            [(bad_engine, base.LLMRequest(prompt="go"))],
            max_workers=1,
        )
    assert isinstance(exc_info.value, dr_exceptions.RateLimitError)
    assert isinstance(exc_info.value, dr_exceptions.LLMBackendError)
    assert isinstance(exc_info.value, exceptions.BackendQuotaError)
