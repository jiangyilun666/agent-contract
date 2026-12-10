from __future__ import annotations

import ast as _ast

import pytest

import agent_contract.formal as formal
import agent_contract.rules as agent_rules
from agent_contract.formal import (
    Contradiction,
    Fact,
    LogicalContradictionError,
    Operand,
    assert_consistent,
    conditions_contradict,
    conjunction_satisfiable,
    find_contradictions,
    message_conditions,
)
from agent_contract.matching import match_contracts
from conftest import make_contract, make_message


@pytest.mark.parametrize(
    ("provider", "consumer", "expected"),
    [
        ("status == 'A'", "status == 'B'", True),
        ("status == 'A'", "status == 'A'", False),
        ("status != 'A'", "status == 'A'", True),
        ("status != 'A'", "status != 'A'", False),
        ("x == 1 and x == 2", "x == 1", True),
        ("x > 10", "x <= 5", True),
        ("x >= 5", "x < 5", True),
        ("x > 5", "x >= 5", False),
        ("x in [1, 2]", "x == 3", True),
        ("x in [1, 2]", "x in [2, 3]", False),
        ("x in [1]", "x in [2]", True),
        ("x not in [1, 2]", "x == 1", True),
        ("x is None", "x is not None", True),
        ("x == None", "x is not None", True),
        ("flag", "not flag", True),
        ("flag", "flag", False),
        ("status == 'A' or status == 'B'", "status == 'C'", True),
        ("status == 'A' or status == 'B'", "status == 'B'", False),
        ("x == 1 and y == 2", "x == 3", True),
        ("x == 1", "y == 2", False),
        ("refund.amount <= order.amount", "refund.amount > order.amount", True),
        ("refund.amount <= order.amount", "refund.amount <= order.amount", False),
        ("x + 1 > 2", "x == 0", False),
        ("0 <= x < 10", "x == 20", False),
        ("1 == 2", "x == 1", True),
        ("True", "False", True),
        ("x == True", "x == 1", True),
        ("not (x == 1 or y == 2)", "x == 1", True),
        ("not (x == 1 and y == 2)", "x == 1", False),
    ],
)
def test_conditions_contradict(provider: str, consumer: str, expected: bool) -> None:
    assert conditions_contradict(provider, consumer) is expected


def test_conjunction_satisfiable_with_facts() -> None:
    x_equal_one = Fact(Operand("var", "x"), "==", Operand("const", 1))
    x_not_one = Fact(Operand("var", "x"), "!=", Operand("const", 1))
    x_in_two = Fact(Operand("var", "x"), "in", Operand("set", (2, 3)))
    assert conjunction_satisfiable([x_equal_one]) is True
    assert conjunction_satisfiable([x_equal_one, x_not_one]) is False
    assert conjunction_satisfiable([x_equal_one, x_in_two]) is False


def contract_pair(provider_message, consumer_message):
    provider = make_contract([provider_message], name="provider")
    consumer = make_contract([consumer_message], name="consumer", source_ref="consumer.json")
    match = match_contracts(provider, consumer)
    return provider, consumer, match


def test_find_contradictions_between_pre_and_post() -> None:
    provider, consumer, match = contract_pair(
        make_message("order.create", preconditions=("order.status == 'A'",)),
        make_message(
            "order.create",
            direction="consume",
            postconditions=("order.status == 'B'",),
        ),
    )
    contradictions = find_contradictions(provider, consumer, match)
    assert len(contradictions) == 1
    contradiction = contradictions[0]
    assert contradiction.semantic_key == "order.create"
    assert contradiction.provider_phase == "preconditions"
    assert contradiction.consumer_phase == "postconditions"
    assert contradiction.provider_pointer == "/messages/0/preconditions/0"
    assert contradiction.consumer_pointer == "/messages/0/postconditions/0"
    assert contradiction.to_dict()["provider_expression"] == "order.status == 'A'"

    with pytest.raises(LogicalContradictionError) as excinfo:
        assert_consistent(provider, consumer, match)
    assert excinfo.value.contradictions == contradictions
    assert "order.create" in str(excinfo.value)


def test_contradictions_between_preconditions_and_postconditions() -> None:
    provider, consumer, match = contract_pair(
        make_message(
            "order.create",
            preconditions=("x == 1", "y == 1"),
            postconditions=("z == 1",),
        ),
        make_message(
            "order.create",
            direction="consume",
            preconditions=("x == 2",),
            postconditions=("z == 2",),
        ),
    )
    contradictions = find_contradictions(provider, consumer, match)
    phases = {(item.provider_phase, item.consumer_phase) for item in contradictions}
    assert phases == {
        ("preconditions", "preconditions"),
        ("postconditions", "postconditions"),
    }
    # y == 1 and z == 1 have no consumer counterpart; only x and z conflict.
    assert len(contradictions) == 2


