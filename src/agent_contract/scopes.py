"""Formal resource selector algebra for side-effect scopes.

V1 compared raw strings with ``startswith``.  V3 parses every scope into a
selector AST (segments) and computes selector intersection.  A selector denotes
a resource and, by hierarchy, every descendant (``order`` covers
``order.item``).  ``*`` matches exactly one segment and ``**`` matches zero or
more segments, so overlapping side-effect boundaries can be reasoned about
without ad-hoc string operations.

This module has no dependency on the expression evaluator; it is a separate,
small algebra used by the ``side_effect_overlap`` rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A selector segment is non-empty, contains no whitespace and no dots; dots
#: are the explicit separator.  ``*`` and ``**`` are wildcard segments.
SCOPE_PATTERN = re.compile(r"[^\s.]+(?:\.[^\s.]+)*")

WILDCARD_ONE = "*"
WILDCARD_ANY = "**"


class ScopeError(ValueError):
    """A resource selector is malformed."""


@dataclass(frozen=True)
class ResourceSelector:
    """A parsed scope selector such as ``order``, ``order.*`` or ``order.**``."""

    source: str
    segments: tuple[str, ...]

    @classmethod
    def parse(cls, source: str) -> ResourceSelector:
        if not isinstance(source, str) or not source.strip():
            raise ScopeError("scope must be a non-empty string")
        if not SCOPE_PATTERN.fullmatch(source):
            raise ScopeError("scope must be a dotted name without empty or whitespace segments")
        return cls(source=source, segments=tuple(source.split(".")))

    @property
    def has_wildcards(self) -> bool:
        return any(segment in (WILDCARD_ONE, WILDCARD_ANY) for segment in self.segments)


def parse_scope(source: str) -> ResourceSelector:
    """Parse one scope selector."""

    return ResourceSelector.parse(source)


def selectors_overlap(left: ResourceSelector, right: ResourceSelector) -> bool:
    """Return whether two selectors can select at least one common resource.

    A selector implicitly covers descendants of its matched prefix, so when one
    selector is exhausted the other can still match a descendant path.
    """

    index = 0
    while index < len(left.segments) and index < len(right.segments):
        left_segment = left.segments[index]
        right_segment = right.segments[index]
        if WILDCARD_ANY in (left_segment, right_segment):
            return True
        if (
            left_segment != right_segment
            and left_segment != WILDCARD_ONE
            and right_segment != WILDCARD_ONE
        ):
            return False
        index += 1
    return True


def scope_overlaps(left: str, right: str) -> bool:
    """String-level convenience wrapper; invalid selectors never overlap."""

    try:
        left_selector = parse_scope(left)
        right_selector = parse_scope(right)
    except ScopeError:
        return False
    return selectors_overlap(left_selector, right_selector)


__all__ = [
    "SCOPE_PATTERN",
    "ResourceSelector",
    "ScopeError",
    "parse_scope",
    "scope_overlaps",
    "selectors_overlap",
]
