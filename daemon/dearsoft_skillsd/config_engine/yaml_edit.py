"""Restricted, line-preserving YAML editor (M0-D).

Goal: update scalar values in simple block-style YAML configs (Hermes,
OpenClaw, MiniMax Code ``config.yaml``) without touching any other line.
Supports top-level/nested mappings with scalar values, comments, blank lines
and CRLF. Lists and flow collections are recognised but never rewritten;
setting list/dict values is intentionally rejected so callers use a dedicated
writer instead.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple, Union

from .atomic import atomic_write_text, file_fingerprint

PathSpec = Union[str, Sequence[str]]

_KEY_RE = re.compile(
    r"^(?P<indent>[ ]*)"
    r"(?P<key>\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^\s:#][^:#]*?)"
    r"\s*:(?:[ \t]+(?P<value>.*)|[ \t]*)$"
)
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_PLAIN_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_PLAIN_STRING_RE = re.compile(r"^[A-Za-z0-9_./:@%+,\-]+$")


class YamlEditError(ValueError):
    """Raised when a YAML document cannot be edited safely."""


class YamlParseError(YamlEditError):
    """Raised when a YAML document uses unsupported syntax."""


def _split_comment(raw: str) -> Tuple[str, str]:
    out: List[str] = []
    in_double = False
    in_single = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_double:
            out.append(ch)
            if ch == "\\" and i + 1 < len(raw):
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if in_single:
            out.append(ch)
            if ch == "'":
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            return "".join(out).rstrip(), raw[i:]
        out.append(ch)
        i += 1
    return "".join(out).rstrip(), ""


def _strip_comment(raw: str) -> str:
    return _split_comment(raw)[0]


def parse_yaml_scalar(raw: str) -> Any:
    text = _strip_comment(raw).strip()
    if text == "":
        return None
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text[1:-1]
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "~"):
        return None
    if _INT_RE.fullmatch(text):
        try:
            return int(text)
        except ValueError:
            pass
    if _FLOAT_RE.fullmatch(text):
        try:
            return float(text)
        except ValueError:
            pass
    return text


def render_yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("unsupported_yaml_value")
        return repr(value)
    if isinstance(value, str):
        if value == "":
            return '""'
        if any(ch in value for ch in "\n\r\t") or value != value.strip():
            return json.dumps(value, ensure_ascii=False)
        lowered = value.lower()
        if (
            lowered in ("true", "false", "null", "~")
            or _INT_RE.fullmatch(value)
            or _FLOAT_RE.fullmatch(value)
            or value[0] in "-?:,[]{}#&*!|>'\"%@`"
            or " #" in value
            or ": " in value
            or not _PLAIN_STRING_RE.fullmatch(value)
        ):
            return json.dumps(value, ensure_ascii=False)
        return value
    raise ValueError("unsupported_yaml_value")


def _parts(path: PathSpec) -> List[str]:
    if isinstance(path, str):
        return [part for part in path.split(".") if part != ""]
    return [str(part) for part in path]


def _unquote_key(key_raw: str) -> str:
    if len(key_raw) >= 2 and key_raw[0] == key_raw[-1] == '"':
        try:
            return json.loads(key_raw)
        except json.JSONDecodeError:
            return key_raw[1:-1]
    if len(key_raw) >= 2 and key_raw[0] == key_raw[-1] == "'":
        return key_raw[1:-1].replace("''", "'")
    return key_raw


def _format_key(key: str) -> str:
    if _PLAIN_KEY_RE.fullmatch(key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _line_info(line: str) -> Tuple[str, int, str, str, str]:
    """Return (kind, indent, key, key_raw, value_raw)."""
    if line.strip() == "":
        return ("blank", 0, "", "", "")
    leading = line[: len(line) - len(line.lstrip(" \t"))]
    if "\t" in leading:
        raise YamlParseError("tab_indentation_unsupported")
    stripped = line.strip()
    if stripped.startswith("#"):
        return ("comment", len(leading), "", "", "")
    indent = len(leading)
    body = line[indent:]
    if body in ("---", "..."):
        return ("document", 0, "", "", "")
    if not stripped.startswith("#") and body.startswith("-") and (
        len(body) == 1 or body[1] in " \t"
    ):
        return ("list", indent, "", "", body[1:].strip())
    match = _KEY_RE.match(line)
    if match:
        key_raw = match.group("key")
        key = _unquote_key(key_raw)
        value = match.group("value") or ""
        return ("key", indent, key, key_raw, value)
    return ("other", indent, "", "", body)


class YamlDocument:
    """Line-preserving editor for simple block YAML mappings."""

    def __init__(self, text: str = "") -> None:
        self._newline = "\r\n" if "\r\n" in text else "\n"
        self._lines: List[str] = text.splitlines()
        self.opened_fingerprint: Optional[str] = None
        for line in self._lines:
            _line_info(line)

    @classmethod
    def read(cls, path: Union[str, Path]) -> "YamlDocument":
        source = Path(path)
        doc = cls(source.read_text(encoding="utf-8"))
        doc.opened_fingerprint = file_fingerprint(source)
        return doc

    # -- structure helpers ------------------------------------------------
    def _find_key_at(self, key: str, start: int, end: int, indent: int) -> Optional[int]:
        for index in range(start, end):
            kind, ind, found_key, _, _ = _line_info(self._lines[index])
            if kind in ("blank", "comment", "document"):
                continue
            if ind < indent:
                break
            if ind == indent and kind == "key" and found_key == key:
                return index
        return None

    def _block_end(self, index: int) -> int:
        indent = _line_info(self._lines[index])[1]
        probe = index + 1
        while probe < len(self._lines):
            kind, ind, _, _, _ = _line_info(self._lines[probe])
            if kind == "document":
                break
            if kind in ("blank", "comment"):
                probe += 1
                continue
            if ind <= indent:
                break
            probe += 1
        return probe

    def _locate(self, keys: List[str]) -> List[int]:
        if not keys:
            return []
        index = self._find_key_at(keys[0], 0, len(self._lines), 0)
        if index is None:
            return []
        found = [index]
        parent_index = index
        for key in keys[1:]:
            parent_info = _line_info(self._lines[parent_index])
            parent_indent = parent_info[1]
            if _strip_comment(parent_info[4]).strip() != "":
                return found
            block_end = self._block_end(parent_index)
            start = parent_index + 1
            child_indent: Optional[int] = None
            for probe in range(start, block_end):
                kind, ind, _, _, _ = _line_info(self._lines[probe])
                if kind in ("blank", "comment", "document"):
                    continue
                if ind <= parent_indent:
                    break
                if kind != "key":
                    raise YamlParseError("yaml_nested_structures_not_supported")
                child_indent = ind
                break
            if child_indent is None:
                return found
            next_index = self._find_key_at(key, start, block_end, child_indent)
            if next_index is None:
                return found
            found.append(next_index)
            parent_index = next_index
        return found

    @staticmethod
    def _build_missing(keys: List[str], base_indent: int, rendered: str) -> List[str]:
        lines: List[str] = []
        for position, key in enumerate(keys):
            indent = base_indent + position * 2
            key_text = _format_key(key)
            if position == len(keys) - 1:
                lines.append(f"{' ' * indent}{key_text}: {rendered}")
            else:
                lines.append(f"{' ' * indent}{key_text}:")
        return lines

    # -- read -------------------------------------------------------------
    def has(self, path: PathSpec) -> bool:
        keys = _parts(path)
        return bool(keys) and len(self._locate(keys)) == len(keys)

    def get(self, path: PathSpec, default: Any = None) -> Any:
        keys = _parts(path)
        if not keys:
            return default
        found = self._locate(keys)
        if len(found) != len(keys):
            return default
        info = _line_info(self._lines[found[-1]])
        if _strip_comment(info[4]).strip() == "":
            return None
        return parse_yaml_scalar(info[4])

    def get_raw(self, path: PathSpec) -> Optional[str]:
        keys = _parts(path)
        if not keys:
            return None
        found = self._locate(keys)
        if len(found) != len(keys):
            return None
        info = _line_info(self._lines[found[-1]])
        value = _strip_comment(info[4]).strip()
        return value if value != "" else None

    # -- write ------------------------------------------------------------
    def set(self, path: PathSpec, value: Any) -> bool:
        keys = _parts(path)
        if not keys:
            raise YamlEditError("path must not be empty")
        rendered = render_yaml_scalar(value)
        found = self._locate(keys)
        if len(found) == len(keys):
            index = found[-1]
            info = _line_info(self._lines[index])
            indent_text = self._lines[index][: info[1]]
            _, comment = _split_comment(info[4])
            new_line = f"{indent_text}{info[3]}: {rendered}"
            if comment:
                new_line = f"{new_line} {comment}"
            changed = new_line != self._lines[index]
            self._lines[index] = new_line
            return changed

        depth = len(found)
        if depth == 0:
            self._lines.extend(self._build_missing(keys, 0, rendered))
            return True

        parent_index = found[-1]
        parent_info = _line_info(self._lines[parent_index])
        parent_indent = parent_info[1]
        if _strip_comment(parent_info[4]).strip() != "":
            raise YamlEditError("yaml_path_conflict")
        block_end = self._block_end(parent_index)
        child_indent: Optional[int] = None
        last_content = parent_index
        for probe in range(parent_index + 1, block_end):
            kind, ind, _, _, _ = _line_info(self._lines[probe])
            if kind in ("blank", "comment", "document"):
                continue
            if ind <= parent_indent:
                break
            if kind != "key":
                raise YamlParseError("yaml_nested_structures_not_supported")
            if child_indent is None:
                child_indent = ind
            last_content = probe
        if child_indent is None:
            child_indent = parent_indent + 2
        missing = keys[depth:]
        new_lines = self._build_missing(missing, child_indent, rendered)
        self._lines[last_content + 1:last_content + 1] = new_lines
        return True

    def remove(self, path: PathSpec) -> bool:
        keys = _parts(path)
        if not keys:
            return False
        found = self._locate(keys)
        if len(found) != len(keys):
            return False
        index = found[-1]
        info = _line_info(self._lines[index])
        if _strip_comment(info[4]).strip() != "":
            del self._lines[index]
            return True
        end = self._block_end(index)
        key_indent = info[1]
        while end - 1 > index:
            kind, ind, _, _, _ = _line_info(self._lines[end - 1])
            if kind == "blank" or (kind == "comment" and ind <= key_indent):
                end -= 1
            else:
                break
        del self._lines[index:end]
        return True

    def render(self) -> str:
        if not self._lines:
            return ""
        return self._newline.join(self._lines) + self._newline

    def write(self, path: Union[str, Path], *, mode: Optional[int] = None) -> None:
        atomic_write_text(path, self.render(), mode=mode)
