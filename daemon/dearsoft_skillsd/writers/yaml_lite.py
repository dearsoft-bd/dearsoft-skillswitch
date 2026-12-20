"""Restricted block-YAML reader/writer for additive config writers.

Supports the block mappings/sequences used by Hermes, MiniMax Code, Oh My Pi
and DeepSeek Harness configs, plus simple flow collections and scalars.
Unsupported YAML features (tabs, anchors, tags, merge keys, multiline block
scalars) raise ``YamlLiteError`` so writers abort without touching the file.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

_PLAIN_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_PLAIN_STR_RE = re.compile(r"^[A-Za-z0-9_./:@%+,\-]+$")
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_NUMBER_WORD_RE = re.compile(r"^[+-]?(?:\d|\.\d|Infinity|NaN)")


class YamlLiteError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    out: List[str] = []
    quote: Optional[str] = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote == '"':
            out.append(ch)
            if ch == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if quote == "'":
            out.append(ch)
            if ch == "'":
                if i + 1 < len(line) and line[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch == '"' and (i == 0 or line[i - 1] in " \t:-[{,"):
            quote = '"'
            out.append(ch)
        elif ch == "'" and (i == 0 or line[i - 1] in " \t:-[{,"):
            quote = "'"
            out.append(ch)
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _parse_double_string(text: str) -> Tuple[str, str]:
    if not text.startswith('"'):
        raise YamlLiteError("expected double quote")
    i = 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            raw = text[: i + 1]
            try:
                return json.loads(raw), text[i + 1 :]
            except json.JSONDecodeError as exc:
                raise YamlLiteError(f"invalid double-quoted string: {exc}") from exc
        i += 1
    raise YamlLiteError("unterminated string")


def _parse_single_string(text: str) -> Tuple[str, str]:
    if not text.startswith("'"):
        raise YamlLiteError("expected single quote")
    out = []
    i = 1
    while i < len(text):
        ch = text[i]
        if ch == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), text[i + 1 :]
        out.append(ch)
        i += 1
    raise YamlLiteError("unterminated string")


def _parse_scalar_text(text: str) -> Any:
    text = text.strip()
    if text == "":
        return None
    if text[0] == '"':
        value, rest = _parse_double_string(text)
        if rest.strip():
            raise YamlLiteError("trailing content after string")
        return value
    if text[0] == "'":
        value, rest = _parse_single_string(text)
        if rest.strip():
            raise YamlLiteError("trailing content after string")
        return value
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "~"):
        return None
    if _INT_RE.fullmatch(text):
        try:
            return int(text)
        except ValueError:
            raise YamlLiteError("invalid integer")
    if _FLOAT_RE.fullmatch(text):
        try:
            return float(text)
        except ValueError:
            raise YamlLiteError("invalid float")
    if lowered in ("inf", "+inf"):
        return math.inf
    if lowered == "-inf":
        return -math.inf
    if lowered == ".nan":
        return math.nan
    return text


class _FlowParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0

    def skip_ws(self) -> None:
        while self.i < self.n and self.text[self.i] in " \t\r\n":
            self.i += 1

    def parse(self) -> Any:
        value = self.parse_value()
        self.skip_ws()
        if self.i != self.n:
            raise YamlLiteError("trailing content in flow value")
        return value

    def parse_value(self) -> Any:
        self.skip_ws()
        if self.i >= self.n:
            raise YamlLiteError("unexpected end of flow value")
        ch = self.text[self.i]
        if ch == "[":
            return self.parse_sequence()
        if ch == "{":
            return self.parse_mapping()
        if ch == '"':
            value, rest = _parse_double_string(self.text[self.i :])
            self.i = self.n - len(rest)
            return value
        if ch == "'":
            value, rest = _parse_single_string(self.text[self.i :])
            self.i = self.n - len(rest)
            return value
        start = self.i
        while self.i < self.n and self.text[self.i] not in ",]}":
            self.i += 1
        return _parse_scalar_text(self.text[start : self.i].strip())

    def parse_sequence(self) -> List[Any]:
        self.i += 1
        result: List[Any] = []
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "]":
            self.i += 1
            return result
        while True:
            result.append(self.parse_value())
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "]":
                    self.i += 1
                    return result
                continue
            if self.i < self.n and self.text[self.i] == "]":
                self.i += 1
                return result
            raise YamlLiteError("expected ',' or ']' in flow sequence")

    def parse_mapping(self) -> Dict[str, Any]:
        self.i += 1
        result: Dict[str, Any] = {}
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "}":
            self.i += 1
            return result
        while True:
            self.skip_ws()
            if self.i < self.n and self.text[self.i] in ('"', "'"):
                if self.text[self.i] == '"':
                    key, rest = _parse_double_string(self.text[self.i :])
                    self.i = self.n - len(rest)
                else:
                    key, rest = _parse_single_string(self.text[self.i :])
                    self.i = self.n - len(rest)
            else:
                start = self.i
                while self.i < self.n and self.text[self.i] != ":":
                    self.i += 1
                if self.i >= self.n:
                    raise YamlLiteError("expected ':' in flow mapping")
                key = self.text[start : self.i].strip()
            self.skip_ws()
            if self.i >= self.n or self.text[self.i] != ":":
                raise YamlLiteError("expected ':' in flow mapping")
            self.i += 1
            result[key] = self.parse_value()
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "}":
                    self.i += 1
                    return result
                continue
            if self.i < self.n and self.text[self.i] == "}":
                self.i += 1
                return result
            raise YamlLiteError("expected ',' or '}' in flow mapping")


def _parse_value_text(text: str) -> Any:
    stripped = text.strip()
    if stripped == "":
        return None
    if stripped[0] in "&*!":
        raise YamlLiteError("anchors_tags_unsupported")
    if stripped[0] in "[{":
        return _FlowParser(stripped).parse()
    return _parse_scalar_text(stripped)


def _split_key_value(content: str) -> Optional[Tuple[str, str]]:
    if not content:
        return None
    quote: Optional[str] = None
    i = 0
    while i < len(content):
        ch = content[i]
        if quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if quote == "'":
            if ch == "'":
                if i + 1 < len(content) and content[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ('"', "'") and content[:i].strip() == "":
            quote = ch
            i += 1
            continue
        if ch == ":" and (i + 1 == len(content) or content[i + 1] in " \t"):
            key_part = content[:i].strip()
            raw_value = content[i + 1 :].strip()
            if key_part == "":
                raise YamlLiteError("empty mapping key")
            if key_part[0] == '"':
                key, rest = _parse_double_string(key_part)
                if rest.strip():
                    raise YamlLiteError("invalid quoted key")
            elif key_part[0] == "'":
                key, rest = _parse_single_string(key_part)
                if rest.strip():
                    raise YamlLiteError("invalid quoted key")
            else:
                key = key_part
            return key, raw_value
        i += 1
    return None


def _tokenize(text: str) -> List[Tuple[int, str]]:
    lines: List[Tuple[int, str]] = []
    for raw in text.splitlines():
        leading = raw[: len(raw) - len(raw.lstrip(" \t"))]
        if "\t" in leading:
            raise YamlLiteError("tab_indentation_unsupported")
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if stripped == "---":
            continue
        if stripped == "...":
            break
        indent = len(line) - len(line.lstrip(" "))
        content = line[indent:]
        if content.startswith(("&", "*", "!")) or content.startswith("<<:"):
            raise YamlLiteError("anchors_tags_unsupported")
        lines.append((indent, content))
    return lines


def _is_sequence_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(lines: List[Tuple[int, str]], index: int, indent: int) -> Tuple[Any, int]:
    if index >= len(lines):
        return None, index
    if lines[index][0] < indent:
        return None, index
    if lines[index][0] == indent and _is_sequence_item(lines[index][1]):
        return _parse_sequence(lines, index, indent)
    return _parse_mapping(lines, index, indent)


def _parse_mapping(
    lines: List[Tuple[int, str]], index: int, indent: int
) -> Tuple[Dict[str, Any], int]:
    result: Dict[str, Any] = {}
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise YamlLiteError("unexpected indentation")
        if _is_sequence_item(content):
            break
        split = _split_key_value(content)
        if split is None:
            raise YamlLiteError(f"expected mapping entry: {content!r}")
        key, raw_value = split
        if key == "<<":
            raise YamlLiteError("merge_keys_unsupported")
        index += 1
        if raw_value != "":
            if raw_value in ("|", ">", "|-", ">-", "|+", ">+"):
                raise YamlLiteError("block_scalars_unsupported")
            value = _parse_value_text(raw_value)
            if index < len(lines) and lines[index][0] > indent:
                raise YamlLiteError("multiline_scalar_unsupported")
        else:
            if index < len(lines) and (
                lines[index][0] > indent
                or (lines[index][0] == indent and _is_sequence_item(lines[index][1]))
            ):
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
        result[key] = value
    if index < len(lines) and lines[index][0] > indent:
        raise YamlLiteError("unexpected indentation")
    return result, index


def _parse_sequence(
    lines: List[Tuple[int, str]], index: int, indent: int
) -> Tuple[List[Any], int]:
    result: List[Any] = []
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent != indent or not _is_sequence_item(content):
            break
        rest = content[1:].strip()
        index += 1
        if rest == "":
            if index < len(lines) and lines[index][0] > indent:
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
            result.append(value)
            continue
        virtual_indent = indent + 2
        if _split_key_value(rest) is not None or _is_sequence_item(rest):
            sub: List[Tuple[int, str]] = [(virtual_indent, rest)]
            while index < len(lines) and lines[index][0] > indent:
                sub.append(lines[index])
                index += 1
            value, consumed = _parse_block(sub, 0, virtual_indent)
            if consumed != len(sub):
                raise YamlLiteError("invalid sequence item")
            result.append(value)
        else:
            value = _parse_value_text(rest)
            if index < len(lines) and lines[index][0] > indent:
                raise YamlLiteError("scalar_continuation_unsupported")
            result.append(value)
    return result, index


def parse_yaml(text: str) -> Any:
    if text is None or text.strip() == "":
        return None
    lines = _tokenize(text)
    if not lines:
        return None
    if len(lines) == 1 and lines[0][1].lstrip().startswith(("[", "{")):
        return _parse_value_text(lines[0][1])
    value, index = _parse_block(lines, 0, lines[0][0])
    if index != len(lines):
        raise YamlLiteError("unexpected content after document")
    return value


def _format_key(key: str) -> str:
    key_text = str(key)
    if _PLAIN_KEY_RE.fullmatch(key_text) and key_text.lower() not in (
        "true",
        "false",
        "null",
        "yes",
        "no",
        "on",
        "off",
    ) and not _NUMBER_WORD_RE.fullmatch(key_text):
        return key_text
    return json.dumps(key_text, ensure_ascii=False)


def format_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise YamlLiteError("non_finite_float")
        return repr(value)
    if isinstance(value, str):
        if value == "":
            return '""'
        lowered = value.lower()
        if (
            lowered in ("true", "false", "null", "~", "yes", "no", "on", "off")
            or _INT_RE.fullmatch(value)
            or _FLOAT_RE.fullmatch(value)
            or value[0] in "-?:,[]{}#&*!|>'\"%@`"
            or " #" in value
            or ": " in value
            or "\n" in value
            or "\r" in value
            or "\t" in value
            or value != value.strip()
            or not _PLAIN_STR_RE.fullmatch(value)
        ):
            return json.dumps(value, ensure_ascii=False)
        return value
    raise YamlLiteError(f"unsupported scalar: {type(value).__name__}")


def _dump_mapping(mapping: Dict[str, Any], indent: int) -> List[str]:
    lines: List[str] = []
    prefix = " " * indent
    for key, value in mapping.items():
        key_text = _format_key(key)
        if isinstance(value, dict):
            if value:
                lines.append(f"{prefix}{key_text}:")
                lines.extend(_dump_mapping(value, indent + 2))
            else:
                lines.append(f"{prefix}{key_text}: {{}}")
        elif isinstance(value, list):
            if value:
                lines.append(f"{prefix}{key_text}:")
                lines.extend(_dump_sequence(value, indent + 2))
            else:
                lines.append(f"{prefix}{key_text}: []")
        else:
            lines.append(f"{prefix}{key_text}: {format_scalar(value)}")
    return lines


def _dump_sequence(items: List[Any], indent: int) -> List[str]:
    lines: List[str] = []
    prefix = " " * indent
    for item in items:
        if isinstance(item, dict):
            if not item:
                lines.append(f"{prefix}- {{}}")
                continue
            first = True
            for key, value in item.items():
                key_text = _format_key(key)
                if first:
                    if isinstance(value, dict):
                        if value:
                            lines.append(f"{prefix}- {key_text}:")
                            lines.extend(_dump_mapping(value, indent + 4))
                        else:
                            lines.append(f"{prefix}- {key_text}: {{}}")
                    elif isinstance(value, list):
                        if value:
                            lines.append(f"{prefix}- {key_text}:")
                            lines.extend(_dump_sequence(value, indent + 4))
                        else:
                            lines.append(f"{prefix}- {key_text}: []")
                    else:
                        lines.append(
                            f"{prefix}- {key_text}: {format_scalar(value)}"
                        )
                    first = False
                else:
                    child_prefix = " " * (indent + 2)
                    if isinstance(value, dict):
                        if value:
                            lines.append(f"{child_prefix}{key_text}:")
                            lines.extend(_dump_mapping(value, indent + 4))
                        else:
                            lines.append(f"{child_prefix}{key_text}: {{}}")
                    elif isinstance(value, list):
                        if value:
                            lines.append(f"{child_prefix}{key_text}:")
                            lines.extend(_dump_sequence(value, indent + 4))
                        else:
                            lines.append(f"{child_prefix}{key_text}: []")
                    else:
                        lines.append(
                            f"{child_prefix}{key_text}: {format_scalar(value)}"
                        )
        elif isinstance(item, list):
            if not item:
                lines.append(f"{prefix}- []")
            else:
                lines.append(f"{prefix}-")
                lines.extend(_dump_sequence(item, indent + 2))
        else:
            lines.append(f"{prefix}- {format_scalar(item)}")
    return lines


def dump_yaml(value: Any) -> str:
    if isinstance(value, dict):
        lines = _dump_mapping(value, 0)
    elif isinstance(value, list):
        lines = _dump_sequence(value, 0)
    else:
        lines = [format_scalar(value)]
    return "\n".join(lines) + ("\n" if lines else "")


def dump_section(key: str, value: Any) -> str:
    key_text = _format_key(key)
    if isinstance(value, dict):
        if not value:
            return f"{key_text}: {{}}\n"
        return f"{key_text}:\n" + "\n".join(_dump_mapping(value, 2)) + "\n"
    if isinstance(value, list):
        if not value:
            return f"{key_text}: []\n"
        return f"{key_text}:\n" + "\n".join(_dump_sequence(value, 2)) + "\n"
    return f"{key_text}: {format_scalar(value)}\n"


def _find_section_range(
    raw: str, key: str
) -> Optional[Tuple[List[str], int, int, str, str]]:
    lines = raw.splitlines(keepends=True)
    start: Optional[int] = None
    header_value = ""
    end = len(lines)
    for index, line in enumerate(lines):
        stripped_line = line.rstrip("\r\n")
        if not stripped_line.strip():
            continue
        if stripped_line[0] in " \t":
            continue
        content = _strip_comment(stripped_line)
        if not content.strip():
            continue
        if content.strip() in ("---", "..."):
            continue
        if _is_sequence_item(content):
            if start is not None:
                end = index
                break
            continue
        split = _split_key_value(content)
        if split is None:
            continue
        found_key, raw_value = split
        if start is None:
            if found_key == key:
                start = index
                header_value = raw_value
        else:
            end = index
            break
    if start is None:
        return None
    trimmed_end = end
    while trimmed_end > start + 1:
        tail = lines[trimmed_end - 1].strip()
        if tail == "" or tail.startswith("#"):
            trimmed_end -= 1
        else:
            break
    return lines, start, trimmed_end, header_value, "".join(lines[trimmed_end:])


def parse_top_level_section(text: Optional[str], key: str) -> Any:
    if text is None or text.strip() == "":
        return None
    found = _find_section_range(text, key)
    if found is None:
        return None
    lines, start, trimmed_end, header_value, _tail = found
    if header_value.strip() != "":
        return _parse_value_text(header_value)
    body_lines = lines[start + 1 : trimmed_end]
    if not body_lines:
        return None
    # Remove trailing blank/comment-only lines and compute the minimum indent.
    min_indent: Optional[int] = None
    for line in body_lines:
        stripped = line.rstrip("\r\n")
        if not stripped.strip() or stripped.lstrip().startswith("#"):
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if min_indent is None or indent < min_indent:
            min_indent = indent
    if min_indent is None:
        return None
    dedented = []
    for line in body_lines:
        stripped = line.rstrip("\r\n")
        if len(stripped) >= min_indent:
            dedented.append(stripped[min_indent:])
        else:
            dedented.append(stripped)
    return parse_yaml("\n".join(dedented))


def replace_top_level_section(text: Optional[str], key: str, value: Any) -> str:
    raw = text or ""
    replacement = dump_section(key, value)
    if raw.strip() == "":
        return replacement
    found = _find_section_range(raw, key)
    if found is None:
        if not raw.endswith("\n"):
            raw += "\n"
        return raw + replacement
    lines, start, trimmed_end, _header_value, tail = found
    before = "".join(lines[:start])
    return before + replacement + tail


def remove_top_level_section(text: str, key: str) -> Tuple[str, bool]:
    if not text:
        return text, False
    found = _find_section_range(text, key)
    if found is None:
        return text, False
    lines, start, trimmed_end, _header_value, tail = found
    before = "".join(lines[:start])
    return before + tail, True


__all__ = [
    "YamlLiteError",
    "dump_section",
    "dump_yaml",
    "format_scalar",
    "parse_top_level_section",
    "parse_yaml",
    "remove_top_level_section",
    "replace_top_level_section",
]
