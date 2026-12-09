from __future__ import annotations

import pytest

from agent_contract.scopes import (
    ResourceSelector,
    ScopeError,
    parse_scope,
    scope_overlaps,
    selectors_overlap,
)


def test_parse_scope_returns_segments() -> None:
    selector = parse_scope("order.item")
    assert selector.source == "order.item"
    assert selector.segments == ("order", "item")
    assert selector.has_wildcards is False


def test_wildcard_selector_parsing() -> None:
    assert parse_scope("order.*").has_wildcards is True
    assert parse_scope("order.**").segments == ("order", "**")


@pytest.mark.parametrize("value", ["", " order", "order.", "order..item", "order item", "order\n"])
def test_invalid_scope_is_rejected(value: str) -> None:
    with pytest.raises(ScopeError):
        parse_scope(value)


def test_hierarchical_and_prefix_overlaps() -> None:
    assert scope_overlaps("order", "order") is True
    assert scope_overlaps("order", "order.item") is True
    assert scope_overlaps("order.item", "order") is True
    assert scope_overlaps("order", "orders") is False
    assert scope_overlaps("order.item", "order.other") is False
    assert scope_overlaps("a.b.c", "a.b") is True
    assert scope_overlaps("", "order") is False
    assert scope_overlaps("order.", "order") is False


def test_single_segment_wildcard() -> None:
    assert scope_overlaps("order.*", "order.item") is True
    assert scope_overlaps("order.*", "order") is True
    assert scope_overlaps("order.*", "orders") is False
    assert scope_overlaps("*.item", "order.item") is True
    assert scope_overlaps("*.item", "order.other") is False


def test_multi_segment_wildcard() -> None:
    assert scope_overlaps("order.**", "order.item.extra") is True
    assert scope_overlaps("order.**", "order") is True
    assert scope_overlaps("order.**", "orders") is False
    assert scope_overlaps("**.item", "order.other.item") is True
    assert scope_overlaps("**.item", "") is False


def test_selectors_overlap_preparsed() -> None:
    assert selectors_overlap(parse_scope("order"), parse_scope("order.item")) is True
    assert selectors_overlap(parse_scope("order.*"), parse_scope("stock.item")) is False


def test_selector_is_hashable_and_frozen() -> None:
    selector = ResourceSelector.parse("order")
    assert {selector: 1}[parse_scope("order")] == 1
