from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_contract.loader import LoadError, load_contract, read_json
from conftest import valid_document, write_json

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_load_valid_example_contract() -> None:
    loaded = load_contract(EXAMPLES / "compatible" / "provider.json")
    assert loaded.valid is True
    assert loaded.issues == ()
    assert loaded.contract is not None
    assert loaded.contract.name == "order-service"
    assert loaded.source_ref == str(EXAMPLES / "compatible" / "provider.json")
    assert loaded.contract.digest.startswith("sha256:")
    assert isinstance(loaded.document, dict)


def test_load_schema_invalid_file_returns_issues() -> None:
    loaded = load_contract(EXAMPLES / "type_error" / "consumer.json")
    assert loaded.valid is False
    assert loaded.contract is None
    assert [(issue.pointer, issue.code) for issue in loaded.issues] == [
        ("/messages/0/idempotent", "type")
    ]


def test_missing_file_is_a_load_error(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    with pytest.raises(LoadError) as excinfo:
        load_contract(missing)
    error = excinfo.value
    assert error.code == "io"
    assert error.pointer == ""
    assert str(missing) in error.message
    assert error.source_ref == str(missing)
    assert error.to_dict() == {
        "code": "io",
        "pointer": "",
        "message": error.message,
    }


def test_directory_is_a_load_error(tmp_path: Path) -> None:
    with pytest.raises(LoadError) as excinfo:
        load_contract(tmp_path)
    assert excinfo.value.code == "io"


def test_malformed_json_reports_line_and_column(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text('{"name": ', encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    error = excinfo.value
    assert error.code == "parse"
    assert "invalid JSON" in error.message
    assert "line 1" in error.message


def test_non_finite_json_numbers_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "nan.json"
    path.write_text('{"value": NaN}', encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "parse"
    assert "non-standard JSON constant" in excinfo.value.message


def test_duplicate_json_keys_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.json"
    path.write_text(
        '{"schema_version":"0.1","name":"a","version":"1","messages":[],"name":"b"}',
        encoding="utf-8",
    )
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "duplicate_key"
    assert "duplicate object key 'name'" in excinfo.value.message


def test_deeply_nested_json_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "deep.json"
    path.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "parse"
    assert "nesting is too deep" in excinfo.value.message


def test_lone_surrogate_is_an_encoding_error(tmp_path: Path) -> None:
    path = tmp_path / "surrogate.json"
    document = valid_document()
    document["name"] = "bad\ud800"
    path.write_text(json.dumps(document, ensure_ascii=True), encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    error = excinfo.value
    assert error.code == "encoding"
    assert error.pointer == "/name"
    assert "unencodable Unicode surrogate" in error.message


def test_surrogate_inside_array_reports_index_pointer(tmp_path: Path) -> None:
    path = tmp_path / "surrogate-array.json"
    document = valid_document()
    document["messages"][0]["preconditions"] = ["ok", "bad\ud800"]
    path.write_text(json.dumps(document, ensure_ascii=True), encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "encoding"
    assert excinfo.value.pointer == "/messages/0/preconditions/1"


def test_surrogate_in_object_key_reports_escaped_pointer(tmp_path: Path) -> None:
    path = tmp_path / "surrogate-key.json"
    document = valid_document()
    document["x-bad\ud800"] = True
    path.write_text(json.dumps(document, ensure_ascii=True), encoding="utf-8")
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "encoding"
    assert excinfo.value.pointer == "/x-bad\ud800"


def test_invalid_utf8_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "latin1.json"
    path.write_bytes(b'{"name": "\xff"}')
    with pytest.raises(LoadError) as excinfo:
        load_contract(path)
    assert excinfo.value.code == "encoding"
    assert "UTF-8" in excinfo.value.message


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "bom.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(valid_document()).encode("utf-8"))
    loaded = load_contract(path)
    assert loaded.valid is True


def test_read_json_returns_the_raw_document(tmp_path: Path) -> None:
    document = valid_document()
    path = write_json(tmp_path, "doc.json", document)
    assert read_json(path) == document


def test_digest_ignores_file_formatting(tmp_path: Path) -> None:
    document = valid_document()
    compact = tmp_path / "compact.json"
    compact.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
    pretty = tmp_path / "pretty.json"
    pretty.write_text(json.dumps(document, indent=4), encoding="utf-8")

    compact_loaded = load_contract(compact)
    pretty_loaded = load_contract(pretty)
    assert compact_loaded.contract is not None
    assert pretty_loaded.contract is not None
    assert compact_loaded.contract.digest == pretty_loaded.contract.digest
