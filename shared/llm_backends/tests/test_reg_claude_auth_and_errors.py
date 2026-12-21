"""Regression tests for Claude auth-expiry probing and CLI error handling."""

from __future__ import annotations

import json
import subprocess

import pytest

from shared.llm_backends import base
from shared.llm_backends import cli_engines
from shared.llm_backends import discovery
from shared.llm_backends import exceptions


def test_claude_auth_probe_detects_expired_login_timestamp(monkeypatch):
    monkeypatch.setattr(
        discovery.shutil,
        "which",
        lambda name: "/usr/local/bin/claude" if name == "claude" else None,
    )
    expired_payload = json.dumps(
        {
            "loggedIn": True,
            "authMethod": "claude.ai",
            "loginExpiresAt": "2020-01-01T00:00:00Z",
        }
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=expired_payload, stderr=""
        ),
    )
    breaker = base.AuthCircuitBreaker()
    auth_ok, status, msg = discovery.probe_backend_auth(
        "claude", circuit_breaker=breaker
    )
    assert auth_ok is False
    assert status == "unauthenticated"
    assert "expired" in msg.lower()
    assert "claude auth login" in msg.lower()
    assert breaker.is_tripped("claude") is True


def test_claude_auth_probe_accepts_valid_future_login(monkeypatch):
    monkeypatch.setattr(
        discovery.shutil,
        "which",
        lambda name: "/usr/local/bin/claude" if name == "claude" else None,
    )
    valid_payload = json.dumps(
        {
            "loggedIn": True,
            "authMethod": "claude.ai",
            "loginExpiresAt": "2099-01-01T00:00:00Z",
        }
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=valid_payload, stderr=""
        ),
    )
    auth_ok, status, msg = discovery.probe_backend_auth("claude")
    assert auth_ok is True
    assert status == "ok"
    assert "claude.ai" in msg


def test_claude_nonzero_exit_extracts_result_past_600_bytes(monkeypatch):
    # Mimics Claude CLI JSON envelope where telemetry exceeds 600 chars before
    # the "result" error string.
    payload = {
        "duration_api_ms": 0,
        "usage": {"padding": "x" * 750},
        "terminal_reason": "api_error",
        "is_error": True,
        "result": (
            "Failed to authenticate: this login reached its time limit and "
            "cannot be renewed. Run `claude auth login` to sign in again."
        ),
    }
    raw_json = json.dumps(payload)
    assert raw_json.index("Failed to authenticate") > 600

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(
            cmd, 1, stdout=raw_json, stderr=""
        ),
    )
    engine = cli_engines.ClaudeCLIEngine(
        base.BackendConfig(
            backend="claude",
            model="sonnet",
            max_retries=0,
        )
    )
    with pytest.raises(exceptions.BackendAuthError) as exc_info:
        engine.generate(base.LLMRequest(prompt="Reply OK"))
    assert "Failed to authenticate" in str(exc_info.value)
    assert "claude auth login" in str(exc_info.value)


def test_cli_engines_omit_model_flag_for_default_alias(monkeypatch):
    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"result": "OK", "status": "SUCCESS"}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    for engine_cls, backend in (
        (cli_engines.ClaudeCLIEngine, "claude"),
        (cli_engines.AgyCLIEngine, "agy"),
        (cli_engines.CodexCLIEngine, "codex"),
    ):
        eng = engine_cls(
            base.BackendConfig(backend=backend, model="default", max_retries=0)
        )
        eng.generate(base.LLMRequest(prompt="Reply OK"))

    assert len(captured) == 3
    for cmd in captured:
        assert "--model" not in cmd


def test_agy_auth_probe_uses_usage_subcommand(monkeypatch):
    seen_cmds: list[list[str]] = []
    monkeypatch.setattr(
        discovery.shutil,
        "which",
        lambda name: "/usr/local/bin/agy" if name == "agy" else None,
    )

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout="Gemini Models\tWeekly Limit Remaining\t99%\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    auth_ok, status, _ = discovery.probe_backend_auth("agy")
    assert auth_ok is True
    assert status == "ok"
    assert seen_cmds == [["/usr/local/bin/agy", "usage"]]
