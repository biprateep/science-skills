# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Thread-safe stdlib HTTP client for OpenAI-compatible LLM endpoints."""

from __future__ import annotations

import base64
from collections.abc import Mapping
import json
import logging
import mimetypes
import os
import pathlib
import random
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from shared.llm_backends import base
from shared.llm_backends import discovery
from shared.llm_backends import exceptions

_LOGGER = logging.getLogger(__name__)
_DEFAULT_API_BASE = "http://localhost:8000/v1"


def _build_endpoint_url(api_base: str | None) -> str:
    """Normalizes an OpenAI-compatible base URL to ``/chat/completions``."""
    base_url = (api_base or _DEFAULT_API_BASE).strip().rstrip("/")
    if not base_url:
        base_url = _DEFAULT_API_BASE
    if base_url.endswith("/chat/completions"):
        return base_url
    return f"{base_url}/chat/completions"


def _encode_image_data_url(image_path: pathlib.Path) -> str:
    """Encodes a local image file as a base64 ``data:`` URL."""
    resolved = pathlib.Path(image_path).expanduser()
    if not resolved.is_file():
        raise exceptions.BackendExecutionError(
            f"Image file not found for multimodal request: {resolved}",
            backend="openai",
        )
    mime_type, _ = mimetypes.guess_type(str(resolved))
    effective_mime = mime_type or "image/png"
    encoded = base64.b64encode(resolved.read_bytes()).decode("ascii")
    return f"data:{effective_mime};base64,{encoded}"


def _build_user_content(request: base.LLMRequest) -> str | list[dict[str, Any]]:
    """Builds plain string or multimodal content parts for chat completions."""
    if not request.image_paths:
        return request.prompt
    parts: list[dict[str, Any]] = [{"type": "text", "text": request.prompt}]
    for img_path in request.image_paths:
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": _encode_image_data_url(img_path)},
            }
        )
    return parts


def _extract_choice_text(response_body: Mapping[str, Any]) -> str:
    """Extracts assistant text from an OpenAI chat completions response."""
    choices = response_body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise exceptions.BackendExecutionError(
            "OpenAI-compatible response missing non-empty 'choices' field",
            backend="openai",
        )
    first = choices[0]
    if not isinstance(first, Mapping):
        raise exceptions.BackendExecutionError(
            "OpenAI-compatible response 'choices[0]' is not an object",
            backend="openai",
        )
    message = first.get("message")
    if isinstance(message, Mapping):
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                item["text"]
                for item in content
                if isinstance(item, Mapping)
                and isinstance(item.get("text"), str)
            ]
            if parts:
                return "\n".join(parts)
    text = first.get("text")
    if isinstance(text, str):
        return text
    raise exceptions.BackendExecutionError(
        "OpenAI-compatible response choice contained no text content",
        backend="openai",
    )


