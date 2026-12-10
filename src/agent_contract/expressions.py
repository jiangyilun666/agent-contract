"""A deliberately small, safe expression language for contract conditions.

Preconditions and postconditions are parsed with Python's :mod:`ast` module and
executed by a hand-written tree walker.  ``eval``, ``exec``, ``compile`` of
arbitrary code, imports, calls, lambdas and attribute writes are never used.
Only a whitelisted set of AST nodes is accepted, with hard limits on source
length, node count and nesting depth.

Supported syntax (all side-effect free)::

    order.status == "pending"
    order.amount > 0 and refund.amount <= order.amount
    status in ["pending", "paid"]
    user.role is not None
    not (retry_count >= 3)
    (price * quantity) <= budget
    present(order.cancelled) and not order.cancelled

Missing fields fail closed: reading an absent field raises
:class:`UndefinedFieldError`.  Use ``present(x)`` to explicitly check presence;
``present(x)`` is true for a field that exists even when its value is ``None``.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

MAX_SOURCE_LENGTH = 512
MAX_AST_NODES = 200
MAX_DEPTH = 24


class ExpressionError(ValueError):
    """The expression could not be parsed or is outside the safe subset."""


class EvaluationError(ValueError):
    """The expression is valid, but evaluating it against a value failed."""


class UndefinedFieldError(EvaluationError):
    """A condition read a field that is not present in the payload."""

    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(f"required field {path!r} is not present")


class _Undefined:
    """The result of reading a missing payload field."""

    __slots__ = ()

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "<undefined>"


UNDEFINED = _Undefined()

_ALLOWED_BINOPS: tuple[type[ast.operator], ...] = (
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
)
_ALLOWED_UNARYOPS: tuple[type[ast.unaryop], ...] = (ast.Not, ast.USub, ast.UAdd)
_ALLOWED_CMPOPS: tuple[type[ast.cmpop], ...] = (
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Is,
    ast.IsNot,
)
_ALLOWED_NODES: tuple[type[ast.AST], ...] = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.BinOp,
    ast.Compare,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Attribute,
    ast.Subscript,
    ast.List,
    ast.Tuple,
    ast.Call,
    *_ALLOWED_UNARYOPS,
    *_ALLOWED_BINOPS,
    *_ALLOWED_CMPOPS,
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _strict_equal(left: Any, right: Any) -> bool:
    """JSON-like equality: booleans never compare equal to integers."""

    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _contains(container: Any, value: Any) -> bool:
    """Membership with strict boolean/integer separation."""

    if isinstance(container, str):
        if not isinstance(value, str):
            raise EvaluationError("string membership requires a string value")
        return value in container
    if isinstance(container, Mapping):
        items: Any = container.keys()
    elif isinstance(container, (bytes, list, tuple, set, frozenset)):
        items = container
    else:
        raise EvaluationError("'in' requires a container on the right")
    return any(_strict_equal(value, item) for item in items)


def _validate_constant(value: Any, source: str) -> None:
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, float) and not math.isfinite(value):
            raise ExpressionError(f"non-finite number is not allowed in {source!r}")
        return
    raise ExpressionError(f"constant of type {type(value).__name__} is not allowed in {source!r}")


def _validate(
    node: ast.AST,
    source: str,
    *,
    depth: int = 0,
    counter: list[int] | None = None,
) -> None:
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > MAX_AST_NODES:
        raise ExpressionError(f"expression has more than {MAX_AST_NODES} nodes")
    if depth > MAX_DEPTH:
        raise ExpressionError(f"expression nesting exceeds {MAX_DEPTH} levels")
    if not isinstance(node, _ALLOWED_NODES):
        raise ExpressionError(
            f"AST node {type(node).__name__} is not allowed in this expression language"
        )

    if isinstance(node, ast.BoolOp) and not isinstance(node.op, (ast.And, ast.Or)):
        raise ExpressionError("only 'and' and 'or' boolean operators are allowed")
    if isinstance(node, ast.BinOp) and not isinstance(node.op, _ALLOWED_BINOPS):
        raise ExpressionError(f"binary operator {type(node.op).__name__} is not allowed")
    if isinstance(node, ast.UnaryOp) and not isinstance(node.op, _ALLOWED_UNARYOPS):
        raise ExpressionError(f"unary operator {type(node.op).__name__} is not allowed")
    if isinstance(node, ast.Compare) and any(
        not isinstance(operator, _ALLOWED_CMPOPS) for operator in node.ops
    ):
        raise ExpressionError("comparison operator is not allowed")
    if isinstance(node, ast.Name) and node.id.startswith("__"):
        raise ExpressionError(f"dunder name {node.id!r} is not allowed")
    if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
        raise ExpressionError(f"private attribute {node.attr!r} is not allowed")
    if isinstance(node, ast.Constant):
        _validate_constant(node.value, source)
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
        raise ExpressionError("slice syntax is not allowed")
    if isinstance(node, ast.Call):
        valid_present = (
            isinstance(node.func, ast.Name)
            and node.func.id == "present"
            and len(node.args) == 1
            and not node.keywords
        )
        if not valid_present:
            raise ExpressionError(
                "only present(<field>) calls are allowed in this expression language"
            )

    for child in ast.iter_child_nodes(node):
        _validate(child, source, depth=depth + 1, counter=counter)


@lru_cache(maxsize=512)
def _parse_cached(source: str) -> SafeExpression:
    if not isinstance(source, str) or not source.strip():
        raise ExpressionError("expression must be a non-empty string")
    if len(source) > MAX_SOURCE_LENGTH:
        raise ExpressionError(f"expression exceeds {MAX_SOURCE_LENGTH} characters")
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        detail = getattr(exc, "msg", str(exc))
        raise ExpressionError(f"invalid expression syntax: {detail}") from exc
    _validate(tree, source)
    return SafeExpression(source=source, tree=tree)


@dataclass(frozen=True)
class SafeExpression:
    """A parsed, immutable, side-effect-free expression."""

    source: str
    tree: ast.Expression = field(repr=False, compare=False)

    @classmethod
    def parse(cls, source: str) -> SafeExpression:
        return _parse_cached(source)

    @property
    def references(self) -> frozenset[str]:
        return frozenset(
            node.id
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Name) and node.id != "present"
        )

    def evaluate(self, bindings: Mapping[str, Any]) -> Any:
        return _Evaluator(bindings).eval(self.tree.body)

    def evaluate_bool(self, bindings: Mapping[str, Any]) -> bool:
        return bool(self.evaluate(bindings))


class _Evaluator:
    def __init__(self, bindings: Mapping[str, Any]) -> None:
        self._bindings = bindings
        self._allow_missing = 0

    def _missing(self, path: str) -> Any:
        if self._allow_missing:
            return UNDEFINED
        raise UndefinedFieldError(path)

    def eval(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self._bindings:
                return self._bindings[node.id]
            return self._missing(node.id)
        if isinstance(node, ast.Attribute):
            return self._attribute(node)
        if isinstance(node, ast.Subscript):
            return self._subscript(node)
        if isinstance(node, ast.Call):
            return self._present(node)
        if isinstance(node, ast.UnaryOp):
            return self._unary(node.op, self.eval(node.operand))
        if isinstance(node, ast.BoolOp):
            return self._boolean(node.op, node.values)
        if isinstance(node, ast.BinOp):
            return self._binary(node.op, self.eval(node.left), self.eval(node.right))
        if isinstance(node, ast.Compare):
            return self._compare(node)
        if isinstance(node, ast.List):
            return [self.eval(item) for item in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(self.eval(item) for item in node.elts)
        raise EvaluationError(f"cannot evaluate AST node {type(node).__name__}")

    def _present(self, node: ast.Call) -> bool:
        self._allow_missing += 1
        try:
            value = self.eval(node.args[0])
        finally:
            self._allow_missing -= 1
        return value is not UNDEFINED

    def _attribute(self, node: ast.Attribute) -> Any:
        value = self.eval(node.value)
        if isinstance(value, Mapping) and node.attr in value:
            return value[node.attr]
        return self._missing(ast.unparse(node))

    def _subscript(self, node: ast.Subscript) -> Any:
        value = self.eval(node.value)
        key = self.eval(node.slice)
        if isinstance(value, Mapping):
            try:
                if key in value:
                    return value[key]
            except TypeError as error:
                raise EvaluationError("mapping keys must be hashable") from error
            return self._missing(ast.unparse(node))
        if isinstance(value, (list, tuple, str)):
            if not isinstance(key, int) or isinstance(key, bool):
                raise EvaluationError("sequence indexes must be integers")
            try:
                return value[key]
            except IndexError:
                return self._missing(ast.unparse(node))
        return self._missing(ast.unparse(node))

    def _unary(self, operator: ast.unaryop, value: Any) -> Any:
        if isinstance(operator, ast.Not):
            return not bool(value)
        if not _is_number(value):
            raise EvaluationError("unary +/- requires a number")
        if isinstance(operator, ast.USub):
            return -value
        return +value

    def _boolean(self, operator: ast.boolop, values: list[ast.expr]) -> bool:
        if isinstance(operator, ast.And):
            return all(bool(self.eval(value)) for value in values)
        return any(bool(self.eval(value)) for value in values)

    def _binary(self, operator: ast.operator, left: Any, right: Any) -> Any:
        if not _is_number(left) or not _is_number(right):
            raise EvaluationError("arithmetic requires numeric operands")
        if isinstance(operator, ast.Add):
            return left + right
        if isinstance(operator, ast.Sub):
            return left - right
        if isinstance(operator, ast.Mult):
            return left * right
        if isinstance(operator, ast.Div):
            if right == 0:
                raise EvaluationError("division by zero")
            return left / right
        if isinstance(operator, ast.Mod):
            if right == 0:
                raise EvaluationError("modulo by zero")
            return left % right
        raise EvaluationError(f"unsupported binary operator {type(operator).__name__}")

    def _compare(self, node: ast.Compare) -> bool:
        left = self.eval(node.left)
        for operator, comparator in zip(node.ops, node.comparators, strict=True):
            right = self.eval(comparator)
            if not _compare_values(left, operator, right):
                return False
            left = right
        return True


def _compare_values(left: Any, operator: ast.cmpop, right: Any) -> bool:
    if left is UNDEFINED or right is UNDEFINED:
        return False
    if isinstance(operator, (ast.Is, ast.IsNot)):
        if (
            not (left is None or isinstance(left, bool))
            and right is not None
            and not isinstance(right, bool)
        ):
            raise EvaluationError("'is' is only supported for None and booleans")
        result = left is right
        return result if isinstance(operator, ast.Is) else not result
    if isinstance(operator, ast.Eq):
        return _strict_equal(left, right)
    if isinstance(operator, ast.NotEq):
        return not _strict_equal(left, right)
    if isinstance(operator, (ast.In, ast.NotIn)):
        try:
            result = _contains(right, left)
        except TypeError as error:
            raise EvaluationError("membership operands are not compatible") from error
        return result if isinstance(operator, ast.In) else not result
    if isinstance(operator, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
        numeric = _is_number(left) and _is_number(right)
        textual = isinstance(left, str) and isinstance(right, str)
        if not numeric and not textual:
            raise EvaluationError("ordering comparisons require numbers or strings")
        if isinstance(operator, ast.Lt):
            return left < right
        if isinstance(operator, ast.LtE):
            return left <= right
        if isinstance(operator, ast.Gt):
            return left > right
        return left >= right
    raise EvaluationError(f"unsupported comparison {type(operator).__name__}")


def safe_eval(source: str, bindings: Mapping[str, Any]) -> Any:
    """Parse and evaluate ``source`` in one call."""

    return SafeExpression.parse(source).evaluate(bindings)


def safe_eval_bool(source: str, bindings: Mapping[str, Any]) -> bool:
    """Parse and evaluate ``source`` as a boolean condition."""

    return SafeExpression.parse(source).evaluate_bool(bindings)


__all__ = [
    "MAX_AST_NODES",
    "MAX_DEPTH",
    "MAX_SOURCE_LENGTH",
    "UNDEFINED",
    "EvaluationError",
    "ExpressionError",
    "SafeExpression",
    "UndefinedFieldError",
    "safe_eval",
    "safe_eval_bool",
]
