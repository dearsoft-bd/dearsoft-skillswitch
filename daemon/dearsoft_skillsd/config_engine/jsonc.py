"""JSON / JSONC document helper (comments and trailing commas tolerated).

Preserves dictionary key order. Writes are atomic and use 2-space indentation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

from .atomic import atomic_write_text, file_fingerprint

PathSpec = Union[str, Sequence[str]]
_MISSING = object()


class JsonParseError(ValueError):
    """Raised when a JSON/JSONC document cannot be parsed."""


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1

    without_comments = "".join(out)

    # Second pass: drop trailing commas before } or ] (outside strings).
    result: List[str] = []
    i = 0
    n = len(without_comments)
    in_string = False
    while i < n:
        ch = without_comments[i]
        if in_string:
            result.append(ch)
            if ch == "\\" and i + 1 < n:
                result.append(without_comments[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            result.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and without_comments[j] in " \t\r\n":
                j += 1
            if j < n and without_comments[j] in "}]":
                i += 1
                continue
        result.append(ch)
        i += 1
    return "".join(result)


def loads_jsonc(text: str) -> Any:
    cleaned = strip_jsonc(text.lstrip("﻿"))
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise JsonParseError(f"invalid JSON: {exc}") from exc


def dumps_json(data: Any, *, indent: int = 2) -> str:
    return json.dumps(data, indent=indent, ensure_ascii=False) + "\n"


def _parts(path: PathSpec) -> List[str]:
    if isinstance(path, str):
        return [part for part in path.split(".") if part != ""]
    return [str(part) for part in path]


def get_path(data: Any, path: PathSpec, default: Any = None) -> Any:
    node = data
    for part in _parts(path):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def set_path(data: Dict[str, Any], path: PathSpec, value: Any) -> None:
    parts = _parts(path)
    if not parts:
        raise ValueError("path must not be empty")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def delete_path(data: Dict[str, Any], path: PathSpec) -> bool:
    parts = _parts(path)
    if not parts:
        return False
    node: Any = data
    for part in parts[:-1]:
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    if isinstance(node, dict) and parts[-1] in node:
        del node[parts[-1]]
        return True
    return False


class JsoncDocument:
    """Mutable JSON object document with fingerprint tracking."""

    def __init__(self, data: Dict[str, Any], *, raw: Optional[str] = None) -> None:
        if not isinstance(data, dict):
            raise JsonParseError("JSON document root must be an object")
        self.data: Dict[str, Any] = data
        self.opened_fingerprint: Optional[str] = file_fingerprint_from_text(raw) if raw is not None else None

    @classmethod
    def loads(cls, text: str) -> "JsoncDocument":
        data = loads_jsonc(text)
        if not isinstance(data, dict):
            raise JsonParseError("JSON document root must be an object")
        return cls(data, raw=text)

    @classmethod
    def read(cls, path: Union[str, Path]) -> "JsoncDocument":
        source = Path(path)
        text = source.read_text(encoding="utf-8")
        doc = cls.loads(text)
        doc.opened_fingerprint = file_fingerprint(source)
        return doc

    def get(self, path: PathSpec, default: Any = None) -> Any:
        return get_path(self.data, path, default)

    def set(self, path: PathSpec, value: Any) -> None:
        set_path(self.data, path, value)

    def delete(self, path: PathSpec) -> bool:
        return delete_path(self.data, path)

    def render(self) -> str:
        return dumps_json(self.data)

    def write(self, path: Union[str, Path], *, mode: Optional[int] = None) -> None:
        atomic_write_text(path, self.render(), mode=mode)


def file_fingerprint_from_text(text: str) -> str:
    from .atomic import fingerprint

    return fingerprint(text.encode("utf-8"))
