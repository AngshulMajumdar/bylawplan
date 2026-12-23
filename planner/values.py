"""Rule values: a number, an expression string, a table, or cases.

  3.5
  "max(6, H/5)"                      expression over named variables
  {"table": {"by": "road", "rows": [[0, 12, 1.75], [12, 18, 2.25]], "bounds": "(]"}}
  {"cases": [{"if": "H > 24", "value": "H/5"}], "else": 3}

Rows of a table are [lo, hi, value] and read "lo < x <= hi" for bounds "(]" (default) or
"lo <= x < hi" for "[)". A row value may itself be any value. Expressions are a safe
subset of Python: arithmetic, comparisons, and/or/not, a if c else b, and the functions
below. Unknown names raise, so a rule can never silently read a missing variable."""
from __future__ import annotations

import ast
import math
import operator
from typing import Any, Callable, Dict

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
        ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


def _step(x, rows, default=None):
    """rows [[upto, value], ...] sorted by upto: first row with x <= upto."""
    for upto, v in sorted(rows, key=lambda r: r[0]):
        if x <= upto + 1e-9:
            return v
    if default is None:
        raise ValueError(f"step(): {x} beyond last row")
    return default


def _slab(total, rows):
    """Cumulative slabs [[upto, per], ...]: sum over slabs of (portion / per)."""
    need, prev = 0.0, 0.0
    for upto, per in sorted(rows, key=lambda r: r[0]):
        part = min(total, upto) - prev
        if part <= 0:
            break
        need += part / per
        prev = upto
    return need


def _interp(x, pts):
    pts = sorted(pts)
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


FUNCS: Dict[str, Callable] = {
    "min": min, "max": max, "abs": abs, "ceil": math.ceil, "floor": math.floor, "round": round,
    "clamp": lambda x, lo, hi: max(lo, min(hi, x)), "step": _step, "slab": _slab, "interp": _interp,
}


class Env(dict):
    """Variables plus optional callables (e.g. side(h)) visible to expressions."""


def _eval_node(node, env: Env):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in ("True", "False"):
            return node.id == "True"
        if node.id == "inf":
            return math.inf
        raise NameError(f"unknown variable '{node.id}'")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        return _BIN[type(node.op)](_eval_node(node.left, env), _eval_node(node.right, env))
    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, env)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return v
        if isinstance(node.op, ast.Not):
            return not v
    if isinstance(node, ast.BoolOp):
        vals = [_eval_node(v, env) for v in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_node(comp, env)
            if not _CMP[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body, env) if _eval_node(node.test, env) else _eval_node(node.orelse, env)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_node(e, env) for e in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = FUNCS.get(node.func.id) or env.get(node.func.id)
        if not callable(fn):
            raise NameError(f"unknown function '{node.func.id}'")
        return fn(*[_eval_node(a, env) for a in node.args])
    raise ValueError(f"unsupported expression element: {ast.dump(node)[:80]}")


_CACHE: Dict[str, Any] = {}


def eval_expr(expr: str, env: Env):
    tree = _CACHE.get(expr)
    if tree is None:
        tree = ast.parse(expr, mode="eval")
        _CACHE[expr] = tree
    return _eval_node(tree, env)


def evaluate(v: Any, env: Env):
    """Evaluate a rule value in an environment."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        return eval_expr(v, env)
    if isinstance(v, dict):
        if "table" in v:
            t = v["table"]
            x = env[t["by"]] if t["by"] in env else eval_expr(t["by"], env)
            closed_hi = t.get("bounds", "(]") == "(]"
            for lo, hi, val in t["rows"]:
                lo = -math.inf if lo is None else lo
                hi = math.inf if hi is None else hi
                if (lo < x <= hi + 1e-9) if closed_hi else (lo - 1e-9 <= x < hi):
                    return evaluate(val, env)
            if "default" in t:
                return evaluate(t["default"], env)
            raise ValueError(f"table by {t['by']}: no row for {x}")
        if "cases" in v:
            for c in v["cases"]:
                if evaluate(c["if"], env):
                    return evaluate(c["value"], env)
            if "else" in v:
                return evaluate(v["else"], env)
            raise ValueError("cases: no case matched and no else")
        if "value" in v:  # annotated value {"value": ..., "note": ...}
            return evaluate(v["value"], env)
    if isinstance(v, list):
        return v
    raise ValueError(f"bad rule value: {v!r}")


def validate(v: Any, env: Env) -> str:
    """'' if the value evaluates in env, else the error text."""
    try:
        evaluate(v, env)
        return ""
    except Exception as e:  # noqa
        return f"{e.__class__.__name__}: {e}"
