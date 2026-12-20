"""Lossless JSON / JSONC text editor (M0-D).

Unlike :mod:`jsonc` (which parses and re-serialises the whole document), this
module performs *surgical* edits: only the value span being changed is
replaced. Comments, whitespace, key order, number formatting and trailing
commas in untouched regions stay byte-for-byte identical.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple, Union

from .atomic import atomic_write_text, file_fingerprint, fingerprint
from .jsonc import JsonParseError

PathSpec = Union[str, Sequence[str]]


class JsonEditError(JsonParseError):
    """Raised when a JSONC document cannot be parsed or edited safely."""


@dataclass
class JsonMember:
    key: str
    key_start: int
    value: "JsonNode"
    start: int
    end: int
    comma: Optional[int] = None


@dataclass
class JsonNode:
    kind: str  # "object" | "array" | "scalar"
    start: int
    end: int
    value: Any = None
    members: List[JsonMember] = field(default_factory=list)
    items: List["JsonNode"] = field(default_factory=list)


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0

    def skip_ws(self) -> None:
        text = self.text
        n = self.n
        while self.i < n:
            ch = text[self.i]
            if ch in " \t\r\n":
                self.i += 1
            elif ch == "/" and self.i + 1 < n and text[self.i + 1] == "/":
                self.i += 2
                while self.i < n and text[self.i] not in "\r\n":
                    self.i += 1
            elif ch == "/" and self.i + 1 < n and text[self.i + 1] == "*":
                end = text.find("*/", self.i + 2)
                if end == -1:
                    raise JsonEditError("unterminated block comment")
                self.i = end + 2
            else:
                break

    def parse(self) -> JsonNode:
        self.skip_ws()
        node = self.parse_value()
        self.skip_ws()
        if self.i != self.n:
            raise JsonEditError("unexpected trailing content")
        return node

    def parse_string(self) -> str:
        text = self.text
        if self.i >= self.n or text[self.i] != '"':
            raise JsonEditError("expected string")
        start = self.i
        self.i += 1
        while self.i < self.n:
            ch = text[self.i]
            if ch == "\\":
                self.i += 2
                continue
            if ch == '"':
                self.i += 1
                try:
                    return json.loads(text[start:self.i])
                except json.JSONDecodeError as exc:
                    raise JsonEditError(f"invalid string: {exc}") from exc
            self.i += 1
        raise JsonEditError("unterminated string")

    def parse_value(self) -> JsonNode:
        self.skip_ws()
        if self.i >= self.n:
            raise JsonEditError("unexpected end of input")
        ch = self.text[self.i]
        if ch == "{":
            return self.parse_object()
        if ch == "[":
            return self.parse_array()
        if ch == '"':
            start = self.i
            value = self.parse_string()
            return JsonNode("scalar", start, self.i, value=value)
        start = self.i
        while self.i < self.n and self.text[self.i] not in ",]}/ \t\r\n":
            self.i += 1
        raw = self.text[start:self.i]
        if not raw:
            raise JsonEditError("unexpected token")
        if raw in ("true", "false", "null"):
            value: Any = {"true": True, "false": False, "null": None}[raw]
        else:
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise JsonEditError(f"invalid literal {raw!r}") from exc
        return JsonNode("scalar", start, self.i, value=value)

    def parse_object(self) -> JsonNode:
        start = self.i
        self.i += 1
        members: List[JsonMember] = []
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "}":
            self.i += 1
            return JsonNode("object", start, self.i, members=members)
        while True:
            self.skip_ws()
            if self.i >= self.n or self.text[self.i] != '"':
                raise JsonEditError("expected object key")
            key_start = self.i
            key = self.parse_string()
            self.skip_ws()
            if self.i >= self.n or self.text[self.i] != ":":
                raise JsonEditError("expected ':' after object key")
            self.i += 1
            value = self.parse_value()
            member = JsonMember(
                key=key,
                key_start=key_start,
                value=value,
                start=key_start,
                end=value.end,
            )
            members.append(member)
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                member.comma = self.i
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "}":
                    self.i += 1
                    break
                continue
            if self.i < self.n and self.text[self.i] == "}":
                self.i += 1
                break
            raise JsonEditError("expected ',' or '}' in object")
        return JsonNode("object", start, self.i, members=members)

    def parse_array(self) -> JsonNode:
        start = self.i
        self.i += 1
        items: List[JsonNode] = []
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "]":
            self.i += 1
            return JsonNode("array", start, self.i, items=items)
        while True:
            item = self.parse_value()
            items.append(item)
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "]":
                    self.i += 1
                    break
                continue
            if self.i < self.n and self.text[self.i] == "]":
                self.i += 1
                break
            raise JsonEditError("expected ',' or ']' in array")
        return JsonNode("array", start, self.i, items=items)


def _parts(path: PathSpec) -> List[str]:
    if isinstance(path, str):
        return [part for part in path.split(".") if part != ""]
    return [str(part) for part in path]


def _find_member_index(node: JsonNode, key: str) -> Optional[int]:
    for index in range(len(node.members) - 1, -1, -1):
        if node.members[index].key == key:
            return index
    return None


def _node_to_python(node: JsonNode) -> Any:
    if node.kind == "scalar":
        return node.value
    if node.kind == "array":
        return [_node_to_python(item) for item in node.items]
    result: dict = {}
    for member in node.members:
        result[member.key] = _node_to_python(member.value)
    return result


def _line_start(text: str, pos: int) -> int:
    return text.rfind("\n", 0, pos) + 1


def _render_value(value: Any, indent: str) -> str:
    try:
        raw = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise JsonEditError(f"value is not JSON serializable: {exc}") from exc
    return raw.replace("\n", "\n" + indent)


def _compact_value(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise JsonEditError(f"value is not JSON serializable: {exc}") from exc


def _insert_member(text: str, node: JsonNode, key: str, value: Any) -> str:
    key_json = json.dumps(key, ensure_ascii=False)
    nl = "\r\n" if "\r\n" in text else "\n"
    if node.members:
        first = node.members[0]
        multiline = "\n" in text[node.start:first.key_start]
        last = node.members[-1]
        if not multiline:
            compact = _compact_value(value)
            if last.comma is not None:
                insert_pos = last.comma + 1
                addition = f" {key_json}: {compact}"
            else:
                insert_pos = last.value.end
                addition = f", {key_json}: {compact}"
            return text[:insert_pos] + addition + text[insert_pos:]
        member_line_start = _line_start(text, last.key_start)
        member_indent = text[member_line_start:last.key_start]
        if member_indent.strip() != "":
            member_indent = ""
        rendered = _render_value(value, member_indent)
        if last.comma is not None:
            insert_pos = last.comma + 1
            addition = f"{nl}{member_indent}{key_json}: {rendered}"
            return text[:insert_pos] + addition + text[insert_pos:]
        insert_pos = last.value.end
        addition = f",{nl}{member_indent}{key_json}: {rendered}"
        return text[:insert_pos] + addition + text[insert_pos:]

    opening = node.start
    closing = node.end - 1
    inner = text[opening + 1:closing]
    if "\n" not in inner:
        compact = _compact_value(value)
        if inner.strip() == "":
            if inner == "":
                return text[:opening + 1] + f"{key_json}: {compact}" + text[closing:]
            return text[:opening + 1] + f" {key_json}: {compact} " + text[closing:]
        return text[:closing] + f" {key_json}: {compact} " + text[closing:]
    close_line_start = _line_start(text, closing)
    close_prefix = text[close_line_start:closing]
    base_indent = close_prefix if close_prefix.strip() == "" else ""
    member_indent = base_indent + "  "
    rendered = _render_value(value, member_indent)
    if inner.strip() == "":
        return (
            text[:opening + 1]
            + nl
            + member_indent
            + f"{key_json}: {rendered}"
            + nl
            + base_indent
            + text[closing:]
        )
    return text[:closing] + f"{member_indent}{key_json}: {rendered}{nl}{base_indent}" + text[closing:]


def _set_in_object(text: str, node: JsonNode, parts: List[str], value: Any) -> str:
    key = parts[0]
    index = _find_member_index(node, key)
    if index is not None:
        member = node.members[index]
        if len(parts) == 1:
            indent = text[_line_start(text, member.key_start):member.key_start]
            if indent.strip() != "":
                indent = ""
            rendered = _render_value(value, indent)
            return text[:member.value.start] + rendered + text[member.value.end:]
        child = member.value
        if child.kind != "object":
            raise JsonEditError(f"path component {key!r} is not an object")
        new_text = _set_in_object(text, child, parts[1:], value)
        return new_text
    nested: Any = value
    for part in reversed(parts[1:]):
        nested = {part: nested}
    return _insert_member(text, node, key, nested)


def json_get(text: str, path: PathSpec, default: Any = None) -> Any:
    parts = _parts(path)
    node = _Parser(text).parse()
    for part in parts:
        if node.kind != "object":
            return default
        index = _find_member_index(node, part)
        if index is None:
            return default
        node = node.members[index].value
    return _node_to_python(node)


def json_edit_set(text: str, path: PathSpec, value: Any) -> str:
    parts = _parts(path)
    if not parts:
        raise JsonEditError("path must not be empty")
    root = _Parser(text).parse()
    if root.kind != "object":
        raise JsonEditError("JSON document root must be an object")
    return _set_in_object(text, root, parts, value)


def _removal_edits_for_member(text: str, node: JsonNode, index: int) -> List[Tuple[int, int, str]]:
    member = node.members[index]
    value_end = member.value.end
    after = member.comma + 1 if member.comma is not None else value_end
    line_start = _line_start(text, member.start)
    line_end_nl = text.find("\n", after)
    line_end = len(text) if line_end_nl == -1 else line_end_nl
    prefix = text[line_start:member.start]
    suffix = text[after:line_end]
    if prefix.strip() == "" and suffix.strip() == "":
        del_end = line_end + 1 if line_end_nl != -1 else line_end
        edits: List[Tuple[int, int, str]] = [(line_start, del_end, "")]
        if member.comma is None and index > 0:
            previous = node.members[index - 1]
            if previous.comma is not None:
                edits.append((previous.comma, previous.comma + 1, ""))
        return edits
    if member.comma is not None:
        del_end = member.comma + 1
        if del_end < len(text) and text[del_end] == " ":
            del_end += 1
        # If nothing else remains on this line after the deleted member, also
        # consume the separating spaces before it so the line ends cleanly.
        line_rest_end = text.find("\n", del_end)
        if line_rest_end == -1:
            line_rest_end = len(text)
        rest = text[del_end:line_rest_end]
        del_start = member.start
        line_begin = _line_start(text, member.start)
        if rest.strip() == "" and text[line_begin:member.start].strip() != "":
            while del_start > line_begin and text[del_start - 1] in " \t":
                del_start -= 1
        return [(del_start, del_end, "")]
    if index > 0 and node.members[index - 1].comma is not None:
        previous_comma = node.members[index - 1].comma
        assert previous_comma is not None
        return [(previous_comma, value_end, "")]
    return [(member.start, value_end, "")]


def json_edit_delete(text: str, path: PathSpec) -> Tuple[str, bool]:
    parts = _parts(path)
    if not parts:
        return text, False
    root = _Parser(text).parse()
    node = root
    for part in parts[:-1]:
        if node.kind != "object":
            return text, False
        index = _find_member_index(node, part)
        if index is None:
            return text, False
        node = node.members[index].value
    if node.kind != "object":
        return text, False
    index = _find_member_index(node, parts[-1])
    if index is None:
        return text, False
    edits = _removal_edits_for_member(text, node, index)
    result = text
    for start, end, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result, True


class SurgicalJsonDocument:
    """Mutable JSON/JSONC document whose edits preserve untouched bytes."""

    def __init__(self, text: str) -> None:
        self._text = text
        self.opened_fingerprint: Optional[str] = fingerprint(text)

    @classmethod
    def loads(cls, text: str) -> "SurgicalJsonDocument":
        document = cls(text)
        root = _Parser(text).parse()
        if root.kind != "object":
            raise JsonEditError("JSON document root must be an object")
        return document

    @classmethod
    def read(cls, path: Union[str, Path]) -> "SurgicalJsonDocument":
        source = Path(path)
        document = cls.loads(source.read_text(encoding="utf-8"))
        document.opened_fingerprint = file_fingerprint(source)
        return document

    def get(self, path: PathSpec, default: Any = None) -> Any:
        return json_get(self._text, path, default)

    def set(self, path: PathSpec, value: Any) -> None:
        self._text = json_edit_set(self._text, path, value)

    def delete(self, path: PathSpec) -> bool:
        new_text, changed = json_edit_delete(self._text, path)
        if changed:
            self._text = new_text
        return changed

    def render(self) -> str:
        return self._text

    def write(self, path: Union[str, Path], *, mode: Optional[int] = None) -> None:
        atomic_write_text(path, self.render(), mode=mode)