def test_no_contradiction_is_reported_for_compatible_conditions() -> None:
    provider, consumer, match = contract_pair(
        make_message("order.create", preconditions=("x > 0",)),
        make_message(
            "order.create",
            direction="consume",
            preconditions=("x > 1",),
        ),
    )
    assert find_contradictions(provider, consumer, match) == ()
    assert_consistent(provider, consumer, match)


def test_multiple_contradictions_are_all_reported() -> None:
    provider, consumer, match = contract_pair(
        make_message(
            "order.create",
            preconditions=("status == 'A'", "amount > 10"),
        ),
        make_message(
            "order.create",
            direction="consume",
            postconditions=("status == 'B'", "amount <= 5"),
        ),
    )
    contradictions = find_contradictions(provider, consumer, match)
    assert len(contradictions) == 2
    assert {item.provider_pointer for item in contradictions} == {
        "/messages/0/preconditions/0",
        "/messages/0/preconditions/1",
    }


def test_contradiction_dataclass_shape() -> None:
    contradiction = Contradiction(
        semantic_key="key",
        provider_phase="preconditions",
        provider_expression="x == 1",
        provider_pointer="/p",
        consumer_phase="postconditions",
        consumer_expression="x == 2",
        consumer_pointer="/c",
        reason="cannot both hold",
    )
    assert contradiction.to_dict() == {
        "semantic_key": "key",
        "provider_phase": "preconditions",
        "provider_expression": "x == 1",
        "provider_pointer": "/p",
        "consumer_phase": "postconditions",
        "consumer_expression": "x == 2",
        "consumer_pointer": "/c",
        "reason": "cannot both hold",
    }


def test_message_conditions_helper() -> None:
    message = make_message("key", preconditions=("x == 1",))
    assert message_conditions(message, "preconditions") == ("x == 1",)
    assert message_conditions(message, "postconditions") == ()


def test_render_and_operand_cover_ast_shapes() -> None:
    assert formal._render(_ast.parse("x", mode="eval").body) == "x"
    assert formal._render(_ast.parse("x.y", mode="eval").body) == "x.y"
    assert formal._render(_ast.parse("x[0]", mode="eval").body) == "x[0]"
    assert formal._render(_ast.parse("1", mode="eval").body) == "1"
    with pytest.raises(formal._Unsupported):
        formal._render(_ast.parse("f()", mode="eval").body)

    assert formal._operand(_ast.parse("1", mode="eval").body) == Operand("const", 1)
    assert formal._operand(_ast.parse("x", mode="eval").body) == Operand("var", "x")
    assert formal._operand(_ast.parse("x.y", mode="eval").body) == Operand("var", "x.y")
    assert formal._operand(_ast.parse("x[0]", mode="eval").body) == Operand("var", "x[0]")
    with pytest.raises(formal._Unsupported):
        formal._operand(_ast.parse("f()", mode="eval").body)


def test_collection_helpers() -> None:
    assert formal._collection(_ast.parse("[1, 2]", mode="eval").body) == (1, 2)
    assert formal._collection(_ast.parse("(1, 2)", mode="eval").body) == (1, 2)
    with pytest.raises(formal._Unsupported):
        formal._collection(_ast.parse("x", mode="eval").body)
    with pytest.raises(formal._Unsupported):
        formal._collection(_ast.parse("[x]", mode="eval").body)


def test_operator_helpers() -> None:
    assert formal._opposite_op("==") == "!="
    assert formal._opposite_op("truthy:true") == "truthy:false"
    with pytest.raises(formal._Unsupported):
        formal._opposite_op("unknown")
    assert formal._flip_op("<") == ">"
    with pytest.raises(formal._Unsupported):
        formal._flip_op("unknown")
    for source, expected in [
        ("x == 1", "=="),
        ("x != 1", "!="),
        ("x < 1", "<"),
        ("x <= 1", "<="),
        ("x > 1", ">"),
        ("x >= 1", ">="),
        ("x in [1]", "in"),
        ("x not in [1]", "not in"),
    ]:
        node = _ast.parse(source, mode="eval").body
        assert isinstance(node, _ast.Compare)
        assert formal._compare_op(node.ops[0]) == expected
    with pytest.raises(formal._Unsupported):
        formal._compare_op(_ast.Is())