class OpenAICompatibleEngine(base.LLMEngine):
    """Thread-safe HTTP backend for OpenAI-compatible endpoints.

    Supports vLLM, Ollama, llama.cpp server, or hosted OpenAI-compatible APIs
    using only Python's standard library, including strict ``json_schema``
    outputs, base64 ``image_url`` multimodal requests, and circuit breaking.
    """

    def __init__(
        self,
        backend_config: base.BackendConfig,
        seed: int = 42,
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
    ) -> None:
        """Initializes the OpenAI-compatible HTTP engine.

        Args:
          backend_config: Immutable backend configuration.
          seed: Base seed used to derive thread-local retry jitter RNGs.
          circuit_breaker: Optional batch-shared auth/quota circuit breaker.
        """
        self._config = backend_config
        self._endpoint = _build_endpoint_url(backend_config.api_base)
        self._seed = seed
        self._circuit_breaker = circuit_breaker
        self._thread_local = threading.local()
        self._rate_limit_lock = threading.Lock()
        self._cooldown_until: float = 0.0

    @property
    def name(self) -> str:
        """The human-readable engine identifier."""
        if self._config.name:
            return self._config.name
        if self._config.model:
            return f"{self._config.backend}:{self._config.model}"
        return self._config.backend

    @property
    def backend_type(self) -> str:
        """The canonical backend identifier."""
        return self._config.backend.strip().lower()

    @property
    def model_id(self) -> str:
        """The configured default model identifier."""
        return self._config.model or ""

    @property
    def endpoint(self) -> str:
        """The resolved ``/chat/completions`` URL."""
        return self._endpoint

    @property
    def supports_vision(self) -> bool:
        """Whether this endpoint/model accepts multimodal ``image_url`` data."""
        if self._config.supports_vision is not None:
            return self._config.supports_vision
        return discovery.infer_supports_vision(
            "openai",
            self._config.model or "",
        )

    def _get_thread_rng(self) -> random.Random:
        """Returns a deterministic thread-local RNG for retry jitter."""
        rng = getattr(self._thread_local, "rng", None)
        if rng is None:
            tid = threading.get_ident()
            rng = random.Random(self._seed ^ (tid & 0xFFFFFFFF))
            self._thread_local.rng = rng
        return rng

    def _wait_for_cooldown(self) -> None:
        """Sleeps if another thread recently recorded a shared rate-limit."""
        with self._rate_limit_lock:
            remaining = self._cooldown_until - time.monotonic()
        if remaining > 0.0:
            time.sleep(remaining)

    def _sleep_before_retry(
        self,
        attempt: int,
        reason: str,
        *,
        is_rate_limit: bool = False,
    ) -> None:
        """Logs a retry warning, updates shared cooldown, and sleeps."""
        delay = base.compute_backoff_delay(
            attempt=attempt,
            base_delay_seconds=self._config.retry_base_delay_seconds,
            max_delay_seconds=self._config.retry_max_delay_seconds,
            rng=self._get_thread_rng(),
        )
        if is_rate_limit and delay > 0.0:
            with self._rate_limit_lock:
                self._cooldown_until = max(
                    self._cooldown_until,
                    time.monotonic() + delay,
                )
        _LOGGER.warning(
            "OpenAI engine %s retry %d/%d after %.2fs (%s)",
            self.name,
            attempt + 1,
            self._config.max_retries,
            delay,
            reason,
        )
        if delay > 0.0:
            time.sleep(delay)

    def _build_http_request(
        self,
        request: base.LLMRequest,
    ) -> urllib.request.Request:
        """Constructs an HTTP POST request for ``/chat/completions``."""
        system_prompt = (
            request.system_prompt
            or self._config.system_prompt
            or base.DEFAULT_SYSTEM_PROMPT
        )
        model_id = request.model or self._config.model or "default"
        body: dict[str, Any] = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": _build_user_content(request)},
            ],
        }
        if request.json_schema is not None:
            strict_schema = base.normalize_openai_strict_schema(
                request.json_schema
            )
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_response",
                    "strict": True,
                    "schema": strict_schema,
                },
            }
        headers = {"Content-Type": "application/json"}
        api_key = os.environ.get(self._config.api_key_env, "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return urllib.request.Request(
            self._endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )

    def _trip_breaker(self, kind: str, reason: str) -> None:
        """Trips the attached circuit breaker if present."""
        if self._circuit_breaker is not None:
            self._circuit_breaker.trip(
                self.backend_type, kind=kind, reason=reason
            )

    def _handle_http_error(
        self,
        error: urllib.error.HTTPError,
        attempt: int,
    ) -> None:
        """Retries on HTTP 429/5xx or raises a typed backend error."""
        try:
            body_text = error.read().decode("utf-8", errors="replace")[:500]
        except OSError:
            body_text = str(error.reason)

        message = (
            f"OpenAI-compatible endpoint {self._endpoint!r} returned "
            f"HTTP {error.code}: {body_text}"
        )
        if error.code in {401, 403} or base.is_auth_error_message(body_text):
            self._trip_breaker("auth", message)
            raise exceptions.BackendAuthError(
                message, backend=self.name
            ) from error
        if base.is_hard_quota_message(body_text):
            self._trip_breaker("quota", message)
            raise exceptions.BackendQuotaError(
                message, backend=self.name
            ) from error

        is_rate_limited = error.code == 429 or base.is_rate_limit_message(
            body_text
        )
        is_server_error = 500 <= error.code < 600
        if (
            is_rate_limited or is_server_error
        ) and attempt < self._config.max_retries:
            self._sleep_before_retry(
                attempt,
                f"HTTP {error.code}",
                is_rate_limit=is_rate_limited,
            )
            return

        if is_rate_limited:
            self._trip_breaker("quota", message)
            raise exceptions.BackendQuotaError(
                message, backend=self.name
            ) from error
        raise exceptions.BackendExecutionError(
            message, backend=self.name
        ) from error

    def _send_once(
        self,
        http_request: urllib.request.Request,
        timeout_seconds: int,
        attempt: int,
    ) -> Mapping[str, Any] | None:
        """Executes one HTTP request attempt; returns None when retrying."""
        if self._circuit_breaker is not None:
            self._circuit_breaker.check(self.backend_type)
        self._wait_for_cooldown()
        try:
            with urllib.request.urlopen(
                http_request, timeout=timeout_seconds
            ) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            self._handle_http_error(error, attempt)
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            if attempt < self._config.max_retries:
                self._sleep_before_retry(attempt, str(error))
                return None
            raise exceptions.BackendExecutionError(
                f"Failed to reach OpenAI-compatible endpoint "
                f"{self._endpoint!r}: {error}",
                backend=self.name,
                retriable=True,
            ) from error

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as error:
            raise exceptions.BackendExecutionError(
                f"Invalid JSON from endpoint {self._endpoint!r}: {error}",
                backend=self.name,
            ) from error
        if not isinstance(parsed, dict):
            raise exceptions.BackendExecutionError(
                f"Expected JSON object from endpoint {self._endpoint!r}",
                backend=self.name,
            )
        return parsed

    def _build_response(
        self,
        parsed: Mapping[str, Any],
        request: base.LLMRequest,
        attempt: int,
        start_time: float,
    ) -> base.LLMResponse:
        """Normalizes a decoded OpenAI response mapping into ``LLMResponse``."""
        text = _extract_choice_text(parsed)
        usage = (
            dict(parsed["usage"])
            if isinstance(parsed.get("usage"), Mapping)
            else {}
        )
        metadata: dict[str, Any] = {
            "endpoint": self._endpoint,
            "attempts": attempt + 1,
        }
        if request.metadata:
            metadata["request_metadata"] = dict(request.metadata)
        model_id = str(
            parsed.get("model") or request.model or self._config.model or ""
        )
        return base.LLMResponse(
            text=text,
            parsed_json=base.try_parse_json(text),
            model=model_id,
            backend=self.name,
            envelope_format="openai_chat",
            usage=usage,
            metadata=metadata,
            needs_host_vision=False,
            latency_seconds=time.monotonic() - start_time,
        )

    def generate(self, request: base.LLMRequest) -> base.LLMResponse:
        """Sends a chat completion request and returns a normalized response."""
        if request.image_paths and not self.supports_vision:
            return base.LLMResponse(
                text="",
                parsed_json=None,
                model=request.model or self._config.model or "",
                backend=self.name,
                envelope_format="host_vision",
                usage={},
                metadata={
                    "reason": "backend does not support multimodal images",
                    "image_paths": [str(path) for path in request.image_paths],
                },
                needs_host_vision=True,
                latency_seconds=0.0,
            )
        if self._circuit_breaker is not None:
            self._circuit_breaker.check(self.backend_type)

        http_request = self._build_http_request(request)
        timeout = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else self._config.timeout_seconds
        )
        start_time = time.monotonic()

        for attempt in range(self._config.max_retries + 1):
            parsed = self._send_once(http_request, timeout, attempt)
            if parsed is not None:
                return self._build_response(
                    parsed, request, attempt, start_time
                )

        raise exceptions.BackendExecutionError(
            f"OpenAI engine {self.name!r} exhausted all retries",
            backend=self.name,
            retriable=True,
        )
