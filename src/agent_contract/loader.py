"""File loading for JSON contracts.

The loader is a thin, well-behaved boundary: it turns every I/O, encoding and
JSON parsing failure into a :class:`LoadError` carrying a stable code and a
JSON Pointer where one is known.  It never leaks raw operating-system or
decoder exceptions to the CLI.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from .model import AgentContract
from .schema import SchemaIssue, parse_contract


class LoadError(Exception):
    """A contract file could not be read or parsed as JSON."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "io",
        pointer: str = "",
        source_ref: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.pointer = pointer
        self.source_ref = source_ref

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "pointer": self.pointer, "message": self.message}


@dataclass(frozen=True)
class LoadedContract:
    """The raw JSON document, the optional contract, and schema issues."""

    source_ref: str
    document: Any
    contract: AgentContract | None
    issues: tuple[SchemaIssue, ...]

    @property
    def valid(self) -> bool:
        return self.contract is not None


class _DuplicateKeyError(ValueError):
    """Raised by the JSON object hook when a key is repeated."""


def _reject_constant(value: str) -> NoReturn:
    raise ValueError(f"non-standard JSON constant {value!r} is not allowed")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"duplicate object key {key!r}")
        result[key] = value
    return result


def _pointer_token(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def _has_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(character) <= 0xDFFF for character in text)


def _find_surrogate(value: Any, pointer: str = "") -> str | None:
    """Locate the first string that cannot be encoded as UTF-8."""

    if isinstance(value, str):
        return pointer if _has_surrogate(value) else None
    if isinstance(value, list):
        for index, item in enumerate(value):
            found = _find_surrogate(item, f"{pointer}/{index}")
            if found is not None:
                return found
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            key_pointer = f"{pointer}/{_pointer_token(key)}"
            if _has_surrogate(key):
                return key_pointer
            found = _find_surrogate(item, key_pointer)
            if found is not None:
                return found
    return None


def read_json(path: str | os.PathLike[str]) -> Any:
    """Read ``path`` as UTF-8 JSON, mapping every failure to :class:`LoadError`."""

    source_ref = os.fspath(path)
    try:
        raw = Path(source_ref).read_bytes()
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise LoadError(
            f"cannot read contract file '{source_ref}': {reason}",
            code="io",
            source_ref=source_ref,
        ) from exc

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LoadError(
            f"contract file '{source_ref}' is not valid UTF-8: {exc.reason}",
            code="encoding",
            source_ref=source_ref,
        ) from exc

    try:
        document = json.loads(
            text,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except _DuplicateKeyError as exc:
        raise LoadError(
            f"invalid JSON in '{source_ref}': {exc}",
            code="duplicate_key",
            source_ref=source_ref,
        ) from exc
    except json.JSONDecodeError as exc:
        raise LoadError(
            f"invalid JSON in '{source_ref}': {exc.msg} (line {exc.lineno}, column {exc.colno})",
            code="parse",
            source_ref=source_ref,
        ) from exc
    except RecursionError as exc:
        raise LoadError(
            f"invalid JSON in '{source_ref}': nesting is too deep",
            code="parse",
            source_ref=source_ref,
        ) from exc
    except ValueError as exc:
        raise LoadError(
            f"invalid JSON in '{source_ref}': {exc}",
            code="parse",
            source_ref=source_ref,
        ) from exc

    surrogate_pointer = _find_surrogate(document)
    if surrogate_pointer is not None:
        location = surrogate_pointer or "/"
        raise LoadError(
            f"contract file '{source_ref}' contains an unencodable Unicode "
            f"surrogate at '{location}'",
            code="encoding",
            pointer=surrogate_pointer,
            source_ref=source_ref,
        )

    return document


def load_contract(path: str | os.PathLike[str]) -> LoadedContract:
    """Load, parse and schema-validate one contract file.

    Raises :class:`LoadError` only when the file cannot be read/parsed.  Schema
    violations are returned in ``LoadedContract.issues`` with ``contract`` set
    to ``None`` so the CLI can report them with exit code 2.
    """

    document = read_json(path)
    source_ref = os.fspath(path)
    contract, issues = parse_contract(document, source_ref=source_ref)
    return LoadedContract(
        source_ref=source_ref,
        document=document,
        contract=contract,
        issues=issues,
    )
