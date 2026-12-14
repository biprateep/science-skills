# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Multi-backend ensemble router with cross-family selection and failover."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
import concurrent.futures
import dataclasses
import random
import threading
from typing import Any

from shared.llm_backends import base
from shared.llm_backends import exceptions
from shared.llm_backends import registry


@dataclasses.dataclass
class _TelemetryCounters:
    """Mutable internal counters protected by ``EnsembleRouter._lock``."""

    calls: int = 0
    successes: int = 0
    failures: int = 0
    auth_errors: int = 0
    quota_errors: int = 0
    failovers: int = 0
    total_latency_seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Returns a JSON-safe snapshot of these counters."""
        return {
            "calls": self.calls,
            "successes": self.successes,
            "failures": self.failures,
            "auth_errors": self.auth_errors,
            "quota_errors": self.quota_errors,
            "failovers": self.failovers,
            "total_latency_seconds": round(self.total_latency_seconds, 6),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
        }


def _normalize_family_set(
    families: str | Collection[str] | None,
) -> set[str]:
    """Normalizes an optional single family or collection into lowercase set."""
    if families is None:
        return set()
    if isinstance(families, str):
        norm = families.strip().lower()
        return {norm} if norm else set()
    return {
        item.strip().lower()
        for item in families
        if isinstance(item, str) and item.strip()
    }


def _extract_token_counts(usage: Mapping[str, Any]) -> tuple[int, int, int]:
    """Extracts normalized ``(input, output, total)`` integers from usage."""
    in_tok = int(
        usage.get("input_tokens") or usage.get("prompt_tokens") or 0
    )
    out_tok = int(
        usage.get("output_tokens") or usage.get("completion_tokens") or 0
    )
    total_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    return in_tok, out_tok, total_tok


class EnsembleRouter:
    """Thread-safe multi-backend pool with cross-family routing and failover.

    Coordinates weighted dispatch across heterogeneous CLI/HTTP backends,
    enforces cross-family selection via :meth:`pick_cross_family`, shares a
    single :class:`base.AuthCircuitBreaker` so tripped backends fail over
    immediately to remaining healthy members, and records per-backend and
    per-family call telemetry.
    """

    def __init__(
        self,
        specs: Sequence[base.BackendSpec | Mapping[str, Any]],
        *,
        circuit_breaker: base.AuthCircuitBreaker | None = None,
        engines: Mapping[str, base.LLMEngine] | None = None,
        seed: int = 42,
    ) -> None:
        """Initializes the ensemble router.

        Args:
          specs: Non-empty sequence of :class:`base.BackendSpec` or mappings.
          circuit_breaker: Optional shared circuit breaker; created if omitted.
          engines: Optional pre-built engines keyed by ``spec.resolved_name``
            (or ``spec.backend``), useful for offline mock injection.
          seed: Deterministic seed for engines and weighted-random selection.

        Raises:
          exceptions.BackendConfigError: If ``specs`` is empty or invalid.
        """
        if not specs:
            raise exceptions.BackendConfigError(
                "EnsembleRouter requires at least one BackendSpec."
            )
        parsed_specs: list[base.BackendSpec] = []
        for raw in specs:
            if isinstance(raw, base.BackendSpec):
                if raw.weight <= 0.0:
                    raise exceptions.BackendConfigError(
                        f"BackendSpec weight must be positive: {raw.weight=}"
                    )
                parsed_specs.append(raw)
            else:
                parsed_specs.append(base.BackendSpec.from_mapping(raw))

        self._specs: tuple[base.BackendSpec, ...] = tuple(parsed_specs)
        self._circuit_breaker = (
            circuit_breaker
            if circuit_breaker is not None
            else base.AuthCircuitBreaker()
        )
        self._seed = seed
        self._lock = threading.Lock()
        self._rng = random.Random(seed)
        self._engines: dict[str, base.LLMEngine] = (
            dict(engines) if engines is not None else {}
        )
        self._current_weights: dict[str, float] = {
            spec.resolved_name: 0.0 for spec in self._specs
        }
        self._backend_telemetry: dict[str, _TelemetryCounters] = {}
        self._family_telemetry: dict[str, _TelemetryCounters] = {}
        self._total_failovers = 0

    @property
    def specs(self) -> tuple[base.BackendSpec, ...]:
        """The immutable tuple of configured backend specifications."""
        return self._specs

    @property
    def circuit_breaker(self) -> base.AuthCircuitBreaker:
        """The shared auth/quota circuit breaker for this pool."""
        return self._circuit_breaker

    def _is_healthy(self, spec: base.BackendSpec) -> bool:
        """Returns True if neither ``spec.backend`` nor its name is tripped."""
        return not (
            self._circuit_breaker.is_tripped(spec.backend)
            or self._circuit_breaker.is_tripped(spec.resolved_name)
        )

    def _supports_vision(self, spec: base.BackendSpec) -> bool:
        """Returns whether ``spec`` supports multimodal image requests."""
        if spec.supports_vision is not None:
            return spec.supports_vision
        engine = self.get_engine(spec)
        return engine.supports_vision

    def healthy_specs(
        self,
        *,
        tier: str | None = None,
        require_vision: bool = False,
    ) -> list[base.BackendSpec]:
        """Returns all currently healthy specs matching optional filters."""
        norm_tier = tier.strip().lower() if tier else None
        healthy: list[base.BackendSpec] = []
        for spec in self._specs:
            if not self._is_healthy(spec):
                continue
            if norm_tier is not None and spec.tier.lower() != norm_tier:
                continue
            if require_vision and not self._supports_vision(spec):
                continue
            healthy.append(spec)
        return healthy

    def available_families(self, *, include_tripped: bool = False) -> list[str]:
        """Returns sorted canonical model families represented in this pool."""
        families: set[str] = set()
        for spec in self._specs:
            if not include_tripped and not self._is_healthy(spec):
                continue
            families.add(spec.resolved_family)
        return sorted(families)

    def get_engine(self, spec: base.BackendSpec) -> base.LLMEngine:
        """Returns or lazily instantiates the ``LLMEngine`` for ``spec``."""
        key = spec.resolved_name
        with self._lock:
            existing = self._engines.get(key)
            if existing is not None:
                return existing
            by_backend = self._engines.get(spec.backend)
            if by_backend is not None and key == spec.backend:
                return by_backend
            engine = registry.create_engine(
                spec.to_backend_config(),
                seed=self._seed,
                circuit_breaker=self._circuit_breaker,
            )
            self._engines[key] = engine
            return engine

    def _filter_candidates(
        self,
        *,
        tier: str | None,
        exclude_families: Collection[str],
        exclude_backends: Collection[str],
        require_vision: bool,
        strict_tier: bool,
    ) -> list[base.BackendSpec]:
        """Filters healthy specs by exclusions, vision, and optional tier."""
        excluded_fams = _normalize_family_set(exclude_families)
        excluded_names = {
            item.strip().lower() for item in exclude_backends if item.strip()
        }
        base_pool: list[base.BackendSpec] = []
        for spec in self._specs:
            if not self._is_healthy(spec):
                continue
            if spec.resolved_family in excluded_fams:
                continue
            if (
                spec.resolved_name.lower() in excluded_names
                or spec.backend.lower() in excluded_names
            ):
                continue
            if require_vision and not self._supports_vision(spec):
                continue
            base_pool.append(spec)

        if not tier:
            return base_pool
        norm_tier = tier.strip().lower()
        tiered = [s for s in base_pool if s.tier.lower() == norm_tier]
        if tiered or strict_tier:
            return tiered
        return base_pool

    def _pick_weighted(
        self,
        candidates: Sequence[base.BackendSpec],
        strategy: str,
    ) -> base.BackendSpec:
        """Selects one candidate using smooth WRR or seeded weighted random."""
        if len(candidates) == 1:
            return candidates[0]
        with self._lock:
            if strategy == "weighted_random":
                weights = [spec.weight for spec in candidates]
                picked = self._rng.choices(
                    list(candidates), weights=weights, k=1
                )
                return picked[0]
            total_weight = sum(spec.weight for spec in candidates)
            best_spec = candidates[0]
            best_score = float("-inf")
            for spec in candidates:
                key = spec.resolved_name
                score = self._current_weights.get(key, 0.0) + spec.weight
                self._current_weights[key] = score
                if score > best_score:
                    best_score = score
                    best_spec = spec
            self._current_weights[best_spec.resolved_name] -= total_weight
            return best_spec

    def select(
        self,
        *,
        tier: str | None = None,
        exclude_families: Collection[str] = (),
        exclude_backends: Collection[str] = (),
        require_vision: bool = False,
        strict_tier: bool = False,
        strategy: str = "weighted_round_robin",
    ) -> base.BackendSpec:
        """Selects one healthy backend spec honoring weights and filters.

        Raises:
          exceptions.BackendDiscoveryError: If no healthy spec matches.
        """
        candidates = self._filter_candidates(
            tier=tier,
            exclude_families=exclude_families,
            exclude_backends=exclude_backends,
            require_vision=require_vision,
            strict_tier=strict_tier,
        )
        if not candidates:
            raise exceptions.BackendDiscoveryError(
                "No healthy backend available matching routing constraints.",
                details={
                    "tier": tier,
                    "exclude_families": sorted(
                        _normalize_family_set(exclude_families)
                    ),
                    "exclude_backends": sorted(exclude_backends),
                    "available_families": self.available_families(),
                },
            )
        return self._pick_weighted(candidates, strategy)

    def pick_cross_family(
        self,
        exclude_family: str | Collection[str] | None = None,
        *,
        tier: str | None = None,
        require_vision: bool = False,
        allow_same_family_fallback: bool = False,
    ) -> base.BackendSpec:
        """Selects a healthy backend from a different canonical model family.

        Args:
          exclude_family: Canonical family (or collection of families) to avoid.
          tier: Optional compute tier preference.
          require_vision: Whether multimodal image support is required.
          allow_same_family_fallback: When True, falls back to same-family
            healthy backends if no cross-family backend is healthy.

        Returns:
          Selected :class:`base.BackendSpec`.

        Raises:
          exceptions.BackendDiscoveryError: If no eligible backend exists.
        """
        excluded = _normalize_family_set(exclude_family)
        try:
            return self.select(
                tier=tier,
                exclude_families=excluded,
                require_vision=require_vision,
            )
        except exceptions.BackendDiscoveryError:
            if not allow_same_family_fallback:
                raise
            return self.select(tier=tier, require_vision=require_vision)

    def _record_success(
        self,
        spec: base.BackendSpec,
        response: base.LLMResponse,
    ) -> None:
        """Updates thread-safe telemetry counters after a successful call."""
        in_tok, out_tok, total_tok = _extract_token_counts(response.usage)
        with self._lock:
            for store, key in (
                (self._backend_telemetry, spec.resolved_name),
                (self._family_telemetry, spec.resolved_family),
            ):
                bucket = store.setdefault(key, _TelemetryCounters())
                bucket.calls += 1
                bucket.successes += 1
                bucket.total_latency_seconds += response.latency_seconds
                bucket.input_tokens += in_tok
                bucket.output_tokens += out_tok
                bucket.total_tokens += total_tok

    def _record_failure(
        self,
        spec: base.BackendSpec,
        error: Exception,
        *,
        did_failover: bool,
    ) -> None:
        """Updates thread-safe telemetry counters after a failed call."""
        is_auth = isinstance(error, exceptions.BackendAuthError)
        is_quota = isinstance(error, exceptions.BackendQuotaError)
        with self._lock:
            if did_failover:
                self._total_failovers += 1
            for store, key in (
                (self._backend_telemetry, spec.resolved_name),
                (self._family_telemetry, spec.resolved_family),
            ):
                bucket = store.setdefault(key, _TelemetryCounters())
                bucket.calls += 1
                bucket.failures += 1
                if is_auth:
                    bucket.auth_errors += 1
                if is_quota:
                    bucket.quota_errors += 1
                if did_failover:
                    bucket.failovers += 1

    def _select_next_spec(
        self,
        *,
        initial_spec: base.BackendSpec | None,
        attempt: int,
        tried_names: set[str],
        tier: str | None,
        exclude_family: str | Collection[str] | None,
        allow_same_family_fallback: bool,
        require_vision: bool,
    ) -> base.BackendSpec:
        """Chooses the next healthy candidate spec for ``generate()``."""
        if attempt == 0 and initial_spec is not None:
            if self._is_healthy(initial_spec):
                return initial_spec
            tried_names.add(initial_spec.resolved_name)

        excluded_fams = _normalize_family_set(exclude_family)
        try:
            return self.select(
                tier=tier,
                exclude_families=excluded_fams,
                exclude_backends=tried_names,
                require_vision=require_vision,
            )
        except exceptions.BackendDiscoveryError:
            if not allow_same_family_fallback or not excluded_fams:
                raise
            return self.select(
                tier=tier,
                exclude_backends=tried_names,
                require_vision=require_vision,
            )

    def _decorate_response(
        self,
        response: base.LLMResponse,
        spec: base.BackendSpec,
        failovers: int,
    ) -> base.LLMResponse:
        """Annotates response metadata with routing and failover telemetry."""
        merged_meta = dict(response.metadata)
        merged_meta["routed_backend"] = spec.resolved_name
        merged_meta["routed_family"] = spec.resolved_family
        merged_meta["routed_tier"] = spec.tier
        merged_meta["failover_attempts"] = failovers
        return dataclasses.replace(response, metadata=merged_meta)

    def generate(
        self,
        request: base.LLMRequest,
        *,
        spec: base.BackendSpec | None = None,
        tier: str | None = None,
        exclude_family: str | Collection[str] | None = None,
        allow_same_family_fallback: bool = False,
        require_vision: bool = False,
        max_failovers: int | None = None,
    ) -> base.LLMResponse:
        """Routes ``request`` to a healthy backend with automatic failover.

        When a backend raises :class:`exceptions.BackendAuthError` or
        :class:`exceptions.BackendQuotaError`, the router trips the shared
        circuit breaker and automatically fails over to the next remaining
        healthy backend.
        """
        failover_limit = (
            len(self._specs) if max_failovers is None else max(0, max_failovers)
        )
        tried_names: set[str] = set()
        last_error: Exception | None = None
        failovers = 0

        for attempt in range(failover_limit + 1):
            try:
                chosen = self._select_next_spec(
                    initial_spec=spec,
                    attempt=attempt,
                    tried_names=tried_names,
                    tier=tier,
                    exclude_family=exclude_family,
                    allow_same_family_fallback=allow_same_family_fallback,
                    require_vision=require_vision,
                )
            except exceptions.BackendDiscoveryError:
                if last_error is not None:
                    raise last_error
                raise

            tried_names.add(chosen.resolved_name)
            engine = self.get_engine(chosen)
            try:
                response = engine.generate(request)
            except (
                exceptions.BackendAuthError,
                exceptions.BackendQuotaError,
            ) as error:
                kind = (
                    "auth"
                    if isinstance(error, exceptions.BackendAuthError)
                    else "quota"
                )
                self._circuit_breaker.trip(
                    chosen.backend, kind=kind, reason=str(error)
                )
                self._circuit_breaker.trip(
                    chosen.resolved_name, kind=kind, reason=str(error)
                )
                can_retry = attempt < failover_limit
                self._record_failure(chosen, error, did_failover=can_retry)
                last_error = error
                failovers += 1
                if not can_retry:
                    raise
                continue
            except Exception as error:
                self._record_failure(chosen, error, did_failover=False)
                raise

            self._record_success(chosen, response)
            return self._decorate_response(response, chosen, failovers)

        if last_error is not None:
            raise last_error
        raise exceptions.BackendDiscoveryError(
            "EnsembleRouter exhausted failover attempts."
        )

    def generate_batch(
        self,
        requests: Sequence[base.LLMRequest],
        *,
        tier: str | None = None,
        exclude_families: Sequence[str | Collection[str] | None] | None = None,
        max_workers: int = 4,
        allow_same_family_fallback: bool = False,
    ) -> list[base.LLMResponse]:
        """Dispatches a batch of requests concurrently with shared failover."""
        if not requests:
            return []
        if exclude_families is not None and len(exclude_families) != len(
            requests
        ):
            raise exceptions.BackendConfigError(
                "exclude_families length must match requests length."
            )
        workers = max(1, min(int(max_workers), len(requests)))

        def _call(idx: int) -> base.LLMResponse:
            excl = (
                exclude_families[idx] if exclude_families is not None else None
            )
            return self.generate(
                requests[idx],
                tier=tier,
                exclude_family=excl,
                allow_same_family_fallback=allow_same_family_fallback,
            )

        if workers == 1:
            return [_call(idx) for idx in range(len(requests))]
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers
        ) as executor:
            futures = [
                executor.submit(_call, idx) for idx in range(len(requests))
            ]
            return [future.result() for future in futures]

    def telemetry_snapshot(self) -> dict[str, Any]:
        """Returns a JSON-safe snapshot of per-backend and per-family stats."""
        tripped = {
            key: record.to_dict()
            for key, record in self._circuit_breaker.tripped_backends().items()
        }
        with self._lock:
            by_backend = {
                key: counters.to_dict()
                for key, counters in sorted(self._backend_telemetry.items())
            }
            by_family = {
                key: counters.to_dict()
                for key, counters in sorted(self._family_telemetry.items())
            }
            total_calls = sum(
                counters.calls for counters in self._backend_telemetry.values()
            )
            total_failovers = self._total_failovers
        return {
            "by_backend": by_backend,
            "by_family": by_family,
            "tripped_backends": tripped,
            "total_calls": total_calls,
            "total_failovers": total_failovers,
        }


BackendPool = EnsembleRouter
