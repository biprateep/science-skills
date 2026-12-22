"""Grades one controlled hypothesis-gen response against the private rubric."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
from typing import Any

_EVALS_DIR = pathlib.Path(__file__).resolve().parent


def _load_score_module() -> Any:
    name = "hypothesis_gen_eval_score"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, _EVALS_DIR / "score.py")
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load hypothesis-gen evals/score.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


score = _load_score_module()

_MAX_RESPONSE_BYTES = 1024 * 1024


def main(argv: list[str] | None = None) -> int:
    """Validates reflection canaries, BT ranking, and handoff contracts.

    Args:
        argv: Optional CLI arguments (`[response_file, case_id]`).

    Returns:
        Zero for a valid response, one for failed checks, two for bad usage.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) not in (1, 2):
        print("usage: grade.py RESPONSE_FILE [CASE_ID]")
        return 2
    response_path = pathlib.Path(args[0])
    case_id = (
        args[1] if len(args) == 2 else "novelty-mirage-and-falsification"
    )
    repo = pathlib.Path(__file__).resolve().parents[3]
    try:
        gold_suite = score.load_gold(repo)
    except (OSError, ValueError) as error:
        print(f"Rubric error: {error}")
        return 2
    if case_id not in gold_suite:
        print(f"Unknown hypothesis-gen case: {case_id}")
        return 2
    try:
        response = score.read_output(response_path, _MAX_RESPONSE_BYTES)
        result = score.evaluate_response(response, gold_suite[case_id])
    except (OSError, ValueError, RecursionError) as error:
        print(f"Invalid response: {error}")
        return 1
    if not result["passed"]:
        for failure in result["failures"]:
            print(f"FAIL: {failure}")
        return 1
    print(
        f"Hypothesis-gen contract checks passed for {case_id} "
        f"({result['checked']} items verified)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
