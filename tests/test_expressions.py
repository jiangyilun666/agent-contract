from __future__ import annotations

import math

import pytest

from agent_contract.expressions import (
    UNDEFINED,
    EvaluationError,
    ExpressionError,
    SafeExpression,
    UndefinedFieldError,
    safe_eval,
    safe_eval_bool,
)


def evaluate(source: str, bindings: dict) -> object:
    return SafeExpression.parse(source).evaluate(bindings)


def test_nested_mapping_and_arithmetic_expression() -> None:
    expression = SafeExpression.parse(
        "order.amount > 0 and refund.amount <= order.amount and status == 'paid'"
    )
    bindings = {
        "order": {"amount": 100},
        "refund": {"amount": 25},
        "status": "paid",
    }
    assert expression.evaluate_bool(bindings) is True
    assert expression.references == {"order", "refund", "status"}


def test_missing_fields_fail_closed() -> None:
    expressions = [
        "missing",
        "missing.value",
        "missing[0]",
        "missing == None",
        "missing is None",
        "missing is not None",
        "not missing",
        "missing or fallback",
        "missing and fallback",
    ]
    for expression in expressions:
        with pytest.raises(UndefinedFieldError):
            evaluate(expression, {"fallback": True})

    assert evaluate("present(missing)", {}) is False
    assert evaluate("present(missing.value)", {}) is False
    assert evaluate("present(value)", {"value": None}) is True
    assert evaluate("not present(missing)", {}) is True
    assert evaluate("present(order.cancelled) and not order.cancelled", {"order": {}}) is False
    assert (
        evaluate(
            "present(order.cancelled) and not order.cancelled",
            {"order": {"cancelled": False}},
        )
        is True
    )


def test_attribute_and_subscript_resolution() -> None:
    bindings = {
        "order": {"status": "pending", "items": [{"sku": "A"}, {"sku": "B"}]},
        "key": "status",
        "mapping": {"x": 1},
    }
    assert evaluate("order.status == 'pending'", bindings) is True
    assert evaluate("order['status'] == 'pending'", bindings) is True
    assert evaluate("order.items[1].sku == 'B'", bindings) is True
    assert evaluate("order.items[-1].sku == 'B'", bindings) is True
    assert evaluate("order[key] == 'pending'", bindings) is True
    with pytest.raises(UndefinedFieldError):
        evaluate("order.items[9]", bindings)
    assert evaluate("mapping.x", bindings) == 1


def test_sequence_subscript_requires_integer() -> None:
    with pytest.raises(EvaluationError):
        evaluate("items['x']", {"items": [1, 2]})
    with pytest.raises(UndefinedFieldError):
        evaluate("items[0]", {"items": {"not": "a list"}})


def test_boolean_operators_short_circuit() -> None:
    assert evaluate("True and True and False", {}) is False
    assert evaluate("False or False or True", {}) is True
    assert evaluate("not False", {}) is True
    assert evaluate("flag and (count > 2)", {"flag": True, "count": 3}) is True
    assert evaluate("flag or missing.deep", {"flag": True}) is True
    assert evaluate("flag and missing.deep", {"flag": False}) is False


def test_arithmetic_operators_and_failures() -> None:
    assert (
        evaluate("(price * quantity) <= budget", {"price": 3, "quantity": 4, "budget": 12}) is True
    )
    assert evaluate("10 % 3", {}) == 1
    assert evaluate("-(2 + 3)", {}) == -5
    assert evaluate("+5", {}) == 5
    with pytest.raises(EvaluationError):
        evaluate("1 / 0", {})
    with pytest.raises(EvaluationError):
        evaluate("1 % 0", {})
    with pytest.raises(EvaluationError):
        evaluate("'a' + 'b'", {})
    with pytest.raises(EvaluationError):
        evaluate("-True", {})


def test_ordering_and_chained_comparisons() -> None:
    assert evaluate("1 < 2 < 3", {}) is True
    assert evaluate("1 < 2 > 3", {}) is False
    assert evaluate("'a' < 'b'", {}) is True
    with pytest.raises(EvaluationError):
        evaluate("1 < 'a'", {})
    with pytest.raises(EvaluationError):
        evaluate("True < False", {})


