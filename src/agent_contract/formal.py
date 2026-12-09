"""Formal, conservative contradiction detection for contract conditions.

Conditions are converted to disjunctive normal form (DNF) and checked with a
small domain solver.  The checker only reports a contradiction when it can
prove unsatisfiability; unsupported constructs are skipped rather than guessed,
so it never invents a conflict.

Compared phases for every matched message:

* provider ``preconditions`` vs consumer ``preconditions``
* provider ``preconditions`` vs consumer ``postconditions``
* provider ``postconditions`` vs consumer ``postconditions``

The second comparison covers the classic handshake bug where one side requires
``status == "A"`` while the other promises ``status == "B"``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

from .expressions import ExpressionError, SafeExpression
from .matching import MatchResult
from .model import AgentContract, MessageSpec

_MAX_BRANCHES = 64
_MAX_FACTS = 32

_OPPOSITES = {
    "==": "!=",
    "!=": "==",
    "<": ">=",
    "<=": ">",
    ">": "<=",
    ">=": "<",
    "in": "not in",
    "not in": "in",
    "truthy:true": "truthy:false",
    "truthy:false": "truthy:true",
}

_FLIPPED = {
    "==": "==",
    "!=": "!=",
    "<": ">",
    "<=": ">=",
    ">": "<",
    ">=": "<=",
    "in": "not in",
    "not in": "in",
}


class _Unsupported(Exception):
    pass


@dataclass(frozen=True)
class Operand:
    """Either a variable path or a literal value."""

    kind: str
    value: Any


@dataclass(frozen=True)
class Fact:
    left: Operand
    op: str
    right: Operand


@dataclass(frozen=True)
class Contradiction:
    """A provable logical conflict between one provider and one consumer clause."""

    semantic_key: str
    provider_phase: str
    provider_expression: str
    provider_pointer: str
    consumer_phase: str
    consumer_expression: str
    consumer_pointer: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "semantic_key": self.semantic_key,
            "provider_phase": self.provider_phase,
            "provider_expression": self.provider_expression,
            "provider_pointer": self.provider_pointer,
            "consumer_phase": self.consumer_phase,
            "consumer_expression": self.consumer_expression,
            "consumer_pointer": self.consumer_pointer,
            "reason": self.reason,
        }


class LogicalContradictionError(Exception):
    """Raised by :func:`assert_consistent` when conditions cannot both hold."""

    def __init__(self, contradictions: tuple[Contradiction, ...]) -> None:
        self.contradictions = contradictions
        if contradictions:
            first = contradictions[0]
            message = (
                f"logical contradiction on {first.semantic_key!r}: "
                f"provider {first.provider_phase} "
                f"{first.provider_expression!r} conflicts with consumer "
                f"{first.consumer_phase} {first.consumer_expression!r}"
            )
        else:
            message = "no logical contradiction"
        super().__init__(message)


def _render(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_render(node.value)}.{node.attr}"
    if isinstance(node, ast.Subscript):
        return f"{_render(node.value)}[{_render(node.slice)}]"
    if isinstance(node, ast.Constant):
        return repr(node.value)
    raise _Unsupported(type(node).__name__)


def _operand(node: ast.AST) -> Operand:
    if isinstance(node, ast.Constant):
        return Operand("const", node.value)
    if isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)):
        return Operand("var", _render(node))
    raise _Unsupported(type(node).__name__)


def _collection(node: ast.AST) -> tuple[Any, ...]:
    if not isinstance(node, (ast.List, ast.Tuple)):
        raise _Unsupported("membership requires a list or tuple literal")
    values: list[Any] = []
    for element in node.elts:
        if not isinstance(element, ast.Constant):
            raise _Unsupported("membership literals must be constants")
        values.append(element.value)
    return tuple(values)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _strict_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _opposite_op(op: str) -> str:
    opposite = _OPPOSITES.get(op)
    if opposite is None:
        raise _Unsupported(f"no opposite for {op}")
    return opposite


def _flip_op(op: str) -> str:
    flipped = _FLIPPED.get(op)
    if flipped is None:
        raise _Unsupported(f"no flip for {op}")
    return flipped


def _compare_op(operator: ast.cmpop) -> str:
    if isinstance(operator, ast.Eq):
        return "=="
    if isinstance(operator, ast.NotEq):
        return "!="
    if isinstance(operator, ast.Lt):
        return "<"
    if isinstance(operator, ast.LtE):
        return "<="
    if isinstance(operator, ast.Gt):
        return ">"
    if isinstance(operator, ast.GtE):
        return ">="
    if isinstance(operator, ast.In):
        return "in"
    if isinstance(operator, ast.NotIn):
        return "not in"
    raise _Unsupported(type(operator).__name__)


def _facts_for_compare(node: ast.Compare) -> list[Fact]:
    if len(node.ops) != 1:
        raise _Unsupported("chained comparisons are not used by the solver")
    operator = node.ops[0]
    right_node = node.comparators[0]

    if isinstance(operator, (ast.Is, ast.IsNot)):
        if not isinstance(right_node, ast.Constant):
            raise _Unsupported("'is' requires a literal on the right")
        op = "==" if isinstance(operator, ast.Is) else "!="
    else:
        op = _compare_op(operator)

    if op in ("in", "not in"):
        if not isinstance(node.left, (ast.Name, ast.Attribute, ast.Subscript)):
            raise _Unsupported("membership requires a variable on the left")
        return [Fact(_operand(node.left), op, Operand("set", _collection(right_node)))]

    left = _operand(node.left)
    right = _operand(right_node)
    if left.kind == "const" and right.kind == "const":
        raise _Unsupported("constant comparisons are handled before facts")
    if left.kind == "const":
        left, right = right, left
        op = _flip_op(op)
    if (
        op in ("<", "<=", ">", ">=")
        and right.kind == "const"
        and not (_is_number(right.value) or isinstance(right.value, str))
    ):
        raise _Unsupported("ordering requires a number or string literal")
    return [Fact(left, op, right)]


def _combine_and(branch_groups: list[list[list[Fact]]]) -> list[list[Fact]]:
    result: list[list[Fact]] = [[]]
    for branches in branch_groups:
        combined: list[list[Fact]] = []
        for left_branch in result:
            for right_branch in branches:
                if len(left_branch) + len(right_branch) > _MAX_FACTS:
                    raise _Unsupported("too many facts in a conjunction")
                combined.append(left_branch + right_branch)
                if len(combined) > _MAX_BRANCHES:
                    raise _Unsupported("too many disjunctive branches")
        result = combined
        if not result:
            return []
    return result


def _membership_holds(left: Any, collection: Any) -> bool:
    if isinstance(collection, str):
        if not isinstance(left, str):
            raise _Unsupported("string membership requires a string value")
        return left in collection
    if isinstance(collection, (bytes, list, tuple, set, frozenset)):
        return any(_strict_equal(left, item) for item in collection)
    raise _Unsupported("membership requires a string or sequence literal")


def _constant_compare_nodes(left_node: ast.AST, operator: ast.cmpop, right_node: ast.AST) -> bool:
    if not isinstance(left_node, ast.Constant) or not isinstance(right_node, ast.Constant):
        raise _Unsupported("operands are not both constants")
    left = left_node.value
    right = right_node.value
    if isinstance(operator, (ast.Is, ast.IsNot)):
        result = left is right
        return result if isinstance(operator, ast.Is) else not result
    if isinstance(operator, (ast.In, ast.NotIn)):
        try:
            result = _membership_holds(left, right)
        except TypeError as error:
            raise _Unsupported("incompatible membership constants") from error
        return result if isinstance(operator, ast.In) else not result
    op = _compare_op(operator)
    fact = Fact(Operand("const", left), op, Operand("const", right))
    return _constant_fact_holds(fact)


def _dnf(node: ast.AST, *, negate: bool = False) -> list[list[Fact]]:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        truth = node.value if not negate else not node.value
        return [[]] if truth else []
    if isinstance(node, ast.Name):
        return [[Fact(_operand(node), f"truthy:{str(not negate).lower()}", Operand("const", True))]]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _dnf(node.operand, negate=not negate)
    if isinstance(node, ast.BoolOp):
        and_mode = isinstance(node.op, ast.And) != negate
        groups = [_dnf(value, negate=negate) for value in node.values]
        if and_mode:
            return _combine_and(groups)
        result: list[list[Fact]] = []
        for branches in groups:
            result.extend(branches)
            if len(result) > _MAX_BRANCHES:
                raise _Unsupported("too many disjunctive branches")
        return result
    if isinstance(node, ast.Compare):
        if (
            len(node.ops) == 1
            and isinstance(node.left, ast.Constant)
            and isinstance(node.comparators[0], ast.Constant)
        ):
            truth = _constant_compare_nodes(node.left, node.ops[0], node.comparators[0])
            if negate:
                truth = not truth
            return [[]] if truth else []
        if negate:
            facts = _facts_for_compare(node)
            if len(facts) != 1:
                raise _Unsupported("cannot negate this comparison")
            fact = facts[0]
            return [[Fact(fact.left, _opposite_op(fact.op), fact.right)]]
        return [_facts_for_compare(node)]
    raise _Unsupported(type(node).__name__)


def _constant_fact_holds(fact: Fact) -> bool:
    left = fact.left.value
    right = fact.right.value
    if fact.op == "==":
        return _strict_equal(left, right)
    if fact.op == "!=":
        return not _strict_equal(left, right)
    if fact.op in ("in", "not in"):
        try:
            result = _membership_holds(left, fact.right.value)
        except TypeError as error:
            raise _Unsupported("incompatible membership constants") from error
        return result if fact.op == "in" else not result
    if not (_is_number(left) and _is_number(right)) and not (
        isinstance(left, str) and isinstance(right, str)
    ):
        raise _Unsupported("incomparable constants")
    if fact.op == "<":
        return left < right
    if fact.op == "<=":
        return left <= right
    if fact.op == ">":
        return left > right
    if fact.op == ">=":
        return left >= right
    raise _Unsupported(fact.op)


@dataclass
class _Domain:
    eq: list[Any]
    neq: list[Any]
    allowed: tuple[Any, ...] | None
    lower: tuple[Any, bool] | None
    upper: tuple[Any, bool] | None
    truthy: bool | None

    def add_equal(self, value: Any) -> bool:
        for existing in self.eq:
            return _strict_equal(existing, value)
        self.eq.append(value)
        return True

    def add_not_equal(self, value: Any) -> bool:
        if any(_strict_equal(existing, value) for existing in self.eq):
            return False
        self.neq.append(value)
        return True

    def add_allowed(self, values: tuple[Any, ...]) -> bool:
        if self.allowed is None:
            self.allowed = values
        else:
            self.allowed = tuple(
                value
                for value in self.allowed
                if any(_strict_equal(value, other) for other in values)
            )
        return bool(self.allowed)

    def add_lower(self, value: Any, strict: bool) -> None:
        if self.lower is None or value > self.lower[0]:
            self.lower = (value, strict)
        elif _strict_equal(value, self.lower[0]):
            self.lower = (value, self.lower[1] or strict)

    def add_upper(self, value: Any, strict: bool) -> None:
        if self.upper is None or value < self.upper[0]:
            self.upper = (value, strict)
        elif _strict_equal(value, self.upper[0]):
            self.upper = (value, self.upper[1] or strict)

    def satisfiable(self) -> bool:
        if len(self.eq) > 1:
            return False
        value = self.eq[0] if self.eq else None
        if self.eq:
            if any(_strict_equal(value, other) for other in self.neq):
                return False
            if self.allowed is not None and not any(
                _strict_equal(value, item) for item in self.allowed
            ):
                return False
            if self.truthy is not None and bool(value) != self.truthy:
                return False
        if self.allowed is not None:
            if not self.allowed:
                return False
            if all(any(_strict_equal(item, other) for other in self.neq) for item in self.allowed):
                return False
            if self.truthy is not None and not any(
                bool(item) == self.truthy for item in self.allowed
            ):
                return False
        if self.lower is not None and self.upper is not None:
            low, low_strict = self.lower
            high, high_strict = self.upper
            if low > high:
                return False
            if _strict_equal(low, high) and (low_strict or high_strict):
                return False
        if self.eq and self.lower is not None and _is_number(value):
            low, low_strict = self.lower
            if _is_number(low) and (value < low or (_strict_equal(value, low) and low_strict)):
                return False
        if self.eq and self.upper is not None and _is_number(value):
            high, high_strict = self.upper
            if _is_number(high) and (value > high or (_strict_equal(value, high) and high_strict)):
                return False
        return True


def _canonical_var_var(left: str, right: str, op: str) -> tuple[str, str, str]:
    if left > right:
        return right, left, _flip_op(op)
    return left, right, op


def conjunction_satisfiable(facts: list[Fact]) -> bool:
    """Return ``True`` unless the conjunction is provably unsatisfiable."""

    domains: dict[str, _Domain] = {}
    var_var: set[tuple[str, str, str]] = set()

    for fact in facts:
        if fact.left.kind == "const" and fact.right.kind == "const":
            try:
                if not _constant_fact_holds(fact):
                    return False
            except _Unsupported:
                continue
            continue

        if fact.left.kind == "var" and fact.right.kind == "var":
            if fact.op not in ("==", "!=", "<", "<=", ">", ">="):
                continue
            canonical = _canonical_var_var(fact.left.value, fact.right.value, fact.op)
            opposite = (canonical[0], canonical[1], _opposite_op(canonical[2]))
            if opposite in var_var:
                return False
            var_var.add(canonical)
            continue

        if fact.left.kind != "var":
            continue
        domain = domains.setdefault(
            fact.left.value,
            _Domain(eq=[], neq=[], allowed=None, lower=None, upper=None, truthy=None),
        )
        if fact.op == "in" and fact.right.kind == "set":
            if not domain.add_allowed(fact.right.value):
                return False
        elif fact.op == "not in" and fact.right.kind == "set":
            for item in fact.right.value:
                if not domain.add_not_equal(item):
                    return False
        elif fact.right.kind == "const":
            if fact.op == "==":
                if not domain.add_equal(fact.right.value):
                    return False
            elif fact.op == "!=":
                if not domain.add_not_equal(fact.right.value):
                    return False
            elif fact.op in ("<", "<=", ">", ">="):
                value = fact.right.value
                if not (_is_number(value) and not isinstance(value, bool)):
                    continue
                if fact.op == "<":
                    domain.add_upper(value, strict=True)
                elif fact.op == "<=":
                    domain.add_upper(value, strict=False)
                elif fact.op == ">":
                    domain.add_lower(value, strict=True)
                else:
                    domain.add_lower(value, strict=False)
            elif fact.op.startswith("truthy:"):
                expected = fact.op.endswith("true")
                if domain.truthy is not None and domain.truthy != expected:
                    return False
                domain.truthy = expected

    return all(domain.satisfiable() for domain in domains.values())


def conditions_contradict(provider_expression: str, consumer_expression: str) -> bool:
    """Return ``True`` only when the two expressions cannot both hold."""

    try:
        provider_dnf = _dnf(SafeExpression.parse(provider_expression).tree.body)
        consumer_dnf = _dnf(SafeExpression.parse(consumer_expression).tree.body)
    except (ExpressionError, _Unsupported):
        return False
    if not provider_dnf or not consumer_dnf:
        return True
    for provider_branch in provider_dnf:
        for consumer_branch in consumer_dnf:
            if conjunction_satisfiable(provider_branch + consumer_branch):
                return False
    return True


def find_contradictions(
    provider: AgentContract, consumer: AgentContract, match: MatchResult
) -> tuple[Contradiction, ...]:
    """Find provable logical conflicts for every matched message pair."""

    contradictions: list[Contradiction] = []
    phase_pairs = (
        ("preconditions", "preconditions"),
        ("preconditions", "postconditions"),
        ("postconditions", "postconditions"),
    )
    for pair in match.pairs:
        provider_message = pair.provider_message
        consumer_message = pair.consumer_message
        for provider_phase, consumer_phase in phase_pairs:
            provider_conditions = getattr(provider_message, provider_phase)
            consumer_conditions = getattr(consumer_message, consumer_phase)
            for provider_index, provider_expression in enumerate(provider_conditions):
                for consumer_index, consumer_expression in enumerate(consumer_conditions):
                    if not conditions_contradict(provider_expression, consumer_expression):
                        continue
                    contradictions.append(
                        Contradiction(
                            semantic_key=pair.semantic_key,
                            provider_phase=provider_phase,
                            provider_expression=provider_expression,
                            provider_pointer=(
                                f"{provider_message.source_path}/{provider_phase}/{provider_index}"
                            ),
                            consumer_phase=consumer_phase,
                            consumer_expression=consumer_expression,
                            consumer_pointer=(
                                f"{consumer_message.source_path}/{consumer_phase}/{consumer_index}"
                            ),
                            reason=(
                                f"provider {provider_phase} and consumer "
                                f"{consumer_phase} cannot both hold"
                            ),
                        )
                    )
    return tuple(contradictions)


def assert_consistent(provider: AgentContract, consumer: AgentContract, match: MatchResult) -> None:
    """Raise :class:`LogicalContradictionError` on the first proven conflict."""

    contradictions = find_contradictions(provider, consumer, match)
    if contradictions:
        raise LogicalContradictionError(contradictions)


def message_conditions(message: MessageSpec, phase: str) -> tuple[str, ...]:
    """Small helper used by tests and adapters to read one phase safely."""

    return getattr(message, phase)


__all__ = [
    "Contradiction",
    "LogicalContradictionError",
    "assert_consistent",
    "conditions_contradict",
    "conjunction_satisfiable",
    "find_contradictions",
    "message_conditions",
]