def test_facts_for_compare_unsupported_paths() -> None:
    unsupported = [
        "0 < x < 3",
        "x is y",
        "'a' in ['a']",
        "x < True",
    ]
    for source in unsupported:
        node = _ast.parse(source, mode="eval").body
        assert isinstance(node, _ast.Compare)
        with pytest.raises(formal._Unsupported):
            formal._facts_for_compare(node)


def test_constant_compare_nodes() -> None:
    assert formal._constant_compare_nodes(_ast.Constant(1), _ast.Eq(), _ast.Constant(1))
    assert not formal._constant_compare_nodes(_ast.Constant(1), _ast.Eq(), _ast.Constant(2))
    assert formal._constant_compare_nodes(_ast.Constant(1), _ast.Is(), _ast.Constant(1))
    with pytest.raises(formal._Unsupported):
        formal._constant_compare_nodes(_ast.Name(id="x"), _ast.Eq(), _ast.Constant(1))
    with pytest.raises(formal._Unsupported):
        formal._constant_compare_nodes(_ast.Constant(1), _ast.In(), _ast.Constant(5))


def test_dnf_edge_branches() -> None:
    assert formal._dnf(_ast.parse("True", mode="eval").body) == [[]]
    assert formal._dnf(_ast.parse("False", mode="eval").body) == []
    assert formal._dnf(_ast.parse("not True", mode="eval").body) == []
    assert formal._dnf(_ast.parse("1 == 2", mode="eval").body) == []
    assert formal._dnf(_ast.parse("not (1 == 2)", mode="eval").body) == [[]]
    with pytest.raises(formal._Unsupported):
        formal._dnf(_ast.parse("not (0 < x < 3)", mode="eval").body)
    with pytest.raises(formal._Unsupported):
        formal._dnf(_ast.parse("f()", mode="eval").body)


def test_combine_and_limits() -> None:
    many_groups = [[[Fact(Operand("var", f"x{i}"), "==", Operand("const", 1))]] for i in range(40)]
    with pytest.raises(formal._Unsupported):
        formal._combine_and(many_groups)
    many_branches = [[Fact(Operand("var", "x"), "==", Operand("const", i))] for i in range(70)]
    with pytest.raises(formal._Unsupported):
        formal._combine_and([many_branches])


def test_constant_fact_holds_all_ops() -> None:
    def fact(left, op, right):
        return Fact(Operand("const", left), op, Operand("const", right))

    assert formal._constant_fact_holds(fact(1, "==", 1))
    assert formal._constant_fact_holds(fact(1, "!=", 2))
    assert formal._constant_fact_holds(fact(1, "in", (1, 2)))
    assert not formal._constant_fact_holds(fact(1, "not in", (1, 2)))
    assert formal._constant_fact_holds(fact(1, "<", 2))
    assert formal._constant_fact_holds(fact(1, "<=", 1))
    assert formal._constant_fact_holds(fact(2, ">", 1))
    assert formal._constant_fact_holds(fact(2, ">=", 2))
    with pytest.raises(formal._Unsupported):
        formal._constant_fact_holds(fact(1, "<", "a"))
    with pytest.raises(formal._Unsupported):
        formal._constant_fact_holds(fact(1, "truthy:true", 1))


def test_domain_methods_and_satisfiable_paths() -> None:
    domain = formal._Domain(eq=[], neq=[], allowed=None, lower=None, upper=None, truthy=None)
    assert domain.add_equal(1)
    assert domain.add_equal(1)
    assert not domain.add_equal(2)
    assert not domain.add_not_equal(1)
    assert domain.add_not_equal(2)
    assert domain.add_allowed((1, 2))
    assert domain.add_allowed((2, 3))
    assert not domain.add_allowed((4,))
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[], neq=[1, 2], allowed=(1, 2), lower=None, upper=None, truthy=None)
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[0], neq=[], allowed=None, lower=None, upper=None, truthy=True)
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[], neq=[], allowed=(0, False), lower=None, upper=None, truthy=True)
    assert not domain.satisfiable()

    domain = formal._Domain(
        eq=[], neq=[], allowed=None, lower=(5, True), upper=(5, True), truthy=None
    )
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[5], neq=[], allowed=None, lower=(5, True), upper=None, truthy=None)
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[5], neq=[], allowed=None, lower=None, upper=(5, True), truthy=None)
    assert not domain.satisfiable()

    domain = formal._Domain(eq=[], neq=[], allowed=None, lower=(1, False), upper=None, truthy=None)
    domain.add_lower(2, False)
    domain.add_lower(2, True)
    domain.add_upper(3, False)
    domain.add_upper(3, True)
    assert domain.satisfiable()
    assert domain.lower == (2, True)
    assert domain.upper == (3, True)


