# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Thread-safe deterministic offline mock LLM backend for tests and dry runs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import json
import threading
import time

from deep_review_engine.llm import base

MockResponder = Callable[[base.LLMRequest], str]


class MockLLMEngine(base.LLMEngine):
    """Deterministic, thread-safe offline mock backend for tests and CI.

    Cycles through scripted string responses (or invokes a custom responder
    callable) while recording every received :class:`base.LLMRequest` under a
    lock so concurrent ``ThreadPoolExecutor`` tests can assert exact inputs.
    """

    def __init__(
        self,
        backend_config: base.BackendConfig | None = None,
        responses: Sequence[str] | None = None,
        responder: MockResponder | None = None,
        supports_vision: bool | None = None,
    ) -> None:
        """Initializes the mock LLM engine.

        Args:
          backend_config: Optional backend config providing name/model/mocks.
          responses: Optional explicit sequence of scripted response strings.
          responder: Optional callable ``(LLMRequest) -> str``.
          supports_vision: Optional explicit vision flag (defaults to True).
        """
        self._config = (
            backend_config
            if backend_config is not None
            else base.BackendConfig(backend="mock", name="mock")
        )
        raw_responses = (
            tuple(responses)
            if responses is not None
            else self._config.mock_responses
        )
        self._responses: tuple[str, ...] = raw_responses or (
            json.dumps({"ok": True, "findings": []}),
        )
        self._responder = responder
        if supports_vision is not None:
            self._supports_vision = supports_vision
        elif self._config.supports_vision is not None:
            self._supports_vision = self._config.supports_vision
        else:
            self._supports_vision = True
        self._lock = threading.Lock()
        self._call_count = 0
        self._history: list[base.LLMRequest] = []

    @property
    def name(self) -> str:
        """The mock engine identifier."""
        return self._config.name or "mock"

    @property
    def supports_vision(self) -> bool:
        """Whether this mock engine simulates multimodal image support."""
        return self._supports_vision

    @property
    def history(self) -> list[base.LLMRequest]:
        """Thread-safe snapshot of all received requests."""
        with self._lock:
            return list(self._history)

    @property
    def call_count(self) -> int:
        """Total number of ``generate()`` calls served so far."""
        with self._lock:
            return self._call_count

    def generate(self, request: base.LLMRequest) -> base.LLMResponse:
        """Returns the next scripted response or ``needs_host_vision`` signal.

        Args:
          request: Immutable LLM request.

        Returns:
          Deterministic :class:`base.LLMResponse`.
        """
        start_time = time.monotonic()
        with self._lock:
            idx = self._call_count
            self._call_count += 1
            self._history.append(request)

        if request.image_paths and not self._supports_vision:
            return base.LLMResponse(
                text="",
                parsed_json=None,
                model=request.model or self._config.model or "mock-model",
                backend=self.name,
                envelope_format="host_vision",
                usage={"input_tokens": 0, "output_tokens": 0},
                metadata={
                    "call_index": idx,
                    "image_paths": [str(path) for path in request.image_paths],
                },
                needs_host_vision=True,
                latency_seconds=time.monotonic() - start_time,
            )

        if self._responder is not None:
            text = self._responder(request)
        else:
            text = self._responses[idx % len(self._responses)]

        return base.LLMResponse(
            text=text,
            parsed_json=base.try_parse_json(text),
            model=request.model or self._config.model or "mock-model",
            backend=self.name,
            envelope_format="mock",
            usage={
                "input_tokens": len(request.prompt.split()),
                "output_tokens": len(text.split()),
            },
            metadata={
                "call_index": idx,
                "request_metadata": dict(request.metadata),
            },
            needs_host_vision=False,
            latency_seconds=time.monotonic() - start_time,
        )
