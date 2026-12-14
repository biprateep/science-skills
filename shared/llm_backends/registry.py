# Adapted from biprateep/we-have-alphaevolve-at-home (v0.3.0)
# Upstream: https://github.com/biprateep/we-have-alphaevolve-at-home
# Copyright 2026 Local AlphaEvolve Contributors.
# Licensed under the Apache License, Version 2.0.
"""Extensible thread-safe registry for pluggable LLM backends."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import dataclasses
import inspect
import threading
from typing import Any

from shared.llm_backends import base
from shared.llm_backends import exceptions

BackendFactory = Callable[..., base.LLMEngine]
BackendDiscoverer = Callable[..., list[Any]]


@dataclasses.dataclass(frozen=True)
class BackendRegistration:
    """Immutable metadata for one registered LLM backend provider.

    Attributes:
      name: Canonical lowercase backend identifier.
      factory: Callable instantiating an :class:`base.LLMEngine`.
      discoverer: Optional callable returning discovered ``ModelInfo`` entries.
      aliases: Normalized alternative backend names resolving to ``name``.
      description: Concise description of the backend provider.
    """

    name: str
    factory: BackendFactory
    discoverer: BackendDiscoverer | None = None
    aliases: tuple[str, ...] = ()
    description: str = ""


_REGISTRY_LOCK = threading.RLock()
_BACKENDS: dict[str, BackendRegistration] = {}
_ALIASES: dict[str, str] = {}


def _normalize_name(name: str) -> str:
    """Normalizes and validates a backend identifier."""
    normalized = name.strip().lower()
    if not normalized:
        raise exceptions.BackendConfigError("Backend name must be non-empty.")
    return normalized


def register_backend(
    name: str,
    factory: BackendFactory,
    *,
    discoverer: BackendDiscoverer | None = None,
    aliases: Sequence[str] = (),
    description: str = "",
    overwrite: bool = True,
) -> BackendRegistration:
    """Registers a backend factory and optional discoverer by name.

    Future CLI, HTTP, or SDK backends plug in here without modifying core
    dispatch statements.

    Args:
      name: Canonical backend name (case-insensitive).
      factory: Callable accepting ``(backend_config)`` or
        ``(backend_config, seed=..., circuit_breaker=...)`` and returning an
        :class:`base.LLMEngine`.
      discoverer: Optional callable returning discovered ``ModelInfo`` entries.
      aliases: Optional alias names resolving to ``name``.
      description: Optional human-readable description.
      overwrite: Whether re-registering an existing name replaces it.

    Returns:
      The stored :class:`BackendRegistration`.

    Raises:
      exceptions.BackendConfigError: If ``name`` is empty or already exists
        when ``overwrite=False``.
    """
    canonical = _normalize_name(name)
    norm_aliases = tuple(
        dict.fromkeys(
            alias.strip().lower()
            for alias in aliases
            if alias.strip() and alias.strip().lower() != canonical
        )
    )
    registration = BackendRegistration(
        name=canonical,
        factory=factory,
        discoverer=discoverer,
        aliases=norm_aliases,
        description=description,
    )
    with _REGISTRY_LOCK:
        if not overwrite and canonical in _BACKENDS:
            raise exceptions.BackendConfigError(
                f"Backend {canonical!r} is already registered.",
                backend=canonical,
            )
        previous = _BACKENDS.get(canonical)
        if previous is not None:
            for old_alias in previous.aliases:
                if _ALIASES.get(old_alias) == canonical:
                    _ALIASES.pop(old_alias, None)
        _BACKENDS[canonical] = registration
        for alias in norm_aliases:
            _ALIASES[alias] = canonical
    return registration


def unregister_backend(name: str) -> bool:
    """Removes a backend registration and its aliases if present.

    Args:
      name: Canonical backend name or alias.

    Returns:
      True if a registration was removed, else False.
    """
    key = _normalize_name(name)
    with _REGISTRY_LOCK:
        canonical = _ALIASES.get(key, key)
        registration = _BACKENDS.pop(canonical, None)
        if registration is None:
            return False
        for alias in registration.aliases:
            if _ALIASES.get(alias) == canonical:
                _ALIASES.pop(alias, None)
        return True


def resolve_backend_name(name: str) -> str:
    """Resolves a backend name or alias to its canonical registered name.

    Args:
      name: Backend identifier or alias.

    Returns:
      Canonical lowercase backend name.

    Raises:
      exceptions.BackendConfigError: If no matching backend is registered.
    """
    key = _normalize_name(name)
    with _REGISTRY_LOCK:
        canonical = _ALIASES.get(key, key)
        if canonical in _BACKENDS:
            return canonical
        available = sorted(_BACKENDS)
    raise exceptions.BackendConfigError(
        f"Unsupported LLM backend: {name!r} (registered: {available})",
        backend=name,
        details={"backend": name, "registered_backends": available},
    )


def get_backend_registration(name: str) -> BackendRegistration:
    """Returns the ``BackendRegistration`` for ``name`` or its alias.

    Args:
      name: Canonical backend name or alias.

    Returns:
      Stored :class:`BackendRegistration`.
    """
    canonical = resolve_backend_name(name)
    with _REGISTRY_LOCK:
        return _BACKENDS[canonical]


def get_backend_factory(name: str) -> BackendFactory:
    """Returns the registered engine factory for ``name`` or its alias.

    Args:
      name: Canonical backend name or alias.

    Returns:
      Factory callable producing an :class:`base.LLMEngine`.
    """
    return get_backend_registration(name).factory


def get_backend_discoverer(name: str) -> BackendDiscoverer | None:
    """Returns the registered discoverer callable for ``name``, or None.

    Args:
      name: Canonical backend name or alias.

    Returns:
      Optional discoverer callable.
    """
    return get_backend_registration(name).discoverer


def list_registered_backends() -> list[str]:
    """Returns a sorted list of all canonical registered backend names.

    Returns:
      Sorted list of backend identifiers.
    """
    with _REGISTRY_LOCK:
        return sorted(_BACKENDS)


def _invoke_factory(
    factory: BackendFactory,
    config: base.BackendConfig,
    seed: int,
    circuit_breaker: base.AuthCircuitBreaker | None,
) -> base.LLMEngine:
    """Calls a backend factory with only the optional kwargs it accepts."""
    sig = inspect.signature(factory)
    params = sig.parameters
    accepts_var_kw = any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in params.values()
    )
    kwargs: dict[str, Any] = {}
    if accepts_var_kw or "seed" in params:
        kwargs["seed"] = seed
    if accepts_var_kw or "circuit_breaker" in params:
        kwargs["circuit_breaker"] = circuit_breaker
    return factory(config, **kwargs)


def create_engine(
    backend_config: base.BackendConfig | base.BackendSpec | Mapping[str, Any],
    seed: int = 42,
    *,
    circuit_breaker: base.AuthCircuitBreaker | None = None,
) -> base.LLMEngine:
    """Instantiates a thread-safe ``LLMEngine`` via the backend registry.

    Args:
      backend_config: A :class:`base.BackendConfig`, :class:`base.BackendSpec`,
        or raw configuration mapping.
      seed: Base random seed for thread-local retry jitter RNGs.
      circuit_breaker: Optional batch-shared :class:`base.AuthCircuitBreaker`.

    Returns:
      Initialized :class:`base.LLMEngine` instance.

    Raises:
      exceptions.BackendConfigError: If the backend is not registered or the
        config mapping is invalid.
    """
    if isinstance(backend_config, base.BackendSpec):
        cfg = backend_config.to_backend_config()
    elif isinstance(backend_config, base.BackendConfig):
        cfg = backend_config
    else:
        cfg = base.BackendConfig.from_mapping(backend_config)
    factory = get_backend_factory(cfg.backend)
    return _invoke_factory(factory, cfg, seed, circuit_breaker)
