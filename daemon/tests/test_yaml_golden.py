from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.config_engine import (  # noqa: E402
    GoldenMismatch,
    JsonEditError,
    SurgicalJsonDocument,
    YamlDocument,
    YamlEditError,
    YamlParseError,
    apply_fixture,
    atomic_write_text,
    check_fixture,
    external_change,
    file_fingerprint,
    fingerprint,
    json_edit_delete,
    json_edit_set,
    json_get,
    parse_yaml_scalar,
    render_yaml_scalar,
    run_fixture_dir,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "config_engine"


# ------------------------------------------------------------------- golden


def test_all_golden_fixtures_pass_byte_for_byte():
    result = run_fixture_dir(FIXTURE_DIR)
    assert result["total"] >= 14
    assert result["failures"] == []
    assert result["passed"] == result["total"]


def test_golden_harness_detects_mismatch():
    fixture = {
        "name": "broken",
        "format": "dotenv",
        "before": "A=1\n",
        "steps": [{"op": "set", "key": "A", "value": "2"}],
        "after": "A=3\n",
    }
    with pytest.raises(GoldenMismatch) as excinfo:
        check_fixture(fixture)
    assert excinfo.value.name == "broken"
    assert excinfo.value.expected == "A=3\n"
    assert excinfo.value.actual == "A=2\n"
    assert "broken" in str(excinfo.value)


def test_golden_harness_expect_error():
    fixture = {
        "name": "ok-error",
        "format": "yaml",
        "before": "model: m\n\tbad: 1\n",
        "steps": [],
        "expect_error": True,
        "error_contains": "tab_indentation_unsupported",
    }
    assert check_fixture(fixture) is True

    wrong = dict(fixture, name="wrong-error", error_contains="something_else")
    with pytest.raises(GoldenMismatch):
        check_fixture(wrong)

    no_error = {
        "name": "expected-error",
        "format": "dotenv",
        "before": "A=1\n",
        "steps": [{"op": "set", "key": "A", "value": "2"}],
        "expect_error": True,
    }
    with pytest.raises(GoldenMismatch):
        check_fixture(no_error)


def test_apply_fixture_unknown_format():
    with pytest.raises(ValueError):
        apply_fixture({"format": "nope", "before": "", "steps": []})


# ------------------------------------------------------------- surgical JSON


def test_surgical_json_get_handles_comments_and_trailing_commas():
    text = (
        "{\n"
        "  // leading comment\n"
        "  \"theme\": \"dark\",\n"
        "  \"nested\": { \"a\": [1, 2,], \"b\": true, },\n"
        "  /* block */ \"null\": null,\n"
        "  \"num\": 1.5,\n"
        "}\n"
    )
    assert json_get(text, "theme") == "dark"
    assert json_get(text, ["nested", "a"]) == [1, 2]
    assert json_get(text, "nested.b") is True
    assert json_get(text, "null") is None
    assert json_get(text, "num") == 1.5
    assert json_get(text, "missing", "fallback") == "fallback"


def test_surgical_json_set_and_delete_preserve_untouched_bytes():
    text = '{\n  "a": 1,  "b": "x",\n  // note\n  "c": {\n    "d": 4\n  }\n}\n'
    edited = json_edit_set(text, "a", 2)
    assert edited == '{\n  "a": 2,  "b": "x",\n  // note\n  "c": {\n    "d": 4\n  }\n}\n'
    edited = json_edit_set(edited, ["c", "d"], 5)
    assert '"d": 5' in edited
    assert "// note" in edited
    deleted, changed = json_edit_delete(edited, "b")
    assert changed is True
    assert deleted == '{\n  "a": 2,\n  // note\n  "c": {\n    "d": 5\n  }\n}\n'
    unchanged, missing = json_edit_delete(deleted, "missing")
    assert missing is False and unchanged == deleted


def test_surgical_json_inline_last_and_trailing_comma():
    assert json_edit_set('{"a": 1,}', "b", 2) == '{"a": 1, "b": 2}'
    text, changed = json_edit_delete('{"a": 1, "b": 2}', "b")
    assert changed is True and text == '{"a": 1}'
    assert json_edit_set("{}", "a", {"b": [1, 2]}) == '{"a": {"b": [1, 2]}}'


def test_surgical_json_errors_and_document(tmp_path):
    with pytest.raises(JsonEditError):
        json_edit_set("{not json", "a", 1)
    with pytest.raises(JsonEditError):
        json_edit_set("[1, 2]", "a", 1)
    with pytest.raises(JsonEditError):
        json_edit_set('{\n  "a": 1\n}\n', ["a", "b"], 2)
    with pytest.raises(JsonEditError):
        json_edit_set("{}", "a", object())

    path = tmp_path / "settings.jsonc"
    original = '{\n  // keep\n  "a": 1,\n  "b": 2\n}\n'
    atomic_write_text(path, original)
    document = SurgicalJsonDocument.read(path)
    assert document.opened_fingerprint == file_fingerprint(path)
    assert document.get("a") == 1
    document.set("a", 5)
    document.write(path)
    assert path.read_text(encoding="utf-8") == '{\n  // keep\n  "a": 5,\n  "b": 2\n}\n'
    assert external_change(path, document.opened_fingerprint) is True


def test_surgical_json_loads_rejects_non_object():
    with pytest.raises(JsonEditError):
        SurgicalJsonDocument.loads("[]")


# ---------------------------------------------------------------------- YAML


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("hello", "hello"),
        ('"hello world"', "hello world"),
        ("'it''s'", "it's"),
        ("123", 123),
        ("-2.5", -2.5),
        ("true", True),
        ("False", False),
        ("null", None),
        ("~", None),
        ("", None),
        ("value # comment", "value"),
        ('"a # b" # comment', "a # b"),
    ],
)
def test_yaml_scalar_parsing(raw, expected):
    assert parse_yaml_scalar(raw) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "null"),
        (True, "true"),
        (False, "false"),
        (42, "42"),
        (1.5, "1.5"),
        ("plain", "plain"),
        ("https://x.test/v1", "https://x.test/v1"),
        ("", '""'),
        ("123", '"123"'),
        ("true", '"true"'),
        ("hello world", '"hello world"'),
        ("#tag", '"#tag"'),
        ("a: b", '"a: b"'),
        (" padded", '" padded"'),
    ],
)
def test_yaml_scalar_rendering(value, expected):
    assert render_yaml_scalar(value) == expected


