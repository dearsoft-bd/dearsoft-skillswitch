"""Golden-fixture harness for config_engine editors (M0-D).

A fixture is a JSON object::

    {
      "name": "json_text_update_preserves_comments",
      "format": "json_text" | "jsonc" | "toml" | "dotenv" | "yaml",
      "before": "<file content before edits>",
      "steps": [{"op": "set", ...}, ...],
      "after": "<exact expected file content>",
      "expect_error": false,          // optional
      "error_contains": "..."         // optional with expect_error
    }

The harness compares the rendered document **byte for byte** with ``after`` so
untouched regions of a config file can never silently change.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .dotenv import DotenvDocument
from .json_edit import SurgicalJsonDocument
from .jsonc import JsoncDocument
from .toml_edit import TomlDocument
from .yaml_edit import YamlDocument


class GoldenMismatch(AssertionError):
    def __init__(self, name: str, expected: str, actual: str) -> None:
        self.name = name
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"golden mismatch in {name}:\n--- expected ---\n{expected}\n--- actual ---\n{actual}"
        )


def _apply_steps_jsonc(doc: JsoncDocument, steps: List[Dict[str, Any]]) -> None:
    for step in steps:
        op = step["op"]
        if op == "set":
            doc.set(step["path"], step["value"])
        elif op == "delete":
            doc.delete(step["path"])
        else:
            raise ValueError(f"unknown jsonc op: {op}")


def _apply_steps_json_text(doc: SurgicalJsonDocument, steps: List[Dict[str, Any]]) -> None:
    for step in steps:
        op = step["op"]
        if op == "set":
            doc.set(step["path"], step["value"])
        elif op == "delete":
            doc.delete(step["path"])
        else:
            raise ValueError(f"unknown json_text op: {op}")


def _apply_steps_toml(doc: TomlDocument, steps: List[Dict[str, Any]]) -> None:
    for step in steps:
        op = step["op"]
        if op == "set":
            doc.set_value(step.get("section"), step["key"], step["value"])
        elif op == "remove_key":
            doc.remove_key(step.get("section"), step["key"])
        elif op == "remove_section":
            doc.remove_section(step["section"])
        else:
            raise ValueError(f"unknown toml op: {op}")


def _apply_steps_dotenv(doc: DotenvDocument, steps: List[Dict[str, Any]]) -> None:
    for step in steps:
        op = step["op"]
        if op == "set":
            doc.set(step["key"], str(step["value"]))
        elif op == "remove":
            doc.remove(step["key"])
        else:
            raise ValueError(f"unknown dotenv op: {op}")


def _apply_steps_yaml(doc: YamlDocument, steps: List[Dict[str, Any]]) -> None:
    for step in steps:
        op = step["op"]
        if op == "set":
            doc.set(step["path"], step["value"])
        elif op == "remove":
            doc.remove(step["path"])
        else:
            raise ValueError(f"unknown yaml op: {op}")


def apply_fixture(fixture: Dict[str, Any]) -> str:
    fmt = fixture["format"]
    before = fixture.get("before", "")
    steps = fixture.get("steps", [])
    if fmt == "jsonc":
        doc_jsonc = JsoncDocument.loads(before)
        _apply_steps_jsonc(doc_jsonc, steps)
        return doc_jsonc.render()
    if fmt == "json_text":
        doc_json = SurgicalJsonDocument.loads(before)
        _apply_steps_json_text(doc_json, steps)
        return doc_json.render()
    if fmt == "toml":
        doc_toml = TomlDocument(before)
        _apply_steps_toml(doc_toml, steps)
        return doc_toml.render()
    if fmt == "dotenv":
        doc_env = DotenvDocument(before)
        _apply_steps_dotenv(doc_env, steps)
        return doc_env.render()
    if fmt == "yaml":
        doc_yaml = YamlDocument(before)
        _apply_steps_yaml(doc_yaml, steps)
        return doc_yaml.render()
    raise ValueError(f"unknown fixture format: {fmt}")


def load_fixture(path: Any) -> Dict[str, Any]:
    source = Path(path)
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"fixture {source} must contain a JSON object")
    return data


def check_fixture(fixture: Dict[str, Any]) -> bool:
    name = str(fixture.get("name") or "<unnamed>")
    expect_error = bool(fixture.get("expect_error", False))
    error_contains = fixture.get("error_contains")
    try:
        actual = apply_fixture(fixture)
    except Exception as exc:  # noqa: BLE001 - fixture mismatch reporting
        if expect_error:
            if error_contains and error_contains not in str(exc):
                raise GoldenMismatch(
                    name,
                    f"error containing {error_contains!r}",
                    f"{type(exc).__name__}: {exc}",
                ) from exc
            return True
        raise GoldenMismatch(
            name, str(fixture.get("after", "<no after>")), f"raised {type(exc).__name__}: {exc}"
        ) from exc
    if expect_error:
        raise GoldenMismatch(name, f"error ({error_contains or 'any'})", actual)
    expected = fixture.get("after")
    if expected is None:
        raise ValueError(f"fixture {name} is missing 'after'")
    if actual != expected:
        raise GoldenMismatch(name, expected, actual)
    return True


def run_fixture_dir(directory: Any) -> Dict[str, Any]:
    root = Path(directory)
    files = sorted(root.glob("*.json"))
    passed = 0
    failures: List[Dict[str, str]] = []
    for path in files:
        try:
            fixture = load_fixture(path)
        except Exception as exc:  # noqa: BLE001
            failures.append({"name": path.stem, "file": str(path), "error": str(exc)})
            continue
        fixture.setdefault("name", path.stem)
        try:
            check_fixture(fixture)
            passed += 1
        except Exception as exc:  # noqa: BLE001
            failures.append({"name": str(fixture["name"]), "file": str(path), "error": str(exc)})
    return {"total": len(files), "passed": passed, "failures": failures}