def test_membership_operators() -> None:
    assert evaluate("status in ['pending', 'paid']", {"status": "paid"}) is True
    assert evaluate("status not in ('cancelled',)", {"status": "paid"}) is True
    assert evaluate("3 in [1, 2, 3]", {}) is True
    assert evaluate("'1' in '123'", {}) is True
    with pytest.raises(EvaluationError):
        evaluate("1 in 5", {})
    with pytest.raises(EvaluationError):
        evaluate("1 in '123'", {})


def test_identity_checks() -> None:
    assert evaluate("value is None", {"value": None}) is True
    assert evaluate("value is not None", {"value": 0}) is True
    assert evaluate("flag is True", {"flag": True}) is True
    assert evaluate("flag is not False", {"flag": True}) is True
    with pytest.raises(EvaluationError):
        evaluate("value is 'x'", {"value": "x"})


def test_evaluator_handles_lists_and_tuples() -> None:
    assert evaluate("value in [1, 2]", {"value": 2}) is True
    assert evaluate("(value, 2) == (1, 2)", {"value": 1}) is True


def test_parse_rejects_unsafe_ast_nodes() -> None:
    unsafe = [
        "__import__('os').system('id')",
        "open('x')",
        "(lambda: 1)()",
        "[x for x in y]",
        "{'a': 1}",
        "f'{x}'",
        "x[1:2]",
        "x._private",
        "__private",
        "b'bytes'",
        "1j",
        "1e999",
    ]
    for source in unsafe:
        with pytest.raises(ExpressionError):
            SafeExpression.parse(source)


def test_parse_limits() -> None:
    with pytest.raises(ExpressionError):
        SafeExpression.parse("")
    with pytest.raises(ExpressionError):
        SafeExpression.parse("x" + " " * 600)
    with pytest.raises(ExpressionError):
        SafeExpression.parse("x" + "+x" * 150)
    with pytest.raises(ExpressionError):
        SafeExpression.parse("not (" * 30 + "x" + ")" * 30)
    with pytest.raises(ExpressionError):
        SafeExpression.parse(5)  # type: ignore[arg-type]


def test_parse_cache_and_helpers() -> None:
    first = SafeExpression.parse("x == 1")
    second = SafeExpression.parse("x == 1")
    assert first is second
    assert safe_eval("x + 1", {"x": 2}) == 3
    assert safe_eval_bool("x == 1", {"x": 1}) is True
    assert SafeExpression.parse("x").evaluate_bool({"x": 0}) is False
    assert math.isfinite(safe_eval("1.5 + 1", {}))  # type: ignore[arg-type]


def test_undefined_repr_and_extra_operators() -> None:
    assert repr(UNDEFINED) == "<undefined>"
    assert evaluate("5 - 2", {}) == 3
    assert evaluate("10 / 2", {}) == 5
    assert evaluate("2 * 3 + 1", {}) == 7
    assert evaluate("2 >= 1", {}) is True
    assert evaluate("1 != 2", {}) is True
    assert evaluate("False or False", {}) is False
    with pytest.raises(UndefinedFieldError):
        evaluate("x.y", {"x": 5})
    with pytest.raises(UndefinedFieldError):
        evaluate("x[0]", {"x": 5})


def test_unallowed_unary_and_binary_operators() -> None:
    with pytest.raises(ExpressionError):
        SafeExpression.parse("~x")
    with pytest.raises(ExpressionError):
        SafeExpression.parse("x @ y")


def test_mapping_keys_must_be_hashable() -> None:
    with pytest.raises(EvaluationError):
        evaluate("value[key]", {"value": {"a": 1}, "key": ["a"]})


def test_booleans_are_not_integers() -> None:
    assert evaluate("True == 1", {}) is False
    assert evaluate("1 == True", {}) is False
    assert evaluate("True in [1]", {}) is False
    assert evaluate("1 in [True]", {}) is False
    assert evaluate("1.0 == 1", {}) is True
    assert evaluate("True != 1", {}) is True


def test_ast_node_limit_is_enforced() -> None:
    source = "[" + ",".join("1" for _ in range(210)) + "]"
    with pytest.raises(ExpressionError) as excinfo:
        SafeExpression.parse(source)
    assert "more than" in str(excinfo.value)


def test_present_call_is_the_only_allowed_call() -> None:
    assert SafeExpression.parse("present(x)").references == frozenset({"x"})
    for source in ("present()", "present(x, y)", "present(x=1)", "other(x)"):
        with pytest.raises(ExpressionError):
            SafeExpression.parse(source)
