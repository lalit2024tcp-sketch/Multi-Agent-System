"""Safe exact arithmetic using a strict Python AST allowlist (never eval)."""

import ast
import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction

MAX_AST_NODES = 50
MAX_ABS_EXPONENT = 10


class CalculatorInputError(Exception):
    """Expression is malformed, unsupported, or mathematically invalid."""


def _evaluate(node: ast.AST, source: str) -> Fraction:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise CalculatorInputError("Only decimal numbers are supported")
        if isinstance(node.value, float) and not math.isfinite(node.value):
            raise CalculatorInputError("Number must be finite")
        literal = ast.get_source_segment(source, node)
        try:
            number = Decimal(literal)
        except (InvalidOperation, TypeError):
            raise CalculatorInputError("Invalid number") from None
        if not number.is_finite():
            raise CalculatorInputError("Number must be finite")
        return Fraction(number)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate(node.operand, source)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow)):
        left = _evaluate(node.left, source)
        right = _evaluate(node.right, source)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise CalculatorInputError("Division by zero")
            return left / right
        if isinstance(node.op, ast.Mod):
            if right == 0:
                raise CalculatorInputError("Modulo by zero")
            return left % right
        if right.denominator != 1 or abs(right.numerator) > MAX_ABS_EXPONENT:
            raise CalculatorInputError("Exponent must be an integer between -10 and 10")
        if left == 0 and right < 0:
            raise CalculatorInputError("Zero cannot be raised to a negative exponent")
        return left ** right.numerator
    raise CalculatorInputError("Unsupported expression")


def calculate(expression: str) -> str:
    """Evaluate the allowed arithmetic expression and return its exact value."""
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError, MemoryError):
        raise CalculatorInputError("Malformed expression") from None
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise CalculatorInputError("Expression is too complex")
    try:
        return str(_evaluate(tree.body, expression))
    except CalculatorInputError:
        raise
    except (ArithmeticError, OverflowError, ValueError, MemoryError):
        raise CalculatorInputError("Calculation is invalid") from None