def test_canonical_var_var_and_more_solver_paths() -> None:
    assert formal._canonical_var_var("a", "b", "<") == ("a", "b", "<")
    assert formal._canonical_var_var("b", "a", "<") == ("a", "b", ">")

    const_fact = Fact(Operand("const", 1), "==", Operand("const", 1))
    assert formal.conjunction_satisfiable([const_fact])
    assert not formal.conjunction_satisfiable(
        [Fact(Operand("const", 1), "==", Operand("const", 2))]
    )
    assert formal.conjunction_satisfiable(
        [Fact(Operand("const", 1), "truthy:true", Operand("const", 1))]
    )
    assert formal.conjunction_satisfiable(
        [Fact(Operand("var", "x"), "truthy:true", Operand("var", "y"))]
    )
    assert formal.conjunction_satisfiable([Fact(Operand("var", "x"), "in", Operand("var", "y"))])
    assert not formal.conjunction_satisfiable(
        [
            Fact(Operand("var", "x"), "in", Operand("set", (1, 2))),
            Fact(Operand("var", "x"), "==", Operand("const", 3)),
        ]
    )
    assert not formal.conjunction_satisfiable(
        [
            Fact(Operand("var", "x"), "not in", Operand("set", (1,))),
            Fact(Operand("var", "x"), "==", Operand("const", 1)),
        ]
    )
    assert formal.conjunction_satisfiable([Fact(Operand("var", "x"), "<", Operand("const", "a"))])
    assert not formal.conjunction_satisfiable(
        [
            Fact(Operand("var", "x"), ">", Operand("const", 5)),
            Fact(Operand("var", "x"), "<", Operand("const", 5)),
        ]
    )
    assert not formal.conjunction_satisfiable(
        [
            Fact(Operand("var", "flag"), "truthy:true", Operand("const", True)),
            Fact(Operand("var", "flag"), "truthy:false", Operand("const", True)),
        ]
    )


def test_logical_error_without_contradictions() -> None:
    error = LogicalContradictionError(())
    assert str(error) == "no logical contradiction"


def test_conditions_contradict_unsupported_and_empty_dnf() -> None:
    assert not conditions_contradict("x + 1 > 2", "x == 0")
    assert not conditions_contradict("not valid !!", "x == 0")
    assert conditions_contradict("1 == 2", "x == 0")


def test_bool_int_values_are_strictly_separated() -> None:
    # Both runtime and solver treat True and 1 as distinct JSON values.
    assert conditions_contradict("flag == True", "flag == 1") is True
    assert conditions_contradict("x in [1]", "x is True") is True
    assert conditions_contradict("x == True", "x == True") is False


def test_arithmetic_conditions_are_reported_as_unverified() -> None:
    provider, consumer, match = contract_pair(
        make_message(
            "order.create",
            preconditions=("price * quantity <= budget",),
        ),
        make_message(
            "order.create",
            direction="consume",
            postconditions=("price * quantity > 999999",),
        ),
    )
    analysis = formal.find_formal_analysis(provider, consumer, match)
    assert analysis.contradictions == ()
    assert len(analysis.unverified) == 2
    assert {item.side for item in analysis.unverified} == {"provider", "consumer"}
    assert all("constraint solver" in item.reason for item in analysis.unverified)
    assert conditions_contradict("price * quantity <= budget", "price * quantity > 1") is False


def test_analyze_conditions_classifies_coverage_gap() -> None:
    assert formal.analyze_conditions("x == 1", "x == 1").status == "satisfiable"
    assert formal.analyze_conditions("x == 1", "x == 2").status == "contradiction"
    assert formal.analyze_conditions("present(x)", "x == 1").status == "unsupported"
    assert formal.analyze_conditions("not valid !!", "x == 1").status == "unsupported"


def test_unverified_conditions_gate_ci_by_default() -> None:
    provider, consumer, match = contract_pair(
        make_message("order.create", preconditions=("price * quantity <= budget",)),
        make_message(
            "order.create",
            direction="consume",
            preconditions=("price * quantity > 100",),
        ),
    )
    findings = agent_rules.evaluate_rules(provider, consumer, match)
    unverified = [finding for finding in findings if finding.rule == "unverified_condition"]
    assert len(unverified) == 2
    assert all(finding.severity == "error" for finding in unverified)

    warnings = agent_rules.evaluate_rules(provider, consumer, match, fail_on_unverified=False)
    assert all(
        finding.severity == "warning"
        for finding in warnings
        if finding.rule == "unverified_condition"
    )
    assert not any(finding.severity == "error" for finding in warnings)
