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
"""Repeatable public benchmarking system for the cite-check skill.

Provides Track A (deterministic reference existence and bibliographic
integrity) and Track B (retrieval, coordinate-tag grounding, and claim-support
entailment) dataset registries, stratified slicing, metrics, reporting, and
regression comparison.
"""

import pathlib

# %%
BENCHMARK_SCHEMA_VERSION: int = 1
DEFAULT_SEED: int = 20261209
PACKAGE_DIR: pathlib.Path = pathlib.Path(__file__).resolve().parent
FIXTURES_DIR: pathlib.Path = PACKAGE_DIR / "fixtures"
SLICES_DIR: pathlib.Path = PACKAGE_DIR / "slices"

__all__ = [
    "BENCHMARK_SCHEMA_VERSION",
    "DEFAULT_SEED",
    "FIXTURES_DIR",
    "PACKAGE_DIR",
    "SLICES_DIR",
]
