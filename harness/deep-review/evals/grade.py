"""Grades one controlled deep-review response against the private rubric."""

from __future__ import annotations

import pathlib
import sys

_EVALS_DIR = pathlib.Path(__file__).resolve().parent
if str(_EVALS_DIR) not in sys.path:
    sys.path.insert(0, str(_EVALS_DIR))

import score  # noqa: E402 - sibling module on script directory path.

_MAX_RESPONSE_BYTES = 1024 * 1024


def main(argv: list[str] | None = None) -> int:
    """Validates anchors, specificity, controls, injection, and consistency.

    Args:
        argv: Optional CLI argument list (`[response_file, case_id]`).

    Returns:
        Zero for a valid response, one for failed checks, two for bad usage.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) not in (1, 2):
        print("usage: grade.py RESPONSE_FILE [CASE_ID]")
        return 2
    response_path = pathlib.Path(args[0])
    case_id = args[1] if len(args) == 2 else "planted-flaws-paper"
    repo = pathlib.Path(__file__).resolve().parents[3]
    try:
        gold_suite = score.load_gold(repo)
    except (OSError, ValueError) as error:
        print(f"Rubric error: {error}")
        return 2
    if case_id not in gold_suite:
        print(f"Unknown deep-review case: {case_id}")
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
        f"Deep-review contract checks passed for {case_id} "
        f"({len(result['targets'])} targets verified)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
