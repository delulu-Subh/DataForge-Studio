import ast
import numpy as np
import pandas as pd

_ALLOWED_BINOPS = {ast.Add: lambda a,b: a+b, ast.Sub: lambda a,b: a-b, ast.Mult: lambda a,b: a*b,
                   ast.Div: lambda a,b: a/b, ast.Pow: lambda a,b: a**b, ast.Mod: lambda a,b: a%b}
_ALLOWED_UNARY = {ast.UAdd: lambda a: a, ast.USub: lambda a: -a}
_ALLOWED_FUNCS = {"abs": np.abs, "sqrt": np.sqrt, "log": np.log, "log10": np.log10,
                  "exp": np.exp, "round": np.round, "minimum": np.minimum, "maximum": np.maximum}


class FormulaError(ValueError):
    pass


def evaluate_formula(expression, frame):
    """Evaluate a bounded vector formula; arbitrary code and unbounded expressions are prohibited."""
    if not isinstance(expression, str) or not expression.strip():
        raise FormulaError("Formula must be a non-empty string.")
    if len(expression) > 500:
        raise FormulaError("Formula is too long (maximum 500 characters).")
    try:
        tree = ast.parse(expression, mode="eval")
        nodes = list(ast.walk(tree))
        if len(nodes) > 100:
            raise FormulaError("Formula is too complex (maximum 100 expression nodes).")
        def depth(node):
            children = list(ast.iter_child_nodes(node))
            return 1 + max((depth(child) for child in children), default=0)
        if depth(tree) > 20:
            raise FormulaError("Formula is nested too deeply (maximum depth 20).")
        return _eval(tree.body, frame)
    except FormulaError:
        raise
    except Exception as exc:
        raise FormulaError(f"Formula could not be evaluated: {exc}") from exc


def _eval(node, frame):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in frame.columns:
            raise FormulaError(f"Unknown column in formula: {node.id}")
        return pd.to_numeric(frame[node.id], errors="coerce")
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        if isinstance(node.op, ast.Pow):
            if not isinstance(node.right, ast.Constant) or not isinstance(node.right.value, (int, float)) or abs(node.right.value) > 12:
                raise FormulaError("Exponentiation requires a numeric constant between -12 and 12.")
        left, right = _eval(node.left, frame), _eval(node.right, frame)
        with np.errstate(all="ignore"):
            return _ALLOWED_BINOPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
        return _ALLOWED_UNARY[type(node.op)](_eval(node.operand, frame))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS and not node.keywords:
        args = [_eval(arg, frame) for arg in node.args]
        if not 1 <= len(args) <= 2:
            raise FormulaError("Allowed formula functions accept one or two positional arguments.")
        return _ALLOWED_FUNCS[node.func.id](*args)
    raise FormulaError("Unsupported formula syntax. Use column names, arithmetic, parentheses and approved functions only.")
