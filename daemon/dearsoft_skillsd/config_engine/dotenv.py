""".env line editor (Gemini CLI etc.) preserving comments, order and formatting."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

_LINE_RE = re.compile(r"^(\s*)(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_PLAIN_RE = re.compile(r"^[A-Za-z0-9_./:@%+,\-]+$")


def _quote_value(value: str) -> str:
    if value == "":
        return '""'
    if _PLAIN_RE.fullmatch(value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def _unquote_value(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        inner = text[1:-1]
        return (
            inner.replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1]
    # Bare value: values cannot contain an unescaped inline # comment in most
    # dotenv parsers; keep the value as typed (trimmed).
    return text


class DotenvDocument:
    def __init__(self, text: str = "") -> None:
        self._newline = "\r\n" if "\r\n" in text else "\n"
        self._lines: List[str] = text.splitlines()

    @classmethod
    def read(cls, path) -> "DotenvDocument":
        return cls(Path(path).read_text(encoding="utf-8"))

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        for line in self._lines:
            match = _LINE_RE.match(line)
            if match and match.group(3) == key:
                return _unquote_value(match.group(4))
        return default

    def as_dict(self) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for line in self._lines:
            match = _LINE_RE.match(line)
            if match:
                result[match.group(3)] = _unquote_value(match.group(4))
        return result

    def set(self, key: str, value: str) -> bool:
        quoted = _quote_value(value)
        for index, line in enumerate(self._lines):
            match = _LINE_RE.match(line)
            if match and match.group(3) == key:
                prefix = match.group(1)
                export = match.group(2) or ""
                new_line = f"{prefix}{export}{key}={quoted}"
                changed = new_line != line
                self._lines[index] = new_line
                return changed
        self._lines.append(f"{key}={quoted}")
        return True

    def remove(self, key: str) -> bool:
        for index, line in enumerate(self._lines):
            match = _LINE_RE.match(line)
            if match and match.group(3) == key:
                del self._lines[index]
                return True
        return False

    def render(self) -> str:
        if not self._lines:
            return ""
        return self._newline.join(self._lines) + self._newline

    def write(self, path, *, mode: Optional[int] = None) -> None:
        from .atomic import atomic_write_text

        atomic_write_text(path, self.render(), mode=mode)
