"""Arithmetic without eval(): the expression is parsed and only listed operations run."""

import ast
import math
import operator
from collections.abc import Callable

_BINARY: dict[type, Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_FUNCTIONS: dict[str, Callable[..., float]] = {
    "min": min, "max": max, "abs": abs, "round": round, "sqrt": math.sqrt,
}  # fmt: skip


class CalculatorError(Exception):
    pass


def calculate(expression: str) -> float:
    if len(expression) > 300:
        raise CalculatorError("The expression is too long")
    try:
        result = _evaluate(ast.parse(expression.strip(), mode="eval").body)
    except (SyntaxError, ZeroDivisionError, OverflowError, ValueError, TypeError) as error:
        raise CalculatorError(f"Could not calculate that: {error}") from error
    if not math.isfinite(result):
        raise CalculatorError("The result is not a finite number")
    return result


def _evaluate(node: ast.AST) -> float:
    match node:
        case ast.Constant(value=bool()):
            raise CalculatorError("Only numbers are allowed")
        case ast.Constant(value=int() | float() as value):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_evaluate(operand)
        case ast.BinOp(left=left, op=ast.Pow(), right=right):
            base, exponent = _evaluate(left), _evaluate(right)
            if abs(exponent) > 100 or abs(base) > 1e6:
                raise CalculatorError("That power is too large")
            return float(base) ** exponent
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _BINARY:
            return _BINARY[type(op)](_evaluate(left), _evaluate(right))
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in _FUNCTIONS:
            return _FUNCTIONS[name](*[_evaluate(a) for a in args])
    raise CalculatorError("Only numbers, + - * / // % **, and min, max, abs, round, sqrt work")
