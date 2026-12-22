"""Companion-code seam auditor with AST scanning and safe SymPy checks.

Scans companion code repositories (Python AST + regex fallback for other
languages), aligns manuscript equations/hyperparameters/split claims against
code definitions, performs safe deterministic SymPy symbolic equivalence and
dimensional/unit sanity checks (strictly without ``eval()`` or ``exec()``),
and writes ``code_audit_manifest.json``.
"""

from __future__ import annotations

import ast
import fractions
import importlib
import pathlib
import re
from typing import Any

from deep_review_engine import exceptions
from deep_review_engine import models
from deep_review_engine import persistence


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


sympy: Any = _optional_import("sympy")

_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "build",
        "dist",
    }
)

_LANG_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".jl": "julia",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c": "c",
    ".h": "c_header",
    ".hpp": "cpp_header",
    ".rs": "rust",
    ".r": "r",
    ".m": "matlab",
}

_HYPERPARAM_KEYS: tuple[str, ...] = (
    "learning_rate",
    "lr",
    "batch_size",
    "weight_decay",
    "lambda",
    "lam",
    "l2_reg",
    "reg_lambda",
    "alpha",
    "beta",
    "dropout",
    "epochs",
    "num_epochs",
    "seed",
    "random_state",
    "hidden_dim",
    "num_layers",
    "temperature",
)

_MANUSCRIPT_HP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "learning_rate",
        re.compile(
            r"\b(?:learning\s+rate|lr)\s*(?:=|of|is|:)\s*"
            r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)",
            re.IGNORECASE,
        ),
    ),
    (
        "batch_size",
        re.compile(
            r"\b(?:batch\s+size|batch_size)\s*(?:=|of|is|:)\s*(\d+)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "weight_decay",
        re.compile(
            r"\b(?:weight\s+decay|weight_decay)\s*(?:=|of|is|:)\s*"
            r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)",
            re.IGNORECASE,
        ),
    ),
    (
        "epochs",
        re.compile(
            r"\b(?:for\s+(\d+)\s+epochs|epochs\s*(?:=|of|is|:)\s*(\d+))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "dropout",
        re.compile(
            r"\bdropout(?:\s+rate)?\s*(?:=|of|is|:)\s*(0?\.\d+)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "lambda",
        re.compile(
            r"(?:\\lambda|lambda|lam)\s*=\s*"
            r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)",
            re.IGNORECASE,
        ),
    ),
)

_MANUSCRIPT_L2_HALF_RE = re.compile(
    r"(?:\\frac\{\s*\\lambda\s*\}\{\s*2\s*\}|\\lambda\s*/\s*2"
    r"|0\.5\s*\*?\s*(?:\\lambda|lambda)|1/2\s*\*?\s*(?:\\lambda|lambda))",
    re.IGNORECASE,
)
_MANUSCRIPT_TRAIN_ONLY_SCALER_RE = re.compile(
    r"(?:scal(?:er|ing)|normaliz(?:er|ation)|standardiz(?:er|ation))"
    r"[^.\n]{0,80}(?:train(?:ing)?\s+(?:set|split|data)\s+only"
    r"|only\s+on\s+(?:the\s+)?train(?:ing)?)",
    re.IGNORECASE,
)

_NON_PY_FUNC_RE = re.compile(
    r"^\s*(?:function|fn|def|double|float|int|void|auto)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\(",
)
_NON_PY_CONST_RE = re.compile(
    r"^\s*(?:const|let|static\s+const)?\s*([A-Z_][A-Z0-9_]{1,32})\s*=\s*"
    r"([+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)",
)

_SCALER_NAMES: frozenset[str] = frozenset(
    {
        "StandardScaler",
        "MinMaxScaler",
        "RobustScaler",
        "MaxAbsScaler",
        "Normalizer",
        "PCA",
        "TfidfVectorizer",
        "CountVectorizer",
    }
)


def _normalize_hp_name(name: str) -> str:
    """Normalizes common hyperparameter alias names."""
    low = name.strip().lower()
    if low == "lr":
        return "learning_rate"
    if low in ("num_epochs", "n_epochs"):
        return "epochs"
    if low in ("lam", "l2_reg", "reg_lambda"):
        return "lambda"
    return low


