# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.16.0
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Package CLI Entrypoint (`python -m benchmarks`)
#
# Delegates directly to `benchmarks.cli.main()` so running
# `PYTHONPATH=harness/cite-check python -m benchmarks <subcommand>` behaves
# identically to executing `harness/cite-check/benchmarks/cli.py`.

# %% Imports and main dispatch
import sys

from benchmarks import cli


def main() -> int:
    """Run the benchmark CLI entrypoint and return its exit code."""
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