def test_yaml_scalar_render_rejects_collections_and_non_finite():
    with pytest.raises(ValueError):
        render_yaml_scalar(["a"])
    with pytest.raises(ValueError):
        render_yaml_scalar({"a": 1})
    with pytest.raises(ValueError):
        render_yaml_scalar(float("nan"))


def test_yaml_get_has_and_crlf_preservation():
    text = (
        "# comment\r\n"
        "model: old  # note\r\n"
        "nested:\r\n"
        "  count: 2\r\n"
        "  enabled: true\r\n"
        "  list:\r\n"
        "    - item\r\n"
    )
    doc = YamlDocument(text)
    assert doc.get("model") == "old"
    assert doc.get("nested.count") == 2
    assert doc.get("nested.enabled") is True
    assert doc.get_raw("model") == "old"
    assert doc.has("nested.count") is True
    assert doc.has(["nested", "missing"]) is False
    assert doc.get("missing", "fallback") == "fallback"
    assert doc.set("model", "new") is True
    assert doc.set(["nested", "count"], 3) is True
    assert doc.render() == (
        "# comment\r\n"
        "model: new # note\r\n"
        "nested:\r\n"
        "  count: 3\r\n"
        "  enabled: true\r\n"
        "  list:\r\n"
        "    - item\r\n"
    )


def test_yaml_conflicts_and_unsupported_structures():
    doc = YamlDocument("model: x\nitems:\n  - one\n")
    with pytest.raises(YamlEditError):
        doc.set(["model", "sub"], 1)
    with pytest.raises(ValueError):
        doc.set("model", ["a", "b"])
    with pytest.raises(YamlParseError):
        doc.set(["items", "sub"], 1)
    doc2 = YamlDocument("nested:\n  key: 1\n")
    assert doc2.set(["nested", "newkey"], "v") is True
    assert doc2.get("nested.newkey") == "v"
    assert doc2.set("nested", "scalar") is True
    assert doc2.get("nested") == "scalar"


def test_yaml_remove_scalar_and_missing():
    doc = YamlDocument("model: m\nother: 1\n")
    assert doc.remove("missing") is False
    assert doc.remove("model") is True
    assert doc.get("model") is None
    assert doc.render() == "other: 1\n"


def test_yaml_write_read_fingerprint(tmp_path):
    path = tmp_path / "config.yaml"
    original = "model: old\n"
    atomic_write_text(path, original)
    doc = YamlDocument.read(path)
    assert doc.opened_fingerprint == file_fingerprint(path)
    assert doc.opened_fingerprint == fingerprint(original)
    doc.set("model", "new")
    doc.write(path)
    assert path.read_text(encoding="utf-8") == "model: new\n"
    assert external_change(path, doc.opened_fingerprint) is True
    assert YamlDocument.read(path).get("model") == "new"


def test_yaml_tab_indentation_rejected():
    with pytest.raises(YamlParseError):
        YamlDocument("model: m\n\tbad: 1\n")