def _literal_to_str(node: ast.AST) -> str | None:
    """Extracts a safe scalar string representation from an AST literal."""
    if isinstance(node, ast.Constant) and isinstance(
        node.value,
        (int, float, str, bool),
    ):
        if isinstance(node.value, str):
            return repr(node.value)
        return str(node.value)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
    ):
        return str(-node.operand.value)
    return None


def _parse_float(raw: str | None) -> float | None:
    """Parses a numeric string to float, returning None if non-numeric."""
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _safe_ast_to_sympy(node: ast.AST) -> Any:
    """Converts a restricted Python expression AST into a SymPy expression.

    Strictly forbids attributes, subscripts, lambdas, comprehensions, and
    unlisted calls. Never calls ``eval()`` or ``exec()``.
    """
    if sympy is None:
        raise exceptions.CodeAuditError("SymPy is not installed.")

    allowed_funcs: dict[str, Any] = {
        "sin": sympy.sin,
        "cos": sympy.cos,
        "tan": sympy.tan,
        "exp": sympy.exp,
        "log": sympy.log,
        "sqrt": sympy.sqrt,
        "abs": sympy.Abs,
        "Abs": sympy.Abs,
    }

    if isinstance(node, ast.Expression):
        return _safe_ast_to_sympy(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, int):
            return sympy.Integer(node.value)
        return sympy.Rational(str(node.value))
    if isinstance(node, ast.Name):
        return sympy.Symbol(node.id, real=True)
    if isinstance(node, ast.UnaryOp):
        operand = _safe_ast_to_sympy(node.operand)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError(
            f"Unsupported unary operator: {type(node.op).__name__}"
        )
    if isinstance(node, ast.BinOp):
        left = _safe_ast_to_sympy(node.left)
        right = _safe_ast_to_sympy(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            return left**right
        raise ValueError(
            f"Unsupported binary operator: {type(node.op).__name__}"
        )
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        func_name = node.func.id
        if func_name not in allowed_funcs or node.keywords:
            raise ValueError(f"Disallowed function call: {func_name}")
        args = [_safe_ast_to_sympy(arg) for arg in node.args]
        return allowed_funcs[func_name](*args)

    raise ValueError(f"Disallowed expression AST node: {type(node).__name__}")


def check_symbolic_equivalence(
    lhs_expr: str,
    rhs_expr: str,
    *,
    check_id: str = "MATH-001",
    manuscript_anchor: str | None = None,
    code_anchor: str | None = None,
) -> models.MathCheckResult:
    """Checks algebraic equivalence of two expressions via safe AST->SymPy.

    Args:
        lhs_expr: Reference (manuscript) algebraic expression string.
        rhs_expr: Implementation (code) algebraic expression string.
        check_id: Identifier for the check record.
        manuscript_anchor: Optional manuscript coordinate/equation label.
        code_anchor: Optional code ``file:line`` anchor.

    Returns:
        Structured ``MathCheckResult`` with ``PASS``, ``MISMATCH``, ``ERROR``,
        or ``SKIPPED`` status.
    """
    if sympy is None:
        return models.MathCheckResult(
            check_id=check_id,
            kind="symbolic_equivalence",
            expression_lhs=lhs_expr,
            expression_rhs=rhs_expr,
            status="SKIPPED",
            message="SymPy is not installed; symbolic check skipped.",
            manuscript_anchor=manuscript_anchor,
            code_anchor=code_anchor,
        )

    try:
        lhs = _safe_ast_to_sympy(ast.parse(lhs_expr.strip(), mode="eval"))
        rhs = _safe_ast_to_sympy(ast.parse(rhs_expr.strip(), mode="eval"))
        diff = sympy.simplify(lhs - rhs)
    except (SyntaxError, ValueError, TypeError) as exc:
        return models.MathCheckResult(
            check_id=check_id,
            kind="symbolic_equivalence",
            expression_lhs=lhs_expr,
            expression_rhs=rhs_expr,
            status="ERROR",
            message=f"Could not safely parse expression: {exc}",
            manuscript_anchor=manuscript_anchor,
            code_anchor=code_anchor,
        )

    if diff == 0:
        return models.MathCheckResult(
            check_id=check_id,
            kind="symbolic_equivalence",
            expression_lhs=lhs_expr,
            expression_rhs=rhs_expr,
            status="PASS",
            simplified_diff="0",
            message="Expressions are algebraically equivalent.",
            manuscript_anchor=manuscript_anchor,
            code_anchor=code_anchor,
        )

    # Check sign flip or constant multiplicative factor mismatch.
    kind: Any = "symbolic_equivalence"
    msg = f"Expressions differ algebraically: lhs - rhs = {diff}."
    if sympy.simplify(lhs + rhs) == 0:
        kind = "sign_factor"
        msg = f"Sign flip detected: rhs = -lhs (diff={diff})."
    elif rhs != 0:
        ratio = sympy.simplify(lhs / rhs)
        if getattr(ratio, "is_number", False):
            kind = "sign_factor"
            msg = (
                f"Constant factor mismatch detected: lhs / rhs = {ratio} "
                f"(diff={diff})."
            )

    return models.MathCheckResult(
        check_id=check_id,
        kind=kind,
        expression_lhs=lhs_expr,
        expression_rhs=rhs_expr,
        status="MISMATCH",
        simplified_diff=str(diff),
        message=msg,
        manuscript_anchor=manuscript_anchor,
        code_anchor=code_anchor,
    )


def _normalize_dims(
    dims: dict[str, fractions.Fraction],
) -> dict[str, fractions.Fraction]:
    """Drops zero-exponent entries from a dimension vector."""
    return {k: v for k, v in dims.items() if v != 0}


def _eval_ast_dimensions(
    node: ast.AST,
    var_dims: dict[str, dict[str, fractions.Fraction]],
) -> dict[str, fractions.Fraction]:
    """Evaluates physical dimension exponents across a restricted Python AST."""
    if isinstance(node, ast.Expression):
        return _eval_ast_dimensions(node.body, var_dims)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return {}
    if isinstance(node, ast.Name):
        if node.id not in var_dims:
            raise ValueError(f"Unknown dimension for symbol '{node.id}'.")
        return dict(var_dims[node.id])
    if isinstance(node, ast.UnaryOp):
        return _eval_ast_dimensions(node.operand, var_dims)
    if isinstance(node, ast.BinOp):
        left = _eval_ast_dimensions(node.left, var_dims)
        right = _eval_ast_dimensions(node.right, var_dims)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            if _normalize_dims(left) != _normalize_dims(right):
                raise ValueError(
                    f"Incompatible dimensions in add/sub: "
                    f"{_normalize_dims(left)} vs {_normalize_dims(right)}"
                )
            return _normalize_dims(left)
        if isinstance(node.op, ast.Mult):
            out = dict(left)
            for dim, exp in right.items():
                out[dim] = out.get(dim, fractions.Fraction(0)) + exp
            return _normalize_dims(out)
        if isinstance(node.op, ast.Div):
            out = dict(left)
            for dim, exp in right.items():
                out[dim] = out.get(dim, fractions.Fraction(0)) - exp
            return _normalize_dims(out)
        if isinstance(node.op, ast.Pow):
            if _normalize_dims(right):
                raise ValueError("Exponent must be dimensionless.")
            if not (
                isinstance(node.right, ast.Constant)
                and isinstance(node.right.value, (int, float))
            ):
                raise ValueError(
                    "Dimensional power requires a numeric constant exponent."
                )
            power = fractions.Fraction(str(node.right.value))
            return _normalize_dims({k: v * power for k, v in left.items()})
        raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fname = node.func.id
        if fname == "sqrt" and len(node.args) == 1:
            inner = _eval_ast_dimensions(node.args[0], var_dims)
            return _normalize_dims(
                {k: v * fractions.Fraction(1, 2) for k, v in inner.items()}
            )
        if fname in ("abs", "Abs") and len(node.args) == 1:
            return _eval_ast_dimensions(node.args[0], var_dims)
        if fname in ("sin", "cos", "tan", "exp", "log") and len(node.args) == 1:
            inner = _eval_ast_dimensions(node.args[0], var_dims)
            if _normalize_dims(inner):
                raise ValueError(
                    f"Argument to '{fname}' must be dimensionless, got "
                    f"{_normalize_dims(inner)}."
                )
            return {}
        raise ValueError(f"Unsupported dimensional call: {fname}")
    raise ValueError(f"Disallowed AST node: {type(node).__name__}")


def check_dimensional_sanity(
    lhs_expr: str,
    rhs_expr: str,
    variable_dimensions: dict[str, dict[str, int | float]],
    *,
    check_id: str = "DIM-001",
    manuscript_anchor: str | None = None,
    code_anchor: str | None = None,
) -> models.MathCheckResult:
    """Checks dimensional/unit consistency of ``lhs_expr == rhs_expr``.

    Args:
        lhs_expr: Left-hand side expression.
        rhs_expr: Right-hand side expression.
        variable_dimensions: Mapping of symbol name to base dimension exponents
            (e.g. ``{"v": {"L": 1, "T": -1}, "t": {"T": 1}, "d": {"L": 1}}``).
        check_id: Identifier for the check record.
        manuscript_anchor: Optional manuscript anchor.
        code_anchor: Optional code anchor.

    Returns:
        Structured ``MathCheckResult`` with ``PASS``, ``MISMATCH``, or
        ``ERROR``.
    """
    converted: dict[str, dict[str, fractions.Fraction]] = {
        var: {
            dim: fractions.Fraction(str(exp))
            for dim, exp in dim_map.items()
            if exp != 0
        }
        for var, dim_map in variable_dimensions.items()
    }
    try:
        lhs_dims = _eval_ast_dimensions(
            ast.parse(lhs_expr.strip(), mode="eval"),
            converted,
        )
        rhs_dims = _eval_ast_dimensions(
            ast.parse(rhs_expr.strip(), mode="eval"),
            converted,
        )
    except (SyntaxError, ValueError) as exc:
        return models.MathCheckResult(
            check_id=check_id,
            kind="dimensional_sanity",
            expression_lhs=lhs_expr,
            expression_rhs=rhs_expr,
            status="MISMATCH",
            message=f"Dimensional violation: {exc}",
            manuscript_anchor=manuscript_anchor,
            code_anchor=code_anchor,
        )

    if lhs_dims == rhs_dims:
        return models.MathCheckResult(
            check_id=check_id,
            kind="dimensional_sanity",
            expression_lhs=lhs_expr,
            expression_rhs=rhs_expr,
            status="PASS",
            simplified_diff=str({k: str(v) for k, v in lhs_dims.items()}),
            message="Dimensions match on both sides of the equation.",
            manuscript_anchor=manuscript_anchor,
            code_anchor=code_anchor,
        )

    return models.MathCheckResult(
        check_id=check_id,
        kind="dimensional_sanity",
        expression_lhs=lhs_expr,
        expression_rhs=rhs_expr,
        status="MISMATCH",
        simplified_diff=(
            f"lhs={ {k: str(v) for k, v in lhs_dims.items()} } vs "
            f"rhs={ {k: str(v) for k, v in rhs_dims.items()} }"
        ),
        message="Dimensional mismatch between LHS and RHS.",
        manuscript_anchor=manuscript_anchor,
        code_anchor=code_anchor,
    )


def _scan_python_file(
    file_path: pathlib.Path,
    rel_path: str,
) -> tuple[list[models.CodeSymbol], list[models.CodeSeamCandidate], list[str]]:
    """Extracts symbols and static seams from a Python file via AST."""
    symbols: list[models.CodeSymbol] = []
    seams: list[models.CodeSeamCandidate] = []
    warnings: list[str] = []

    try:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=rel_path)
    except (OSError, SyntaxError) as exc:
        warnings.append(f"Failed to parse Python file {rel_path}: {exc}")
        return symbols, seams, warnings

    lines = source.splitlines()

    def _snippet(start_line: int, end_line: int) -> str:
        lo = max(0, start_line - 1)
        hi = min(len(lines), end_line)
        return "\n".join(lines[lo:hi])[:400]

    # Top-level constants and dict configs.
    for node in tree.body:
        if isinstance(node, ast.Assign):
            val_str = _literal_to_str(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    kind = (
                        "hyperparameter"
                        if _normalize_hp_name(target.id) in _HYPERPARAM_KEYS
                        or target.id.lower() in _HYPERPARAM_KEYS
                        else "constant"
                    )
                    if val_str is not None:
                        end_ln = getattr(node, "end_lineno", node.lineno)
                        symbols.append(
                            models.CodeSymbol(
                                name=target.id,
                                kind=kind,
                                file_path=rel_path,
                                start_line=node.lineno,
                                end_line=end_ln,
                                language="python",
                                value_repr=val_str,
                                snippet=_snippet(node.lineno, end_ln),
                            )
                        )
            if isinstance(node.value, ast.Dict):
                for key_node, v_node in zip(
                    node.value.keys,
                    node.value.values,
                ):
                    if isinstance(key_node, ast.Constant) and isinstance(
                        key_node.value,
                        str,
                    ):
                        lit = _literal_to_str(v_node)
                        if lit is not None and (
                            key_node.value.lower() in _HYPERPARAM_KEYS
                            or _normalize_hp_name(key_node.value)
                            in _HYPERPARAM_KEYS
                        ):
                            symbols.append(
                                models.CodeSymbol(
                                    name=key_node.value,
                                    kind="hyperparameter",
                                    file_path=rel_path,
                                    start_line=key_node.lineno,
                                    end_line=getattr(
                                        v_node,
                                        "end_lineno",
                                        key_node.lineno,
                                    ),
                                    language="python",
                                    value_repr=lit,
                                    snippet=_snippet(
                                        key_node.lineno,
                                        getattr(
                                            v_node,
                                            "end_lineno",
                                            key_node.lineno,
                                        ),
                                    ),
                                )
                            )

    # Functions, classes, default hyperparameters, leakage & seed heuristics.
    for walk_node in ast.walk(tree):
        if isinstance(walk_node, ast.ClassDef):
            symbols.append(
                models.CodeSymbol(
                    name=walk_node.name,
                    kind="class",
                    file_path=rel_path,
                    start_line=walk_node.lineno,
                    end_line=getattr(
                        walk_node,
                        "end_lineno",
                        walk_node.lineno,
                    ),
                    language="python",
                    snippet=_snippet(walk_node.lineno, walk_node.lineno + 3),
                )
            )
        elif isinstance(walk_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arg_names = [a.arg for a in walk_node.args.args]
            defaults = walk_node.args.defaults
            default_offset = len(arg_names) - len(defaults)
            sig_parts: list[str] = []
            for idx, arg_name in enumerate(arg_names):
                if idx >= default_offset:
                    d_node = defaults[idx - default_offset]
                    lit = _literal_to_str(d_node)
                    sig_parts.append(
                        f"{arg_name}={lit}" if lit is not None else arg_name
                    )
                    if lit is not None and (
                        arg_name.lower() in _HYPERPARAM_KEYS
                        or _normalize_hp_name(arg_name) in _HYPERPARAM_KEYS
                    ):
                        symbols.append(
                            models.CodeSymbol(
                                name=f"{walk_node.name}.{arg_name}",
                                kind="hyperparameter",
                                file_path=rel_path,
                                start_line=walk_node.lineno,
                                end_line=walk_node.lineno,
                                language="python",
                                value_repr=lit,
                                snippet=_snippet(
                                    walk_node.lineno,
                                    walk_node.lineno,
                                ),
                            )
                        )
                else:
                    sig_parts.append(arg_name)

            low_name = walk_node.name.lower()
            func_kind = "function"
            if any(
                tok in low_name
                for tok in ("loss", "penalty", "reg", "objective", "metric")
            ):
                func_kind = "metric"
            elif any(
                tok in low_name for tok in ("split", "preprocess", "scale")
            ):
                func_kind = "split"

            fn_end = getattr(walk_node, "end_lineno", walk_node.lineno)
            symbols.append(
                models.CodeSymbol(
                    name=walk_node.name,
                    kind=func_kind,
                    file_path=rel_path,
                    start_line=walk_node.lineno,
                    end_line=fn_end,
                    language="python",
                    signature=f"{walk_node.name}({', '.join(sig_parts)})",
                    snippet=_snippet(walk_node.lineno, fn_end),
                )
            )

    # Detect data leakage: fit/fit_transform on full dataset before split.
    scaler_vars: set[str] = set()
    fit_events: list[tuple[int, str, str]] = []
    split_lines: list[int] = []

    for leak_node in ast.walk(tree):
        if isinstance(leak_node, ast.Assign) and isinstance(
            leak_node.value,
            ast.Call,
        ):
            callee = (
                leak_node.value.func.id
                if isinstance(leak_node.value.func, ast.Name)
                else (
                    leak_node.value.func.attr
                    if isinstance(leak_node.value.func, ast.Attribute)
                    else ""
                )
            )
            if callee in _SCALER_NAMES:
                for tgt in leak_node.targets:
                    if isinstance(tgt, ast.Name):
                        scaler_vars.add(tgt.id)

        if isinstance(leak_node, ast.Call):
            if isinstance(leak_node.func, ast.Name) and (
                leak_node.func.id == "train_test_split"
            ):
                split_lines.append(leak_node.lineno)
                kw_names = {kw.arg for kw in leak_node.keywords}
                if "random_state" not in kw_names:
                    seams.append(
                        models.CodeSeamCandidate(
                            seam_id="",
                            category="seed_missing",
                            severity="MINOR",
                            summary=(
                                "train_test_split called without an explicit "
                                "random_state seed."
                            ),
                            code_file=rel_path,
                            code_line=leak_node.lineno,
                            code_symbol="train_test_split",
                            evidence=_snippet(
                                leak_node.lineno,
                                leak_node.lineno,
                            ),
                        )
                    )
            elif isinstance(
                leak_node.func,
                ast.Attribute,
            ) and leak_node.func.attr in ("fit", "fit_transform"):
                receiver = (
                    leak_node.func.value.id
                    if isinstance(leak_node.func.value, ast.Name)
                    else ""
                )
                first_arg = leak_node.args[0] if leak_node.args else None
                arg0 = first_arg.id if isinstance(first_arg, ast.Name) else ""
                if receiver in scaler_vars or (
                    isinstance(leak_node.func.value, ast.Call)
                    and isinstance(leak_node.func.value.func, ast.Name)
                    and leak_node.func.value.func.id in _SCALER_NAMES
                ):
                    fit_events.append(
                        (leak_node.lineno, leak_node.func.attr, arg0)
                    )

    earliest_split = min(split_lines) if split_lines else None
    for fit_line, method_name, arg_name in fit_events:
        is_train_arg = "train" in arg_name.lower()
        before_split = earliest_split is not None and fit_line < earliest_split
        full_data_arg = arg_name.lower() in (
            "x",
            "data",
            "features",
            "df",
            "x_all",
            "x_full",
            "dataset",
        )
        if before_split or (full_data_arg and not is_train_arg):
            seams.append(
                models.CodeSeamCandidate(
                    seam_id="",
                    category="data_leakage_risk",
                    severity="MAJOR",
                    summary=(
                        f"Preprocessing '{method_name}({arg_name})' appears to "
                        "fit on unsplit/full data before train/test split."
                    ),
                    code_file=rel_path,
                    code_line=fit_line,
                    code_symbol=method_name,
                    evidence=_snippet(fit_line, fit_line + 1),
                )
            )

    return symbols, seams, warnings


def _scan_generic_file(
    file_path: pathlib.Path,
    rel_path: str,
    language: str,
) -> list[models.CodeSymbol]:
    """Regex fallback symbol extractor for non-Python companion code."""
    symbols: list[models.CodeSymbol] = []
    try:
        lines = file_path.read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines()
    except OSError:
        return symbols

    for line_no, line in enumerate(lines, start=1):
        func_match = _NON_PY_FUNC_RE.match(line)
        if func_match:
            symbols.append(
                models.CodeSymbol(
                    name=func_match.group(1),
                    kind="function",
                    file_path=rel_path,
                    start_line=line_no,
                    end_line=line_no,
                    language=language,
                    snippet=line.strip()[:200],
                )
            )
            continue
        const_match = _NON_PY_CONST_RE.match(line)
        if const_match:
            symbols.append(
                models.CodeSymbol(
                    name=const_match.group(1),
                    kind="constant",
                    file_path=rel_path,
                    start_line=line_no,
                    end_line=line_no,
                    language=language,
                    value_repr=const_match.group(2),
                    snippet=line.strip()[:200],
                )
            )
    return symbols


def _extract_manuscript_hyperparams(
    doc_map: models.DocumentMap | None,
) -> dict[str, str]:
    """Extracts named numeric hyperparameters stated in the manuscript."""
    if doc_map is None:
        return {}
    text = doc_map.normalized_text
    found: dict[str, str] = {}
    for key, pattern in _MANUSCRIPT_HP_PATTERNS:
        match = pattern.search(text)
        if match:
            val = next((g for g in match.groups() if g is not None), None)
            if val is not None:
                found[key] = val.strip()
    return found


def _align_manuscript_and_code(
    doc_map: models.DocumentMap | None,
    symbols: list[models.CodeSymbol],
    seams: list[models.CodeSeamCandidate],
    math_checks: list[models.MathCheckResult],
) -> dict[str, str]:
    """Aligns manuscript hyperparameters, L2 factor, and split claims."""
    manuscript_hps = _extract_manuscript_hyperparams(doc_map)
    if doc_map is None:
        return manuscript_hps

    # 1. Hyperparameter value alignment.
    for sym in symbols:
        if sym.kind not in ("hyperparameter", "constant"):
            continue
        bare_name = sym.name.split(".")[-1]
        norm_key = _normalize_hp_name(bare_name)
        if norm_key not in manuscript_hps:
            continue
        ms_val = _parse_float(manuscript_hps[norm_key])
        code_val = _parse_float(sym.value_repr)
        if ms_val is None or code_val is None:
            continue
        if abs(ms_val - code_val) > max(1e-12, 1e-6 * abs(ms_val)):
            seams.append(
                models.CodeSeamCandidate(
                    seam_id="",
                    category="hyperparameter_mismatch",
                    severity="MAJOR",
                    summary=(
                        f"Hyperparameter '{norm_key}' differs between "
                        f"manuscript ({manuscript_hps[norm_key]}) and code "
                        f"({sym.value_repr}) at "
                        f"{sym.file_path}:{sym.start_line}."
                    ),
                    manuscript_ref=f"{norm_key}={manuscript_hps[norm_key]}",
                    manuscript_value=manuscript_hps[norm_key],
                    code_file=sym.file_path,
                    code_line=sym.start_line,
                    code_symbol=sym.name,
                    code_value=sym.value_repr,
                    evidence=sym.snippet,
                )
            )

    # 2. L2 regularization factor (lambda/2 vs lambda) alignment.
    ms_text = doc_map.normalized_text
    if _MANUSCRIPT_L2_HALF_RE.search(ms_text):
        for sym in symbols:
            if sym.kind != "metric":
                continue
            snip_low = sym.snippet.lower()
            has_l2 = ("** 2" in snip_low or "**2" in snip_low) and any(
                tok in snip_low
                for tok in ("lam", "lambda", "weight_decay", "reg")
            )
            has_half = (
                "0.5" in snip_low or "/ 2" in snip_low or "/2" in snip_low
            )
            if has_l2 and not has_half:
                check = check_symbolic_equivalence(
                    "0.5 * lam * theta**2",
                    "lam * theta**2",
                    check_id=f"MATH-{len(math_checks) + 1:03d}",
                    manuscript_anchor="L2 regularization term (lambda/2)",
                    code_anchor=f"{sym.file_path}:{sym.start_line}",
                )
                math_checks.append(check)
                seams.append(
                    models.CodeSeamCandidate(
                        seam_id="",
                        category="equation_mismatch",
                        severity="CRITICAL",
                        summary=(
                            f"Manuscript specifies L2 penalty with 1/2 factor "
                            f"(lambda/2), but '{sym.name}' at "
                            f"{sym.file_path}:{sym.start_line} omits the 1/2 "
                            "factor."
                        ),
                        manuscript_ref="lambda/2 * ||theta||_2^2",
                        manuscript_value="0.5 * lam * theta**2",
                        code_file=sym.file_path,
                        code_line=sym.start_line,
                        code_symbol=sym.name,
                        code_value="lam * theta**2",
                        evidence=sym.snippet,
                        math_check=check,
                    )
                )

    # 3. Escalate data leakage when manuscript explicitly claims train-only fit.
    if _MANUSCRIPT_TRAIN_ONLY_SCALER_RE.search(ms_text):
        for seam in seams:
            if seam.category == "data_leakage_risk":
                seam.severity = "CRITICAL"
                seam.manuscript_ref = (
                    "Manuscript claims scaling/normalization fitted on "
                    "training set only."
                )

    return manuscript_hps


def audit_code_seams(
    repo_path: pathlib.Path | str,
    *,
    run_dir: pathlib.Path | str | None = None,
    doc_map: models.DocumentMap | None = None,
    math_checks: list[dict[str, Any]] | None = None,
    max_files: int = 200,
) -> models.CodeAuditManifest:
    """Audits companion code against manuscript equations and hyperparameters.

    Args:
        repo_path: Directory or single source file of companion code.
        run_dir: Optional run directory where ``code_audit_manifest.json`` is
            persisted.
        doc_map: Optional ingested ``DocumentMap`` for manuscript alignment.
        math_checks: Optional explicit symbolic/dimensional check specs. Each
            dict supports ``kind`` (``symbolic_equivalence`` or
            ``dimensional_sanity``), ``lhs``, ``rhs``, optional
            ``variable_dimensions``, ``manuscript_anchor``, ``code_anchor``.
        max_files: Maximum number of source files to scan.

    Returns:
        Populated ``CodeAuditManifest``.

    Raises:
        CodeAuditError: If ``repo_path`` does not exist.
    """
    root = pathlib.Path(repo_path).expanduser().resolve()
    if not root.exists():
        raise exceptions.CodeAuditError(
            f"Companion code path does not exist: {root}",
            details={"repo_path": str(root)},
        )

    files_to_scan: list[tuple[pathlib.Path, str, str]] = []
    if root.is_file():
        lang = _LANG_BY_EXT.get(root.suffix.lower())
        if lang:
            files_to_scan.append((root, root.name, lang))
    else:
        for path in sorted(root.rglob("*")):
            if len(files_to_scan) >= max_files:
                break
            if any(part in _IGNORED_DIRS for part in path.parts):
                continue
            if not path.is_file():
                continue
            lang = _LANG_BY_EXT.get(path.suffix.lower())
            if lang:
                files_to_scan.append((path, str(path.relative_to(root)), lang))

    symbols: list[models.CodeSymbol] = []
    seams: list[models.CodeSeamCandidate] = []
    warnings: list[str] = []
    languages: set[str] = set()
    scanned_files: list[str] = []

    for file_path, rel_path, lang in files_to_scan:
        scanned_files.append(rel_path)
        languages.add(lang)
        if lang == "python":
            f_syms, f_seams, f_warns = _scan_python_file(file_path, rel_path)
            symbols.extend(f_syms)
            seams.extend(f_seams)
            warnings.extend(f_warns)
        else:
            symbols.extend(_scan_generic_file(file_path, rel_path, lang))

    executed_checks: list[models.MathCheckResult] = []
    for idx, spec in enumerate(math_checks or [], start=1):
        kind = str(spec.get("kind", "symbolic_equivalence"))
        lhs = str(spec.get("lhs", ""))
        rhs = str(spec.get("rhs", ""))
        check_id = str(spec.get("check_id") or f"MATH-{idx:03d}")
        ms_anchor = spec.get("manuscript_anchor")
        code_anchor = spec.get("code_anchor")
        if kind == "dimensional_sanity":
            result = check_dimensional_sanity(
                lhs,
                rhs,
                spec.get("variable_dimensions") or {},
                check_id=check_id,
                manuscript_anchor=ms_anchor,
                code_anchor=code_anchor,
            )
        else:
            result = check_symbolic_equivalence(
                lhs,
                rhs,
                check_id=check_id,
                manuscript_anchor=ms_anchor,
                code_anchor=code_anchor,
            )
        executed_checks.append(result)
        if result.status == "MISMATCH":
            seams.append(
                models.CodeSeamCandidate(
                    seam_id="",
                    category="equation_mismatch",
                    severity="MAJOR",
                    summary=result.message,
                    manuscript_ref=ms_anchor or lhs,
                    manuscript_value=lhs,
                    code_value=rhs,
                    evidence=result.simplified_diff or result.message,
                    math_check=result,
                )
            )

    manuscript_hps = _align_manuscript_and_code(
        doc_map,
        symbols,
        seams,
        executed_checks,
    )

    for idx, seam in enumerate(seams, start=1):
        seam.seam_id = f"SEAM-{idx:03d}"

    manifest = models.CodeAuditManifest(
        repo_path=str(root),
        scanned_files=scanned_files,
        languages=sorted(languages),
        sympy_available=sympy is not None,
        symbols=symbols,
        manuscript_hyperparams=manuscript_hps,
        seam_candidates=seams,
        math_checks=executed_checks,
        warnings=warnings,
    )

    if run_dir is not None:
        persistence.ensure_run_dir(run_dir)
        persistence.atomic_write_json(
            persistence.run_file_path(run_dir, "code_audit_manifest"),
            manifest,
        )

    return manifest
