"""
Safe evaluation of simple arithmetic / comparison expressions.

Never calls Python's eval/exec/compile: the expression is parsed to an AST and
walked by a small recursive evaluator that only knows a whitelist of nodes.
Variables are looked up in nested dicts only (never via getattr) and are
treated purely as data.

This module must not import Django.
"""
import ast
import operator
from decimal import Decimal, InvalidOperation

MAX_EXPRESSION_LENGTH = 1000
MAX_POW_EXPONENT = 100
MAX_POW_BASE = 10 ** 12

_RAISE = object()


class SafeEvalError(ValueError):
    """Raised when an expression is invalid, unsafe or cannot be evaluated."""


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _numeric_str_to_decimal(value):
    """Return Decimal for a numeric string, else None."""
    try:
        d = Decimal(value.strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def _to_number(value):
    """
    Coerce an operand for arithmetic. Returns (number, is_decimal).
    Numeric strings become Decimal; other strings are refused.
    """
    if isinstance(value, bool):
        return int(value), False
    if isinstance(value, Decimal):
        return value, True
    if isinstance(value, (int, float)):
        return value, False
    if isinstance(value, str):
        d = _numeric_str_to_decimal(value)
        if d is None:
            raise SafeEvalError("Arithmetic on a non-numeric string is not allowed")
        return d, True
    raise SafeEvalError(f"Unsupported operand type for arithmetic: {type(value).__name__}")


def _arith_operands(left, right):
    a, a_dec = _to_number(left)
    b, b_dec = _to_number(right)
    if a_dec or b_dec:
        if not a_dec:
            a = Decimal(str(a))
        if not b_dec:
            b = Decimal(str(b))
    return a, b


def _binop(op_type, left, right):
    a, b = _arith_operands(left, right)
    if op_type is ast.Pow:
        if abs(b) > MAX_POW_EXPONENT or abs(a) > MAX_POW_BASE:
            raise SafeEvalError("Exponentiation operands out of allowed range")
    try:
        return _BIN_OPS[op_type](a, b)
    except ZeroDivisionError:
        raise SafeEvalError("Division by zero")
    except (ArithmeticError, ValueError, TypeError) as e:
        raise SafeEvalError(f"Arithmetic error: {e}")


def _compare(op_type, left, right):
    # Compare numerically when one side is a number and the other a numeric string.
    def numeric(v):
        return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)

    if isinstance(left, str) and numeric(right):
        d = _numeric_str_to_decimal(left)
        if d is not None:
            left = d
    elif isinstance(right, str) and numeric(left):
        d = _numeric_str_to_decimal(right)
        if d is not None:
            right = d
    if isinstance(left, Decimal) and isinstance(right, float):
        right = Decimal(str(right))
    elif isinstance(right, Decimal) and isinstance(left, float):
        left = Decimal(str(left))
    try:
        return _CMP_OPS[op_type](left, right)
    except TypeError as e:
        raise SafeEvalError(f"Cannot compare values: {e}")


def _variable_path(node):
    """Return list of names for Name / Attribute-chain-ending-in-Name, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        if not isinstance(node.ctx, ast.Load):
            raise SafeEvalError("Invalid attribute access")
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
        raise SafeEvalError("Attribute access is only allowed on variable names")
    parts.append(node.id)
    parts.reverse()
    for p in parts:
        if p.startswith('_'):
            raise SafeEvalError(f"Access to '{p}' is not allowed")
    return parts


def _resolve(parts, variables, missing):
    value = variables
    for p in parts:
        if isinstance(value, dict) and p in value:
            value = value[p]
        else:
            if missing is _RAISE:
                raise SafeEvalError(f"Unknown variable: {'.'.join(parts)}")
            return missing
    return value


def _eval_node(node, variables, missing):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, variables, missing)

    if isinstance(node, ast.Constant):
        v = node.value
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        raise SafeEvalError(f"Unsupported constant: {type(v).__name__}")

    if isinstance(node, (ast.Name, ast.Attribute)):
        return _resolve(_variable_path(node), variables, missing)

    if isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type not in _BIN_OPS:
            raise SafeEvalError("Unsupported operator")
        return _binop(
            op_type,
            _eval_node(node.left, variables, missing),
            _eval_node(node.right, variables, missing),
        )

    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return not _eval_node(node.operand, variables, missing)
        op_type = type(node.op)
        if op_type not in _UNARY_OPS:
            raise SafeEvalError("Unsupported operator")
        number, _ = _to_number(_eval_node(node.operand, variables, missing))
        return _UNARY_OPS[op_type](number)

    if isinstance(node, ast.BoolOp):
        if not isinstance(node.op, (ast.And, ast.Or)):
            raise SafeEvalError("Unsupported operator")
        is_and = isinstance(node.op, ast.And)
        result = None
        for value_node in node.values:
            result = _eval_node(value_node, variables, missing)
            if is_and and not result:
                return result
            if not is_and and result:
                return result
        return result

    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, variables, missing)
        for op, comparator in zip(node.ops, node.comparators):
            op_type = type(op)
            if op_type not in _CMP_OPS:
                raise SafeEvalError("Unsupported comparison operator")
            right = _eval_node(comparator, variables, missing)
            if not _compare(op_type, left, right):
                return False
            left = right
        return True

    raise SafeEvalError(f"Unsupported expression element: {type(node).__name__}")


def safe_eval(expression, variables=None, missing=_RAISE):
    """
    Evaluate a simple expression without executing Python code.

    Args:
        expression: e.g. "form.amount * 1.1" or "a > 5 and b == 'x'"
        variables: nested dicts of data the expression may reference
        missing: value returned for unknown variables; default is to raise
    """
    if not isinstance(expression, str):
        raise SafeEvalError("Expression must be a string")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise SafeEvalError("Expression too long")
    try:
        tree = ast.parse(expression.strip(), mode='eval')
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise SafeEvalError(f"Invalid expression: {e}")
    try:
        return _eval_node(tree, variables if variables is not None else {}, missing)
    except RecursionError:
        raise SafeEvalError("Expression too deeply nested")
